"""How light and how sharp a photograph is, in three figures.

Taken of every photograph on its way to the card, and of one frame at the end
of a calibration, so that booth/drift.py can compare the two.
"""

from __future__ import annotations

from typing import Any

import numpy as np

#: One pixel in so many, each way, is enough to know how light a picture is.
GRAIN = 16

#: The brighter parts: what so many per cent of the picture stay below. Faces
#: and shirts are up there. Dark suits are not, and they pull the average down
#: by as much as a sunset does.
BRIGHTER = 90

#: Side of the tiles that are asked how sharp they are, and the rows that are
#: read for it: bands of eight, one band in four. A quarter of the picture
#: says the same as all of it.
TILE, BAND, EVERY = 216, 8, 4

#: With less structure than this a tile is a wall, neither sharp nor blurred,
#: and with fewer tiles than this the picture has nothing to say.
PLAIN, TILES = 2.0, 12


def figures(pixels: np.ndarray, seen: dict[str, Any]) -> dict[str, float | None]:
    """`pixels` is the photograph, `seen` what the camera reported with it.

    Both figures for the light say how much there was, not how light the
    picture came out: a host who asks for lighter pictures changes neither.
    """
    green = pixels[..., 1]
    exposure = float(seen.get("ExposureTime") or 0) * float(seen.get("AnalogueGain") or 0) \
        * float(seen.get("DigitalGain") or 1)
    value = float(np.percentile(green[::GRAIN, ::GRAIN], BRIGHTER)) / 255
    light = value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
    lux, sharp = seen.get("Lux"), sharpness(green)
    return {"lux": round(float(lux), 1) if lux else None,
            "high": round(light / exposure * 1e6, 3) if exposure and light else None,
            "sharp": round(sharp, 3) if sharp is not None else None}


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
