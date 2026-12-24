"""Which days a run decides to make, with iCloud, the store and Telegram replaced by stand-ins
and the video-making itself skipped. Runs in a second.

    .venv/bin/python tests/test_main.py
"""
import datetime as dt
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pipeline import config, icloud, main, vault  # noqa: E402

D = lambda d: dt.date(2026, 12, d)                                              # noqa: E731
store, said, made, calls = {}, [], [], []


def shot(name, day, kind="video", hour=10):
    return icloud.Shot(id=name, name=name, kind=kind, taken=dt.datetime.combine(day, dt.time(hour), config.TZ),
                       added=dt.datetime.now(dt.timezone.utc), size=1, favorite=False, lat=None, lon=None, alt=None)


class FakeDay:
    def __init__(self, day, shots, api, secrets, bot, state, work, since, dry=False):
        self.day, self.shots, self.state = day, shots, state

    def run(self):
        made.append((self.day.isoformat(), sorted(s.name for s in self.shots)))
        self.state["days"][self.day.isoformat()] = {"ids": sorted(s.id for s in self.shots), "made": 1, "title": "x"}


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
vault.store_get = lambda name, sealed=True: store.get(name)
vault.store_put = lambda name, data, sealed=True: store.__setitem__(name, data)
vault.store_delete = lambda name: store.pop(name, None)
vault.pack_dir = lambda folder: b"packed-session"
main.Day, main.Telegram = FakeDay, FakeBot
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
check("make 2 is trip day 2", run(["--mode", "make", "--day", "2"], D(28), late) == 0 and made == [("2026-12-26", ["b1"])])
check("make by date", run(["--mode", "make", "--day", "2026-12-20"], D(28), late) == 0 and made == [("2026-12-20", ["old"])])
check("make latest picks the newest day with footage", run(["--mode", "make", "--day", "latest"], D(24), [shot("x", D(20)), shot("y", D(22)), shot("z", D(22), "photo")]) == 0
      and made == [("2026-12-22", ["y", "z"])])
check("make latest with nothing says so", run(["--mode", "make", "--day", "latest"], D(24), []) == 0 and not made and any("last 30 days" in s for s in said))

check("the job switches itself off after the trip", run(["--mode", "nightly"], dt.date(2027, 1, 8), late) == 0 and calls == ["wind_down"] and not made)
check("still looks for late clips just after the trip", run(["--mode", "nightly"], dt.date(2027, 1, 6), late + [shot("j1", dt.date(2027, 1, 3))]) == 0 and made == [("2027-01-03", ["j1"])])

def needs_code(secrets, bot, session_dir): raise icloud.NeedsCode()
check("no code from the owner: says so and fails", run(["--mode", "nightly"], D(27), late, needs_code) == 1 and any("without a code" in s for s in said))

def broken(secrets, bot, session_dir): raise RuntimeError("boom https://example.com/secret-link")
check("a crash is reported without the link", run(["--mode", "nightly"], D(27), late, broken) == 1 and any("stopped early" in s and "<link>" in s and "example.com" not in s for s in said))

print("PROBLEMS:", problems or "none")
sys.exit(1 if problems else 0)
