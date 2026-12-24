"""Render both styles in both shapes from the stand-in clips and check the results.

    bash tests/make_clips.sh /tmp/clips && .venv/bin/python tests/test_render.py /tmp/clips /tmp/out
"""
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pipeline import config, media, render  # noqa: E402

clips, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
catalog = json.loads((config.ROOT / "music" / "catalog.json").read_text())


def video(name, a, dur, sound="music", text="", sub=""):
    src = clips / name
    return {"kind": "video", "src": src, "info": media.probe(src), "a": a, "dur": dur, "sound": sound, "text": text, "sub": sub}


def photo(name, dur=2.5, text="", sub=""):
    return {"kind": "photo", "src": clips / name, "dur": dur, "text": text, "sub": sub}


def cut(style):
    track = next(t for t in catalog if t["use"] == style)
    return {
        "style": style, "kicker": "Sikkim · Day 3", "title": "The lake above the clouds",
        "shots": [
            video("IMG_0001.MOV", 0.5, 4.0, "voice"),
            video("IMG_0002.MOV", 1.0, 3.0, "ambient", "A caption that is long enough to wrap onto two lines here", "Tsomgo Lake · 3,750 m"),
            photo("IMG_0007.JPG", sub="MG Marg, Gangtok"),
            video("IMG_0003.MOV", 1.0, 3.0, "ambient"),
            video("IMG_0004.MOV", 0.2, 3.0),
            photo("IMG_0008.JPG"),
            video("IMG_0005.MOV", 0.5, 2.5),
            video("IMG_0009.MOV", 0.5, 2.0),
            video("IMG_0006.MOV", 2.0, 4.0, "voice", "Last words"),
        ],
        "music": track, "credit": f"Music: {track['title']} by {track['artist']} · CC BY 4.0",
    }


failures = []
for style in ("vlog", "cinematic"):
    for shape in ("wide", "vertical"):
        size = config.shape(shape)
        spec = cut(style)
        began = time.time()
        done = render.render(spec, size, out / f"{style}-{shape}", f"{style}-{shape}")
        print(f"    {style} {shape}: rendered in {time.time() - began:.0f}s", flush=True)
        want = sum(s["dur"] for s in spec["shots"])
        for kind in ("master", "small"):
            info = media.probe(done[kind])
            ok = abs(info["duration"] - want) < 0.15 and info["audio"] and info["vertical"] == (shape == "vertical")
            if kind == "master":
                ok = ok and (info["width"], info["height"]) == size
            else:
                ok = ok and min(info["width"], info["height"]) == 720 and done[kind].stat().st_size < config.TELEGRAM_MAX_BYTES
            print(f"{'ok ' if ok else 'BAD'} {style:9} {shape:8} {kind:6} {info['width']}x{info['height']} "
                  f"{info['duration']:.2f}s (want {want:.2f}) {done[kind].stat().st_size / 1e6:.1f} MB")
            if not ok:
                failures.append((style, shape, kind))
sys.exit(1 if failures else 0)
