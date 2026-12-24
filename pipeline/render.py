"""Turn a finished edit (shots, music, title) into a video file.

Each shot is first cut and dressed on its own (fit to the frame, colour, text),
then the pieces are joined and the music is mixed in. A cut looks like:

    {"style": "vlog" | "cinematic", "kicker": "Sikkim · Day 3", "title": "...",
     "shots": [{"kind": "video", "src": path, "info": probe, "a": 3.2, "dur": 4.0,
                "sound": "voice" | "ambient" | "music", "text": "", "sub": ""},
               {"kind": "photo", "src": path, "dur": 2.8, "text": "", "sub": ""}],
     "music": catalogue entry or None, "credit": "Music: ..." or None,
     "when": datetime the video should be filed under (optional)}
"""
import datetime as dt
import os
import pathlib
import threading
from concurrent.futures import ThreadPoolExecutor

from . import config, media, overlay

FPS = config.FPS

GRADE = {
    "vlog": "eq=contrast=1.04:saturation=1.10",
    "cinematic": "eq=contrast=1.08:saturation=0.90:gamma=0.97,"
                 "colorbalance=rs=-0.05:bs=0.06:rh=0.05:bh=-0.05,vignette=PI/5.5",
}
TONEMAP = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
           "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
DRAWING = threading.Lock()       # shots are made side by side; the text and photo drawing takes turns
AMBIENT_GAIN = {"vlog": 0.30, "cinematic": 0.22}
MUSIC_LUFS = {"vlog": -20.0, "cinematic": -15.0}


def bar_height(size, style) -> int:
    """Film-style bars, only on a wide cinematic frame."""
    w, h = size
    return int((h - w / 2.39) / 2) // 2 * 2 if style == "cinematic" and w > h else 0


def floors(size, style) -> tuple[float, float]:
    """How far above the bottom edge captions and the credit must sit (share of height)."""
    w, h = size
    if h > w:
        return 0.24, 0.13            # clear of the buttons phones draw over vertical video
    bar = bar_height(size, style) / h
    return (bar + 0.05, 0.045) if bar else (0.09, 0.035)


def slowdown(info: dict, style: str) -> float:
    """Slo-mo clips always play slow; 60 fps clips play at half speed in the cinematic cut."""
    fps = info.get("fps", 30)
    if fps >= 100:
        return min(4.0, round(fps / FPS))
    if style == "cinematic" and fps >= 50:
        return 2.0
    return 1.0


def _segment(shot: dict, index: int, cut: dict, size, work: pathlib.Path) -> pathlib.Path:
    w, h = size
    style, dur, last = cut["style"], shot["dur"], index == len(cut["shots"]) - 1
    out = work / f"seg_{index:03d}.mov"
    inputs, graph = [], []
    sound = False

    if shot["kind"] == "video":
        info = shot["info"]
        slow = slowdown(info, style)
        inputs += ["-ss", f"{shot['a']:.3f}", "-t", f"{dur / slow + 0.1:.3f}", "-i", shot["src"]]
        pre = (f"setpts={slow}*PTS," if slow > 1 else "") + f"fps={FPS}"
        same_way = info["vertical"] == (h > w)
        sound = shot["sound"] in ("voice", "ambient") and info["audio"] and slow == 1
    else:
        with DRAWING:
            ready = overlay.still(shot["src"], work / f"still_{index:03d}.jpg", size)
        inputs += ["-i", ready]
        count = round(dur * FPS)
        zoom = f"1+0.09*on/{count}" if index % 2 == 0 else f"1.09-0.09*on/{count}"      # in, then out, by turns
        pre = f"zoompan=z='{zoom}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={count}:s={w}x{h}:fps={FPS}"
        same_way = True

    if shot["kind"] == "photo":
        graph.append(f"[0:v]{pre}[fit]")
    elif same_way:
        graph.append(f"[0:v]{pre},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}[fit]")
    else:
        graph.append(f"[0:v]{pre},split[bga][fga]")
        graph.append(f"[bga]scale={w // 8}:{h // 8}:force_original_aspect_ratio=increase,crop={w // 8}:{h // 8},"
                     f"gblur=sigma=6,scale={w}:{h},eq=brightness=-0.12[bg]")
        graph.append(f"[fga]scale={w}:{h}:force_original_aspect_ratio=decrease[fg]")
        graph.append(f"[bg][fg]overlay=(W-w)/2:(H-h)/2[fit]")

    look = [GRADE[style]]
    if shot["kind"] == "video" and shot["info"].get("hdr") and media.has_filter("zscale"):
        look.insert(0, TONEMAP)
    bar = bar_height(size, style)
    if bar:
        look.append(f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,"
                    f"drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill")
    graph.append(f"[fit]{','.join(look)},setsar=1[v0]")

    # text plates laid over this shot, each fading in and out
    caption_floor, credit_floor = floors(size, style)
    plates = []
    with DRAWING:
        if index == 0 and cut.get("title"):
            plate = overlay.title_plate(work / f"title_{index:03d}.png", size, cut["kicker"], cut["title"], style)
            plates.append((plate, 0.3, min(dur, 3.8) - 0.2))
        elif shot.get("text") or shot.get("sub"):
            plate = overlay.caption_plate(work / f"cap_{index:03d}.png", size, shot.get("text", ""), shot.get("sub", ""), caption_floor)
            plates.append((plate, 0.25, min(dur, 4.0) - 0.2))
        if last and cut.get("credit"):
            plate = overlay.credit_plate(work / f"credit_{index:03d}.png", size, cut["credit"], credit_floor)
            plates.append((plate, max(0.2, dur - 3.4), dur))
    current = "v0"
    for n, ((plate, x, y), start, end) in enumerate(plates, start=1):
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{dur:.3f}", "-i", plate]
        fade = min(0.4, max(0.1, (end - start) / 3))
        graph.append(f"[{n}:v]format=rgba,fade=t=in:st={start:.2f}:d={fade:.2f}:alpha=1,"
                     f"fade=t=out:st={end - fade:.2f}:d={fade:.2f}:alpha=1[p{n}]")
        graph.append(f"[{current}][p{n}]overlay={x}:{y}:eof_action=pass[v{n}]")
        current = f"v{n}"

    ends = []
    if index == 0:
        ends.append("fade=t=in:st=0:d=0.5")
    if last:
        ends.append(f"fade=t=out:st={max(0, dur - 0.9):.2f}:d=0.9")
    graph.append(f"[{current}]{','.join(ends + ['format=yuv420p'])}[vout]")

    if sound:
        gain = "dynaudnorm=f=200:g=11:p=0.85:m=8" if shot["sound"] == "voice" else f"volume={AMBIENT_GAIN[style]}"
        graph.append(f"[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,{gain},"
                     f"afade=t=in:d=0.06,afade=t=out:st={max(0, dur - 0.08):.3f}:d=0.08,apad,atrim=0:{dur:.3f}[aout]")
    else:
        inputs += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        graph.append(f"[{len(plates) + 1}:a]anull[aout]")

    media.ffmpeg(*inputs, "-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[aout]", "-map_metadata", "-1",
                 "-t", f"{dur:.3f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
                 "-g", str(FPS), "-video_track_timescale", "30000", "-c:a", "pcm_s16le", "-ar", "48000", out)
    return out


def _mix(body: pathlib.Path, cut: dict, total: float, out: pathlib.Path) -> None:
    music = cut.get("music")
    if not music:
        media.ffmpeg("-i", body, "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out)
        return
    style = cut["style"]
    voiced = any(s.get("sound") == "voice" for s in cut["shots"])
    target = MUSIC_LUFS[style] + (0 if voiced or style == "cinematic" else 3)
    gain = 10 ** ((target - music.get("lufs", -16.0)) / 20)
    tail = min(2.5, total / 4)
    graph = [
        f"[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,atrim=0:{total:.3f},volume={gain:.4f},"
        f"afade=t=in:d=0.5,afade=t=out:st={total - tail:.3f}:d={tail:.3f}[m]",
        "[0:a]aformat=sample_fmts=fltp:channel_layouts=stereo,asplit[a1][a2]",
        # the music steps back whenever the clips' own sound (a voice) is strong
        "[m][a2]sidechaincompress=threshold=0.03:ratio=9:attack=30:release=700[md]",
        "[a1][md]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.89[mix]",
    ]
    media.ffmpeg("-i", body, "-stream_loop", "-1", "-i", config.ROOT / "music" / music["file"],
                 "-filter_complex", ";".join(graph), "-map", "0:v", "-map", "[mix]", "-t", f"{total:.3f}",
                 "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out)


def small_copy(master: pathlib.Path, out: pathlib.Path, total: float, vertical: bool,
               limit: int = config.TELEGRAM_MAX_BYTES) -> pathlib.Path:
    """A 720p copy guaranteed to fit in a Telegram message."""
    scale = "scale=720:-2" if vertical else "scale=-2:720"
    rate = min(3500, int(limit * 8 * 0.93 / total / 1000) - 128)
    for _ in range(4):
        media.ffmpeg("-i", master, "-vf", scale, "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                     "-maxrate", f"{rate}k", "-bufsize", f"{2 * rate}k", "-c:a", "aac", "-b:a", "128k",
                     "-movflags", "+faststart", out)
        if out.stat().st_size <= limit:
            return out
        rate = int(rate * 0.8)
    raise media.FFmpegError("could not get the small copy under the size limit")


def render(cut: dict, size: tuple[int, int], work: pathlib.Path, name: str) -> dict:
    """Make the full-quality video and the small copy. Returns their paths and length, and under "skipped"
    the error for each shot whose file the video tool could not read: those are left out, so that one
    bad file does not cost the whole video."""
    work.mkdir(parents=True, exist_ok=True)
    skipped = []

    def piece(job):
        try:
            return _segment(job[1], job[0], cut, size, work)
        except media.FFmpegError as error:
            return error

    while True:
        with ThreadPoolExecutor(max_workers=3) as pool:     # much of ffmpeg's filtering runs on one core, so go three abreast
            pieces = list(pool.map(piece, enumerate(cut["shots"])))
        bad = [p for p in pieces if isinstance(p, Exception)]
        if not bad:
            break
        # The title sits on the first shot and the music credit on the last, so the pieces are made afresh without the bad ones.
        skipped += bad
        cut = dict(cut, shots=[shot for shot, p in zip(cut["shots"], pieces) if not isinstance(p, Exception)])
        if len(cut["shots"]) < 2:
            raise bad[0]
    listing = work / "pieces.txt"
    listing.write_text("".join(f"file '{p.name}'\n" for p in pieces))
    body = work / "body.mov"
    media.ffmpeg("-f", "concat", "-safe", "0", "-i", listing, "-c", "copy", body)
    total = sum(shot["dur"] for shot in cut["shots"])
    master = work / f"{name}.mp4"
    _mix(body, cut, total, master)
    if cut.get("when"):                 # Photos files a video by these dates: put it with the day it shows
        stamped = work / f"{name}-dated.mp4"
        media.ffmpeg("-i", master, "-c", "copy", "-movflags", "+faststart", "-metadata",
                     f"creation_time={cut['when'].astimezone(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}", stamped)
        stamped.replace(master)
        os.utime(master, (cut["when"].timestamp(),) * 2)
    small = small_copy(master, work / f"{name}-small.mp4", total, size[1] > size[0])
    for made in pieces + [body]:
        made.unlink()
    return {"master": master, "small": small, "seconds": total, "skipped": skipped}
