"""Full screen for the test shot and for calibration.

Whoever sets the box up is standing at the screen - directly under the camera
and in the wrong light. So first a notice with a start button, then a few
seconds to walk across, and only then the measurement or the shutter.
Everything is large, because it is read from two metres away.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from booth.language import decimal, mark, tr

from . import theme
from .widgets import Picture

#: Seconds between the tap and the shutter or the measuring. Longer before a
#: calibration: whoever tapped has to turn round and hold up a sheet as well.
COUNTDOWN_S = {"photo": 3, "calibrate": 5}
#: With no running display a calibration would look like a crash. It takes half
#: a minute, with a lamp still connecting and a second look for the sharpness a
#: good one. The limit is for the case where a step never comes back.
CALIBRATE_LIMIT_S = 120

STYLE = "* { font-family: " + theme.CSS_FAMILY + """; }
QLabel { color: #F2F4F7; background: transparent; }
QLabel#title { font-size: 44px; font-weight: 600; }
QLabel#hint { font-size: 26px; color: #C9CDD4; }
QLabel#count { font-size: 300px; font-weight: 700; }
QLabel#busy { font-size: 44px; }
QLabel#clock { font-size: 22px; color: #8A9099; }
QLabel#verdict { font-size: 38px; font-weight: 600; }
QLabel#detail { font-size: 21px; color: #C9CDD4; }
QLabel#values { font-size: 17px; color: #8A9099; }
QPushButton { font-size: 22px; border-radius: 10px; padding: 18px 34px; }
QPushButton#go { background: #FFFFFF; color: #111827; border: 0; font-weight: 600; }
QPushButton#go:pressed { background: #D1D5DB; }
QPushButton#quiet { background: #23262B; color: #E6E8EC; border: 1px solid #3A3F47; }
QPushButton#quiet:pressed { background: #30343A; }
"""


def fraction(us: float | None) -> str:
    if not us:
        return "?"
    n = round(1_000_000 / us)
    return f"1/{n} s" if n >= 1 else f"{us / 1000:.0f} ms"


class _Bridge(QObject):
    done = Signal(dict)


#: Width of the wrapped text fields on the stage.
WRAP_W = 1100


class ShotScreen(QWidget):
    def __init__(self, parent: QWidget, backend, on_close: Callable[[], None],
                 on_calibrated: Callable[[str], None]) -> None:
        super().__init__(parent)
        self.setGeometry(0, 0, theme.STAGE_W, theme.STAGE_H)
        self.setStyleSheet(STYLE)
        self.backend = backend
        self.on_close = on_close
        self.on_calibrated = on_calibrated
        self.mode = "photo"
        self.running = False
        self.bridge = _Bridge()
        self.bridge.done.connect(self._done)

        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(60, 40, 60, 40)
        self.column.setSpacing(22)
        self.column.addStretch(1)
        self.title = self._label("title")
        self.hint = self._label("hint", wrap=True)
        self.count = self._label("count")
        self.busy = self._label("busy", wrap=True)
        self.clock = self._label("clock")
        self.picture = Picture(self, radius=10, cover=False, shadow_alpha=0)
        self.picture.setFixedSize(900, 600)
        self.picture.setParent(self)
        self.verdict = self._label("verdict", wrap=True)
        self.detail = self._label("detail", wrap=True)
        # No wrapping, one line per value: wrapped text in this column
        # wurde abgeschnitten.
        self.values = self._label("values")
        for w in (self.title, self.hint, self.count, self.busy, self.clock):
            self.column.addWidget(w, 0, Qt.AlignmentFlag.AlignHCenter)
        self.column.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignHCenter)
        for w in (self.verdict, self.detail, self.values):
            self.column.addWidget(w, 0, Qt.AlignmentFlag.AlignHCenter)

        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(14)
        self.go = self._button(tr("Start"), "go", self._start)
        self.again = self._button(tr("Noch eins"), "go", self._start)
        self.close_btn = self._button(tr("Schließen"), "quiet", self.close_screen)
        self.revert = self._button(tr("Altes Licht behalten"), "quiet", self._licht_zurueck)
        self.buttons.addStretch(1)
        for b in (self.go, self.again, self.revert, self.close_btn):
            self.buttons.addWidget(b)
        self.buttons.addStretch(1)
        self.column.addLayout(self.buttons)
        self.column.addStretch(1)

        #: Which calibration step the screen last showed, so it only changes
        #: the text when the measurement moves on.
        self.step_seen = ""
        self.tick = QTimer(self)
        self.tick.timeout.connect(self._tick)
        self.started = 0.0
        #: The value that "Altes Licht behalten" puts back.
        self._licht_vorher: float | None = None
        #: Search for the light on the next calibration? Only reverting turns
        #: this off, so that the reverted value is not changed straight back.
        self._licht_suchen = True
        self.hide()

    def _label(self, name: str, wrap: bool = False) -> QLabel:
        lab = QLabel(self)
        lab.setObjectName(name)
        lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lab.setWordWrap(wrap)
        if wrap:
            # A fixed width: otherwise the layout picks the smallest it can
            # and wraps every other word.
            lab.setFixedWidth(WRAP_W)
        return lab

    def _say(self, lab: QLabel, text: str) -> None:
        """Put text into a wrapped field - and work out the height with it.

        A word-wrapping QLabel often reports the height of a single line to the
        vertical layout; the rest is cut off and overlaps the field above. That
        is exactly how "Automatisch einmessen" came to sit half over its own
        help text. The width is fixed, so the height can be computed rather
        than guessed.
        """
        lab.setText(text)
        if not lab.wordWrap():
            return
        # Let Qt do the arithmetic, not QFontMetrics(lab.font()): the font
        # size comes from the stylesheet and is not in font(). Computed by
        # hand it came out too small, and the text was still cut off - just
        # less obviously.
        lab.ensurePolished()
        hoehe = lab.heightForWidth(WRAP_W)
        if hoehe > 0:
            lab.setMinimumHeight(hoehe + 8)

    def _button(self, text: str, name: str, on_click) -> QPushButton:
        btn = QPushButton(text, self)
        btn.setObjectName(name)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.clicked.connect(lambda _=False: on_click())
        return btn

    def _show_only(self, *widgets: QWidget) -> None:
        for w in (self.title, self.hint, self.count, self.busy, self.clock, self.picture,
                  self.verdict, self.detail, self.values, self.go, self.again,
                  self.revert, self.close_btn):
            w.setVisible(w in widgets)

    # -- sequence --------------------------------------------------------------------
    def open(self, mode: str) -> None:
        self.mode = mode
        self.title.setText(tr("Testfoto") if mode == "photo" else tr("Automatisch einmessen"))
        self.again.setText(tr("Noch eins") if mode == "photo" else tr("Noch einmal"))
        self._say(
            self.hint,
            tr("Stell dich dorthin, wo später die Gäste stehen. Nach dem Start zählt die Box drei "
               "Sekunden herunter und löst dann mit dem vollen Aufnahmelicht aus.")
            if mode == "photo" else
            tr("Stell dich dorthin, wo später die Gäste stehen, und halt ein Blatt mit Text vor "
               "dich: Daran sieht die Box, was scharf ist. Nach dem Start zählt sie fünf Sekunden "
               "herunter und misst dann etwa eine halbe Minute. Bitte so lange still stehen."))
        self._show_only(self.title, self.hint, self.go, self.close_btn)
        self.raise_()
        self.show()

    def close_screen(self) -> None:
        if self.running:
            return
        self.tick.stop()
        self.hide()
        self.backend.session.test_path = None        # nobody looks at it any more
        self.on_close()

    def _start(self) -> None:
        if self.running:
            return
        self.running = True
        self.count.setText(str(COUNTDOWN_S[self.mode]))
        self._say(self.busy, "")
        self._show_only(self.count)
        if self.mode == "photo":
            # For a test shot the sequence does its own counting and switches
            # the light as it goes; it starts straight away.
            self._run(lambda: self.backend.test_shot(COUNTDOWN_S["photo"]))
        self.started = time.monotonic()
        self.tick.start(200)

    def _tick(self) -> None:
        elapsed = time.monotonic() - self.started
        left = COUNTDOWN_S[self.mode] - int(elapsed)
        if left > 0:
            self.count.setText(str(left))
            return
        if self.busy.isHidden():
            if self.mode == "photo":
                self._say(self.busy, tr("Moment …"))
            else:
                self._say(self.busy, tr("Wird eingemessen, bitte still stehen bleiben …"))
                self.step_seen = ""
                # After a revert, once without the light search, or the booth
                # would set exactly what was just discarded.
                suchen = self._licht_suchen
                self._licht_suchen = True
                self._run(lambda: self.backend.calibrate(tune_light=suchen))
            self._show_only(self.busy, self.clock)
        waited = elapsed - COUNTDOWN_S[self.mode]
        self.clock.setText(f"{round(waited)} s")
        if self.mode == "calibrate":
            # Which step is running, straight from the measurement. Silence is
            # what made the first party's failure unreadable.
            fortschritt = self.backend.calibrate_progress()
            schritt = fortschritt.get("step") or ""
            if schritt and schritt != self.step_seen:
                self.step_seen = schritt
                self._say(self.busy, tr("{step} …", step=schritt))
        if self.mode == "calibrate" and waited > CALIBRATE_LIMIT_S:
            self.tick.stop()
            self.running = False
            steckt = self.backend.calibrate_progress().get("step") or ""
            self._failed(" ".join(filter(None, (
                tr("Einmessen nach {n} Sekunden abgebrochen.", n=round(waited)),
                tr("Letzter Schritt: {step}.", step=steckt) if steckt else "",
                tr("Die Box bitte neu starten und erneut einmessen.")))))

    def _run(self, work: Callable[[], dict[str, Any]]) -> None:
        # Never on the UI thread: the camera events run there too.
        def target() -> None:
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": str(exc) or exc.__class__.__name__}
            self.bridge.done.emit(result)

        threading.Thread(target=target, name=f"ui-{self.mode}", daemon=True).start()

    def _done(self, result: dict) -> None:
        if not self.running:
            return
        if self.mode == "photo" and time.monotonic() - self.started < COUNTDOWN_S["photo"]:
            # The photo arrived before our own count finished - wait a moment.
            QTimer.singleShot(200, lambda: self._done(result))
            return
        self.tick.stop()
        self.running = False
        if not result or result.get("ok") is False:
            self._failed((result or {}).get("error") or tr("Fehlgeschlagen"))
            return
        if self.mode == "photo":
            path = result.get("path")
            self.picture.set_path(Path(path) if path else None)
            self._show_only(self.picture, self.again, self.close_btn)
            return
        verdict, detail, values, level = self.judge(result)
        self._say(self.verdict, verdict)
        self.verdict.setStyleSheet({"good": "color:#86EFAC;", "bad": "color:#FCA5A5;"}.get(level, ""))
        self._say(self.detail, detail)
        self.values.setText(values)
        licht = result.get("light") or {}
        geaendert = bool(licht) and abs(licht.get("after", 0) - licht.get("before", 0)) > 0.005
        self._licht_vorher = licht.get("before") if geaendert else None
        # After calibrating, only close: "Noch eins" would otherwise start a
        # second measurement before anyone has even looked at the picture.
        # There are two exceptions. The light: the box changed a setting by
        # itself, so there has to be a way back. And a step that failed: what
        # helps against it is on the screen, and then it takes another go.
        shown = [self.verdict, self.detail, self.values, self.close_btn]
        if level == "bad":
            shown.append(self.again)
        if geaendert:
            shown.append(self.revert)
        self._show_only(*shown)
        self.on_calibrated(values)

    def _licht_zurueck(self) -> None:
        """Put the old capture light back - and measure again under it.

        Measuring again is not politeness, it is the only consistent thing to
        do: the exposure that was just stored was measured under the new
        brightness. Keeping one and dropping the other would leave the box
        calibrated for a light it no longer uses.
        """
        if self._licht_vorher is None:
            return
        self.backend.config.section("gpio")["light_capture_duty"] = self._licht_vorher
        self.backend.config.save()
        self._licht_vorher = None
        self._licht_suchen = False
        self._start()

    def _failed(self, text: str) -> None:
        self._say(self.verdict, text)
        self.verdict.setStyleSheet("color:#FCA5A5;")
        self._show_only(self.verdict, self.again, self.close_btn)

    def judge(self, result: dict[str, Any]) -> tuple[str, str, str, str]:
        e = result.get("exposure") or {}
        w = result.get("white_balance") or {}
        f = result.get("focus") or {}
        problems = []
        for name, part in ((mark("Leuchte"), result.get("lamp") or {}), (mark("Belichtung"), e),
                           (mark("Weißabgleich"), w), (mark("Schärfe"), f)):
            if part.get("error"):
                problems.append(tr("{label}: {message}", label=tr(name), message=part["error"]))
            elif part.get("note"):
                problems.append(str(part["note"]))
        us = e.get("exposure_time_us")
        # One verdict for every successful measurement, and the number below
        # it. The booth reports what it measured and what that means for the
        # pictures; which lamp hangs above it is the operator's decision, and
        # a rented box that comments on the equipment looks like a fault.
        if problems:
            verdict, level, detail = tr("Einmessen unvollständig"), "bad", " ".join(problems)
        elif us is None:
            verdict, level, detail = tr("Eingemessen"), "", ""
        elif us > 25000:
            verdict, level = tr("Eingemessen"), ""
            detail = tr("Verschlusszeit {time}. Posen werden sauber, schnelle Bewegung kann "
                        "verwischen.", time=fraction(us))
        elif us > 12000:
            verdict, level = tr("Eingemessen"), ""
            detail = tr("Verschlusszeit {time}. Für Porträts und ruhige Posen ausreichend.",
                        time=fraction(us))
        else:
            verdict, level = tr("Eingemessen"), "good"
            detail = tr("Verschlusszeit {time}. Bewegung wird eingefroren.", time=fraction(us))
        values = []
        if e.get("lux") is not None:
            values.append(tr("Helligkeit {lux} lx", lux=decimal(e["lux"])))
        if us is not None:
            values.append(tr("Verschlusszeit {time}", time=fraction(us)))
        if e.get("analogue_gain") is not None:
            values.append(tr("Verstärkung {gain}", gain=decimal(e["analogue_gain"])))
        if w.get("colour_gain_red") is not None:
            values.append(tr("Weißabgleich R {red} / B {blue}", red=decimal(w["colour_gain_red"]),
                             blue=decimal(w.get("colour_gain_blue"))))
        if f.get("ok"):
            values.append(tr("Schärfe gefunden"))
        licht = result.get("light") or {}
        if licht and abs(licht.get("after", 0) - licht.get("before", 0)) > 0.005:
            values.append(tr("Aufnahmelicht {before} → {after} %",
                             before=round(licht["before"] * 100),
                             after=round(licht["after"] * 100)))
        lines = [" · ".join(values[i:i + 3]) for i in range(0, len(values), 3)]
        return verdict, detail, "\n".join(lines), level

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0B0C0E"))
        p.end()
