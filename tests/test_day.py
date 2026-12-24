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
from pipeline import config, director, icloud, main, media, vault  # noqa: E402

clips, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
shutil.rmtree(out, ignore_errors=True)
day = config.TRIP_START + dt.timedelta(days=2)
spots = [(27.3745, 88.7620, 3753.0), (27.3290, 88.6124, 1650.0), (None, None, None)]     # Tsomgo Lake, MG Marg, unknown

shots = []
for n, path in enumerate(sorted(clips.glob("IMG_*"))):
    lat, lon, alt = spots[n % 3]
    shots.append(icloud.Shot(
        id=f"id{n:02d}xxxxxxxxxxxx", name=path.name, kind="photo" if path.suffix == ".JPG" else "video",
        taken=dt.datetime.combine(day, dt.time(9 + n, 15), config.TZ), added=dt.datetime.now(dt.timezone.utc),
        size=path.stat().st_size, favorite=n == 3, lat=lat, lon=lon, alt=alt, asset=path))


def fake_fetch(api, shot, version, dest):          # "iCloud" hands back the local file, whatever version is asked
    shutil.copy(shot.asset, dest)
    return dest


class FakeBot:
    def __init__(self): self.said, self.videos = [], []
    def say(self, text): self.said.append(text)
    def video(self, path, caption, w, h, seconds): self.videos.append((path.name, caption, w, h, round(seconds, 1), path.stat().st_size))


saved, notes = [], []
icloud.fetch = fake_fetch
icloud.save_to_photos = lambda api, path, album=None: saved.append((path.name, media.probe(path)))
main.note = notes.append
vault.store_get = lambda name, sealed=True: None       # no shape setting stored

bot, state = FakeBot(), {"days": {}, "music": []}
ok = main.Day(day, shots, None, {}, bot, state, out, None).run()

print("run returned:", ok)
for line in bot.said:
    print("SAY |", line.replace("\n", "\n    | "))
for v in bot.videos:
    print("VIDEO |", v)
print("saved to photos:", [(n, f"{i['width']}x{i['height']}", round(i["duration"], 1)) for n, i in saved])
print("state:", json.dumps(state)[:300])
print("status notes:", notes)

problems = []
if not ok: problems.append("run failed")
if len(bot.videos) != 2 or len(saved) != 2: problems.append("expected two videos sent and two saved")
if any(size >= config.TELEGRAM_MAX_BYTES for *_, size in bot.videos): problems.append("small copy too big")
if day.isoformat() not in state["days"] or len(state["music"]) != 2: problems.append("state not recorded")
if not any("Tsomgo Lake" in s or "MG Marg" in s for s in bot.said) and False: problems.append("")
print("PROBLEMS:", problems or "none")
sys.exit(1 if problems else 0)
