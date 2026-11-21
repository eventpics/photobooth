"""Tells a busy box apart from a hung one, and says so in the log.

At the first real party the screen froze four times. Each time the picture
stood still, the touchscreen still reacted to the finger, and only pulling the
power helped. The log said nothing at all: the last line before the restart was
an ordinary one, minutes old.

That is the hole this closes. The interface stamps the clock on every tick; a
thread of its own watches that stamp. When it stops moving, the stacks of every
thread go into the journal, so the next freeze names the line it is standing on
instead of leaving us to guess. The watchdog in autostart/watchdog.sh restarts
the box a minute later either way; this one only makes sure we learn why.

Nothing here can block the interface: the watching thread never takes a lock
the interface holds, and dumping the stacks happens on the watching thread.
"""

from __future__ import annotations

import faulthandler
import logging
import sys
import threading
import time

log = logging.getLogger(__name__)

#: Longer than this without a tick and the interface counts as stuck. The tick
#: runs four times a second, so anything above a second is already unusual;
#: six seconds leaves room for a slow save without crying wolf.
STALL_S = 6.0

#: While it stays stuck, the stacks go into the journal at most this often.
#: A box that hangs for ten minutes should not fill the card with the same
#: traceback two hundred times.
REPEAT_S = 60.0

#: The start is allowed to be slow. Camera, light and the live image come up
#: inside Qt, and that took thirteen seconds on the booth without anything
#: being wrong. Reporting it would teach everyone to ignore the warning.
GRACE_S = 30.0


class Health:
    """The interface's pulse, and what to do when it stops."""

    def __init__(self, stall_s: float = STALL_S, repeat_s: float = REPEAT_S,
                 grace_s: float = GRACE_S) -> None:
        self.stall_s = stall_s
        self.repeat_s = repeat_s
        self.grace_s = grace_s
        self._started_at = 0.0
        self._beat = time.monotonic()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        # What the settings page shows: how often, how long, and when last.
        self.stalls = 0
        self.longest_s = 0.0
        self.last_at: float | None = None

    # -- from the interface ---------------------------------------------------------
    def beat(self) -> None:
        """One tick of the interface. Cheap on purpose: one assignment."""
        self._beat = time.monotonic()

    # -- the watching thread --------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._started_at = time.monotonic()
        self._beat = self._started_at
        self._thread = threading.Thread(target=self._watch, name="health", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def age(self) -> float:
        return time.monotonic() - self._beat

    def report(self) -> dict:
        return {"stalled": self.age() > self.stall_s,
                "age_s": round(self.age(), 1),
                "stalls": self.stalls,
                "longest_s": round(self.longest_s, 1)}

    def _watch(self) -> None:
        stuck_since: float | None = None
        last_dump = 0.0
        while not self._stop.wait(1.0):
            if time.monotonic() - self._started_at < self.grace_s:
                continue
            age = self.age()
            if age <= self.stall_s:
                if stuck_since is not None:
                    dauer = time.monotonic() - stuck_since
                    log.warning("Die Oberfläche antwortet wieder, nach %.1f s", dauer)
                    stuck_since = None
                continue

            now = time.monotonic()
            if stuck_since is None:
                stuck_since = now - age
                self.stalls += 1
                self.last_at = time.time()
                log.error("Die Oberfläche hängt seit %.1f s. Hier stehen alle Fäden:", age)
                self._dump()
                last_dump = now
            elif now - last_dump >= self.repeat_s:
                log.error("Die Oberfläche hängt weiter, seit %.1f s:", age)
                self._dump()
                last_dump = now
            self.longest_s = max(self.longest_s, age)

    @staticmethod
    def _dump() -> None:
        """Every thread's Python stack into the journal.

        faulthandler writes to a real file descriptor, which is why this goes
        to stderr and not through logging: under systemd stderr is the journal,
        and the dump arrives even when the interpreter is busy elsewhere.
        """
        try:
            faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
            sys.stderr.flush()
        except Exception:  # noqa: BLE001 - a missing dump must not take the box down
            log.exception("Stacks konnten nicht geschrieben werden")


#: One for the whole program. The interface starts it, everything else only
#: reads from it.
health = Health()
