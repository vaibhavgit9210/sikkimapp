"""One-off after changing music/: measure each track's loudness, and for the cinematic
tracks find the beats so cuts can land on them. Writes the numbers into music/catalog.json.

Needs librosa, which the pipeline itself does not:  uv pip install librosa
    .venv/bin/python tools/analyze_music.py
"""
import json
import pathlib
import re
import subprocess

import librosa
import numpy as np

MUSIC = pathlib.Path(__file__).resolve().parent.parent / "music"
catalog = json.loads((MUSIC / "catalog.json").read_text())

for track in catalog:
    path = MUSIC / track["file"]
    log = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-af", "ebur128", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    track["lufs"] = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", log)[-1])
    track.pop("beats", None)
    track.pop("bpm", None)
    if track["use"] == "cinematic":
        y, sr = librosa.load(path, sr=22050, mono=True, duration=110)
        onset = librosa.onset.onset_strength(y=y, sr=sr)
        tempo, frames = librosa.beat.beat_track(onset_envelope=onset, sr=sr)
        # how much stronger the music is on the found beats than in general: a pulse you can cut to
        pulse = float(onset[frames].mean() / (onset.mean() + 1e-9)) if len(frames) else 0.0
        if pulse >= 1.6:
            track["bpm"] = round(float(np.atleast_1d(tempo)[0]), 1)
            track["beats"] = [round(float(t), 2) for t in librosa.frames_to_time(frames, sr=sr)]
        print(f"{track['id']:30} {track['lufs']:6.1f} LUFS  pulse {pulse:4.2f}  " + (f"{track['bpm']} bpm, {len(track['beats'])} beats" if "beats" in track else "no clear beat"))
    else:
        print(f"{track['id']:30} {track['lufs']:6.1f} LUFS")

(MUSIC / "catalog.json").write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n")
