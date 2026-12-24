"""Pictures made with Pillow: title and caption plates, photo stills, clip labels.

Text is drawn here and laid over the video as a transparent picture, so it looks
the same on every ffmpeg build (some have no text filter at all).
"""
import pathlib

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import config

FONTS = config.ROOT / "fonts"


def font(weight: str, size: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"Poppins-{weight}.ttf"), max(8, int(round(size))))


def _width(text: str, fnt, tracking: float) -> float:
    return sum(fnt.getlength(ch) for ch in text) + tracking * max(len(text) - 1, 0)


def _wrap(text: str, fnt, tracking: float, max_width: float) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and _width(trial, fnt, tracking) > max_width:
            lines.append(line)
            line = word
        else:
            line = trial
    return lines + [line] if line else lines


def _draw(draw: ImageDraw.ImageDraw, x: float, y: float, text: str, fnt, tracking: float, fill) -> None:
    for ch in text:
        draw.text((x, y), ch, font=fnt, fill=fill)
        x += fnt.getlength(ch) + tracking


class Plate:
    """A transparent canvas that text lines are stacked on, each with a soft shadow."""

    def __init__(self, size: tuple[int, int]):
        self.size = size
        self.scale = min(size) / 1080
        self.ink = Image.new("RGBA", size, (0, 0, 0, 0))
        self.shade = Image.new("L", size, 0)

    def line(self, text: str, weight: str, px: float, y: float, align: str = "center", tracking: float = 0.0,
             alpha: int = 255, margin: float = 0.07) -> float:
        """Draw text (wrapped) with its top at y. Returns the y just below it."""
        fnt = font(weight, px * self.scale)
        track = tracking * px * self.scale
        pad = self.size[0] * margin
        for part in _wrap(text, fnt, track, self.size[0] - 2 * pad):
            width = _width(part, fnt, track)
            x = pad if align == "left" else (self.size[0] - width) / 2
            _draw(ImageDraw.Draw(self.shade), x, y + 2 * self.scale, part, fnt, track, int(alpha * 0.85))
            _draw(ImageDraw.Draw(self.ink), x, y, part, fnt, track, (255, 255, 255, alpha))
            y += px * self.scale * 1.22
        return y

    def save(self, path: pathlib.Path) -> tuple[pathlib.Path, int, int]:
        """Write only the part that has anything on it (laying a full frame over every video
        frame is slow). Returns the file and where its top-left corner sits in the frame."""
        shadow = self.shade.filter(ImageFilter.GaussianBlur(7 * self.scale))
        shadow = shadow.point(lambda v: min(255, int(v * 1.6)))
        out = Image.new("RGBA", self.size, (0, 0, 0, 0))
        out.putalpha(shadow)
        out.alpha_composite(self.ink)
        box = out.getchannel("A").getbbox() or (0, 0, 2, 2)
        left, top = box[0] // 2 * 2, box[1] // 2 * 2
        out.crop((left, top, min(self.size[0], box[2] + box[2] % 2), min(self.size[1], box[3] + box[3] % 2))).save(path)
        return path, left, top


def text_block_height(size, text, weight, px, tracking=0.0, margin=0.07) -> float:
    scale = min(size) / 1080
    fnt = font(weight, px * scale)
    rows = _wrap(text, fnt, tracking * px * scale, size[0] * (1 - 2 * margin))
    return len(rows) * px * scale * 1.22


def title_plate(path, size, kicker: str, title: str, style: str) -> tuple[pathlib.Path, int, int]:
    """The opening card: 'SIKKIM · DAY 3' and the day's title."""
    plate = Plate(size)
    vertical = size[1] > size[0]
    if style == "cinematic":
        px = 58 if vertical else 66
        block = text_block_height(size, title.upper(), "Light", px, 0.22)
        y = size[1] * 0.5 - block / 2 - 20 * plate.scale
        y = plate.line(title.upper(), "Light", px, y, tracking=0.22)
        plate.line(kicker.upper(), "Medium", 24, y + 22 * plate.scale, tracking=0.32, alpha=215)
    else:
        px = 84 if vertical else 96
        block = text_block_height(size, title, "SemiBold", px)
        y = size[1] * 0.46 - block / 2 - 50 * plate.scale
        y = plate.line(kicker.upper(), "Medium", 30, y, tracking=0.26, alpha=235)
        plate.line(title, "SemiBold", px, y + 14 * plate.scale)
    return plate.save(path)


def caption_plate(path, size, text: str, sub: str, floor: float) -> tuple[pathlib.Path, int, int]:
    """A caption in the lower left. `floor` is how far up from the bottom it must stay (0..1)."""
    plate = Plate(size)
    height = (text_block_height(size, text, "SemiBold", 44) if text else 0) + (34 * plate.scale * 1.22 if sub else 0)
    y = size[1] * (1 - floor) - height
    if text:
        y = plate.line(text, "SemiBold", 44, y, align="left")
    if sub:
        plate.line(sub, "Medium", 30, y, align="left", tracking=0.04, alpha=235)
    return plate.save(path)


def credit_plate(path, size, text: str, floor: float) -> tuple[pathlib.Path, int, int]:
    """The small music credit at the end."""
    plate = Plate(size)
    height = text_block_height(size, text, "Medium", 22, 0.02)
    plate.line(text, "Medium", 22, size[1] * (1 - floor) - height, tracking=0.02, alpha=225)
    return plate.save(path)


def label_plate(path, size, text: str) -> pathlib.Path:
    """A clip number in a black box, for the review reel the AI watches. Sits in the top-left corner."""
    fnt = font("SemiBold", min(size) * 0.085)
    img = Image.new("RGBA", (int(fnt.getlength(text) + 17) // 2 * 2, int(fnt.size * 1.5) // 2 * 2), (0, 0, 0, 235))
    ImageDraw.Draw(img).text((8, fnt.size * 0.12), text, font=fnt, fill=(255, 255, 255, 255))
    img.save(path)
    return path


def still(photo, path, size: tuple[int, int], room: float = 2.0) -> pathlib.Path:
    """A photo made ready for the video: turned upright, filled to the frame (with a soft
    blurred surround if it is the other way up). Twice the frame's size, so the slow zoom
    laid over it moves in half-pixel steps and does not shake."""
    target = (int(size[0] * room) // 2 * 2, int(size[1] * room) // 2 * 2)
    img = ImageOps.exif_transpose(Image.open(photo, formats=["JPEG"])).convert("RGB")
    same_way = (img.width >= img.height) == (target[0] >= target[1])
    if same_way:
        out = ImageOps.fit(img, target, Image.LANCZOS)
    else:
        small = ImageOps.fit(img, (target[0] // 8, target[1] // 8), Image.BILINEAR)
        out = small.filter(ImageFilter.GaussianBlur(6)).resize(target, Image.BILINEAR)
        out = Image.eval(out, lambda v: int(v * 0.55))
        front = ImageOps.contain(img, target, Image.LANCZOS)
        out.paste(front, ((target[0] - front.width) // 2, (target[1] - front.height) // 2))
    out.save(path, quality=95)
    return path
