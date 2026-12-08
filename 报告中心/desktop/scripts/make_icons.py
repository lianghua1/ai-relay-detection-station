import os

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "src-tauri", "icons")
os.makedirs(OUT, exist_ok=True)

S = 2048
FINAL = 1024


def linear_gradient(size, top, bottom):
    y = np.linspace(0, 1, size).reshape(size, 1)
    t = np.repeat(y, size, axis=1)
    c1 = np.array(top, dtype=float)
    c2 = np.array(bottom, dtype=float)
    arr = c1[None, None, :] * (1 - t[:, :, None]) + c2[None, None, :] * t[:, :, None]
    return Image.fromarray(arr.astype(np.uint8), "RGB").convert("RGBA")


img = linear_gradient(S, (248, 250, 255), (219, 230, 245))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.24), fill=255)
img.putalpha(mask)

ov = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(ov)
cx, cy, r = int(S * 0.465), int(S * 0.435), int(S * 0.265)
d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255, 210), outline=(23, 50, 77, 255), width=38)
for i, y in enumerate((0.36, 0.44, 0.52)):
    x1 = int(S * 0.32)
    x2 = int(S * (0.56 if i < 2 else 0.50))
    yy = int(S * y)
    d.line([(x1, yy), (x2, yy)], fill=(59, 130, 246, 235), width=26)
d.line([(int(S * 0.345), int(S * 0.60)), (int(S * 0.43), int(S * 0.675)), (int(S * 0.57), int(S * 0.50))],
       fill=(22, 163, 74, 255), width=30, joint="curve")
start = (cx + int(r * 0.72), cy + int(r * 0.72))
end = (int(S * 0.775), int(S * 0.775))
d.line([start, end], fill=(23, 50, 77, 255), width=56)
d.ellipse([end[0] - 28, end[1] - 28, end[0] + 28, end[1] + 28], fill=(23, 50, 77, 255))
img.alpha_composite(ov)

img = img.resize((FINAL, FINAL), Image.LANCZOS)
img.save(os.path.join(OUT, "icon.png"))
for name, size in (("32x32.png", 32), ("128x128.png", 128), ("128x128@2x.png", 256)):
    img.resize((size, size), Image.LANCZOS).save(os.path.join(OUT, name))
img.save(os.path.join(OUT, "icon.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icons written to", os.path.abspath(OUT))