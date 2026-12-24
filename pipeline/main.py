"""Run one pass: find the days that need a video, make them, deliver them.

    python -m pipeline.main --mode nightly
    python -m pipeline.main --mode make --day today      (or yesterday, latest, a trip day number, a date)

--dry stops after the edit is planned and prints the scripts (nothing rendered or sent to iCloud).
"""
import argparse
import datetime as dt
import hashlib
import json
import logging
import os
import pathlib
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
import warnings

import requests
from PIL import Image, ImageOps

from . import config, director, icloud, media, places, reel, render, vault
from .deliver import Telegram

CATALOG = json.loads((config.ROOT / "music" / "catalog.json").read_text())


def note(text: str) -> None:
    """A one-line status the bot shows for /status."""
    try:
        vault.store_put("status", f"{dt.datetime.now(config.TZ):%H:%M} {text}".encode(), sealed=False)
    except (Exception, SystemExit):
        pass


def private_note(text: str) -> None:
    """Keep the words of a problem where only the owner's key can read them (tools/peek.py)."""
    try:
        notes = json.loads(vault.store_get("problems") or b"[]")
        notes.append({"at": f"{dt.datetime.now(config.TZ):%d %b %H:%M}", "what": vault.clean(text)[:6000]})
        vault.store_put("problems", json.dumps(notes[-20:]).encode())
    except (Exception, SystemExit):
        pass


def log_error(error: BaseException, about: str = "", private: str = "") -> None:
    """The job's log may be readable by strangers, so it gets only the kind of error and where in this
    code it happened. The error's own words can quote a caption, a file name, or a reply from Apple or
    Google: those go into a sealed note instead."""
    words = vault.clean("".join(traceback.format_exception(error)))
    if not os.environ.get("GITHUB_ACTIONS"):
        print(f"{about} {private}\n{words}")
        return
    frames = traceback.extract_tb(error.__traceback__)
    ours = [f for f in frames if "/pipeline/" in f.filename and "site-packages" not in f.filename]
    trail = " > ".join(f"{pathlib.Path(f.filename).name}:{f.lineno}" for f in [*ours[-5:], *frames[-1:]])
    print(f"[problem] {about or 'error'}: {type(error).__name__} at {trail}")
    private_note(f"{about} {private}\n{words}")


def own_name(shot, suffix: str) -> str:
    """A file name of our own for a download. iCloud's ids can hold "/" and "+", and two clips can share a camera name."""
    return hashlib.sha256(shot.id.encode()).hexdigest()[:20] + suffix


def today_here() -> dt.date:
    return dt.datetime.now(config.TZ).date()


DAY_WORD = re.compile(r"today|yesterday|\d{1,2}|\d{4}-\d{2}-\d{2}", re.ASCII)
BAD_DAY = ("I can make a day of the trip so far: /make today, /make yesterday, /make 3 (trip day 3) or /make 2026-12-27. "
           "For the newest footage of all, whatever its day, send /make latest.")
TOO_MANY = (f"That is {config.MAKES_A_DAY} requests today, which is the limit for one day. "
            "The nightly video is not affected, and you can ask again after midnight.")


def parse_day(word: str, today: dt.date) -> dt.date:
    """The day asked for: a day of the trip that has begun. Anything else is refused in fixed words, so what was
    typed is never repeated back, and whoever gets hold of the button cannot dig some other day out of the library."""
    word = (word or "today").strip().lower()
    if not DAY_WORD.fullmatch(word):
        raise ValueError(BAD_DAY)
    try:
        day = (today if word == "today" else today - dt.timedelta(days=1) if word == "yesterday" else
               config.TRIP_START + dt.timedelta(days=int(word) - 1) if word.isdigit() else dt.date.fromisoformat(word))
    except ValueError:
        raise ValueError(BAD_DAY) from None
    if not config.TRIP_START <= day <= min(today, config.TRIP_END):
        raise ValueError(BAD_DAY)
    return day


def day_start(day: dt.date) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(), config.TZ)


def kicker(day: dt.date) -> str:
    return f"{config.TRIP_NAME} · {config.day_label(day)}" if config.on_trip(day) else f"{day:%-d %B %Y}"


def open_icloud(secrets: dict, bot: Telegram, session_dir: pathlib.Path):
    blob = vault.store_get("session")

    def code_from_owner(attempt: int) -> str | None:
        vault.store_delete("code")
        bot.say("Apple is asking for a fresh sign-in code. Your iPhone should be showing a sign-in request: "
                "tap Allow, then send me the 6 digits here. I will wait 10 minutes."
                if attempt == 0 else "That code did not work. Send me the new 6 digits.")
        deadline = time.time() + 600
        while time.time() < deadline:
            code = vault.store_get("code", sealed=False)
            if code:
                vault.store_delete("code")
                return code.decode()
            time.sleep(5)
        return None

    for last in (False, True):
        shutil.rmtree(session_dir, ignore_errors=True)
        if blob:
            vault.unpack_dir(blob, session_dir)
        try:
            return icloud.sign_in(secrets["apple_id"], secrets.get("apple_password"), session_dir, code_from_owner)
        except icloud.NeedsPassword:
            if last:
                raise
            time.sleep(60)      # one refusal can be a hiccup at Apple's end: ask once more, from the saved copy, before believing it


def once_a_day(bot: Telegram, name: str, text: str) -> None:
    """Say something that stays true for a while without repeating it on every run."""
    today = today_here().isoformat().encode()
    if vault.store_get(name, sealed=False) != today:
        bot.say(text)
        vault.store_put(name, today, sealed=False)


def days_to_make(shots: list, state: dict, today: dt.date) -> list[dt.date]:
    """Trip days that are over and have footage not yet in a video (new, or enough late arrivals)."""
    out = []
    day = config.TRIP_START
    while day <= min(today - dt.timedelta(days=1), config.TRIP_END):
        mine = [s for s in shots if s.day == day]
        made = state["days"].get(day.isoformat())
        if mine and made is None:
            out.append(day)
        elif mine:
            late = [s for s in mine if s.id not in made["ids"]]
            # A video made while the day was still going (on request, or setup's first one) is not the night's video:
            # anything shot after it brings the day back. Otherwise only a real batch of late arrivals does.
            if (late and made.get("early")) or sum(s.kind == "video" for s in late) >= 3 or len(late) >= max(5, len(made["ids"]) // 4):
                out.append(day)
        day += dt.timedelta(days=1)
    return out


def thin_photos(photos: list, keep: int = 40) -> list:
    if len(photos) <= keep:
        return photos
    favourites = [p for p in photos if p.favorite]
    rest = [p for p in photos if not p.favorite]
    step = len(rest) / max(1, keep - len(favourites))
    return sorted(favourites + [rest[int(i * step)] for i in range(max(0, keep - len(favourites)))], key=lambda p: p.taken)


class Day:
    """Everything for one day's videos."""

    def __init__(self, day, shots, api, secrets, bot, state, work, since, dry=False, asked=False):
        self.day, self.shots, self.api, self.secrets, self.bot = day, shots, api, secrets, bot
        self.state, self.work, self.since, self.dry, self.asked = state, work, since, dry, asked
        self.early = today_here() <= day        # the list of this day's items was read before the day was over
        self.label = f"{config.day_label(day)} ({day:%a %-d %b})" if config.on_trip(day) else f"{day:%a %-d %b}"

    def fetch(self, shot, versions: tuple[str, ...], dest: pathlib.Path) -> pathlib.Path | None:
        """Download the first version iCloud has. Links expire, so after a failure renew them once."""
        error = None
        for attempt in range(2):
            for version in versions:
                try:
                    got = icloud.fetch(self.api, shot, version, dest)
                except (requests.RequestException, OSError, icloud.ix.PyiCloudException) as problem:    # the library wraps a refused download in its own kind
                    error = problem
                    continue
                if got:
                    return got
            if error is None:
                return None                     # iCloud holds none of these copies
            if attempt == 0:
                fresh = {s.id: s for s in icloud.shots_since(self.api, self.since)}
                if shot.id in fresh:
                    shot.asset = fresh[shot.id].asset
        raise error

    def gather(self) -> list[dict]:
        """Small copies of everything, in time order, numbered C01.. and P01.."""
        folder = self.work / "small"
        folder.mkdir(parents=True, exist_ok=True)
        videos = [s for s in self.shots if s.kind == "video"]
        photos = thin_photos([s for s in self.shots if s.kind == "photo"])
        rows, clip_n, photo_n = [], 0, 0
        for shot in sorted(videos + photos, key=lambda s: s.taken):
            row = {"shot": shot, "name": shot.name, "kind": shot.kind, "fav": shot.favorite,
                   "time": f"{shot.taken:%H:%M}", "alt": shot.alt, "place": places.name(shot.lat, shot.lon)}
            try:
                if shot.kind == "video":
                    proxy = self.fetch(shot, ("thumb", "medium", "original"), folder / own_name(shot, ".mp4"))
                    if proxy is None:
                        continue
                    info = media.probe(proxy)
                    if info["duration"] < 1.5:
                        continue
                    clip_n += 1
                    row.update(id=f"C{clip_n:02d}", proxy=proxy, seconds=info["duration"], vertical=info["vertical"])
                else:
                    proxy = self.fetch(shot, ("medium", "thumb"), folder / own_name(shot, ".jpg"))
                    if proxy is None:
                        continue
                    upright = ImageOps.exif_transpose(Image.open(proxy, formats=["JPEG"]))    # Apple's own copy is a JPEG: read nothing else
                    photo_n += 1
                    row.update(id=f"P{photo_n:02d}", proxy=proxy, seconds=0.0, vertical=upright.height > upright.width)
            except Exception as error:          # one unreadable file must not sink the day
                log_error(error, "skipped one file", shot.name)
                continue
            rows.append(row)
        return rows

    def upright(self, rows: list[dict]) -> bool:
        setting = (vault.store_get("shape", sealed=False) or b"auto").decode().strip()
        if setting in ("vertical", "wide"):
            return setting == "vertical"
        tall = sum(r["seconds"] or 2.0 for r in rows if r["vertical"])
        return tall > sum(r["seconds"] or 2.0 for r in rows if not r["vertical"])

    def originals(self, resolved: dict) -> None:
        """Fetch full-quality files for just the clips the edits use, and attach them to the shots."""
        folder = self.work / "full"
        folder.mkdir(parents=True, exist_ok=True)
        got: dict[str, tuple] = {}
        spent = 0
        for style in ("vlog", "cinematic"):
            edit = resolved.get(style)
            if not edit:
                continue
            for shot in edit["shots"]:
                row = shot["row"]
                if row["kind"] == "photo":
                    shot["src"] = row["proxy"]
                    continue
                if row["id"] not in got:
                    asset = row["shot"]
                    big = asset.size > config.ORIGINAL_MAX_BYTES or spent + asset.size > config.ORIGINALS_TOTAL_BYTES
                    try:
                        path = self.fetch(asset, ("medium", "original") if big else ("original", "medium"),
                                          folder / own_name(asset, pathlib.Path(asset.name).suffix.lower())) or row["proxy"]
                        info = media.probe(path)
                    except Exception as error:      # use the small copy rather than lose the shot
                        log_error(error, "used the small copy of one clip", row["name"])
                        path, info = row["proxy"], media.probe(row["proxy"])
                    spent += path.stat().st_size
                    if row["place"] is None and info["gps"]:        # the file itself says where it was shot
                        row["place"] = places.name(info["gps"][0], info["gps"][1])
                        row["alt"] = row["alt"] or info["gps"][2]
                    got[row["id"]] = (path, info)
                shot["src"], shot["info"] = got[row["id"]]
                real = shot["info"]["duration"]
                if abs(real - row["seconds"]) > max(0.5, 0.03 * row["seconds"]):
                    shot["a"] *= real / row["seconds"]      # slo-mo: Apple's small copy runs on a stretched clock
                shot["a"] = max(0.0, min(shot["a"], real - 0.6))
                room = (real - shot["a"]) * render.slowdown(shot["info"], style)
                shot["dur"] = max(1, int(min(shot["dur"], room) * config.FPS)) / config.FPS
            edit["seconds"] = sum(s["dur"] for s in edit["shots"])

    def dress(self, resolved: dict, style: str) -> dict:
        """Add the title, place lines and music credit to an edit."""
        edit = resolved[style]
        seen = None
        for n, shot in enumerate(edit["shots"]):
            place = shot["row"]["place"]
            shot["sub"] = ""
            if style == "vlog" and n > 0 and place and place != seen:
                shot["sub"] = places.line(place, shot["row"]["alt"])
                seen = place
        music = edit["music"]
        return {"style": style, "kicker": kicker(self.day), "title": resolved["title"], "shots": edit["shots"],
                "music": music, "credit": director.credit_line(music) if music and music["license"] != "CC0-1.0" else None,
                "when": dt.datetime.combine(self.day, dt.time(23, 58 if style == "vlog" else 59), config.TZ)}

    def run(self) -> bool:
        bot, n_clips = self.bot, sum(s.kind == "video" for s in self.shots)
        n_photos = len(self.shots) - n_clips
        if n_clips == 0 and n_photos < 4:
            told = self.state.setdefault("thin", {})
            if self.asked or told.get(self.day.isoformat()) != n_photos:    # the nightly runs say it once, not three times every night
                bot.say(f"{self.label}: only {n_clips} clips and {n_photos} photos have reached iCloud, not enough for a video yet.")
                told[self.day.isoformat()] = n_photos
            return False
        bot.say(f"{self.label}: {n_clips} clips and {n_photos} photos in iCloud. Watching them now.")
        note(f"{self.label}: fetching small copies")
        rows = self.gather()
        if not rows:
            bot.say(f"{self.label}: none of the files could be read yet. I will try again on the next run.")
            return False
        vertical = self.upright(rows)
        size = config.shape("vertical" if vertical else "wide")

        note(f"{self.label}: planning the edit")
        reel_path, rows = reel.build(rows, self.work / "reel", vertical,
                                     lambda item, error: log_error(error, "left one file off the reel", item["name"]))
        used = self.state["music"]
        plan, why = director.ask_gemini(self.secrets["gemini_key"], reel_path, rows[-1]["end"],
                                        director.brief(rows, CATALOG, used, self.day, vertical),
                                        detail=private_note) if self.secrets.get("gemini_key") else (None, "no key")
        by_ai = plan is not None
        try:
            resolved = director.resolve(plan or director.plain_plan(rows, self.day), rows, CATALOG, used, self.day)
        except Exception as error:      # a plan odd enough to trip the checks must not cost the day: make the plain edit
            if not by_ai:
                raise
            log_error(error, "the AI's plan could not be used")
            by_ai, why = False, "its plan could not be used"
            resolved = director.resolve(director.plain_plan(rows, self.day), rows, CATALOG, used, self.day)
        scripts = director.script_text(resolved, self.day)
        if self.dry:
            print("\n\n".join(scripts))
            return True
        if not by_ai:
            bot.say(f"The AI editor was not available just now ({why}), so this one is a plain edit: the steadiest moments in order.")

        self.originals(resolved)
        version = self.state["days"].get(self.day.isoformat(), {}).get("made", 0) + 1
        stem = f"{config.TRIP_NAME}-{self.day:%m%d}" + (f"-v{version}" if version > 1 else "")
        sent, kept = [], []
        for style, least in (("vlog", 8.0), ("cinematic", 12.0)):
            edit = resolved.get(style)
            if not edit or edit["seconds"] < least:
                continue
            note(f"{self.label}: making the {style} cut")
            try:
                done = render.render(self.dress(resolved, style), size, self.work / style, f"{stem}-{style}")
            except Exception as error:
                log_error(error, f"the {style} cut did not render")
                bot.say(f"{self.label}: the {style} cut failed to render ({type(error).__name__}). The other cut is unaffected.")
                continue
            for error in done.get("skipped", []):
                log_error(error, f"left one shot out of the {style} cut")
            length = f"{done['seconds'] // 60:.0f}:{done['seconds'] % 60:02.0f}"
            bot.video(done["small"], f"{self.label} · {resolved['title']} · {style} cut ({length})",
                      *((720, 1280) if vertical else (1280, 720)), done["seconds"])
            sent.append(style)
            if edit["music"]:
                used.append(edit["music"]["id"])
            where = None
            try:
                where = icloud.save_to_photos(self.api, done["master"])
            except Exception as error:
                log_error(error, "saving to Photos")
            if where is None:                   # Photos did not confirm it: iCloud Drive takes any file
                try:
                    icloud.save_to_drive(self.api, done["master"])
                    where = "drive"
                except Exception as error:
                    log_error(error, "saving to iCloud Drive")
            kept.append(where)
            shutil.rmtree(self.work / style, ignore_errors=True)
        if not sent:
            bot.say(f"{self.label}: there was not enough usable footage for a video.")
            return False
        for message in scripts:
            bot.say(message)
        places_kept = set(kept)
        if None in places_kept:
            bot.say(f"{self.label} is done. A full-quality copy could not be saved to iCloud this time; the small copies above are what there is for now.")
        else:
            where = (f"your Photos library, album {config.PHOTOS_ALBUM}" if places_kept == {"album"} else
                     "your Photos library (look under Recents)" if places_kept <= {"album", "library"} else
                     f"iCloud Drive, folder {config.DRIVE_FOLDER} (Files app)" if places_kept == {"drive"} else
                     "your Photos library and iCloud Drive")
            bot.say(f"{self.label} is done. Full-quality copies are in {where}; the ones above are small copies for quick viewing.")
        self.state["days"][self.day.isoformat()] = {
            "ids": sorted(s.id for s in self.shots), "made": version, "title": resolved["title"], "early": self.early}
        return True


def wind_down(secrets: dict, bot: Telegram) -> None:
    """After the trip: switch the nightly job off so nothing keeps running."""
    reply = requests.put(f"https://api.github.com/repos/{config.REPO}/actions/workflows/{config.WORKFLOW}/disable",
                         headers={"Authorization": f"Bearer {secrets['gh_token']}", "Accept": "application/vnd.github+json"}, timeout=30)
    if reply.status_code == 204:
        bot.say("The trip window is over, so I have switched the nightly job off. /make still works if you turn the workflow back on in GitHub.")
    else:           # or it would go on opening the sealed sign-ins every night with nobody told
        once_a_day(bot, "told-winddown", f"The trip is over, but I could not switch the nightly job off (GitHub answered {reply.status_code}). "
                   "Please do it by hand: on GitHub open the repository, Actions, make, and choose Disable workflow.")


def quiet_machine() -> None:
    """On the cloud machine nothing but this app's own short lines may reach the log, whatever goes wrong:
    no library's log line or warning, and not Python's own account of an error that nobody caught."""
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")
    sys.excepthook = lambda kind, error, trace: print(f"[problem] the run ended on {kind.__name__}")
    sys.unraisablehook = lambda unraisable: None
    threading.excepthook = lambda found: print(f"[problem] a helper thread ended on {found.exc_type.__name__}")


def main() -> int:
    args = argparse.ArgumentParser()
    args.add_argument("--mode", default="nightly", choices=["nightly", "make"])
    args.add_argument("--day", default="")
    args.add_argument("--dry", action="store_true")
    args = args.parse_args()

    today = today_here()
    if args.mode == "nightly" and today <= config.TRIP_START:
        print("The trip has not produced a finished day yet.")
        return 0
    if not vault.have_key():
        print("Setup has not been run yet, so there is nothing to do.")
        return 0
    if os.environ.get("GITHUB_ACTIONS"):
        quiet_machine()         # libraries may log account details, and the job's log can be public
    secrets = vault.load()
    bot = Telegram(secrets["tg_token"], secrets["tg_chat"])
    if args.dry:
        bot.say = print
    if args.mode == "nightly" and today > config.TRIP_END + dt.timedelta(days=config.LATE_DAYS + 1):
        wind_down(secrets, bot)
        return 0
    latest = args.mode == "make" and args.day.strip().lower() == "latest"
    try:                        # settled before iCloud is touched at all
        target = parse_day(args.day, today) if args.mode == "make" and not latest else None
    except ValueError:
        bot.say(BAD_DAY)
        return 0

    if os.environ.get("GITHUB_ACTIONS"):
        # Files from the library are read by ffmpeg only inside its box. A machine that will not set the box up
        # makes nothing: no iCloud sign-in, no download. The days wait in iCloud and are made when it works again.
        print("[safety] ffmpeg runs boxed in" if media.boxed() else "[safety] ffmpeg could NOT be boxed in on this machine: nothing is made")
        if not media.boxed():
            private_note("ffmpeg could not be boxed in: " + media.box_note)
            once_a_day(bot, "told-box", "The cloud machine would not set up the safety box around the video tool, so I have made nothing "
                       "rather than run it without. Nothing is lost: I try again on every run, and the missed days are made as soon as it works.")
            return 1
    work = pathlib.Path(tempfile.mkdtemp(prefix="sikkim-"))
    work.chmod(0o711)       # the boxed ffmpeg may walk through to a day's files; the session folder inside stays shut to it
    session_dir = work / "session"
    failed, api = False, None
    try:
        state = json.loads(vault.store_get("state") or b'{"days": {}, "music": []}')
        # A stolen button must not be able to fill the library and the chat, nor keep signing in to iCloud:
        # the count is settled first, and a request over it touches nothing.
        if args.mode == "make" and not args.dry:
            asked = state.get("asked", {}).get(today.isoformat(), 0)
            if asked >= config.MAKES_A_DAY:
                bot.say(TOO_MANY)
                return 0
            state["asked"] = {today.isoformat(): asked + 1}
            vault.store_put("state", json.dumps(state).encode())
        try:
            api = open_icloud(secrets, bot, session_dir)
        except icloud.NeedsCode:
            bot.say("I could not sign in to iCloud without a code, so nothing was made this time. Send /make when you can also send the code.")
            return 1
        except icloud.NeedsPassword:
            once_a_day(bot, "told-signin", "Apple did not accept the saved iCloud sign-in, and your password is not kept in the cloud, so I "
                       "cannot sign in again by myself. I try again on every run. If this message keeps coming, the sign-in has ended: "
                       "run setup again when you are back at the Mac, and the missed days are made then. Nothing is lost.")
            return 1
        since = day_start(target or (today - dt.timedelta(days=30) if latest else config.TRIP_START))
        shots = icloud.shots_since(api, since.astimezone(dt.timezone.utc))
        if latest:                              # the most recent day that has any footage
            days = [max(s.day for s in shots)] if shots else []
            if not shots:
                bot.say("No camera photos or videos have reached iCloud in the last 30 days.")
        else:
            days = [target] if target else days_to_make(shots, state, today)
        print(f"{len(days)} day(s) to make")       # how much was shot is nobody else's business: only the number of days is logged
        for day in days:
            before = json.dumps(state, sort_keys=True)
            try:
                Day(day, [s for s in shots if s.day == day], api, secrets, bot, state,
                    work / day.isoformat(), since.astimezone(dt.timezone.utc), args.dry, args.mode == "make").run()
            except Exception as error:
                failed = True
                log_error(error, "a day's video was not made")
                bot.say(f"Something went wrong making {day:%a %-d %b} ({type(error).__name__}). I will try again on the next run.")
            finally:
                shutil.rmtree(work / day.isoformat(), ignore_errors=True)
                if not args.dry and json.dumps(state, sort_keys=True) != before:    # only when there is something new to keep
                    vault.store_put("state", json.dumps(state).encode())
        note("idle")
    except Exception as error:
        failed = True
        log_error(error, "the run stopped early")
        bot.say(f"The run stopped early ({type(error).__name__}). I will try again on the next run.")     # never the error's own words
    finally:
        try:
            # Only a session that just worked replaces the saved one: a refused or half-finished sign-in must not.
            if api is not None and session_dir.exists() and any(session_dir.iterdir()):
                vault.store_put("session", vault.pack_dir(session_dir))
        finally:
            shutil.rmtree(work, ignore_errors=True)         # whatever happened, no sign-in stays behind in a temp folder
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:      # nothing reaches the log as a raw traceback
        log_error(error, "the run could not start")
        sys.exit(1)
