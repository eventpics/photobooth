"""The booth's own messages, to read back in the settings.

A page of the settings rather than a panel over them. The messages are a place
you go to - "when did the lamp drop out?" - not something you glance at, and a
panel that covers the screen reads like an interruption.
"""

from __future__ import annotations

import time
from bisect import bisect_right
from typing import Any

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QFont, QFontMetricsF, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QWidget

from booth.language import mark, tr

from . import theme
from .controls import Card, Segments, button, touch_scrolling

#: How bad a message is, worst first. Key, the word on its badge, and the
#: word on the button that shows only these.
LEVELS = (("error", mark("Fehler"), mark("Fehler")), ("warn", mark("Warnung"), mark("Warnungen")),
          ("good", mark("Erfolg"), mark("Erfolge")), ("info", mark("Info"), mark("Infos")))
BADGES = {key: badge for key, badge, _ in LEVELS}

DAYS = (mark("Montag"), mark("Dienstag"), mark("Mittwoch"), mark("Donnerstag"),
        mark("Freitag"), mark("Samstag"), mark("Sonntag"))
MONTHS = (mark("Januar"), mark("Februar"), mark("März"), mark("April"), mark("Mai"),
          mark("Juni"), mark("Juli"), mark("August"),
          mark("September"), mark("Oktober"), mark("November"), mark("Dezember"))


def level_of(item: dict[str, Any]) -> str:
    """The level of one message. Anything unknown is plain information."""
    return item.get("level") if item.get("level") in BADGES else "info"


def day_name(day: tuple[int, int, int]) -> str:
    """Heute, Gestern, or the date in words."""
    when = time.mktime((*day, 12, 0, 0, 0, 0, -1))
    if day == time.localtime()[:3]:
        return tr("Heute")
    if day == time.localtime(time.time() - 86400)[:3]:
        return tr("Gestern")
    return tr("{weekday}, {day}. {month}", weekday=tr(DAYS[time.localtime(when).tm_wday]),
              day=day[2], month=tr(MONTHS[day[1] - 1]))


class LogList(QWidget):
    """The messages themselves, painted and not built out of widgets.

    Each message used to be a label with a small table and a stylesheet of its
    own. Four hundred of them took the booth twelve seconds to open. This is
    one widget that knows how tall every line is and paints the dozen that are
    in view.
    """

    LINE_H, DAY_H, PAD = 46, 48, 12
    TIME_W, BADGE_W, GAP = 92, 98, 20
    TEXT_PX = 16

    def __init__(self) -> None:
        super().__init__()
        self.items: list[dict[str, Any]] = []
        self.level = ""
        #: What is on the page: a day as a string, or a message.
        self.lines: list[Any] = []
        self.tops: list[float] = [0.0]

    def text_left(self) -> int:
        return self.TIME_W + self.BADGE_W + self.GAP

    def show_items(self, items: list[dict[str, Any]], level: str) -> None:
        self.items, self.level = items, level
        self._arrange()

    def resizeEvent(self, event) -> None:  # noqa: N802
        if event.size().width() != event.oldSize().width():
            self._arrange()

    def _arrange(self) -> None:
        """Work out what stands where. Only a long message wraps."""
        width = max(200.0, self.width() - self.text_left() - self.PAD)
        metrics = QFontMetricsF(theme.font(self.TEXT_PX))
        lines, tops, y, day = [], [0.0], 0.0, None
        for item in self.items:
            if self.level and level_of(item) != self.level:
                continue
            today = time.localtime(item["at"])[:3]
            if today != day:
                day = today
                lines.append(day_name(today))
                y += self.DAY_H
                tops.append(y)
            text = str(item["text"])
            height = float(self.LINE_H)
            if metrics.horizontalAdvance(text) > width:
                box = metrics.boundingRect(QRectF(0, 0, width, 10000),
                                           int(Qt.TextFlag.TextWordWrap), text)
                height = max(height, box.height() + 2 * self.PAD)
            lines.append(item)
            y += height
            tops.append(y)
        self.lines, self.tops = lines, tops
        self.setFixedHeight(max(1, round(y)))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        area = event.rect()
        p.fillRect(area, theme.INK_2)
        i = max(0, bisect_right(self.tops, area.top()) - 1)
        while i < len(self.lines) and self.tops[i] <= area.bottom():
            box = QRectF(0, self.tops[i], self.width(), self.tops[i + 1] - self.tops[i])
            line = self.lines[i]
            if isinstance(line, str):
                self._day(p, box, line)
            else:
                self._message(p, box, line)
            i += 1
        p.end()

    def _day(self, p: QPainter, box: QRectF, text: str) -> None:
        p.setPen(theme.BONE)
        p.setFont(theme.font(16, bold=True))
        p.drawText(box.adjusted(4, 8, 0, 0),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)

    def _message(self, p: QPainter, box: QRectF, item: dict[str, Any]) -> None:
        level = level_of(item)
        p.fillRect(QRectF(0, box.top(), box.width(), 1), theme.LINE)
        first = QRectF(0, box.top(), box.width(), self.LINE_H)
        middle = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        p.setPen(theme.FAINT)
        p.setFont(theme.font(15))
        p.drawText(QRectF(4, first.top(), self.TIME_W, first.height()), middle,
                   time.strftime("%H:%M:%S", time.localtime(item["at"])))

        badge = QRectF(self.TIME_W, first.center().y() - 13, self.BADGE_W, 26)
        full, ink = {"error": (theme.ERR, theme.ERR_INK), "warn": (theme.WARN, theme.WARN_INK),
                     "good": (theme.OK, theme.OK_INK)}.get(level, (theme.LINE_2, theme.DIM))
        p.setPen(Qt.PenStyle.NoPen)
        # An error is the only one filled in. It is what people come here for,
        # and it has to be found while the list is still moving.
        p.setBrush(full if level == "error" else theme.mix(theme.INK_2, full, 0.24))
        p.drawRoundedRect(badge, 13, 13)
        p.setPen(theme.on(full) if level == "error" else ink)
        p.setFont(theme.font(14, weight=QFont.Weight.DemiBold))
        p.drawText(badge, int(Qt.AlignmentFlag.AlignCenter), tr(BADGES[level]))

        p.setPen(theme.BONE)
        p.setFont(theme.font(self.TEXT_PX))
        words = QRectF(self.text_left(), box.top(), box.width() - self.text_left() - self.PAD,
                       box.height())
        flags = middle
        if box.height() > self.LINE_H:
            flags |= int(Qt.TextFlag.TextWordWrap)
        p.drawText(words, flags, str(item["text"]))


class LogPage(Card):
    """Every message the booth still has, newest at the bottom."""

    #: As many as the log itself keeps.
    KEEP = 500

    def __init__(self, events) -> None:
        super().__init__()
        self.events = events
        self.last_id = 0
        self.items: list[dict[str, Any]] = []
        self.level = ""
        self.box.setSpacing(14)

        # No heading of its own: the bar above already says "Meldungen".
        head = QHBoxLayout()
        self.filter = Segments([("", tr("Alle")),
                                *((key, tr(name, about="more")) for key, _, name in LEVELS)], "",
                               width=118)
        self.filter.changed.connect(self._filter)
        head.addWidget(self.filter)
        head.addStretch(1)
        head.addWidget(button(tr("Alle löschen"), "quiet", self._clear))
        self.box.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(760)
        touch_scrolling(self.scroll)
        self.list = LogList()
        self.scroll.setWidget(self.list)
        self.box.addWidget(self.scroll, 1)

        # The log keeps growing while the page is open: a lamp that drops out
        # should appear without anyone leaving and coming back.
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._pull)

    def start(self) -> None:
        self._pull()
        self.timer.start(2000)
        QTimer.singleShot(0, self._to_bottom)

    def stop(self) -> None:
        self.timer.stop()

    def hideEvent(self, event) -> None:  # noqa: N802
        self.timer.stop()
        super().hideEvent(event)

    def _pull(self) -> None:
        new = self.events.recent(self.KEEP, self.last_id)
        if not new:
            return
        self.last_id = new[-1]["id"]
        self.items = (self.items + new)[-self.KEEP:]
        bar = self.scroll.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4
        self._show()
        # Follow along only for somebody who is at the end. Whoever is
        # reading further up keeps their place.
        if at_end:
            QTimer.singleShot(0, self._to_bottom)

    def _show(self) -> None:
        self.list.show_items(self.items, self.level)
        counts = {key: 0 for key in BADGES}
        for item in self.items:
            counts[level_of(item)] += 1
        self.filter.set_name("", f"{tr('Alle')} {len(self.items)}")
        for key, _, name in LEVELS:
            self.filter.set_name(key, f"{tr(name)} {counts[key]}")

    def _filter(self, level: str) -> None:
        self.level = level
        self._show()
        QTimer.singleShot(0, self._to_bottom)

    def _to_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _clear(self) -> None:
        count = self.events.clear()
        self.items = []
        self.events.add(tr("Meldungen gelöscht ({n})", n=count))
        self._pull()
