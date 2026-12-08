import math
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "assets", "logo-candidates")
os.makedirs(OUT, exist_ok=True)

FINAL = 512
SS = 4
S = FINAL * SS
MINT = (53, 224, 161)

FONT_CN = r"C:\Windows\Fonts\msyhbd.ttc"
FONT_CN_REG = r"C:\Windows\Fonts\msyh.ttc"


def font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        return ImageFont.load_default()


def linear_gradient(size, top, bottom, diag=False):
    y = np.linspace(0, 1, size).reshape(size, 1)
    if diag:
        x = np.linspace(0, 1, size).reshape(1, size)
        t = x * 0.55 + y * 0.45
    else:
        t = np.repeat(y, size, axis=1)
    c1 = np.array(top, dtype=float)
    c2 = np.array(bottom, dtype=float)
    arr = c1[None, None, :] * (1 - t[:, :, None]) + c2[None, None, :] * t[:, :, None]
    return Image.fromarray(arr.astype(np.uint8), "RGB").convert("RGBA")


def rounded_mask(size, radius):
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return mask


def base_icon(top, bottom, radius_ratio=0.24, diag=False):
    bg = linear_gradient(S, top, bottom, diag)
    bg.putalpha(rounded_mask(S, int(S * radius_ratio)))
    return bg


def overlay():
    return Image.new("RGBA", (S, S), (0, 0, 0, 0))


def glow_dot(layer, center, radius, color):
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx, cy = center
    gd.ellipse([cx - radius * 2.6, cy - radius * 2.6, cx + radius * 2.6, cy + radius * 2.6], fill=color)
    glow = glow.filter(ImageFilter.GaussianBlur(radius * 1.4))
    layer.alpha_composite(glow)


def save_master(master, name):
    master.resize((FINAL, FINAL), Image.LANCZOS).save(os.path.join(OUT, name))
    return master


def logo_radar():
    img = base_icon((10, 16, 30), (18, 36, 58), diag=True)
    ov = overlay()
    d = ImageDraw.Draw(ov)
    c = (S // 2, S // 2)
    for radius, width, alpha in ((640, 26, 95), (485, 26, 140), (330, 28, 185)):
        d.ellipse([c[0] - radius, c[1] - radius, c[0] + radius, c[1] + radius], outline=(53, 224, 161, alpha), width=width)
    d.pieslice([c[0] - 660, c[1] - 660, c[0] + 660, c[1] + 660], start=-58, end=24, fill=(53, 224, 161, 52))
    end = (c[0] + int(650 * math.cos(math.radians(-58))), c[1] + int(650 * math.sin(math.radians(-58))))
    d.line([c, end], fill=(53, 224, 161, 230), width=24)
    glow_dot(ov, c, 95, (53, 224, 161, 150))
    d.ellipse([c[0] - 52, c[1] - 52, c[0] + 52, c[1] + 52], fill=(53, 224, 161, 255))
    d.ellipse([c[0] - 20, c[1] - 20, c[0] + 20, c[1] + 20], fill=(230, 255, 246, 255))
    for angle in range(0, 360, 45):
        a = math.radians(angle)
        x1, y1 = c[0] + 690 * math.cos(a), c[1] + 690 * math.sin(a)
        x2, y2 = c[0] + 730 * math.cos(a), c[1] + 730 * math.sin(a)
        d.line([x1, y1, x2, y2], fill=(53, 224, 161, 120), width=14)
    img.alpha_composite(ov)
    return img


def logo_shield():
    img = base_icon((12, 18, 28), (8, 12, 20), diag=True)
    ov = overlay()
    d = ImageDraw.Draw(ov)
    pts = [(0.50, 0.09), (0.85, 0.21), (0.85, 0.48), (0.77, 0.65), (0.50, 0.90), (0.23, 0.65), (0.15, 0.48), (0.15, 0.21)]
    poly = [(x * S, y * S) for x, y in pts]
    d.polygon(poly, fill=(53, 224, 161, 26))
    d.line(poly + [poly[0]], fill=(53, 224, 161, 235), width=30, joint="curve")
    check = [(0.34 * S, 0.50 * S), (0.46 * S, 0.62 * S), (0.68 * S, 0.36 * S)]
    d.line(check, fill=(230, 255, 246, 255), width=62, joint="curve")
    for x, y in check:
        d.ellipse([x - 31, y - 31, x + 31, y + 31], fill=(230, 255, 246, 255))
    img.alpha_composite(ov)
    return img


def logo_magnifier():
    img = base_icon((248, 250, 255), (219, 230, 245), diag=True)
    ov = overlay()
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
    return img


def logo_stamp():
    img = base_icon((248, 243, 234), (232, 220, 202), diag=True)
    stamp = overlay()
    d = ImageDraw.Draw(stamp)
    c = (S // 2, S // 2)
    d.ellipse([c[0] - 490, c[1] - 490, c[0] + 490, c[1] + 490], outline=(180, 67, 58, 245), width=40)
    d.ellipse([c[0] - 430, c[1] - 430, c[0] + 430, c[1] + 430], outline=(180, 67, 58, 150), width=14)
    f = font(FONT_CN, 560)
    d.text(c, "检", font=f, fill=(180, 67, 58, 255), anchor="mm", stroke_width=8, stroke_fill=(180, 67, 58, 255))
    for angle in (205, 335):
        a = math.radians(angle)
        x, y = c[0] + 390 * math.cos(a), c[1] + 390 * math.sin(a)
        d.ellipse([x - 16, y - 16, x + 16, y + 16], fill=(180, 67, 58, 220))
    stamp = stamp.rotate(-8, resample=Image.BICUBIC, center=c)
    img.alpha_composite(stamp)
    return img


def logo_pulse():
    img = base_icon((21, 19, 43), (36, 27, 69), diag=True)
    ov = overlay()
    d = ImageDraw.Draw(ov)
    c = (S // 2, S // 2)
    for radius, width, alpha in ((780, 18, 70), (650, 26, 130)):
        d.ellipse([c[0] - radius, c[1] - radius, c[0] + radius, c[1] + radius], outline=(34, 211, 238, alpha), width=width)
    pts = [(0.12, 0.52), (0.30, 0.52), (0.38, 0.52), (0.43, 0.31), (0.49, 0.72), (0.55, 0.42), (0.60, 0.52), (0.88, 0.52)]
    line = [(x * S, y * S) for x, y in pts]
    d.line(line, fill=(34, 211, 238, 40), width=88, joint="curve")
    d.line(line, fill=(34, 211, 238, 110), width=50, joint="curve")
    d.line(line, fill=(165, 243, 252, 255), width=24, joint="curve")
    for x, y in (line[0], line[-1]):
        d.ellipse([x - 22, y - 22, x + 22, y + 22], fill=(165, 243, 252, 255))
    img.alpha_composite(ov)
    return img


def logo_monogram():
    img = base_icon((10, 14, 20), (18, 27, 38), diag=True)
    ov = overlay()
    d = ImageDraw.Draw(ov)
    c = (S // 2, S // 2 - 60)
    d.text(c, "检", font=font(FONT_CN, 560), fill=(53, 224, 161, 255), anchor="mm")
    bar_w, bar_h = 250, 20
    y = int(S * 0.70)
    d.rounded_rectangle([c[0] - bar_w, y, c[0] + bar_w, y + bar_h], radius=bar_h // 2, fill=(53, 224, 161, 235))
    d.text((c[0], int(S * 0.78)), "REPORT CENTER", font=font(r"C:\Windows\Fonts\segoeuib.ttf", 54), fill=(120, 140, 160, 220), anchor="mm")
    img.alpha_composite(ov)
    return img


def build_overview(items):
    cols, rows = 3, 2
    cw, ch = 460, 520
    gap = 36
    pad = 48
    scale = 2
    W = (cw * cols + gap * (cols - 1) + pad * 2) * scale
    H = (ch * rows + gap * (rows - 1) + pad * 2) * scale
    bg = Image.new("RGB", (W, H), (243, 245, 248))
    d = ImageDraw.Draw(bg)
    f_title = font(FONT_CN, 34 * scale)
    f_num = font(r"C:\Windows\Fonts\segoeuib.ttf", 26 * scale)
    f_sub = font(FONT_CN_REG, 24 * scale)
    for idx, (title, sub, master) in enumerate(items):
        col, row = idx % cols, idx // cols
        x = (pad + col * (cw + gap)) * scale
        y = (pad + row * (ch + gap)) * scale
        card = Image.new("RGB", (cw * scale, ch * scale), (255, 255, 255))
        cd = ImageDraw.Draw(card)
        cd.rounded_rectangle([0, 0, cw * scale - 1, ch * scale - 1], radius=28 * scale, outline=(228, 232, 238), width=2 * scale)
        icon = master.resize((350 * scale, 350 * scale), Image.LANCZOS)
        card.paste(icon, (int((cw - 350) / 2 * scale), 40 * scale), icon)
        cd.text((44 * scale, 414 * scale), f"0{idx + 1}", font=f_num, fill=(120, 130, 145))
        cd.text((104 * scale, 410 * scale), title, font=f_title, fill=(24, 30, 40))
        cd.text((104 * scale, 458 * scale), sub, font=f_sub, fill=(120, 130, 145))
        bg.paste(card, (x, y))
    bg = bg.resize((W // scale, H // scale), Image.LANCZOS)
    bg.save(os.path.join(OUT, "00-overview.png"))


def main():
    items = [
        ("雷达脉冲", "监测扫描 · 延续现有识别", logo_radar()),
        ("安全盾牌", "可信防伪 · 检测通过", logo_shield()),
        ("报告放大镜", "审阅细节 · 报告核查", logo_magnifier()),
        ("检测印章", "行业公章 · 权威结论", logo_stamp()),
        ("信号波形", "模型探测 · 持续监测", logo_pulse()),
        ("检字标", "极简品牌 · 一眼识别", logo_monogram()),
    ]
    names = ["01-radar.png", "02-shield.png", "03-magnifier.png", "04-stamp.png", "05-pulse.png", "06-monogram.png"]
    for (_, _, master), name in zip(items, names):
        save_master(master, name)
    build_overview(items)
    print("written:", os.path.abspath(OUT))


if __name__ == "__main__":
    main()