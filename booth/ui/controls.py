"""Input widgets of the settings area, built for a fingertip.

Numbers get plus and minus and open a keypad when tapped, text fields open the
on-screen keyboard, choices open a large list. None of it needs a real
keyboard.
"""

from __future__ import annotations

import math
from typing import Any, Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QConicalGradient, QFont, QFontMetricsF, QImage,
                           QMouseEvent, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractButton, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLayout, QPushButton, QScrollArea, QScroller,
                               QScrollerProperties, QSizePolicy, QVBoxLayout, QWidget)
from shiboken6 import isValid

from booth.language import decimal, plural, tr

from . import theme
from .pictures import fetcher, for_screen
from .widgets import finger_time

# The settings screen used to carry its own palette - a cool grey one, while
# the guest screen was warm. Two palettes in one program means the second one
# is always the one nobody updates. These are the same live objects as in
# theme, so a scheme change reaches here too.
CARD = theme.INK_2
LINE = theme.LINE
LINE_2 = theme.LINE_2
FG = theme.BONE
MUTED = theme.DIM
FAINT = theme.FAINT
#: The emphasis colour of the settings screen. Deliberately the text colour and
#: not the primary: the settings are a workbench, and a wall of amber buttons
#: there competes with the one amber button that matters, START.
ACCENT = theme.BONE
OK = theme.OK_INK
ERR = theme.ERR_INK

#: One setting per line: its name and the sentence under it.
ROW_TITLE_PX, ROW_HELP_PX = 17, 14
#: Air above and below the words of such a line.
ROW_PAD = 13


def style() -> str:
    """The settings screen stylesheet, built from the palette.

    A function and not a constant, because the colours are only known once a
    scheme has been applied, and they change again when someone picks another
    one.
    """
    t = theme
    tint = t.mix(t.INK_2, t.AMBER, 0.12)   # the marked row in a list
    return f"""
* {{ font-family: {t.CSS_FAMILY}; color: {FG.name()}; }}
#settingsRoot, QScrollArea, #scrollContent {{ background: {t.INK.name()}; border: 0; }}
QFrame#card {{ background: {CARD.name()}; border: 1px solid {LINE.name()}; border-radius: 14px; }}
QLabel#h2 {{ font-size: 13px; font-weight: 600; color: {MUTED.name()}; letter-spacing: 1px; }}
QLabel#h3 {{ font-size: 13px; font-weight: 600; color: {MUTED.name()}; letter-spacing: 1px; }}
QLabel#label {{ font-size: 15px; }}
QLabel#rowTitle {{ font-size: {ROW_TITLE_PX}px; }}
QLabel#rowTitle:disabled {{ color: {FAINT.name()}; }}
QLabel#rowHelp {{ font-size: {ROW_HELP_PX}px; color: {MUTED.name()}; }}
QLabel#rowHelp:disabled {{ color: {FAINT.name()}; }}
QLabel#help {{ font-size: 13px; color: {MUTED.name()}; }}
QLabel#stepNumber {{ font-size: 16px; font-weight: 700; color: {CARD.name()};
                     background: {FG.name()}; border-radius: 16px; }}
QLabel#stepTitle {{ font-size: 19px; font-weight: 600; }}
QLabel#state {{ font-size: 15px; }}
QLabel#sub {{ font-size: 14px; color: {MUTED.name()}; }}
QLabel#measured {{ font-size: 13px; color: {MUTED.name()}; }}
QPushButton {{ font-size: 16px; border-radius: 9px; padding: 13px 22px; }}
QPushButton#action {{ background: {ACCENT.name()}; color: {t.INK_2.name()}; border: 0;
                      font-weight: 600; }}
QPushButton#action:pressed {{ background: {t.mix(ACCENT, t.INK, 0.18).name()}; }}
QPushButton#action:disabled {{ background: {FAINT.name()}; }}
QPushButton#quiet {{ background: {CARD.name()}; color: {FG.name()};
                     border: 1px solid {LINE_2.name()}; }}
QPushButton#quiet:pressed {{ background: {t.PRESSED.name()}; }}
QPushButton#quiet[on="true"] {{ background: {ACCENT.name()}; color: {t.INK_2.name()};
                                border-color: {ACCENT.name()}; }}
QPushButton#quiet:disabled, QPushButton#value:disabled, QPushButton#step:disabled {{
    color: {FAINT.name()}; border-color: {LINE.name()}; }}
QPushButton#quiet[on="true"]:disabled {{ background: {FAINT.name()}; color: {t.INK_2.name()};
                                         border-color: {FAINT.name()}; }}
QPushButton#chip {{ background: {CARD.name()}; color: {FG.name()}; font-size: 15px;
                    border: 1px solid {LINE_2.name()}; border-radius: 23px;
                    padding: 0 10px; }}
QPushButton#chip:pressed {{ background: {t.PRESSED.name()}; }}
QPushButton#chip[on="true"] {{ background: {ACCENT.name()}; color: {t.INK_2.name()};
                               border-color: {ACCENT.name()}; font-weight: 600; }}
QPushButton#chip:disabled {{ background: transparent; color: {FAINT.name()};
                             border-color: {LINE.name()}; }}
QPushButton#input {{ background: {CARD.name()}; border: 1px solid {LINE_2.name()};
                     border-radius: 8px; text-align: left; padding: 14px 14px;
                     font-size: 16px; }}
QPushButton#input:pressed {{ border-color: {t.AMBER.name()}; }}
QPushButton#choice {{ background: {CARD.name()}; border: 1px solid {LINE_2.name()};
                      border-radius: 8px; text-align: left; font-size: 16px;
                      padding: 14px {ChoiceControl.ARROW_W}px 14px {ChoiceControl.PAD}px; }}
QPushButton#choice:pressed {{ border-color: {t.AMBER.name()}; }}
QPushButton#value {{ background: {CARD.name()}; border: 1px solid {LINE_2.name()};
                     border-radius: 8px; padding: 12px 6px; font-size: 17px; }}
QPushButton#value:pressed {{ border-color: {t.AMBER.name()}; }}
QPushButton#segment {{ background: {CARD.name()}; color: {FG.name()};
                       border: 1px solid {LINE_2.name()}; padding: 13px 14px; }}
QPushButton#segment:pressed {{ background: {t.PRESSED.name()}; }}
QPushButton#segment[on="true"] {{ background: {ACCENT.name()}; color: {t.INK_2.name()};
                                  border-color: {ACCENT.name()}; font-weight: 600; }}
QPushButton#segment:disabled {{ color: {FAINT.name()}; border-color: {LINE.name()}; }}
QPushButton#segment[on="true"]:disabled {{ background: {FAINT.name()};
                                           border-color: {FAINT.name()};
                                           color: {t.INK_2.name()}; }}
QPushButton#step {{ background: {CARD.name()}; border: 1px solid {LINE_2.name()};
                    border-radius: 8px; font-size: 24px; padding: 0;
                    min-width: 52px; max-width: 52px; min-height: 48px; max-height: 48px; }}
QPushButton#step:pressed {{ background: {t.PRESSED.name()}; }}
QPushButton#power {{ background: {t.ERR.name()}; color: {t.on(t.ERR).name()}; border: 0;
                     font-size: 17px; font-weight: 600; padding: 17px 26px; }}
QPushButton#power:pressed {{ background: {t.mix(t.ERR, t.BONE, 0.22).name()}; }}
QPushButton#back {{ background: {CARD.name()}; color: {FG.name()};
                    border: 1px solid {LINE_2.name()}; font-size: 18px;
                    padding: 17px 26px 17px 20px; }}
QPushButton#back:pressed {{ background: {t.PRESSED.name()}; }}
QPushButton#header {{ background: transparent; color: {MUTED.name()};
                      border: 1px solid transparent; font-size: 17px;
                      padding: 16px 20px; }}
QPushButton#header:pressed {{ background: {CARD.name()}; border-color: {LINE.name()}; }}
QPushButton#row {{ background: {CARD.name()}; border: 0;
                   border-bottom: 1px solid {LINE.name()}; border-radius: 0;
                   text-align: left; padding: 24px 28px; font-size: 20px; }}
QPushButton#row:pressed {{ background: {t.INK.name()}; }}
QPushButton#row[on="true"] {{ font-weight: 700; background: {tint.name()}; }}
QFrame#header {{ background: {t.INK.name()}; border: 0;
                 border-bottom: 1px solid {LINE.name()}; }}
QFrame#keyway {{ background: {t.INK.name()}; border: 1px solid {LINE.name()};
                 border-radius: 11px; }}
QFrame#previewBox {{ background: {t.INK_3.name()}; border-radius: 10px; }}
QScrollBar:vertical {{ width: 10px; background: transparent; }}
QScrollBar::handle:vertical {{ background: {LINE_2.name()}; border-radius: 5px;
                               min-height: 60px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
"""


def label(text: str, name: str = "label", wrap: bool = False) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName(name)
    lab.setWordWrap(wrap)
    lab.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return lab


def amp(text: str) -> str:
    """An & in a button label is a Qt accelerator and would vanish otherwise."""
    return str(text).replace("&", "&&")


def with_unit(number: object, unit: str) -> str:
    """A value and its unit. Only the percent sign stands differently: "30 %" or "30%"."""
    return tr("{n} %", n=number) if unit == "%" else f"{number} {unit}".strip()


def button(text: str, name: str = "quiet", on_click: Callable[[], None] | None = None) -> QPushButton:
    btn = QPushButton(amp(text))
    btn.setObjectName(name)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if on_click is not None:
        btn.clicked.connect(lambda _=False: on_click())
    return btn


def set_on(btn: QPushButton, on: bool) -> None:
    btn.setProperty("on", "true" if on else "false")
    btn.style().unpolish(btn)
    btn.style().polish(btn)


class Card(QFrame):
    def __init__(self, title: str = "") -> None:
        super().__init__()
        self.setObjectName("card")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(24, 22, 24, 24)
        self.box.setSpacing(0)
        if title:
            head = label(title.upper(), "h2")
            self.box.addWidget(head)
            self.box.addSpacing(18)


def field(title: str, help_text: str, control: QWidget) -> QWidget:
    """Beschriftung, Hinweis, Eingabe - eng beieinander."""
    wrap = QWidget()
    box = QVBoxLayout(wrap)
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(3)
    box.addWidget(label(title))
    if help_text:
        box.addWidget(label(help_text, "help", wrap=True))
    box.addSpacing(4)
    if control.maximumWidth() < 5000:
        # A control that knows how wide it wants to be stays at the left,
        # under its own name. Without the word Qt puts it in the middle.
        box.addWidget(control, 0, Qt.AlignmentFlag.AlignLeft)
    else:
        box.addWidget(control)
    box.addStretch(1)
    return wrap


def setting_row(title: str, help_text: str, control: QWidget) -> QWidget:
    """One setting on one line: what it is on the left, the control on the right.

    The way every page with room to spare is laid out. In columns the names
    were cut off and a slider was left with 24 pixels to move in.
    """
    wrap = QWidget()
    row = QHBoxLayout(wrap)
    row.setContentsMargins(0, ROW_PAD, 0, ROW_PAD)
    row.setSpacing(32)
    words = QVBoxLayout()
    words.setSpacing(3)
    words.addStretch(1)
    words.addWidget(label(title, "rowTitle", wrap=True))
    if help_text:
        words.addWidget(label(help_text, "rowHelp", wrap=True))
    words.addStretch(1)
    row.addLayout(words, 1)
    row.addWidget(control, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return wrap


def hairline() -> QFrame:
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet(f"background: {LINE.name()};")
    return line


def stacked(rows: list[QWidget]) -> QWidget:
    """Setting rows under each other, with a hairline between them."""
    wrap = QWidget()
    box = QVBoxLayout(wrap)
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(0)
    for i, row in enumerate(rows):
        if i:
            box.addWidget(hairline())
        box.addWidget(row)
    return wrap


# -- number -----------------------------------------------------------------------------
class NumberControl(QWidget):
    """Minus, the value with its unit, plus. A tap on the value opens the keypad."""

    changed = Signal(float)

    #: Wide enough for "20000 Hz" and no wider: the two buttons belong to the
    #: number between them, not to the edges of the page.
    VALUE_W = 138

    def __init__(self, keyboard, title: str, value: float | None, minimum: float | None,
                 maximum: float | None, step: float = 1, unit: str = "",
                 decimals: int = 0) -> None:
        super().__init__()
        self.keyboard = keyboard
        self.title = title
        self.minimum, self.maximum, self.step = minimum, maximum, step
        self.unit = unit
        self.decimals = decimals
        self.value = value if value is not None else (minimum or 0)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.minus = button("−", "step", lambda: self._nudge(-1))
        self.shown = button("", "value", self._type)
        self.shown.setFixedSize(self.VALUE_W, 50)
        self.plus = button("+", "step", lambda: self._nudge(1))
        row.addWidget(self.minus)
        row.addWidget(self.shown)
        row.addWidget(self.plus)
        self.setFixedWidth(self.VALUE_W + 2 * (54 + 8))
        self._show()

    def set_value(self, value: float) -> None:
        self.value = value
        self._show()

    def _clamp(self, value: float) -> float:
        if self.minimum is not None:
            value = max(float(self.minimum), value)
        if self.maximum is not None:
            value = min(float(self.maximum), value)
        return round(value, self.decimals) if self.decimals else round(value)

    def _show(self) -> None:
        text = f"{self.value:.{self.decimals}f}" if self.decimals else str(int(round(self.value)))
        # The unit belongs to the number, so it stands in the field with it.
        self.shown.setText(with_unit(decimal(text), self.unit))

    def _nudge(self, direction: int) -> None:
        new = self._clamp(self.value + direction * self.step)
        if new != self.value:
            self.value = new
            self._show()
            self.changed.emit(float(new))

    def _type(self) -> None:
        hint = ""
        if self.minimum is not None and self.maximum is not None:
            hint = tr("Von {least} bis {most}", least=decimal(f"{self.minimum:g}"),
                      most=decimal(f"{self.maximum:g}"))
        self.keyboard.ask_number(self.title, self.value, self._typed, hint=hint,
                                 decimal=self.decimals > 0)

    def _typed(self, text: str) -> None:
        try:
            new = self._clamp(float(text))
        except ValueError:
            return
        if new != self.value:
            self.value = new
            self._show()
            self.changed.emit(float(new))


# -- switches ---------------------------------------------------------------------------
class Segments(QWidget):
    """A few fixed values side by side, each of them one tap away.

    Up to six values this beats a slider and a list: all of them are in
    view, and nothing has to be aimed at or opened first.
    """

    changed = Signal(object)

    def __init__(self, options: list[tuple[Any, str]], current: Any,
                 width: int = 58, height: int = 50) -> None:
        super().__init__()
        self.current = current
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.buttons: dict[Any, QPushButton] = {}
        for value, name in options:
            b = button(name, "segment")
            b.setMinimumWidth(width)
            b.setFixedHeight(height)
            b.clicked.connect(lambda _=False, v=value: self._pick(v))
            self.buttons[value] = b
            row.addWidget(b)
        self.set_value(current)

    def set_value(self, value: Any) -> None:
        self.current = value
        for key, b in self.buttons.items():
            set_on(b, key == value)

    def set_name(self, value: Any, name: str) -> None:
        self.buttons[value].setText(amp(name))

    def _pick(self, value: Any) -> None:
        if value != self.current:
            self.set_value(value)
            self.changed.emit(value)


class Toggle(QAbstractButton):
    """A line with a switch at its end; the whole line is tappable."""

    SWITCH_W, SWITCH_H = 62, 34

    def __init__(self, title: str, help_text: str, checked: bool) -> None:
        super().__init__()
        self.setCheckable(True)
        self.setChecked(bool(checked))
        self.title = title
        self.help_text = help_text
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def _heights(self, width: float) -> tuple[float, float, float]:
        """How wide the words may be, and how tall the name and the note get."""
        text_w = max(50.0, width - self.SWITCH_W - 32)
        flags = int(Qt.TextFlag.TextWordWrap)
        name = QFontMetricsF(theme.font(ROW_TITLE_PX)).boundingRect(
            QRectF(0, 0, text_w, 1000), flags, self.title).height()
        note = 0.0
        if self.help_text:
            note = 3 + QFontMetricsF(theme.font(ROW_HELP_PX)).boundingRect(
                QRectF(0, 0, text_w, 1000), flags, self.help_text).height()
        return text_w, name, note

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        _, name, note = self._heights(width)
        return math.ceil(max(self.SWITCH_H, name + note) + 2 * ROW_PAD)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(300, self.heightForWidth(300))

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        track = QRectF(self.width() - self.SWITCH_W, (self.height() - self.SWITCH_H) / 2,
                       self.SWITCH_W, self.SWITCH_H)
        on = self.isChecked()
        p.setOpacity(1.0 if self.isEnabled() else 0.4)
        p.setPen(Qt.PenStyle.NoPen)
        fill = theme.SAGE if on else LINE_2
        p.setBrush(theme.mix(fill, FG, 0.18) if self.isDown() else fill)
        p.drawRoundedRect(track, self.SWITCH_H / 2, self.SWITCH_H / 2)
        knob = QRectF(0, 0, self.SWITCH_H - 8, self.SWITCH_H - 8)
        knob.moveCenter(QPointF(track.right() - self.SWITCH_H / 2 if on
                                else track.left() + self.SWITCH_H / 2, track.center().y()))
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(knob)

        text_w, name, note = self._heights(self.width())
        top = (self.height() - name - note) / 2
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap)
        p.setPen(FG)
        p.setFont(theme.font(ROW_TITLE_PX))
        p.drawText(QRectF(0, top, text_w, name + 1), flags, self.title)
        if self.help_text:
            p.setPen(MUTED)
            p.setFont(theme.font(ROW_HELP_PX))
            p.drawText(QRectF(0, top + name + 3, text_w, note), flags, self.help_text)
        p.end()


# -- sliders ----------------------------------------------------------------------------
class SliderControl(QWidget):
    """Ein Regler mit Wert daneben. Belichtungszeit auf Wunsch logarithmisch."""

    changed = Signal(float)
    STEPS = 400
    #: What the figure at the end takes. The rest is the way the knob has.
    VALUE_W = 104
    #: How long the finger has to rest before the value goes out. Given to
    #: every start of the timer: a start with another time would stay.
    REST_MS = 350

    def __init__(self, spec: dict[str, Any], value: float | None) -> None:
        super().__init__()
        self.spec = spec
        self.minimum = float(spec["min"])
        self.maximum = float(spec["max"])
        self.step = float(spec.get("step", 1))
        self.log = bool(spec.get("log"))
        self.value = float(value) if value is not None else self.minimum
        self.pos = self._to_pos(self.value)
        self.dragging = False
        self.setMinimumHeight(52)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.emit_timer = QTimer(self)
        self.emit_timer.setSingleShot(True)
        self.emit_timer.timeout.connect(lambda: self.changed.emit(self.value))

    def set_value(self, value: float) -> None:
        # Not under the finger, and not over a value still on its way out.
        if self.dragging or self.emit_timer.isActive():
            return
        self.value = float(value)
        self.pos = self._to_pos(self.value)
        self.update()

    def _to_pos(self, value: float) -> int:
        value = max(self.minimum, min(self.maximum, value))
        if self.log:
            lo, hi = math.log(self.minimum), math.log(self.maximum)
            return round((math.log(value) - lo) / (hi - lo) * self.STEPS)
        return round((value - self.minimum) / (self.maximum - self.minimum) * self.STEPS)

    def _from_pos(self, pos: int) -> float:
        t = pos / self.STEPS
        if self.log:
            value = math.exp(math.log(self.minimum) + t * (math.log(self.maximum) - math.log(self.minimum)))
        else:
            value = self.minimum + t * (self.maximum - self.minimum)
        return round(value / self.step) * self.step

    def text(self) -> str:
        v = self.value
        if self.spec.get("unit"):
            return with_unit(round(v), self.spec["unit"])
        return decimal(f"{round(v * 100) / 100:g}")

    def _track(self) -> QRectF:
        return QRectF(16, self.height() / 2 - 4, self.width() - 32 - self.VALUE_W, 8)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.dragging = True
        self._drag(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag(event)
        self.dragging = False
        self.emit_timer.start(0)

    def _drag(self, event: QMouseEvent) -> None:
        track = self._track()
        t = max(0.0, min(1.0, (event.position().x() - track.left()) / max(1.0, track.width())))
        pos = round(t * self.STEPS)
        event.accept()
        if pos != self.pos:
            self.pos = pos
            self.value = self._from_pos(pos)
            self.update()
            self.emit_timer.start(self.REST_MS)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = self._track()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(LINE)
        p.drawRoundedRect(track, 4, 4)
        x = track.left() + track.width() * self.pos / self.STEPS
        p.setBrush(ACCENT)
        p.drawRoundedRect(QRectF(track.left(), track.top(), x - track.left(), 8), 4, 4)
        p.drawEllipse(QRectF(x - 15, self.height() / 2 - 15, 30, 30))
        p.setPen(FG)
        p.setFont(theme.font(15, weight=QFont.Weight.DemiBold))
        p.drawText(QRectF(self.width() - self.VALUE_W, 0, self.VALUE_W, self.height()),
                   int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), self.text())
        p.end()


class LevelControl(SliderControl):
    """A slider that says what is normal.

    A bare slider asks for a number nobody knows. This one has a range
    marked on its track, where the value usually lies or what the box
    measured, and minus and plus at its ends for one step at a time.
    """

    NAME_H, HELP_H, ROW_H, HINT_H = 24, 20, 52, 20
    STEP_W, VALUE_W = 54, 170

    def __init__(self, spec: dict[str, Any], value: float | None,
                 say: Callable[[float], str] | None = None) -> None:
        super().__init__(spec, value)
        #: The value in words, where the number would say nothing.
        self.say = say
        #: From, to, and the word for it. The same value twice is one mark.
        self.hint: tuple[float, float, str] | None = None
        if spec.get("normal"):
            self.hint = (*spec["normal"], tr("normal"))
        self.help = str(spec.get("help", ""))
        self.top = self.NAME_H + (self.HELP_H if self.help else 0) + 6
        self.setFixedHeight(self.top + self.ROW_H + self.HINT_H)
        self.minus = button("−", "step", lambda: self._nudge(-1))
        self.plus = button("+", "step", lambda: self._nudge(1))
        for b in (self.minus, self.plus):
            b.setParent(self)
            b.setAutoRepeat(True)
            b.setAutoRepeatDelay(450)
            b.setAutoRepeatInterval(110)

    def set_hint(self, low: float, high: float, word: str) -> None:
        if (low, high, word) != self.hint:
            self.hint = (low, high, word)
            self.update()

    def text(self) -> str:
        return self.say(self.value) if self.say else super().text()

    def _nudge(self, direction: int) -> None:
        if self.log:
            # Shorter and longer by the same share, not by the same amount:
            # one step at 1/30 s would be the whole way at 1/500 s.
            value = self.value * 2.0 ** (direction / 3)
        else:
            step = float(self.spec.get("nudge", self.step))
            value = round(self.value / step + direction) * step
        value = max(self.minimum, min(self.maximum, value))
        if value != self.value:
            self.value = value
            self.pos = self._to_pos(value)
            self.update()
            self.emit_timer.start(200)

    # -- geometry --------------------------------------------------------------------
    def resizeEvent(self, _event) -> None:  # noqa: N802
        for b, x in ((self.minus, 0), (self.plus, self.width() - self.STEP_W)):
            b.setGeometry(x, self.top, self.STEP_W, self.ROW_H)

    def _track(self) -> QRectF:
        side = self.STEP_W + 28
        return QRectF(side, self.top + self.ROW_H / 2 - 4, self.width() - 2 * side, 8)

    def _x(self, value: float) -> float:
        track = self._track()
        return track.left() + track.width() * self._to_pos(value) / self.STEPS

    # -- the finger ------------------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        # Only on the track. The name above it is there to be read, and a
        # finger resting on it must not throw the value across the scale.
        if abs(event.position().y() - self._track().center().y()) <= self.ROW_H / 2:
            super().mousePressEvent(event)
        else:
            event.ignore()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.dragging:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.dragging:
            super().mouseReleaseEvent(event)

    # -- painting --------------------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(FG)
        p.setFont(theme.font(ROW_TITLE_PX))
        p.drawText(QRectF(0, 0, self.width() - self.VALUE_W, self.NAME_H),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   self.spec["label"])
        p.setFont(theme.font(ROW_TITLE_PX, weight=QFont.Weight.DemiBold))
        p.drawText(QRectF(self.width() - self.VALUE_W, 0, self.VALUE_W, self.NAME_H),
                   int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), self.text())
        if self.help:
            p.setPen(MUTED)
            p.setFont(theme.font(ROW_HELP_PX))
            p.drawText(QRectF(0, self.NAME_H, self.width(), self.HELP_H),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       self.help)
        track = self._track()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(LINE)
        p.drawRoundedRect(track, 4, 4)
        if self.hint is not None:
            self._paint_hint(p, track)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ACCENT)
        p.drawEllipse(QPointF(self._x(self.value), track.center().y()), 16, 16)
        p.end()

    def _paint_hint(self, p: QPainter, track: QRectF) -> None:
        """The usual range on the track, and its name underneath."""
        low, high, word = self.hint
        left, right = self._x(low), self._x(high)
        p.setBrush(theme.SAGE)
        if right - left < 6:
            p.drawRoundedRect(QRectF((left + right) / 2 - 3, track.center().y() - 13, 6, 26),
                              3, 3)
        else:
            p.drawRoundedRect(QRectF(left, track.top(), right - left, 8), 4, 4)
        name = theme.font(13)
        width = QFontMetricsF(name).horizontalAdvance(word) + 4
        x = max(track.left(), min(track.right() - width, (left + right - width) / 2))
        p.setPen(OK)
        p.setFont(name)
        p.drawText(QRectF(x, self.top + self.ROW_H - 2, width, self.HINT_H),
                   int(Qt.AlignmentFlag.AlignCenter), word)


# -- headings and states ----------------------------------------------------------------
def step_head(number: int, title: str) -> QWidget:
    """The head of one step of several, with its number in a circle."""
    wrap = QWidget()
    row = QHBoxLayout(wrap)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
    circle = label(str(number), "stepNumber")
    circle.setFixedSize(32, 32)
    circle.setAlignment(Qt.AlignmentFlag.AlignCenter)
    row.addWidget(circle)
    row.addWidget(label(title, "stepTitle"), 1)
    return wrap


class StateLine(QWidget):
    """A coloured dot and one sentence about how things stand."""

    DOT = 14

    def __init__(self, text: str = "", colour: QColor | None = None) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.dot = QFrame()
        self.dot.setFixedSize(self.DOT, self.DOT)
        row.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.words = label("", "state", wrap=True)
        row.addWidget(self.words, 1)
        self.say(text, colour or FAINT)

    def say(self, text: str, colour: QColor) -> None:
        self.words.setText(text)
        self.dot.setStyleSheet(f"background: {colour.name()}; border-radius: {self.DOT // 2}px;")


class TabStrip(QWidget):
    """A few words side by side, one for each part of a page."""

    picked = Signal(int)

    def __init__(self, names: tuple[str, ...]) -> None:
        super().__init__()
        self.setFixedHeight(54)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.buttons: list[QPushButton] = []
        for i, name in enumerate(names):
            b = button(name, "quiet", lambda k=i: self.picked.emit(k))
            b.setFixedHeight(54)
            self.buttons.append(b)
            row.addWidget(b, 1)
        self.set_index(0)

    def set_index(self, index: int) -> None:
        for i, b in enumerate(self.buttons):
            set_on(b, i == index)


# -- text -------------------------------------------------------------------------------
class TextControl(QPushButton):
    """Shows a text; a tap opens the keyboard. Several lines, if they are allowed."""

    changed = Signal(str)
    #: Tall enough for this many lines. What does not fit is only hinted at.
    SHOWN_LINES, TALL = 3, 82

    def __init__(self, keyboard, title: str, value: str, placeholder: str = "",
                 secret: bool = False, hint: str = "", lines: int = 1) -> None:
        super().__init__()
        self.setObjectName("input")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.keyboard = keyboard
        self.title = title
        self.value = value or ""
        self.placeholder = placeholder
        self.secret = secret
        self.hint = hint
        self.lines = lines
        if lines > 1:
            self.setFixedHeight(self.TALL)
        else:
            self.setMinimumHeight(48)
        self.clicked.connect(self.open)
        self._show()

    def set_value(self, value: str) -> None:
        self.value = value or ""
        self._show()

    def _show(self) -> None:
        text = self.value or self.placeholder
        sheet = "" if self.value else f"color: {FAINT.name()};"
        if self.lines > 1:
            rows = text.split("\n")
            if len(rows) > self.SHOWN_LINES:
                rows = rows[:self.SHOWN_LINES]
                rows[-1] += " …"
            fm = QFontMetricsF(theme.font(16))
            text = "\n".join(fm.elidedText(row, Qt.TextElideMode.ElideRight, self.width() - 32)
                             for row in rows)
            sheet += " padding: 4px 14px;"
        self.setText(amp(text))
        self.setStyleSheet(sheet)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.lines > 1:
            self._show()

    def open(self) -> None:
        # A secret is never pre-filled: the mask is not the key.
        start = "" if self.secret else self.value
        self.keyboard.ask_text(self.title, start, self._typed, hint=self.hint,
                               secret=self.secret, lines=self.lines)

    def _typed(self, text: str) -> None:
        text = text.strip() if self.secret or self.lines > 1 else text
        if self.secret and not text:
            return
        if text != self.value:
            self.value = text
            self._show()
            self.changed.emit(text)


# -- choosing ---------------------------------------------------------------------------
class ChoiceControl(QPushButton):
    """Shows the choice; a tap opens a large list.

    As wide as its longest entry and no wider. Stretched over the page it
    was one long empty box with a word at its left end.
    """

    changed = Signal(str)
    PAD, ARROW_W = 16, 46
    MIN_W, MAX_W = 200, 520

    def __init__(self, chooser, title: str, options: list[tuple[str, str]], current: str) -> None:
        super().__init__()
        self.setObjectName("choice")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.chooser = chooser
        self.title = title
        self.options = options
        self.current = current
        # Two pixels more than the letters need. Umlauts and the tail of a g
        # reach right to the edge of the line box, and the box was exactly as
        # tall as that: the top and bottom row of pixels of every event name
        # were shaved off.
        self.setMinimumHeight(52)
        self.clicked.connect(lambda: self.chooser.ask(self.title, self.options, self.current,
                                                      self._chosen))
        self._show()

    def set_options(self, options: list[tuple[str, str]], current: str) -> None:
        self.options, self.current = options, current
        self._show()

    def _show(self) -> None:
        names = dict(self.options)
        text = names.get(self.current) or tr("bitte wählen")
        masse = QFontMetricsF(theme.font(16))
        rand = self.PAD + self.ARROW_W + 4
        breit = max(masse.horizontalAdvance(str(n)) for n in [text, *names.values()])
        self.setFixedWidth(math.ceil(max(self.MIN_W, min(self.MAX_W, breit + rand))))
        self.setText(amp(masse.elidedText(str(text), Qt.TextElideMode.ElideRight,
                                          self.width() - rand)))

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        # The arrow is drawn and not part of the text, so that it always sits
        # at the right end, whatever the name before it.
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(MUTED, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        x, y = self.width() - self.ARROW_W / 2 - 2, self.height() / 2
        p.drawPolyline([QPointF(x - 6, y - 3), QPointF(x, y + 3), QPointF(x + 6, y - 3)])
        p.end()

    def _chosen(self, value: str) -> None:
        if value != self.current:
            self.current = value
            self._show()
            self.changed.emit(value)


# -- lettering --------------------------------------------------------------------------
def _in_face(font: str, text: str, size: tuple[int, int], colour: str) -> QImage:
    """A few words in one of the faces of the sheet, set by the printing code."""
    from booth.captions import sample  # noqa: PLC0415

    picture = sample(font, text, size, colour)
    return for_screen(QImage(picture.tobytes(), *size, size[0] * 4,
                             QImage.Format.Format_RGBA8888))


class _Lettered(QAbstractButton):
    """A button that shows a few words in one of the faces.

    They are set by somebody else, because the face has to come off the memory
    card first, and are there a moment later. The whole choice at once held the
    screen for almost two seconds.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.picture = QPixmap()
        self.asked: tuple = ()

    def letter(self, *words) -> None:
        """What _in_face() is to set: the face, the words, the size and the colour."""
        self.asked = words
        fetcher().fetch((self, words), lambda: _in_face(*words),
                        lambda image: self._lettered(words, image))

    def _lettered(self, words: tuple, image: QImage | None) -> None:
        if image is not None and words == self.asked and isValid(self):
            self.picture = QPixmap.fromImage(image)
            self.update()


class FontControl(_Lettered):
    """The face of the lettering, written in itself. A tap opens all of them."""

    changed = Signal(str)
    W, H = 236, 50

    def __init__(self, chooser: "FontChooser", fonts: list[tuple[str, str]],
                 sample_text: Callable[[], str]) -> None:
        super().__init__()
        self.chooser = chooser
        self.fonts = fonts
        self.sample_text = sample_text
        self.current = ""
        self.setFixedSize(self.W, self.H)
        self.clicked.connect(lambda: self.chooser.ask(self.fonts, self.current,
                                                      self.sample_text(), self._chosen))

    def set_value(self, font: str) -> None:
        if font != self.current:
            self.current = font
            self.letter(font, dict(self.fonts).get(font, font), (176, 46), FG.name())

    def _chosen(self, font: str) -> None:
        if font != self.current:
            self.set_value(font)
            self.changed.emit(font)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(theme.AMBER if self.isDown() else LINE_2, 1))
        p.setBrush(CARD)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 8, 8)
        p.setOpacity(1.0 if self.isEnabled() else 0.4)
        p.drawPixmap(12, 2, self.picture)
        p.setPen(QPen(MUTED, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        x, y = self.width() - 25, self.height() / 2
        p.drawPolyline([QPointF(x - 6, y - 3), QPointF(x, y + 3), QPointF(x + 6, y - 3)])
        p.end()


class FontTile(_Lettered):
    """One face: the host's own words in it, and what it is called."""

    W, H = 384, 146

    def __init__(self, font: str, name: str, text: str, on: bool) -> None:
        super().__init__()
        self.font_id, self.name, self.on = font, name, on
        self.setFixedSize(self.W, self.H)
        self.letter(font, text, (self.W - 32, self.H - 44), FG.name())

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(theme.AMBER if self.on else LINE_2, 3 if self.on else 1))
        p.setBrush(theme.PRESSED if self.isDown() else CARD)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), 10, 10)
        p.drawPixmap(16, 6, self.picture)
        p.setPen(MUTED)
        p.setFont(theme.font(15))
        p.drawText(QRectF(0, self.H - 40, self.W, 28), int(Qt.AlignmentFlag.AlignCenter),
                   self.name)
        p.end()


class AlignControl(QWidget):
    """Left, middle, right: three buttons with the lines of a text on them."""

    changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.current = ""
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.buttons = {side: _AlignButton(side) for side in ("left", "center", "right")}
        for side, b in self.buttons.items():
            b.clicked.connect(lambda _=False, v=side: self._pick(v))
            row.addWidget(b)
        self.setFixedWidth(3 * _AlignButton.W + 2 * 8)

    def set_value(self, side: str) -> None:
        self.current = side
        for key, b in self.buttons.items():
            b.on = key == side
            b.update()

    def _pick(self, side: str) -> None:
        # Again on the same one is no mistake: it takes back a push sideways.
        self.set_value(side)
        self.changed.emit(side)


class _AlignButton(QAbstractButton):
    W, H = 66, 50
    #: Four lines of text, as shares of the widest.
    LINES = (1.0, 0.62, 0.86, 0.5)

    def __init__(self, side: str) -> None:
        super().__init__()
        self.side, self.on = side, False
        self.setFixedSize(self.W, self.H)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        there = self.isEnabled()
        fill = (ACCENT if there else FAINT) if self.on else theme.PRESSED if self.isDown() else CARD
        p.setPen(QPen(fill if self.on else LINE_2 if there else LINE, 1))
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 9, 9)
        p.setPen(QPen(theme.INK_2 if self.on else FG if there else FAINT, 3,
                      Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        full = 28.0
        for i, share in enumerate(self.LINES):
            free = full * (1 - share)
            x = (self.W - full) / 2 + {"left": 0.0, "center": free / 2, "right": free}[self.side]
            y = self.H / 2 - 11 + i * 7.4
            p.drawLine(QPointF(x, y), QPointF(x + full * share, y))
        p.end()


def touch_scrolling(area: QScrollArea) -> None:
    """Swiping scrolls like a tablet, with no overshoot past the edge.

    Qt's defaults are made for a mouse and feel sluggish under a finger: a
    firm swipe barely moves, because velocity is capped at 0.635 m/s, and
    whatever is moving comes to a stop again quickly. The values below are
    the adjustments for that - each explained on its own, so it is clear
    which way to turn it when it still does not feel right.
    """
    M = QScrollerProperties.ScrollMetric
    viewport = area.viewport()
    QScroller.grabGesture(viewport, QScroller.ScrollerGestureType.TouchGesture)
    scroller = QScroller.scroller(viewport)
    props = scroller.scrollerProperties()
    off = QScrollerProperties.OvershootPolicy.OvershootAlwaysOff
    props.setScrollMetric(M.VerticalOvershootPolicy, off)
    props.setScrollMetric(M.HorizontalOvershootPolicy, off)
    # Where a tap turns into a drag. Small, so the page follows the very
    # first millimetre. Smaller still and a tap starts to slide.
    props.setScrollMetric(M.DragStartDistance, 0.002)
    # How fast a swipe is allowed to get. Qt caps it at 0.635, which is
    # the main reason it feels weak. Larger = flies further.
    props.setScrollMetric(M.MaximumVelocity, 1.4)
    # How hard the momentum is braked. Smaller = longer glide.
    props.setScrollMetric(M.DecelerationFactor, 0.08)
    # How sluggishly velocity is measured. Smaller = the page picks up
    # momentum faster, but reacts more jitterily.
    props.setScrollMetric(M.DragVelocitySmoothingFactor, 0.6)
    # Below this a swipe counts as a tap and nothing flies at all.
    props.setScrollMetric(M.MinimumVelocity, 0.05)
    # Snap a diagonal swipe onto the stronger axis. Without it a long
    # list drifts sideways while being dragged.
    props.setScrollMetric(M.AxisLockThreshold, 0.7)
    props.setScrollMetric(M.FrameRate, QScrollerProperties.FrameRates.Fps60)
    scroller.setScrollerProperties(props)


def clear(box: QLayout) -> None:
    """Take everything out of a layout, and out of the rows inside it as well.

    What is left in a row stays where it was, under whatever comes next, and
    nobody sees it: every look at the colours once left fifty dots behind.
    """
    while box.count():
        item = box.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()
        elif item.layout() is not None:
            clear(item.layout())
            item.layout().deleteLater()


class ChooserOverlay(QWidget):
    """A list to pick from, big enough for a fingertip.

    The list scrolls. It used to squeeze every row into the height of the
    window instead, and with a dozen events in the account that left each
    row a few pixels short of its own letters: the tops and the tails were
    shaved off every name. A row now keeps its height and the list moves.
    """

    #: One row, tall enough for a fingertip and for the letters inside it.
    ROW_H = 74
    #: Under the last row, so that the round corners of the panel stay round.
    FOOT = 12

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setGeometry(0, 0, theme.STAGE_W, theme.STAGE_H)
        self.panel = QFrame(self)
        self.panel.setObjectName("card")
        aussen = QVBoxLayout(self.panel)
        aussen.setContentsMargins(0, 0, 0, self.FOOT)
        aussen.setSpacing(0)
        self.head = label("", "label")
        self.head.setStyleSheet("font-size: 22px; font-weight: 600; padding: 24px 28px 18px;")
        aussen.addWidget(self.head)
        self.scroll = QScrollArea(self.panel)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        innen = QWidget()
        self.box = QVBoxLayout(innen)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(0)
        self.scroll.setWidget(innen)
        aussen.addWidget(self.scroll, 1)
        touch_scrolling(self.scroll)
        self.on_done: Callable[[str], None] | None = None
        self.hide()

    def ask(self, title: str, options: list[tuple[str, str]], current: str,
            on_done: Callable[[str], None]) -> None:
        clear(self.box)
        self.head.setText(title)
        gewaehlt = None
        for value, name in options:
            row = button(name, "row")
            row.setFixedHeight(self.ROW_H)
            set_on(row, value == current)
            if value == current:
                gewaehlt = row
            row.clicked.connect(lambda _=False, v=value: self._pick(v))
            self.box.addWidget(row)
        cancel = button(tr("Abbrechen"), "row")
        cancel.setFixedHeight(self.ROW_H)
        cancel.setStyleSheet(f"color: {MUTED.name()};")
        cancel.clicked.connect(lambda: self._pick(None))
        self.box.addWidget(cancel)
        self.box.addStretch(1)
        self.on_done = on_done
        kopf = self.head.sizeHint().height()
        # The 2 are the hairlines around the panel. Without them the list was
        # that much too tall for it, and came with a scroll bar.
        height = min(theme.STAGE_H - 100,
                     kopf + self.ROW_H * (len(options) + 1) + self.FOOT + 2)
        self.panel.setGeometry((theme.STAGE_W - 720) // 2, (theme.STAGE_H - height) // 2, 720, height)
        self.raise_()
        self.show()
        # The one already chosen, in view. With a dozen events the stored one
        # is as likely to be at the bottom as at the top, and a list that
        # opens on a stranger says nothing about where you are.
        self.scroll.verticalScrollBar().setValue(0)
        if gewaehlt is not None:
            QTimer.singleShot(0, lambda: self.scroll.ensureWidgetVisible(gewaehlt, 0, 40))

    def _pick(self, value: str | None) -> None:
        self.hide()
        callback, self.on_done = self.on_done, None
        if value is not None and callback is not None:
            callback(value)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self.panel.geometry().contains(event.position().toPoint()):
            self._pick(None)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        event.accept()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(16, 24, 40, 120))
        p.end()


class FontChooser(QWidget):
    """All faces at once, each with the host's own words written in it.

    A list of names was a guess: nobody knows what "Bookman" looks like on
    the sheet, and trying them out took two taps and a wait for each.
    """

    COLUMNS, GAP, PAD = 4, 14, 28

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setGeometry(0, 0, theme.STAGE_W, theme.STAGE_H)
        self.panel = QFrame(self)
        self.panel.setObjectName("card")
        self.tiles: list[FontTile] = []
        self.on_done: Callable[[str], None] | None = None
        self.hide()

    def ask(self, fonts: list[tuple[str, str]], current: str, text: str,
            on_done: Callable[[str], None]) -> None:
        for child in self.panel.findChildren(QWidget):
            child.deleteLater()
        self.on_done = on_done
        rows = math.ceil(len(fonts) / self.COLUMNS)
        width = self.COLUMNS * (FontTile.W + self.GAP) - self.GAP + 2 * self.PAD
        height = 78 + rows * (FontTile.H + self.GAP) + 50 + self.PAD
        head = label(tr("Schrift", about="font"))
        head.setStyleSheet("font-size: 22px; font-weight: 600;")
        head.setParent(self.panel)
        head.setGeometry(self.PAD, 22, 600, 36)
        self.tiles = []
        for i, (font, name) in enumerate(fonts):
            tile = FontTile(font, name, text, font == current)
            tile.setParent(self.panel)
            tile.move(self.PAD + i % self.COLUMNS * (FontTile.W + self.GAP),
                      78 + i // self.COLUMNS * (FontTile.H + self.GAP))
            tile.clicked.connect(lambda _=False, f=font: self._pick(f))
            self.tiles.append(tile)
        cancel = button(tr("Abbrechen"), "quiet", lambda: self._pick(None))
        cancel.setParent(self.panel)
        cancel.setGeometry(width - self.PAD - 170, height - self.PAD - 50, 170, 50)
        for child in (head, cancel, *self.tiles):
            child.show()
        self.panel.setGeometry((theme.STAGE_W - width) // 2, (theme.STAGE_H - height) // 2,
                               width, height)
        self.raise_()
        self.show()

    def _pick(self, font: str | None) -> None:
        self.hide()
        callback, self.on_done = self.on_done, None
        if font is not None and callback is not None:
            callback(font)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self.panel.geometry().contains(event.position().toPoint()):
            self._pick(None)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        event.accept()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(16, 24, 40, 120))
        p.end()


class ConfirmOverlay(QWidget):
    """A question with two buttons.

    The button that does something sits on the right, and it is red where
    that cannot be undone; there is always a cancel next to it. A tap beside
    the panel only puts the question away - on a touchscreen that is the
    commonest way of dismissing one.
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setGeometry(0, 0, theme.STAGE_W, theme.STAGE_H)
        self.panel = QFrame(self)
        self.panel.setObjectName("card")
        self.box = QVBoxLayout(self.panel)
        self.box.setContentsMargins(34, 30, 34, 26)
        self.box.setSpacing(0)
        self.hide()

    def ask(self, title: str, text: str, confirm: str,
            on_confirm: Callable[[], None], cancel: str = "",
            on_cancel: Callable[[], None] | None = None, danger: bool = True) -> None:
        clear(self.box)
        head = label(title, "label")
        head.setStyleSheet("font-size: 24px; font-weight: 700;")
        self.box.addWidget(head)
        self.box.addSpacing(14)
        body = label(text, "sub", wrap=True)
        body.setStyleSheet("font-size: 17px;")
        self.box.addWidget(body)
        self.box.addSpacing(28)
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        line.addStretch(1)
        line.addWidget(button(cancel or tr("Abbrechen"), "quiet",
                              lambda: self._close(on_cancel)))
        ja = button(confirm, "action", lambda: self._close(on_confirm))
        if danger:
            ja.setStyleSheet(f"background: {theme.ERR.name()}; "
                             f"color: {theme.on(theme.ERR).name()}; font-weight: 700;")
        line.addWidget(ja)
        self.box.addWidget(row)

        breite = 760
        self.panel.setFixedWidth(breite)
        # For this width. What sizeHint() says is for a width of its own, and
        # cuts a longer text off.
        hoehe = max(240, self.box.totalHeightForWidth(breite))
        self.panel.setGeometry((theme.STAGE_W - breite) // 2,
                               (theme.STAGE_H - hoehe) // 2, breite, hoehe)
        self.raise_()
        self.show()

    def _close(self, callback: Callable[[], None] | None) -> None:
        self.hide()
        if callback is not None:
            callback()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self.panel.geometry().contains(event.position().toPoint()):
            self._close(None)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        event.accept()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(16, 24, 40, 120))
        p.end()


# -- tiles ------------------------------------------------------------------------------
#: How big the check in the corner of a format tile is. A fingertip needs
#: about this much, and it has to be hit without catching the tile below it.
CHECK_PX = 52


class LayoutTile(QAbstractButton):
    """The layout as a sketch, in the sheet's true proportions.

    It answers two questions, and keeping them apart is the whole point.
    Tapping the tile means "this is the sheet I want to design": it shows up
    big in the preview, and caption, background and size work on it. Tapping
    the check in its corner means "the guests may choose this format" on the
    start screen.

    Both used to be the same tap, which made designing a format impossible
    without also handing it to the guests - and the preview stayed on
    whichever format happened to be first.
    """

    #: The check in the corner was tapped, not the tile.
    check_clicked = Signal()

    def __init__(self, layout: dict[str, Any]) -> None:
        super().__init__()
        self.layout_data = layout
        self.selected = False      # is being designed: the ring
        self.released = False      # the guests may choose it: the check
        self._press_check = False
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(304)

    def set_layout(self, layout: dict[str, Any]) -> None:
        self.layout_data = layout
        self.update()

    def set_selected(self, on: bool) -> None:
        self.selected = on
        self.update()

    def set_released(self, on: bool) -> None:
        self.released = on
        self.update()

    def _check_rect(self) -> QRectF:
        rect = QRectF(self.rect())
        return QRectF(rect.right() - CHECK_PX - 10, rect.top() + 10, CHECK_PX, CHECK_PX)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Route the press: the corner belongs to the check, the rest to the tile."""
        self._press_check = self._check_rect().adjusted(-8, -8, 8, 8).contains(event.position())
        if self._press_check:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._press_check:
            self._press_check = False
            if self._check_rect().adjusted(-8, -8, 8, 8).contains(event.position()):
                self.check_clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(31, 41, 55, 20))
            p.drawRoundedRect(rect, 13, 13)
            rect = rect.adjusted(3, 3, -3, -3)
        p.setPen(QPen(theme.AMBER, 3) if self.selected else QPen(LINE, 2))
        if self.isDown():
            p.setBrush(theme.PRESSED)
        else:
            p.setBrush(theme.INK_3 if self.selected else CARD)
        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 11, 11)
        inner = rect.adjusted(12, 12, -12, -12)
        thumb = QRectF(inner.left(), inner.top(), inner.width(), inner.width() / 1.5)
        if thumb.height() > inner.height() - 64:
            thumb.setHeight(inner.height() - 64)
            thumb.setWidth(thumb.height() * 1.5)
        # Deliberately outside the palette: this little thumbnail shows a sheet
        # of photo paper with pictures on it, not part of the interface. Paper
        # stays paper-coloured whichever scheme the screen is set to.
        p.setPen(QPen(LINE, 1))
        p.setBrush(QColor("#EFEBE1"))
        p.drawRoundedRect(thumb, 5, 5)
        frame_colour = QColor("#41506A") if self.selected else QColor("#8C97A6")
        p.setPen(Qt.PenStyle.NoPen)
        for f in self.layout_data.get("frames") or []:
            p.setBrush(frame_colour)
            p.drawRoundedRect(QRectF(thumb.left() + f[0] * thumb.width(), thumb.top() + f[1] * thumb.height(),
                                     f[2] * thumb.width(), f[3] * thumb.height()), 2, 2)
        t = self.layout_data.get("text_area")
        if t:
            area = QRectF(thumb.left() + t[0] * thumb.width(), thumb.top() + t[1] * thumb.height(),
                          t[2] * thumb.width(), t[3] * thumb.height())
            p.setBrush(QColor("#5B6472"))
            for i, share in enumerate((0.56, 0.34)):
                w = area.width() * share
                p.drawRoundedRect(QRectF(area.center().x() - w / 2, area.center().y() - 4 + i * 6, w, 2), 1, 1)
        y = thumb.bottom() + 8
        p.setPen(FG)
        name_font = theme.font(13.5, weight=QFont.Weight.DemiBold)
        p.setFont(name_font)
        name_rect = QFontMetricsF(name_font).boundingRect(
            QRectF(inner.left(), y, inner.width(), 60), int(Qt.TextFlag.TextWordWrap),
            self.layout_data.get("name", ""))
        p.drawText(QRectF(inner.left(), y, inner.width(), name_rect.height()),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap),
                   self.layout_data.get("name", ""))
        shots = int(self.layout_data.get("shots", 1))
        p.setPen(MUTED)
        p.setFont(theme.font(12))
        p.drawText(QRectF(inner.left(), y + name_rect.height() + 1, inner.width(), 18),
                   Qt.AlignmentFlag.AlignLeft, plural(shots, "{n} Bild", "{n} Bilder"))

        box = self._check_rect()
        p.setPen(QPen(CARD, 4))
        p.setBrush(theme.SAGE if self.released else CARD)
        p.drawEllipse(box)
        if self.released:
            p.setPen(QPen(theme.SAGE_TEXT, 4.5, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(box.left() + box.width() * .28, box.top() + box.height() * .52),
                       QPointF(box.left() + box.width() * .44, box.top() + box.height() * .70))
            p.drawLine(QPointF(box.left() + box.width() * .44, box.top() + box.height() * .70),
                       QPointF(box.left() + box.width() * .74, box.top() + box.height() * .32))
        else:
            p.setPen(QPen(LINE_2, 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(box.adjusted(2, 2, -2, -2))
        p.end()


class SwatchTile(QAbstractButton):
    def __init__(self, bg: dict[str, Any]) -> None:
        super().__init__()
        self.bg = bg
        self.selected = False
        self.pixmap: QPixmap | None = None
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(112)

    def set_selected(self, on: bool) -> None:
        self.selected = on
        self.update()

    def set_pixmap(self, pixmap: QPixmap) -> None:
        self.pixmap = pixmap
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(ACCENT if self.selected else LINE, 2))
        p.setBrush(CARD if not self.isDown() else theme.PRESSED)
        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 10, 10)
        chip_h = rect.height() - 16 - 7 - 18
        chip = QRectF(rect.center().x() - chip_h * 0.75, rect.top() + 8, chip_h * 1.5, chip_h)
        p.setPen(QPen(LINE, 1))
        p.setBrush(QColor(self.bg.get("base", "#FFFFFF")))
        p.drawRoundedRect(chip, 5, 5)
        if self.pixmap is not None and not self.pixmap.isNull():
            from PySide6.QtGui import QPainterPath  # noqa: PLC0415
            path = QPainterPath()
            path.addRoundedRect(chip, 5, 5)
            p.setClipPath(path)
            p.drawPixmap(chip, self.pixmap, QRectF(self.pixmap.rect()))
            p.setClipping(False)
        p.setPen(MUTED)
        small = theme.font(11.5)
        p.setFont(small)
        text = QFontMetricsF(small).elidedText(self.bg.get("name", ""), Qt.TextElideMode.ElideRight,
                                               rect.width() - 8)
        p.drawText(QRectF(rect.left(), chip.bottom() + 5, rect.width(), 20),
                   Qt.AlignmentFlag.AlignCenter, text)
        p.end()


class ChoiceTile(QAbstractButton):
    """One finished template: this design in this arrangement, or one scene.

    The editor used to have two gestures on one tile, a tap to design it and
    a tick to release it, and nobody could tell them apart. Here there is
    one: tapping shows the template in the preview and releases it. Tapping
    the one in the preview again takes it back.

    Two marks, for two different things. The amber ring is the template in
    the preview, the same ring the guests see around the one they chose. The
    check says that the guests have it in their row.
    """

    #: Four of them and three gaps of 14 are exactly as wide as the buttons
    #: above the catalogue.
    W, H = 200, 160
    NAME_H = 26

    def __init__(self, design: dict[str, Any], layout: dict[str, Any],
                 scene: str = "") -> None:
        super().__init__()
        self.design = design
        self.layout_data = layout
        #: Set when this tile is a scene. A scene is a whole template on its
        #: own, so it has no design to pair with.
        self.scene = scene
        self.released = False
        self.shown = False
        self.pixmap: QPixmap | None = None
        self.tone = QColor(design.get("base", "#FFFFFF"))
        #: When the finger came down on it last.
        self.pressed_s = 0.0
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(self.W, self.H)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.pressed_s = finger_time(event)
        super().mousePressEvent(event)

    @property
    def key(self) -> tuple[str, str]:
        if self.scene:
            return "scene", self.scene
        return str(self.design.get("id", "")), str(self.layout_data.get("id", ""))

    def set_released(self, on: bool) -> None:
        if on != self.released:
            self.released = on
            self.update()

    def set_shown(self, on: bool) -> None:
        if on != self.shown:
            self.shown = on
            self.update()

    def set_pixmap(self, pixmap: QPixmap) -> None:
        self.pixmap = pixmap
        if not self.scene and not pixmap.isNull():
            self.tone = theme.tone_of(pixmap)
        self.update()

    # -- painting ----------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        p.setPen(QPen(theme.AMBER, 4) if self.shown
                 else QPen(ACCENT if self.released else LINE, 2))
        p.setBrush(theme.PRESSED if self.isDown() else CARD)
        p.drawRoundedRect(rect, 11, 11)

        innen = rect.adjusted(10, 9, -10, -(self.NAME_H + 2))
        blatt = QRectF(innen.left(), innen.top(), innen.width(), innen.width() / 1.5)
        if blatt.height() > innen.height():
            blatt.setHeight(innen.height())
            blatt.setWidth(blatt.height() * 1.5)
        blatt.moveCenter(innen.center())
        p.setPen(QPen(LINE, 1))
        p.setBrush(QColor(self.design.get("base", "#FFFFFF")))
        p.drawRoundedRect(blatt, 4, 4)

        weg = QPainterPath()
        weg.addRoundedRect(blatt, 4, 4)
        p.save()
        p.setClipPath(weg)
        dunkel = theme.is_dark(self.tone)
        if self.scene:
            # The small picture of a scene shows a grey stand-in in every
            # place already, behind whatever the artist drew in front of it.
            # Only the numbers are missing.
            self._artwork(p, blatt)
            self._openings(p, blatt, dunkel, filled=self.pixmap is None)
        else:
            self._artwork(p, blatt)
            self._openings(p, blatt, dunkel)
            self._caption_lines(p, blatt, dunkel)
        p.restore()

        self._tick(p, rect)
        self._name(p, rect, blatt)
        p.end()

    def _artwork(self, p: QPainter, blatt: QRectF) -> None:
        if self.pixmap is not None and not self.pixmap.isNull():
            p.drawPixmap(blatt, self.pixmap, QRectF(self.pixmap.rect()))

    def _openings(self, p: QPainter, blatt: QRectF, dunkel: bool,
                  filled: bool = True) -> None:
        """Where the pictures go, numbered and tilted as they will be."""
        fuellung = theme.place_on(self.tone)
        winkel = self.layout_data.get("angles") or []
        for i, f in enumerate(self.layout_data.get("frames") or []):
            kasten = QRectF(blatt.left() + f[0] * blatt.width(),
                            blatt.top() + f[1] * blatt.height(),
                            f[2] * blatt.width(), f[3] * blatt.height())
            dreh = float(winkel[i]) if i < len(winkel) else 0.0
            p.save()
            if dreh:
                # A scene tilts its openings, and a tile that showed them
                # square would promise a sheet the printer never makes.
                p.translate(kasten.center())
                p.rotate(-dreh)
                kasten = QRectF(-kasten.width() / 2, -kasten.height() / 2,
                                kasten.width(), kasten.height())
            if filled:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fuellung)
                p.drawRoundedRect(kasten, 2, 2)
            # Numbered, so it is visible in which order the shots land.
            if min(kasten.width(), kasten.height()) >= 15:
                p.setPen(QColor("#2A2724") if dunkel else QColor("#4A443B"))
                p.setFont(theme.font(min(13.0, kasten.height() * 0.46), bold=True))
                p.drawText(kasten, int(Qt.AlignmentFlag.AlignCenter), str(i + 1))
            p.restore()

    def _caption_lines(self, p: QPainter, blatt: QRectF, dunkel: bool) -> None:
        bereich = self.layout_data.get("text_area")
        if not bereich:
            return
        feld = QRectF(blatt.left() + bereich[0] * blatt.width(),
                      blatt.top() + bereich[1] * blatt.height(),
                      bereich[2] * blatt.width(), bereich[3] * blatt.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 90) if dunkel else QColor(0, 0, 0, 60))
        for i, anteil in enumerate((0.56, 0.34)):
            breit = feld.width() * anteil
            p.drawRoundedRect(QRectF(feld.center().x() - breit / 2,
                                     feld.center().y() - 2.5 + i * 4.5, breit, 1.8), 1, 1)

    def _tick(self, p: QPainter, rect: QRectF) -> None:
        """So that "released" survives a glance that misses the ring."""
        if not self.released:
            return
        haken = QRectF(rect.right() - 29, rect.top() + 7, 22, 22)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ACCENT)
        p.drawEllipse(haken)
        p.setPen(QPen(CARD, 2.4, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        weg = QPainterPath()
        weg.moveTo(haken.left() + 6.0, haken.center().y())
        weg.lineTo(haken.center().x() - 0.8, haken.bottom() - 6.6)
        weg.lineTo(haken.right() - 5.2, haken.top() + 7.0)
        p.drawPath(weg)

    def _name(self, p: QPainter, rect: QRectF, blatt: QRectF) -> None:
        p.setPen(theme.BONE if self.released else MUTED)
        schrift = theme.font(13, bold=self.released)
        p.setFont(schrift)
        text = QFontMetricsF(schrift).elidedText(
            str(self.design.get("name", "")), Qt.TextElideMode.ElideRight, rect.width() - 14)
        p.drawText(QRectF(rect.left(), blatt.bottom() + 2, rect.width(),
                          rect.bottom() - blatt.bottom() - 3),
                   int(Qt.AlignmentFlag.AlignCenter), text)


class ColourDot(QAbstractButton):
    def __init__(self, colour: str, name: str, size: int = 52) -> None:
        super().__init__()
        self.colour = colour
        self.name = name
        self.selected = False
        self.setFixedSize(size, size)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_selected(self, on: bool) -> None:
        self.selected = on
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1.0 if self.isEnabled() else 0.35)
        rect = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        if self.selected:
            p.setPen(QPen(theme.AMBER, 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5))
        p.setPen(QPen(LINE_2, 1))
        p.setBrush(QColor(self.colour))
        p.drawEllipse(rect.adjusted(3, 3, -3, -3))
        p.end()


class MoreColoursDot(ColourDot):
    """The way to all the others. Wears the colour that came from there."""

    def __init__(self) -> None:
        super().__init__("", "any other")

    def set_colour(self, colour: str) -> None:
        """The colour in use if it is none of the usual ones, else nothing."""
        self.colour = colour
        self.set_selected(bool(colour))

    def paintEvent(self, event) -> None:  # noqa: N802
        if self.colour:
            super().paintEvent(event)
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1.0 if self.isEnabled() else 0.35)
        rect = QRectF(self.rect()).adjusted(7, 7, -7, -7)
        wheel = QConicalGradient(rect.center(), 90)
        for i in range(7):
            wheel.setColorAt(i / 6, QColor.fromHsvF(i % 6 / 6, 0.55, 0.88))
        p.setPen(QPen(LINE_2, 1))
        p.setBrush(wheel)
        p.drawEllipse(rect)
        p.setBrush(CARD)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(rect.adjusted(8, 8, -8, -8))
        p.setPen(QPen(FG, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        c = rect.center()
        p.drawLine(QPointF(c.x() - 5, c.y()), QPointF(c.x() + 5, c.y()))
        p.drawLine(QPointF(c.x(), c.y() - 5), QPointF(c.x(), c.y() + 5))
        p.end()


#: Eight hues across five lightness levels, plus a row of neutrals. Generated
#: rather than listed: forty hand-picked hex codes drift apart over time, and
#: a grid that steps evenly is easier to pick a matching pair from.
SWATCH_HUES = [0, 28, 45, 95, 165, 205, 260, 330]
SWATCH_LEVELS = [(0.94, 0.52), (0.82, 0.58), (0.60, 0.60), (0.42, 0.58), (0.25, 0.52)]
SWATCH_NEUTRALS = ["#FFFFFF", "#FAF3E4", "#F5F3EE", "#E6DAC0",
                   "#8C8375", "#4A443B", "#241F18", "#17161C"]


def swatches() -> list[list[str]]:
    """The picker grid, row by row."""
    reihen = []
    for hell, satt in SWATCH_LEVELS:
        reihen.append([QColor.fromHslF(h / 360.0, satt, hell).name() for h in SWATCH_HUES])
    reihen.append(list(SWATCH_NEUTRALS))
    return reihen


class ColourPickerOverlay(QWidget):
    """Pick one colour for one role, with a finger.

    No hue wheel and no hex field. Both need precision that a fingertip on a
    15 inch panel does not have, and neither answers the question that is
    actually being asked here, which is "something a bit warmer than this".
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setGeometry(0, 0, theme.STAGE_W, theme.STAGE_H)
        self.panel = QFrame(self)
        self.panel.setObjectName("card")
        self.box = QVBoxLayout(self.panel)
        self.box.setContentsMargins(28, 24, 28, 22)
        self.box.setSpacing(0)
        self.on_done: Callable[[str | None], None] | None = None
        self.hide()

    def ask(self, title: str, current: str, on_done: Callable[[str | None], None],
            none: str = "") -> None:
        clear(self.box)
        head = label(title, "label")
        head.setStyleSheet("font-size: 22px; font-weight: 600;")
        self.box.addWidget(head)
        self.box.addSpacing(16)

        jetzt = (current or "").lower()
        for reihe in swatches():
            zeile = QHBoxLayout()
            zeile.setSpacing(8)
            for code in reihe:
                dot = ColourDot(code, code, size=62)
                dot.set_selected(code.lower() == jetzt)
                dot.clicked.connect(lambda _=False, c=code: self._pick(c))
                zeile.addWidget(dot)
            zeile.addStretch(1)
            self.box.addLayout(zeile)
            self.box.addSpacing(6)

        self.box.addSpacing(12)
        fuss = QHBoxLayout()
        fuss.setSpacing(12)
        zurueck = button(none or tr("Aus dem Schema"), "quiet")
        zurueck.clicked.connect(lambda: self._pick(""))
        fuss.addWidget(zurueck)
        fuss.addStretch(1)
        abbruch = button(tr("Abbrechen"), "quiet")
        abbruch.clicked.connect(lambda: self._pick(None))
        fuss.addWidget(abbruch)
        self.box.addLayout(fuss)

        self.on_done = on_done
        breite, hoehe = 8 * 62 + 7 * 8 + 56, 24 + 30 + 16 + 6 * 68 + 12 + 56 + 22
        self.panel.setGeometry((theme.STAGE_W - breite) // 2,
                               (theme.STAGE_H - hoehe) // 2, breite, hoehe)
        self.raise_()
        self.show()

    def _pick(self, value: str | None) -> None:
        self.hide()
        callback, self.on_done = self.on_done, None
        if value is not None and callback is not None:
            callback(value)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self.panel.geometry().contains(event.position().toPoint()):
            self._pick(None)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        event.accept()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(16, 24, 40, 120))
        p.end()


class MenuRow(QAbstractButton):
    """One entry on the settings start page.

    Painted rather than built from a stylesheet, because it carries two lines
    of different weight plus a chevron, and a QPushButton with a rich-text
    label gets the vertical centring wrong as soon as the text wraps.

    The whole row is the target. At 92 pixels tall - about 16 mm on the panel -
    nobody has to aim. `scale` makes all of it larger, for a page that is read
    only once and by somebody who does not know it.
    """

    H = 92

    def __init__(self, title: str, note: str, last: bool = False, scale: float = 1.0) -> None:
        super().__init__()
        self.title = title
        self.note = note
        self.last = last
        self.scale = scale
        self.setFixedHeight(round(self.H * scale))
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        rect = QRectF(self.rect())
        if self.isDown():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.PRESSED)
            p.drawRoundedRect(rect.adjusted(-10, 0, 10, 0), 10, 10)

        f = self.scale
        p.setPen(FG)
        p.setFont(theme.font(20 * f, weight=QFont.Weight.DemiBold))
        p.drawText(QRectF(rect.left(), rect.top() + 20 * f, rect.width() - 40, 26 * f),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.title)
        p.setPen(MUTED)
        p.setFont(theme.font(14 * f))
        p.drawText(QRectF(rect.left(), rect.top() + 48 * f, rect.width() - 40, 22 * f),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.note)

        # Chevron: the only hint that a page opens behind this row. Drawn by
        # hand so that it matches the text colour.
        x, y = rect.right() - 20, rect.center().y()
        p.setPen(QPen(FAINT, 2.4, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline([QPointF(x - 7, y - 7), QPointF(x, y), QPointF(x - 7, y + 7)])

        if not self.last:
            p.setPen(QPen(LINE, 1))
            p.drawLine(QPointF(rect.left(), rect.bottom()), QPointF(rect.right(), rect.bottom()))
        p.end()


class SchemeTile(QAbstractButton):
    """A ready-made scheme, shown as the four colours that carry it."""

    def __init__(self, scheme: str, name: str) -> None:
        super().__init__()
        self.scheme = scheme
        self.name = name
        self.colours = theme.SCHEMES[scheme]
        self.selected = False
        self.setFixedSize(168, 104)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_selected(self, on: bool) -> None:
        self.selected = on
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        p.setPen(QPen(ACCENT if self.selected else LINE, 2 if self.selected else 1))
        p.setBrush(QColor(self.colours["background"]))
        p.drawRoundedRect(rect, 10, 10)
        # Three dabs: surface, primary button, confirm. A scheme is recognised
        # by those faster than by its name.
        x = rect.left() + 14
        for role in ("surface", "primary", "confirm"):
            p.setPen(QPen(QColor(self.colours["text"]), 1))
            p.setBrush(QColor(self.colours[role]))
            p.drawEllipse(QRectF(x, rect.top() + 18, 26, 26))
            x += 34
        p.setPen(QColor(self.colours["text"]))
        p.setFont(theme.font(16, weight=QFont.Weight.DemiBold))
        p.drawText(QRectF(rect.left() + 14, rect.bottom() - 36, rect.width() - 28, 24),
                   Qt.AlignmentFlag.AlignVCenter, self.name)
        p.end()


def tile_rows(tiles: list[QWidget], columns: int = 4, gap: int = 14) -> QWidget:
    """Tiles of one fixed size, packed to the left, every group the same way.

    grid() shares the width out among its columns and centres each tile in
    its share. A group of three then had other gaps than a group of four,
    and neither of them started where its heading does.
    """
    wrap = QWidget()
    lay = QGridLayout(wrap)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(gap)
    for i, tile in enumerate(tiles):
        lay.addWidget(tile, *divmod(i, columns))
    lay.setColumnStretch(columns, 1)
    return wrap


def grid(widgets: list[QWidget], columns: int, h_gap: int = 18, v_gap: int = 18) -> QWidget:
    wrap = QWidget()
    lay = QGridLayout(wrap)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setHorizontalSpacing(h_gap)
    lay.setVerticalSpacing(v_gap)
    for i, w in enumerate(widgets):
        r, c = divmod(i, columns)
        lay.addWidget(w, r, c, Qt.AlignmentFlag.AlignTop)
    for c in range(columns):
        lay.setColumnStretch(c, 1)
    return wrap
