"""Finding out where the picture is sharp, by looking at the picture.

The focus motor reports a position in dioptres, one over the distance in
metres. The conversion is the same for every Camera Module 3 and fits none of
them exactly: on the first booth the position for "0.9 m" is sharp at two
metres. A distance on that scale proves nothing, in either direction. It once
made us throw a good measurement away and keep a bad one.

What does prove something is the picture. Fine structure is strongest where it
is in focus and fades on either side. So the calibration takes a frame at a
handful of lens positions, cuts the middle of each into small tiles, and asks
every tile where it was sharpest. A blank wall looks the same at every
position. Its tiles stay silent, and then the box says so instead of guessing.

Checked against 168 pictures of a printed sheet between 1.25 and 2 metres:
never further than 0.05 from the sharpest position, where 0.2 to either side
still keeps 95 per cent of the detail.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

#: The lens positions the calibration looks at. Nought is infinity on the
#: nominal scale, two is half a metre. Modules differ by more than half a
#: dioptre, so this starts well before and ends well after the guests.
SWEEP = tuple(round(0.2 * i, 1) for i in range(11))

#: Anything sharp only beyond this is within arm's reach of the box: whoever
#: pressed the button, not a guest.
NEAREST = 1.75

#: The part of the picture that is looked at: left, top, right, bottom. Guests
#: stand in the middle, a plant or a table at the edge is not what matters.
PART = (0.2, 0.1, 0.8, 0.9)

#: Side of a tile in pixels of the photograph. At two metres a sheet of A4
#: covers about a dozen, a face about nine.
TILE = 128

#: How much stronger the structure of a tile has to be when sharp than when
#: blurred. The grain on a blank wall never got past 1.9, print and fabric
#: start at 2.5, and the sheet gets to 28.
CLEAR = 2.0

#: A blurred edge spills into the tile beside it, which then looks best out of
#: focus. A tile this much weaker than its strongest neighbour is not asked.
SPILL = 0.15

#: So many tiles have to agree, and so closely, before they count.
ENOUGH = 8
AGREE = 0.15

#: How much of the sharpness has to be there again on the frame taken
#: afterwards, at the position that was found.
HOLDS = 0.6


@dataclass
class Sharpest:
    """Where the guests are sharp, and which tiles say so."""

    lens: float
    tiles: np.ndarray
    strength: float

    def confirmed_by(self, seen: np.ndarray) -> bool:
        """Whether a later frame at this position is as sharp as promised.

        Somebody walking through the picture makes tiles light up at one lens
        position as well. On the next frame that is gone.
        """
        return float(seen[self.tiles].sum()) >= HOLDS * self.strength


def structure(pixels: np.ndarray) -> np.ndarray:
    """How much fine structure each tile of the middle of the picture holds."""
    height, width = pixels.shape[:2]
    left, top, right, bottom = (int(share * side) // 2 * 2 for share, side in
                                zip(PART, (width, height, width, height)))
    # The green channel alone: it carries most of the light and least grain.
    green = pixels[top:bottom, left:right, 1].astype(np.uint16)
    # Four pixels into one: halves the grain and keeps the blur that matters.
    half = (green[::2, ::2] + green[1::2, ::2]
            + green[::2, 1::2] + green[1::2, 1::2]).astype(np.int32)
    side = TILE // 2
    rows, columns = half.shape[0] // side, half.shape[1] // side
    half = half[:rows * side, :columns * side]
    energy = np.zeros(half.shape, np.float32)
    energy[:, 1:-1] += (half[:, 2:] - half[:, :-2]) ** 2
    energy[1:-1] += (half[2:] - half[:-2]) ** 2
    return energy.reshape(rows, side, columns, side).mean((1, 3))


def sharpest(lens: Sequence[float], seen: Sequence[np.ndarray]) -> Sharpest | None:
    """The lens position at which the nearest thing in the middle is sharp.

    The nearest and not the strongest: whoever stands at the mark is in front
    of everything else, and a wall of fairy lights three metres behind has
    more structure than a face. None when nothing in the picture has any.
    """
    lens = np.asarray(lens, float)
    curves = np.log(np.asarray(seen, float) + 1e-3)
    best = curves.max(0)
    rise = best - curves.min(0)

    # Between the positions: a parabola through the best one and the two
    # beside it.
    at = np.clip(curves.argmax(0), 1, len(lens) - 2)
    row, column = np.indices(at.shape)
    before, middle, after = (curves[at + i, row, column] for i in (-1, 0, 1))
    bend = before - 2 * middle + after
    shift = np.where(bend < 0, 0.5 * (before - after) / np.where(bend < 0, bend, -1.0), 0.0)
    position = lens[at] + np.clip(shift, -1.0, 1.0) * (lens[1] - lens[0])

    edge = np.pad(best, 1, mode="edge")
    around = np.max([edge[1 + i:edge.shape[0] - 1 + i, 1 + j:edge.shape[1] - 1 + j]
                     for i in (-1, 0, 1) for j in (-1, 0, 1)], axis=0)
    speaks = (rise >= np.log(CLEAR)) & (best >= around + np.log(SPILL))

    # First the middle half, where somebody stands who was asked to stand
    # there. The full width only if that has nothing to say.
    aside = np.abs((column + 0.5) / at.shape[1] - 0.5)
    for reach in (0.25, 0.5):
        asked = speaks & (aside <= reach)
        grid = np.arange(lens[0], lens[-1] + 0.01, 0.02)
        votes = np.array([(np.abs(position[asked] - g) <= AGREE).sum() for g in grid])
        if votes.max() < ENOUGH:
            continue
        nearest = grid[votes >= ENOUGH].max()
        close = (grid <= nearest) & (grid >= nearest - 2 * AGREE)
        centre = grid[close][votes[close].argmax()]
        group = asked & (np.abs(position - centre) <= AGREE)
        return Sharpest(lens=round(float(np.average(position[group], weights=rise[group])), 3),
                        tiles=group,
                        strength=float(np.asarray(seen, float)[:, group].sum(1).max()))
    return None
