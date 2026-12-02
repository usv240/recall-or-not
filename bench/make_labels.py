"""Render a sample printed label image for each preset (data/labels/<id>.png).

These are sample label images built from each product's published label details, so the
preset games exercise Claude Sonnet 4.6 vision on small print, like a real photo would.
"""
import json
import os
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "labels")
os.makedirs(OUT, exist_ok=True)


def font(size, bold=False):
    for name in (["arialbd.ttf", "Arial Bold.ttf"] if bold else ["arial.ttf", "Arial.ttf"]):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


presets = json.load(open(os.path.join(ROOT, "data", "presets.json")))
for p in presets:
    parts = [s.strip() for s in p["label_text"].split("|")]
    rnd = random.Random(p["id"])
    W, H = 900, 560
    bg = (rnd.randint(40, 70),) * 3  # product casing
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    # the sticker
    x0, y0, x1, y1 = 70, 60, W - 70, H - 60
    d.rounded_rectangle((x0, y0, x1, y1), radius=18, fill=(236, 234, 228))
    y = y0 + 34
    d.text((x0 + 36, y), parts[0], font=font(34, True), fill=(20, 20, 20))
    y += 62
    for line in parts[1:]:
        d.text((x0 + 36, y), line, font=font(26), fill=(35, 35, 35))
        y += 40
    small = ("Li-ion battery. Do not disassemble, puncture or incinerate. Keep away from heat. "
             "Made in China. Designed in USA.")
    d.text((x0 + 36, y1 - 92), small[:70], font=font(17), fill=(70, 70, 70))
    d.text((x0 + 36, y1 - 66), small[70:], font=font(17), fill=(70, 70, 70))
    for i, mark in enumerate(["CE", "FC", "UL", "RoHS"]):
        bx = x1 - 300 + i * 70
        d.rectangle((bx, y1 - 70, bx + 54, y1 - 30), outline=(60, 60, 60), width=2)
        d.text((bx + 8, y1 - 64), mark, font=font(20, True), fill=(60, 60, 60))
    img = img.rotate(rnd.uniform(-4, 4), resample=Image.BICUBIC, expand=False, fillcolor=bg)
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    img.save(os.path.join(OUT, f"{p['id']}.png"), optimize=True)
print("labels:", len(presets), "->", OUT)
