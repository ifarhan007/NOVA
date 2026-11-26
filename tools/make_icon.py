"""Draws NOVA's hexagon logo into ui/nova.ico."""
import math
import os

from PIL import Image, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.ellipse((8, 8, S - 8, S - 8), fill=(5, 10, 22, 255))


def hexagon(r):
    c = S / 2
    return [(c + r * math.cos(math.radians(a)), c + r * math.sin(math.radians(a))) for a in range(0, 360, 60)]


glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(glow).polygon(hexagon(92), outline=(0, 229, 255, 255), width=18)
img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(10)))
d.polygon(hexagon(92), outline=(0, 229, 255, 255), width=16)
d.ellipse((S / 2 - 26, S / 2 - 26, S / 2 + 26, S / 2 + 26), fill=(0, 229, 255, 255))
img.save(os.path.join(ROOT, "ui", "nova.ico"), sizes=[(256, 256), (64, 64), (48, 48), (32, 32), (16, 16)])
print("ok")
