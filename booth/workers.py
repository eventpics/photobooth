"""One worker per destination, strictly sequential and in capture order."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Callable

from .journal import Journal

log = logging.getLogger(__name__)


class Refused(RuntimeError):
    """The destination will not take this one file, whatever the others do."""


class SinkWorker(threading.Thread):
    """Delivers what the journal still owes, one after the other, for ever.

    Nothing is given up. A failure only makes the waits longer, and as soon
    as the way is clear again (Journal.wake) everything goes on at once.
    """

    #: So many failures in a row, and the next picture may show whether the
    #: way or the picture is at fault. That is after ten minutes of trying.
    SUSPECT = 8

    def __init__(self, journal: Journal, sink: str,
                 handler: Callable[[Path, dict[str, Any]], None], interval: float = 2.0,
                 events=None, label: str = "", strict_order: bool = False,
                 ready: Callable[[], bool] = lambda: True) -> None:
        super().__init__(name=f"sink-{sink}", daemon=True)
        self.strict_order = strict_order
        self.journal = journal
        self.events = events
        self.label = label or sink
        self.sink = sink
        self.handler = handler
        self.interval = interval
        #: Whether the destination is switched on at all.
        self.ready = ready
        #: Why the queue is stuck, as the log has it already.
        self.stuck = ""
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        log.info("Worker for %s started", self.sink)
        while not self._stop.is_set():
            try:
                busy = self.ready() and self.step()
            except Exception:  # noqa: BLE001 - the queue must never die
                log.exception("Worker for %s stumbled", self.sink)
                busy = False
            if not busy:
                self._stop.wait(self.interval)

    def step(self) -> bool:
        """Deliver the next one. False if nothing is due, or it did not work."""
        item = self.journal.claim_next(self.sink, strict_order=self.strict_order)
        if item is None:
            return False
        how = self._deliver(item)
        if how == "failed" and self.strict_order and item["attempts"] + 1 >= self.SUSPECT:
            # One picture must not hold up an evening for ever. It is only
            # overtaken once another one has proved that the way is clear.
            other = self.journal.claim_next(self.sink, strict_order=True, after=item["id"])
            if other is not None and self._deliver(other) == "sent":
                self.journal.step_aside(item["id"], self.sink)
                return True
        return how != "failed"

    def _deliver(self, item: dict[str, Any]) -> str:
        """Hand over one file: "sent", "gone", "refused" or "failed"."""
        path = Path(item["path"])
        if not path.exists():
            # Discarded or cleaned up after being queued: nothing owed.
            self.journal.done(item["id"], self.sink, sent=False)
            return "gone"
        try:
            self.handler(path, item)
        except Refused as exc:
            self.journal.failed(item["id"], self.sink, str(exc), alone=True)
            if item["state"] != "failed":
                self._say(f"{self.label} nimmt {path.name} nicht an: {exc}", "error")
            return "refused"
        except Exception as exc:  # noqa: BLE001 - whatever it is, it is tried again
            message = str(exc) or exc.__class__.__name__
            self.journal.failed(item["id"], self.sink, message)
            # Whole sentences are meant for the host. One of those is told even
            # if the network has been away before.
            sentence = message.endswith(".")
            if not self.stuck or (sentence and message != self.stuck):
                self.stuck = message
                self._say(f"{self.label}: " + (message if sentence
                                               else f"Die Bilder warten ({message})"), "warn")
            return "failed"
        self.journal.done(item["id"], self.sink)
        if self.stuck:
            self.stuck = ""
            self._say(f"{self.label}: Es geht weiter, die ältesten Bilder zuerst", "good")
        if item["kind"] == "result":
            self._say(f"{path.name} auf {self.label} gesichert", "good")
        return "sent"

    def _say(self, text: str, level: str) -> None:
        if self.events is not None:
            self.events.add(text, level)
