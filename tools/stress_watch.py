"""Watches the interface of the long test from outside: what keeps it waiting?

Inside the program nobody can tell. While the interface waits for another part
of it, whoever could write that down is often waiting as well. So this is a
program of its own, and stress_test.py starts it. The interface leaves the time
in a piece of shared memory at every turn. When it stops doing that, this looks
25 times a second at what every thread of the test is doing, and prints one
line of JSON as soon as the interface goes on.

The letter is the state: R at work or in line for a processor, D waiting for a
card, S waiting for something else. Behind it the place in the kernel. futex is
another thread, folio a page of memory, jbd2 or transaction the notes the file
system keeps on the card, and whoever is in poll has nothing to do.
"""
from __future__ import annotations

import json
import mmap
import os
import struct
import sys
import time
from collections import Counter

LOOK_S = 0.04
#: From when on the interface counts as silent, and how long is worth a line.
SILENT_S, WORTH_S = 0.2, 0.5


def fields(task: str) -> tuple[str, list[str]]:
    """The name of a thread, and what the kernel says about it after that."""
    with open(f"{task}/stat", encoding="utf-8", errors="replace") as fh:
        name, _, rest = fh.read().partition("(")[2].rpartition(") ")
    return name, rest.split()


def look(test: int, above: int, seen: dict[str, Counter]) -> None:
    """Add what everybody is doing now: the test's threads, and whoever shows its picture."""
    tasks = {each: f"/proc/{test}/task/{each}" for each in os.listdir(f"/proc/{test}/task")}
    for who, task in {**tasks, "screen": f"/proc/{above}"}.items():
        try:
            name, rest = fields(task)
            with open(f"{task}/wchan", encoding="ascii") as fh:
                doing = f"{rest[0]} {fh.read().strip('0')}".strip()
        except OSError:
            continue                # it has just ended
        who = "interface" if who == str(test) else who if who == "screen" else name
        seen.setdefault(who, Counter())[doing] += 1


def main(pulse: int) -> None:
    test = os.getppid()
    above = int(fields(f"/proc/{test}")[1][1])
    beat = mmap.mmap(pulse, 8, prot=mmap.PROT_READ)
    seen: dict[str, Counter] = {}
    looks, since, practised = 0, 0.0, 0.0
    while os.getppid() == test:
        time.sleep(LOOK_S)
        now, last = time.monotonic(), struct.unpack("d", beat[:8])[0]
        if not last:
            continue                # caught while it was being written
        if now - last > SILENT_S:
            looks, since = looks + 1, last
            look(test, above, seen)
        elif looks:
            if last - since >= WORTH_S:
                busy = {who: dict(what.most_common(3)) for who, what in seen.items()
                        if who in ("interface", "screen")
                        or sum(n for doing, n in what.items() if doing[0] in "DR") > looks / 5}
                print(json.dumps({"ms": round((last - since) * 1000), "looks": looks,
                                  "who": busy}), flush=True)
            looks, seen = 0, {}
        elif now - practised > 2:
            # So that this program itself is in memory when it is needed.
            practised = now
            look(test, above, {})


if __name__ == "__main__":
    main(int(sys.argv[1]))
