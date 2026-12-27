#!/usr/bin/env python3
"""Turn a piece of artwork into a scene the booth can print.

A scene is a design in which the photographs sit inside the picture rather
than on top of it: a television whose screen holds the shot, a table of
instant photos, three frames hanging from a ribbon. What makes that work is
a signal colour. The artwork is drawn with its photo areas painted a flat
rose, and this script turns those areas into holes.

What comes out is an overlay with transparent openings, drawn over the
photographs rather than under them, so everything the artist put in front of
an opening stays in front: ivy over a screen corner, a fir branch across a
polaroid. That is the part that cannot be faked by laying a picture on a
background.

Run it from the repository root after adding artwork to tools/scene-art:

    python3 tools/build-scenes.py
"""
from __future__ import annotations

import json
import sys
from collections import deque
from pathlib import Path

try:
    import numpy as np
    from PIL import Image, ImageFilter
except ImportError:
    sys.exit("Dieses Skript braucht numpy und Pillow.")

ROOT = Path(__file__).resolve().parent.parent
ART = ROOT / "tools" / "scene-art"
OUT = ROOT / "booth" / "assets" / "scenes"
CANVAS = (3600, 2400)
SMALL = (900, 600)

#: Every scene, with what it must declare about itself. The number of
#: openings is given and never guessed: a stray patch of the same rose would
#: otherwise turn into one photograph too many, and the booth would ask a
#: guest for a shot that has nowhere to go.
SCENES = [
    {"art": "tv.png", "id": "tv-retro", "name": "Fernseher", "shots": 1,
     "group": "Motive", "colour": "#2A2622",
     "description": "Das Bild läuft auf einem alten Fernseher"},
    {"art": "polaroid.png", "id": "polaroid-table", "name": "Sofortbilder", "shots": 4,
     "group": "Motive", "colour": "#6B5844",
     "description": "Vier Sofortbilder auf dem Tisch"},
    {"art": "frames.png", "id": "frames-ribbon", "name": "Rahmen am Band", "shots": 3,
     "group": "Motive", "colour": "#E8E2D4",
     "description": "Drei Rahmen hängen an einem Band"},
]


def colour_mask(image: Image.Image, bright: int = 125) -> np.ndarray:
    """Every point of the signal colour, large area or stray speck.

    Not a strict magenta test. The model paints the signal colour as a dusty
    rose rather than pure magenta, so what is tested is the relation between
    the channels: clearly red-dominant, green lowest by a wide margin, blue
    between the two. Wood, skin and red baubles each fail one of those.
    """
    a = np.asarray(image.convert("RGB")).astype(int)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    return (r > bright) & (g < r - 38) & (b > g + 2) & (b < r - 5)


def openings(image: Image.Image, wanted: int) -> list[np.ndarray]:
    """The flat rose areas the artwork reserved, biggest first."""
    mask = colour_mask(image)
    least = int(0.006 * mask.size)
    seen = np.zeros(mask.shape, bool)
    out, h, w = [], *mask.shape
    for y0 in range(0, h, 3):
        for x0 in range(0, w, 3):
            if not mask[y0, x0] or seen[y0, x0]:
                continue
            queue, part = deque([(y0, x0)]), []
            seen[y0, x0] = True
            while queue:
                y, x = queue.popleft()
                part.append((y, x))
                for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        queue.append((ny, nx))
            if len(part) >= least:
                field = np.zeros(mask.shape, bool)
                ys, xs = zip(*part)
                field[np.array(ys), np.array(xs)] = True
                out.append(field)
    out.sort(key=lambda f: -int(f.sum()))
    return out[:wanted]


def rectangle(field: np.ndarray) -> dict[str, float]:
    """The opening as a rectangle with a tilt, in fractions of the sheet.

    The tilt comes from the long axis of the pixel cloud. A rectangle looks
    the same every ninety degrees, so the angle is folded to within forty
    five, or a polaroid leaning slightly left would be read as standing on
    its end.
    """
    h, w = field.shape
    ys, xs = np.where(field)
    yy, xx = ys - ys.mean(), xs - xs.mean()
    sizes, directions = np.linalg.eigh(np.cov(np.stack([xx, yy])))
    long = directions[:, int(np.argmax(sizes))]
    angle = (np.degrees(np.arctan2(long[1], long[0])) + 45) % 90 - 45

    # How wide and tall it is once straightened. Measured, not derived from
    # the bounding box: the box of a tilted rectangle is far too big.
    shape = Image.fromarray((field * 255).astype(np.uint8))
    straight = np.asarray(shape.rotate(angle, resample=Image.BILINEAR,
                                       expand=True, fillcolor=0)) > 127
    sy, sx = np.where(straight)
    bw, bh = int(sx.max()) - int(sx.min()) + 1, int(sy.max()) - int(sy.min()) + 1
    return {"cx": float(xs.mean()) / w, "cy": float(ys.mean()) / h,
            "w": bw / w, "h": bh / h, "angle": float(-angle)}


def fill_holes(mask: np.ndarray, share: float = 0.015) -> np.ndarray:
    """Close the specks the colour test missed inside an opening.

    The signal colour is not perfectly flat: shading and grain leave single
    pixels and little islands that fail the test, and those stay opaque in
    the overlay. Behind a photograph nobody saw them. Behind a mounting
    board they showed as a rash of rose coloured freckles.

    Only holes that do not touch the outside are filled, and only small
    ones, so a leaf or a bauble lying across an opening is left alone: it
    reaches the edge, or it is too big to be a speck.
    """
    frei = ~mask
    aussen = np.zeros(mask.shape, bool)
    h, w = mask.shape
    stapel = [(y, x) for y in (0, h - 1) for x in range(w) if frei[y, x]]
    stapel += [(y, x) for x in (0, w - 1) for y in range(h) if frei[y, x]]
    for y, x in stapel:
        aussen[y, x] = True
    while stapel:
        y, x = stapel.pop()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and frei[ny, nx] and not aussen[ny, nx]:
                aussen[ny, nx] = True
                stapel.append((ny, nx))

    loecher = frei & ~aussen
    gross = int(share * mask.size)
    gesehen = np.zeros(mask.shape, bool)
    raus = mask.copy()
    ys, xs = np.nonzero(loecher)
    for y0, x0 in zip(ys, xs):
        if gesehen[y0, x0]:
            continue
        teil, stapel = [], [(y0, x0)]
        gesehen[y0, x0] = True
        while stapel:
            y, x = stapel.pop()
            teil.append((y, x))
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                ny, nx = y + dy, x + dx
                if (0 <= ny < h and 0 <= nx < w and loecher[ny, nx]
                        and not gesehen[ny, nx]):
                    gesehen[ny, nx] = True
                    stapel.append((ny, nx))
        if len(teil) <= gross:
            for y, x in teil:
                raus[y, x] = True
    return raus


def build(scene: dict) -> dict:
    path = ART / scene["art"]
    with Image.open(path) as raw:
        art = raw.convert("RGB")
    felder = openings(art, scene["shots"])
    if len(felder) != scene["shots"]:
        raise SystemExit(f"{scene['id']}: {len(felder)} Öffnungen gefunden, "
                         f"erwartet waren {scene['shots']}")
    frames = [rectangle(f) for f in felder]
    # Left to right, top to bottom, so the first shot lands where a person
    # would expect the first shot.
    frames.sort(key=lambda f: (round(f["cy"] * 4), f["cx"]))

    # The holes. Grown by a little, so no rim of the signal colour survives
    # around the edge of a photograph.
    alle = np.zeros(felder[0].shape, bool)
    for f in felder:
        alle |= f
    # The corners of a tilted opening break off into splinters, too small
    # to count as an opening of their own and sometimes cut off from it by
    # a branch lying across. They stayed in the artwork as flecks of the
    # signal colour, visible wherever the photograph does not quite reach
    # into the corner. Anything of the colour inside an opening's own
    # rectangle belongs to that opening, however small and however far from
    # its main area: the signal colour is in the artwork for no other
    # reason.
    #
    # Without a brightness floor here. A corner lying in the shadow of a
    # branch is the signal colour darkened, down to a quarter of its
    # brightness, and the floor that keeps wood and skin out of the mask
    # threw those corners out with them. Inside the rectangle the relation
    # between the channels carries the test on its own.
    innen = np.zeros(alle.shape, bool)
    rand = max(4, round(0.01 * alle.shape[1]))
    for f in felder:
        ys, xs = np.where(f)
        innen[max(0, ys.min() - rand):ys.max() + rand + 1,
              max(0, xs.min() - rand):xs.max() + rand + 1] = True
    alle |= colour_mask(art, bright=0) & innen
    alle = fill_holes(alle)
    loch = Image.fromarray((alle * 255).astype(np.uint8))
    loch = loch.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1.2))
    alpha = Image.eval(loch, lambda v: 255 - v)
    overlay = art.convert("RGBA")
    overlay.putalpha(alpha)

    OUT.mkdir(parents=True, exist_ok=True)
    gross = overlay.resize(CANVAS, Image.LANCZOS)
    gross.save(OUT / f"{scene['id']}.webp", "WEBP", quality=92, method=6)
    # PNG and not WebP for the small one, because Qt on the booth is built
    # without the WebP plugin: it reads bmp, gif, ico, jpeg, png, ppm and
    # xpm and nothing else, so a WebP thumbnail silently loaded as nothing
    # and the tile stayed empty. The large one stays WebP, it is only ever
    # opened by Pillow.
    overlay.resize(SMALL, Image.LANCZOS).save(OUT / f"{scene['id']}-small.png",
                                              "PNG", optimize=True)

    daten = {k: scene[k] for k in ("id", "name", "shots", "group", "description")}
    daten["colour"] = scene["colour"]
    daten["overlay"] = f"{scene['id']}.webp"
    daten["frames"] = [{k: round(v, 5) for k, v in f.items()} for f in frames]
    #: No caption yet. The artwork reserves no place for one, and putting
    #: words over a drawing that was not composed around them is exactly the
    #: mismatch these scenes exist to avoid.
    daten["text_area"] = None
    (OUT / f"{scene['id']}.json").write_text(
        json.dumps(daten, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return daten


def main() -> None:
    if not ART.exists():
        sys.exit(f"Keine Vorlagen in {ART}")
    for scene in SCENES:
        daten = build(scene)
        winkel = ", ".join(f"{f['angle']:+.1f}°" for f in daten["frames"])
        print(f"  {daten['id']:15s} {daten['shots']} Öffnung(en), Neigung {winkel}")
    print(f"\nGeschrieben nach {OUT}")


if __name__ == "__main__":
    main()
