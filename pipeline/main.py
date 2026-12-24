"""Run one pass: find the days that need a video, make them, deliver them.

    python -m pipeline.main --mode nightly
    python -m pipeline.main --mode make --day today      (or yesterday, latest, a trip day number, a date)

--dry stops after the edit is planned and prints the scripts (nothing rendered or sent to iCloud).
"""
import argparse
import datetime as dt
import json
import logging
import os
import pathlib
import shutil
import sys
import tempfile
import time
import traceback

import requests
from PIL import Image, ImageOps

from . import config, director, icloud, media, places, reel, render, vault
from .deliver import Telegram

CATALOG = json.loads((config.ROOT / "music" / "catalog.json").read_text())


def note(text: str) -> None:
    """A one-line status the bot shows for /status."""
    try:
        vault.store_put("status", f"{dt.datetime.now(config.TZ):%H:%M} {text}".encode(), sealed=False)
    except Exception:
        pass


def log_error(error: BaseException) -> None:
    print(vault.clean("".join(traceback.format_exception(error))))


def today_here() -> dt.date:
    return dt.datetime.now(config.TZ).date()


def parse_day(word: str, today: dt.date) -> dt.date:
    word = (word or "today").strip().lower()
    if word == "today":
        return today
    if word == "yesterday":
        return today - dt.timedelta(days=1)
    if word.isdigit():
        return config.TRIP_START + dt.timedelta(days=int(word) - 1)
    return dt.date.fromisoformat(word)


def day_start(day: dt.date) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(), config.TZ)


def kicker(day: dt.date) -> str:
    return f"{config.TRIP_NAME} · {config.day_label(day)}" if config.on_trip(day) else f"{day:%-d %B %Y}"


def open_icloud(secrets: dict, bot: Telegram, session_dir: pathlib.Path):
    blob = vault.store_get("session")
    if blob:
        vault.unpack_dir(blob, session_dir)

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

    return icloud.sign_in(secrets["apple_id"], secrets["apple_password"], session_dir, code_from_owner)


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
            if sum(s.kind == "video" for s in late) >= 3 or len(late) >= max(5, len(made["ids"]) // 4):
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

    def __init__(self, day, shots, api, secrets, bot, state, work, since, dry=False):
        self.day, self.shots, self.api, self.secrets, self.bot = day, shots, api, secrets, bot
        self.state, self.work, self.since, self.dry = state, work, since, dry
        self.label = f"{config.day_label(day)} ({day:%a %-d %b})" if config.on_trip(day) else f"{day:%a %-d %b}"

    def fetch(self, shot, versions: tuple[str, ...], dest: pathlib.Path) -> pathlib.Path | None:
        """Download the first version iCloud has. Links expire, so after a failure renew them once."""
        error = None
        for attempt in range(2):
            for version in versions:
                try:
                    got = icloud.fetch(self.api, shot, version, dest)
                except (requests.RequestException, OSError) as problem:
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
                    proxy = self.fetch(shot, ("thumb", "medium", "original"), folder / f"{shot.id[:12]}.mp4")
                    if proxy is None:
                        continue
                    info = media.probe(proxy)
                    if info["duration"] < 1.5:
                        continue
                    clip_n += 1
                    row.update(id=f"C{clip_n:02d}", proxy=proxy, seconds=info["duration"], vertical=info["vertical"])
                else:
                    proxy = self.fetch(shot, ("medium", "thumb"), folder / f"{shot.id[:12]}.jpg")
                    if proxy is None:
                        continue
                    upright = ImageOps.exif_transpose(Image.open(proxy))
                    photo_n += 1
                    row.update(id=f"P{photo_n:02d}", proxy=proxy, seconds=0.0, vertical=upright.height > upright.width)
            except Exception as error:          # one unreadable file must not sink the day
                print(f"[skip] {shot.name}: {type(error).__name__}: {vault.clean(error)}")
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
                                          folder / asset.name) or row["proxy"]
                        info = media.probe(path)
                    except Exception as error:      # use the small copy rather than lose the shot
                        print(f"[small copy used] {row['name']}: {type(error).__name__}: {vault.clean(error)}")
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
            bot.say(f"{self.label}: only {n_clips} clips and {n_photos} photos have reached iCloud, not enough for a video yet.")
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
        reel_path, rows = reel.build(rows, self.work / "reel", vertical)
        used = self.state["music"]
        plan, why = director.ask_gemini(self.secrets["gemini_key"], reel_path, rows[-1]["end"],
                                        director.brief(rows, CATALOG, used, self.day, vertical)) if self.secrets.get("gemini_key") else (None, "no key")
        by_ai = plan is not None
        resolved = director.resolve(plan or director.plain_plan(rows, self.day), rows, CATALOG, used, self.day)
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
                log_error(error)
                bot.say(f"{self.label}: the {style} cut failed to render ({type(error).__name__}). The other cut is unaffected.")
                continue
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
                print(f"[photos] {type(error).__name__}: {vault.clean(error)}")
            if where is None:                   # Photos did not confirm it: iCloud Drive takes any file
                try:
                    icloud.save_to_drive(self.api, done["master"])
                    where = "drive"
                except Exception as error:
                    print(f"[drive] {type(error).__name__}: {vault.clean(error)}")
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
            "ids": sorted(s.id for s in self.shots), "made": version, "title": resolved["title"]}
        return True


def wind_down(secrets: dict, bot: Telegram) -> None:
    """After the trip: switch the nightly job off so nothing keeps running."""
    reply = requests.put(f"https://api.github.com/repos/{config.REPO}/actions/workflows/{config.WORKFLOW}/disable",
                         headers={"Authorization": f"Bearer {secrets['gh_token']}", "Accept": "application/vnd.github+json"}, timeout=30)
    if reply.status_code == 204:
        bot.say("The trip window is over, so I have switched the nightly job off. /make still works if you turn the workflow back on in GitHub.")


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
    if os.environ.get("GITHUB_ACTIONS"):
        logging.disable(logging.CRITICAL)       # libraries may log account details, and the job's log can be public
    secrets = vault.load()
    bot = Telegram(secrets["tg_token"], secrets["tg_chat"])
    if args.dry:
        bot.say = print
    if args.mode == "nightly" and today > config.TRIP_END + dt.timedelta(days=config.LATE_DAYS + 1):
        wind_down(secrets, bot)
        return 0

    work = pathlib.Path(tempfile.mkdtemp(prefix="sikkim-"))
    session_dir = work / "session"
    failed = False
    try:
        try:
            api = open_icloud(secrets, bot, session_dir)
        except icloud.NeedsCode:
            bot.say("I could not sign in to iCloud without a code, so nothing was made this time. Send /make when you can also send the code.")
            return 1
        state = json.loads(vault.store_get("state") or b'{"days": {}, "music": []}')
        latest = args.mode == "make" and args.day.strip().lower() == "latest"
        target = parse_day(args.day, today) if args.mode == "make" and not latest else None
        since = day_start(target or (today - dt.timedelta(days=30) if latest else config.TRIP_START))
        shots = icloud.shots_since(api, since.astimezone(dt.timezone.utc))
        if latest:                              # the most recent day that has any footage
            days = [max(s.day for s in shots)] if shots else []
            if not shots:
                bot.say("No camera photos or videos have reached iCloud in the last 30 days.")
        else:
            days = [target] if target else days_to_make(shots, state, today)
        print(f"{len(shots)} camera items found; {len(days)} day(s) to make")
        for day in days:
            try:
                Day(day, [s for s in shots if s.day == day], api, secrets, bot, state,
                    work / day.isoformat(), since.astimezone(dt.timezone.utc), args.dry).run()
            except Exception as error:
                failed = True
                log_error(error)
                bot.say(f"Something went wrong making {day:%a %-d %b} ({type(error).__name__}). I will try again on the next run.")
            finally:
                shutil.rmtree(work / day.isoformat(), ignore_errors=True)
                if not args.dry:
                    vault.store_put("state", json.dumps(state).encode())
        note("idle")
    except Exception as error:
        failed = True
        log_error(error)
        bot.say(f"The run stopped early ({type(error).__name__}: {vault.clean(error)[:150]}). I will try again on the next run.")
    finally:
        if session_dir.exists() and any(session_dir.iterdir()):
            vault.store_put("session", vault.pack_dir(session_dir))
        shutil.rmtree(work, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
