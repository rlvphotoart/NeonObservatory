"""Generate Neon Observatory icons for macOS and Windows."""

from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter


ROOT = Path(__file__).resolve().parents[1]
ICONSET = ROOT / "assets" / "NeonObservatory.iconset"
ICONSET.mkdir(parents=True, exist_ok=True)
SIZE = 1024

image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((36, 36, 988, 988), radius=210, fill="#0B1117")
draw.rounded_rectangle((42, 42, 982, 982), radius=204, outline="#2D414C", width=8)

cx, cy = 512, 512
for radius, width, color in ((325, 17, "#244951"), (246, 18, "#337D81"), (165, 22, "#58D6D1")):
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=color, width=width)
draw.line((224, 796, 746, 275), fill="#75D6AC", width=18)
draw.ellipse((708, 238, 786, 316), fill="#E9F2F5")
draw.ellipse((474, 474, 550, 550), fill="#58D6D1")

glow = image.filter(ImageFilter.GaussianBlur(18))
image = Image.alpha_composite(glow, image)

for points, name in (
    (16, "icon_16x16.png"), (32, "icon_16x16@2x.png"),
    (32, "icon_32x32.png"), (64, "icon_32x32@2x.png"),
    (128, "icon_128x128.png"), (256, "icon_128x128@2x.png"),
    (256, "icon_256x256.png"), (512, "icon_256x256@2x.png"),
    (512, "icon_512x512.png"), (1024, "icon_512x512@2x.png"),
):
    image.resize((points, points), Image.Resampling.LANCZOS).save(ICONSET / name)

image.save(ROOT / "assets" / "NeonObservatory.png")
image.save(
    ROOT / "assets" / "NeonObservatory.ico",
    format="ICO",
    sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
)
