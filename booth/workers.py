"""One worker per destination, strictly sequential and in capture order."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Callable

from .journal import Journal
from .language import tr

log = logging.getLogger(__name__)


class Refused(RuntimeError):
    """The destination will not take this one file, whatever the others do."""


def _as_written(item: dict[str, Any]) -> Path | None:
    path = Path(item["path"])
    return path if path.exists() else None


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
                 ready: Callable[[], bool] = lambda: True,
                 find: Callable[[dict[str, Any]], Path | None] | None = None) -> None:
        super().__init__(name=f"sink-{sink}", daemon=True)
        self.strict_order = strict_order
        self.journal = journal
        self.events = events
        self.label = label or sink
        self.sink = sink
        self.handler = handler
        self.interval = interval
        #: Whether the destination is there and switched on at all.
        self.ready = ready
        #: Where a picture is now, see UsbTarget.find().
        self.find = find or _as_written
        #: Why the queue is stuck, as the log has it already.
        self.stuck = ""
        self._over = threading.Event()
        self._called = threading.Event()

    def stop(self) -> None:
        self._over.set()
        self._called.set()

    def call(self) -> None:
        """There is something to do, no need to wait for the next look."""
        self._called.set()

    def run(self) -> None:
        log.info("Worker for %s started", self.sink)
        while not self._over.is_set():
            try:
                busy = self.ready() and self.step()
            except Exception:  # noqa: BLE001 - the queue must never die
                log.exception("Worker for %s stumbled", self.sink)
                busy = False
            if not busy:
                self._called.wait(self.interval)
                self._called.clear()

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
        try:
            path = self.find(item)
        except FileNotFoundError as exc:
            # Its stick has been pulled out this very moment, and the screen
            # says so already.
            self.journal.failed(item["id"], self.sink, str(exc))
            return "failed"
        if path is None:
            # Discarded or cleaned up after being queued: nothing owed.
            self.journal.done(item["id"], self.sink, sent=False)
            return "gone"
        try:
            self.handler(path, item)
        except Refused as exc:
            self.journal.failed(item["id"], self.sink, str(exc), alone=True)
            if item["state"] != "failed":
                self._say(tr("{label} nimmt {name} nicht an: {error}", label=tr(self.label),
                             name=path.name, error=exc), "error")
            return "refused"
        except Exception as exc:  # noqa: BLE001 - whatever it is, it is tried again
            message = str(exc) or exc.__class__.__name__
            self.journal.failed(item["id"], self.sink, message)
            # Whole sentences are meant for the host. One of those is told even
            # if the network has been away before.
            sentence = message.endswith(".")
            if not self.stuck or (sentence and message != self.stuck):
                self.stuck = message
                self._say(tr("{label}: {message}", label=tr(self.label),
                             message=message if sentence
                             else tr("Die Bilder warten ({reason})", reason=message)), "warn")
            return "failed"
        self.journal.done(item["id"], self.sink)
        if self.stuck:
            self.stuck = ""
            self._say(tr("{label}: Es geht weiter, die ältesten Bilder zuerst",
                         label=tr(self.label)), "good")
        if item["kind"] == "result":
            self._say(tr("{name} auf {label} gespeichert", name=path.name,
                         label=tr(self.label)), "good")
        return "sent"

    def _say(self, text: str, level: str) -> None:
        if self.events is not None:
            self.events.add(text, level)
