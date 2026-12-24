"""ffmpeg and ffprobe: read what a file is, and measure where a clip is steady."""
import functools
import json
import os
import re
import subprocess

import numpy as np


class FFmpegError(RuntimeError):
    pass


# No single ffmpeg command here should need anything like this long; one that does is stuck.
PATIENCE = float(os.environ.get("FFMPEG_TIMEOUT", 900))


def run(args: list[str], **kw) -> subprocess.CompletedProcess:
    args = [str(a) for a in args]
    try:
        done = subprocess.run(args, capture_output=True, timeout=PATIENCE, **kw)
    except subprocess.TimeoutExpired:
        raise FFmpegError(f"{args[0]} was still running after {PATIENCE:.0f}s and was stopped: {' '.join(args)[:900]}") from None
    if done.returncode:
        tail = done.stderr.decode(errors="replace").strip().splitlines()[-6:]
        raise FFmpegError(f"{args[0]} failed: " + " | ".join(tail))
    return done


def ffmpeg(*args) -> subprocess.CompletedProcess:
    return run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args])


@functools.cache
def has_filter(name: str) -> bool:
    listing = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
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
    out = run(["ffmpeg", "-hide_banner", "-nostdin", "-i", path, "-vn",
               "-af", "silencedetect=noise=-34dB:d=0.18", "-f", "null", "-"]).stderr.decode(errors="replace")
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
