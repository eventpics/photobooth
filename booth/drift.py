"""Whether the photographs still look the way they did when the box was calibrated.

Exposure, colour and focus are measured once and then stay, so that all the
pictures of an evening look alike. That is right for as long as the light
stays as well. A box calibrated in daylight takes dark pictures after sunset,
and nobody notices before the party is over.

So the box compares. Every photograph is measured on its way to the card, and
between two groups the live picture tells how much light there is in the room.
When the photographs have come to be half as light as they were meant to be,
or nothing in them is sharp any more, the start screen says so and offers to
calibrate again. Nothing is changed without being asked: how light the
pictures are is up to the host.

Light is counted in stops from the calibration. Minus one is half of it, plus
one is twice as much.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from math import log2
from statistics import median
from typing import Any, Callable


class Drift:
    """Fed with every photograph and every look at the room, asked by the screen."""

    #: Half the light, and nearly twice as much. Too much is worse than too
    #: little: what has turned white stays white.
    DARK, BRIGHT = -1.0, 0.8
    #: Said once, it is taken back when so much of it is left. Otherwise one
    #: group in white shirts would switch the notice off and the next one on.
    LEFT = 0.7
    #: The last so many photographs count, and so many there have to be.
    PHOTOS, ENOUGH = 5, 3
    #: Blurred is what has lost so much of the sharpness it had at the
    #: calibration, in all of the last so many photographs. One in which
    #: somebody jumped is not enough.
    BLURRED, ALL_OF = 0.6, 4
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
        self._photos: deque[tuple[float, float | None, float | None]] = deque(maxlen=self.PHOTOS)
        self._room: deque[tuple[float, float]] = deque()
        self._accepted = 0.0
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
    def photo(self, look: dict[str, float | None]) -> None:
        """A photograph has been taken. `look` is what look.py says about it."""
        with self._lock:
            calibrated = self._reference()
            if calibrated and look.get("lux"):
                self._photos.append((self._stops(look, calibrated), look.get("sharp"),
                                     self._room_now()))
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
                    self._accepted = self._expected(calibrated) or 0.0
                self._judge(calibrated)

    # -- what is made of it ------------------------------------------------------
    @staticmethod
    def _stops(look: dict[str, float | None], calibrated: dict[str, Any]) -> float:
        """How far a photograph is off, as far as both figures say the same.

        The average follows the clothes: a group in black is a stop darker
        than one in white. The brighter parts follow whatever shines. Light
        that has really gone is missing in both.
        """
        off = [log2(look[key] / calibrated[key]) for key in ("lux", "high")
               if look.get(key) and calibrated.get(key)]
        return min(off, key=abs) if min(off) * max(off) > 0 else 0.0

    def _room_now(self) -> float | None:
        if not self._room or self._room[-1][0] - self._room[0][0] < self.ROOM_ENOUGH_S:
            return None
        return median(lux for _, lux in self._room)

    def _expected(self, calibrated: dict[str, Any]) -> float | None:
        """How far off the next photograph will be, None when there is no telling.

        The photographs know best. Between them the room goes on changing, and
        after a long break it knows better: a box that was set up at noon has
        to say so in the evening, before the first group is photographed. What
        the lamp adds for a photograph stays the same. The rest of the light
        goes up and down with the live picture.
        """
        if len(self._photos) >= self.ENOUGH:
            stops, then = median(p[0] for p in self._photos), self._photos[-1][2]
        else:
            stops, then = 0.0, calibrated.get("usual")
        now = self._room_now()
        if now is None or then is None or not calibrated.get("room"):
            return stops if len(self._photos) >= self.ENOUGH else None
        light = calibrated["lux"] * 2 ** stops
        lamp = min(max(calibrated["lux"] - calibrated["room"], 0.0), light)
        return log2(max(lamp + (light - lamp) * now / then, 0.001) / calibrated["lux"])

    def _judge(self, calibrated: dict[str, Any]) -> None:
        stops, said, self.what = self._expected(calibrated), self.what, ""
        if stops is not None:
            if self.DARK * self.LEFT < stops < self.BRIGHT * self.LEFT:
                self._accepted = 0.0            # it fits again by itself
            off = stops - self._accepted
            if off <= self.DARK * (self.LEFT if said == "dark" else 1):
                self.what = "dark"
            elif off >= self.BRIGHT * (self.LEFT if said == "bright" else 1):
                self.what = "bright"
        if not self.what and calibrated.get("sharp"):
            sharp = [each[1] for each in self._photos if each[1] is not None]
            if len(sharp) >= self.ALL_OF \
                    and max(sharp[-self.ALL_OF:]) < self.BLURRED * calibrated["sharp"]:
                self.what = "blurred"

    # -- what comes out ----------------------------------------------------------
    def state(self) -> dict[str, Any]:
        """`what` is "dark", "bright", "blurred" or nothing, `stops` how far off.

        `accepted` is how far off the host has decided to leave it.
        """
        with self._lock:
            calibrated = self._reference()
            stops = self._expected(calibrated) if calibrated else None
            room = self._room_now()
            return {"what": self.what if calibrated else "",
                    "stops": None if stops is None else round(stops, 2),
                    "accepted": round(self._accepted, 2),
                    "room": None if room is None else round(room, 1),
                    "photos": len(self._photos)}
