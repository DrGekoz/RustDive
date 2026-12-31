#!/usr/bin/env python3
"""Reproduce rustdive-icon.svg as PNG and multi-size ICO using Pillow.

Run from any directory: python assets/export_icon.py
The vector coordinates below mirror the adjacent, original SVG; no network or
external artwork is used. Pillow is required. Output paths are alongside it.
"""
from pathlib import Path
from PIL import Image, ImageDraw

SIZE = 1024
SCALE = SIZE / 512


def box(values):
    return tuple(round(v * SCALE) for v in values)


def cubic(a, b, c, d, steps=36):
    out = []
    for i in range(1, steps + 1):
        t = i / steps
        u = 1 - t
        out.append(tuple(u**3 * a[k] + 3*u*u*t*b[k] + 3*u*t*t*c[k] + t**3*d[k] for k in (0, 1)))
    return out


def droplet(draw, color, start, curves):
    points = [start]
    current = start
    for control1, control2, end in curves:
        points.extend(cubic(current, control1, control2, end))
        current = end
    draw.polygon([box(p) for p in points], fill=color)


def main():
    image = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for bounds, radius, color in [
        ((50, 62, 462, 472), 102, '#17080d'),
        ((50, 42, 462, 452), 102, '#48202a'),
        ((65, 54, 447, 429), 89, '#110e13'),
        ((79, 66, 433, 403), 76, '#27131b'),
    ]:
        draw.rounded_rectangle(box(bounds), radius=round(radius * SCALE), fill=color)
    droplet(draw, '#b71733', (256, 119), [
        ((232, 158), (177, 214), (177, 272)), ((177, 319), (211, 351), (256, 351)),
        ((301, 351), (335, 319), (335, 272)), ((335, 214), (280, 158), (256, 119)),
    ])
    droplet(draw, '#dd2945', (256, 148), [
        ((238, 178), (197, 222), (197, 269)), ((197, 305), (222, 329), (256, 329)),
        ((289, 329), (315, 305), (315, 269)), ((315, 222), (274, 178), (256, 148)),
    ])
    shine = [(216, 263)] + cubic((216, 263), (216, 234), (229, 209), (241, 194))
    draw.line([box(p) for p in shine], fill='#ffb4bd', width=round(12*SCALE), joint='curve')
    for x, y in (shine[0], shine[-1]):
        draw.ellipse(box((x-6, y-6, x+6, y+6)), fill='#ffb4bd')
    draw.line([box((104, 381)), box((408, 381))], fill='#702d3c', width=round(7*SCALE))
    for x in (104, 408):
        draw.ellipse(box((x-3.5, 377.5, x+3.5, 384.5)), fill='#702d3c')
    image = image.resize((512, 512), Image.Resampling.LANCZOS)
    directory = Path(__file__).resolve().parent
    image.save(directory / 'rustdive-icon.png')
    image.save(directory / 'rustdive-icon.ico', sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])


if __name__ == '__main__':
    main()
