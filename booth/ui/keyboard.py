"""On-screen keyboard for text and numbers.

There is no keyboard at the box. The web interface therefore only had detours
for titles and keys - a phone, a USB stick. Natively you type on the screen.

Text can be changed anywhere, not only at its end: a tap into the field or
the two arrows move the cursor. What goes onto a sheet may have several
lines, and then there is a key for a new one.
"""

from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QWidget

from booth.language import current, tr
from booth.language import decimal as point     # ask_number() has a `decimal` of its own

from . import theme

# The same live colour objects as everywhere else. This module and the PIN
# screen used to carry a third palette of their own - a cool grey one - which
# meant both stayed bright white while the rest of the box went dark.
BG = theme.INK
CARD = theme.INK_2
LINE = theme.LINE
LINE_2 = theme.LINE_2
FG = theme.BONE
MUTED = theme.DIM
#: The emphasis colour here is the text colour, not the primary: a keyboard of
#: amber keys would shout louder than anything it is used to type.
ACCENT = theme.BONE
FOCUS = theme.AMBER

#: The keys of each language, as they lie on a keyboard there: the digits, what
#: the shift key makes of them, and three rows of letters.
KEYS = {
    "de": ("1234567890ß", "!\"§$%&/()=?", "qwertzuiopü", "asdfghjklöä", "yxcvbnm"),
    "en": ("1234567890", "!@#$%^&*()", "qwertyuiop", "asdfghjkl'", "zxcvbnm"),
    "es": ("1234567890'¡", "!\"·$%&/()=?¿", "qwertyuiop", "asdfghjklñ", "zxcvbnm"),
    "fr": ("1234567890'", "!\"£$%&/()=?", "azertyuiopé", "qsdfghjklmè", "wxcvbnç"),
    "it": ("1234567890'", "!\"£$%&/()=?", "qwertyuiopè", "asdfghjklòà", "zxcvbnm"),
    "pt": ("1234567890'", "!\"#$%&/()=?", "qwertyuiopã", "asdfghjklçé", "zxcvbnm"),
}
#: Together with the letters, everything a password for a network can have in it.
SYMBOLS = ("1234567890@=", "#+*'&/()[]\\|", "<>{}~^`°€£$%", "!?¡¿;:_\"…–")
#: The letters of the guests' names, whatever language the booth speaks.
ACCENTS = ("àáâãäåæç", "èéêëìíîï", "ñòóôõöøœ", "ùúûüýßšž")
NUMPAD = ["789", "456", "123"]


def rows(mode: str) -> tuple[str, str, str, str]:
    """The characters of one page: "lower", "first", "upper", "symbol", "accent", "ACCENT"."""
    if mode == "symbol":
        return SYMBOLS
    if mode == "accent":
        return ACCENTS
    if mode == "ACCENT":
        # One ß for both: the capital one is missing in most typefaces.
        return tuple(row.replace("ß", "?").upper().replace("?", "ß") for row in ACCENTS)
    digits, shifted, *letters = KEYS[current()]
    if mode == "lower":
        return digits, letters[0], letters[1], letters[2] + ",.-"
    first, second, third = (row.upper() for row in letters)
    if mode == "first":
        # A capital that comes by itself. The digits stay: a date starts with one.
        return digits, first, second, third + ",.-"
    return shifted, first, second, third + ";:_"


#: The sheet everything is drawn on. The keys are placed against its lower
#: edge rather than at a fixed height, so that a row cannot end up hanging
#: over the bottom of it - which is exactly what happened when the two were
#: written out as separate numbers.
PANEL = QRectF(90, 40, theme.STAGE_W - 180, theme.STAGE_H - 80)
#: Space kept clear between the lowest key and the sheet's lower edge.
PANEL_PAD = 40
#: The field, for one line and for several.
FIELD = QRectF(PANEL.left() + 60, PANEL.top() + 160, PANEL.width() - 120, 110)
FIELD_TALL = QRectF(PANEL.left() + 60, PANEL.top() + 138, PANEL.width() - 120, 204)


class _Key:
    def __init__(self, rect: QRectF, label: str, action: str) -> None:
        self.rect = rect
        self.label = label
        self.action = action


class KeyboardOverlay(QWidget):
    """Covers the whole stage: the field at the top, the keys below."""

    #: A key held down repeats: after this long, and then this often.
    HOLD_MS, REPEAT_MS = 450, 65
    #: Two taps on the shift key within this many seconds lock it.
    LOCK_S = 0.4
    #: Letters in the field: as large as this, and no smaller than that.
    TEXT_PX, TEXT_MIN_PX = 46, 26

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setGeometry(0, 0, theme.STAGE_W, theme.STAGE_H)
        self.title = ""
        self.hint = ""
        self.text = ""
        #: Where the next letter goes.
        self.at = 0
        #: How many lines the text may have.
        self.lines = 1
        self.numeric = False
        self.decimal = False
        self.secret = False
        self.max_len = 200
        self.mode = "lower"
        self.locked = False
        self.shift_at = 0.0
        self.keys: list[_Key] = []
        self.pressed: _Key | None = None
        self.on_done: Callable[[str], None] | None = None
        self.repeat = QTimer(self)
        self.repeat.timeout.connect(self._again)
        self.hide()

    # -- Opening and closing -------------------------------------------------------
    def ask_text(self, title: str, value: str, on_done: Callable[[str], None],
                 hint: str = "", secret: bool = False, max_len: int = 200,
                 lines: int = 1) -> None:
        self.numeric, self.decimal, self.secret = False, False, secret
        self._open(title, value, on_done, hint, max_len, lines)

    def ask_number(self, title: str, value: float | int | None, on_done: Callable[[str], None],
                   hint: str = "", decimal: bool = False) -> None:
        self.numeric, self.decimal, self.secret = True, decimal, False
        text = "" if value is None else (point(f"{value:g}") if decimal else str(int(value)))
        self._open(title, text, on_done, hint, 12)

    def _open(self, title: str, value: str, on_done, hint: str, max_len: int,
              lines: int = 1) -> None:
        self.title, self.hint, self.text = title, hint, value
        self.at, self.lines = len(value), lines
        self.on_done, self.max_len = on_done, max_len
        self.locked = False
        self._letters()
        self.raise_()
        self.show()
        self.update()

    def _finish(self, accept: bool) -> None:
        self.repeat.stop()
        self.hide()
        callback, self.on_done = self.on_done, None
        if accept and callback is not None:
            callback(self.text.replace(",", ".") if self.numeric else self.text)

    # -- keys ----------------------------------------------------------------------
    def _letters(self) -> None:
        """Back to the letters, with a capital where a line begins.

        Only where lines are written, which are names and greetings. A
        password that starts with a capital nobody typed is a wrong one.
        """
        first = self.lines > 1 and (self.at == 0 or self.text[self.at - 1] == "\n")
        self.mode = "first" if first else "lower"
        self._layout()

    def _layout(self) -> None:
        self.keys = []
        if self.numeric:
            size, gap = 120, 14
            width = 3 * size + 2 * gap + gap + 220
            left = (theme.STAGE_W - width) / 2
            # Four rows tall: three of digits and the one carrying zero.
            top = PANEL.bottom() - PANEL_PAD - (4 * size + 3 * gap)
            for r, row in enumerate(NUMPAD):
                for c, ch in enumerate(row):
                    self.keys.append(_Key(QRectF(left + c * (size + gap), top + r * (size + gap),
                                                 size, size), ch, "char"))
            y = top + 3 * (size + gap)
            if self.decimal:
                self.keys.append(_Key(QRectF(left, y, size, size), point("."), "char"))
                self.keys.append(_Key(QRectF(left + size + gap, y, size, size), "0", "char"))
            else:
                self.keys.append(_Key(QRectF(left, y, 2 * size + gap, size), "0", "char"))
            self.keys.append(_Key(QRectF(left + 2 * (size + gap), y, size, size), "⌫", "back"))
            x = left + 3 * (size + gap) + gap
            self.keys.append(_Key(QRectF(x, top, 220, 2 * size + gap), tr("Übernehmen"), "ok"))
            self.keys.append(_Key(QRectF(x, top + 2 * (size + gap), 220, 2 * size + gap),
                                  tr("Abbrechen"), "cancel"))
            return

        size, gap, side = 110, 12, 180
        # The lowest two rows are the widest, and nothing sticks out past them.
        full = 10 * size + 9 * gap + 2 * (side + gap)
        # Five rows: four of letters and the one with space and the buttons.
        top = PANEL.bottom() - PANEL_PAD - (5 * size + 4 * gap)
        for r, row in enumerate(rows(self.mode)):
            width = len(row) * size + (len(row) - 1) * gap
            y = top + r * (size + gap)
            left = (theme.STAGE_W - width) / 2
            for c, ch in enumerate(row):
                self.keys.append(_Key(QRectF(left + c * (size + gap), y, size, size), ch, "char"))
            if r == 2 and self.lines > 1:
                x = left + width + gap
                self.keys.append(_Key(QRectF(x, y, (theme.STAGE_W + full) / 2 - x, size),
                                      tr("Neue\nZeile"), "line"))
            if r == 3:
                # Always in the same place, however many letters lie between them.
                left, right = (theme.STAGE_W - full) / 2, (theme.STAGE_W + full) / 2 - side
                label = "⇩" if self.mode in ("upper", "ACCENT") else "⇧"
                self.keys.append(_Key(QRectF(left, y, side, size), label, "shift"))
                self.keys.append(_Key(QRectF(right, y, side, size), "⌫", "back"))
        y = top + 4 * (size + gap)
        x = (theme.STAGE_W - full) / 2
        space = full - 2 * side - 2 * size - 2 * 220 - 6 * gap
        for width, name, action in ((side, "?123" if self.mode != "symbol" else "abc", "symbols"),
                                    (side, "abc" if self.mode in ("accent", "ACCENT") else "áñç",
                                     "accents"),
                                    (size, "←", "left"), (size, "→", "right"),
                                    (space, tr("Leerzeichen"), "space"),
                                    (220, tr("Abbrechen"), "cancel"),
                                    (220, tr("Übernehmen"), "ok")):
            self.keys.append(_Key(QRectF(x, y, width, size), name, action))
            x += width + gap

    def _key_at(self, pos) -> _Key | None:
        for key in self.keys:
            if key.rect.contains(pos):
                return key
        return None

    def _allowed(self, key: _Key) -> bool:
        """Whether this key does anything right now. The others are grey."""
        if key.action == "line":
            return self.text.count("\n") + 1 < self.lines and len(self.text) < self.max_len
        if key.action == "left":
            return self.at > 0
        if key.action == "right":
            return self.at < len(self.text)
        return True

    # -- the finger ----------------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        event.accept()
        self.pressed = self._key_at(event.position())
        if self.pressed is None:
            if not self.numeric and self._field().contains(event.position()):
                self._cursor_to(event.position())
        elif self.pressed.action in ("back", "left", "right"):
            # These work at once and go on while they are held.
            self._do(self.pressed)
            self.repeat.start(self.HOLD_MS)
        self.update()

    def _again(self) -> None:
        if self.pressed is None:
            self.repeat.stop()
            return
        self.repeat.setInterval(self.REPEAT_MS)
        self._do(self.pressed)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        event.accept()
        key, self.pressed = self.pressed, None
        self.repeat.stop()
        if key is not None and key.action not in ("back", "left", "right") \
                and key.rect.contains(event.position()):
            self._do(key)
        self.update()

    def _put(self, text: str) -> None:
        if len(self.text) < self.max_len:
            self.text = self.text[:self.at] + text + self.text[self.at:]
            self.at += len(text)

    def _do(self, key: _Key) -> None:
        if not self._allowed(key):
            return
        if key.action == "char":
            if not (self.numeric and key.label == point(".") and key.label in self.text):
                self._put(key.label)
        elif key.action == "back":
            if self.at:
                self.text = self.text[:self.at - 1] + self.text[self.at:]
                self.at -= 1
        elif key.action == "space":
            self._put(" ")
        elif key.action == "line":
            self._put("\n")
        elif key.action in ("left", "right"):
            self.at += 1 if key.action == "right" else -1
        elif key.action == "shift":
            self._shift()
            return
        elif key.action == "symbols":
            if self.mode == "symbol":
                self._letters()
            else:
                self.mode, self.locked = "symbol", False
                self._layout()
            return
        elif key.action == "accents":
            if self.mode in ("accent", "ACCENT"):
                self._letters()
            else:
                # Small or capital, like the letters it was opened from.
                self.mode = "ACCENT" if self.mode in ("first", "upper") else "accent"
                self.locked = False
                self._layout()
            return
        elif key.action in ("ok", "cancel"):
            self._finish(key.action == "ok")
            return
        if not self.numeric and self.mode != "symbol" and not self.locked:
            self._letters()

    def _shift(self) -> None:
        """Capitals for one letter. Two quick taps keep them."""
        if self.mode in ("accent", "ACCENT"):
            self.mode = "accent" if self.mode == "ACCENT" else "ACCENT"
            self._layout()
            return
        now = time.monotonic()
        quick, self.shift_at = now - self.shift_at < self.LOCK_S, now
        self.locked = quick and not self.locked
        self.mode = ("upper" if self.locked or self.mode not in ("upper", "first")
                     else "lower")
        self._layout()

    # -- the field -----------------------------------------------------------------
    def _field(self) -> QRectF:
        return FIELD_TALL if self.lines > 1 else FIELD

    def _text_rows(self) -> tuple[QFont, QFontMetricsF, list[tuple[str, int, QPointF]]]:
        """Every line with where it starts in the text and its place in the field."""
        rows, field = self.text.split("\n"), self._field()
        inner = field.adjusted(28, 10, -28, -10)
        px = min(self.TEXT_PX, inner.height() / (1.3 * len(rows)))
        fm = QFontMetricsF(theme.font(px))
        widest = max(fm.horizontalAdvance(row) for row in rows)
        if widest > inner.width() - 6:
            px = max(min(px, self.TEXT_MIN_PX), px * (inner.width() - 6) / widest)
        font = theme.font(px)
        fm = QFontMetricsF(font)
        step = px * 1.3
        top = inner.center().y() - step * len(rows) / 2
        # Longer than the field even in small letters: the cursor stays in view.
        start = self.text.rfind("\n", 0, self.at) + 1
        cursor = fm.horizontalAdvance(self.text[start:self.at])
        away = max(0.0, cursor - inner.width() + 6)
        out, begin = [], 0
        for i, row in enumerate(rows):
            out.append((row, begin, QPointF(inner.left() - (away if begin == start else 0.0),
                                            top + step * i)))
            begin += len(row) + 1
        return font, fm, out

    def _cursor_to(self, pos: QPointF) -> None:
        """Put the cursor next to the letter that was tapped."""
        _, fm, rows = self._text_rows()
        step = rows[1][2].y() - rows[0][2].y() if len(rows) > 1 else 1.0
        index = int((pos.y() - rows[0][2].y()) // step) if len(rows) > 1 else 0
        row, begin, at = rows[max(0, min(len(rows) - 1, index))]
        self.at = begin + min(range(len(row) + 1), key=lambda n: abs(
            at.x() + fm.horizontalAdvance(row[:n]) - pos.x()))
        if self.mode != "symbol" and not self.locked:
            self._letters()

    # -- drawing -------------------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.fillRect(self.rect(), QColor(16, 24, 40, 150))
        panel = PANEL
        p.setPen(QPen(LINE, 1))
        p.setBrush(BG)
        p.drawRoundedRect(panel, 18, 18)

        # Several lines need the height, so the title moves up a little.
        head = panel.top() + (30 if self.lines > 1 else 50)
        p.setPen(FG)
        p.setFont(theme.font(30, weight=QFont.Weight.DemiBold))
        p.drawText(QRectF(panel.left() + 60, head, panel.width() - 120, 44),
                   Qt.AlignmentFlag.AlignVCenter, self.title)
        if self.hint:
            p.setPen(MUTED)
            p.setFont(theme.font(20))
            p.drawText(QRectF(panel.left() + 60, head + 46, panel.width() - 120, 34),
                       Qt.AlignmentFlag.AlignVCenter, self.hint)

        self._paint_field(p)
        for key in self.keys:
            self._paint_key(p, key)
        p.end()

    def _paint_field(self, p: QPainter) -> None:
        field = self._field()
        p.setPen(QPen(FOCUS, 3))
        p.setBrush(CARD)
        p.drawRoundedRect(field, 12, 12)
        font, fm, rows = self._text_rows()
        p.save()
        p.setClipRect(field.adjusted(14, 4, -14, -4))
        p.setFont(font)
        step = font.pixelSize() * 1.3
        for row, begin, at in rows:
            p.setPen(FG)
            p.drawText(QRectF(at.x(), at.y(), fm.horizontalAdvance(row) + 20, step),
                       Qt.AlignmentFlag.AlignVCenter, row)
            if begin <= self.at <= begin + len(row):
                x = at.x() + fm.horizontalAdvance(row[:self.at - begin]) + 1
                tall = font.pixelSize() * 1.2
                p.fillRect(QRectF(x, at.y() + (step - tall) / 2, 3, tall), FOCUS)
        p.restore()

    def _paint_key(self, p: QPainter, key: _Key) -> None:
        on = self._allowed(key)
        down = key is self.pressed and on
        special = key.action == "ok" or (key.action == "shift" and self.locked)
        muted = key.action in ("shift", "back", "symbols", "accents", "cancel", "line", "left",
                               "right")
        bg = ACCENT if special else (theme.PRESSED if muted else CARD)
        if down:
            bg = (theme.mix(ACCENT, BG, 0.18) if special
                  else theme.mix(BG, FG, 0.22))
        p.setPen(QPen(LINE_2 if not special else ACCENT, 1))
        p.setBrush(bg)
        p.drawRoundedRect(key.rect.adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        p.setPen(theme.INK_2 if special else FG if on else theme.FAINT)
        if key.action == "char":
            p.setFont(theme.font(40 if not self.numeric else 50))
        elif key.label in ("⌫", "⇧", "⇩", "←", "→"):
            p.setFont(theme.font(44))
        else:
            p.setFont(theme.font(26, weight=QFont.Weight.DemiBold))
        if key.label == "⇩":
            # Inter has this arrow pointing up but not down, and the one
            # from another face looks like a different key. So it is the
            # same arrow, turned round.
            w, h = key.rect.width(), key.rect.height()
            p.save()
            p.translate(key.rect.center())
            p.rotate(180)
            p.drawText(QRectF(-w / 2, -h / 2, w, h), Qt.AlignmentFlag.AlignCenter, "⇧")
            p.restore()
        else:
            p.drawText(key.rect, Qt.AlignmentFlag.AlignCenter, key.label)
