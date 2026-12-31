"""A whole party without guests: the real booth, its camera, its lamp, its gallery.

A driver presses the buttons the way guests do: a group now and then while
everybody eats, one after the other when it gets crowded, with retries, with
pictures thrown away, and with every released template. For three quarters of
an hour there is no network, later the storage of the event is full for a
while, and after both everything that waited has to arrive, the oldest first.

The test keeps to itself. It runs on a copy of the configuration, with its own
journal and messages in captures/long-test/<start>, and with its own folder on
the stick, where the pictures are. Nothing is printed. Only the gallery is the
real one: the pictures go to the event that is set.

On the booth it is booked for one start, eight hours or as long as it says:

    echo "stress-test" > .run-once
    echo "stress-test --minutes 10" > .run-once

Then restart the booth. Afterwards it is the ordinary booth again, and so it is
when somebody pulls the plug. After a crash the test goes on where it was, and
the report names it. The settings open as always, and as long as they are open
the driver waits. How it went, also while it runs:

    nice python3 tools/stress_test.py --report
"""
from __future__ import annotations

import argparse
import faulthandler
import json
import logging
import mmap
import os
import random
import signal
import sqlite3
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TESTS = ROOT / "captures" / "long-test"
#: For files that must not touch the card. Only Linux has it.
IN_MEMORY = "/dev/shm" if Path("/dev/shm").is_dir() else None

#: The way into the gallery: open, no network, or no room left in the event.
OPEN, AWAY, FULL = "open", "network", "storage"

#: The evening: minutes, what goes on, seconds between two groups, the way
#: into the gallery.
EVENING = [
    (30, "Ankommen", (30, 120), OPEN),
    (75, "Essen", (240, 600), OPEN),
    (90, "Party", (10, 90), OPEN),
    (45, "Party ohne Netz", (10, 90), AWAY),
    (20, "Party", (10, 90), OPEN),
    (25, "Party, Event voll", (10, 90), FULL),
    (15, "Party", (10, 90), OPEN),
    (20, "Andrang", (0.3, 1.5), OPEN),
    (160, "Ausklang", (120, 480), OPEN),
]
WHOLE = sum(phase[0] for phase in EVENING)

#: Nobody can do anything in these, so none of them may last.
BUSY = ("countdown", "capturing", "composing")
STUCK_S = 40.0
#: How long the last pictures may take to reach the gallery after the end.
LAST_UPLOADS_S = 20 * 60.0


def meminfo() -> dict[str, int]:
    """What the kernel says about the memory, in MB."""
    try:
        lines = Path("/proc/meminfo").read_text(encoding="ascii").splitlines()
    except OSError:
        return {}
    return {name: int(rest.split()[0]) // 1024
            for name, rest in (line.split(":", 1) for line in lines)}


def rss_mb() -> float:
    try:
        lines = Path("/proc/self/status").read_text(encoding="utf-8").splitlines()
    except OSError:
        import resource  # noqa: PLC0415 - only where there is no /proc
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1048576, 1)
    return next((round(int(line.split()[1]) / 1024, 1)
                 for line in lines if line.startswith("VmRSS:")), 0.0)


def throttled() -> str:
    """The Pi's own word on whether it was short of power or too hot."""
    try:
        return subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True,
                              timeout=3, check=False).stdout.strip().split("=")[-1]
    except (OSError, subprocess.TimeoutExpired):
        return "?"


def waited() -> tuple[float, float, int]:
    """What held up the calling thread since the start of the program.

    Milliseconds at work, milliseconds in the queue for a processor, and how
    often a page of memory had to be fetched back first. What is left of a
    hang after that is waiting for the card or for another thread.
    """
    try:
        import resource  # noqa: PLC0415 - RUSAGE_THREAD is Linux only
        at_work, queued, _ = Path("/proc/thread-self/schedstat").read_text("ascii").split()
        return (int(at_work) / 1e6, int(queued) / 1e6,
                resource.getrusage(resource.RUSAGE_THREAD).ru_majflt)
    except (OSError, ValueError, AttributeError):
        return 0.0, 0.0, 0


def brought_in() -> tuple[int, int]:
    """What the whole box has fetched into its memory since it was switched on.

    Megabytes read from the cards, and megabytes unpacked from the swap, which
    here lies compressed in the memory itself and is much faster.
    """
    found = {"pgpgin": 0, "pswpin": 0}
    try:
        with open("/proc/vmstat", encoding="ascii") as fh:
            for line in fh:
                name, _, value = line.partition(" ")
                if name in found:
                    found[name] = int(value)
    except (OSError, ValueError):
        pass
    unpacked = found["pswpin"] * 4 // 1024
    return found["pgpgin"] // 1024 - unpacked, unpacked


def stop_sensor() -> None:
    """Let no more frames come out of the camera, the way it once happened by itself.

    The sensor is told to rest for twenty seconds between two frames. After four
    of them libcamera gives it up, "Camera frontend has timed out", and that is
    what the booth has to get over. libcamera writes its own value with every
    frame, so this has to say it again and again until the sensor has heard it.
    """
    for name in Path("/sys/class/video4linux").glob("v4l-subdev*/name"):
        if name.read_text(encoding="ascii").startswith("imx"):
            say = ["v4l2-ctl", "-d", f"/dev/{name.parent.name}", "-c", "vertical_blanking=760000"]
            for _ in range(60):
                subprocess.run(say, capture_output=True, check=False)


class Record:
    """One line for everything that happened."""

    def __init__(self, folder: Path) -> None:
        self.path = folder / "log.jsonl"

    def write(self, event: str, look=dict, **more) -> None:
        """`look` finds out what takes a moment to find out.

        None of it on the interface's thread, or the test finds hangs of its
        own making.
        """
        from booth.later import later  # noqa: PLC0415

        at = round(time.time(), 1)
        later(lambda: self._append(json.dumps({"at": at, "event": event, **more, **look()},
                                              ensure_ascii=False)))

    def _append(self, line: str) -> None:
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        print(line, flush=True)


class Driver:
    """The guests. Looks at the screen ten times a second and presses what is there."""

    #: How many groups cannot keep their hands still, and how often somebody
    #: walks through the settings between two groups.
    RESTLESS, HOSTS = 0.45, 0.22
    #: A press this late is one the guests notice.
    HANG_S = 0.5
    #: With --dusk the lamp plays the daylight: from this part of the test on
    #: it shines so much brighter than the booth asks for. Soon that is gone.
    #: The booth has to notice, and a host has to get from there to a new
    #: calibration.
    DAYLIGHT = ((0.0, 0.65), (0.1, 0.0))
    #: With --cut no more pictures come out of the camera at these parts of the
    #: test, as it happened once by itself: first while nobody is there, then
    #: while a group is waiting for its photograph.
    CUTS = ((0.25, "idle"), (0.55, "countdown"))
    #: After so many looks without a new frame the camera counts as gone.
    DARK = 25

    def __init__(self, app, window, backend, record: Record, folder: Path,
                 minutes: float, already: float = 0.0, dusk: bool = False,
                 cut: bool = False) -> None:
        from PySide6.QtCore import QTimer  # noqa: PLC0415

        from tools.stress_fingers import Errors, Fidget, Finger, tame  # noqa: PLC0415

        self.app, self.g, self.b, self.window = app, window.guest, backend, window
        self.record, self.folder = record, folder
        self.finger = Finger(window.stage)
        self.errors = Errors(record, self.finger, folder)
        tame(window, backend, record)
        self.fidget = Fidget(window, backend, record, self.finger, folder)
        self.fidget.measured = (folder / "measured.json").exists()
        #: A short test is the same evening with everything closer together.
        self.minutes, self.squeeze = minutes, minutes / WHOLE
        self.begun = time.monotonic() - already * 60
        self.phase = -1
        self.phase_ends = 0.0
        self.way = OPEN
        self.series = 0
        self.series_start = 0.0
        self.running = False
        self.result = ""
        #: START was pressed at this moment, and nothing has come of it so far.
        self.asked = 0.0
        self.redos = 0
        self.wait_until = 0.0
        self.last_state: str | None = None
        self.since = time.monotonic()
        self.over_since = 0.0
        #: Pictures still to be uploaded, counted once the last group is gone.
        self.waiting: int | None = None
        self.driver_errors = 0
        self.turn: list[str] = []
        self.seen: set[str] = set()
        self.template = ""
        #: Whether this group fidgets, how many presses are left of it, and when.
        self.restless = False
        self.fidgets = 0
        self.fidget_at = 0.0
        self.shots: list[dict] = []
        self.captures: list[tuple[float, float]] = []

        original = backend.camera.capture_still

        def timed_capture():
            start = time.monotonic()
            try:
                info = original()
                self.shots.append(info)
                return info
            finally:
                self.captures.append((start, time.monotonic()))

        backend.camera.capture_still = timed_capture
        self.dusk, self.daylight, self.said, self.said_at = dusk, 0.0, "", 0.0
        self.cuts = [each for each in self.CUTS if cut and each[0] > already / minutes]
        #: The newest frame of the camera, when it came, and how many looks ago.
        self.frame, self.frame_at, self.dark = -1, 0.0, 0
        shine = backend.light.set
        backend.light.set = lambda duty: shine(min(1.0, duty + self.daylight))
        send = backend.eventpics.upload

        ask = backend.eventpics._anfrage

        def upload(*args, **more):
            from booth.eventpics import EventPicsError  # noqa: PLC0415
            if self.way == AWAY:
                raise EventPicsError("Keine Verbindung (gehört zum Test)")
            return send(*args, **more)

        def answer(url, **more):
            from booth.eventpics import EventPicsError, StorageFull  # noqa: PLC0415
            if self.way == FULL and url.endswith("/getuploadurl"):
                error = EventPicsError("HTTP 403 (gehört zum Test)")
                error.status = 403
                error.answer = {"code": StorageFull.CODE, "freeBytes": 1_200_000}
                raise error
            return ask(url, **more)

        backend.eventpics.upload, backend.eventpics._anfrage = upload, answer

        # How long the interface goes without a turn. picamera2 needs that
        # tick to release its frames: if it stalls, so does the shot.
        self.lag_last = time.monotonic()
        self.lags: list[tuple[float, float]] = []
        self.waited, self.brought_in, self.asked_at = waited(), brought_in(), 0.0
        self.over = threading.Event()
        threading.Thread(target=self._watch, name="hangs", daemon=True).start()
        #: The time of the last turn, for whoever watches from outside.
        self.pulse = tempfile.TemporaryFile(dir=IN_MEMORY)
        self.pulse.truncate(8)
        self.beat = mmap.mmap(self.pulse.fileno(), 8)
        if Path("/proc/self/task").is_dir():
            threading.Thread(target=self._outside, name="outside", daemon=True).start()
        self.lag_timer = QTimer()
        self.lag_timer.timeout.connect(self._lag)
        self.lag_timer.start(20)
        self.timer = QTimer()
        self.timer.timeout.connect(self.step)
        self.timer.start(100)

    # -- measuring ---------------------------------------------------------------------
    def _lag(self) -> None:
        from booth.later import later  # noqa: PLC0415

        now = time.monotonic()
        struct.pack_into("d", self.beat, 0, now)
        late = now - self.lag_last
        if late > 0.12:
            self.lags = [*self.lags[-400:], (self.lag_last, now)]
        if late > self.HANG_S:
            says = f"^^^ {time.strftime('%H:%M:%S')} {late:.1f} s, {self.g.state}\n\n"
            later(lambda: self._note(says))
            at_work, queued, fetched = (b - a for a, b in zip(self.waited, waited()))
            read, unpacked = (b - a for a, b in zip(self.brought_in, brought_in()))
            self.record.write("hang", ms=round(late * 1000), state=self.g.state,
                              at_work=round(at_work), queued=round(queued), fetched=fetched,
                              read_mb=read, unpacked_mb=unpacked,
                              host=self.fidget.doing and (self.fidget.s.page or "start"),
                              before=list(self.finger.trail)[-3:])
        if now - self.asked_at > 0.1:
            self.asked_at, self.brought_in = now, brought_in()
        self.lag_last, self.waited = now, waited()

    def _watch(self) -> None:
        """Writes down where every thread stands while the interface does not answer.

        faulthandler has dump_traceback_later() for this. But that reads the
        stacks while everybody goes on working, and after an hour it took the
        whole booth down with it. Asked from a Python thread, nobody else is
        at work in Python.
        """
        from booth.later import later  # noqa: PLC0415

        written, named = 0.0, {threading.main_thread()}
        # Not straight onto the card: that may be what everybody is waiting for.
        with tempfile.TemporaryFile(dir=IN_MEMORY, buffering=0) as page:
            while not self.over.wait(0.1):
                now = time.monotonic()
                for new in set(threading.enumerate()) - named:
                    named.add(new)
                    self._introduce(new)
                if min(now - self.lag_last, now - written) < self.HANG_S - 0.1:
                    continue
                written = now
                page.seek(0)
                page.truncate()
                faulthandler.dump_traceback(page)
                page.seek(0)
                stacks = page.read().decode("utf-8", "replace")
                later(lambda stacks=stacks: self._note(stacks + "\n"))

    @staticmethod
    def _introduce(thread: threading.Thread) -> None:
        """Tell the kernel what Python calls a thread, for the watcher outside."""
        try:
            Path(f"/proc/self/task/{thread.native_id}/comm").write_text(thread.name[:15], "utf-8")
        except OSError:
            pass            # it has just ended, or this is not Linux

    def _outside(self) -> None:
        """Take down what the watcher in tools/stress_watch.py says about each hang."""
        with subprocess.Popen([sys.executable, "-SE", str(ROOT / "tools" / "stress_watch.py"),
                               str(self.pulse.fileno())], pass_fds=[self.pulse.fileno()],
                              stdout=subprocess.PIPE, text=True) as watcher:
            for line in watcher.stdout or ():
                self.record.write("stood", **json.loads(line))

    def _note(self, text: str) -> None:
        with (self.folder / "hangs.txt").open("a", encoding="utf-8") as fh:
            fh.write(text)

    def stall_ms(self, start: float, end: float) -> int:
        """The longest stall of the interface that falls into this time."""
        return round(1000 * max((b - a for a, b in self.lags if b >= start and a <= end),
                                default=0.0))

    # -- the evening -------------------------------------------------------------------
    def _waiting(self) -> int:
        """How many pictures are still to be uploaded."""
        return self.b.journal.stats("eventpics")["pending"] if self.b.eventpics.enabled() else 0

    def _next_phase(self, now: float) -> None:
        from booth.later import later  # noqa: PLC0415

        way = self.way
        while now >= self.phase_ends and self.phase < len(EVENING):
            self.phase += 1
            if self.phase < len(EVENING):
                minutes = sum(each[0] for each in EVENING[:self.phase + 1])
                self.phase_ends = self.begun + minutes * 60 * self.squeeze
                way = EVENING[self.phase][3]
        if self.phase >= len(EVENING):
            return
        self.record.write("phase", name=EVENING[self.phase][1],
                          minutes=round((self.phase_ends - now) / 60, 1))
        if way != self.way:
            before, self.way = self.way, way
            self.record.write(before if way == OPEN else way,
                              lambda: {"waiting": self._waiting()}, open=way == OPEN)
            if before == AWAY:
                # What the booth does itself as soon as it sees the network.
                # Room in the event it only finds by trying again.
                later(lambda: self.b.journal.wake("eventpics"))

    @property
    def rush(self) -> bool:
        return EVENING[min(self.phase, len(EVENING) - 1)][1] == "Andrang"

    def _pause(self, calm: tuple[float, float], rush: tuple[float, float]) -> None:
        """Between two taps of the same group."""
        self.wait_until = time.monotonic() + random.uniform(*(rush if self.rush else calm))

    def _pick_template(self) -> None:
        """Every released template in turn, each round in another order."""
        released = [lay["id"] for lay in self.b.session.available_layouts()]
        self.turn = [each for each in self.turn if each in released] \
            or random.sample(released, len(released))
        choice = self.turn.pop()
        tile = next((t for t in self.g.format_btns
                     if t.isVisible() and t.layout_id == choice), None)
        if tile is not None and self.finger.lies_on_top(tile):
            self.finger.tap(*self.finger.middle(tile))
        else:
            self.g._pick_format(choice)         # further along in the row

    def _press(self, widget) -> None:
        """A finger on the middle of a button, and a note if something lies over it."""
        from tools.stress_fingers import describe, picture  # noqa: PLC0415

        if not widget.isVisible():
            return
        if self.finger.lies_on_top(widget):
            self.finger.tap(*self.finger.middle(widget))
            return
        over = self.finger.stage.childAt(*(round(v) for v in self.finger.middle(widget)))
        self.record.write("covered", what=describe(widget), by=describe(over),
                          state=self.g.state)
        picture(self.folder, f"covered-{time.strftime('%H%M%S')}")
        widget.click()

    # -- one look at the screen --------------------------------------------------------
    def step(self) -> None:
        try:
            self._step()
        except Exception:  # noqa: BLE001 - goes into the record, the evening goes on
            self.driver_errors += 1
            self.record.write("driver-error", trace=traceback.format_exc()[-800:])
            self.wait_until = time.monotonic() + 5

    def _step(self) -> None:
        now, state = time.monotonic(), self.g.state
        if state != self.last_state:
            previous, self.last_state, self.since = self.last_state, state, now
            if state == "failed":
                self.record.write("failed", error=self.g.view.get("error"), series=self.series)
            if not self.fidget.doing:
                self._follow(state, previous, now)
        if state in BUSY and now - self.since > STUCK_S:
            from tools.stress_fingers import picture  # noqa: PLC0415
            self.record.write("stuck", state=state, seconds=round(now - self.since))
            picture(self.folder, f"stuck-{self.series}")
            self.since = now
        if now >= self.phase_ends and self.phase < len(EVENING):
            self._next_phase(now)
        self._light(now)
        self._cut(now, state)
        if self.fidget.doing:
            if not self.fidget.visit():
                self.wait_until = time.monotonic() + 1.5
                self.last_state = None      # a series that began meanwhile counts too
            return
        if self.finger.busy:
            return
        if not self.b.guests_allowed.is_set():
            # A restless guest at the PIN goes back by itself. Whoever is
            # inside the settings now is a real person, and has the booth.
            if self.window.pin.isVisible() and self.fidget.at_pin and now >= self.fidget_at:
                self.fidget_at = now + random.uniform(0.2, 0.8)
                self.fidget.guest()
            return
        if self.restless and self.fidgets > 0:
            if now >= self.fidget_at:
                self.fidgets -= 1
                self.fidget_at = now + random.uniform(0.15, 1.2)
                # Whatever comes next has to see first what this press did.
                self.wait_until = max(self.wait_until, now + 1)
                self.fidget.guest()
            return
        if now >= self.wait_until:
            self._press_on(state, now)

    def _light(self, now: float) -> None:
        """Take the daylight away and give it back, and write down what the booth says."""
        if self.dusk and self.g.state == "idle" and not self.fidget.doing:
            part = (now - self.begun) / 60 / self.minutes
            light = [much for since, much in self.DAYLIGHT if part >= since][-1]
            if light != self.daylight:
                self.daylight = light
                self.record.write("light", more=light)
                self.b.set_idle_light(self.b.idle_light())
        said = "" if self.g.notice.isHidden() else self.g.notice.what
        if said != self.said and self.g.state == "idle" and self.b.guests_allowed.is_set():
            self.said, self.said_at = said, now
            self.record.write("notice", says=said, drift=self.b.drift.state())

    def _cut(self, now: float, state: str) -> None:
        """Take the camera away from the booth, and see how long it takes to get it back.

        Its frames alone say whether it is gone. So one that stops by itself
        is in the report as well.
        """
        frames = self.b.camera.frames
        if frames is None or not self.b.camera.running:
            return                      # a stand-in has none to lose
        if frames != self.frame:
            if self.dark >= self.DARK:
                self.record.write("pictures-back", seconds=round(now - self.frame_at, 1),
                                  state=state)
            self.frame, self.frame_at, self.dark = frames, now, 0
        else:
            self.dark += 1
            if self.dark == self.DARK:
                self.record.write("cut", state=state)
        if self.cuts and state == self.cuts[0][1] and not self.fidget.doing \
                and (now - self.begun) / 60 / self.minutes >= self.cuts[0][0]:
            self.cuts.pop(0)
            threading.Thread(target=stop_sensor, name="cut", daemon=True).start()

    def _follow(self, state: str, previous: str | None, now: float) -> None:
        """Keep the books: where a series begins, and what became of it."""
        if state == "countdown" and previous not in ("await", "capturing", "countdown"):
            if self.running:
                self._end_series()
            self.running, self.result = True, "aborted"
            self.series += 1
            self.series_start, self.redos, self.shots, self.captures = now, 0, [], []
            chosen = self.b.session.choice_for(self.b.session.chosen_layout)
            self.template = chosen.scene or f"{chosen.design}/{chosen.layout}" if chosen else "?"
        elif previous == "review" and state in ("done", "idle"):
            self.result = "kept" if state == "done" else "discarded"
        elif state == "failed":
            self.result = "failed"
        if state == "idle" and self.running:
            self._end_series()
        self.asked = 0.0
        self.fidgets = random.randint(0, 6) if self.restless else 0

    def _press_on(self, state: str, now: float) -> None:
        """What the group does next, when it does what it is supposed to."""
        g = self.g
        if state == "idle":
            if self.fidget.put_away():
                self.wait_until = now + 0.4
            elif self.asked:
                if now - self.asked < 2:
                    return
                # The booth says why on the screen: no stick, for example.
                self.asked = 0.0
                self.record.write("no-start", why=g.toast.text)
                self.wait_until = now + 20 * min(1.0, 4 * self.squeeze)
            elif self.phase >= len(EVENING):
                self._finish(now)
            elif not self.fidget.measured:
                self._measure_first(now)
            elif g.camera_lost():
                return
            elif self.said and now - self.said_at > 180 * min(1.0, 4 * self.squeeze):
                self.said_at = now              # the guests have seen it for a while
                self.fidget.go_in("notice")
            elif self.template and not self.rush and random.random() < self.HOSTS:
                self.template = ""              # one visit, then a group again
                self.fidget.go_in(random.choice(("wander", "wander", "wander", "code")))
            else:
                self._pick_template()
                self.asked = now + 0.3
                self.wait_until = now + 0.5
                self._press_start()
        elif state == "await":
            if g.redo_btn.isVisible() and self.redos < 2 and random.random() < 0.12:
                self.redos += 1
                self._press(g.redo_btn)
            else:
                self._press(g.start_btn)
            self._pause((1.5, 5), (0.2, 1))
        elif state == "review":
            if self.template not in self.seen:
                from tools.stress_fingers import picture  # noqa: PLC0415
                self.seen.add(self.template)
                picture(self.folder, f"review-{self.template.replace('/', '-')}")
                self.wait_until = now + 1.5
                return
            self._press(g.keep_btn if random.random() > 0.15 else g.discard_btn)
            self._pause((2, 6), (0.3, 1))
        elif state == "done":
            self._press(g.done_btn)
            self.wait_until = now + 0.5
        elif state == "failed":
            self._press(g.back_btn)
            self.wait_until = now + 0.5

    def _press_start(self) -> None:
        """START, once the tap on the template has gone through."""
        from PySide6.QtCore import QTimer  # noqa: PLC0415
        QTimer.singleShot(250, lambda: self.g.state == "idle" and self._press(self.g.start_btn))

    def _measure_first(self, now: float) -> None:
        """Before the guests come somebody measures, as the guide says."""
        lamp = self.b.light
        if getattr(lamp, "monitored", False) and not lamp.connected \
                and now - self.begun < 90:
            self.wait_until = now + 1           # it is still being connected
            return
        self.fidget.go_in("measure")
        self.fidget.measured = True             # tried once, whatever came of it

    def _end_series(self) -> None:
        now = time.monotonic()
        self.running = False
        self.record.write(
            "series", lambda: condition(self.b), n=self.series,
            phase=EVENING[min(self.phase, len(EVENING) - 1)][1],
            template=self.template, result=self.result, restless=self.restless,
            seconds=round(now - self.series_start, 1), redos=self.redos,
            shots=[{key: info.get(key) for key in ("file", "duration_ms", "save_ms", "look")}
                   for info in self.shots],
            stalls_ms=[self.stall_ms(a, b) for a, b in self.captures],
            lamp=self.b.light.note, lux=(self.g.status.get("light") or {}).get("lux"),
            drift=self.b.drift.state(), widgets=len(self.app.allWidgets()))
        low, high = EVENING[min(self.phase, len(EVENING) - 1)][2]
        self.wait_until = now + random.uniform(low, high) * min(1.0, self.squeeze)
        self.restless = random.random() < self.RESTLESS
        # The next group plays with the start screen first.
        self.fidgets = random.randint(3, 14) if self.restless else 0
        self.fidget_at = self.wait_until - random.uniform(0, 8)

    def _finish(self, now: float) -> None:
        """The last group is gone. Wait for the uploads, then hand the booth back."""
        from booth.later import later  # noqa: PLC0415

        self.over_since = self.over_since or now
        # None until it has been counted for the first time.
        if self.waiting != 0 and now - self.over_since < LAST_UPLOADS_S:
            later(lambda: setattr(self, "waiting", self._waiting()))
            self.wait_until = now + 2
            return
        self.timer.stop()
        self.write_presses()
        self.record.write("finished", series=self.series, driver_errors=self.driver_errors,
                          waiting=self.waiting, rss_mb=rss_mb())
        self.app.exit(0)

    def write_presses(self) -> None:
        self.record.write("presses", count=self.finger.count, visits=self.fidget.visits,
                          things=len(self.finger.kinds),
                          kinds=dict(self.finger.kinds.most_common(200)),
                          trouble=dict(self.errors.seen.most_common(40)))


def open_files() -> Counter:
    """What this program has open, by kind."""
    found: Counter = Counter()
    try:
        for each in os.listdir("/proc/self/fd"):
            try:
                name = os.readlink(f"/proc/self/fd/{each}")
            except OSError:
                continue
            found["".join(c for c in Path(name).name if not c.isdigit())[:24]] += 1
    except OSError:
        pass
    return found


def memory_kinds() -> dict[str, int]:
    """What the memory of this program consists of, in megabytes."""
    found = {}
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition(":")
            if name in ("RssAnon", "RssFile", "RssShmem", "VmSwap"):
                found[name] = int(value.split()[0]) // 1024
        import ctypes  # noqa: PLC0415

        class Info(ctypes.Structure):
            _fields_ = [(n, ctypes.c_size_t) for n in (
                "arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks", "fsmblks",
                "uordblks", "fordblks", "keepcost")]

        ask = ctypes.CDLL("libc.so.6").mallinfo2
        ask.restype = Info
        info = ask()
        found.update(heap=info.arena >> 20, large=info.hblkhd >> 20, used=info.uordblks >> 20,
                     idle=info.fordblks >> 20)
    except (OSError, AttributeError, ValueError):
        pass
    return found


def condition(backend) -> dict[str, object]:
    """How the box is doing: memory, heat, power, and how far the pictures are."""
    memory, handles, system = meminfo(), open_files(), backend.sysmon
    far = {name: [each["done"], each["pending"], each["failed"]] for name, each in (
        ("gallery", backend.journal.stats("eventpics")), ("stick", backend.journal.stats("usb")))}
    return dict(
        far, rss_mb=rss_mb(), free_mb=memory.get("MemAvailable"),
        swap_mb=memory.get("SwapTotal", 0) - memory.get("SwapFree", 0),
        cma_mb=memory.get("CmaFree"), temp=system.temperature(), cpu=system.cpu_percent(),
        throttled=throttled(), threads=threading.active_count(), files=sum(handles.values()),
        kinds_of_files=dict(handles.most_common(6)), memory=memory_kinds())


# -- running it ----------------------------------------------------------------------------
#: So many starts a test gets, and then it is the ordinary booth again.
STARTS = 6


def entries(folder: Path) -> list[dict]:
    """What the record says so far. A crash can leave half a line behind."""
    found = []
    path = folder / "log.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else ():
        try:
            found.append(json.loads(line))
        except ValueError:
            continue
    return found


def boot_id() -> str:
    """A different one each time the box is switched on."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    except OSError:
        return ""


def last_words(crash: Path) -> str:
    """Where the program stood when it crashed, if it was able to say so."""
    try:
        said = crash.read_text(encoding="utf-8", errors="replace")
    except OSError:
        said = ""
    what = said.partition("Fatal Python error: ")[2].partition("\n")[0]
    where = said.partition("Current thread")[2].partition("  File ")[2].partition("\n")[0]
    return ", ".join(filter(None, (what, where))) or "ohne ein Wort"


def own_config(source: Path, folder: Path) -> Path:
    """The booth's settings, with everything the test writes kept apart."""
    data = json.loads(source.read_text(encoding="utf-8"))
    drawn = ROOT / data.get("app", {}).get("capture_dir", "captures")
    data.setdefault("app", {})["capture_dir"] = str(folder / "pictures")
    data.setdefault("booth", {})["printing_enabled"] = False
    data.setdefault("usb", {})["folder"] = "Langer Test"
    if (folder / "measured.json").exists():
        # The second half of a test that was interrupted.
        data.setdefault("camera", {}).update(json.loads(
            (folder / "measured.json").read_text(encoding="utf-8")))
    path = folder / "config.json"
    path.touch(mode=0o600)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    # The sheets a booth in use has long since drawn come along. Drawing them
    # all again takes a minute and most of the memory, and no booth does that
    # while guests are standing in front of it.
    there = folder / "pictures" / "layouts"
    there.mkdir(parents=True, exist_ok=True)
    for each in (drawn / "layouts").glob("*"):
        if each.is_file() and not (there / each.name).exists():
            os.link(each, there / each.name)
    return path


def notice(stage, minutes: float):
    """Says on every screen that nobody has to wonder about a booth pressing its own buttons."""
    from PySide6.QtCore import Qt  # noqa: PLC0415
    from PySide6.QtWidgets import QLabel  # noqa: PLC0415

    from booth.ui import theme  # noqa: PLC0415

    ends = time.strftime("%H:%M", time.localtime(time.time() + minutes * 60))
    says = QLabel(f"Langer Test\nbis {ends} Uhr", stage)
    says.setStyleSheet(f"background: {theme.WARN.name()}; color: {theme.on(theme.WARN).name()}; "
                       "font-size: 20px; font-weight: 600; padding: 6px 18px; border-radius: 8px;")
    says.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    says.adjustSize()
    # In the free margin beside the live picture, on top of nothing.
    says.move(28, theme.STAGE_H - says.height() - 60)
    return says


def run(minutes: float, source: Path, into: str = "", dusk: bool = False,
        cut: bool = False) -> int:
    before = entries(TESTS / into) if into else []
    starts = [i for i, each in enumerate(before) if each["event"] == "start"]
    if starts and (len(starts) >= STARTS or before[starts[-1]].get("boot") != boot_id()):
        # It crashes again and again, or the box was switched off in between.
        # Whoever does that wants the booth back and not a test.
        (TESTS / into / "config.json").unlink(missing_ok=True)
        return 0

    from PySide6.QtCore import Qt, QTimer  # noqa: PLC0415
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    from booth.backend import build_backend  # noqa: PLC0415
    from booth.health import health  # noqa: PLC0415
    from booth.later import wait_for_writes  # noqa: PLC0415
    from booth.ui import theme  # noqa: PLC0415
    from booth.ui.app import _shutdown, _stage_factor, heartbeat, leave  # noqa: PLC0415
    from booth.ui.window import RESTART_CODE, MainWindow  # noqa: PLC0415

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    app = QApplication(sys.argv[:1])
    theme.load_fonts()
    if "QT_SCALE_FACTOR" not in os.environ:
        factor = _stage_factor(app)
        if abs(factor - 1.0) > 0.005:
            # Qt takes the factor only before it starts, so start once more.
            os.environ["QT_SCALE_FACTOR"] = f"{factor:.4f}"
            os.execv(sys.executable, [sys.executable, *sys.argv])
    heartbeat()
    app.setOverrideCursor(Qt.CursorShape.BlankCursor)

    folder = TESTS / (into or time.strftime("%Y%m%d-%H%M%S"))
    (folder / "pictures").mkdir(parents=True, exist_ok=True)
    record = Record(folder)
    already = 0.0
    if before:
        already = (time.time() - before[0]["at"]) / 60
        with record.path.open("a", encoding="utf-8") as fh:
            fh.write("\n")              # in case the last line was cut off
        if not any(each["event"] == "restarted" for each in before[starts[-1]:]):
            record.write("crashed", text=last_words(folder / f"crash-{len(starts)}.txt"))
    # A crash inside Qt or the camera leaves no Python error, only this.
    crash = (folder / f"crash-{len(starts) + 1}.txt").open("w", encoding="utf-8")
    faulthandler.enable(crash)
    for old in TESTS.glob("*/config.json"):
        old.unlink()                    # with PIN and key, from a test that was cut short
    backend = build_backend(own_config(source, folder), data_dir=folder)
    theme.apply(backend.config)
    window = MainWindow(backend)
    says = notice(window.stage, minutes - already)
    window.showFullScreen()

    for each in (signal.SIGINT, signal.SIGTERM):
        signal.signal(each, lambda *_: app.exit(0))     # as in booth/ui/app.py
    alive = QTimer()
    alive.timeout.connect(heartbeat)
    alive.start(5000)
    # The same watch the booth itself runs: if the interface stops answering,
    # the stacks of every thread land in the log.
    beat = QTimer()
    beat.timeout.connect(health.beat)
    beat.timeout.connect(says.raise_)
    beat.start(250)
    health.start()
    record.write("start", minutes=minutes, boot=boot_id(), rss_mb=rss_mb(),
                 throttled=throttled())
    again = ROOT / ".run-once"
    if "INVOCATION_ID" in os.environ:
        # As a service it is started again after a crash, and then goes on.
        again.write_text(f"stress-test --minutes {minutes:g} --into {folder.name}"
                         + " --dusk" * dusk + " --cut" * cut + "\n", encoding="utf-8")
    drivers: list[Driver] = []      # held here, or Python would take it down
    QTimer.singleShot(int(8000 * min(1.0, 4 * minutes / WHOLE)) + 2000, lambda: drivers.append(
        Driver(app, window, backend, record, folder, minutes, already, dusk, cut)))
    code = app.exec()
    for driver in drivers:
        driver.over.set()
        if code:
            driver.write_presses()
    if code == RESTART_CODE:
        # The booth healed itself, as it would on any other evening. The test
        # goes on where it was.
        record.write("restarted", why=(backend.events.last() or {}).get("text"))
    else:
        again.unlink(missing_ok=True)
    _shutdown(backend)
    # It holds the PIN and the key, and nobody needs it any more.
    wait_for_writes()
    (folder / "config.json").unlink(missing_ok=True)
    leave(code)


# -- what came out -------------------------------------------------------------------------
def brightness(path: Path) -> tuple[float, float] | None:
    """How bright a picture is, 0 to 255, and how much of it is blown out."""
    from PIL import Image  # noqa: PLC0415

    try:
        with Image.open(path) as im:
            im.draft("L", (486, 324))
            counts = im.convert("L").histogram()
    except OSError:
        return None
    total = sum(counts)
    return sum(i * n for i, n in enumerate(counts)) / total, sum(counts[250:]) / total


def dark_ones(means: list[float]) -> list[int]:
    """The pictures darker than the ones before and the ones after.

    Darker than one of the two is what happens when the light changes. The
    others lie within a tenth of each other, and one without the lamp had
    three fifths of their brightness.
    """
    found = []
    for i, mean in enumerate(means):
        sides = [side for side in (means[max(0, i - 4):i], means[i + 1:i + 5]) if side]
        if sides and mean < 0.8 * min(map(statistics.median_low, sides)):
            found.append(i)
    return found


def clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def closed(said: list[dict]) -> list[tuple[dict, dict]]:
    """From when to when nothing got through. A booth that restarts meanwhile says it twice."""
    spans, since = [], None
    for e in said:
        since = since or e
        if e["open"]:
            spans.append((since, e))
            since = None
    return spans


#: What the record calls a trouble, and what the report calls it.
TROUBLE = (("exception", "Fehler im Programm", "text"), ("error", "Fehlermeldung", "text"),
           ("qt", "Meldung der Oberfläche", "text"),
           ("failed", "Aufnahme fehlgeschlagen", "error"), ("stuck", "hing fest", "state"),
           ("no-start", "Start ging nicht", "why"), ("covered", "verdeckt", "what"),
           ("lost-in-settings", "in den Einstellungen verlaufen", "page"),
           ("no-way-out", "kam nicht aus den Einstellungen", "page"),
           ("crashed", "Absturz", "text"), ("restarted", "Neustart", "why"),
           ("driver-error", "Fehler im Test", "trace"))


def report(folder: Path) -> int:
    """How it went, as far as it has come. Returns 1 when something was wrong."""
    from booth.hardware.config import Config  # noqa: PLC0415
    from booth.ui.notice import WORDS  # noqa: PLC0415
    from booth.usb import UsbTarget  # noqa: PLC0415

    found = entries(folder)
    kinds: dict[str, list[dict]] = {}
    for entry in found:
        kinds.setdefault(entry["event"], []).append(entry)
    series, wrong = kinds.get("series", []), []
    begun, last = found[0]["at"], found[-1]["at"]
    print(f"Langer Test {folder.name}: von {clock(begun)} bis {clock(last)} Uhr, "
          f"{(last - begun) / 3600:.1f} Stunden"
          + ("" if "finished" in kinds else ", noch nicht zu Ende oder abgebrochen"))
    if not series:
        print("Noch keine Serie.")
        return 1
    results = Counter(e["result"] for e in series)
    shots = [shot for e in series for shot in e["shots"]]
    print(f"Serien: {len(series)} (behalten {results['kept']}, verworfen {results['discarded']}, "
          f"abgebrochen {results['aborted']}, fehlgeschlagen {results['failed']}), "
          f"Aufnahmen: {len(shots)}, wiederholt {sum(e['redos'] for e in series)}, "
          f"Vorlagen: {len({e['template'] for e in series})}")
    pressed = kinds.get("presses", [])
    visits = kinds.get("visit-over", [])
    print(f"Unruhige Gruppen: {sum(bool(e.get('restless')) for e in series)}, "
          f"Besuche in den Einstellungen: {len(visits)}"
          + (f", gedrückt: {sum(e['count'] for e in pressed)} Mal auf "
             f"{max(e['things'] for e in pressed)} verschiedene Dinge" if pressed else ""))
    for e in kinds.get("measured", []):
        print(f"Eingemessen um {clock(e['at'])}: {e['says']}")
    for kind, what, why in TROUBLE:
        for e in kinds.get(kind, []):
            says = str(e.get(why) or "").strip().splitlines() or [""]
            wrong.append(f"{clock(e['at'])} {what}: {says[-1][:200]}"
                         + (f" (von {e['by']})" if kind == "covered" else "")
                         + (f", {says[0][:120]}" if kind == "error" and len(says) > 1 else ""))
    wrong += [f"{clock(e['at'])} nach den Einstellungen: {', '.join(e['wrong'])}"
              for e in visits if e.get("wrong")]

    took = sorted(s["duration_ms"] for s in shots if s["duration_ms"])
    stalls = [ms for e in series for ms in e["stalls_ms"]]
    if took:
        print(f"Aufnahme: im Median {statistics.median(took):.0f} ms, höchstens {took[-1]} ms. "
              f"Die Anzeige stand dabei höchstens {max(stalls, default=0)} ms")
    hangs = kinds.get("hang", [])
    if hangs:
        worst = max(hangs, key=lambda e: e["ms"])
        print(f"Anzeige: {len(hangs)} Mal länger als eine halbe Sekunde gestanden, davon "
              f"{sum(e['ms'] > 1000 for e in hangs)} Mal länger als eine ganze, am längsten "
              f"{worst['ms'] / 1000:.1f} s um {clock(worst['at'])} "
              f"({worst.get('host') or worst.get('state')})")
        for e in sorted(hangs, key=lambda e: -e["ms"])[:8]:
            print(f"  {time.strftime('%H:%M:%S', time.localtime(e['at']))} {e['ms']} ms "
                  f"({e.get('host') or e.get('state')}): {e.get('at_work', 0)} ms gerechnet, "
                  f"{e.get('queued', 0)} ms angestanden, {e.get('fetched', 0)} Mal Speicher "
                  f"nachgeladen, {e.get('read_mb', 0)} MB von den Karten")
            for each in kinds.get("stood", []):
                if abs(each["at"] - e["at"]) < 2:
                    for who, what in each["who"].items():
                        print(f"      {who}: " + ", ".join(
                            f"{doing} {100 * n // each['looks']} %" for doing, n in what.items()))
    tenth = max(1, len(series) // 10)
    rss = [e["rss_mb"] for e in series]
    print(f"Speicher: am Anfang {statistics.median(rss[:tenth]):.0f} MB, am Ende "
          f"{statistics.median(rss[-tenth:]):.0f} MB, höchstens {max(rss):.0f} MB. "
          f"Frei mindestens {min(e['free_mb'] or 0 for e in series)} MB, "
          f"ausgelagert höchstens {max(e['swap_mb'] for e in series)} MB")
    if "widgets" in series[0]:
        print("Aufgehoben (Anfang, Ende): " + ", ".join(
            f"{name} {series[0][key]}, {series[-1][key]}" for key, name in
            (("widgets", "Bedienelemente"), ("threads", "Fäden"), ("files", "offene Dateien"))))
    temps = [e["temp"] for e in series if e["temp"]]
    print(f"Temperatur: höchstens {max(temps, default=0):.0f} °C, "
          f"Meldungen zum Strom: {', '.join(sorted({e['throttled'] for e in series}))}")
    for e in kinds.get("light", []):
        print(f"Gespieltes Tageslicht: ab {clock(e['at'])} "
              + (f"{round(100 * e['more'])} % mehr aus der Leuchte" if e["more"] else "weg"))
    for e in kinds.get("notice", []):
        print(f"Hinweis auf der Startseite: um {clock(e['at'])} "
              + (f"„{WORDS[e['says']].card}“, Licht {e['drift']['stops']} Blenden, "
                 f"Farbe {e['drift'].get('colour')}" if e["says"] else "wieder weg"))
    for e in kinds.get("cut", []):
        after = next((each for each in found if each["at"] >= e["at"]
                      and each["event"] in ("pictures-back", "start")), None)
        print(f"Kamera ausgefallen um {clock(e['at'])} ({e['state']}): "
              + ("sie kam nicht wieder" if after is None else
                 f"nach {after['seconds']} Sekunden kamen wieder Bilder" if "seconds" in after else
                 f"erst nach {after['at'] - e['at']:.0f} Sekunden und einem Neustart wieder da"))
    light = kinds.get("light", [])
    for before, e in zip(light, light[1:]):
        says = "dark" if e["more"] < before["more"] else "bright"
        if not any(each["says"] == says and each["at"] > e["at"]
                   for each in kinds.get("notice", [])):
            wrong.append(f"{clock(e['at'])} das Licht war anders, und die Box hat es nicht gemerkt")
    lamp = [f"{clock(e['at'])} {e['lamp']}" for e in series if e["lamp"]]
    print(f"Leuchte: {'immer verbunden' if not lamp else f'{len(lamp)} Mal gestört'}")
    wrong += lamp

    # Straight from the journal, so it is right while the test still runs.
    with sqlite3.connect(folder / "booth.db") as db:
        for sink, name in (("eventpics", "Galerie"), ("usb", "USB-Stick")):
            rows = db.execute("SELECT i.id, s.state, s.updated, s.last_error, i.path FROM items i "
                              "JOIN sink_state s ON s.item_id = i.id WHERE s.sink = ? "
                              "ORDER BY s.updated, i.id", (sink,)).fetchall()
            sent = [row[0] for row in rows if row[1] == "done"]
            print(f"{name}: {len(sent)} von {len(rows)} angekommen, "
                  + ("in der richtigen Reihenfolge" if sent == sorted(sent)
                     else "aber nicht in der richtigen Reihenfolge"))
            wrong += [f"{name}: {Path(row[4]).name} {row[1]}, {row[3]}"
                      for row in rows if row[1] == "failed"]
            if sink == "eventpics":
                if sent != sorted(sent):
                    wrong.append("Die Galerie bekam die Bilder nicht der Reihe nach")
                shut = [(name, *pair) for name, kind in (("Ohne Netz", AWAY), ("Event voll", FULL))
                        for pair in closed(kinds.get(kind, []))]
                for name, off, on in shut:
                    late = [row[2] for row in rows if row[1] == "done" and row[2] > on["at"]]
                    through = late[on["waiting"] - 1] - on["at"] if len(late) >= on["waiting"] > 0 \
                        else None
                    print(f"{name} von {clock(off['at'])} bis {clock(on['at'])} Uhr: "
                          f"{on['waiting']} Bilder haben gewartet"
                          + ("" if through is None else
                             f", {through:.0f} Sekunden danach waren alle oben"))

    # A shot the lamp missed is much darker than those around it. Compared with
    # its neighbours, because daylight comes and goes in such a long time. All
    # of them are on the stick, and the journal knows where.
    stick, pictures = UsbTarget(Config(ROOT / "config.json")), []
    with sqlite3.connect(folder / "booth.db") as db:
        db.row_factory = sqlite3.Row
        for row in db.execute("SELECT * FROM items WHERE kind = 'shot' ORDER BY id"):
            try:
                pictures.append(stick.find(row))
            except FileNotFoundError as exc:
                print(f"Die Helligkeit lässt sich nicht prüfen: {exc}")
                break
    lost = pictures.count(None)
    if lost:
        wrong.append(f"{lost} Aufnahmen sind nicht auf dem USB-Stick")
    pictures = [path for path in pictures if path]
    means = [(path, *seen) for path in pictures if (seen := brightness(path)) is not None]
    dark = [means[i][0].name for i in dark_ones([mean for _, mean, _ in means])]
    print(f"Helligkeit: {len(means)} Aufnahmen angesehen, {len(dark)} auffällig dunkel")
    wrong += [f"dunkel: {name}" for name in dark]
    quarters: dict[float, list[tuple[float, float]]] = {}
    for path, mean, blown in means:
        quarters.setdefault(path.stat().st_mtime // 900 * 900, []).append((mean, blown))
    for at, seen in sorted(quarters.items()):
        print(f"  ab {clock(at)}: im Mittel {statistics.median(m for m, _ in seen):.0f} von 255, "
              f"überstrahlt {100 * statistics.median(b for _, b in seen):.0f} %, "
              f"{len(seen)} Aufnahmen")
    unreadable = len(pictures) - len(means)
    if unreadable:
        wrong.append(f"{unreadable} Aufnahmen lassen sich nicht öffnen")

    print("\nAlles in Ordnung." if not wrong else "\nAufgefallen:")
    for line in wrong[:60]:
        print("  " + line)
    return 1 if wrong else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Ein ganzer Abend ohne Gäste")
    parser.add_argument("--minutes", type=float, default=float(WHOLE),
                        help="Dauer, sonst acht Stunden")
    parser.add_argument("--config", type=Path, default=ROOT / "config.json")
    parser.add_argument("--into", default="", help="setzt einen unterbrochenen Test fort")
    parser.add_argument("--dusk", action="store_true",
                        help="die Leuchte spielt Tageslicht, das zwischendurch verschwindet")
    parser.add_argument("--cut", action="store_true",
                        help="die Kamera setzt zwischendurch aus")
    parser.add_argument("--report", action="store_true",
                        help="zeigt, was beim letzten Test herauskam")
    args = parser.parse_args()
    if not args.report:
        return run(args.minutes, args.config, args.into, args.dusk, args.cut)
    tests = sorted(p.parent for p in TESTS.glob("*/log.jsonl"))
    if not tests:
        print("Es gab noch keinen langen Test.")
        return 1
    return report(tests[-1])


if __name__ == "__main__":
    sys.exit(main())
