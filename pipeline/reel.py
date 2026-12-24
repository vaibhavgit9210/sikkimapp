"""The review reel: every clip and photo of the day, small and numbered, joined into one
video for the AI to watch. Each row it returns says where on the reel that item sits."""
import pathlib

from . import media, overlay

FPS = 8
LONG_CLIP = 210.0     # a very long clip is shown only up to here, to keep the reel watchable
PHOTO_SECONDS = 2.0


def canvas(vertical: bool) -> tuple[int, int]:
    return (360, 640) if vertical else (640, 360)


def build(items: list[dict], work: pathlib.Path, vertical: bool, skipped=None) -> tuple[pathlib.Path, list[dict]]:
    """items: [{"id", "kind", "proxy", "seconds"}] in time order. Adds "start"/"end"/"shown" (reel seconds).
    An item the video tool cannot read is left off the reel and out of the list that comes back (one bad file
    must not cost the day); `skipped(item, error)` is told about each."""
    work.mkdir(parents=True, exist_ok=True)
    w, h = canvas(vertical)
    fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    encode = ["-map_metadata", "-1", "-r", str(FPS), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p",
              "-g", str(FPS * 2), "-video_track_timescale", "8000", "-c:a", "aac", "-b:a", "32k", "-ar", "16000", "-ac", "1"]
    pieces, kept, clock = [], [], 0.0
    for n, item in enumerate(items):
        label = overlay.label_plate(work / f"label_{n:03d}.png", (w, h), item["id"])
        piece = work / f"reel_{n:03d}.mp4"
        try:
            if item["kind"] == "photo":
                shown = PHOTO_SECONDS
                media.ffmpeg("-loop", "1", "-framerate", str(FPS), "-t", shown, "-i", item["proxy"], "-i", label,
                             "-f", "lavfi", "-t", shown, "-i", "anullsrc=r=16000:cl=mono",
                             "-filter_complex", f"[0:v]{fit}[v];[v][1:v]overlay=0:0[o]",
                             "-map", "[o]", "-map", "2:a", "-t", shown, *encode, piece)
            else:
                shown = min(item["seconds"], LONG_CLIP)
                info = media.probe(item["proxy"])
                sound = ["-map", "0:a"] if info["audio"] else ["-map", "2:a"]
                silent = [] if info["audio"] else ["-f", "lavfi", "-t", shown, "-i", "anullsrc=r=16000:cl=mono"]
                media.ffmpeg("-t", shown, "-i", item["proxy"], "-i", label, *silent,
                             "-filter_complex", f"[0:v]fps={FPS},{fit}[v];[v][1:v]overlay=0:0[o]",
                             "-map", "[o]", *sound, "-t", shown, *encode, piece)
            length = float(media.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                      "-of", "csv=p=0", piece]).stdout)
        except (media.FFmpegError, ValueError) as error:
            piece.unlink(missing_ok=True)
            if skipped:
                skipped(item, error)
            continue
        item.update(start=clock, end=clock + length, shown=shown)
        clock += length
        pieces.append(piece)
        kept.append(item)
    if not kept:
        raise media.FFmpegError("nothing shot that day could be read")
    listing = work / "reel.txt"
    listing.write_text("".join(f"file '{p.name}'\n" for p in pieces))
    reel = work / "reel.mp4"
    media.ffmpeg("-f", "concat", "-safe", "0", "-i", listing, "-map_metadata", "-1", "-c", "copy", "-movflags", "+faststart", reel)
    for piece in pieces:
        piece.unlink()
    return reel, kept


def stamp(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"
