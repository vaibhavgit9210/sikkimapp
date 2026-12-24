"""The director: Gemini watches the day's review reel and writes two edits, a vlog and a
cinematic cut. If it cannot (no key, limits, an outage), a plain rule-based edit stands in,
so a video is always made. Either way the plan is then checked and tidied by `resolve`.
"""
import json
import math
import os
import re
import time
import unicodedata

from . import config, media, reel, vault

MODELS = ["gemini-helium", "gemini-4-hydrogen", "gemini-3.8-flash"]   # all have a free tier; tried in order
TOKEN_BUDGET = 200_000

SHOT = {"type": "object", "required": ["id", "start", "end", "sound", "text", "note"], "properties": {
    "id": {"type": "string", "description": "Item number from the list, such as C07 or P02."},
    "start": {"type": "string", "description": "Reel time MM:SS where this shot begins."},
    "end": {"type": "string", "description": "Reel time MM:SS where this shot ends."},
    "sound": {"type": "string", "enum": ["voice", "ambient", "music"]},
    "text": {"type": "string", "description": "On-screen words, at most 6, or an empty string."},
    "note": {"type": "string", "description": "What is on screen, under 12 words."}}}
EDIT = {"type": "object", "required": ["music", "caption", "shots"], "properties": {
    "music": {"type": "string", "description": "A music id from the list."},
    "caption": {"type": "string", "description": "Caption for posting: 1-2 sentences in first person, then 3-6 hashtags."},
    "shots": {"type": "array", "items": SHOT}}}
PLAN = {"type": "object", "required": ["title", "story", "vlog", "cinematic"], "properties": {
    "title": {"type": "string", "description": "2-5 words, specific to this day."},
    "story": {"type": "string", "description": "2-3 plain sentences on what happened this day."},
    "vlog": EDIT, "cinematic": EDIT}}

BRIEF = """You are editing a personal travel video diary. The video above is a review reel: every clip and photo shot on {about}, in the order they were shot. Each item carries its number in the top-left corner: C01, C02 and so on are video clips with their own sound, P01 and so on are photos (each held for 2 seconds).

Day: {day_line}
Shape of the finished videos: {shape_line}

ITEMS (reel time is where the item sits on the reel you watched)
id | reel time | shot at | length | place | height | notes
{items}

MUSIC (choose one id for each edit; avoid the ones marked used)
id | for | mood | energy 1-5 | length | how it sounds
{music}

Make two edits from this day's material.

VLOG: the story of the day, {vlog_lo} to {vlog_hi} seconds (shorter if the day has little worth showing).
- Tell the day in the order it happened, and open with something that pulls a viewer in.
- When the traveller talks to the camera or narrates, keep those moments whole, in complete sentences, with sound "voice". They are the spine of a vlog. Speech in Hindi or any other language is fine.
- Between them use the best scenery, journey and people moments, 2 to 6 seconds each. Use sound "ambient" where the real sound adds something (a river, a market, chanting, laughter, wind on a pass), otherwise "music".
- Leave out shaky or blurred stretches, accidental footage (the ground, a pocket, a covered lens), near-duplicates and long dull stretches.
- Items marked favourite were picked by the traveller: include them.
- A few photos may be used as stills.
- On-screen text is optional and rare: at most 6 plain English words on a handful of shots where it truly helps. Name a place only if the item list names it.

CINEMATIC: a mood film, {cine_lo} to {cine_hi} seconds.
- No talking. Only the strongest images: landscape, light, weather, movement, faces, small details. 2 to 5 seconds a shot, about 10 to 20 shots.
- Order by feeling, not by the clock: begin wide and calm, build, and end on a quiet closing image.
- Sound is "music", or "ambient" where strong natural sound should sit under the music. No on-screen text.
- Choose music whose mood fits what this day looked like.

For every shot give the item id, start and end as reel times inside that item's reel range (for a photo, its reel range), the sound, the text (empty if none) and a note of what is on screen.
Also give a title for the day (2 to 5 words, specific to what happened, never a stock phrase such as "A day to remember"), a story of 2 to 3 plain sentences using only what you can see and hear, and a posting caption for each edit.
Write everything in English."""


def _table(rows) -> str:
    lines = []
    for r in rows:
        length = "photo" if r["kind"] == "photo" else f"{r['seconds']:.0f}s"
        if r["kind"] == "video" and r["shown"] < r["seconds"] - 1:
            length += f" (first {r['shown']:.0f}s on the reel)"
        height = f"{round(r['alt'], -1):,.0f} m" if r.get("alt") and r["alt"] > 300 else "-"
        notes = [n for n in ("favourite" if r["fav"] else "", "held upright" if r["vertical"] else "") if n]
        lines.append(f"{r['id']} | {reel.stamp(r['start'])}-{reel.stamp(r['end'])} | {r['time']} | {length} | "
                     f"{r.get('place') or '-'} | {height} | {', '.join(notes) or '-'}")
    return "\n".join(lines)


def _music_table(catalog, used) -> str:
    return "\n".join(
        f"{t['id']} | {t['use']} | {', '.join(t['moods'])} | {t['energy']} | {t['duration']:.0f}s | {t['description']}"
        + (" | used" if t["id"] in used else "") for t in catalog)


def brief(rows, catalog, used, day, vertical: bool) -> str:
    return BRIEF.format(
        about="one day of a ten-day trip to Sikkim, in the Indian Himalaya" if config.on_trip(day) else "one day",
        day_line=(f"Day {config.day_number(day)} of the trip, " if config.on_trip(day) else "") + f"{day:%A %-d %B %Y}",
        shape_line="upright 9:16 (for phones)" if vertical else "wide 16:9",
        items=_table(rows), music=_music_table(catalog, used),
        vlog_lo=config.VLOG_SECONDS[0], vlog_hi=config.VLOG_SECONDS[1],
        cine_lo=config.CINEMATIC_SECONDS[0], cine_hi=config.CINEMATIC_SECONDS[1])


def _processing(seconds: float) -> dict:
    """Keep one request within the free tier's size: fewer frames, then words instead of sound, as the reel grows."""
    sound = 32 if seconds * 32 < TOKEN_BUDGET * 0.6 else 4
    out = {"type": "static", "content_layers": ["frames", "audio" if sound == 32 else "transcript"]}
    fps = (TOKEN_BUDGET / seconds - sound) / 66
    if fps < 1:
        out["fps"] = round(max(0.15, fps), 2)
    return out


def _reply_text(reply) -> str:
    """The words of an answer, whether it came whole or as a stream of pieces."""
    if hasattr(reply, "output_text"):
        return reply.output_text or ""
    parts = []
    for event in reply:
        delta = getattr(event, "delta", None)
        if getattr(delta, "text", None) and getattr(delta, "type", "text") == "text":
            parts.append(delta.text)
    return "".join(parts)


# The same question asked in plainer and plainer ways. A request the service turns down as
# badly formed is retried the next way down, so one unsupported option cannot cost the AI edit.
# "keep" is whether Google may keep the request and answer for later retrieval (its default, for a day on the
# free tier). We ask it not to, and give that up last of all, only if asking is what gets the request refused.
WAYS = [
    {"stream": True, "processing": True, "schema": True, "keep": False},
    {"stream": False, "processing": True, "schema": True, "keep": False},
    {"stream": False, "processing": False, "schema": True, "keep": False},
    {"stream": False, "processing": False, "schema": False, "keep": False},
    {"stream": False, "processing": False, "schema": True, "keep": True},
    {"stream": False, "processing": False, "schema": False, "keep": True},
]


ASK_FOR = 30 * 60       # seconds for all the asking together: past that the plain edit is made, so a slow service cannot use up the night


def _ask(client, model: str, video: dict, seconds: float, prompt: str, way: dict, patience: float = 900) -> dict:
    part = dict(video, processing=_processing(seconds)) if way["processing"] else video
    request = {"model": model, "input": [part, {"type": "text", "text": prompt}], "timeout": int(patience)}
    if not way["keep"]:
        request["store"] = False
    if way["schema"]:
        request["response_format"] = {"type": "text", "mime_type": "application/json", "schema": PLAN}
    else:
        request["input"][1]["text"] += ("\n\nReply with one JSON object and nothing else, in exactly this shape:\n"
                                        + json.dumps(PLAN, separators=(",", ":")))
    text = _reply_text(client.interactions.create(stream=True, **request) if way["stream"]
                       else client.interactions.create(**request))
    plan = json.loads(text[text.index("{"):text.rindex("}") + 1])
    if not (plan["vlog"]["shots"] or plan["cinematic"]["shots"]):
        raise ValueError("the plan has no shots")
    return plan


def ask_gemini(key: str, reel_path, seconds: float, prompt: str, say=print, detail=None) -> tuple[dict | None, str]:
    """Upload the reel and ask each model in turn. Returns the plan, or None and a few words on why not.
    `say` gets one-line progress fit for a public log; `detail` gets an error's own words, which can quote the answer."""
    detail = detail or (lambda text: None)
    from google import genai
    client = genai.Client(api_key=key)
    uploaded, why = None, "no answer"
    ours = "files/reel-" + os.urandom(8).hex()      # a name of our own, so the reel can be removed even if the upload call ends badly
    try:
        try:
            uploaded = client.files.upload(file=str(reel_path), config={"name": ours})
        except Exception as error:
            if getattr(error, "code", None) != 400:
                raise
            detail(f"an upload under our own name was refused: {type(error).__name__}: {vault.clean(error)[:300]}")
            uploaded = client.files.upload(file=str(reel_path))
        waited = 0
        while not uploaded.state or uploaded.state.name != "ACTIVE":
            if uploaded.state and uploaded.state.name == "FAILED" or waited > 600:
                raise RuntimeError("Gemini could not read the reel")
            time.sleep(4)
            waited += 4
            uploaded = client.files.get(name=uploaded.name)
        video = {"type": "video", "uri": uploaded.uri, "mime_type": uploaded.mime_type}
        deadline = time.time() + ASK_FOR
        for model in MODELS:
            refused = True      # every answer from this model so far was "badly formed request" (400)
            for number, way in enumerate(WAYS, 1):
                left = deadline - time.time()
                if left < 60:
                    return None, "no answer in time"
                if way["keep"] and not refused:
                    break       # something else went wrong: that is no reason to stop asking Google not to keep the exchange
                try:
                    plan = _ask(client, model, video, seconds, prompt, way, min(900, left))
                    say(f"[director] {model} answered (way {number})")
                    return plan, ""
                except Exception as error:
                    status = getattr(error, "status_code", None) or getattr(error, "code", None)
                    refused = refused and status == 400
                    why = f"{model}: {type(error).__name__}" + (f" {status}" if isinstance(status, int) else "")
                    say(f"[director] {why}, way {number}")
                    detail(f"{model} way {number}: {type(error).__name__}: {vault.clean(error)[:1500]}")
                    if status in (401, 403):
                        return None, why            # the key itself is refused: no model will answer
                    if status == 404:
                        break                       # no such model: try the next
                    if status == 429 or (isinstance(status, int) and status >= 500):
                        time.sleep(40)              # busy or over the free limit: move on to the next model
                        break
        return None, why
    except Exception as error:
        say(f"[director] {type(error).__name__}")
        detail(f"upload or setup: {type(error).__name__}: {vault.clean(error)[:1500]}")
        return None, type(error).__name__
    finally:
        try:
            client.files.delete(name=uploaded.name if uploaded is not None else ours)     # do not leave the footage on Google's servers
        except Exception as error:                          # Google removes uploads by itself after two days
            status = getattr(error, "code", None)
            if uploaded is not None or status not in (403, 404):       # (no such file: the upload never arrived)
                detail(f"the reel could not be deleted from Google right away: {type(error).__name__} {status}")


def plain_plan(rows, day) -> dict:
    """The rule-based stand-in: steadiest moments in time order. Same shape as Gemini's answer."""
    clips = [r for r in rows if r["kind"] == "video" and r["seconds"] >= 1.5]
    photos = [r for r in rows if r["kind"] == "photo"]
    for clip in clips:
        clip["_scores"] = media.steadiness(clip["proxy"])
        clip["_rank"] = float(clip["_scores"].mean()) + (1.0 if clip["fav"] else 0.0)

    def shots(chosen, each, sound):
        out = []
        for clip in sorted(chosen, key=lambda c: c["start"]):
            a, b = media.best_window(clip["_scores"], each, min(clip["seconds"], clip["shown"]))
            out.append({"id": clip["id"], "start": clip["start"] + a, "end": clip["start"] + b,
                        "sound": sound, "text": "", "note": ""})
        return out

    hi = config.VLOG_SECONDS[1]
    each = max(2.5, min(7.0, hi * 0.9 / max(len(clips), 1)))
    keep = sorted(clips, key=lambda c: -c["_rank"])[:int(hi * 0.9 / each)]
    vlog = shots(keep, each, "ambient")
    for photo in photos[:: max(1, len(photos) // 6)][:6]:
        vlog.append({"id": photo["id"], "start": photo["start"], "end": photo["end"], "sound": "music", "text": "", "note": ""})
    vlog.sort(key=lambda s: s["start"])
    best = sorted(clips, key=lambda c: -c["_rank"])[:16]
    place = next((r["place"] for r in rows if r.get("place")), "")
    return {"title": place or config.day_label(day), "story": "",
            "vlog": {"music": "", "caption": "", "shots": vlog},
            "cinematic": {"music": "", "caption": "", "shots": shots(best, 3.4, "music")}}


# ---- turning a plan into something the renderer can trust ----

def _plain(value, limit: int) -> str:
    """Words from the AI, made fit to pass on. It has just watched footage that anyone could have put in front of
    the camera, so its words are kept to one line and a set length, and nothing in them is left for a chat app
    to turn into something to tap: no link, no bare web address or number address, no @name, no /command, no #tag,
    no phone or card number, and no character that cannot be seen (some of those turn a line around)."""
    text = str(value or "")[:4000]      # far more than is ever kept; an endless run of letters would only slow the patterns below
    text = "".join(ch if unicodedata.category(ch)[0] != "C" else " " for ch in text)
    text = " ".join(text.split())
    text = re.sub(r"\S*://\S*|\bwww\.\S*", "", text, flags=re.I)
    text = re.sub(r"(?<=\w)\.(?=[^\W\d_]{2})", ". ", text)
    text = re.sub(r"\d{1,3}(?:\.\d{1,3}){3}", " ", text)                    # 10.0.0.1: an address made of numbers opens too
    text = re.sub(r"\+?\d(?:[\s().-]*\d){6,}", " ", text)                   # seven digits or more, however they are spaced
    text = re.sub(r"@+(?=\w)|(?<!\w)[/#]+(?=\w)|\$+(?=[^\W\d_])|\+(?=\d)", "", text)
    return " ".join(text.split())[:limit].strip()


def _seconds(value) -> float | None:
    """A time from the plan as seconds, or None for anything that is not a plain, finite time."""
    try:
        if isinstance(value, bool):
            return None
        parts = [float(value)] if isinstance(value, (int, float)) else [float(p) for p in str(value).strip().split(":")]
        total = sum(n * 60 ** i for i, n in enumerate(reversed(parts)))
    except (ValueError, OverflowError):
        return None
    return total if math.isfinite(total) else None


def pick_music(wanted: str, use: str, catalog, used: list[str], seconds: float):
    by_id = {t["id"]: t for t in catalog}
    if wanted in by_id and by_id[wanted]["use"] == use and wanted not in used:
        return by_id[wanted]
    pool = [t for t in catalog if t["use"] == use]
    pool.sort(key=lambda t: (used.count(t["id"]), t["duration"] < seconds))      # least used first, long enough first
    return pool[0] if pool else None


def _fit(shots: list[dict], longest: float) -> None:
    """Bring an over-long edit down: shave the scenery first, then drop scenery from the middle, then trim speech."""
    for _ in range(400):
        if sum(s["dur"] for s in shots) <= longest:
            return
        scenery = [s for s in shots if s["sound"] != "voice" and s["dur"] > 2.0]
        if scenery:
            for s in scenery:
                s["dur"] = max(2.0, s["dur"] * 0.92)
            continue
        spare = [i for i, s in enumerate(shots) if 0 < i < len(shots) - 1 and s["sound"] != "voice" and not s["row"]["fav"]]
        if spare:
            del shots[spare[len(spare) // 2]]
            continue
        talk = max(shots, key=lambda s: s["dur"])
        if talk["dur"] <= 4.0:
            return
        talk["dur"] *= 0.92


def _on_the_beat(shots: list[dict], beats: list[float]) -> None:
    """Nudge each cut onto the nearest beat of the music when it is close and the clip has the footage."""
    clock = 0.0
    for shot in shots[:-1]:
        want = clock + shot["dur"]
        near = min(beats, key=lambda b: abs(b - want))
        new = near - clock
        if abs(near - want) <= 0.45 and new >= 1.5 and new - shot["dur"] <= shot["room"]:
            shot["dur"] = new
        clock += shot["dur"]


def resolve(plan: dict, rows: list[dict], catalog: list[dict], used: list[str], day) -> dict:
    """Check every shot against the real footage and return the two edits ready to render."""
    by_id = {r["id"]: r for r in rows}
    out = {"title": _plain(plan.get("title"), 60) or config.day_label(day), "story": _plain(plan.get("story"), 600)}
    for style, (shortest, longest) in (("vlog", config.VLOG_SECONDS), ("cinematic", config.CINEMATIC_SECONDS)):
        edit = plan.get(style) if isinstance(plan.get(style), dict) else {}
        listed = edit.get("shots") if isinstance(edit.get("shots"), list) else []
        shots, taken = [], []
        for raw in listed:
            if not isinstance(raw, dict):       # the plan is written by a model that has just watched footage: trust its shape no further than this
                continue
            t0, t1 = _seconds(raw.get("start")), _seconds(raw.get("end"))
            row = by_id.get(str(raw.get("id", "")).strip().upper())
            if row is None and t0 is not None:
                row = next((r for r in rows if r["start"] <= t0 < r["end"]), None)
            if row is None:
                continue
            sound = raw.get("sound") if raw.get("sound") in ("voice", "ambient", "music") else "music"
            if style == "cinematic" and sound == "voice":
                sound = "ambient"
            text = _plain(raw.get("text"), 80) if style == "vlog" else ""
            if len(text.split()) > 8:
                text = ""                       # a caption cut off mid-sentence is worse than none
            shot = {"row": row, "kind": row["kind"], "sound": sound, "text": text,
                    "note": _plain(raw.get("note"), 120), "room": 1e9}
            if row["kind"] == "photo":
                if any(prev is row for prev, _, _ in taken):
                    continue
                shot.update(dur=2.8 if style == "vlog" else 3.2, sound="music")
                taken.append((row, 0, 0))
            else:
                limit = min(row["seconds"], row["shown"])
                if t0 is None or not (row["start"] - 1.5 <= t0 <= row["end"] + 1.5):
                    a, b = media.best_window(media.steadiness(row["proxy"]), 4.0, limit)     # times made no sense
                else:
                    a = min(max(t0 - row["start"], 0.0), limit)
                    b = min(max((t1 if t1 is not None else t0 + 4) - row["start"], 0.0), limit)
                if b - a < 1.2:
                    b = min(limit, a + 3.0)
                    a = max(0.0, min(a, b - 3.0))
                if b - a < 0.8:
                    continue
                b = min(b, a + (25.0 if sound == "voice" else 6.5 if style == "vlog" else 5.5))
                if sound == "voice":
                    if "gaps" not in row:
                        row["gaps"] = media.quiet_gaps(row["proxy"], row["seconds"])
                    a, b = media.snap_to_gaps(a, b, row["gaps"], limit)
                elif limit > 3:
                    a, b = max(a, 0.3), min(b, limit - 0.3)
                if any(prev is row and min(b, pb) - max(a, pa) > 0.5 * (b - a) for prev, pa, pb in taken):
                    continue                                    # the same moment twice
                taken.append((row, a, b))
                shot.update(a=a, dur=b - a, room=max(0.0, limit - b - 0.2))
            shots.append(shot)
        if not shots:
            out[style] = None
            continue
        _fit(shots, longest)
        music = pick_music(str(edit.get("music") or ""), style, catalog, used, sum(s["dur"] for s in shots))
        if style == "cinematic" and music and music.get("beats"):
            _on_the_beat(shots, music["beats"])
        for shot in shots:
            shot["dur"] = max(1, round(shot["dur"] * config.FPS)) / config.FPS
        seconds = sum(s["dur"] for s in shots)
        out[style] = {"style": style, "shots": shots, "music": music, "seconds": seconds,
                      "caption": _plain(edit.get("caption"), 500), "thin": seconds < shortest}
    return out


def credit_line(track: dict | None) -> str | None:
    if not track:
        return None
    licence = {"CC-BY-4.0": "CC BY 4.0", "CC-BY-3.0": "CC BY 3.0", "CC0-1.0": "CC0"}.get(track["license"], track["license"])
    return f"Music: {track['title']} by {track['artist']} · {licence}"


def script_text(resolved: dict, day) -> list[str]:
    """The written scripts, one message per edit, for reading on the phone."""
    head = (f"{config.day_label(day)} · " if config.on_trip(day) else "") + f"{day:%a %-d %b}: {resolved['title']}"
    messages = [head + (f"\n\n{resolved['story']}" if resolved["story"] else "")]
    for style, label in (("vlog", "VLOG SCRIPT"), ("cinematic", "CINEMATIC SCRIPT")):
        edit = resolved.get(style)
        if not edit:
            continue
        lines = [f"{label} · {edit['seconds'] // 60:.0f}:{edit['seconds'] % 60:02.0f}"
                 + (f" · music: {edit['music']['title']}" if edit["music"] else "")]
        clock = 0.0
        for n, shot in enumerate(edit["shots"], 1):
            what = shot["note"] or ("photo" if shot["kind"] == "photo" else "clip")
            words = f' "{shot["text"]}"' if shot["text"] else ""
            lines.append(f"{n}. {reel.stamp(clock)} {what}{words} [{shot['sound']}, {shot['row']['name']}]")
            clock += shot["dur"]
        if edit["caption"]:
            lines.append(f"\nCaption to post:\n{edit['caption']}")
        if edit["music"] and edit["music"]["license"] != "CC0-1.0":
            lines.append(f"\nMusic credit to paste with it:\n{edit['music']['credit']}")
        messages.append("\n".join(lines)[:4000])
    return messages
