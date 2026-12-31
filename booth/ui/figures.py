"""Small drawings on the settings pages, where a picture says it faster.

How far the upload has come, and what the guests see at each step of a
photograph. Painted by hand like everything else, in the colours in use.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from booth.language import mark, plural, tr

from . import theme
from .widgets import CountdownText


class UploadFigure(QWidget):
    """How many pictures are in the gallery, how many are waiting, how many failed.

    One bar for everything there is to upload. The figures stand below it
    with their names, because a colour alone says nothing to somebody who
    cannot tell the green from the red.
    """

    PARTS = (("done", mark("hochgeladen"), theme.SAGE), ("pending", mark("warten"), theme.WARN),
             ("failed", mark("fehlgeschlagen"), theme.ERR))
    BAR_TOP, BAR_H, GAP, LEAST = 70, 26, 2, 10

    def __init__(self) -> None:
        super().__init__()
        self.counts = {key: 0 for key, _, _ in self.PARTS}
        self.setFixedHeight(self.BAR_TOP + self.BAR_H + 62)

    def set_counts(self, stats: dict[str, Any]) -> None:
        counts = {key: int(stats.get(key) or 0) for key in self.counts}
        if counts != self.counts:
            self.counts = counts
            self.update()

    def _widths(self, total: float) -> list[tuple[QColor, float]]:
        """How wide each part of the bar is. One picture in a thousand still shows."""
        there = [(colour, self.counts[key]) for key, _, colour in self.PARTS
                 if self.counts[key]]
        if not there:
            return []
        room = total - self.GAP * (len(there) - 1)
        amount = sum(count for _, count in there)
        widths = [max(self.LEAST, room * count / amount) for _, count in there]
        widths[widths.index(max(widths))] -= sum(widths) - room
        return [(colour, width) for (colour, _), width in zip(there, widths)]

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        done, total = self.counts["done"], sum(self.counts.values())
        if done == total:
            words = plural(done, "Bild in der Galerie", "Bilder in der Galerie")
        else:
            words = plural(total, "von {n} Bild in der Galerie", "von {n} Bildern in der Galerie")
        big, small = theme.font(52, bold=True), theme.font(18)
        p.setPen(theme.BONE)
        p.setFont(big)
        width = QFontMetricsF(big).horizontalAdvance(str(done)) + 4
        p.drawText(QPointF(0, 48), str(done))
        p.setPen(theme.DIM)
        p.setFont(small)
        p.drawText(QPointF(width + 10, 48), words)

        bar = QRectF(0, self.BAR_TOP, self.width(), self.BAR_H)
        shape = QPainterPath()
        shape.addRoundedRect(bar, 6, 6)
        p.save()
        p.setClipPath(shape)
        parts = self._widths(bar.width())
        if not parts:
            p.fillRect(bar, theme.LINE)
        x = bar.left()
        for colour, breit in parts:
            p.fillRect(QRectF(x, bar.top(), breit, bar.height()), colour)
            x += breit + self.GAP
        p.restore()

        top = bar.bottom() + 16
        x = 0.0
        number, name = theme.font(20, weight=QFont.Weight.DemiBold), theme.font(15)
        for key, word, colour in self.PARTS:
            word, count = tr(word), str(self.counts[key])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colour)
            p.drawEllipse(QRectF(x, top + 9, 12, 12))
            x += 22
            p.setPen(theme.BONE)
            p.setFont(number)
            p.drawText(QPointF(x, top + 22), count)
            x += QFontMetricsF(number).horizontalAdvance(count) + 8
            p.setPen(theme.DIM)
            p.setFont(name)
            p.drawText(QPointF(x, top + 22), word)
            x += QFontMetricsF(name).horizontalAdvance(word) + 40
        p.end()


class StepScreen(QWidget):
    """What the guests see at one step, as a small screen."""

    W, H = 330, 206

    def __init__(self, step: str) -> None:
        super().__init__()
        self.step = step
        self.setFixedSize(self.W, self.H)
        if step == "countdown_s":
            # The very digit of the start screen, only smaller.
            digit = CountdownText(self)
            digit.big = theme.font(170, bold=True)
            digit.setGeometry(0, 0, self.W, self.H)
            digit.set_text("3")

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(theme.LINE_2, 1))
        p.setBrush(theme.INK)
        p.drawRoundedRect(area, 10, 10)
        {"countdown_s": self._countdown, "await_s": self._waiting,
         "review_s": self._review, "done_s": self._result}[self.step](p)
        p.end()

    @staticmethod
    def _person(p: QPainter, box: QRectF, radius: float = 6) -> None:
        """A guest in front of the camera, the way the sample sheets show one."""
        outline = QPainterPath()
        outline.addRoundedRect(box, radius, radius)
        p.save()
        p.setClipPath(outline, Qt.ClipOperation.IntersectClip)
        p.fillRect(box, QColor("#CFD6CD"))
        middle, height = box.center().x(), box.height()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#4A5661"))
        p.drawEllipse(QPointF(middle, box.bottom() + height * 0.12), height * 0.42, height * 0.52)
        p.setBrush(QColor("#E3C1A8"))
        p.drawEllipse(QPointF(middle, box.top() + height * 0.40), height * 0.16, height * 0.18)
        p.restore()

    @staticmethod
    def _pill(p: QPainter, middle: QPointF, width: float, colour: QColor) -> None:
        p.setPen(QPen(theme.LINE_2, 1) if colour == theme.INK_2 else Qt.PenStyle.NoPen)
        p.setBrush(colour)
        p.drawRoundedRect(QRectF(middle.x() - width / 2, middle.y() - 11, width, 22), 11, 11)

    def _countdown(self, p: QPainter) -> None:
        self._person(p, QRectF(self.rect()).adjusted(12, 12, -12, -12))

    def _waiting(self, p: QPainter) -> None:
        """A series on its way: two pictures taken, two still to come."""
        sheet = QRectF((self.W - 204) / 2, 14, 204, 136)
        p.setPen(QPen(theme.LINE_2, 1))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(sheet, 4, 4)
        p.setFont(theme.font(20, bold=True))
        for i in range(4):
            row, column = divmod(i, 2)
            box = QRectF(sheet.left() + 8 + column * 96, sheet.top() + 8 + row * 62, 92, 58)
            if i < 2:
                self._person(p, box, 3)
                continue
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.place_on(QColor("#FFFFFF")))
            p.drawRoundedRect(box, 3, 3)
            p.setPen(QColor("#3C372F"))
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), str(i + 1))
        self._pill(p, QPointF(self.W / 2, self.H - 28), 112, theme.AMBER)

    def _review(self, p: QPainter) -> None:
        """The picture, and the two answers under it."""
        self._person(p, QRectF((self.W - 204) / 2, 14, 204, 136))
        self._pill(p, QPointF(self.W / 2 - 54, self.H - 28), 96, theme.SAGE)
        self._pill(p, QPointF(self.W / 2 + 54, self.H - 28), 96, theme.INK_2)

    def _result(self, p: QPainter) -> None:
        """The picture, and beside it the code that takes it to the phone."""
        self._person(p, QRectF(16, 24, 186, 124))
        self._pill(p, QPointF(109, self.H - 28), 96, theme.AMBER)
        panel = QRectF(218, 38, 96, 96)
        p.setPen(QPen(theme.LINE_2, 1))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(panel, 6, 6)
        cell = 4.0
        left, top = panel.center().x() - 10.5 * cell, panel.center().y() - 10.5 * cell
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#241F18"))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for row in range(21):
            for column in range(21):
                if self._code(row, column):
                    p.drawRect(QRectF(left + column * cell, top + row * cell, cell, cell))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

    @staticmethod
    def _code(row: int, column: int) -> bool:
        """The cells of a code that looks like one and leads nowhere."""
        for r0, c0 in ((0, 0), (0, 14), (14, 0)):
            r, c = row - r0, column - c0
            if -1 <= r <= 7 and -1 <= c <= 7:
                ring = max(abs(r - 3), abs(c - 3))
                return ring in (0, 1, 3)
        return (row * 7 + column * 11 + row * column) % 5 < 2


class StepArrow(QWidget):
    """The way from one step to the next."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(26, 40)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(theme.DIM, 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        x, y = self.width() / 2, self.height() / 2
        p.drawPolyline([QPointF(x - 5, y - 11), QPointF(x + 6, y), QPointF(x - 5, y + 11)])
        p.end()
