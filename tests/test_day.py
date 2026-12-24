"""A whole day end to end with iCloud, Telegram and Gemini replaced by stand-ins:
gather small copies, build the reel, plan (rule-based), fetch originals, render, deliver.

    bash tests/make_clips.sh /tmp/clips && .venv/bin/python tests/test_day.py /tmp/clips /tmp/day
"""
import datetime as dt
import json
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

# Apple's small copy of a slo-mo clip has the slow motion baked in, so it runs four times as long as the original.
slow_small = clips.parent / "slow-small.mp4"
media.ffmpeg("-i", clips / "IMG_0004.MOV", "-vf", "setpts=4*PTS,fps=30,scale=640:-2", "-an", slow_small)


def fake_fetch(api, shot, version, dest):          # "iCloud" hands back the local file
    shutil.copy(slow_small if (shot.name, version) == ("IMG_0004.MOV", "thumb") else shot.asset, dest)
    return dest


class FakeBot:
    def __init__(self): self.said, self.videos = [], []
    def say(self, text): self.said.append(text)
    def video(self, path, caption, w, h, seconds): self.videos.append((path.name, caption, w, h, round(seconds, 1), path.stat().st_size))


saved, notes, cuts = [], [], []
real_render = render.render
icloud.fetch = fake_fetch
icloud.save_to_photos = lambda api, path, album=None: (saved.append((path.name, media.probe(path), path.stat().st_mtime)), "album")[1]
render.render = lambda cut, *a, **k: (cuts.append(cut), real_render(cut, *a, **k))[1]
main.note = notes.append
vault.store_get = lambda name, sealed=True: None       # no shape setting stored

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
print("PROBLEMS:", problems or "none")
sys.exit(1 if problems else 0)
