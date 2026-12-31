"""The first start of a new booth: everything it has to know, step by step.

Whoever puts the finished memory card into a Raspberry Pi has no keyboard and
no idea of a command line. So the booth asks for what it needs, right here on
its own screen, and explains the few things that are done somewhere else: on
the phone and at the back of the lamp.

Every step but the PIN can be left out, and all of them are found again in the
settings. The booth shows this for as long as `app.first_start` is set, which
only the example configuration does. A booth that is already in use never gets
here.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLayout, QScrollArea, QVBoxLayout,
                               QWidget)

from booth.admin import AdminAuth, apply_settings, eventpics_info
from booth.language import LANGUAGES, current, mark, tr
from booth.later import later

from . import power, theme
from .controls import (Card, ChooserOverlay, ConfirmOverlay, MenuRow, Segments, StateLine,
                       button, clear, hairline, label, style, touch_scrolling)
from .keyboard import KeyboardOverlay
from .networks import WifiPanel
from .pin import KEY_GAP, PAD_H, PinPad
from .scan import ScanScreen
from .shot import ShotScreen
from .widgets import Button, put

log = logging.getLogger(__name__)

DEFAULT_PIN = AdminAuth.DEFAULT_PIN

STEPS = (("wifi", mark("WLAN")), ("pin", mark("PIN")), ("eventpics", mark("EventPics")),
         ("lamp", mark("Leuchte")), ("calibrate", mark("Einmessen")))
ORDER = ("hello", *(key for key, _name in STEPS), "ready")

#: What each page is called and what it is about.
WORDS = {
    "hello": (mark("Willkommen bei deiner Fotobox"),
              mark("In fünf Schritten ist sie bereit für die Feier. Leg dir das hier zurecht:")),
    "wifi": ("WLAN",
             mark("Damit die Fotos sofort in deiner Galerie landen. Tippe auf dein Netz und gib "
                  "das Passwort ein.")),
    "pin": (mark("Deine PIN"),
            mark("Mit ihr kommst nur du in die Einstellungen. Merk sie dir gut.")),
    "eventpics": ("EventPics",
                  mark("Die Fotos gehen gleich in deine Online-Galerie, und die Gäste holen sie "
                       "sich aufs Handy.")),
    "lamp": (mark("Leuchte"), mark("Welche Leuchte hängt an deiner Fotobox?")),
    "calibrate": (mark("Einmessen"),
                  mark("Zum Schluss stellt sich die Kamera auf den Platz ein, an dem deine Gäste "
                       "stehen.")),
    "ready": (mark("Geschafft"),
              mark("Fehlt noch etwas? Das geht auch später: auf das Zahnrad tippen und deine PIN "
                   "eingeben.")),
}

#: What to have ready before it begins.
NEEDED = (mark("Das Passwort von deinem WLAN"),
          mark("Dein Handy mit der EventPics-App"),
          mark("Die Leuchte, angesteckt und eingeschaltet"),
          mark("Ein Blatt Papier mit Text darauf"))

#: The way to the key, on the phone.
KEY_STEPS = (mark("Öffne die EventPics-App am Handy und tippe in den Einstellungen auf "
                  "„API-Schlüssel-Verwaltung“."),
             mark("Dort steht der „QR-Code für die Fotobox“. Fehlt er noch, tippe auf "
                  "„API-Schlüssel generieren“."),
             mark("Tippe hier auf „QR-Code scannen“ und halte das Handy vor die Kamera."))

#: The lamps to choose from: the name, a line about it, and what to say once it
#: has been chosen.
LAMPS = {
    "godox": (mark("Godox-Leuchte mit Bluetooth"),
              mark("Zum Beispiel die LP400Bi aus unserer Bauanleitung"), ""),
    "pwm": (mark("Selbstgebaute LED-Fläche"),
            mark("12 Volt, über ein MOSFET-Modul am Raspberry Pi"),
            mark("Die Leuchte wird jetzt für zwei Sekunden heller. Wenn nicht: Prüf ihr Netzteil "
                 "und die Kabel zum MOSFET-Modul.")),
    "dmx": (mark("Scheinwerfer mit DMX"),
            mark("Über einen USB-Adapter, der Dimmer liegt auf Kanal 1"),
            mark("Der Scheinwerfer wird jetzt für zwei Sekunden heller. Wenn nicht: Prüf den "
                 "Adapter. Anschluss und Kanal stehen später in den Einstellungen unter "
                 "„Erweitert“.")),
    "none": (mark("Eine andere oder noch keine"),
             mark("Die Fotobox steuert sie dann nicht"),
             mark("Schalte deine Leuchte vor der Feier selbst ein und lass sie den ganzen Abend "
                  "brennen.")),
}

#: How a Godox forgets whom it belonged to. These are the words on the LP400Bi.
RESET_STEPS = (mark("Drück an der Leuchte auf MENU und wähl mit dem Drehknopf „Bluetooth“. Dort "
                    "muss „ON“ stehen, sonst schalte es ein."),
               mark("Wähl „Reset“, drück auf den Drehknopf und dreh ihn dann weiter, bis der "
                    "Balken voll ist."),
               mark("Tippe hier auf „Leuchte verbinden“."))

#: What to do before the measuring.
PLACE_STEPS = (mark("Stell die Fotobox dorthin, wo sie bei der Feier stehen wird."),
               mark("Schalte das Licht ein, das dann auch brennt."),
               mark("Nimm das Blatt mit dem Text in die Hand und tippe auf „Einmessen“."))

#: The column with the steps, and the space around everything beside it.
LEFT_W, PAD = 470, 80
#: The buttons at the bottom.
FOOT_H = 80
FOOT_Y = theme.STAGE_H - 44 - FOOT_H
#: 3:2 like the sensor.
LIVE = (750, 500)
#: How much larger the rows are than in the settings.
ROWS = 1.3
#: So often the last page looks again. A printer that is plugged in now should
#: turn up while somebody is still looking.
LOOK_MS = 3000


def _large() -> str:
    """The settings are read by somebody who knows them. This is read once."""
    return style() + f"""
QLabel#title {{ font-size: 50px; font-weight: 700; }}
QLabel#about {{ font-size: 25px; color: {theme.DIM.name()}; }}
QLabel#words, QLabel#state {{ font-size: 25px; }}
QLabel#stepNumber {{ font-size: 19px; border-radius: 19px; }}
QLabel#sub {{ font-size: 21px; }}
QLabel#dot {{ background: {theme.AMBER.name()}; border: 13px solid {theme.INK_2.name()};
              border-radius: 19px; }}
QPushButton#action, QPushButton#quiet {{ font-size: 23px; padding: 20px 32px; }}
QPushButton#segment {{ font-size: 21px; }}
"""


def listed(lines: tuple[str, ...], in_order: bool = True) -> QWidget:
    """Lines below each other, with their numbers if one comes after the other."""
    wrap = QWidget()
    box = QVBoxLayout(wrap)
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(24)
    for number, line in enumerate(lines, 1):
        row = QHBoxLayout()
        row.setSpacing(20)
        circle = label(str(number) if in_order else "", "stepNumber" if in_order else "dot")
        circle.setFixedSize(38, 38)
        circle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(circle, 0, Qt.AlignmentFlag.AlignTop)
        words = label(tr(line), "words", wrap=True)
        # Level with the number, not with the top of its circle.
        words.setContentsMargins(0, 3, 0, 0)
        row.addWidget(words, 1)
        box.addLayout(row)
    return wrap


class NewPin(PinPad):
    """The same four digits twice, so that nobody locks themselves out."""

    chosen = Signal(str)

    def __init__(self, known: bool) -> None:
        super().__init__(None, middle=450, dots_top=62, keys_top=62 + 24 + 2 * KEY_GAP)
        self.setFixedSize(900, round(62 + 24 + 2 * KEY_GAP + PAD_H + 2))
        self.first = ""
        self.says = (tr("Deine PIN steht. Zum Ändern tippst du einfach eine neue ein.") if known
                     else tr("Denk dir vier Ziffern aus"))
        self.wrong = False

    def _submit(self) -> None:
        pin, self.entered = self.entered, ""
        self.wrong = False
        if pin == DEFAULT_PIN:
            self.first, self.wrong = "", True
            self.says = tr("{pin} probiert jeder zuerst. Nimm lieber eine andere.",
                           pin=DEFAULT_PIN)
        elif not self.first:
            self.first = pin
            self.says = tr("Und zur Sicherheit noch einmal")
        elif pin != self.first:
            self.first, self.wrong = "", True
            self.says = tr("Das waren zwei verschiedene. Bitte noch einmal von vorn.")
        else:
            self.chosen.emit(pin)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setPen(theme.ERR_INK if self.wrong else theme.BONE)
        p.setFont(theme.font(23, weight=QFont.Weight.DemiBold))
        p.drawText(QRectF(0, 0, self.width(), 40), Qt.AlignmentFlag.AlignCenter, self.says)
        self.paint_pad(p)
        p.end()


class StepList(QWidget):
    """The column on the left: where one is, and what is done already."""

    TOP, ROW_H, CIRCLE = 300, 96, 48

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setGeometry(0, 0, LEFT_W, theme.STAGE_H)
        self.current = ""
        self.done: set[str] = set()

    @staticmethod
    def paint_ground(p: QPainter, width: float, height: float) -> None:
        p.fillRect(QRectF(0, 0, width, height), theme.INK_2)
        # An area and not a line, which would lie on the border between two
        # pixels and come out a little differently in the two places.
        p.fillRect(QRectF(width - 1, 0, 1, height), theme.LINE)

    def show_state(self, current: str, done: set[str]) -> None:
        self.current, self.done = current, set(done)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        self.paint_ground(p, LEFT_W, self.height())

        p.setPen(theme.BONE)
        p.setFont(theme.font(44, weight=QFont.Weight.Bold, families=theme.WORDMARK))
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        # Two words in some languages, and together they are wider than the column.
        name, room = tr("Fotobox"), LEFT_W - 80
        fits = QFontMetricsF(p.font()).horizontalAdvance(name) <= room
        for i, line in enumerate(("EventPics", *((name,) if fits else name.split(" ", 1)))):
            p.drawText(QRectF(56, 64 + i * 54, room, 56), left, line)

        half = self.CIRCLE / 2
        for i, (key, name) in enumerate(STEPS):
            y = self.TOP + i * self.ROW_H
            middle = QPointF(56 + half, y + half)
            here, done = key == self.current, key in self.done
            if i:
                p.setPen(QPen(theme.LINE_2, 2))
                p.drawLine(QPointF(middle.x(), y - self.ROW_H + self.CIRCLE + 8),
                           QPointF(middle.x(), y - 8))
            fill = theme.AMBER if here else theme.SAGE if done else None
            p.setPen(Qt.PenStyle.NoPen if fill else QPen(theme.LINE_2, 2))
            p.setBrush(fill if fill else Qt.BrushStyle.NoBrush)
            p.drawEllipse(middle, half, half)
            place = QRectF(middle.x() - half, y, self.CIRCLE, self.CIRCLE)
            if done:
                side = 26
                theme.draw_svg(p, theme.ICON_CHECK,
                               QRectF(middle.x() - side / 2, middle.y() - side / 2, side, side),
                               theme.START_TEXT if here else theme.SAGE_TEXT)
            else:
                p.setPen(theme.START_TEXT if here else theme.DIM)
                p.setFont(theme.font(22, weight=QFont.Weight.Bold))
                p.drawText(place, Qt.AlignmentFlag.AlignCenter, str(i + 1))
            p.setPen(theme.BONE if here or done else theme.DIM)
            p.setFont(theme.font(26, weight=QFont.Weight.Bold if here
                                 else QFont.Weight.Normal))
            p.drawText(QRectF(56 + self.CIRCLE + 24, y, LEFT_W - 160, self.CIRCLE), left,
                       tr(name))
        p.end()


class _Bridge(QObject):
    """Answers from the other threads. They keep it alive for as long as they run."""

    events = Signal(dict)
    says = Signal(str)
    lamp = Signal(dict)
    state = Signal(dict)


class WelcomeScreen(QWidget):
    def __init__(self, parent: QWidget, backend, on_done: Callable[[], None]) -> None:
        super().__init__(parent)
        self.setGeometry(0, 0, theme.STAGE_W, theme.STAGE_H)
        self.setObjectName("settingsRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(_large())
        self.backend = backend
        self.on_done = on_done
        self.page = ""
        #: The lamp whose page is open, or none for the list of them.
        self.lamp = ""
        self.done: set[str] = set()
        #: Something is under way that must not be walked away from.
        self.busy = False
        self.events: list[dict[str, Any]] = []
        self.bridge = _Bridge()
        self.bridge.events.connect(self._events_loaded)
        self.bridge.says.connect(self._lamp_says)
        self.bridge.lamp.connect(self._lamp_done)
        self.bridge.state.connect(self._state_known)

        self.steps = StepList(self)
        self.side = QWidget(self)
        self.side.setGeometry(LEFT_W + PAD, 64, theme.STAGE_W - LEFT_W - 2 * PAD,
                              FOOT_Y - 64 - 30)
        box = QVBoxLayout(self.side)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        #: Above everything else, and only there where it begins.
        self.languages = Segments(list(LANGUAGES.items()), current(), height=62)
        self.languages.changed.connect(lambda key: self.window().speak(key))
        self.languages.setContentsMargins(0, 0, 0, 40)
        self.title = label("", "title")
        self.about = label("", "about", wrap=True)
        box.addWidget(self.languages)
        box.addWidget(self.title)
        box.addSpacing(12)
        box.addWidget(self.about)
        box.addSpacing(34)
        self.content = QVBoxLayout()
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(0)
        box.addLayout(self.content, 1)

        def foot(text: str, on_click: Callable[[], None]) -> Button:
            return Button(self, shape="pill", bg=theme.INK_2, fg=theme.BONE,
                          border=theme.LINE_2, font=theme.font(26, weight=QFont.Weight.DemiBold),
                          text=text, on_click=on_click)

        self.back = foot(tr("Zurück"), self._back)
        put(self.back, LEFT_W + PAD, FOOT_Y, 220, FOOT_H)
        self.next = foot(tr("Weiter"), self._next)
        off = foot(tr("Ausschalten"),
                   lambda: power.ask(self.confirm, self._power_off, backend.stranded()))
        off.fg = theme.DIM
        put(off, 56, FOOT_Y, 250, FOOT_H)

        self.keyboard = KeyboardOverlay(self)
        self.chooser = ChooserOverlay(self)
        self.confirm = ConfirmOverlay(self)
        self.scan = ScanScreen(self, backend, on_close=lambda: None, on_found=self._code_found)
        self.shot = ShotScreen(self, backend, on_close=self._shot_closed,
                               on_calibrated=lambda _values: None)
        for full in (self.scan, self.shot):
            full.installEventFilter(self)
        #: Looks again while the last page is open.
        self.look = QTimer(self)
        self.look.setSingleShot(True)
        self.look.timeout.connect(self._ask_state)
        self.hide()

    # -- beyond the stage ------------------------------------------------------------
    def paint_beyond(self, p: QPainter, left: int, height: int) -> None:
        """The screen of the booth is a little higher than the stage. The column
        goes on up to the edge there, or it would look cut off."""
        if not (self.scan.isVisible() or self.shot.isVisible()):
            self.steps.paint_ground(p, left + LEFT_W, height)

    def eventFilter(self, _watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            self.window().update()
        return False

    # -- going through it ------------------------------------------------------------
    def open(self) -> None:
        self.done = {key for key, known in (
            ("pin", self.backend.auth.pin != DEFAULT_PIN),
            ("eventpics", self._gallery()["configured"]),
            ("lamp", self.backend.config.get("light", "kind", "none") != "none"),
            ("calibrate", self.backend.measured() is not None)) if known}
        self.raise_()
        self.show()
        self.go("hello")

    def go(self, page: str) -> None:
        # The live picture may be sitting in what is about to be thrown away,
        # and with it the camera's only output.
        self.window().reclaim_preview()
        self.look.stop()
        clear(self.content)
        self.page = page
        title, about = WORDS[page]
        if self.lamp:
            title, about = LAMPS[self.lamp][:2]
        self.languages.setVisible(page == "hello")
        self.title.setText(tr(title))
        self.about.setText(tr(about))
        getattr(self, f"_{page}_page")()
        self._refresh()

    def _refresh(self) -> None:
        """The list on the left and the buttons at the bottom, from what is done."""
        self.steps.show_state(self.page, self.done)
        step = self.page not in ("hello", "ready")
        ahead = not step or self.page in self.done
        self.back.setVisible(self.page != "hello" and not self.busy)
        # Everything may be left out, except for the PIN: with the one it comes
        # with, every guest would be in the settings.
        self.next.setVisible((ahead or self.page != "pin") and not self.busy)
        self.next.set_text({"hello": tr("Los geht's"), "ready": tr("Fotobox starten")}.get(
            self.page, tr("Weiter") if ahead else tr("Überspringen")))
        self.next.bg = theme.AMBER if ahead else theme.INK_2
        self.next.fg = theme.START_TEXT if ahead else theme.BONE
        self.next.border = None if ahead else theme.LINE_2
        width = max(330 if self.page == "ready" else 270, self.next.natural_size(38, 0).width())
        put(self.next, theme.STAGE_W - PAD - width, FOOT_Y, width, FOOT_H)
        self.next.update()

    def _next(self) -> None:
        self.lamp = ""
        if self.page == ORDER[-1]:
            self._finish()
        else:
            self.go(ORDER[ORDER.index(self.page) + 1])

    def _back(self) -> None:
        if self.lamp:                       # one level up: to the list of lamps
            self.lamp = ""
            self.go(self.page)
        else:
            self.go(ORDER[ORDER.index(self.page) - 1])

    def _step_done(self, key: str) -> None:
        self.done.add(key)
        self._refresh()

    def _finish(self) -> None:
        self.backend.config.section("app")["first_start"] = False
        self.backend.config.save()
        self.backend.events.add(tr("Fotobox eingerichtet"), "good")
        self.window().reclaim_preview()
        self.look.stop()
        self.hide()
        self.on_done()

    def _power_off(self) -> None:
        power.goodbye(self)
        self.backend.shutdown()

    # -- what the pages are made of ---------------------------------------------------
    def _card(self, *parts: QWidget | QLayout | int) -> Card:
        """Things below each other, a number between them is that much air."""
        card = Card()
        card.box.setContentsMargins(36, 32, 36, 32)
        for part in parts:
            if isinstance(part, int):
                card.box.addSpacing(part)
            elif isinstance(part, QLayout):
                card.box.addLayout(part)
            else:
                card.box.addWidget(part)
        self.content.addWidget(card)
        return card

    @staticmethod
    def _buttons(*buttons: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(14)
        for one in buttons:
            row.addWidget(one)
        row.addStretch(1)
        return row

    def _hello_page(self) -> None:
        self._card(listed(NEEDED, in_order=False))
        self.content.addStretch(1)

    # -- 1: the network ---------------------------------------------------------------
    def _wifi_page(self) -> None:
        self.wifi = WifiPanel(self.keyboard, lambda: self.scan.open("wifi"), scale=ROWS)
        self.wifi.news.connect(self._network_known)
        holder = QWidget()
        holder.setObjectName("scrollContent")
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.wifi)
        box.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(holder)
        touch_scrolling(area)
        self.content.addWidget(area, 1)

    def _network_known(self, known: dict) -> None:
        if (known.get("status") or {}).get("connected") or known.get("cable"):
            self.done.add("wifi")
        else:
            self.done.discard("wifi")
        self._refresh()

    # -- 2: the PIN -------------------------------------------------------------------
    def _pin_page(self) -> None:
        self.pad = NewPin("pin" in self.done)
        self.pad.chosen.connect(self._pin_chosen)
        self.content.addWidget(self.pad, 0, Qt.AlignmentFlag.AlignHCenter)
        self.content.addStretch(1)

    def _pin_chosen(self, pin: str) -> None:
        self.backend.auth.set_pin(pin)
        self._step_done("pin")
        # Not from inside the pad, which goes away with its page.
        QTimer.singleShot(0, self._next)

    # -- 3: the gallery ---------------------------------------------------------------
    def _gallery(self) -> dict[str, Any]:
        return eventpics_info(self.backend.config)

    def _eventpics_page(self) -> None:
        self.key_state = StateLine()
        self.other_event = button(tr("Anderes Event"), "quiet", self._choose_event)
        self._card(listed(KEY_STEPS), 34,
                   self._buttons(button(tr("QR-Code scannen"), "action", self.scan.open),
                                 button(tr("Schlüssel eintippen"), "quiet", self._type_key),
                                 self.other_event),
                   30, hairline(), 26, self.key_state)
        self.content.addStretch(1)
        self._show_gallery()

    def _show_gallery(self) -> None:
        gallery = self._gallery()
        if "eventpics" in self.done:
            name = gallery["event_title"] or gallery["link_id"]
            self.key_state.say(tr("Verbunden. Die Fotos kommen in „{name}“.",
                                  name=name), theme.SAGE)
        elif gallery["api_key_masked"]:
            self.key_state.say(tr("Der Schlüssel ist da, deine Events werden geladen …"),
                               theme.FAINT)
            self._load_events()
        else:
            self.key_state.say(tr("Noch nicht verbunden. Ohne EventPics sind die Fotos nur auf dem "
                                  "USB-Stick."), theme.FAINT)
        self.other_event.setVisible(len(self.events) > 1)

    def _type_key(self) -> None:
        self.keyboard.ask_text(tr("API-Schlüssel"), "", self._key_typed,
                               hint=tr("Aus der EventPics-App"), secret=True)

    def _key_typed(self, text: str) -> None:
        if text.strip():
            self._save({"values": {"eventpics.api_key": text.strip()}})
            self._key_there()

    def _code_found(self, result: dict) -> None:
        if result.get("purpose") == "wifi":
            self.wifi.join(result["ssid"], result.get("password"))
        else:
            self._key_there()

    def _key_there(self) -> None:
        """A new key. Which event it is for has to be settled again."""
        self.done.discard("eventpics")
        self.events = []
        self._show_gallery()
        self._refresh()

    def _load_events(self) -> None:
        self._work(self.backend.eventpics_events, "events")

    def _events_loaded(self, result: dict) -> None:
        if self.page != "eventpics":
            return
        self.events = result.get("events") or []
        self.other_event.setVisible(len(self.events) > 1)
        if not result.get("ok"):
            self.key_state.say(result.get("error") or tr("Das hat nicht geklappt"), theme.ERR)
        elif not self.events:
            self.key_state.say(tr("Verbunden, aber es gibt noch kein Event. Leg in der App eines "
                                  "an und scanne den Code dann noch einmal."), theme.WARN)
        elif len(self.events) == 1:
            self._event_chosen(self.events[0]["linkId"])
        else:
            self.key_state.say(tr("Verbunden. Jetzt fehlt noch das Event."), theme.WARN)
            self._choose_event()

    def _choose_event(self) -> None:
        self.chooser.ask(tr("In welches Event sollen die Fotos?"),
                         [(event["linkId"], event["title"] or event["linkId"])
                          for event in self.events],
                         self._gallery()["link_id"], self._event_chosen)

    def _event_chosen(self, link_id: str) -> None:
        event = next(event for event in self.events if event["linkId"] == link_id)
        self._save({"values": {"eventpics.enabled": True},
                    "eventpics": {"link_id": link_id, "album_id": "",
                                  "event_title": event["title"]}})
        self.done.add("eventpics")
        self._show_gallery()
        self._refresh()

    def _save(self, payload: dict[str, Any]) -> None:
        apply_settings(self.backend.config, self.backend.camera, payload)
        # Pictures may be waiting for just this.
        later(lambda: self.backend.journal.wake("eventpics"))

    # -- 4: the lamp ------------------------------------------------------------------
    def _lamp_page(self) -> None:
        if not self.lamp:
            card = Card()
            card.box.setContentsMargins(36, 12, 36, 12)
            for i, (kind, (name, about, _then)) in enumerate(LAMPS.items()):
                row = MenuRow(tr(name), tr(about), last=(i == len(LAMPS) - 1), scale=ROWS)
                row.clicked.connect(lambda _=False, k=kind: self._lamp_chosen(k))
                card.box.addWidget(row)
            self.content.addWidget(card)
            self.content.addStretch(1)
            return
        self.lamp_state = StateLine()
        if self.lamp == "godox":
            self.pair_btn = button(tr("Leuchte verbinden"), "action", self._pair)
            self._card(label(tr("Zuerst muss die Leuchte vergessen, zu wem sie bisher gehört hat:"),
                             "words", wrap=True), 26,
                       listed(RESET_STEPS), 30, self._buttons(self.pair_btn),
                       30, hairline(), 26, self.lamp_state)
            self.content.addSpacing(20)
            self.content.addWidget(label(
                tr("So heißt es an der LP400Bi. Bei einer anderen Godox steht es in ihrer "
                   "Anleitung unter „Bluetooth Reset“. Danach hört sie auf die Fotobox und nicht "
                   "mehr auf die App von Godox."), "sub", wrap=True))
            self.lamp_state.say(tr("Noch nicht verbunden"), theme.FAINT)
        else:
            again = button(tr("Noch einmal zeigen"), "quiet", lambda: self._use(self.lamp))
            self._card(self.lamp_state, *(() if self.lamp == "none"
                                          else (28, self._buttons(again))))
        self.content.addStretch(1)

    def _lamp_chosen(self, kind: str) -> None:
        self.lamp = kind
        if kind != "godox":
            self.done.add("lamp")
        # Not from inside the row, which goes away with its page.
        QTimer.singleShot(0, lambda: self.go("lamp"))
        if kind != "godox":
            QTimer.singleShot(0, lambda: self._use(kind))

    def _use(self, kind: str) -> None:
        self.lamp_state.say(tr(LAMPS[kind][2]), theme.SAGE)
        self._work(lambda: self.backend.choose_lamp(kind), "lamp")

    def _pair(self) -> None:
        self.busy = True
        self.pair_btn.setEnabled(False)
        self._refresh()
        self._work(lambda: self.backend.pair_lamp(self.bridge.says.emit), "lamp")

    def _lamp_says(self, text: str) -> None:
        if self.busy:
            self.lamp_state.say(text, theme.WARN)

    def _lamp_done(self, result: dict) -> None:
        """Only a lamp that was paired has something to say when it is done."""
        if not self.busy:
            return
        self.busy = False
        self.pair_btn.setEnabled(True)
        if result.get("ok"):
            self.lamp_state.say(tr("Verbunden. Als Zeichen ist die Leuchte gerade kurz heller "
                                   "geworden."), theme.SAGE)
            self.done.add("lamp")
        else:
            self.lamp_state.say(result.get("error") or tr("Das hat nicht geklappt"), theme.ERR)
        self._refresh()

    # -- 5: the measuring -------------------------------------------------------------
    def _calibrate_page(self) -> None:
        if self.window().guest.camera_lost():
            state = StateLine(tr("Die Fotobox findet keine Kamera. Schalte sie aus, trenn den "
                                 "Strom und prüf, ob das Kabel der Kamera an beiden Enden gerade "
                                 "und fest sitzt."), theme.ERR)
            self._card(state)
            self.content.addStretch(1)
            return
        live = QWidget()
        live.setFixedSize(*LIVE)
        row = QHBoxLayout()
        row.setSpacing(44)
        row.addWidget(live, 0, Qt.AlignmentFlag.AlignTop)
        beside = QVBoxLayout()
        beside.setSpacing(0)
        beside.addWidget(listed(PLACE_STEPS))
        beside.addSpacing(34)
        measured = "calibrate" in self.done
        beside.addLayout(self._buttons(button(
            tr("Noch einmal einmessen") if measured else tr("Einmessen", about="button"),
            "quiet" if measured else "action", lambda: self.shot.open("calibrate"))))
        if measured:
            beside.addSpacing(30)
            beside.addWidget(StateLine(tr("Eingemessen"), theme.SAGE))
        beside.addStretch(1)
        row.addLayout(beside, 1)
        self.content.addLayout(row)
        self.content.addStretch(1)
        self.window().lend_preview(live)

    def _shot_closed(self) -> None:
        if self.backend.measured() is not None:
            self.done.add("calibrate")
        self.go("calibrate")

    # -- the end ----------------------------------------------------------------------
    def _ready_page(self) -> None:
        self.states = {key: StateLine(tr("Wird geprüft …"), theme.FAINT)
                       for key in ("camera", "network", "eventpics", "printer", "usb")}
        lines: list[QWidget | int] = []
        for line in self.states.values():
            lines += [line, 26]
        self._card(*lines[:-1])
        self.content.addStretch(1)
        self._ask_state()

    def _ask_state(self) -> None:
        backend = self.backend

        def look() -> dict[str, Any]:
            state = backend.status()
            if not state["printer_ok"]:
                backend.find_printer()
            return state

        self._work(look, "state")

    def _state_known(self, state: dict) -> None:
        if self.page != "ready":
            return
        for key, line in self.states.items():
            line.say(*getattr(self, f"_{key}_in_words")(state))
        self.look.start(LOOK_MS)

    def _camera_in_words(self, _state: dict) -> tuple:
        if self.window().guest.camera_lost():
            return (tr("Keine Kamera gefunden. Schalte die Fotobox aus und prüf das Kabel."),
                    theme.ERR)
        if "calibrate" in self.done:
            return tr("Kamera bereit und eingemessen"), theme.SAGE
        return tr("Kamera bereit, aber noch nicht eingemessen"), theme.WARN

    def _network_in_words(self, state: dict) -> tuple:
        network = state.get("network") or {}
        if not network.get("up"):
            return tr("Kein Netz. Die Fotos kommen trotzdem auf den USB-Stick."), theme.WARN
        if network.get("kind") == "LAN":
            return tr("Netzwerkkabel angesteckt"), theme.SAGE
        return tr("Verbunden mit dem WLAN {name}",
                  name=network.get("ssid") or "").strip(), theme.SAGE

    def _eventpics_in_words(self, _state: dict) -> tuple:
        if "eventpics" not in self.done:
            return tr("Noch keine Galerie bei EventPics"), theme.WARN
        gallery = self._gallery()
        return tr("Galerie: „{name}“",
                  name=gallery["event_title"] or gallery["link_id"]), theme.SAGE

    @staticmethod
    def _printer_in_words(state: dict) -> tuple:
        printer = state.get("printer") or {}
        if printer.get("ready"):
            return tr("Drucker „{name}“ gefunden", name=printer.get("queue")), theme.SAGE
        return (tr("Noch kein Drucker. Steck ihn an und schalte ihn ein, die Fotobox findet ihn "
                   "von selbst."), theme.WARN)

    @staticmethod
    def _usb_in_words(state: dict) -> tuple:
        usb = state.get("usb") or {}
        if usb.get("stuck") or usb.get("full"):
            return (tr("Der USB-Stick nimmt keine Bilder an. Steck einen anderen an."
                       if usb.get("stuck") else
                       "Der USB-Stick ist voll. Steck einen anderen an."), theme.ERR)
        if usb.get("present"):
            return tr("USB-Stick bereit"), theme.SAGE
        return (tr("Kein USB-Stick. Steck einen an, ohne ihn macht die Fotobox keine Fotos."),
                theme.ERR)

    # -- in the background, never on the thread that paints ---------------------------
    def _work(self, job: Callable[[], dict[str, Any]], answer: str) -> None:
        """Do this on a thread of its own, the result goes to the signal of that name."""
        def work(bridge: _Bridge) -> None:
            try:
                result = job()
            except Exception as exc:  # noqa: BLE001 - must not take the screen down
                log.exception("A task of the welcome screen failed")
                result = {"ok": False, "error": str(exc) or exc.__class__.__name__}
            getattr(bridge, answer).emit(result)

        threading.Thread(target=work, args=(self.bridge,), name="ui-welcome",
                         daemon=True).start()
