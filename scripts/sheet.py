#!/usr/bin/env python3
"""Contact sheet: many images on one page, each labelled with its file name, to choose from at a glance.

  sheet.py IMAGE_OR_DIR ... --out sheet.png [--cols 6] [--cell 320]
"""
import argparse
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.gif'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('inputs', nargs='+')
    ap.add_argument('--out', required=True)
    ap.add_argument('--cols', type=int, default=6)
    ap.add_argument('--cell', type=int, default=320)
    a = ap.parse_args()
    files = []
    for i in a.inputs:
        p = Path(i)
        files += sorted(f for f in p.iterdir() if f.suffix.lower() in EXTS) if p.is_dir() else [p]
    if not files:
        raise SystemExit('Inga bilder')
    cw, ch, lab = a.cell, a.cell * 9 // 16, 22
    rows = (len(files) + a.cols - 1) // a.cols
    sheet = Image.new('RGB', (a.cols * cw, rows * (ch + lab)), (18, 18, 22))
    try:
        font = ImageFont.truetype('/System/Library/Fonts/SFNSMono.ttf', 15)
    except OSError:
        font = ImageFont.load_default()
    d = ImageDraw.Draw(sheet)
    for i, f in enumerate(files):
        x, y = (i % a.cols) * cw, (i // a.cols) * (ch + lab)
        try:
            im = Image.open(f).convert('RGB')
        except Exception:
            continue
        im.thumbnail((cw - 6, ch - 6))
        sheet.paste(im, (x + (cw - im.width) // 2, y + (ch - im.height) // 2))
        d.text((x + 4, y + ch + 2), f.name[:38], fill=(200, 200, 210), font=font)
    sheet.save(a.out)
    print(f'{a.out}: {len(files)} bilder, {sheet.width}x{sheet.height}')


if __name__ == '__main__':
    main()
