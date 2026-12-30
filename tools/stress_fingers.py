"""Restless fingers for the long test: guests and hosts who press whatever is there.

Everything arrives as a touch at a place on the screen and goes to whatever
lies under it. A button that another one covers, or that somebody forgot to
hide, is found that way, and not by calling what it is supposed to do.

The host walks through the settings with the real PIN and tries everything that
can be tried. The few buttons that reach beyond the test (shutting down, the
Wi-Fi, the key of the gallery, the printer, the kind of lamp) are held back and
only written down, see tame().
"""
from __future__ import annotations

import copy
import json
import logging
import random
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter, deque

from PySide6.QtCore import QEvent, QPointF, Qt, QTimer, QtMsgType, qInstallMessageHandler
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QWidget
from shiboken6 import isValid

from booth.later import later
from booth.ui import theme
from booth.ui.controls import SliderControl, style
from booth.ui.networks import WifiPanel
from booth.ui.preview import set_preview_background
from booth.ui.settings import PreviewImage
from booth.ui.sheets import Slider, StatusCard
from booth.ui.templates import TemplateGrid

#: Settings the host of the test may press but not change: they decide where
#: the pictures go, or whether there is a lamp at all.
KEPT = ("eventpics.", "usb.", "light.kind", "light.address", "light.mesh_state",
        "light.dmx", "gpio.light_pin", "gpio.shutter_pin", "gpio.light_pwm")

#: Put back as soon as the host has left. What remains until the next visit is
#: the look and the sequence, so the guests get to use that as well.
PUT_BACK = ("camera", "gpio", "light", "usb", "eventpics")


def describe(widget) -> str:
    """What a widget is and what stands on it, short enough for one line."""
    if widget is None or not isValid(widget):
        return "nothing"
    if type(widget).__name__ == "KeyboardOverlay":
        return f"KeyboardOverlay „{widget.title}“"      # never what is being typed
    if widget.property("called"):
        return f"{type(widget).__name__} {widget.property('called')}"
    for name in ("label", "text", "title", "layout_id", "scheme", "name"):
        value = getattr(widget, name, "")
        try:
            value = value() if callable(value) else value
        except (RuntimeError, TypeError):
            continue
        if isinstance(value, str) and value.strip():
            return f"{type(widget).__name__} „{' '.join(value.split())[:40]}“"
    return type(widget).__name__


class Finger:
    """Touches the stage, one gesture at a time, while the interface runs on."""

    def __init__(self, stage: QWidget) -> None:
        self.stage = stage
        self.target: QWidget | None = None
        #: What the last gesture began on.
        self.under: QWidget | None = None
        self.free_at = 0.0
        self.count = 0
        self.kinds: Counter = Counter()
        #: What was touched last, for whoever has to find out what went wrong.
        self.trail: deque[str] = deque(maxlen=25)

    @property
    def busy(self) -> bool:
        return time.monotonic() < self.free_at

    def _send(self, kind, x: float, y: float) -> None:
        if kind == QEvent.Type.MouseButtonPress:
            self.target = self.stage.childAt(round(x), round(y)) or self.stage
        widget = self.target
        if widget is None or not isValid(widget):
            return                      # the press itself took it away
        at = widget.mapFrom(self.stage, QPointF(x, y))
        left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        event = QMouseEvent(kind, at, widget.mapToGlobal(at),
                            none if kind == QEvent.Type.MouseMove else left,
                            none if kind == QEvent.Type.MouseButtonRelease else left,
                            Qt.KeyboardModifier.NoModifier)
        event.setTimestamp(round(time.monotonic() * 1000))
        QApplication.sendEvent(widget, event)

    def _play(self, steps: list[tuple[int, object, float, float]], note: str) -> None:
        """Press, move and release at their times: milliseconds, what, where."""
        x, y = steps[0][2], steps[0][3]
        self.under = under = self.stage.childAt(round(x), round(y))
        self.count += 1
        self.kinds[describe(under)] += 1
        self.trail.append(f"{time.strftime('%H:%M:%S')} {note} {round(x)},{round(y)} "
                          f"{describe(under)}")
        for ms, kind, sx, sy in steps:
            QTimer.singleShot(ms, lambda k=kind, a=sx, b=sy: self._send(k, a, b))
        self.free_at = time.monotonic() + steps[-1][0] / 1000 + 0.05

    def tap(self, x: float, y: float, hold_ms: int = 60, note: str = "tap") -> None:
        self._play([(0, QEvent.Type.MouseButtonPress, x, y),
                    (hold_ms, QEvent.Type.MouseButtonRelease, x, y)], note)

    def double(self, x: float, y: float) -> None:
        down, up = QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease
        self._play([(0, down, x, y), (50, up, x, y), (180, down, x, y), (230, up, x, y)],
                   "double")

    def drag(self, x: float, y: float, to_x: float, to_y: float, ms: int = 350) -> None:
        steps = [(0, QEvent.Type.MouseButtonPress, x, y)]
        steps += [(round(ms * i / 10), QEvent.Type.MouseMove, x + (to_x - x) * i / 10,
                   y + (to_y - y) * i / 10) for i in range(1, 11)]
        self._play([*steps, (ms + 30, QEvent.Type.MouseButtonRelease, to_x, to_y)], "drag")

    # -- on something ------------------------------------------------------------------
    def middle(self, widget: QWidget) -> tuple[float, float]:
        at = widget.mapTo(self.stage, widget.rect().center())
        return at.x(), at.y()

    def lies_on_top(self, widget: QWidget) -> bool:
        """Whether a finger on its middle would really reach it."""
        under = self.stage.childAt(*(round(v) for v in self.middle(widget)))
        return under is not None and (under is widget or widget.isAncestorOf(under))


def picture(folder, name: str) -> None:
    """The screen as it is now, half the size."""
    def take() -> None:
        try:
            subprocess.run(["grim", "-s", "0.5", "-l", "1", str(folder / f"{name}.png")],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass        # no grim, no picture

    # Even starting it means reading it from the card first.
    threading.Thread(target=take, name="grim", daemon=True).start()


class Errors(logging.Handler):
    """Everything that went wrong anywhere in the program, with what was pressed before."""

    #: The same trouble over and over is one trouble with a number.
    EACH = 3

    def __init__(self, record, finger: Finger, folder) -> None:
        super().__init__(logging.WARNING)
        self.record, self.finger, self.folder = record, finger, folder
        self.seen: Counter = Counter()
        self.lock_ = threading.Lock()
        sys.excepthook = lambda kind, value, trace: self.trouble(
            "exception", "".join(traceback.format_exception(kind, value, trace)))
        threading.excepthook = lambda args: self.trouble(
            "exception", "".join(traceback.format_exception(
                args.exc_type, args.exc_value, args.exc_traceback)),
            thread=getattr(args.thread, "name", "?"))
        sys.unraisablehook = lambda args: self.trouble(
            "exception", "".join(traceback.format_exception(
                args.exc_type, args.exc_value, args.exc_traceback)))
        qInstallMessageHandler(self._qt)
        logging.getLogger().addHandler(self)

    def _qt(self, kind, _context, text: str) -> None:
        if kind != QtMsgType.QtDebugMsg and kind != QtMsgType.QtInfoMsg:
            self.trouble("qt", text)

    def emit(self, entry: logging.LogRecord) -> None:
        text = f"{entry.name}: {entry.getMessage()}"
        if entry.exc_info:
            text += "\n" + "".join(traceback.format_exception(*entry.exc_info))
        self.trouble("error" if entry.levelno >= logging.ERROR else "warning", text)

    def trouble(self, what: str, text: str, **more) -> None:
        lines = text.strip().splitlines()
        key = f"{what} {lines[-1] if lines else ''}"[:160]
        with self.lock_:
            self.seen[key] += 1
            often = self.seen[key]
        if often > self.EACH:
            return
        self.record.write(what, text=text.strip()[-1800:], often=often,
                          before=list(self.finger.trail)[-12:], **more)
        if what == "exception":
            picture(self.folder, f"exception-{time.strftime('%H%M%S')}")


def tame(window, backend, record) -> None:
    """Hold back the few buttons that reach beyond the test."""
    screen = window.settings

    def held_back(name: str, answer=None):
        def nothing(*_args, **_more):
            record.write("held-back", what=name)
            return answer
        return nothing

    screen._power_now = held_back("Herunterfahren")
    WifiPanel.join = held_back("WLAN verbinden")
    WifiPanel.leave = held_back("WLAN trennen")
    backend.shutdown = held_back("Herunterfahren", {"ok": False})
    backend.reload_light = held_back("Art der Leuchte", {})
    backend.print_picture = held_back("Drucken", {"ok": False, "error": "Nicht im Test"})
    backend.eventpics.uebernehmen = held_back("Schlüssel übernehmen", [])
    ask, save = backend.printer_task, screen._save

    def printer_task(what: str):
        return ask(what) if what == "status" else held_back(f"Drucker {what}", {"ok": True})()

    def only_harmless(payload, preview: bool = False) -> None:
        payload = dict(payload)
        away = payload.pop("eventpics", None) is not None
        values = payload.get("values") or {}
        kept = {name: value for name, value in values.items() if not name.startswith(KEPT)}
        if away or len(kept) < len(values):
            record.write("held-back", what="Einstellung "
                         + (", ".join(sorted(set(values) - set(kept))) or "Event"))
        if values:
            payload["values"] = kept
        save(payload, preview)

    backend.printer_task = printer_task
    screen._save = only_harmless


class Fidget:
    """Presses things nobody asked for, as a guest and as a host."""

    PRESSABLE = (QAbstractButton, SliderControl, Slider, StatusCard, PreviewImage, TemplateGrid)

    def __init__(self, window, backend, record, finger: Finger, folder) -> None:
        self.window, self.b, self.record = window, backend, record
        self.g, self.s, self.pin = window.guest, window.settings, window.pin
        self.finger, self.folder = finger, folder
        #: The settings as they were before anybody pressed anything.
        self.home = copy.deepcopy(backend.config.data)
        self.stage = window.stage
        self.visits = 0
        self.measured = False
        #: What the host is doing in the settings, "" while nobody is there.
        self.doing = ""
        #: Whether a guest of the test opened the PIN. If not, somebody real did.
        self.at_pin = False
        self.presses = 0
        self.pages: Counter = Counter()
        self.pictures = 0
        self.since = 0.0
        self.pause = 0.0
        # Many buttons carry an icon and no word. In the record they go by the
        # name the program has for them.
        for screen in (self.g, self.s, self.s.header, self.s.shot, self.s.scan):
            for name, part in vars(screen).items():
                if isinstance(part, QAbstractButton) and "text" not in describe(part) \
                        and "„" not in describe(part):
                    part.setProperty("called", name)

    # -- what there is to press ----------------------------------------------------------
    def reachable(self) -> list[QWidget]:
        return [w for w in self.stage.findChildren(QWidget)
                if isinstance(w, self.PRESSABLE) and w.isVisible() and w.isEnabled()
                and self.finger.lies_on_top(w)]

    def button(self, text: str) -> QWidget | None:
        return next((w for w in self.reachable() if isinstance(w, QAbstractButton)
                     and text in describe(w)), None)

    def press(self, widget: QWidget, plainly: bool = True) -> None:
        """One widget, in one of the ways a finger gets to it."""
        area = widget.rect()
        corner = widget.mapTo(self.stage, area.topLeft())
        x, y = self.finger.middle(widget)

        def anywhere() -> tuple[float, float]:
            return (corner.x() + area.width() * random.uniform(0.06, 0.94),
                    corner.y() + area.height() * random.uniform(0.1, 0.9))

        if isinstance(widget, (SliderControl, Slider)):
            self.finger.drag(*anywhere(), *anywhere())
        elif isinstance(widget, (PreviewImage, TemplateGrid)):
            if random.random() < 0.5:
                self.finger.drag(*anywhere(), *anywhere(), ms=random.randint(200, 900))
            else:
                self.finger.tap(*anywhere())
        elif isinstance(widget, StatusCard):
            self.finger.tap(*anywhere())
        elif plainly:
            self.finger.tap(x, y)
        else:
            how = random.random()
            if how < 0.70:
                self.finger.tap(x, y)
            elif how < 0.82:
                self.finger.double(x, y)
            elif how < 0.90:
                self.finger.tap(x, y, hold_ms=900, note="hold")
            else:
                self.finger.drag(x, y, x + random.randint(-260, 260), y + random.randint(-90, 90))

    def something(self) -> None:
        """Anything at all: usually a thing that can be pressed, sometimes just glass."""
        there = self.reachable()
        if not there or random.random() < 0.12:
            self.finger.tap(random.uniform(0, theme.STAGE_W), random.uniform(0, theme.STAGE_H),
                            note="glass")
            return
        # By kind first. Sixty templates in a catalogue would otherwise be all
        # that ever gets pressed on their page.
        kinds: dict[str, list[QWidget]] = {}
        for widget in there:
            kinds.setdefault(type(widget).__name__, []).append(widget)
        self.press(random.choice(random.choice(list(kinds.values()))), plainly=False)

    # -- a guest ---------------------------------------------------------------------------
    def guest(self) -> None:
        """One press of a guest who does not wait to be asked."""
        if self.pin.isVisible():
            self._at_the_pin()
        else:
            self.something()
            self.at_pin = self.finger.under in (self.g.gear, self.g.notice)

    def _at_the_pin(self) -> None:
        """The gear or the notice led here. A few digits that are wrong, or back."""
        if len(self.pin.entered) < 3 and random.random() < 0.4:
            self._key(random.choice("0123456789"))
        else:
            back = self.pin.back_rect.center()
            self.finger.tap(back.x(), back.y())

    def _key(self, key: str) -> None:
        at = self.pin.key_rects[key].center()
        self.finger.tap(at.x(), at.y())
        self.finger.trail[-1] = f"{time.strftime('%H:%M:%S')} a digit of the PIN"

    def put_away(self) -> bool:
        """Close what lies over the start screen. False when there was nothing."""
        g = self.g
        for overlay, close in ((g.picture_overlay, g.picture_close),
                               (g.format_zoom, g.format_zoom.close_btn),
                               (g.note_overlay, None), (g.status_overlay, None),
                               (g.light_overlay, None)):
            if not overlay.isVisible():
                continue
            if close is not None and self.finger.lies_on_top(close):
                self.press(close)
            else:
                free = [(x, y) for x in range(80, theme.STAGE_W, 230)
                        for y in range(120, theme.STAGE_H - 60, 190)
                        if self.stage.childAt(x, y) is overlay]
                x, y = random.choice(free) if free else (20, 20)
                self.finger.tap(x, y, note="beside")
            return True
        return False

    # -- a host ----------------------------------------------------------------------------
    def go_in(self, what: str) -> None:
        """Start a visit to the settings: "measure", "notice", "wander" or "code".

        The first two calibrate the booth. "notice" gets there by way of what
        the start screen says about the light, and "code" begins to scan one
        for the Wi-Fi and gives up, over and over.
        """
        self.home.setdefault("camera", {})["measured"] = \
            self.b.config.section("camera").get("measured")     # it learns as it goes
        self.b.config.data = copy.deepcopy(self.home)
        self._wear_the_colours()
        self.visits += 1
        self.doing, self.what = "gear", what
        self.presses = 8 if what == "code" else random.randint(25, 70)
        self.wrong_first = what == "wander" and random.random() < 0.25
        self.since = time.monotonic()
        self.pages.clear()
        self.record.write("visit", what=what)

    def _wear_the_colours(self) -> None:
        theme.apply(self.b.config)
        self.s.setStyleSheet(style())
        set_preview_background(self.g.preview, theme.INK)
        self.window.update()

    def visit(self) -> bool:
        """One step of the visit. False once the host is out again."""
        now = time.monotonic()
        if not self.doing:
            return False
        if now < self.pause or self.finger.busy:
            return True
        limit = 420 if self.what == "measure" else 300
        if now - self.since > limit and self.doing != "leave":
            self.record.write("lost-in-settings", doing=self.doing, page=self.s.page)
            picture(self.folder, f"lost-{time.strftime('%H%M%S')}")
            self._to("leave")
        getattr(self, f"_host_{self.doing}")(now)
        return bool(self.doing)

    def _to(self, doing: str, pause: float = 0.4) -> None:
        self.doing, self.pause = doing, time.monotonic() + pause

    def _host_gear(self, _now: float) -> None:
        if self.g.state != "idle":
            self.doing = ""             # guests were faster, the gear is gone
        elif self.pin.isVisible():
            self._to("pin")
        elif self.put_away():
            self.pause = time.monotonic() + 0.4
        elif self.what == "notice" and not self.g.notice.isVisible():
            self.doing = ""             # the light came back by itself
        else:
            self.press(self.g.notice if self.what == "notice" else self.g.gear)
            self.pause = time.monotonic() + 0.6

    def _host_pin(self, _now: float) -> None:
        if self.s.isVisible():
            self._to(self.what if self.what in ("wander", "code") else "measure", 0.8)
            return
        if not self.pin.isVisible():
            self._to("gear")            # it was put away again
            return
        if self.b.auth.locked_for() > 0:
            self.pause = time.monotonic() + 2
            return
        typed = len(self.pin.entered)
        if typed >= 4:
            return                      # it is just being looked at
        if self.wrong_first and typed == 3:
            self.wrong_first = False    # everybody mistypes once, and then takes care
            self._key(random.choice("0123456789"))
        else:
            self._key(self.b.auth.pin[typed])
        self.pause = time.monotonic() + (0.5 if typed == 3 else 0.12)

    def _host_measure(self, _now: float) -> None:
        """Camera and light, measure, look at the result, back out."""
        shot = self.s.shot
        if shot.isVisible():
            if shot.running:
                self.pause = time.monotonic() + 1
            elif shot.go.isVisible():
                self.press(shot.go)
                self.pause = time.monotonic() + 1
            else:
                words = " / ".join(each.text() for each in (shot.verdict, shot.detail, shot.values)
                                   if each.isVisible())
                self.record.write("measured", says=" ".join(words.split()),
                                  controls=dict(self.b.config.section("camera")
                                                .get("controls", {})))
                picture(self.folder, f"measured-{time.strftime('%H%M%S')}")
                self.measured = True
                self.press(shot.close_btn)
                self._to("leave", 1.5)
            return
        wanted = self.button("Jetzt einmessen" if self.s.confirm.isVisible()
                             else "Automatisch einmessen" if self.s.page == "capture"
                             else "Kamera und Licht")
        if wanted is not None:
            self.press(wanted)
        self.pause = time.monotonic() + 0.8

    def _host_wander(self, _now: float) -> None:
        s = self.s
        if not s.isVisible():
            self._to("leave")           # walked out by itself
            return
        if s.shot.isVisible() and s.shot.running:
            if random.random() < 0.3:
                self.something()        # nobody stands still for half a minute
            self.pause = time.monotonic() + 1
            return
        self.presses -= 1
        if self.presses <= 0:
            self._to("leave")
            return
        page = s.page or "start"
        self.pages[page] += 1
        if self.pages[page] == 6 or random.random() < 0.02:
            self.pictures += 1
            picture(self.folder, f"settings-{self.pictures:03d}-{page}")
        if s.keyboard.isVisible():
            self._type(s.keyboard)
        elif not s.page and random.random() < 0.7:
            rows = [w for w in self.reachable() if type(w).__name__ == "MenuRow"]
            if rows:
                self.press(random.choice(rows))
        else:
            bar = s.scroll.verticalScrollBar()
            if bar.maximum() > 0 and random.random() < 0.2:
                bar.setValue(random.randint(0, bar.maximum()))
            self.something()
        self.pause = time.monotonic() + random.choice((0.1, 0.2, 0.4, 0.9))

    def _host_code(self, _now: float) -> None:
        """The scanner looks at the live picture all the time it is open.

        Giving up at just that moment once stopped the booth for ten seconds.
        """
        if self.s.scan.isVisible():
            self.presses -= 1
            self.press(self.s.scan.close_btn)
        elif self.presses <= 0:
            self._to("leave")
            return
        else:
            wanted = self.button("Mit QR-Code" if self.s.page == "wlan" else "WLAN")
            if wanted is not None:
                self.press(wanted)
        self.pause = time.monotonic() + random.uniform(0.5, 2.5)

    def _type(self, keyboard) -> None:
        """Letters, and now and then the end of it."""
        ends = [key for key in keyboard.keys if key.action in ("ok", "cancel")]
        others = [key for key in keyboard.keys if key.action not in ("ok", "cancel")]
        key = random.choice(ends if random.random() < 0.12 else others)
        at = key.rect.center()
        self.finger.tap(at.x(), at.y(), hold_ms=700 if random.random() < 0.05 else 60)
        self.finger.trail[-1] = f"{time.strftime('%H:%M:%S')} key {key.action} on the keyboard"

    def _host_leave(self, now: float) -> None:
        s = self.s
        if not s.isVisible() and not self.pin.isVisible():
            self._home_again()
            return
        if now - self.since > 600:
            self.record.write("no-way-out", page=s.page)
            picture(self.folder, f"no-way-out-{time.strftime('%H%M%S')}")
            s.close_screen()
            return
        self.pause = now + 0.5
        if self.pin.isVisible():
            back = self.pin.back_rect.center()
            self.finger.tap(back.x(), back.y())
        elif s.shot.isVisible():
            if not s.shot.running:
                self.press(s.shot.close_btn)
        elif s.scan.isVisible():
            self.press(s.scan.close_btn)
        elif s.keyboard.isVisible():
            key = next(k for k in s.keyboard.keys if k.action == "cancel")
            self.finger.tap(key.rect.center().x(), key.rect.center().y())
        elif any(o.isVisible() for o in (s.chooser, s.font_chooser, s.colour_picker, s.confirm)):
            self.finger.tap(24, theme.STAGE_H - 24, note="beside")
        else:
            self.press(s.header.back)

    def _home_again(self) -> None:
        """Out of the settings: check that the guests have their booth back."""
        self.doing = ""
        g, wrong = self.g, []
        if not self.b.guests_allowed.is_set():
            wrong.append("guests are still locked out")
        if g.preview.parent() is not g:
            wrong.append("the live picture did not come back")
        elif g.state == "idle" and not g.camera_lost() and not g.preview.isVisible():
            wrong.append("the live picture is hidden")
        if self.what in ("measure", "notice"):
            self.home = copy.deepcopy(self.b.config.data)
            camera = self.home.get("camera", {})
            kept = json.dumps({key: camera.get(key) for key in ("controls", "measured")})
            later(lambda: (self.folder / "measured.json").write_text(kept, encoding="utf-8"))
        self.put_back(PUT_BACK)
        self.record.write("visit-over", seconds=round(time.monotonic() - self.since),
                          pages=dict(self.pages), wrong=wrong)
        if wrong:
            picture(self.folder, f"after-visit-{time.strftime('%H%M%S')}")

    def put_back(self, sections: tuple[str, ...]) -> None:
        """The settings the test needs unchanged, the way they were."""
        data = self.b.config.data
        for name in sections:
            data[name] = copy.deepcopy(self.home.get(name, {}))
        self.b.config.save()
        self.b.camera.apply_controls(self.b.config.section("camera").get("controls", {}))
        self.b.set_idle_light(self.b.idle_light())
        self.g.refresh_after_settings()
