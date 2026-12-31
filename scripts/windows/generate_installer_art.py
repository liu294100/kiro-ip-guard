r"""Generate the installer wizard images (assets/installer/*.bmp) from the app icon.

Run with the build venv:  .venv\Scripts\python scripts\windows\generate_installer_art.py
The BMPs are committed, so CI does not need the Chinese fonts used here.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "assets" / "installer"
ICON = ROOT / "assets" / "kiro-ip-guard.png"
STOPS = ((12, 20, 48), (27, 20, 80), (7, 48, 74))
ACCENT = (34, 211, 238)
VIOLET = (167, 139, 250)
PINK = (244, 114, 182)

FONT_CANDIDATES = {
    "bold": ("C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/seguisb.ttf", "/System/Library/Fonts/PingFang.ttc"),
    "regular": ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/segoeui.ttf", "/System/Library/Fonts/PingFang.ttc"),
}


def font(kind: str, size: int) -> ImageFont.ImageFont:
    for path in FONT_CANDIDATES[kind]:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def gradient(t: float):
    t = max(0.0, min(1.0, t)) * (len(STOPS) - 1)
    i = min(int(t), len(STOPS) - 2)
    return mix(STOPS[i], STOPS[i + 1], t - i)


def wizard(scale: int) -> Image.Image:
    w, h = 164 * scale, 314 * scale
    img = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        draw.line([(0, y), (w, y)], fill=gradient(y / (h - 1)))
    step = 12 * scale
    for gx in range(step // 2, w, step):
        for gy in range(h // 2, h, step):
            fade = (gy - h / 2) / (h / 2)
            c = mix(gradient(gy / h), (59, 95, 150), 0.2 + 0.5 * fade)
            draw.rectangle([gx, gy, gx + scale, gy + scale], fill=c)
    glow = Image.new("RGB", (w, h), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx, cy, r = w // 2, int(h * 0.30), int(46 * scale)
    gd.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(10, 90, 110))
    glow = glow.filter(ImageFilter.GaussianBlur(18 * scale))
    img = Image.composite(img, img, Image.new("L", (w, h), 255))
    img = Image.fromarray(__import__("numpy").clip(__import__("numpy").asarray(img, dtype="int16") + __import__("numpy").asarray(glow, dtype="int16"), 0, 255).astype("uint8")) if _has_numpy() else img
    draw = ImageDraw.Draw(img)
    for i, (rr, t) in enumerate(((44, 0.25), (38, 0.45), (33, 0.7))):
        rad = rr * scale
        draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], outline=mix(gradient(cy / h), ACCENT, t), width=max(1, scale))
    if ICON.is_file():
        icon = Image.open(ICON).convert("RGBA").resize((56 * scale, 56 * scale), Image.LANCZOS)
        img.paste(icon, (cx - icon.width // 2, cy - icon.height // 2), icon)
    title = font("bold", 17 * scale)
    sub = font("regular", 10 * scale)
    for text, f, y, fill in (("Kiro IP Guard", title, int(h * 0.50), (245, 253, 255)),
                             ("Public IP region guard", sub, int(h * 0.50) + 26 * scale, (147, 164, 195)),
                             ("AI config · Migration", sub, int(h * 0.50) + 44 * scale, (147, 164, 195))):
        tw = draw.textlength(text, font=f)
        draw.text(((w - tw) / 2, y), text, font=f, fill=fill)
    for x in range(w):
        t = x / (w - 1)
        c = mix(ACCENT, VIOLET, t * 2) if t < 0.5 else mix(VIOLET, PINK, (t - 0.5) * 2)
        draw.line([(x, h - 3 * scale), (x, h)], fill=c)
    return img


def _has_numpy() -> bool:
    try:
        import numpy  # noqa: F401
        return True
    except ImportError:
        return False


def small(scale: int) -> Image.Image:
    s = 55 * scale
    img = Image.new("RGB", (s, s), (11, 16, 32))
    draw = ImageDraw.Draw(img)
    for y in range(s):
        draw.line([(0, y), (s, y)], fill=gradient(y / (s - 1)))
    draw.rounded_rectangle([1, 1, s - 2, s - 2], radius=10 * scale, outline=ACCENT, width=max(1, scale))
    if ICON.is_file():
        icon = Image.open(ICON).convert("RGBA").resize((40 * scale, 40 * scale), Image.LANCZOS)
        img.paste(icon, ((s - icon.width) // 2, (s - icon.height) // 2), icon)
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    wizard(1).save(OUT / "wizard.bmp")
    wizard(2).save(OUT / "wizard@2x.bmp")
    small(1).save(OUT / "wizard-small.bmp")
    small(2).save(OUT / "wizard-small@2x.bmp")
    print("Created installer images in", OUT)


if __name__ == "__main__":
    main()
