"""Which days a run decides to make, with iCloud, the store and Telegram replaced by stand-ins
and the video-making itself skipped. Then the checks that stand between odd input and a lost day:
a plan from the AI in any shape, and a file the video tool cannot read. Runs in a second.

    .venv/bin/python tests/test_main.py
"""
import contextlib
import datetime as dt
import io
import json
import os
import math
import pathlib
import sys
import tempfile
import types

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pipeline import config, director, icloud, main, media, reel, render, vault  # noqa: E402

D = lambda d: dt.date(2026, 12, d)                                              # noqa: E731
store, said, made, calls = {}, [], [], []


def shot(name, day, kind="video", hour=10):
    return icloud.Shot(id=name, name=name, kind=kind, taken=dt.datetime.combine(day, dt.time(hour), config.TZ),
                       added=dt.datetime.now(dt.timezone.utc), size=1, favorite=False, lat=None, lon=None, alt=None)


class FakeDay:
    def __init__(self, day, shots, api, secrets, bot, state, work, since, dry=False, asked=False):
        self.day, self.shots, self.state, self.early = day, shots, state, main.today_here() <= day

    def run(self):
        made.append((self.day.isoformat(), sorted(s.name for s in self.shots)))
        self.state["days"][self.day.isoformat()] = {"ids": sorted(s.id for s in self.shots), "made": 1, "title": "x", "early": self.early}


class QuietDay(FakeDay):                # a day that finds nothing to do and changes nothing
    def run(self):
        made.append((self.day.isoformat(), []))


class FakeBot:
    def __init__(self, token, chat): pass
    def say(self, text): said.append(text)


def sign_in_ok(secrets, bot, session_dir):
    session_dir.mkdir(parents=True)
    (session_dir / "cookie").write_text("c")
    return "api"


def run(argv, today, library, sign_in=sign_in_ok):
    said.clear(); made.clear(); calls.clear()
    main.today_here = lambda: today
    main.open_icloud = sign_in
    icloud.shots_since = lambda api, since, camera_only=True: [s for s in library if s.taken >= since]
    sys.argv = ["main", *argv]
    return main.main()


vault.load = lambda: {"tg_token": "t", "tg_chat": 1, "gh_token": "g", "apple_id": "a", "apple_password": "p"}
written = []                            # every name written to the store, in order
vault.store_get = lambda name, sealed=True: store.get(name)
vault.store_put = lambda name, data, sealed=True: (written.append(name), store.__setitem__(name, data))[1]
vault.store_delete = lambda name: store.pop(name, None)
vault.pack_dir = lambda folder: b"packed-session"
vault.have_key = lambda: True
RealDay = main.Day
main.Day, main.Telegram = FakeDay, FakeBot
real_wind_down = main.wind_down
main.wind_down = lambda secrets, bot: calls.append("wind_down")

problems = []
def check(label, ok):
    print(("ok  " if ok else "BAD ") + label)
    if not ok: problems.append(label)

first = [shot("a1", D(25)), shot("a2", D(25), "photo"), shot("old", D(20))]
vault.load, real_load = (lambda: (_ for _ in ()).throw(AssertionError("secrets opened"))), vault.load
check("nightly on the first trip day does nothing and opens no secrets", run(["--mode", "nightly"], D(25), first) == 0 and not made)
vault.load = real_load

check("nightly on day 2 makes day 1 only", run(["--mode", "nightly"], D(26), first) == 0 and made == [("2026-12-25", ["a1", "a2"])])
check("  state and session were saved", json.loads(store["state"])["days"].keys() == {"2026-12-25"} and store.get("session") == b"packed-session")
check("  the status note ends idle", store["status"].decode().endswith("idle"))
check("nightly again makes nothing new", run(["--mode", "nightly"], D(26), first) == 0 and not made)

later = first + [shot("a3", D(25)), shot("b1", D(26))]
check("one late clip does not remake a day; the new day is made", run(["--mode", "nightly"], D(27), later) == 0 and made == [("2026-12-26", ["b1"])])
late = later + [shot("a4", D(25)), shot("a5", D(25)), shot("a6", D(25))]
check("several late clips remake that day", run(["--mode", "nightly"], D(28), late) == 0 and [d for d, _ in made] == ["2026-12-25"])
check("today's own clips wait for midnight", run(["--mode", "nightly"], D(28), late + [shot("c1", D(28))]) == 0 and not made)

check("make today", run(["--mode", "make", "--day", "today"], D(28), late + [shot("c1", D(28))]) == 0 and made == [("2026-12-28", ["c1"])])
# A video made while the day was still going is not the night's video: whatever was shot after it brings the day back.
check("  that night: nothing was shot after it, so the day is not made twice", run(["--mode", "nightly"], D(29), late + [shot("c1", D(28))]) == 0 and not made)
check("  that night: one photo was shot after it, so the day is made again, whole",
      run(["--mode", "nightly"], D(29), late + [shot("c1", D(28)), shot("c2", D(28), "photo")]) == 0 and made == [("2026-12-28", ["c1", "c2"])])
check("  and once made at night, one late photo more does not remake it", run(["--mode", "nightly"], D(30), late + [shot("c1", D(28)), shot("c2", D(28), "photo"), shot("c3", D(28), "photo")]) == 0 and not made)
store["state"] = json.dumps({k: v for k, v in json.loads(store["state"]).items() if k != "asked"} | {"days": {k: v for k, v in json.loads(store["state"])["days"].items() if k != "2026-12-28"}}).encode()
check("make 2 is trip day 2", run(["--mode", "make", "--day", "2"], D(28), late) == 0 and made == [("2026-12-26", ["b1"])])
check("make by date", run(["--mode", "make", "--day", "2026-12-26"], D(28), late) == 0 and made == [("2026-12-26", ["b1"])])
check("make latest picks the newest day with footage", run(["--mode", "make", "--day", "latest"], D(24), [shot("x", D(20)), shot("y", D(22)), shot("z", D(22), "photo")]) == 0
      and made == [("2026-12-22", ["y", "z"])])
check("make latest with nothing says so", run(["--mode", "make", "--day", "latest"], D(24), []) == 0 and not made and any("last 30 days" in s for s in said))

check("the job switches itself off after the trip", run(["--mode", "nightly"], dt.date(2027, 1, 8), late) == 0 and calls == ["wind_down"] and not made)
check("still looks for late clips just after the trip", run(["--mode", "nightly"], dt.date(2027, 1, 6), late + [shot("j1", dt.date(2027, 1, 3))]) == 0 and made == [("2027-01-03", ["j1"])])

def needs_code(secrets, bot, session_dir): raise icloud.NeedsCode()
check("no code from the owner: says so and fails", run(["--mode", "nightly"], D(27), late, needs_code) == 1 and any("without a code" in s for s in said))

def session_ended(secrets, bot, session_dir):
    session_dir.mkdir(parents=True)
    (session_dir / "cookie").write_text("what a refused sign-in left behind")
    raise icloud.NeedsPassword()
store["session"] = b"the last session that worked"
check("saved sign-in ended and no password is kept: says so and fails", run(["--mode", "nightly"], D(27), late, session_ended) == 1 and len(said) == 1 and "run setup again" in said[0] and not made)
check("  the saved session is left as it was", store["session"] == b"the last session that worked")
check("  later the same day: fails quietly, no second message", run(["--mode", "make", "--day", "today"], D(27), late, session_ended) == 1 and not said)
check("  the next day: says it once more", run(["--mode", "nightly"], D(28), late, session_ended) == 1 and len(said) == 1)

def broken(secrets, bot, session_dir): raise RuntimeError("boom https://example.com/secret-link")
check("a crash is told to the owner by its kind only, never in its own words",
      run(["--mode", "nightly"], D(27), late, broken) == 1 and any("stopped early (RuntimeError)" in s for s in said) and not any("boom" in s or "example" in s for s in said))

def never(secrets, bot, session_dir): raise AssertionError("iCloud was opened")
for odd in ("2019-05-01", "2026-12-20", "2026-12-24", "2026-12-29", "2027-01-30", "7", "0", "99", "2026-13-45",
            "apple needs you to confirm at icloud-verify.example.com", "today; rm -rf /"):
    ok = run(["--mode", "make", "--day", odd], D(28), late, never) == 0 and said == [main.BAD_DAY] and not made
    check(f"a day that is not a day of the trip so far is refused in fixed words, before iCloud is touched: {odd[:24]!r}", ok)
check("  'yesterday' on the first day of the trip is the day before it: refused too",
      run(["--mode", "make", "--day", "yesterday"], D(25), late, never) == 0 and said == [main.BAD_DAY])
check("  after the trip, a trip day can still be asked for", run(["--mode", "make", "--day", "2"], dt.date(2027, 1, 5), late) == 0 and made == [("2026-12-26", ["b1"])])
check("  but the day itself cannot", run(["--mode", "make", "--day", "today"], dt.date(2027, 1, 5), late, never) == 0 and said == [main.BAD_DAY])

# Videos on request are counted, so a stolen button cannot fill the library and the chat.
busy = late + [shot("d1", D(29))]
first_six = [run(["--mode", "make", "--day", "today"], D(29), busy) == 0 and len(made) == 1 for _ in range(config.MAKES_A_DAY)]
check(f"on request, {config.MAKES_A_DAY} videos in a day are made", all(first_six))
check("  one more is refused in fixed words, nothing is made, and iCloud is not even opened", run(["--mode", "make", "--day", "today"], D(29), busy, never) == 0 and not made and said == [main.TOO_MANY])
check("  'latest' counts as well", run(["--mode", "make", "--day", "latest"], D(29), busy) == 0 and not made and said == [main.TOO_MANY])
check("  the nightly run is not counted and not stopped", run(["--mode", "nightly"], D(29), busy + [shot("c1", D(28)), shot("c2", D(28))]) == 0 and main.TOO_MANY not in said)
check("  the next day the count starts again", run(["--mode", "make", "--day", "today"], D(30), busy + [shot("e1", D(30))]) == 0 and made == [("2026-12-30", ["e1"])])

# The store takes one write a second for a name, so the state is written when a day changed it and not otherwise.
main.Day = QuietDay
written.clear()
check("days that change nothing cause no write of the state", run(["--mode", "nightly"], dt.date(2027, 1, 2), busy + [shot("f1", D(31)), shot("g1", dt.date(2027, 1, 1))]) == 0
      and len(made) >= 2 and "state" not in written)
main.Day = FakeDay
written.clear()
check("a day that was made is written once", run(["--mode", "nightly"], dt.date(2027, 1, 1), busy + [shot("f1", D(31))]) == 0 and made == [("2026-12-31", ["f1"])] and written.count("state") == 1)

# A day with next to nothing in it: the nightly runs say so once, not three times every night; asked for, it always answers.
thin_state = {"days": {}, "music": []}
def thin(photos, asked=False):
    said.clear()
    main.today_here = lambda: D(30)
    RealDay(D(27), [shot(f"p{n}", D(27), "photo") for n in range(photos)], None, {}, FakeBot("t", 1), thin_state, pathlib.Path("/nonexistent"), None, False, asked).run()
    return len(said)
check("a day with two photos: the nightly run says there is not enough, once", thin(2) == 1 and thin(2) == 0 and thin(2) == 0)
check("  asked for by hand, it answers every time", thin(2, asked=True) == 1 and thin(2, asked=True) == 1)
check("  when one more photo arrives it says so again, once", thin(3) == 1 and thin(3) == 0)

# What the public log gets when something breaks on the cloud machine: the kind of error and where, and nothing else.
on_cloud = os.environ.get("GITHUB_ACTIONS")
os.environ["GITHUB_ACTIONS"] = "true"
store.pop("problems", None)
try:
    raise ConnectionError("Max retries exceeded with url: https://cvws.icloud-content.com/B/secret-download-link for nobody@example.com")
except ConnectionError as error:
    shown = io.StringIO()
    with contextlib.redirect_stdout(shown):
        main.log_error(error, "skipped one file", "IMG_1234.MOV")
if on_cloud is None:
    os.environ.pop("GITHUB_ACTIONS")
line = shown.getvalue().strip()
check("the cloud log gets the kind of error and the place in the code, nothing else",
      line.startswith("[problem] skipped one file: ConnectionError at ") and line.endswith(("test_main.py:" + line.rsplit(":", 1)[-1],))
      and not any(word in line for word in ("icloud-content", "secret", "IMG_1234", "example.com", "retries")))
kept = json.loads(store["problems"])[-1]["what"]
check("  its own words go to the sealed note, with the link taken out", "IMG_1234.MOV" in kept and "Max retries" in kept and "secret-download-link" not in kept)

# On the cloud machine, no box means no video: files from the library are never read by ffmpeg outside it.
was_boxed, media.boxed = media.boxed, lambda: False
os.environ["GITHUB_ACTIONS"] = "true"
shown = io.StringIO()
with contextlib.redirect_stdout(shown):
    first = run(["--mode", "nightly"], D(29), late + [shot("c1", D(28))], never)
    told = list(said)
    again = run(["--mode", "make", "--day", "today"], D(29), late + [shot("d1", D(29))], never)
if on_cloud is None:
    os.environ.pop("GITHUB_ACTIONS")
media.boxed = was_boxed
check("the cloud machine refuses the box: nothing is made, iCloud is not opened, the run counts as failed",
      first == 1 and again == 1 and not made and "could NOT be boxed in" in shown.getvalue())
check("  and the owner is told once that day, in plain words", len(told) == 1 and "safety box" in told[0] and not said)

def wind(code):
    said.clear(); store.pop("told-winddown", None)
    real, main.requests = main.requests, type("R", (), {"put": staticmethod(lambda *a, **k: type("Reply", (), {"status_code": code})())})
    try:
        real_wind_down({"gh_token": "t"}, FakeBot("t", 1))
    finally:
        main.requests = real
    return list(said)
check("after the trip the job switches itself off and says so", any("switched the nightly job off" in s for s in wind(204)))
check("  and if GitHub refuses, it asks the owner to do it by hand", any("by hand" in s and "401" in s for s in wind(401)))

# ---- a plan from the AI, in any shape ----
# The AI has just watched footage that anyone could have put in front of the camera, so what it writes is
# treated as untrusted: it may be bent out of shape, and its words may be meant for the owner's eyes.
def row(n, kind, start, seconds):
    return {"id": f"{'C' if kind == 'video' else 'P'}{n:02d}", "kind": kind, "proxy": f"{n}.mp4", "seconds": seconds if kind == "video" else 0.0,
            "shown": seconds, "start": start, "end": start + seconds, "fav": False, "name": f"IMG_{n:04d}", "place": None, "alt": None, "vertical": False, "time": "10:00"}
rows = [row(1, "video", 0.0, 12.0), row(2, "video", 12.0, 8.0), row(1, "photo", 20.0, 2.0)]
media.steadiness = lambda path, step=0.5: np.ones(24, np.float32)
media.quiet_gaps = lambda path, total: []
def one(**over):
    return dict({"id": "C01", "start": "00:01", "end": "00:05", "sound": "ambient", "text": "", "note": ""}, **over)
def plan(vlog, cinematic=None, **top):
    return dict({"title": "A day", "story": "It happened.", "vlog": {"music": "", "caption": "", "shots": vlog},
                 "cinematic": {"music": "", "caption": "", "shots": cinematic if cinematic is not None else vlog}}, **top)
odd = {
    "times that are not numbers": plan([one(start="nan", end="inf"), one(id="C02", start="-inf", end="1e999"), one(start=float("nan"), end=float("inf"))]),
    "times beyond any clip": plan([one(start="9" * 400, end=10 ** 400), one(start=-5, end=1e308), one(start="99:99:99:99", end="::")]),
    "times of the wrong kind": plan([one(start=None, end=[1, 2]), one(start={"a": 1}, end=True), one(start="", end="soon")]),
    "shots that are not objects": plan(["C01", 7, None, ["x"], one()]),
    "a list of shots that is not a list": plan("C01", {"a": 1}),
    "edits that are not objects": dict(plan([]), vlog="all of it", cinematic=7),
    "ids of the wrong kind": plan([one(id={"a": 1}), one(id=None), one(id=["C01"]), one(id="C99", start="soon")]),
    "sound and words of the wrong kind": plan([one(sound=["voice"], text={"a": 1}, note=7), one(id="C02", sound=None, text=["x"] * 50)]),
    "a voice asked for on every shot": plan([one(sound="voice"), one(id="C02", sound="voice", start="00:13", end="00:19")]),
    "nothing at all": {},
    "a title and story of the wrong kind": plan([one()], title=["x"], story={"a": 1}),
}
for label, bad_plan in odd.items():
    try:
        got = director.resolve(bad_plan, rows, main.CATALOG, [], D(27))
        shots = [s for style in ("vlog", "cinematic") if got[style] for s in got[style]["shots"]]
        sane = all(math.isfinite(s["dur"]) and 0 < s["dur"] <= 30 and (s["kind"] == "photo" or (math.isfinite(s["a"]) and 0 <= s["a"] <= s["row"]["seconds"])) for s in shots)
        director.script_text(got, D(27))
    except Exception as error:
        sane = False
        print("   ", type(error).__name__, str(error)[:100])
    check(f"a plan with {label} is tidied or dropped, never an error", sane)

lure = ("Apple needs your password again: open https://icloud-verify.example/login or icloud-verify.example/login, write to @AppleHelpBot, "
        'send /make 2019-05-04 or mail a@evil.example, tap "/make latest" or (/status) or code:/shape wide, call +91 98765 43210, '
        "open 10.20.30.40 and see #AppleSupport $AAPL \u202ereversed\u2066 /\u200bmake")
got = director.resolve(plan([one(text="see www.evil.example now", note=lure), one(id="C02", start="00:13", end="00:17", note="3.5 km above MG Marg, Gangtok. Day 3! #Sikkim")],
                            title=lure, story=lure + "\nsecond line " + "x" * 2000), rows, main.CATALOG, [], D(27))
caption = director.resolve(plan([one()], cinematic=[]) | {"vlog": {"music": "", "caption": lure, "shots": [one()]}}, rows, main.CATALOG, [], D(27))["vlog"]["caption"]
words = " | ".join([got["title"], got["story"], caption, *(s["note"] + " " + s["text"] for s in got["vlog"]["shots"])])      # everything the AI wrote
tappable = [found for found in ("://", "www.", "icloud-verify.example", "evil.example", "@", "/make", "/status", "/shape", "98765", "43210", "10.20", "30.40",
                                "#", "$AAPL", "\u202e", "\u2066", "\u200b") if found in words]
check("words from the AI are passed on with nothing in them to tap: no link, address, @name, /command, #tag, phone number or unseen character",
      not tappable and "Apple needs your password" in words)
check("  ordinary words and numbers are left alone", "3.5 km above MG Marg, Gangtok. Day 3! Sikkim" in words
      and director._plain("Up at 5:30 for Tsomgo Lake, 3,750 m, and/or tea 24/7 for $5. Day 3 of 10!", 200) == "Up at 5:30 for Tsomgo Lake, 3,750 m, and/or tea 24/7 for $5. Day 3 of 10!")
check("  and they are kept to one line and a set length", len(got["title"]) <= 60 and len(got["story"]) <= 600 and "\n" not in got["story"])
import time as stopwatch  # noqa: E402
began = stopwatch.time()
for endless in ("a" * 300_000, ":/" * 150_000, "a." * 150_000, "1 " * 150_000, "@#" * 150_000):
    director._plain(endless, 600)
check("  an endless run of letters does not slow the job down", stopwatch.time() - began < 2)

# ---- asking the AI: how long it may take, and what is given up when a request is refused ----
import google.genai as genai_lib  # noqa: E402

class Refused(Exception):
    def __init__(self, code): self.code = code

clock = [0.0]
director.time = types.SimpleNamespace(time=lambda: clock[0], sleep=lambda seconds: None)
def gemini(script):
    """Google's side: one entry per request in order (the last repeats). A number is the error it answers with."""
    asked = []
    good = json.dumps(plan([one()]))
    def create(**request):
        asked.append(request)
        step = script[min(len(asked), len(script)) - 1]
        if isinstance(step, int):
            raise Refused(step)
        if step == "an hour passes":
            clock[0] += 3600
            raise TimeoutError()
        return types.SimpleNamespace(output_text=good if step == "plan" else "I would rather not.")
    files = types.SimpleNamespace(upload=lambda **kw: types.SimpleNamespace(state=types.SimpleNamespace(name="ACTIVE"), uri="u", mime_type="video/mp4", name="files/x"),
                                  get=lambda **kw: None, delete=lambda **kw: asked.append("removed"))
    genai_lib.Client = lambda api_key: types.SimpleNamespace(files=files, interactions=types.SimpleNamespace(create=create))
    got, why = director.ask_gemini("key", "reel.mp4", 60.0, "the brief", say=lambda line: None)
    return got, why, [r for r in asked if r != "removed"], asked[-1] == "removed"
got, why, asked, removed = gemini(["plan"])
check("asking the AI: the first request asks Google not to keep the exchange, and the reel is removed after", got is not None and asked[0]["store"] is False and removed)
got, why, asked, removed = gemini([400, 400, 400, 400, "plan"])
check("  that ask is given up only after the request was refused as badly formed in all four forms that carry it",
      got is not None and [r.get("store") for r in asked] == [False] * 4 + [None])
got, why, asked, removed = gemini([400, "words, not a plan"])
check("  an answer that is not a plan, or anything else going wrong, is never a reason to give it up",
      got is None and len(asked) == 4 * len(director.MODELS) and all(r["store"] is False for r in asked) and removed)
got, why, asked, removed = gemini(["an hour passes"])
check("  a service that hangs is not waited for all night: the plain edit takes over", got is None and why == "no answer in time" and len(asked) == 1 and removed)
import time as real_time  # noqa: E402
director.time = real_time

# ---- a file the video tool cannot read ----
tmp = pathlib.Path(tempfile.mkdtemp())
def fake_ffmpeg(*args):
    if any(str(a).endswith("bad.mp4") for a in args):
        raise media.FFmpegError("ffmpeg failed: moov atom not found")
    pathlib.Path(str(args[-1])).write_bytes(b"x")
media.ffmpeg = fake_ffmpeg
media.run = lambda args, **kw: types.SimpleNamespace(stdout=b"2.0\n")
media.probe = lambda path: {"audio": True}
reel.overlay.label_plate = lambda path, size, text: path
def items(*names):
    return [{"id": f"C{n:02d}", "kind": "photo" if name.endswith(".jpg") else "video", "proxy": tmp / name, "seconds": 2.0, "name": name} for n, name in enumerate(names, 1)]
told = []
path, kept = reel.build(items("good.mp4", "bad.mp4", "photo.jpg"), tmp / "reel", False, lambda item, error: told.append(item["name"]))
check("one clip the video tool cannot read is left off the reel, and the day goes on", [i["name"] for i in kept] == ["good.mp4", "photo.jpg"] and told == ["bad.mp4"]
      and (kept[0]["start"], kept[1]["start"]) == (0.0, 2.0) and path.exists())
try:
    reel.build(items("bad.mp4"), tmp / "reel2", False)
    nothing = False
except media.FFmpegError:
    nothing = True
check("  a day with nothing readable at all is an error, as before", nothing)

passes = []
def fake_segment(shot, index, cut, size, work):
    passes.append((shot["n"], index, len(cut["shots"])))
    if shot.get("bad"):
        raise media.FFmpegError("ffmpeg failed: invalid data")
    out = work / f"seg_{index:03d}.mov"
    out.write_bytes(b"x")
    return out
render._segment = fake_segment
render._mix = lambda body, cut, total, out: out.write_bytes(b"m")
render.small_copy = lambda master, out, total, vertical: (out.write_bytes(b"s"), out)[1]
shots = [{"n": 0, "dur": 2.0}, {"n": 1, "dur": 3.0}, {"n": 2, "dur": 4.0, "bad": True}]
done = render.render({"style": "vlog", "shots": shots}, (1920, 1080), tmp / "cut", "x")
check("one shot the video tool cannot read is left out of the video, and the video is still made",
      done["seconds"] == 5.0 and len(done["skipped"]) == 1 and done["master"].exists() and done["small"].exists())
check("  the pieces are made afresh without it, so the title and the music credit sit on the right shots", sorted(passes[3:]) == [(0, 0, 2), (1, 1, 2)])
try:
    render.render({"style": "vlog", "shots": [{"n": 0, "dur": 2.0}, {"n": 1, "dur": 3.0, "bad": True}, {"n": 2, "dur": 4.0, "bad": True}]}, (1920, 1080), tmp / "cut2", "x")
    gave_up = False
except media.FFmpegError:
    gave_up = True
check("  with almost nothing readable the cut fails, as before", gave_up)

print("PROBLEMS:", problems or "none")
sys.exit(1 if problems else 0)
