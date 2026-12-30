"""Whether the photographs still look the way they did when the box was calibrated.

Exposure, colour and focus are measured once and then stay, so that all the
pictures of an evening look alike. That is right for as long as the light
stays as well. A box calibrated in daylight takes dark and yellow pictures
after sunset, and nobody notices before the party is over.

So the box compares. Every photograph is measured on its way to the card, and
between two groups the live picture tells how much light there is in the room.
When the photographs have come to be half as light as they were meant to be,
or clearly more yellow, or nothing in them is sharp any more, the start screen
says so and offers to calibrate again. Nothing is changed without being asked:
how the pictures look is up to the host.

Light is counted in stops from the calibration. Minus one is half of it, plus
one is twice as much. Colour is counted the same way: plus one is twice as
much red for the same blue.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from math import log2
from statistics import median
from typing import Any, Callable, NamedTuple


class Photo(NamedTuple):
    """One photograph, compared with the calibration."""

    light: float                # stops
    colour: float | None        # stops, plus is more yellow
    sharp: float | None         # the figure itself
    room: float | None          # how light the room was at the time


class Drift:
    """Fed with every photograph and every look at the room, asked by the screen."""

    #: Half the light, and rather more than twice as much. Taken at a wedding
    #: whose light never changed, 55 of 56 photographs could have been the
    #: calibration without a false alarm all evening. With a stop to either
    #: side, groups in white would have been called too light more often.
    DARK, BRIGHT = -1.0, 1.2
    #: So much more yellow or blue anybody can see. A living room came that
    #: far on a December afternoon half an hour before sunset, and it never
    #: lost half of its light. The wedding stayed within 0.42.
    COLOUR = 0.6
    #: Said once, it is taken back when so much of it is left. Otherwise one
    #: group in white shirts would switch the notice off and the next one on.
    LEFT = 0.7
    #: The last so many photographs count, and so many there have to be. The
    #: longest series has four: one group alone never decides anything.
    PHOTOS, ENOUGH = 7, 5
    #: Blurred is what has lost so much of the sharpness it had at the
    #: calibration, and the last ENOUGH photographs all have to be.
    BLURRED = 0.6
    #: The room is what the live picture showed in the middle of so many
    #: seconds, once it has been watched for so many. Somebody who stands in
    #: front of the lens, or a dance with the lights out, is over by then.
    ROOM_S, ROOM_ENOUGH_S = 600.0, 180.0

    def __init__(self, config: Any, clock: Callable[[], float] = time.monotonic) -> None:
        self._config = config
        self._clock = clock
        self._lock = threading.Lock()
        self._start(None)

    def _start(self, calibrated_at: Any) -> None:
        #: The calibration all of this belongs to.
        self._since = calibrated_at
        self._photos: deque[Photo] = deque(maxlen=self.PHOTOS)
        self._room: deque[tuple[float, float]] = deque()
        #: How far off the host has decided to leave the light and the colour.
        self._accepted = [0.0, 0.0]
        self.what = ""

    def _reference(self) -> dict[str, Any] | None:
        """What the last calibration saw. A new one makes a new start."""
        camera = self._config.section("camera")
        found = camera.get("measured") or {}
        if found.get("at") != self._since:
            self._start(found.get("at"))
        if camera.get("controls", {}).get("ae_enable"):
            return None                 # the camera follows the light by itself
        look = found.get("look")
        return look if look and look.get("lux") else None

    # -- what comes in -----------------------------------------------------------
    def photo(self, look: dict[str, Any]) -> None:
        """A photograph has been taken. `look` is what look.py says about it."""
        with self._lock:
            calibrated = self._reference()
            if calibrated and look.get("lux"):
                now, then = look.get("yellow"), calibrated.get("yellow")
                self._photos.append(Photo(
                    self._stops(look, calibrated),
                    None if now is None or then is None else now - then,
                    look.get("sharp"), self._room_now()))
                self._judge(calibrated)

    def room(self, lux: float) -> None:
        """How light the live picture is while nobody is being photographed."""
        with self._lock:
            calibrated = self._reference()
            if not calibrated or not lux:
                return
            now = self._clock()
            self._room.append((now, float(lux)))
            while now - self._room[0][0] > self.ROOM_S:
                self._room.popleft()
            if calibrated.get("usual") is None and now - self._room[0][0] > 0.9 * self.ROOM_S:
                # The calibration had somebody standing at the mark. This is
                # the same light without them, and what later looks at the
                # room are compared with.
                calibrated["usual"] = round(self._room_now(), 1)
                self._config.save()
            self._judge(calibrated)

    def accept(self) -> None:
        """The host has seen it and leaves it at that. Counted from here on."""
        with self._lock:
            calibrated = self._reference()
            if calibrated:
                if self.what == "blurred":
                    self._photos.clear()        # the lens may be clean by now
                else:
                    self._accepted = [self._light(calibrated) or 0.0, self._colour() or 0.0]
                self._judge(calibrated)

    # -- what is made of it ------------------------------------------------------
    @staticmethod
    def _stops(look: dict[str, Any], calibrated: dict[str, Any]) -> float:
        """How far a photograph is off, as far as both figures say the same.

        The average follows the clothes: a group in black is a stop darker
        than one in white. The brighter parts follow whatever shines. Light
        that has really gone is missing in both.
        """
        off = [log2(look["lux"] / calibrated["lux"])]
        levels, meant = look.get("levels"), calibrated.get("levels")
        brightest = look.get("white", 0)        # of those that still tell
        if levels and meant and brightest < len(levels):
            if min(levels[brightest], meant[brightest]) > 0:
                off.append(log2(levels[brightest] / meant[brightest]))
        return min(off, key=abs) if min(off) * max(off) > 0 else 0.0

    def _room_now(self) -> float | None:
        if not self._room or self._room[-1][0] - self._room[0][0] < self.ROOM_ENOUGH_S:
            return None
        return median(lux for _, lux in self._room)

    def _light(self, calibrated: dict[str, Any]) -> float | None:
        """How far off the next photograph will be, None when there is no telling.

        The photographs know best. Between them the room goes on changing, and
        after a long break it knows better: a box that was set up at noon has
        to say so in the evening, before the first group is photographed. What
        the lamp adds for a photograph stays the same. The rest of the light
        goes up and down with the live picture.
        """
        if len(self._photos) >= self.ENOUGH:
            stops, then = median(each.light for each in self._photos), self._photos[-1].room
        else:
            stops, then = 0.0, calibrated.get("usual")
        now = self._room_now()
        if now is None or then is None or not calibrated.get("room"):
            return stops if len(self._photos) >= self.ENOUGH else None
        light = calibrated["lux"] * 2 ** stops
        lamp = min(max(calibrated["lux"] - calibrated["room"], 0.0), light)
        return log2(max(lamp + (light - lamp) * now / then, 0.001) / calibrated["lux"])

    def _colour(self) -> float | None:
        """How much more yellow the photographs are than they were meant to be."""
        found = [each.colour for each in self._photos if each.colour is not None]
        return median(found) if len(found) >= self.ENOUGH else None

    def _judge(self, calibrated: dict[str, Any]) -> None:
        said, self.what = self.what, ""
        for at, (off, limits) in enumerate((
                (self._light(calibrated), {"dark": self.DARK, "bright": self.BRIGHT}),
                (self._colour(), {"blue": -self.COLOUR, "yellow": self.COLOUR}))):
            if off is None:
                continue
            if all(off / limit < self.LEFT for limit in limits.values()):
                self._accepted[at] = 0.0            # it fits again by itself
            off -= self._accepted[at]
            for what, limit in limits.items():
                if not self.what and off / limit >= (self.LEFT if said == what else 1):
                    self.what = what
        if not self.what and calibrated.get("sharp"):
            sharp = [each.sharp for each in self._photos if each.sharp is not None][-self.ENOUGH:]
            if len(sharp) == self.ENOUGH and max(sharp) < self.BLURRED * calibrated["sharp"]:
                self.what = "blurred"

    # -- what comes out ----------------------------------------------------------
    def state(self) -> dict[str, Any]:
        """`what` is "dark", "bright", "yellow", "blue", "blurred" or nothing.

        `stops` and `colour` say how far off the light and its colour are, and
        `accepted` whether the host has decided to leave it like that.
        """
        with self._lock:
            calibrated = self._reference()
            stops = self._light(calibrated) if calibrated else None
            colour = self._colour() if calibrated else None
            room = self._room_now()
            return {"what": self.what if calibrated else "",
                    "stops": None if stops is None else round(stops, 2),
                    "colour": None if colour is None else round(colour, 2),
                    "accepted": any(self._accepted),
                    "room": None if room is None else round(room, 1),
                    "photos": len(self._photos)}
