#!/bin/bash
# Stand-in footage for tests: clips shaped like what an iPhone records (wide, upright via a
# rotation flag, 60 fps, slo-mo, silent 4K carrying its location, HDR) and two photos, one stored
# sideways with an EXIF turn.
set -euo pipefail
out="${1:?where to put the clips}"
mkdir -p "$out"
ff() { ffmpeg -hide_banner -loglevel error -nostdin -y "$@"; }
voice="sine=f=220:r=48000,volume='if(lt(mod(t,2.2),1.5),0.5,0)':eval=frame"   # bursts with pauses, like speech

ff -f lavfi -i "testsrc2=s=1920x1080:r=30:d=9" -f lavfi -i "$voice" -t 9 -c:v libx265 -x265-params log-level=error -tag:v hvc1 -crf 28 -preset ultrafast -c:a aac "$out/IMG_0001.MOV"
ff -f lavfi -i "mandelbrot=s=1920x1080:r=30" -f lavfi -i "anoisesrc=c=brown:r=48000:a=0.2" -t 7 -c:v libx264 -crf 26 -preset ultrafast -pix_fmt yuv420p -c:a aac "$out/tmp_upright.mp4"
ff -display_rotation 90 -i "$out/tmp_upright.mp4" -c copy "$out/IMG_0002.MOV" && rm "$out/tmp_upright.mp4"
ff -f lavfi -i "smptehdbars=s=1920x1080:r=60:d=6" -f lavfi -i "sine=f=440:r=48000" -t 6 -c:v libx264 -crf 26 -preset ultrafast -pix_fmt yuv420p -c:a aac "$out/IMG_0003.MOV"
ff -f lavfi -i "testsrc=s=1280x720:r=240:d=3" -f lavfi -i "sine=f=660:r=48000" -t 3 -c:v libx264 -crf 28 -preset ultrafast -pix_fmt yuv420p -c:a aac "$out/IMG_0004.MOV"
ff -f lavfi -i "rgbtestsrc=s=3840x2160:r=30:d=5" -c:v libx265 -x265-params log-level=error -tag:v hvc1 -crf 30 -preset ultrafast -pix_fmt yuv420p \
   -movflags use_metadata_tags -metadata "com.apple.quicktime.location.ISO6709=+27.2888+088.5614+1550.000/" "$out/IMG_0005.MOV"
ff -f lavfi -i "life=s=1920x1080:r=30:mold=10:ratio=0.1:death_color=#203040:life_color=#ffd080" -f lavfi -i "$voice" -t 14 -c:v libx264 -crf 26 -preset ultrafast -pix_fmt yuv420p -c:a aac "$out/IMG_0006.MOV"
ff -f lavfi -i "testsrc2=s=1920x1080:r=30:d=4" -c:v libx265 -tag:v hvc1 -crf 28 -preset ultrafast -pix_fmt yuv420p10le \
   -color_primaries bt2020 -color_trc arib-std-b67 -colorspace bt2020nc \
   -x265-params "colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc:log-level=error" "$out/IMG_0009.MOV"     # HDR, as newer iPhones record

python="$(dirname "$0")/../.venv/bin/python"; [ -x "$python" ] || python=python3
"$python" - "$out" <<'EOF'
import sys, pathlib
from PIL import Image, ImageDraw
out = pathlib.Path(sys.argv[1])
def card(size, colours, name, exif_turn=None):
    img = Image.new("RGB", size); d = ImageDraw.Draw(img)
    for y in range(size[1]):
        t = y / size[1]
        d.line([(0, y), (size[0], y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(*colours)))
    d.ellipse((size[0] * .3, size[1] * .3, size[0] * .7, size[1] * .7), outline="white", width=30)
    d.rectangle((40, 40, 400, 200), fill="white")          # a marker in the stored top-left corner
    exif = Image.Exif()
    if exif_turn: exif[0x0112] = exif_turn
    img.save(out / name, quality=90, exif=exif)
card((4032, 3024), ((30, 60, 120), (240, 180, 90)), "IMG_0007.JPG")
card((4032, 3024), ((20, 90, 60), (230, 230, 200)), "IMG_0008.JPG", exif_turn=6)   # shown upright (3024x4032)
EOF
ls -la "$out" | awk '{print $5, $9}' | tail -n +2
