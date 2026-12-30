"""Does anything on a finished sheet lie over the photographs?

Prints every layout with a caption, from the smallest letters to the largest,
with a plain colour in place of each photograph. Whatever is not that colour
any more afterwards was painted over a picture.

    python3 tests/test_sheets.py

Needs no camera, no printer and no config.json.
"""
import dataclasses
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageChops

from booth.captions import Style, Words
from booth.layouts import build_layouts, compose, prepare
from booth.overlays import build_background
from booth.scenes import build_scenes

work = Path(tempfile.mkdtemp(prefix="sheets-"))
COLOURS = [(40, 60, 90), (90, 50, 70), (50, 90, 60), (110, 80, 30)]
photos = []
for i, colour in enumerate(COLOURS):
    photos.append(work / f"photo-{i}.png")
    Image.new("RGB", (900, 600), colour).save(photos[-1])

looked = 0
for size_mm in (2.0, 4.5, 6.4, 9.0, 16.0):
    for layout in build_layouts(size_mm).values():
        if layout.text_area is None:
            continue
        for title, subtitle in (("Unsere Feier", ""),
                                ("Hochzeit von Maximiliane und Christopher", "12.07.2026")):
            small = dataclasses.replace(layout, canvas=(1200, round(1200 * layout.canvas[1]
                                                                    / layout.canvas[0])))
            area = layout.text_area
            words = Words(title, subtitle, Style(size_mm=size_mm),
                          (area.x, area.y, area.w, area.h))
            made = compose(small, photos, words=words, output_path=work / "sheet.jpg",
                           jpeg_quality=95)
            sheet = Image.open(made).convert("RGB")
            for frame, colour in zip(small.frames, COLOURS):
                x, y, w, h = frame.px(small.canvas)
                inside = sheet.crop((x + 4, y + 4, x + w - 4, y + h - 4))
                off = ImageChops.difference(inside, Image.new("RGB", inside.size, colour))
                far = off.convert("L").point(lambda v: 255 if v > 12 else 0)
                # The rounded corners belong to the sheet, not to the picture.
                r = max(4, round(min(w, h) * 0.04))
                for cx in (0, far.width - r):
                    for cy in (0, far.height - r):
                        far.paste(0, (cx, cy, cx + r, cy + r))
                looked += 1
                painted = far.histogram()[255]
                if painted:
                    print(f"  FEHLER {layout.id}, {size_mm:g} mm, {title!r}: "
                          f"{painted} Bildpunkte einer Aufnahme sind übermalt")
                    raise SystemExit(1)
print(f"  ok   {looked} Aufnahmen angesehen, auf keiner liegt etwas")

# On the booth the sheet is begun before the last photograph is taken. It has
# to be the same sheet, also when the photographs turn out larger than expected.
large = [work / f"large-{i}.jpg" for i in range(4)]
for path, colour in zip(large, COLOURS):
    Image.new("RGB", (3888, 2592), colour).save(path)
fir = build_background((3600, 2400), "christmas-fir", work / "bg.png")
halves = 0
for layout, ground in ((build_layouts(6.4)["grid3_text"], fir), (build_layouts(6.4)["single"], None),
                       (build_scenes()["tv-retro"], None)):
    for shots, expected in ((photos, 900), (large, 3888), (large, 900)):
        whole = compose(layout, shots, background_path=ground, output_path=work / "whole.jpg")
        begun = compose(layout, shots, background_path=ground, output_path=work / "begun.jpg",
                        prepared=prepare(layout, ground, expected))
        halves += 1
        if whole.read_bytes() != begun.read_bytes():
            print(f"  FEHLER {layout.id}: vorbereitet sieht das Blatt anders aus")
            raise SystemExit(1)
print(f"  ok   {halves} Blätter sind vorbereitet genau dieselben")
