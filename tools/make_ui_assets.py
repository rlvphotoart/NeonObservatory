"""Render the interface's stamp and icon PNGs into assets/ui/.

Tk cannot load web fonts or SVG, so the rubber-stamp marks are drawn here with the
Saira Stencil One face (assets/fonts, SIL OFL 1.1) and the Lucide icons
(assets/ui/icons-src, ISC) are rasterised. The generated PNGs are committed, so
building or running the app needs neither the font nor this script.

Development only: python -m pip install pillow cairosvg; python tools/make_ui_assets.py
"""
from __future__ import annotations

import io
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from stamps import ALL_STAMPS  # noqa: E402
from themes import INSPECTION_STAMPS as T  # noqa: E402

OUT = ROOT / "assets" / "ui"
FONT = ROOT / "assets" / "fonts" / "SairaStencilOne-Regular.ttf"
SUPER = 4  # supersampling factor before the final downscale

# size name -> font px, border px, radius px, vertical/horizontal padding, rotation deg, double ring
STAMP_SIZES = {
    "sm": dict(font=12, border=2.0, radius=4, pad=(2, 7), rotate=-2, double=False),
    "lg": dict(font=15, border=2.5, radius=6, pad=(4, 10), rotate=-4, double=True),
}

ICONS = [
    # name, px, colour key
    *[(name, 18, colour) for name in ("file-input", "list-checks", "car", "activity", "settings")
      for colour in ("SIDEBAR_TEXT", "INK", "SIDEBAR_MUTED")],
    ("rotate-ccw", 16, "INK"), ("sheet", 16, "ON_INK"), ("play", 16, "ON_INK"),
    ("folder-open", 16, "INK"), ("search", 16, "MUTED"), ("circle-check", 16, "MUTED"),
    ("circle-check", 16, "FOUND"),
]


def stamp_image(word: str, color: str, size: str, scale: int) -> Image.Image:
    spec = STAMP_SIZES[size]
    s = SUPER * scale
    font = ImageFont.truetype(str(FONT), spec["font"] * s)
    tracking = 0.06 * spec["font"] * s
    widths = [font.getlength(ch) for ch in word]
    text_w = sum(widths) + tracking * (len(word) - 1)
    line_h = spec["font"] * 1.25 * s
    pad_y, pad_x = spec["pad"][0] * s, spec["pad"][1] * s
    border = spec["border"] * s
    w = text_w + 2 * (pad_x + border)
    h = line_h + 2 * (pad_y + border)
    margin = 6 * s
    canvas = Image.new("RGBA", (int(w + 2 * margin), int(h + 2 * margin)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
    box = (margin + border / 2, margin + border / 2, margin + w - border / 2, margin + h - border / 2)
    draw.rounded_rectangle(box, radius=spec["radius"] * s, outline=rgb, width=round(border))
    if spec["double"]:
        inset = border / 2 + 2 * s + 0.75 * s
        inner = (box[0] + inset, box[1] + inset, box[2] - inset, box[3] - inset)
        draw.rounded_rectangle(inner, radius=max(1, (spec["radius"] - 3) * s), outline=rgb,
                               width=round(1.5 * s))
    # Vertically centre the capitals inside the box.
    top, bottom = font.getbbox("H")[1], font.getbbox("H")[3]
    y = margin + h / 2 - (top + bottom) / 2
    x = margin + border + pad_x
    for ch, width in zip(word, widths):
        draw.text((x, y), ch, font=font, fill=rgb)
        x += width + tracking
    if spec["rotate"]:
        # CSS rotate(-4deg) turns anticlockwise; PIL turns anticlockwise for positive angles.
        canvas = canvas.rotate(-spec["rotate"], resample=Image.BICUBIC, expand=True)
    alpha = canvas.getchannel("A").point(lambda a: int(a * 0.92))
    canvas.putalpha(alpha)
    canvas = canvas.crop(canvas.getbbox())
    final = canvas.resize((max(1, round(canvas.width / SUPER)), max(1, round(canvas.height / SUPER))),
                          Image.LANCZOS)
    return final


def icon_image(name: str, px: int, color: str, scale: int) -> Image.Image:
    import cairosvg

    svg = (OUT / "icons-src" / f"{name}.svg").read_text(encoding="utf-8")
    svg = re.sub(r"<!--.*?-->", "", svg, flags=re.S)
    svg = svg.replace('stroke="currentColor"', f'stroke="{color}"').replace('stroke-width="2"',
                                                                             'stroke-width="1.75"')
    data = cairosvg.svg2png(bytestring=svg.encode(), output_width=px * scale, output_height=px * scale)
    return Image.open(io.BytesIO(data)).convert("RGBA")


def seal_image(scale: int) -> Image.Image:
    """Round 'NO' seal used beside the product name in the sidebar."""
    s = SUPER * scale
    size = 34 * s
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.ellipse((s, s, size - s, size - s), outline=(255, 255, 255), width=2 * s)
    font = ImageFont.truetype(str(FONT), 12 * s)
    left, top, right, bottom = font.getbbox("NO")
    draw.text(((size - (right - left)) / 2 - left, (size - (bottom - top)) / 2 - top), "NO",
              font=font, fill=(255, 255, 255))
    return canvas.resize((34 * scale, 34 * scale), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for scale in (1, 2):
        seal_image(scale).save(OUT / f"seal{'' if scale == 1 else '@2x'}.png", optimize=True)
    for stamp in ALL_STAMPS.values():
        for size in STAMP_SIZES:
            for scale in (1, 2):
                suffix = "" if scale == 1 else "@2x"
                stamp_image(stamp.word, stamp.color, size, scale).save(
                    OUT / f"stamp-{stamp.key}-{size}{suffix}.png", optimize=True)
    for name, px, key in ICONS:
        for scale in (1, 2):
            suffix = "" if scale == 1 else "@2x"
            icon_image(name, px, getattr(T, key), scale).save(
                OUT / f"icon-{name}-{key.lower()}{suffix}.png", optimize=True)
    print(f"Wrote stamps and icons to {OUT}")


if __name__ == "__main__":
    main()
