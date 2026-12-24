"""ffmpeg and ffprobe: read what a file is, and measure where a clip is steady.

ffmpeg is the one part of this app that reads files exactly as they sit in the photo library, and a
library also holds whatever was sent to the phone and saved. It is a very large program, and a file
made to take such a program over is an old trick. So on the cloud machine every ffmpeg and ffprobe
command runs boxed in: as a user that owns nothing, with no network, no view of other programs, no
way to become anyone else, and one folder of its own to write its result into. Taken over, it could
spoil that day's video and nothing more: it cannot read the key or the iCloud sign-in, and it has
nowhere to send anything.
"""
import functools
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile

import numpy as np

from . import config


class FFmpegError(RuntimeError):
    pass


# No single ffmpeg command here should need anything like this long; one that does is stuck.
PATIENCE = float(os.environ.get("FFMPEG_TIMEOUT", 900))
# What a child program is told about its surroundings: where programs are, and nothing else.
PLAIN = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/"), "LANG": "C.UTF-8"}
NOBODY = "65534"
# sudo -> a private network (none), process list (its own) and /run (empty: no system services to ask
# favours of) -> give up root for good -> a clean environment -> the command, under its own time limit.
BOX = ["sudo", "-n", "unshare", "--net", "--pid", "--fork", "--kill-child", "--mount-proc", "--", "sh", "-c",
       "mount -t tmpfs -o mode=755 none /run && exec setpriv --reuid=" + NOBODY + " --regid=" + NOBODY +
       ' --clear-groups --no-new-privs -- env -i PATH=/usr/bin:/bin HOME=/nonexistent LANG=C.UTF-8 "$@"', "box"]
box_note = ""       # why the box could not be used, when it could not
# Two proofs that nothing can leave the box, either of which is enough. It has no network device but its own
# loopback: this is what GitHub's machine shows. Or it has not one route out, for either kind of address: this
# would still hold on a machine whose kernel adds an unused tunnel device to every new network. No box means
# no video, so a wrong no here would cost every night; and a change here is proven only by the test run on
# GitHub (this Mac has no box).
ONLY_LO = 'test "$(grep -c : /proc/net/dev)" = 1'
NO_ROUTE = 'test "$(wc -l < /proc/net/route)" -le 1 && ! grep -qv " lo$" /proc/net/ipv6_route'


def _boxed_ok() -> bool:
    """Try the box once, and check that it really shuts things out, not only that it starts."""
    global box_note
    private = pathlib.Path(tempfile.mkdtemp(prefix="sikkim-probe-"))        # only this user can enter: stands for the secrets
    (private / "secret").write_text("x")
    checks = (f'test "$(id -u)" = {NOBODY} && ! cat "$1" 2>/dev/null '
              f"&& {{ {ONLY_LO} || {{ {NO_ROUTE}; }}; }} 2>/dev/null "
              "&& ! ls /run/* >/dev/null 2>&1 && ! sudo -n true 2>/dev/null && ffmpeg -version >/dev/null")
    try:
        for attempt in range(2):        # a second try, so that one slow start of the machine is not taken for a refusal
            try:
                done = subprocess.run([*BOX, "timeout", "30", "sh", "-c", checks, "probe", str(private / "secret")],
                                      capture_output=True, timeout=60, env=PLAIN, cwd="/")
                box_note = "" if done.returncode == 0 else f"exit {done.returncode}: {done.stderr.decode(errors='replace')[-300:]}"
            except Exception as error:
                box_note = type(error).__name__
            if not box_note:
                break
    finally:
        shutil.rmtree(private, ignore_errors=True)
    return not box_note


@functools.cache
def boxed() -> bool:
    """Only on the cloud machine: that is where files from the library meet the key."""
    return sys.platform == "linux" and bool(os.environ.get("GITHUB_ACTIONS")) and _boxed_ok()


def _sudo(*args) -> None:
    subprocess.run(["sudo", "-n", *map(str, args)], check=True, capture_output=True, timeout=120, env=PLAIN, cwd="/")


def run(args: list[str], **kw) -> subprocess.CompletedProcess:
    args = [str(a) for a in args]
    name, wait = args[0], PATIENCE
    if boxed():
        args, wait = [*BOX, "timeout", "--kill-after=15", f"{PATIENCE:.0f}", *args], PATIENCE + 60
        kw.setdefault("cwd", "/")
    try:
        done = subprocess.run(args, capture_output=True, timeout=wait, env=PLAIN, **kw)
    except subprocess.TimeoutExpired:
        done = None
    if done is None or (boxed() and done.returncode in (124, 137)):
        raise FFmpegError(f"{name} was still running after {PATIENCE:.0f}s and was stopped: {' '.join(args)[:900]}") from None
    if done.returncode:
        tail = done.stderr.decode(errors="replace").strip().splitlines()[-6:]
        raise FFmpegError(f"{name} failed: " + " | ".join(tail))
    return done


def take(made: pathlib.Path, out: pathlib.Path) -> None:
    """Accept what the boxed ffmpeg wrote: a plain file and nothing else, never a link to somewhere."""
    if not stat.S_ISREG(os.lstat(made).st_mode):
        raise FFmpegError("ffmpeg left something that is not a plain file")
    os.replace(made, out)


def ffmpeg(*args) -> subprocess.CompletedProcess:
    """Run ffmpeg. The last argument is the file it writes."""
    head = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if not boxed():
        return run([*head, *args])
    out = pathlib.Path(str(args[-1]))
    room = pathlib.Path(tempfile.mkdtemp(prefix=".box-", dir=out.parent))       # the one folder the boxed ffmpeg may write in
    try:
        room.chmod(0o755)
        given = []
        for arg in args[:-1]:
            if isinstance(arg, pathlib.Path) and config.ROOT in arg.parents:     # a file of the app's own (music): hand it in
                arg = pathlib.Path(shutil.copy(arg, room / f"in-{len(given)}{arg.suffix}"))
            given.append(arg)
        _sudo("chown", f"{NOBODY}:{NOBODY}", room)
        try:
            done = run([*head, *given, room / out.name])
        finally:
            _sudo("chown", "-R", "-h", f"{os.getuid()}:{os.getgid()}", room)     # ours again, whatever is in there
        take(room / out.name, out)
        return done
    finally:
        shutil.rmtree(room, ignore_errors=True)


@functools.cache
def has_filter(name: str) -> bool:
    listing = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, env=PLAIN).stdout
    return bool(re.search(rf"^\s*\S+\s+{name}\s", listing, re.M))


def probe(path) -> dict:
    """Duration, shape as displayed, frame rate, and whether there is sound."""
    raw = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path]).stdout)
    video = next((s for s in raw["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in raw["streams"] if s["codec_type"] == "audio"), None)
    if video is None:
        raise FFmpegError(f"no picture in {path}")
    rotation = 0
    for side in video.get("side_data_list", []):
        rotation = side.get("rotation", rotation)
    rotation = int(video.get("tags", {}).get("rotate", rotation))
    width, height = video["width"], video["height"]
    if abs(rotation) % 180 == 90:
        width, height = height, width
    num, den = (video.get("avg_frame_rate") or "0/1").split("/")
    fps = float(num) / float(den) if float(den) else 0.0
    duration = float(video.get("duration") or raw["format"].get("duration") or 0)
    where = raw["format"].get("tags", {}).get("com.apple.quicktime.location.ISO6709", "")
    gps = re.match(r"([+-]\d+\.?\d*)([+-]\d+\.?\d*)([+-]\d+\.?\d*)?", where)
    return {
        "duration": duration, "width": width, "height": height, "fps": fps,
        "audio": audio is not None,
        "hdr": video.get("color_transfer") in ("arib-std-b67", "smpte2084"),
        "vertical": height > width,
        "gps": tuple(float(g) if g else None for g in gps.groups()) if gps else None,
    }


def steadiness(path, step: float = 0.5) -> np.ndarray:
    """One score per `step` seconds: high where the picture is sharp, bright and not lurching."""
    rate = 1 / step
    raw = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", path,
               "-vf", f"fps={rate},scale=64:64,format=gray", "-f", "rawvideo", "-"]).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 64, 64).astype(np.float32)
    if len(frames) < 2:
        return np.ones(max(len(frames), 1), np.float32)
    lurch = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
    lurch = np.concatenate([[lurch[0]], lurch])
    detail = (np.abs(np.diff(frames, axis=1)).mean(axis=(1, 2)) + np.abs(np.diff(frames, axis=2)).mean(axis=(1, 2)))
    light = frames.mean(axis=(1, 2))
    score = detail / (detail.max() + 1e-6) - 0.8 * lurch / (lurch.max() + 1e-6)
    score[light < 25] -= 1.0          # too dark to use
    return score.astype(np.float32)


def best_window(scores: np.ndarray, want: float, total: float, step: float = 0.5) -> tuple[float, float]:
    """The steadiest stretch of `want` seconds, keeping clear of the fumbling at both ends."""
    edge = 0.5 if total > 3 else 0.0
    want = max(0.5, min(want, total - 2 * edge))
    n = max(1, int(round(want / step)))
    if len(scores) <= n:
        return edge, edge + want
    sums = np.convolve(scores, np.ones(n), "valid")
    lo, hi = int(edge / step), max(int(edge / step) + 1, len(sums) - int(edge / step))
    start = (lo + int(np.argmax(sums[lo:hi]))) * step
    start = max(edge, min(start, total - edge - want))
    return start, start + want


def quiet_gaps(path, total: float) -> list[tuple[float, float]]:
    """Pauses in the sound, so a spoken line can be cut between words and not through one."""
    try:
        out = run(["ffmpeg", "-hide_banner", "-nostdin", "-i", path, "-vn",
                   "-af", "silencedetect=noise=-34dB:d=0.18", "-f", "null", "-"]).stderr.decode(errors="replace")
    except FFmpegError:         # a clip with no sound at all
        return []
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", out)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", out)]
    if len(starts) > len(ends):
        ends.append(total)
    return list(zip(starts, ends))


def snap_to_gaps(start: float, end: float, gaps: list[tuple[float, float]], total: float) -> tuple[float, float]:
    """Move a spoken segment's edges into the nearest pause (within about a second)."""
    def nearest(t, reach):
        best = None
        for a, b in gaps:
            inset = min(0.1, (b - a) / 2)     # land a touch inside the pause, not on its edge
            point = (a + b) / 2 if a <= t <= b else (b - inset if t > b else a + inset)
            if abs(point - t) <= reach and (best is None or abs(point - t) < abs(best - t)):
                best = point
        return t if best is None else best
    start2, end2 = nearest(start, 0.9), nearest(end, 1.2)
    if end2 - start2 < 1.0:
        return start, end
    return max(0.0, start2), min(total, end2)
