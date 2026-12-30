"""Photographs into a scene, so that sheet and picture become one.

The hard part is done beforehand, see tools/build-scenes.py: which point of a
photograph belongs where, what lies in front of it, which shadows fall on it
and which reflections lie over it. What is left for the booth is pulling the
photographs into their places and laying the artwork over them.

It has a gigabyte in all, so the sheet is worked through in strips. A whole
sheet with transparency is fifteen megabytes, and this used to hold three of
them at the same time.
"""

from __future__ import annotations

import json
import logging
import math
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ASSETS = Path(__file__).resolve().parent / "assets" / "scenes"

#: Rows of the sheet worked on at a time.
STRIP = 256
#: Photographs worked on at a time. The booth has four cores, and one of them
#: keeps the screen going.
HANDS = 3
#: How wide the artwork is, for the sheet and as a copy for the screens. See
#: tools/build-scenes.py.
SHEET_W, SCREEN_W = 2400, 900
#: How far a photograph runs on beyond its own edge, as a share of its width.
#: The opening is soft at its rim, and something has to show through there.
SPILL = 0.012
#: As much for the watercolour, whose ragged paint reaches further out.
WET_SPILL = 0.05


# -- the artwork ------------------------------------------------------------------------
#: The artwork used last, ready to be laid over a sheet. One, because an
#: evening mostly prints one template, and each is fifteen megabytes.
_kept: dict[str, Any] = {}
_kept_lock = threading.Lock()


def artwork(layout, width: int, keep: bool = False):
    """A scene's artwork with its openings, its number painted in, colours weighted.

    "Weighted" is Pillow's RGBa: the colour is multiplied by the opacity.
    Scaled in plain RGBA, the colour of transparent points gets mixed into
    their neighbours and leaves fringes around every opening.
    """
    from PIL import Image  # noqa: PLC0415

    with _kept_lock:
        if _kept.get("id") == layout.id and _kept["art"].width >= width:
            return _kept["art"]
    number = (layout.look or {}).get("number")
    with Image.open(overlay_file(layout, width)) as raw:
        if number:
            art = raw.convert("RGBA")
            put_number(art, number)
            art = art.convert("RGBa")
        else:
            art = raw.convert("RGBa")
    if keep:
        with _kept_lock:
            _kept.update(id=layout.id, art=art)
    return art


def overlay_file(layout, width: int) -> Path:
    """The artwork in the size that serves: a small copy is there for the screens."""
    return ASSETS / f"{layout.overlay}-{SCREEN_W if width <= SCREEN_W else SHEET_W}.webp"


@lru_cache(maxsize=1)
def _digit_cells() -> list[list[int]]:
    return json.loads((ASSETS / "digits.cells").read_text(encoding="utf-8"))


def put_number(art, number: dict[str, Any]) -> None:
    """The age, set in golden foil balloons that float in front of the wall."""
    from PIL import Image, ImageFilter  # noqa: PLC0415

    cells = _digit_cells()
    with Image.open(ASSETS / "digits.webp") as raw:
        strip = raw.convert("RGBA")
    parts = [strip.crop((x, 0, x + w, strip.height))
             for x, w in (cells[int(c)] for c in str(number["value"]))]
    del strip
    x, y, w, h = (round(v * s) for v, s in zip(number["box"], (art.width, art.height) * 2))
    down = bool(number.get("stacked"))
    # Balloons touch, they do not stand apart like letters.
    lap = -0.02 if down else -0.05
    tall = parts[0].height
    long = sum(p.height if down else p.width for p in parts) + lap * tall * (len(parts) - 1)
    broad = max(p.width for p in parts) if down else tall
    k = min(w / (broad if down else long), h / (long if down else broad))
    along = (h - long * k) / 2 if down else (w - long * k) / 2
    # Only the corner of the artwork they stand in, with room for the shadow.
    room = round(tall * k * 0.45)
    left, top = max(0, x - room), max(0, y - room)
    spot = art.crop((left, top, min(art.width, x + w + room), min(art.height, y + h + room)))
    layer = Image.new("RGBA", spot.size, (0, 0, 0, 0))
    for part in parts:
        size = (max(1, round(part.width * k)), max(1, round(part.height * k)))
        at = ((x + round((w - size[0]) / 2), y + round(along)) if down
              else (x + round(along), y + round((h - size[1]) / 2)))
        layer.alpha_composite(part.convert("RGBa").resize(size, Image.LANCZOS).convert("RGBA"),
                              (at[0] - left, at[1] - top))
        along += (part.height if down else part.width) * k + lap * tall * k
    # Two shadows: a narrow dark one where a balloon is close to the wall,
    # a wide soft one further down, because the light comes from the upper left.
    solid = layer.getchannel("A")
    for away, soft, amount in ((0.10, 0.10, 0.34), (0.035, 0.03, 0.42)):
        shift = round(tall * k * away)
        shade = Image.new("L", spot.size, 0)
        shade.paste(solid, (shift, shift))
        shade = shade.filter(ImageFilter.GaussianBlur(tall * k * soft)).point(
            lambda v: round(v * amount))
        spot.alpha_composite(Image.merge("RGBA", [Image.new("L", spot.size, c)
                                                  for c in (4, 6, 16)] + [shade]))
    spot.alpha_composite(layer)
    art.paste(spot, (left, top))


# -- the photographs --------------------------------------------------------------------
def _toned(photo, look: dict[str, Any]):
    """The light of the scene on the photograph: a warm lamp, faded paper."""
    from PIL import ImageEnhance  # noqa: PLC0415

    if look.get("saturation"):
        photo = ImageEnhance.Color(photo).enhance(float(look["saturation"]))
    tint, black = look.get("tint"), float(look.get("black") or 0)
    if tint or black:
        photo = photo.point([min(255, round(255 * black + (1 - black) * v * float(c)))
                             for c in (tint or (1, 1, 1)) for v in range(256)])
    return photo


def _spilled(photo, share: float, soft: bool):
    """The photograph with a rim around it that carries on its outermost colours."""
    from PIL import Image, ImageFilter  # noqa: PLC0415

    by = max(3, round(photo.width * share))
    size = (photo.width + 2 * by, photo.height + 2 * by)
    if soft:
        tiny = photo.resize((max(1, photo.width // 8), max(1, photo.height // 8)), Image.BOX)
        ground = tiny.filter(ImageFilter.GaussianBlur(by / 10)).resize(size, Image.BICUBIC)
    else:
        ground = photo.resize(size, Image.BILINEAR)
    ground.paste(photo, (by, by))
    return ground, by


def _painted(photo):
    """Wet paint: towards the rim the photograph loses its detail and runs."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter  # noqa: PLC0415

    w, h = photo.size
    small = (max(1, w // 8), max(1, h // 8))
    rim = w * 0.024
    mask = Image.new("L", small, 0)
    ImageDraw.Draw(mask).rectangle([0, 0, small[0], small[1]], fill=255)
    frame = Image.new("L", (small[0] + 60, small[1] + 60), 0)
    frame.paste(mask, (30, 30))
    frame = frame.filter(ImageFilter.GaussianBlur(rim / 8))
    ramp = [round(255 * min(1.0, max(0.0, (1 - v / 255) / 0.42)) ** 1.3) for v in range(256)]
    mask = (frame.crop((30, 30, 30 + small[0], 30 + small[1])).point(ramp)
            .resize((w, h), Image.BICUBIC))
    runny = photo.resize((max(1, w // 4), max(1, h // 4)), Image.BOX)
    runny = ImageEnhance.Color(runny.filter(ImageFilter.GaussianBlur(rim * 0.11))).enhance(1.35)
    return Image.composite(runny.resize((w, h), Image.BICUBIC), photo, mask)


#: How wide a photograph is while it is being drawn as a comic. On paper it
#: is sixty-six millimetres, and the ink lines should not get any finer.
COMIC_W = 1080


def _drawn(photo):
    """A photograph as a comic panel: flat colours, ink lines, printing dots."""
    from PIL import Image, ImageChops, ImageEnhance, ImageFilter  # noqa: PLC0415

    size = (COMIC_W, round(COMIC_W / 1.5))
    photo = photo.resize(size, Image.LANCZOS)
    grey = photo.convert("L")
    # Flat colours. Small, because the median is the slow part and it is
    # there to take detail away.
    flat = photo.resize((size[0] // 2, size[1] // 2), Image.BOX)
    for _ in range(2):
        flat = flat.filter(ImageFilter.MedianFilter(3))
    flat = ImageEnhance.Contrast(ImageEnhance.Color(flat).enhance(1.45)).enhance(1.14)
    flat = flat.resize(size, Image.BICUBIC)

    def step(v: int) -> int:
        level = v / 255
        flattened = (int(level * 6) + .5) / 6
        amount = .22 * min(1.0, max(0.0, (.72 - level) / .1))
        return round(255 * min(1.0, level + amount * (flattened - level)))

    luma, cb, cr = flat.convert("YCbCr").split()
    flat = Image.merge("YCbCr", (luma.point([step(v) for v in range(256)]), cb, cr)).convert("RGB")

    # Dots in the shadows, on the slanted grid of old printing.
    want = luma.point([round(255 * min(.42, max(0.0, .62 - v / 255)) / .42) for v in range(256)])
    dots = ImageChops.add(want, _dots(size), 1, 18 - 255).point(
        [round(255 * .26 * min(1.0, max(0.0, (v - 18) / 255 * 7 + .5))) for v in range(256)])
    # Ink where the photograph turns dark quickly.
    fine = grey.filter(ImageFilter.GaussianBlur(1.0))
    wide = grey.filter(ImageFilter.GaussianBlur(3.0))
    ink = ImageChops.subtract(wide, fine).point(
        [round(255 * .88 * min(1.0, max(0.0, (v / 255 - .018) * 16))) for v in range(256)])
    black = Image.new("RGB", size, "#0B0A09")
    return Image.composite(black, Image.composite(black, flat, dots), ink)


@lru_cache(maxsize=1)
def _dots(size: tuple[int, int]):
    """The grid of the printing dots: bright in the middle of a dot, dark between."""
    from PIL import Image  # noqa: PLC0415

    # One period of the slanted grid, drawn once and laid side by side.
    side = 9
    cell = Image.new("L", (side, side))
    cell.putdata([round(236 * (.5 + .5 * math.cos(2 * math.pi * (x + y) / side)
                               * math.cos(2 * math.pi * (x - y) / side)))
                  for y in range(side) for x in range(side)])
    row = Image.new("L", (size[0], side))
    for x in range(0, size[0], side):
        row.paste(cell, (x, 0))
    grid = Image.new("L", size)
    for y in range(0, size[1], side):
        grid.paste(row, (0, y))
    return grid


def _load(path: Path, width: int):
    """A photograph, cut to three to two and no larger than it is needed."""
    from PIL import Image  # noqa: PLC0415

    from .layouts import _fit_cover  # noqa: PLC0415

    size = (width, round(width / 1.5))
    with Image.open(path) as raw:
        raw.draft("RGB", size)
        return _fit_cover(raw.convert("RGB"), *size)


def bent_photo(size: tuple[int, int], frame, path: Path, look: dict[str, Any]):
    """One photograph bent to its opening: picture, place on the sheet, mask."""
    from PIL import Image  # noqa: PLC0415

    kind = look.get("look")
    photo = _load(Path(path), max(60, round(frame.w * size[0] * 1.04)))
    if kind == "comic":
        photo = _drawn(photo)
    photo = _toned(photo, look)
    wet = kind == "watercolour"
    if wet:
        photo = _painted(photo)
    w, h = photo.size
    photo, by = _spilled(photo, WET_SPILL if wet else SPILL, wet)

    bend = frame.bend
    x0, y0 = round(bend.box[0] * size[0]), round(bend.box[1] * size[1])
    x1, y1 = round(bend.box[2] * size[0]), round(bend.box[3] * size[1])
    cols, rows = bend.grid
    xs = [round(i * (x1 - x0) / cols) for i in range(cols + 1)]
    ys = [round(j * (y1 - y0) / rows) for j in range(rows + 1)]

    def spot(i: int, j: int) -> tuple[float, float]:
        u, v = bend.points[j * (cols + 1) + i]
        return by + u * w, by + v * h

    mesh = [((xs[i], ys[j], xs[i + 1], ys[j + 1]),
             (*spot(i, j), *spot(i, j + 1), *spot(i + 1, j + 1), *spot(i + 1, j)))
            for j in range(rows) for i in range(cols)]
    pulled = photo.transform((x1 - x0, y1 - y0), Image.MESH, mesh, Image.BICUBIC)
    return pulled, (x0, y0), _covered(pulled.size, photo.size, mesh)


def _covered(size: tuple[int, int], photo: tuple[int, int], mesh: list):
    """Where a bent photograph really is, or nothing if it fills its box.

    The box around a tilted opening reaches over its neighbour. Drawn at a
    quarter of the size: the edge lies well behind the rim of the opening.
    """
    from PIL import Image  # noqa: PLC0415

    k = 4
    small = (math.ceil(size[0] / k), math.ceil(size[1] / k))
    full = Image.new("L", (math.ceil(photo[0] / k), math.ceil(photo[1] / k)), 255)
    mask = full.transform(small, Image.MESH, [
        ((box[0] // k, box[1] // k,
          small[0] if box[2] == size[0] else box[2] // k,
          small[1] if box[3] == size[1] else box[3] // k),
         tuple(v / k for v in quad)) for box, quad in mesh], Image.NEAREST)
    if mask.getextrema()[0] == 255:
        return None
    return mask.resize(size, Image.BILINEAR, box=(0, 0, size[0] / k, size[1] / k))


# -- the sheet --------------------------------------------------------------------------
def _light(sheet):
    """The light the photographs give off, spread out, as a very small picture."""
    from PIL import Image, ImageFilter  # noqa: PLC0415

    size = (300, 200)
    return sheet.resize(size, Image.BOX, reducing_gap=2.0).filter(ImageFilter.GaussianBlur(5.8))


def _reflection(sheet, start: float, stretch: float):
    """The photograph upside down, as wet ground shows it: tall and blurred."""
    from PIL import Image  # noqa: PLC0415

    first = round(start * sheet.height)
    deep = (sheet.height - first) * stretch
    source = sheet.resize((sheet.width // 8, max(2, (sheet.height - first) // 32)), Image.BOX,
                          box=(0, max(0, first - deep), sheet.width, first))
    return source.transpose(Image.FLIP_TOP_BOTTOM)


def _strip(picture, size: tuple[int, int], top: int, bottom: int, whole: float):
    """Rows `top` to `bottom` of a picture as if it were scaled to the whole sheet."""
    from PIL import Image  # noqa: PLC0415

    k = picture.height / whole
    if k == 1 and picture.width == size[0]:
        return picture.crop((0, top, size[0], bottom))
    return picture.resize((size[0], bottom - top), Image.BICUBIC,
                          box=(0, top * k, picture.width, bottom * k))


def paint(layout, shot_paths: list[Path], size: tuple[int, int], keep: bool = False):
    """The finished sheet of a scene, everything but its caption."""
    from PIL import Image, ImageChops  # noqa: PLC0415

    look = layout.look or {}
    sheet = Image.new("RGB", size, "#000000" if look.get("glow") else layout.background_colour)
    # Side by side: decoding and bending leave the interpreter free, and four
    # pictures one after the other took the booth five seconds. Laid down in
    # their order, one may reach over the next.
    with ThreadPoolExecutor(HANDS) as hands:
        for photo, at, mask in hands.map(
                lambda job: bent_photo(size, job[0], job[1], look.get("photo") or {}),
                zip(layout.frames, shot_paths)):
            sheet.paste(photo, at, mask)

    def grey(name: str | None):
        if not name:
            return None
        with Image.open(ASSETS / name) as raw:
            return raw.convert("RGB")

    glow_map, mirror = grey(look.get("glow")), look.get("mirror") or {}
    glow = _light(sheet) if glow_map else None
    wet_map = grey(mirror.get("map"))
    wet = _reflection(sheet, mirror["from"], mirror["stretch"]) if wet_map else None
    first = round(mirror["from"] * size[1]) if wet_map else 0

    art = artwork(layout, size[0], keep)
    for top in range(0, size[1], STRIP):
        bottom = min(size[1], top + STRIP)
        part = sheet.crop((0, top, size[0], bottom)).convert("RGBA")
        over = _strip(art, size, top, bottom, size[1]).convert("RGBA")
        part = Image.alpha_composite(part, over).convert("RGB")
        if glow:
            light = ImageChops.multiply(_strip(glow, size, top, bottom, size[1]),
                                        _strip(glow_map, size, top, bottom, size[1]))
            part = ImageChops.screen(part, light)
        if wet and bottom > first:
            y = max(top, first)
            low = _strip(wet, size, y - first, bottom - first, size[1] - first)
            light = ImageChops.multiply(low, _strip(wet_map, size, y, bottom, size[1]))
            part.paste(ImageChops.screen(part.crop((0, y - top, size[0], bottom - top)), light),
                       (0, y - top))
        sheet.paste(part, (0, top))
    return sheet
