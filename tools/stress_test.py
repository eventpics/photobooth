"""A whole party without guests: the real booth, its camera, its lamp, its gallery.

A driver presses the buttons the way guests do: a group now and then while
everybody eats, one after the other when it gets crowded, with retries, with
pictures thrown away, and with every released template. For three quarters of
an hour there is no network, and afterwards everything that waited has to
arrive, the oldest first.

The test keeps to itself. It runs on a copy of the configuration, with its own
pictures, journal and messages in captures/long-test/<start>, and with its own
folder on the stick. Nothing is printed. Only the gallery is the real one: the
pictures go to the event that is set.

On the booth it is booked for one start, eight hours or as long as it says:

    echo "stress-test" > .run-once
    echo "stress-test --minutes 10" > .run-once

Then restart the booth. Afterwards it is the ordinary booth again, and so it is
after a crash or when somebody pulls the plug. The settings open as always, and
as long as they are open the driver waits. How it went, also while it runs:

    nice python3 tools/stress_test.py --report
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import random
import signal
import sqlite3
import statistics
import subprocess
import sys
import time
import traceback
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TESTS = ROOT / "captures" / "long-test"

#: The evening: minutes, what goes on, seconds between two groups, network.
EVENING = [
    (30, "Ankommen", (30, 120), True),
    (75, "Essen", (240, 600), True),
    (90, "Party", (10, 90), True),
    (45, "Party ohne Netz", (10, 90), False),
    (60, "Party", (10, 90), True),
    (20, "Andrang", (0.3, 1.5), True),
    (160, "Ausklang", (120, 480), True),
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


class Record:
    """One line for everything that happened."""

    def __init__(self, folder: Path) -> None:
        self.path = folder / "log.jsonl"

    def write(self, event: str, **more) -> None:
        line = json.dumps({"at": round(time.time(), 1), "event": event, **more},
                          ensure_ascii=False)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        print(line, flush=True)


class Driver:
    """The guests. Looks at the screen five times a second and presses what is there."""

    def __init__(self, app, window, backend, record: Record, folder: Path,
                 minutes: float) -> None:
        from PySide6.QtCore import QTimer  # noqa: PLC0415

        self.app, self.g, self.b = app, window.guest, backend
        self.record, self.folder = record, folder
        #: A short test is the same evening with everything closer together.
        self.squeeze = minutes / WHOLE
        self.phase = -1
        self.phase_ends = time.monotonic()
        self.online = True
        self.series = 0
        self.series_start = 0.0
        #: START was pressed, and nothing has come of it so far.
        self.asked = False
        self.redos = 0
        self.wait_until = 0.0
        self.last_state: str | None = None
        self.since = time.monotonic()
        self.over_since = 0.0
        self.errors = 0
        self.turn: list[str] = []
        self.seen: set[str] = set()
        self.template = ""
        self.last_file = ""
        self.shots: list[dict] = []
        self.captures: list[tuple[float, float]] = []

        original = backend.camera.capture_still

        def timed_capture():
            start = time.monotonic()
            try:
                return original()
            finally:
                self.captures.append((start, time.monotonic()))

        backend.camera.capture_still = timed_capture
        send = backend.eventpics.upload

        def upload(*args, **more):
            from booth.eventpics import EventPicsError  # noqa: PLC0415
            if not self.online:
                raise EventPicsError("Keine Verbindung (gehört zum Test)")
            return send(*args, **more)

        backend.eventpics.upload = upload

        # How long the interface goes without a turn. picamera2 needs that
        # tick to release its frames: if it stalls, so does the shot.
        self.lag_last = time.monotonic()
        self.lags: list[tuple[float, float]] = []
        self.lag_timer = QTimer()
        self.lag_timer.timeout.connect(self._lag)
        self.lag_timer.start(20)
        self.timer = QTimer()
        self.timer.timeout.connect(self.step)
        self.timer.start(200)

    # -- measuring ---------------------------------------------------------------------
    def _lag(self) -> None:
        now = time.monotonic()
        if now - self.lag_last > 0.12:
            self.lags = [*self.lags[-400:], (self.lag_last, now)]
        self.lag_last = now

    def stall_ms(self, start: float, end: float) -> int:
        """The longest stall of the interface that falls into this time."""
        return round(1000 * max((b - a for a, b in self.lags if b >= start and a <= end),
                                default=0.0))

    def _note_shot(self) -> None:
        info = self.b.camera.last_capture or {}
        if info.get("file") and info["file"] != self.last_file:
            self.last_file = info["file"]
            self.shots.append({key: info.get(key) for key in
                               ("file", "duration_ms", "camera_ms", "save_ms")})

    def _picture_of_screen(self, name: str) -> None:
        try:
            subprocess.Popen(["grim", "-s", "0.5", str(self.folder / f"{name}.png")],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass        # no grim, no picture: the sheets themselves are there

    # -- the evening -------------------------------------------------------------------
    def _next_phase(self, now: float) -> None:
        self.phase += 1
        if self.phase >= len(EVENING):
            return
        minutes, name, _, online = EVENING[self.phase]
        self.phase_ends = now + minutes * 60 * self.squeeze
        self.record.write("phase", name=name, minutes=round(minutes * self.squeeze, 1))
        if online != self.online:
            self.online = online
            self.record.write("network", online=online,
                              waiting=self.b.journal.stats("eventpics")["pending"])
            if online:
                # What the booth does itself as soon as it sees the network.
                self.b.journal.wake("eventpics")

    def _pause(self, calm: tuple[float, float], rush: tuple[float, float]) -> None:
        """Between two taps of the same group."""
        name = EVENING[min(self.phase, len(EVENING) - 1)][1]
        self.wait_until = time.monotonic() + random.uniform(*(rush if name == "Andrang"
                                                              else calm))

    def _pick_template(self) -> None:
        """Every released template in turn, each round in another order."""
        released = [lay["id"] for lay in self.b.session.available_layouts()]
        self.turn = [each for each in self.turn if each in released] \
            or random.sample(released, len(released))
        choice = self.turn.pop()
        self.g._pick_format(choice)
        chosen = self.b.session.choice_for(choice)
        self.template = chosen.scene or f"{chosen.design}/{chosen.layout}"

    # -- one look at the screen --------------------------------------------------------
    def step(self) -> None:
        try:
            self._step()
        except Exception:  # noqa: BLE001 - goes into the record, the evening goes on
            self.errors += 1
            self.record.write("driver-error", trace=traceback.format_exc()[-800:])
            self.wait_until = time.monotonic() + 5

    def _step(self) -> None:
        g, now, state = self.g, time.monotonic(), self.g.state
        if state != self.last_state:
            self.last_state, self.since = state, now
            if state == "failed":
                self.record.write("failed", error=g.view.get("error"), series=self.series)
        if state in BUSY and now - self.since > STUCK_S:
            self.record.write("stuck", state=state, seconds=round(now - self.since))
            self._picture_of_screen(f"stuck-{self.series}")
            self.since = now
        if now >= self.phase_ends and self.phase < len(EVENING):
            self._next_phase(now)
        if state != "idle":
            self.asked = False
        if now < self.wait_until or not self.b.guests_allowed.is_set():
            return                          # in between, or somebody is in the settings

        if state == "idle":
            if self.asked:
                # The booth says why on the screen: no stick, for example.
                self.asked = False
                self.series -= 1
                self.record.write("no-start", why=g.toast.text)
                self.wait_until = now + 20 * min(1.0, 4 * self.squeeze)
            elif self.phase >= len(EVENING):
                self._finish(now)
            elif not g.camera_lost():
                self._pick_template()
                self.asked = True
                self.series += 1
                self.series_start, self.redos, self.shots, self.captures = now, 0, [], []
                g.start_btn.click()
                self._pause((0.5, 1), (0.2, 0.5))
        elif state == "await":
            self._note_shot()
            if g.redo_btn.isVisible() and self.redos < 2 and random.random() < 0.12:
                self.redos += 1
                g.redo_btn.click()
            else:
                g.start_btn.click()
            self._pause((1.5, 5), (0.2, 1))
        elif state == "review":
            self._note_shot()
            if self.template not in self.seen:
                self.seen.add(self.template)
                self._picture_of_screen(f"review-{self.template.replace('/', '-')}")
                self.wait_until = now + 1.5
                return
            keep = random.random() > 0.15
            (g.keep_btn if keep else g.discard_btn).click()
            if not keep:
                self._end_series("discarded")
            self._pause((2, 6), (0.3, 1))
        elif state == "done":
            g.done_btn.click()
            self._end_series("kept")
        elif state == "failed":
            g.back_btn.click()
            self._end_series("failed")

    def _end_series(self, result: str) -> None:
        now, memory, system = time.monotonic(), meminfo(), self.b.sysmon
        gallery, stick = (self.b.journal.stats(sink) for sink in ("eventpics", "usb"))
        self.record.write(
            "series", n=self.series, phase=EVENING[min(self.phase, len(EVENING) - 1)][1],
            template=self.template, result=result, seconds=round(now - self.series_start, 1),
            redos=self.redos, shots=self.shots,
            stalls_ms=[self.stall_ms(a, b) for a, b in self.captures],
            rss_mb=rss_mb(), free_mb=memory.get("MemAvailable"),
            swap_mb=memory.get("SwapTotal", 0) - memory.get("SwapFree", 0),
            cma_mb=memory.get("CmaFree"), temp=system.temperature(), cpu=system.cpu_percent(),
            throttled=throttled(), lamp=self.b.light.note,
            gallery=[gallery["done"], gallery["pending"], gallery["failed"]],
            stick=[stick["done"], stick["pending"], stick["failed"]])
        low, high = EVENING[min(self.phase, len(EVENING) - 1)][2]
        self.wait_until = now + random.uniform(low, high) * min(1.0, self.squeeze)

    def _finish(self, now: float) -> None:
        """The last group is gone. Wait for the uploads, then hand the booth back."""
        self.over_since = self.over_since or now
        waiting = self.b.journal.stats("eventpics")["pending"] if self.b.eventpics.enabled() else 0
        if waiting and now - self.over_since < LAST_UPLOADS_S:
            self.wait_until = now + 2
            return
        self.timer.stop()
        self.record.write("finished", series=self.series, driver_errors=self.errors,
                          waiting=waiting, rss_mb=rss_mb())
        self.app.quit()


# -- running it ----------------------------------------------------------------------------
def own_config(source: Path, folder: Path) -> Path:
    """The booth's settings, with everything the test writes kept apart."""
    data = json.loads(source.read_text(encoding="utf-8"))
    data.setdefault("app", {})["capture_dir"] = str(folder / "pictures")
    data.setdefault("booth", {})["printing_enabled"] = False
    data.setdefault("usb", {})["folder"] = "Langer Test"
    data.setdefault("eventpics", {})["link_store"] = str(folder / "links.json")
    path = folder / "config.json"
    path.touch(mode=0o600)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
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


def run(minutes: float, source: Path) -> int:
    from PySide6.QtCore import Qt, QTimer  # noqa: PLC0415
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    from booth.backend import build_backend  # noqa: PLC0415
    from booth.health import health  # noqa: PLC0415
    from booth.ui import theme  # noqa: PLC0415
    from booth.ui.app import _shutdown, _stage_factor, heartbeat  # noqa: PLC0415
    from booth.ui.window import MainWindow  # noqa: PLC0415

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

    folder = TESTS / time.strftime("%Y%m%d-%H%M%S")
    (folder / "pictures").mkdir(parents=True)
    record = Record(folder)
    backend = build_backend(own_config(source, folder), data_dir=folder)
    theme.apply(backend.config)
    window = MainWindow(backend)
    says = notice(window.stage, minutes)
    window.showFullScreen()

    for each in (signal.SIGINT, signal.SIGTERM):
        signal.signal(each, lambda *_: app.quit())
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
    record.write("start", minutes=minutes, rss_mb=rss_mb(), throttled=throttled())
    drivers: list[Driver] = []      # held here, or Python would take it down
    QTimer.singleShot(int(8000 * min(1.0, 4 * minutes / WHOLE)) + 2000, lambda: drivers.append(
        Driver(app, window, backend, record, folder, minutes)))
    code = app.exec()
    _shutdown(backend)
    # It holds the PIN and the key, and nobody needs it any more.
    (folder / "config.json").unlink(missing_ok=True)
    return code


# -- what came out -------------------------------------------------------------------------
def brightness(path: Path) -> float | None:
    from PIL import Image, ImageStat  # noqa: PLC0415

    try:
        with Image.open(path) as im:
            im.draft("L", (486, 324))
            return ImageStat.Stat(im.convert("L")).mean[0]
    except OSError:
        return None


def clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def report(folder: Path) -> int:
    """How it went, as far as it has come. Returns 1 when something was wrong."""
    entries = [json.loads(line) for line in
               (folder / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    kinds = {kind: [e for e in entries if e["event"] == kind]
             for kind in ("start", "series", "network", "failed", "stuck", "no-start",
                          "driver-error", "finished")}
    series, wrong = kinds["series"], []
    begun, last = entries[0]["at"], entries[-1]["at"]
    print(f"Langer Test {folder.name}: von {clock(begun)} bis {clock(last)} Uhr, "
          f"{(last - begun) / 3600:.1f} Stunden"
          + ("" if kinds["finished"] else ", noch nicht zu Ende oder abgebrochen"))
    if not series:
        print("Noch keine Serie.")
        return 1
    results = Counter(e["result"] for e in series)
    shots = [shot for e in series for shot in e["shots"]]
    print(f"Serien: {len(series)} (behalten {results['kept']}, verworfen {results['discarded']}, "
          f"fehlgeschlagen {results['failed']}), Aufnahmen: {len(shots)}, "
          f"wiederholt {sum(e['redos'] for e in series)}, "
          f"Vorlagen: {len({e['template'] for e in series})}")
    for kind, what, why in (("failed", "Aufnahme fehlgeschlagen", "error"),
                            ("stuck", "hing fest", "state"),
                            ("no-start", "Start ging nicht", "why"),
                            ("driver-error", "Fehler im Test", "trace")):
        wrong += [f"{clock(e['at'])} {what}: {e[why]}" for e in kinds[kind]]

    took = sorted(s["duration_ms"] for s in shots if s["duration_ms"])
    stalls = [ms for e in series for ms in e["stalls_ms"]]
    if took:
        print(f"Aufnahme: im Median {statistics.median(took):.0f} ms, höchstens {took[-1]} ms. "
              f"Die Anzeige stand dabei höchstens {max(stalls, default=0)} ms")
    tenth = max(1, len(series) // 10)
    rss = [e["rss_mb"] for e in series]
    print(f"Speicher: am Anfang {statistics.median(rss[:tenth]):.0f} MB, am Ende "
          f"{statistics.median(rss[-tenth:]):.0f} MB, höchstens {max(rss):.0f} MB. "
          f"Frei mindestens {min(e['free_mb'] or 0 for e in series)} MB, "
          f"ausgelagert höchstens {max(e['swap_mb'] for e in series)} MB")
    temps = [e["temp"] for e in series if e["temp"]]
    print(f"Temperatur: höchstens {max(temps, default=0):.0f} °C, "
          f"Meldungen zum Strom: {', '.join(sorted({e['throttled'] for e in series}))}")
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
                for off, on in zip(kinds["network"][::2], kinds["network"][1::2]):
                    late = [row[2] for row in rows if row[1] == "done" and row[2] > on["at"]]
                    through = late[on["waiting"] - 1] - on["at"] if len(late) >= on["waiting"] > 0 \
                        else None
                    print(f"Ohne Netz von {clock(off['at'])} bis {clock(on['at'])} Uhr: "
                          f"{on['waiting']} Bilder haben gewartet"
                          + ("" if through is None else
                             f", {through:.0f} Sekunden danach waren alle oben"))

    # A shot the lamp missed is much darker than those around it. Compared with
    # its neighbours, because daylight comes and goes in eight hours.
    pictures = sorted((folder / "pictures").rglob("capture-*.jpg"))
    means = [(path, mean) for path in pictures if (mean := brightness(path)) is not None]
    dark = [path.name for i, (path, mean) in enumerate(means)
            if mean < 0.6 * statistics.median(m for _, m in means[max(0, i - 10):i + 11])]
    print(f"Helligkeit: {len(means)} Aufnahmen angesehen, {len(dark)} auffällig dunkel")
    wrong += [f"dunkel: {name}" for name in dark]
    unreadable = len(pictures) - len(means)
    if unreadable:
        wrong.append(f"{unreadable} Aufnahmen lassen sich nicht öffnen")

    print("\nAlles in Ordnung." if not wrong else "\nAufgefallen:")
    for line in wrong[:40]:
        print("  " + line)
    return 1 if wrong else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Ein ganzer Abend ohne Gäste")
    parser.add_argument("--minutes", type=float, default=float(WHOLE),
                        help="Dauer, sonst acht Stunden")
    parser.add_argument("--config", type=Path, default=ROOT / "config.json")
    parser.add_argument("--report", action="store_true",
                        help="zeigt, was beim letzten Test herauskam")
    args = parser.parse_args()
    if not args.report:
        return run(args.minutes, args.config)
    tests = sorted(p.parent for p in TESTS.glob("*/log.jsonl"))
    if not tests:
        print("Es gab noch keinen langen Test.")
        return 1
    return report(tests[-1])


if __name__ == "__main__":
    sys.exit(main())
