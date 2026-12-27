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
    from PIL import Image, ImageDraw, ImageFilter
except ImportError:
    sys.exit("Dieses Skript braucht numpy und Pillow.")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from booth.layouts import PAPER_MM, TILT_OVERSIZE  # noqa: E402

#: What shape a photograph is. The camera only ever delivers this, and the
#: paper has it too, so an opening of this shape holds a whole picture.
PAPER = PAPER_MM[0] / PAPER_MM[1]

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
     "group": "Motive", "colour": "#6B5844", "zoom": 1.32,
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


def hull(mask: np.ndarray) -> np.ndarray:
    """The opening with everything lying across it filled back in.

    A leaf over a corner, a branch over an edge: the signal colour is
    missing there, so the opening has a bite out of it, and the largest
    rectangle that fits into a bitten shape is far smaller than the
    opening. The photograph is meant to run on underneath, which is what
    the overlay is for, so the shape is closed up first.

    Closed to its convex hull, which for an opening, always drawn as a
    four cornered shape, is the opening itself.
    """
    hat = np.where(mask.any(axis=1))[0]
    erst = np.argmax(mask, axis=1)
    letzt = mask.shape[1] - 1 - np.argmax(mask[:, ::-1], axis=1)
    punkte = sorted({(int(erst[y]), int(y)) for y in hat}
                    | {(int(letzt[y]), int(y)) for y in hat})
    if len(punkte) < 3:
        return mask

    def halb(folge):
        rand = []
        for p in folge:
            while len(rand) >= 2:
                (ax, ay), (bx, by) = rand[-2], rand[-1]
                if (bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax) > 0:
                    break
                rand.pop()
            rand.append(p)
        return rand[:-1]

    rand = halb(punkte) + halb(punkte[::-1])
    bild = Image.new("L", (mask.shape[1], mask.shape[0]), 0)
    ImageDraw.Draw(bild).polygon(rand, fill=255)
    return np.asarray(bild) > 127


def rectangle(field: np.ndarray) -> dict[str, float]:
    """The largest rectangle of the paper's shape that fits in an opening.

    The tilt comes from the long axis of the pixel cloud. A rectangle looks
    the same every ninety degrees, so the angle is folded to within forty
    five, or a polaroid leaning slightly left would be read as standing on
    its end.

    The size is the paper's, always. The artwork decides how wide and tall
    it draws its openings, and the camera does not get a vote: a polaroid
    window at 1.62 and a television screen at 1.26 both had to swallow a
    picture at 1.50, and what did not fit was cut off. On the 1.62 that
    took the top and the bottom, which is where the heads are. So the
    opening gives way, not the photograph, and what it gives up is painted
    over in the colour around it.

    Grown from the middle until it touches an edge, and not taken as the
    box around the opening. Frames are drawn in perspective, so an opening
    is a trapezium rather than a rectangle, and a rectangle the size of the
    box around it stood over the frame at two of its corners.
    """
    h, w = field.shape
    ys, xs = np.where(field)
    yy, xx = ys - ys.mean(), xs - xs.mean()
    sizes, directions = np.linalg.eigh(np.cov(np.stack([xx, yy])))
    long = directions[:, int(np.argmax(sizes))]
    angle = (np.degrees(np.arctan2(long[1], long[0])) + 45) % 90 - 45

    shape = Image.fromarray((field * 255).astype(np.uint8))
    straight = hull(np.asarray(shape.rotate(angle, resample=Image.BILINEAR,
                                            expand=True, fillcolor=0)) > 127)
    sh, sw = straight.shape
    summe = np.cumsum(np.cumsum(straight.astype(np.int64), 0), 1)
    sy, sx = np.where(straight)
    mx, my = float(sx.mean()), float(sy.mean())

    def passt(breit: float) -> bool:
        """Whether a rectangle that wide is still wholly inside."""
        hoch = breit / PAPER
        x0, x1 = round(mx - breit / 2), round(mx + breit / 2)
        y0, y1 = round(my - hoch / 2), round(my + hoch / 2)
        if x0 < 0 or y0 < 0 or x1 >= sw or y1 >= sh or x1 <= x0 or y1 <= y0:
            return False
        drin = (summe[y1, x1] - summe[y0, x1] - summe[y1, x0] + summe[y0, x0])
        return drin >= (y1 - y0) * (x1 - x0)

    klein, gross = 0.0, float(max(sw, sh))
    for _ in range(40):
        mitte = (klein + gross) / 2
        if passt(mitte):
            klein = mitte
        else:
            gross = mitte
    # The middle of the opening, which the straightening leaves where it
    # is: the rectangle above is grown around the same point.
    return {"cx": float(xs.mean()) / w, "cy": float(ys.mean()) / h,
            "w": klein / w, "h": klein / PAPER / h, "angle": float(-angle)}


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


def zoomed(art: Image.Image, factor: float) -> Image.Image:
    """The artwork moved closer, keeping the paper's shape.

    What the model draws sits in the middle of its picture with a generous
    border of decoration around it, which on a 10 by 15 print leaves the
    faces smaller than they need to be. Enlarging and cutting back to the
    same shape gives the photographs the room, at the cost of the outer
    edge of the decoration, which is the part that carries the least.
    """
    if factor <= 1.0:
        return art
    breit, hoch = art.size
    gross = art.resize((round(breit * factor), round(hoch * factor)),
                       Image.LANCZOS)
    x = (gross.width - breit) // 2
    y = (gross.height - hoch) // 2
    return gross.crop((x, y, x + breit, y + hoch))


def heal(art: Image.Image, mask: np.ndarray, rand: int = 6) -> Image.Image:
    """Paint every point of the signal colour out of the artwork.

    The openings are no longer cut along the colour, so whatever of it the
    photograph does not cover would be left showing. Each area takes the
    middle colour of the ring just outside it, which is the white of a
    polaroid, the dark of a screen surround, the wood of a frame.
    """
    a = np.asarray(art).copy()
    maske = Image.fromarray((mask * 255).astype(np.uint8))
    gross = np.asarray(maske.filter(ImageFilter.MaxFilter(2 * rand + 1))) > 127
    ring = gross & ~mask
    if ring.any():
        a[mask] = np.median(a[ring], axis=0).astype(a.dtype)
    return Image.fromarray(a)


def build(scene: dict) -> dict:
    path = ART / scene["art"]
    with Image.open(path) as raw:
        art = raw.convert("RGB")
    art = zoomed(art, float(scene.get("zoom") or 1.0))
    felder = openings(art, scene["shots"])
    if len(felder) != scene["shots"]:
        raise SystemExit(f"{scene['id']}: {len(felder)} Öffnungen gefunden, "
                         f"erwartet waren {scene['shots']}")
    # Everything of the signal colour, the big areas and the splinters:
    # not where the photographs go any more, but what has to disappear
    # from the artwork.
    alle = np.zeros(felder[0].shape, bool)
    for f in felder:
        alle |= f
    # The corners of a tilted opening break off into splinters, too small
    # to count as an opening of their own and sometimes cut off from it by
    # a branch lying across. Anything of the colour inside an opening's own
    # rectangle belongs to that opening, however small: the signal colour
    # is in the artwork for no other reason.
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

    frames = [rectangle(f) for f in felder]
    # Left to right, top to bottom, so the first shot lands where a person
    # would expect the first shot.
    frames.sort(key=lambda f: (round(f["cy"] * 4), f["cx"]))

    art = heal(art, alle)

    # The holes, cut to the places the photographs will take and not to the
    # colour any more. What the opening gave up to become paper shaped is
    # painted over above, so nothing of the signal colour is left to show
    # around a picture.
    loch = Image.new("L", art.size, 0)
    for fr in frames:
        breit = max(1, round(fr["w"] * art.width))
        hoch = max(1, round(fr["h"] * art.height))
        kachel = Image.new("L", (breit, hoch), 255)
        if fr["angle"]:
            kachel = kachel.rotate(fr["angle"], resample=Image.BICUBIC,
                                   expand=True)
        cx, cy = fr["cx"] * art.width, fr["cy"] * art.height
        loch.paste(kachel, (round(cx - kachel.width / 2),
                            round(cy - kachel.height / 2)), kachel)
    loch = loch.filter(ImageFilter.GaussianBlur(0.8))
    alpha = Image.eval(loch, lambda v: 255 - v)
    overlay = art.convert("RGBA")
    overlay.putalpha(alpha)

    # A tilted photograph is drawn a touch larger than its place so that no
    # sliver of background shows along a rotated edge. The opening above is
    # the size it ends up at, so the place itself has to be that much
    # smaller, or the overlay would trim the overlap off the photograph
    # instead of off the background.
    for fr in frames:
        if fr["angle"]:
            fr["w"] /= TILT_OVERSIZE
            fr["h"] /= TILT_OVERSIZE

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
