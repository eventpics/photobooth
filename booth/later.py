"""Writing that nobody has to wait for.

A line for the messages, a changed setting, a file to be deleted: each is done
in no time, unless the memory card is busy with a photograph. Then it takes a
second or two, and on the interface's thread the screen stands still for that
long. So one thread does all of it, in the order it was asked for.
"""
from __future__ import annotations

import atexit
import logging
import queue
import threading
from typing import Callable

log = logging.getLogger(__name__)

_jobs: "queue.SimpleQueue[Callable[[], None]]" = queue.SimpleQueue()
_lock = threading.Lock()
_thread: threading.Thread | None = None


def later(job: Callable[[], None]) -> None:
    """Have it done as soon as everything before it is done."""
    global _thread
    _jobs.put(job)
    with _lock:
        if _thread is None:
            _thread = threading.Thread(target=_work, name="later", daemon=True)
            _thread.start()


def _work() -> None:
    while True:
        job = _jobs.get()
        try:
            job()
        except Exception:  # noqa: BLE001 - one bad file must not stop the ones after it
            log.warning("Writing failed", exc_info=True)


def wait_for_writes(timeout: float = 10.0) -> bool:
    """Until everything asked for so far has been done. False when it took too long."""
    if _thread is None or threading.current_thread() is _thread:
        return True
    done = threading.Event()
    later(done.set)
    return done.wait(timeout)


# The box is switched off right after the last message.
atexit.register(wait_for_writes)
