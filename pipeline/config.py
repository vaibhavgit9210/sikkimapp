"""Everything about the trip and the outputs that is a plain setting."""
import datetime as dt
import pathlib
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent

REPO = "vaibhavgit9210/sikkimapp"
WORKFLOW = "make.yml"
# The name the key has among the repository's Actions secrets. It has had this name only since the job was locked
# down (25 Dec 2026), so a re-run of any older run, with its looser rules, asks for the old name and gets nothing.
SECRET_NAME = "SIKKIM_VAULT_KEY"
WORKER_URL = "https://sikkimapp.vaibhavpro9210.workers.dev"

TZ = ZoneInfo("Asia/Kolkata")
TRIP_NAME = "Sikkim"
TRIP_START = dt.date(2026, 12, 25)
TRIP_END = dt.date(2027, 1, 3)
# Clips can reach iCloud days late on mountain networks, so keep looking a little after the trip.
LATE_DAYS = 3
# Videos made on request (the bot, the web button) in one day. The nightly one is on top of these.
MAKES_A_DAY = 6

FPS = 30
VLOG_SECONDS = (75, 170)       # shortest worth sending, longest
CINEMATIC_SECONDS = (35, 75)
TELEGRAM_MAX_BYTES = 49 * 1024 * 1024   # bots may send files up to 50 MB
PHOTOS_ALBUM = "Sikkim Vlogs"
DRIVE_FOLDER = "Sikkim Vlogs"

# A clip bigger than this is fetched as Apple's 720p copy instead of the original.
ORIGINAL_MAX_BYTES = 900 * 1024 * 1024
# ...and once a day's originals add up to this, the rest come as 720p too (the cloud machine's disk is small).
ORIGINALS_TOTAL_BYTES = 7 * 1024 ** 3


def day_number(day: dt.date) -> int:
    return (day - TRIP_START).days + 1


def on_trip(day: dt.date) -> bool:
    return TRIP_START <= day <= TRIP_END


def day_label(day: dt.date) -> str:
    """'Day 3' on the trip; a plain date for any other day (a test run before leaving)."""
    return f"Day {day_number(day)}" if on_trip(day) else f"{day:%-d %B}"


def shape(orientation: str) -> tuple[int, int]:
    return (1080, 1920) if orientation == "vertical" else (1920, 1080)
