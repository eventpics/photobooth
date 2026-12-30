#!/usr/bin/env python3
"""Turn a piece of artwork into a scene the booth can print.

A scene is a design in which the photographs sit inside the picture rather
than on top of it: a television whose screen holds the shot, a canvas on an
easel, four instant photos on a table. What makes that work is a signal
colour. The artwork is drawn with its photo areas painted flat magenta, and
this script turns those areas into openings.

Three things decide whether sheet and photograph become one picture, and all
three happen here, once, so that the booth itself has next to nothing to do:

  * The edge. How much of the signal colour is left in a pixel says how much
    of the photograph shows there. Glass, hair-thin twigs and soft shadows
    come out half transparent instead of cut with scissors.
  * The shape. The four sides of an opening are fitted as curves, and the
    photograph is bent to them. Nothing of it is cut off. The artwork gives
    way by a few percent where an opening is not quite three to two.
  * The light. A second drawing of the same scene, with the openings as
    blank paper or as dark glass, holds the shadows that fall on the
    photograph and the reflections that lie over it.

All of it ends up in one picture with transparency. For a matte a, artwork F,
shade M and reflections A the sheet is a*(photo*M + A) + (1-a)*F, and laying
one picture over the photograph gives exactly that, if its opacity is 1-a*M
and its colour (a*A + (1-a)*F) / (1-a*M).

The artwork is not in the repository, it is eighty megabytes. The finished
scenes are. Run this only to add or change one:

    python3 tools/build-scenes.py --art FOLDER [scene ...]
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
except ImportError:
    sys.exit("Dieses Skript braucht numpy und Pillow.")

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "booth" / "assets" / "scenes"
#: The artwork as it comes, and the size of the finished overlay: 400 points
#: to the inch on a ten by fifteen print, a third more than the printer has.
SIZE = (2400, 1600)
#: For the tiles in the settings, drawn there 180 points wide.
SMALL = (420, 280)
#: For the previews, see backend.PREVIEW_W. Decoding the large one costs the
#: booth half a second each time somebody taps on another template.
SCREEN = (900, 600)
#: The light a photograph throws on its surroundings has no detail.
LIGHT = (1200, 800)
#: The shape of every photograph.
SHAPE = 3 / 2
#: Points of the grid that says how a photograph is bent, per opening.
GRID = (16, 11)

F32 = np.float32


# -- what there is ----------------------------------------------------------------------
#: Every scene. `art` and `light` name the drawings, `kind` whether the
#: second one shows shade ("paper") or reflections ("glass"). `groups` are the
#: occasions it is filed under, the first one is its home. The number of
#: openings is given and never guessed: a stray patch of the same magenta
#: would otherwise turn into one photograph too many.
#:
#: `text` is where the artwork has room for names and a date: the box in
#: fractions of the sheet, the look of the letters, and what lies behind them.
SCENES: list[dict] = [
    dict(id="tv-retro", name="Fernseher", groups=["Party"], order=10,
         note="Das Bild läuft auf einem alten Fernseher",
         art="tv-4gpt", light="tv-4gpt-glass", kind="glass", degree=2, strength=.95,
         edge=(30, .42), lines=.05, glow=1.1, tint=(1.02, 1., .93), saturation=.97,
         text=dict(box=(.125, .58, .50, .195), stand="bottom", font="sans", size=2.4, align="left",
                   colour="#FFFFFF", capitals=True,
                   shadow=("#000000", 0, 0, .45, .85))),
    dict(id="cinema", name="Kino", groups=["Party", "Geburtstag"], order=20,
         note="Das Bild läuft im Kino auf der Leinwand",
         art="cinema-2nano", light="cinema-2nano-paper", kind="paper", glow=.9),
    dict(id="gold-frame", name="Goldrahmen", groups=["Hochzeit", "Geburtstag"], order=30,
         note="Das Bild hängt als Gemälde im goldenen Rahmen",
         art="gallery-4gpt", light="gallery-4gpt-frame", kind="paper", tint=(1.02, 1., .94),
         text=dict(box=(.425, .877, .15, .048), font="palatino", size=1.6,
                   colour="#3A2408", shadow=("#FFE296", 0, .12, .06, .55))),
    dict(id="winter-window", name="Winterfenster", groups=["Weihnachten"], order=10,
         note="Das Bild ist im verschneiten Fenster zu sehen",
         art="window-4gpt", light="window-4gpt-pane", kind="glass", strength=1.,
         edge=(26, .5), glow=.5, tint=(1.04, .985, .86),
         text=dict(box=(.25, .868, .50, .056), font="script", size=3.4, colour="#F0E2C6",
                   shadow=("#140A04", 0, .25, .32, .8))),
    dict(id="concert-stage", name="Konzertbühne", groups=["Party", "Geburtstag"], order=30,
         note="Das Bild ist auf der Leinwand über der Bühne",
         art="stage-4gpt", light="stage-4gpt-haze", kind="glass", strength=.9, cells=.10,
         glow=1.0),
    dict(id="city-billboard", name="Leuchtwand", groups=["Party", "Geburtstag"], order=40,
         note="Das Bild leuchtet abends auf einem Platz in der Stadt",
         art="billboard-5gpt", light="billboard-5gpt-rain", kind="glass", strength=.9,
         cells=.10, glow=.9, mirror=(.765, 1.0, 1.9)),
    dict(id="wedding-flowers", name="Blumen", groups=["Hochzeit"], order=10,
         note="Das Bild liegt zwischen Rosen und Eukalyptus auf Leinen",
         art="flowers-5gpt", light="flowers-5gpt-shadow", kind="paper", laid=True,
         text=dict(box=(.22, .872, .44, .105), font="script", small_font="palatino", size=3.9,
                   colour="#5C5242")),
    dict(id="watercolour", name="Aquarell", groups=["Hochzeit", "Geburtstag"], order=20,
         note="Das Bild ist wie ein Aquarell auf Papier gemalt",
         art="watercolour-4gpt", light="watercolour-4gpt-wc", kind="paper", shade=.55, grow=4,
         grain=True,
         ragged=40, look="watercolour",
         text=dict(box=(.17, .85, .41, .115), font="script", small_font="palatino", size=3.8,
                   colour="#4A5C5C")),
    dict(id="balloon-garland", name="Ballongirlande", groups=["Geburtstag", "Hochzeit"],
         order=10, note="Das Bild hängt unter einer Girlande aus Ballons",
         art="balloons-5gpt", light="balloons-5gpt-paper", kind="paper",
         clean=("neighbours", "tan"), hold={"T": 166}, trim=(0, 30, 0, 0)),
    dict(id="new-year", name="Silvesternacht", groups=["Silvester"], order=10,
         note="Das Bild liegt zwischen Gold und Feuerwerk",
         art="newyear-4gpt", light="newyear-4gpt-paper", kind="paper", clean=("gold",)),
    dict(id="artist-easel", name="Atelier", groups=["Geburtstag", "Hochzeit", "Party"], order=40,
         note="Das Bild steht als Gemälde auf einer Staffelei",
         art="easel-2nano", light="easel-2nano-canvas", kind="paper", tint=(1.01, 1., .95),
         grain=True),
    dict(id="film-strip", name="Filmstreifen", groups=["Party", "Geburtstag", "Hochzeit"],
         order=50, shots=2, note="Zwei Bilder auf einem Filmstreifen",
         art="film2-5gpt", light="film2-5gpt-paper", kind="paper", shade=.6,
         text=dict(box=(.05, .725, .55, .205), font="palatino", size=4.6, colour="#F3E3C8",
                   align="left", shadow=("#1A0C04", .12, .2, .35, .7))),
    dict(id="sideboard", name="Zwei Goldrahmen", groups=["Hochzeit", "Geburtstag"], order=35,
         shots=2, note="Zwei Bilder in goldenen Rahmen auf einer Kommode",
         art="sideboard2-5gpt", light="sideboard2-5gpt-paper", kind="paper",
         clean=("neighbours",),
         text=dict(box=(.12, .80, .76, .165), font="script", small_font="palatino", size=5.0,
                   colour="#6A5F4C")),
    dict(id="frames-ribbon", name="Rahmen am Band", groups=["Hochzeit", "Geburtstag"], order=40,
         shots=3, note="Drei Rahmen hängen an einem Band",
         art="frames3-5gpt", light="frames3-5gpt-paper", kind="paper", clean=("neighbours",),
         text=dict(box=(.06, .64, .345, .24), font="script", small_font="palatino", size=6.0,
                   colour="#683A28", shadow=("#FFF0D6", .19, .25, .13, .7))),
    dict(id="photo-album", name="Fotoalbum", groups=["Hochzeit", "Geburtstag"], order=50,
         shots=3, note="Drei Bilder kleben in einem Fotoalbum",
         art="album3-4gpt", light="album3-4gpt-paper", kind="paper", clean=("neighbours",),
         tint=(1.01, .995, .93), saturation=.93, black=.03,
         text=dict(box=(.22, .775, .40, .15), font="script", small_font="palatino", size=4.7,
                   colour="#EEE8DA")),
    dict(id="polaroid-table", name="Sofortbilder", groups=["Weihnachten"], order=20, shots=4,
         note="Vier Sofortbilder zwischen Tannenzweigen",
         art="polaroid4-5nano", light="polaroid4-5nano-paper", kind="paper",
         clean=("neighbours",), push={"B": 42}),
    dict(id="fairy-lights", name="Lichterkette", groups=["Party", "Hochzeit", "Geburtstag"],
         order=60, shots=4, note="Vier Bilder hängen an einer Lichterkette",
         art="line4-4gpt", light="line4-4gpt-paper", kind="paper"),
    dict(id="comic", name="Comic", groups=["Party", "Geburtstag"], order=45, shots=4,
         note="Vier Bilder als Seite aus einem Comic", art="comic4-5gpt", look="comic",
         tint=(1., .975, .90),
         text=dict(box=(.27, .945, .485, .044), font="sans", size=1.9, colour="#141210",
                   capitals=True, one_line=True,
                   plate=("#FFD628", "#141210", .38, 1.5, .5))),
    # A wall with room for a number. One drawing, a template for every age.
    dict(id="birthday-1", name="{n}. Geburtstag", groups=["Runde Geburtstage", "Geburtstag"],
         order=10, note="Ein Bild neben der {n} aus goldenen Ballons",
         art="birthday1-5gpt", light="birthday1-5gpt-paper", kind="paper",
         clean=("neighbours",), number=dict(box=(.028, .585, .262, .345)),
         text=dict(box=(.32, .765, .44, .175), font="script", small_font="palatino", size=5.4,
                   colour="#F2DDA8", shadow=("#050A1A", .1, .2, .3, .7))),
    dict(id="birthday-2", name="{n}. Geburtstag", groups=["Runde Geburtstage", "Geburtstag"],
         order=10, shots=2, note="Zwei Bilder über der {n} aus goldenen Ballons",
         art="birthday2-5gpt", light="birthday2-5gpt-paper", kind="paper",
         clean=("neighbours",), number=dict(box=(.055, .575, .30, .36)),
         text=dict(box=(.38, .60, .40, .29), font="script", small_font="palatino", size=6.6,
                   colour="#F2DDA8", shadow=("#050A1A", .1, .2, .3, .7))),
    dict(id="birthday-3", name="{n}. Geburtstag", groups=["Runde Geburtstage", "Geburtstag"],
         order=10, shots=3, note="Drei Bilder um die {n} aus goldenen Ballons",
         art="birthday3-5gpt", light="birthday3-5gpt-paper", kind="paper",
         clean=("neighbours",), number=dict(box=(.115, .525, .31, .275)),
         text=dict(box=(.045, .815, .445, .115), font="script", small_font="palatino", size=4.2,
                   colour="#F2DDA8", shadow=("#050A1A", .1, .2, .3, .7))),
    dict(id="birthday-4", name="{n}. Geburtstag", groups=["Runde Geburtstage", "Geburtstag"],
         order=10, shots=4, note="Vier Bilder um die {n} aus goldenen Ballons",
         art="birthday4-5gpt", light="birthday4-5gpt-paper", kind="paper",
         clean=("neighbours",), number=dict(box=(.4505, .15, .099, .62), stacked=True),
         text=dict(box=(.17, .905, .66, .06), font="palatino", size=2.6, one_line=True,
                   colour="#F2DDA8", shadow=("#050A1A", .1, .2, .3, .7))),
]

#: The ages there is a template for.
AGES = [18, 20, 30, 40, 50, 60, 70, 80, 90]


# -- pictures as numbers -------------------------------------------------------------------
def load(path: Path) -> np.ndarray:
    picture = Image.open(path).convert("RGB")
    if picture.size != SIZE:
        picture = picture.resize(SIZE, Image.LANCZOS)
    return np.asarray(picture).astype(F32) / 255


def as_image(a: np.ndarray) -> Image.Image:
    return Image.fromarray((np.clip(a, 0, 1) * 255 + .5).astype("uint8"))


def as_array(picture: Image.Image) -> np.ndarray:
    return np.asarray(picture).astype(F32) / 255


def blur(a: np.ndarray, radius: float) -> np.ndarray:
    return as_array(as_image(a).filter(ImageFilter.GaussianBlur(radius)))


def grow(mask: np.ndarray, by: int) -> np.ndarray:
    return as_array(as_image(mask.astype(F32)).filter(ImageFilter.MaxFilter(2 * by + 1))) > .5


def key(a: np.ndarray) -> np.ndarray:
    """How magenta every point is."""
    return np.minimum(a[..., 0], a[..., 2]) - a[..., 1]


# -- the openings --------------------------------------------------------------------------
def panels(strong: np.ndarray, count: int) -> list[tuple[float, ...]]:
    """The biggest areas of the signal colour, in reading order."""
    small = as_array(as_image(strong.astype(F32)).resize((600, 400), Image.BILINEAR)) > .59
    seen = np.zeros(small.shape, bool)
    found = []
    for y0 in range(4, 400, 8):
        for x0 in range(4, 600, 8):
            if not small[y0, x0] or seen[y0, x0]:
                continue
            todo, points = [(y0, x0)], []
            seen[y0, x0] = True
            while todo:
                y, x = todo.pop()
                points.append((y, x))
                for a, b in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                    if 0 <= a < 400 and 0 <= b < 600 and small[a, b] and not seen[a, b]:
                        seen[a, b] = True
                        todo.append((a, b))
            found.append(np.array(points))
    found = sorted(found, key=len, reverse=True)[:count]
    if len(found) != count:
        raise ValueError(f"{len(found)} Öffnungen gefunden, {count} erwartet")
    k = strong.shape[1] / 600
    boxes = [(p[:, 1].min() * k, p[:, 0].min() * k,
              (p[:, 1].max() + 1) * k, (p[:, 0].max() + 1) * k) for p in found]
    return sorted(boxes, key=lambda b: (round(b[1] / strong.shape[0] * 4), b[0]))


def side(t: np.ndarray, v: np.ndarray, outward: int, degree: int) -> np.ndarray:
    """One side of an opening as a curve.

    What lies in front of an opening only ever moves its border inwards, so
    points that lie inside the curve are thrown out, step by step.
    """
    keep, curve = np.ones(len(t), bool), None
    for tolerance in (40, 25, 15, 9, 6, 4, 3, 3):
        if keep.sum() < degree + 20:
            break
        curve = np.polyfit(t[keep], v[keep], degree)
        rest = (v - np.polyval(curve, t)) * outward
        keep = (rest > -tolerance) & (rest < tolerance * 2.5)
    return curve


def geometry(strong: np.ndarray, box: tuple[float, ...], degree: int) -> dict[str, np.ndarray]:
    """The four sides: L and R as x over y, T and B as y over x, in thousands."""
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    height, width = strong.shape
    ox, oy = max(0, x0 - 12), max(0, y0 - 12)
    part = strong[oy:min(height, y1 + 12), ox:min(width, x1 + 12)]
    h, w = part.shape
    ys, xs = np.arange(int(h * .10), int(h * .90)), np.arange(int(w * .10), int(w * .90))
    left = np.array([np.argmax(part[y]) for y in ys])
    right = np.array([w - 1 - np.argmax(part[y][::-1]) for y in ys])
    top = np.array([np.argmax(part[:, x]) for x in xs])
    bottom = np.array([h - 1 - np.argmax(part[::-1, x]) for x in xs])
    return {"L": side((ys + oy) / 1000., left + ox, -1, degree),
            "R": side((ys + oy) / 1000., right + ox, 1, degree),
            "T": side((xs + ox) / 1000., top + oy, -1, degree),
            "B": side((xs + ox) / 1000., bottom + oy, 1, degree)}


def corners(g: dict[str, np.ndarray]) -> list[tuple[float, float]]:
    """Top left, top right, bottom right, bottom left."""
    def meet(upright, level) -> tuple[float, float]:
        x = float(np.polyval(upright, SIZE[1] / 2000.))
        y = float(np.polyval(level, SIZE[0] / 2000.))
        for _ in range(30):
            x = float(np.polyval(upright, y / 1000.))
            y = float(np.polyval(level, x / 1000.))
        return x, y

    return [meet(g["L"], g["T"]), meet(g["R"], g["T"]), meet(g["R"], g["B"]), meet(g["L"], g["B"])]


def outline(g: dict[str, np.ndarray], extra: float = 0., fine: int = 1) -> np.ndarray:
    """The opening as a filled shape, its curved sides included."""
    tl, tr, br, bl = corners(g)
    steps = np.linspace(0, 1, 40)
    points = [(x, np.polyval(g["T"], x / 1000.) - extra) for x in tl[0] + (tr[0] - tl[0]) * steps]
    points += [(np.polyval(g["R"], y / 1000.) + extra, y) for y in tr[1] + (br[1] - tr[1]) * steps]
    points += [(x, np.polyval(g["B"], x / 1000.) + extra) for x in br[0] + (bl[0] - br[0]) * steps]
    points += [(np.polyval(g["L"], y / 1000.) - extra, y) for y in bl[1] + (tl[1] - bl[1]) * steps]
    shape = Image.new("L", (SIZE[0] * fine, SIZE[1] * fine), 0)
    ImageDraw.Draw(shape).polygon([(float(x) * fine, float(y) * fine) for x, y in points], fill=255)
    return as_array(shape.resize(SIZE, Image.BOX) if fine > 1 else shape)


def pull(g: dict[str, np.ndarray], u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Where a point of the photograph comes to lie in the opening."""
    tl, tr, br, bl = corners(g)
    top_x, low_x = tl[0] + (tr[0] - tl[0]) * u, bl[0] + (br[0] - bl[0]) * u
    left_y, right_y = tl[1] + (bl[1] - tl[1]) * v, tr[1] + (br[1] - tr[1]) * v

    def blend(k: int) -> np.ndarray:
        return ((1 - u) * (1 - v) * tl[k] + u * (1 - v) * tr[k]
                + (1 - u) * v * bl[k] + u * v * br[k])

    x = ((1 - v) * top_x + v * low_x + (1 - u) * np.polyval(g["L"], left_y / 1000.)
         + u * np.polyval(g["R"], right_y / 1000.) - blend(0))
    y = ((1 - v) * np.polyval(g["T"], top_x / 1000.) + v * np.polyval(g["B"], low_x / 1000.)
         + (1 - u) * left_y + u * right_y - blend(1))
    return x, y


def bend(g: dict[str, np.ndarray], reach: float) -> dict:
    """The other way round: which point of the photograph belongs to a point of the sheet.

    On a coarse grid over the box around the opening. The booth lets the
    drawing library fill in between, so all the arithmetic stays here.
    """
    points = corners(g)
    edge = np.linspace(0, 1, 33)
    round_x, round_y = [], []
    for u, v in ((edge, 0 * edge), (edge, 0 * edge + 1), (0 * edge, edge), (0 * edge + 1, edge)):
        x, y = pull(g, u, v)
        round_x.append(x)
        round_y.append(y)
    x0, x1 = float(np.min(round_x)) - reach, float(np.max(round_x)) + reach
    y0, y1 = float(np.min(round_y)) - reach, float(np.max(round_y)) + reach
    gx, gy = np.meshgrid(np.linspace(x0, x1, GRID[0] + 1), np.linspace(y0, y1, GRID[1] + 1))
    tl, tr, br, bl = (np.array(p) for p in points)
    across, down = (tr - tl + br - bl) / 2, (bl - tl + br - tr) / 2
    middle = (tl + tr + br + bl) / 4
    turn = np.linalg.inv(np.array([[across[0], down[0]], [across[1], down[1]]]))

    def back(x, y):
        return turn[0, 0] * x + turn[0, 1] * y, turn[1, 0] * x + turn[1, 1] * y

    u, v = back(gx - middle[0], gy - middle[1])
    u, v = u + .5, v + .5
    for _ in range(40):
        x, y = pull(g, u, v)
        du, dv = back(gx - x, gy - y)
        u, v = u + du, v + dv
    return {"box": (x0, y0, x1, y1), "u": u, "v": v}


# -- artwork and photograph apart ------------------------------------------------------------
def matte(art: np.ndarray, near: np.ndarray, zone: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """How much photograph is in each point, and the artwork without the signal colour."""
    s = key(art)
    full = float(np.median(s[(s > .55) & (near > .5)]))
    signal = np.median(art[(s > full * .97) & (near > .5)], axis=0)
    a = np.clip((s - .07 * full) / (.88 * full), 0, 1) * near
    front = np.where(a[..., None] < .99,
                     (art - a[..., None] * signal) / np.maximum(1 - a[..., None], .02), 0)
    front = np.clip(front, 0, 1)
    cast = np.clip(key(front), 0, 1) * zone
    front[..., 0] -= cast
    front[..., 2] -= cast
    return a, np.clip(front, 0, 1)


def cleaned(front: np.ndarray, art: np.ndarray, a: np.ndarray, inside: np.ndarray,
            zone: np.ndarray, how: tuple[str, ...]) -> np.ndarray:
    """What the signal colour threw onto the things around it, taken off again."""
    front = front.copy()
    if "neighbours" in how:
        # Green is the channel magenta does not touch: the brightness comes
        # from there, the colour from clean points close by.
        cast = np.clip(key(art), 0, 1)
        good = ((cast < .015) & (a < .01) & (art.max(2) > .12)).astype(F32)
        close, close_n = blur(art * good[..., None], 7), blur(good, 7)[..., None]
        wide, wide_n = blur(art * good[..., None], 24), blur(good, 24)[..., None]
        colour = np.where(close_n > .04, close / np.maximum(close_n, 1e-3),
                          wide / np.maximum(wide_n, 1e-3))
        k = np.clip(front[..., 1:2] / np.maximum(colour[..., 1:2], .03), 0, 1.7)
        reach = np.clip(blur(np.clip(cast * 6, 0, 1), 9) * 4, 0, 1) * zone
        w = np.clip((cast - .012) / .05, 0, 1) * reach * (wide_n[..., 0] > .01)
        front = front * (1 - w[..., None]) + np.clip(colour * k, 0, 1) * w[..., None]
    if "gold" in how:
        r, g, b = front[..., 0], front[..., 1], front[..., 2]
        w = (np.clip((r - 1.75 * g) / (.35 * r + .02), 0, 1)
             * np.clip((r - .18) / .15, 0, 1) * zone)
        front = np.stack([r, g * (1 - w) + w * r * .70, b * (1 - w) + w * r * .22], 2)
        r, g, b = front[..., 0], front[..., 1], front[..., 2]
        w = (np.clip((np.minimum(r, b * 1.6) - g * 1.12) / (.2 * r + .02), 0, 1)
             * np.clip((r - .3) / .2, 0, 1) * zone)
        front = np.stack([r, np.maximum(g, g * (1 - w) + w * r * .86),
                          b * (1 - w) + w * r * .62], 2)
    if "tan" in how:
        # Rose on grasses and light balloons becomes a warm tan as bright.
        r, g, b = front[..., 0], front[..., 1], front[..., 2]
        close = np.clip(blur(grow(inside > .5, 30).astype(F32), 45) * 5, 0, 1)
        w = (np.clip((r - 1.14 * g) / (.10 * r + .02), 0, 1)
             * np.clip((b - .76 * g) / (.10 * g + .02), 0, 1)
             * np.clip((r - .16) / .12, 0, 1) * close)
        front = np.stack([r, g * (1 - w) + w * np.maximum(g, r * .84),
                          b * (1 - w) + w * np.minimum(b, r * .66)], 2)
    return front


def on_paper(drawn: np.ndarray, inside: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Flowers lying on the photograph: all that is on the paper and is not paper.

    Colour does not tell them apart, a rose tints the paper next to it. An
    edge does: the paper is followed from its middle outwards as long as it
    changes slowly, and what is left over lies on top of it.
    """
    half = (SIZE[0] // 2, SIZE[1] // 2)
    small = as_array(as_image(drawn).resize(half, Image.BOX))
    open_ = as_array(as_image(inside).resize(half, Image.BOX)) > .5
    paper = open_ & (small[..., 0] - small[..., 2] < .05) & (small.mean(2) > .7)
    paper = as_array(as_image(paper.astype(F32)).filter(ImageFilter.MinFilter(9))) > .5
    for _ in range(90):
        n = blur(paper, 2)[..., None]
        around = blur(small * paper[..., None], 2) / np.maximum(n, 1e-3)
        more = paper | (open_ & (n[..., 0] > .03) & (np.abs(small - around).max(2) < .04))
        if (more == paper).all():
            break
        paper = more
    # Stems and leaves are dark or green. Petals are pale, and so is a patch
    # of sunlight on the paper: that one has no colour, and what is left of
    # it are the thin lines of its edge.
    lum = small.mean(2)
    warm = (small[..., 0] - small[..., 2]) / np.maximum(lum, .05)
    rest = open_ & ~paper
    pale = as_image((rest & ~((warm < .07) & (lum > .84))).astype(F32))
    pale = pale.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5))
    thing = as_image(np.maximum(as_array(pale), rest & ((warm > .2) | (lum < .5))))
    thing = thing.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(5))
    # Single grains of the paper are not flowers.
    thing = thing.filter(ImageFilter.MedianFilter(3)).resize(SIZE, Image.BICUBIC)
    thing = np.clip((as_array(thing.filter(ImageFilter.GaussianBlur(1.2))) - .3) / .4, 0, 1)
    # Its rim is mixed with the paper, so the colour comes from further in.
    solid = (thing > .96).astype(F32)
    n = blur(solid, 3)[..., None]
    colour = blur(drawn * solid[..., None], 3) / np.maximum(n, 1e-3)
    w = np.clip((1 - thing) * 3, 0, 1)[..., None] * (n > .03) * (inside > .02)[..., None]
    return inside * (1 - thing), drawn * (1 - w) + np.clip(colour, 0, 1) * w


def in_front(art: np.ndarray) -> np.ndarray:
    """Needles, wires and lamps over a white border: coloured or dark, and more than a hair."""
    mask = ((art.max(2) - art.min(2)) > .22) | (art.max(2) < .42)
    picture = as_image(mask.astype(F32))
    return as_array(picture.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(7))) > .5


def under(light: np.ndarray, a: np.ndarray) -> np.ndarray:
    """The light on the opening, continued below whatever lies in front of it."""
    solid = as_image((a > .94).astype(F32)).filter(ImageFilter.MaxFilter(9))
    solid = solid.filter(ImageFilter.MinFilter(9)).filter(ImageFilter.MinFilter(9))
    ok = (as_array(solid) > .5).astype(F32)
    soft = as_array(solid.filter(ImageFilter.MinFilter(7)).filter(ImageFilter.GaussianBlur(4)))

    def part(radius: float) -> tuple[np.ndarray, np.ndarray]:
        n = blur(ok, radius)[..., None]
        return blur(light * ok[..., None], radius) / np.maximum(n, 1e-3), n

    (low, n1), (mid, n2), (far, _) = part(14), part(56), part(196)
    t1, t2 = np.clip((n1 - .05) / .25, 0, 1), np.clip((n2 - .05) / .25, 0, 1)
    low = t1 * low + (1 - t1) * (t2 * mid + (1 - t2) * far)
    return low + (light - low) * soft[..., None] * ok[..., None]


def place_on(tone: tuple[int, ...]) -> tuple[int, int, int, int]:
    """The stand-in for a photograph, as booth/ui/theme.py tints it."""
    middle = sum(tone) / 3
    dark = (tone[0] * 299 + tone[1] * 587 + tone[2] * 114) / 1000 < 140
    level, force = (204, .35) if dark else (146, 1.3)
    return (*(max(0, min(255, round(level + (v - middle) * force))) for v in tone), 255)


# -- one scene -----------------------------------------------------------------------------
def build(spec: dict, folder: Path) -> str:
    width, height = SIZE
    art = load(folder / f"{spec['art']}.png")
    strong = key(art) > .5
    shots = int(spec.get("shots", 1))
    places = [geometry(strong, box, spec.get("degree", 1)) for box in panels(strong, shots)]
    for g in places:
        for name, value in (spec.get("hold") or {}).items():
            g[name] = np.zeros_like(g[name])
            g[name][-1] = value
        for name, sign in (("L", -1), ("T", -1), ("R", 1), ("B", 1)):
            g[name][-1] += sign * spec.get("grow", 0)

    # An opening that is too flat grows into the plain white border below it
    # until it has the shape of the photograph.
    extra = None
    if spec.get("push"):
        old = np.clip(sum(outline(g) for g in places), 0, 1)
        for g in places:
            for name, value in spec["push"].items():
                g[name][-1] += value
        full = np.clip(sum(outline(g, fine=3) for g in places), 0, 1)
        core = as_array(as_image(old).filter(ImageFilter.MinFilter(25)))
        seam = grow(old > .5, 9) & (as_array(as_image(old).filter(ImageFilter.MinFilter(19))) < .5)
        extra = full * (1 - core) * np.clip(blur((full > .5).astype(F32) * (1 - old), 12) * 6, 0, 1)

    ragged = spec.get("ragged", 0)
    inside = np.clip(sum(outline(g, 2.5) for g in places), 0, 1)
    near = blur(grow(inside > .5, ragged).astype(F32) if ragged else inside, 1.0)
    zone = np.clip(blur(grow(inside > .5, 30).astype(F32), 60) * 3, 0, 1)
    a, front = matte(art, near, zone)
    if extra is not None:
        kept = in_front(art) & ~seam
        a = np.where(extra > .02, np.maximum(a, np.where(kept, 0, full)), a)
    front = cleaned(front, art, a, inside, zone, tuple(spec.get("clean") or ()))
    if spec.get("laid"):
        # The first drawing stops at the opening. The second one goes on, and
        # knows what lies on the photograph.
        a, front = on_paper(load(folder / f"{spec['light']}.png"), inside)

    # Everything that only ever takes light away from the photograph.
    shade, shine = np.ones((height, width), F32), np.zeros_like(art)
    if spec.get("edge"):
        radius, amount = spec["edge"]
        shade *= 1 - amount * np.clip((1 - blur(inside, radius)) / .5, 0, 1) ** 1.5
    if spec.get("cells"):
        yy, xx = np.mgrid[0:height, 0:width]
        shade *= 1 - spec["cells"] * (((xx % 5) == 0) | ((yy % 5) == 0))
    if spec.get("lines"):
        rows = np.arange(height)[:, None]
        shade *= (1 - spec["lines"] * (.5 + .5 * np.cos(rows * 2 * np.pi / 6))).astype(F32)
    if spec.get("light"):
        drawn = load(folder / f"{spec['light']}.png")
        ok = a
        if spec.get("trim"):
            l, t, r, b = spec["trim"]
            ys, xs = np.where(inside > .5)
            ok = np.zeros_like(a)
            part = np.s_[ys.min() + t:ys.max() + 1 - b, xs.min() + l:xs.max() + 1 - r]
            ok[part] = a[part]
        if extra is not None:
            ok = ok * (1 - grow(extra > .02, 8))
        drawn = under(drawn, ok)
        if spec["kind"] == "paper":
            # Shade next to a rose or a gold frame is warm. One opacity can only
            # darken evenly, so the difference is laid on as a little colour,
            # right for a photograph of middle brightness.
            white = np.percentile(drawn[a > .97], 96, axis=0)
            paper = np.clip(drawn / (white * .65 + white.mean() * .35), 0, 1)
            if not spec.get("grain"):
                # Grain nobody sees on a print, and half of the file.
                paper = blur(paper, 2)
            low, much = paper.min(2), spec.get("shade", 1.)
            shine = (paper - low[..., None]) * .55 * much
            shade *= 1 - (1 - low) * much
        else:
            dark = np.percentile(drawn[a > .97], 15, axis=0)
            shine = np.clip(drawn - dark, 0, 1) * spec.get("strength", 1.)
            shade *= 1 - shine.mean(2)
    if ragged:
        # The rim of the paint shows paper, not the drawing it was cut from.
        cast = np.clip(key(art), 0, 1)
        w = np.clip((blur(cast, 2.0) - .012) / .03, 0, 1) * np.clip(art.min(2) / .1, 0, 1)
        w = (w * np.clip((cast - .01) / .03, 0, 1) * zone)[..., None]
        blank = load(folder / f"{spec['light']}.png")
        front = front * (1 - w) + blur(blank, 10) * (blank / np.maximum(blur(blank, 5), .05)) * w

    alpha = 1 - a * shade
    colour = ((a[..., None] * shine + (1 - a[..., None]) * front)
              / np.maximum(alpha[..., None], 1 / 255))
    sheet = as_image(np.dstack([np.clip(colour, 0, 1), alpha]))

    # The artwork gives way, not the photograph: squeezed until its openings
    # are three to two, then cut back to the shape of the sheet.
    shapes = []
    for g in places:
        tl, tr, br, bl = corners(g)
        shapes.append((tr[0] - tl[0] + br[0] - bl[0]) / (bl[1] - tl[1] + br[1] - tr[1]))
    k = SHAPE / float(np.mean(shapes))
    cut = (0., 0., float(width), float(height))
    if abs(k - 1) > .004:
        if k < 1:
            tall = height * k
            middle = np.mean([(corners(g)[0][1] + corners(g)[2][1]) / 2 for g in places])
            top = float(np.clip(middle - tall * .42, 0, height - tall))
            cut = (0., top, float(width), top + tall)
        else:
            wide = width / k
            cut = ((width - wide) / 2, 0., (width + wide) / 2, float(height))

    def onto(x, y):
        return (x - cut[0]) / (cut[2] - cut[0]), (y - cut[1]) / (cut[3] - cut[1])

    def fit(picture: Image.Image, size: tuple[int, int]) -> Image.Image:
        return picture.resize(size, Image.LANCZOS, box=cut)

    OUT.mkdir(parents=True, exist_ok=True)
    name = spec["id"]
    overlay = fit(sheet, SIZE)
    overlay.save(OUT / f"{name}-2400.webp", quality=86, alpha_quality=80, method=4)
    # The same for the screens, where nothing is larger than this.
    (overlay.convert("RGBa").resize(SCREEN, Image.LANCZOS).convert("RGBA")
     .save(OUT / f"{name}-900.webp", quality=88, alpha_quality=90, method=4))
    white = Image.alpha_composite(Image.new("RGBA", SIZE, "#FFFFFF"), overlay)
    tone = tuple(int(v) for v in np.asarray(white.convert("RGB")).reshape(-1, 3).mean(axis=0))
    small = (Image.alpha_composite(Image.new("RGBA", SIZE, place_on(tone)), overlay)
             .convert("RGB").resize(SMALL, Image.LANCZOS))

    frames = []
    for g in places:
        b = bend(g, reach=8 + 1.2 * ragged)
        tl, tr, br, bl = (np.array(onto(*p)) * SIZE for p in corners(g))
        across, down = (tr - tl + br - bl) / 2, (bl - tl + br - tr) / 2
        cx, cy = (tl + tr + br + bl) / 4 / SIZE
        x0, y0 = onto(*b["box"][:2])
        x1, y1 = onto(*b["box"][2:])
        frames.append({
            "cx": round(float(cx), 5), "cy": round(float(cy), 5),
            "w": round(float(np.hypot(*across)) / width, 5),
            "h": round(float(np.hypot(*down)) / height, 5),
            "angle": round(-float(np.degrees(np.arctan2(across[1], across[0]))), 3),
            "bend": {"box": [round(v, 5) for v in (x0, y0, x1, y1)], "grid": list(GRID),
                     "points": [round(float(v), 4) for pair in
                                zip(b["u"].ravel(), b["v"].ravel()) for v in pair]}})

    out = {"id": name, "name": spec["name"], "shots": shots, "groups": spec["groups"],
           "order": spec["order"], "description": spec["note"],
           "colour": "#%02X%02X%02X" % tone, "overlay": name, "frames": frames}
    photo = {k: spec[k] for k in ("look", "tint", "saturation", "black") if spec.get(k)}
    if photo:
        out["photo"] = photo
    if spec.get("glow"):
        # Bright things take more of the light the photograph throws on them.
        w = np.clip((1 - a[..., None]) * spec["glow"] * (.18 + 1.2 * front), 0, 1)
        fit(as_image(w), LIGHT).save(OUT / f"{name}-glow.webp", quality=80, method=6)
        out["glow"] = f"{name}-glow.webp"
    if spec.get("mirror"):
        start, amount, stretch = spec["mirror"]
        first = int(start * height)
        lum = front.mean(2)
        wet = np.clip(.35 + 7.6 * (lum - blur(lum, 30)) + lum, .1, 1.4)
        w = np.zeros((height, width), F32)
        w[first:] = (wet * amount * (1 - a))[first:] * np.linspace(1, .35, height - first)[:, None]
        fit(as_image(w), LIGHT).save(OUT / f"{name}-mirror.webp", quality=80, method=6)
        _, line = onto(0, first)
        out["mirror"] = {"map": f"{name}-mirror.webp", "from": round(float(line), 5),
                         "stretch": stretch}
    for part in ("text", "number"):
        if spec.get(part):
            out[part] = spec[part]
    if spec.get("number"):
        out["ages"] = AGES
    small.save(OUT / f"{name}-small.png", optimize=True)
    (OUT / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n",
                                      encoding="utf-8")

    hidden = [round(float((1 - a)[outline(g) > .5].mean()) * 100, 1) for g in places]
    wide = [round(f["w"] * 152.4) for f in frames]
    size = (OUT / f"{name}-2400.webp").stat().st_size / 1024
    return f"{name}: Bilder {wide} mm breit, verdeckt {hidden} %, Blatt {size:.0f} kB"


def digits(folder: Path) -> str:
    """Ten foil balloons on one drawing, each cut out by its outline."""
    drawn = Image.open(folder / "digits-a.png").convert("RGBA")
    solid = np.asarray(drawn)[..., 3] > 24
    parts = []
    for half in (0, 1):
        rows = solid[half * 800:(half + 1) * 800]
        filled = rows.any(axis=0)
        starts = [x for x in range(1, 2400) if filled[x] and not filled[x - 1]]
        ends = [x for x in range(1, 2400) if not filled[x] and filled[x - 1]]
        if filled[0]:
            starts.insert(0, 0)
        if filled[-1]:
            ends.append(2400)
        spans = sorted(sorted(zip(starts, ends), key=lambda s: s[0] - s[1])[:5])
        for x0, x1 in spans:
            ys = np.where(rows[:, x0:x1].any(axis=1))[0]
            parts.append(drawn.crop((x0, half * 800 + int(ys.min()), x1,
                                     half * 800 + int(ys.max()) + 1)))
    if len(parts) != 10:
        raise ValueError(f"{len(parts)} Ziffern gefunden, 10 erwartet")
    tall = 560
    parts = [p.resize((round(p.width * tall / p.height), tall), Image.LANCZOS) for p in parts]
    strip = Image.new("RGBA", (sum(p.width for p in parts) + 20 * 9, tall), (0, 0, 0, 0))
    x, cells = 0, []
    for p in parts:
        strip.paste(p, (x, 0))
        cells.append([x, p.width])
        x += p.width + 20
    strip.save(OUT / "digits.webp", quality=90, alpha_quality=95, method=6)
    (OUT / "digits.cells").write_text(json.dumps(cells) + "\n", encoding="utf-8")
    return f"Ziffern: {strip.size}, {(OUT / 'digits.webp').stat().st_size / 1024:.0f} kB"


def one(job: tuple[str, str]) -> str:
    name, folder = job
    try:
        if name == "digits":
            return digits(Path(folder))
        return build(next(s for s in SCENES if s["id"] == name), Path(folder))
    except Exception as error:  # noqa: BLE001 - one bad drawing must not hide the others
        return f"{name}: FEHLER {type(error).__name__}: {error}"


def main() -> None:
    reader = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    reader.add_argument("--art", type=Path, required=True, help="Ordner mit den Zeichnungen")
    reader.add_argument("scenes", nargs="*", help="nur diese, sonst alle")
    given = reader.parse_args()
    names = given.scenes or [s["id"] for s in SCENES] + ["digits"]
    with ProcessPoolExecutor(7) as workers:
        lines = list(workers.map(one, [(n, str(given.art)) for n in names]))
    print("\n".join(lines))
    if any("FEHLER" in line for line in lines):
        sys.exit(1)


if __name__ == "__main__":
    main()
