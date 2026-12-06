"""Draw the MixMate app icon and save it in every format the app and its installers need.

Run from the project folder:  python mixmate/assets/generate_icon.py

The design: a dark rounded square (the app's background colours) holding a mint ring
split into 12 segments, a nod to the 12 hours of the Camelot wheel MixMate uses for
key matching, around a five-bar waveform. Small sizes (32 px and below) get a simpler
version, a solid ring and three thicker bars, because fine gaps blur away at that size.

Writes, next to this file:
- icon.png   1024×1024 master (README, GitHub, anything else)
- icon_256.png  window/Dock icon the running app sets
- icon.ico   Windows (16–256 px)
- icon.icns  macOS (16–1024 px)
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent

BACKGROUND_TOP = (29, 33, 35)       # #1d2123 (panel)
BACKGROUND_BOTTOM = (17, 19, 21)    # #111315 (app background)
MINT = (32, 214, 155)               # #20d69b (accent)
TEAL = (20, 184, 166)               # #14b8a6
EDGE = (48, 55, 58)                 # #30373a (border)

SUPERSAMPLE = 4                     # draw 4× larger, then shrink: smooth edges at every size


def _lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def _gradient(size: int, top, bottom) -> Image.Image:
    """A vertical gradient filling a size×size square."""
    column = Image.new("RGB", (1, size))
    for y in range(size):
        column.putpixel((0, y), _lerp(top, bottom, y / max(1, size - 1)))
    return column.resize((size, size))


def _draw(size: int, simple: bool) -> Image.Image:
    """The icon at ``size`` pixels (drawn supersampled)."""
    s = size * SUPERSAMPLE
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    # Rounded-square background. Full-size icons leave a margin like macOS app icons do.
    inset = 0 if simple else round(s * 0.0977)            # 100 px of 1024 (Apple's icon grid)
    box = (inset, inset, s - inset, s - inset)
    side = box[2] - box[0]
    radius = round(side * 0.225)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius, fill=255)
    image.paste(_gradient(s, BACKGROUND_TOP, BACKGROUND_BOTTOM), (0, 0), mask)
    if not simple:
        ImageDraw.Draw(image).rounded_rectangle(box, radius=radius, outline=EDGE, width=max(1, s // 256))

    draw = ImageDraw.Draw(image)
    cx = cy = s / 2

    # The ring: 12 arc segments (Camelot wheel), or one solid ring when tiny.
    outer = side * (0.36 if not simple else 0.40)
    thickness = side * (0.075 if not simple else 0.11)
    ring_box = (cx - outer, cy - outer, cx + outer, cy + outer)
    if simple:
        draw.ellipse(ring_box, outline=MINT, width=round(thickness))
    else:
        gap = 7.0                                           # degrees between segments
        for index in range(12):
            start = -90 + index * 30 + gap / 2
            colour = _lerp(MINT, TEAL, 0.5 - 0.5 * math.cos(math.radians(index * 30)))   # gentle shading round the wheel
            draw.arc(ring_box, start=start, end=start + 30 - gap, fill=colour, width=round(thickness))

    # The waveform: rounded bars, tallest in the middle.
    heights = (0.36, 0.68, 1.0, 0.68, 0.36) if not simple else (0.5, 1.0, 0.5)
    bar_width = side * (0.062 if not simple else 0.12)
    spacing = side * (0.105 if not simple else 0.19)
    tallest = side * (0.40 if not simple else 0.44)
    for index, h in enumerate(heights):
        x = cx + (index - (len(heights) - 1) / 2) * spacing
        half = tallest * h / 2
        draw.rounded_rectangle((x - bar_width / 2, cy - half, x + bar_width / 2, cy + half),
                               radius=bar_width / 2, fill=MINT)

    return image.resize((size, size), Image.LANCZOS)


def icon(size: int) -> Image.Image:
    return _draw(size, simple=size <= 32)


def main() -> None:
    icon(1024).save(HERE / "icon.png")
    icon(256).save(HERE / "icon_256.png")
    ico_sizes = [16, 24, 32, 48, 64, 128, 256]
    icon(256).save(HERE / "icon.ico", sizes=[(n, n) for n in ico_sizes],
                   append_images=[icon(n) for n in ico_sizes[:-1]])
    icns_sizes = [16, 32, 64, 128, 256, 512]
    icon(1024).save(HERE / "icon.icns", append_images=[icon(n) for n in icns_sizes])
    print("Wrote icon.png, icon_256.png, icon.ico and icon.icns to", HERE)


if __name__ == "__main__":
    main()
