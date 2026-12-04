"""Generates assets/icon.ico (black circle, glowing white mic, green dot). Run once; the .ico is committed."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.ellipse((24, 24, S - 24, S - 24), fill=(12, 12, 14, 255), outline=(255, 255, 255, 60), width=14)

mic = Image.new("RGBA", (S, S), (0, 0, 0, 0))
m = ImageDraw.Draw(mic)
white = (255, 255, 255, 255)
m.rounded_rectangle((392, 200, 632, 600), radius=120, fill=white)          # head
m.arc((300, 380, 724, 740), start=0, end=180, fill=white, width=52)       # cradle
m.line((512, 740, 512, 830), fill=white, width=52)                       # stem
m.line((392, 830, 632, 830), fill=white, width=52)                       # base
glow = mic.filter(ImageFilter.GaussianBlur(28))
img = Image.alpha_composite(img, glow)
img = Image.alpha_composite(img, mic)
d = ImageDraw.Draw(img)
d.ellipse((700, 180, 820, 300), fill=(52, 230, 120, 255))                # live light

out = Path(__file__).resolve().parent.parent / "assets"
out.mkdir(exist_ok=True)
img.save(out / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
img.resize((256, 256), Image.LANCZOS).save(out / "icon.png")
print("wrote", out / "icon.ico")
