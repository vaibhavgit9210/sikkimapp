"""A whole day end to end with iCloud, Telegram and Gemini replaced by stand-ins:
gather small copies, build the reel, plan (rule-based), fetch originals, render, deliver.

    bash tests/make_clips.sh /tmp/clips && .venv/bin/python tests/test_day.py /tmp/clips /tmp/day
"""
import datetime as dt
import json
import os
import pathlib
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pipeline import config, icloud, main, media, render, vault  # noqa: E402

clips, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
shutil.rmtree(out, ignore_errors=True)
day = config.TRIP_START + dt.timedelta(days=2)
lake, market = (27.3745, 88.7620, 3753.0), (27.3290, 88.6124, 1650.0)        # Tsomgo Lake, MG Marg
spots = {"IMG_0001.MOV": lake, "IMG_0002.MOV": lake, "IMG_0003.MOV": market, "IMG_0007.JPG": market}
# IMG_0005 gets no place from "iCloud": the file's own location tag (Rumtek Monastery) must be picked up.

shots = []
for n, path in enumerate(sorted(clips.glob("IMG_*"))):
    lat, lon, alt = spots.get(path.name, (None, None, None))
    shots.append(icloud.Shot(
        id=f"id{n:02d}xxxxxxxxxxxx", name=path.name, kind="photo" if path.suffix == ".JPG" else "video",
        taken=dt.datetime.combine(day, dt.time(9 + n, 15), config.TZ), added=dt.datetime.now(dt.timezone.utc),
        size=path.stat().st_size, favorite=n == 3, lat=lat, lon=lon, alt=alt, asset=path))

# A file with a camera's name that is not a video at all (anything can be saved into a photo library): it must be
# passed over, and the day made from the rest.
junk = clips.parent / "not-a-video" / "IMG_0666.MOV"
junk.parent.mkdir(exist_ok=True)
junk.write_bytes(b"\x00\x00\x00\x18ftypqt  " + os.urandom(200_000))
shots.append(icloud.Shot(id="id66xxxxxxxxxxxx", name=junk.name, kind="video", taken=dt.datetime.combine(day, dt.time(8, 5), config.TZ),
                         added=dt.datetime.now(dt.timezone.utc), size=junk.stat().st_size, favorite=True, lat=None, lon=None, alt=None, asset=junk))


def tags_of_place(path) -> list[str]:
    """Every tag in a file that says where it was shot."""
    raw = json.loads(media.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path]).stdout)
    tags = {**raw["format"].get("tags", {}), **{k: v for stream in raw["streams"] for k, v in stream.get("tags", {}).items()}}
    return [name for name in tags if "location" in name.lower() or "gps" in name.lower()]


# Apple's small copy of a slo-mo clip has the slow motion baked in, so it runs four times as long as the original.
slow_small = clips.parent / "slow-small.mp4"
media.ffmpeg("-i", clips / "IMG_0004.MOV", "-vf", "setpts=4*PTS,fps=30,scale=640:-2", "-an", slow_small)


def fake_fetch(api, shot, version, dest):          # "iCloud" hands back the local file
    shutil.copy(slow_small if (shot.name, version) == ("IMG_0004.MOV", "thumb") else shot.asset, dest)
    return dest


class FakeBot:
    def __init__(self): self.said, self.videos = [], []
    def say(self, text): self.said.append(text)
    def video(self, path, caption, w, h, seconds):
        self.videos.append((path.name, caption, w, h, round(seconds, 1), path.stat().st_size))
        placed.extend(tags_of_place(path))


saved, notes, cuts, placed, on_reel = [], [], [], [], []
real_render, real_reel = render.render, main.reel.build
icloud.fetch = fake_fetch
icloud.save_to_photos = lambda api, path, album=None: (saved.append((path.name, media.probe(path), path.stat().st_mtime)), placed.extend(tags_of_place(path)), "album")[2]
def watched_reel(*a, **k):
    reel_path, rows = real_reel(*a, **k)
    placed.extend(tags_of_place(reel_path))
    on_reel.extend(r["name"] for r in rows)
    return reel_path, rows
main.reel.build = watched_reel
render.render = lambda cut, *a, **k: (cuts.append(cut), real_render(cut, *a, **k))[1]
main.note = main.private_note = notes.append
vault.store_get = lambda name, sealed=True: None       # no shape setting stored
vault.store_put = vault.store_delete = lambda *a, **k: None     # and nothing here may reach the real store

bot, state = FakeBot(), {"days": {}, "music": []}
ok = main.Day(day, shots, None, {}, bot, state, out, None).run()

print("run returned:", ok)
for line in bot.said:
    print("SAY |", line.replace("\n", "\n    | "))
for v in bot.videos:
    print("VIDEO |", v)
print("saved to photos:", [(n, f"{i['width']}x{i['height']}", round(i["duration"], 1), f"{dt.datetime.fromtimestamp(m, config.TZ):%d %b %H:%M}") for n, i, m in saved])
print("state:", json.dumps(state)[:200])
used = [s for cut in cuts for s in cut["shots"]]
subs = sorted({s["sub"] for s in used if s.get("sub")})
slow = [(round(s["a"], 2), round(s["dur"], 2)) for s in used if s["row"]["name"] == "IMG_0004.MOV"]
print("place lines:", subs)
print("slo-mo shot (start, length):", slow)

problems = []
if not ok: problems.append("run failed")
if len(bot.videos) != 2 or len(saved) != 2: problems.append("expected two videos sent and two saved")
if any(size >= config.TELEGRAM_MAX_BYTES for *_, size in bot.videos): problems.append("small copy too big")
if any(abs(i["duration"] - v[4]) > 0.2 for (_, i, _), v in zip(saved, bot.videos)): problems.append("video length differs from the plan")
if any(dt.datetime.fromtimestamp(m, config.TZ).date() != day for *_, m in saved): problems.append("the saved video is not dated to its own day")
if not any("album Sikkim Vlogs" in s for s in bot.said): problems.append("the closing message does not say where the full copies are")
if day.isoformat() not in state["days"] or len(state["music"]) != 2: problems.append("state not recorded")
if not any("Rumtek Monastery" in s for s in subs): problems.append("the file's own location tag was not used")
if not any("Tsomgo Lake" in s or "MG Marg" in s for s in subs): problems.append("no place line from the iCloud location")
if not slow or any(a > 2.4 or d < 0.5 for a, d in slow): problems.append("slo-mo clip not mapped onto the original's clock")
if any("failed" in s or "wrong" in s for s in bot.said): problems.append("a failure message was sent")
if junk.name in on_reel or any(s["row"]["name"] == junk.name for s in used): problems.append("the file that is not a video was used")
if len(on_reel) != len(shots) - 1: problems.append("the reel does not hold every readable file of the day")
if not tags_of_place(clips / "IMG_0005.MOV"): problems.append("the test clip that should carry a location tag has none (the check below would prove nothing)")
if placed: problems.append(f"a location tag left the job in the reel or a finished video: {placed}")
print("PROBLEMS:", problems or "none")
sys.exit(1 if problems else 0)
