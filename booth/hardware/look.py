"""How light, how yellow and how sharp a photograph is, in a few figures.

Taken of every photograph on its way to the card, and of one frame at the end
of a calibration, so that booth/drift.py can compare the two.
"""

from __future__ import annotations

from math import log2
from typing import Any

import numpy as np

#: One pixel in so many, each way, is enough to know how light a picture is.
GRAIN = 16

#: How much light a value in the picture stands for, nought to one.
_CODED = np.arange(256) / 255
LIGHT = np.where(_CODED <= 0.04045, _CODED / 12.92, ((_CODED + 0.055) / 1.055) ** 2.4)

#: The brighter parts: what so many per cent of the picture stay below. Faces
#: and shirts are up there. Dark suits are not, and they pull the average down
#: by as much as a sunset does. The other two are for pictures in which those
#: parts have turned white and no longer say how much too light they are.
LEVELS, WHITE = (90, 75, 50), 0.95

#: The colour of the light is read off so many patches, down and across. The
#: lighter a patch, the more it counts, by this power: the wall and the shirts
#: near the lamp, not one red dress.
PATCHES, POWER = (8, 12), 6

#: Side of the tiles that are asked how sharp they are, and the rows that are
#: read for it: bands of eight, one band in four. A quarter of the picture
#: says the same as all of it.
TILE, BAND, EVERY = 216, 8, 4

#: With less structure than this a tile is a wall, neither sharp nor blurred,
#: and with fewer tiles than this the picture has nothing to say.
PLAIN, TILES = 2.0, 12


def figures(pixels: np.ndarray, seen: dict[str, Any]) -> dict[str, Any]:
    """`pixels` is the photograph, `seen` what the camera reported with it.

    The figures say what light there was, not what became of it in the
    picture: a host who asks for lighter or warmer pictures changes none.
    """
    exposure = float(seen.get("ExposureTime") or 0) * float(seen.get("AnalogueGain") or 0) \
        * float(seen.get("DigitalGain") or 1) / 1e6
    spots = LIGHT[pixels[::GRAIN, ::GRAIN, :3]]
    levels = np.percentile(spots[..., 1], LEVELS)
    lux, colour, sharp = seen.get("Lux"), yellow(spots, seen), sharpness(pixels[..., 1])
    return {"lux": round(float(lux), 1) if lux else None,
            "levels": [round(float(each) / exposure, 3) for each in levels] if exposure else None,
            "white": int((levels >= WHITE).sum()),
            "yellow": round(colour, 2) if colour is not None else None,
            "sharp": round(sharp, 3) if sharp is not None else None}


def yellow(spots: np.ndarray, seen: dict[str, Any]) -> float | None:
    """How much more red than blue there is in the light, in stops."""
    down, across = PATCHES
    height, width = spots.shape[0] // down, spots.shape[1] // across
    patches = spots[:height * down, :width * across] \
        .reshape(down, height, across, width, 3).mean((1, 3)).reshape(-1, 3)
    patches = patches[patches.max(axis=1) < WHITE]
    if len(patches) < down * across // 4:
        return None
    red, _, blue = (patches ** POWER).mean(axis=0) ** (1 / POWER)
    more_red, more_blue = seen.get("ColourGains") or (1.0, 1.0)
    if min(red, blue, more_red, more_blue) <= 0:
        return None
    return log2(red / more_red) - log2(blue / more_blue)


def sharpness(green: np.ndarray) -> float | None:
    """What the sharpest tenth of the picture reaches, about 0.9 when in focus.

    Fine contrast over coarse contrast, tile by tile. Blur takes the fine one
    and leaves the coarse one, so the ratio does not care whether somebody
    wears stripes or plain linen.
    """
    height, width = (side // TILE for side in green.shape)
    found: list[float] = []
    for top in range(0, height * TILE, TILE):
        rows = np.concatenate([green[top + at:top + at + BAND, :width * TILE]
                               for at in range(0, TILE, BAND * EVERY)]).astype(np.int16)
        bands = rows.shape[0] // BAND
        # Inside the tiles only: the step from one to the next belongs to none.
        fine = np.abs(np.diff(rows.reshape(rows.shape[0], width, TILE), axis=2)).mean((0, 2))
        blocks = rows.reshape(bands, BAND, width, TILE // BAND, BAND).mean((1, 4))
        coarse = np.abs(np.diff(blocks, axis=2)).mean((0, 2))
        found += (fine[coarse > PLAIN] / coarse[coarse > PLAIN]).tolist()
    return float(np.percentile(found, 90)) if len(found) >= TILES else None
