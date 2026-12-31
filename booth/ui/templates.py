"""A template as a small picture, and all the released ones side by side.

The guests' row, its enlargement and the settings show the same thing: the
sheet the printer will make, with a number wherever a photograph goes. It is
drawn here and nowhere else, so that all of them agree.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from . import theme
from .pictures import part
from .widgets import paint_shadow

#: Paper with nothing drawn on it yet, and what a place on it looks like. As
#: soon as the sheet is there, its places take their tint from it: see
#: theme.place_on.
BARE_SHEET = QColor("#EFEBE1")
BARE_PLACE = theme.place_on(BARE_SHEET)
#: The figure on a place, dark on every tint.
PLACE_INK = QColor("#3C372F")


def paint_template(p: QPainter, sheet: QRectF, layout: dict[str, Any],
                   picture: QPixmap | None, place: QColor, over: bool = False, *,
                   radius: float = 5, corner: float = 2, figure: float = 15,
                   share: float = 0.5, edge: bool = True, dim: float = 1.0,
                   photo: Callable[[int, QRectF], QPixmap | None] | None = None) -> None:
    """The sheet with its caption, and a numbered place for every photograph.

    `over` is for a scene. That is artwork with holes cut in it, and the
    photographs sit underneath, so a place drawn on top would stand over the
    edge of its frame wherever that frame is tilted.

    `dim` holds the sheet back but never the places. A photograph is opaque:
    letting the motif show through promises a sheet where it runs on behind
    the pictures, and there will be a face there.

    `photo` hands over the pictures that have been taken already, by number
    and for a box of that size. An empty one is on its way.
    """
    def artwork() -> None:
        if picture is None or picture.isNull():
            return
        outline = QPainterPath()
        outline.addRoundedRect(sheet, radius, radius)
        p.save()
        p.setClipPath(outline)
        p.drawPixmap(sheet, picture, QRectF(picture.rect()))
        p.restore()

    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setOpacity(dim)
    p.setPen(QPen(theme.with_alpha(theme.BONE, 0.25), 1) if edge else Qt.PenStyle.NoPen)
    p.setBrush(BARE_SHEET)
    p.drawRoundedRect(sheet, radius, radius)
    if not over:
        artwork()
    p.setOpacity(1.0)
    angles = layout.get("angles") or []
    for i, f in enumerate(layout.get("frames") or []):
        box = QRectF(sheet.left() + f[0] * sheet.width(), sheet.top() + f[1] * sheet.height(),
                     f[2] * sheet.width(), f[3] * sheet.height())
        p.save()
        if i < len(angles) and angles[i]:
            p.translate(box.center())
            p.rotate(-float(angles[i]))
            box.moveCenter(QPointF(0, 0))
        if over:
            # A little larger than the opening, whose rim covers what is too
            # much. The screen of a television bulges past a straight edge.
            more = box.width() * 0.012
            box.adjust(-more, -more, more, more)
        shot = photo(i, box) if photo is not None else None
        if shot is not None and not shot.isNull():
            if not over:
                outline = QPainterPath()
                outline.addRoundedRect(box, corner, corner)
                p.setClipPath(outline)
            p.drawPixmap(box, shot, part(shot, box))
            p.restore()
            continue
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(place)
        p.drawRoundedRect(box, 0 if over else corner, 0 if over else corner)
        # Numbered, because whoever looks at a sheet for four pictures wants
        # to know which place the next one goes into.
        if shot is None and min(box.width(), box.height()) >= 14:
            p.setPen(PLACE_INK)
            p.setFont(theme.font(min(figure, box.height() * share), bold=True))
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), str(i + 1))
        p.restore()
    p.setOpacity(dim)
    if over:
        artwork()
    p.restore()


@dataclass
class Item:
    """One released template, as the grid below shows it."""

    key: Any
    name: str
    layout: dict[str, Any]
    picture: QPixmap | None = None
    place: QColor = field(default_factory=lambda: BARE_PLACE)
    over: bool = False
    #: A word or two in the corner, about this one alone.
    mark: str = ""


class TemplateGrid(QWidget):
    """Every released template, in the order of the guests' row.

    Movable, it is the place where that order is made: hold a tile, push it
    to where it belongs, and the others make room, like the icons on a phone.
    Not movable, it is the place to pick the template the text is for.

    One painted widget and not a layout full of buttons, because the tiles
    slide while one of them hangs on the finger. They come as large as the
    space allows and never scroll: an order can only be judged whole, and on
    a page that scrolls nobody can tell a push from a swipe.
    """

    tapped = Signal(object)
    #: All the keys, in their new order.
    arranged = Signal(list)

    #: As in the catalogue: four across, 200 wide, unless there are so many
    #: that they have to come smaller.
    COLUMNS, MAX_W, GAP = 4, 200, 14
    NAME_H = 26
    #: From here on a tap is a push.
    PUSH_PX = 12
    STEP_MS = 16

    def __init__(self, movable: bool) -> None:
        super().__init__()
        self.movable = movable
        self.items: dict[Any, Item] = {}
        #: The order on screen, which during a push is not the stored one.
        self.order: list[Any] = []
        self.shown: Any = None
        self.columns, self.tile_w, self.tile_h = self.COLUMNS, 200.0, 160.0
        #: Where every tile is at this moment, on its way to its slot.
        self.at: dict[Any, QPointF] = {}
        #: The tiles and their badges as finished pictures.
        self.tiles: dict[Any, tuple[Any, QPixmap]] = {}
        self.badges: dict[tuple[str, float], QPixmap] = {}
        self.pressed: Any = None
        self.pressed_at = QPointF()
        self.lifted: Any = None
        self.grip = QPointF()
        self.slide = QTimer(self)
        self.slide.setInterval(self.STEP_MS)
        self.slide.timeout.connect(self._slide)
        self.setMinimumHeight(120)

    # -- contents --------------------------------------------------------------------
    def set_items(self, items: list[Item]) -> None:
        """Take over what is released. A push under way is not disturbed."""
        before, self.items = self.items, {item.key: item for item in items}
        keys = list(self.items)
        self.tiles = {k: v for k, v in self.tiles.items() if before.get(k) == self.items.get(k)}
        if self.lifted is None or set(keys) != set(self.order):
            self.lifted = None
            known = bool(self.at)
            self.order = keys
            self._fit()
            if not known:
                self._settle()
            else:
                self._start_slide()
        self.update()

    def set_shown(self, key: Any) -> None:
        if key != self.shown:
            self.shown = key
            self.update()

    # -- geometry --------------------------------------------------------------------
    def _tile_height(self, width: float) -> float:
        return (width - 24) / 1.5 + 17 + self.NAME_H

    def _fit(self) -> None:
        """The largest tiles with which all of them are in view."""
        for columns in range(self.COLUMNS, 40):
            width = min(self.MAX_W, (self.width() - (columns - 1) * self.GAP) / columns)
            height = self._tile_height(width)
            rows = math.ceil(len(self.order) / columns)
            if rows * (height + self.GAP) - self.GAP <= self.height() or width < 60:
                break
        self.columns, self.tile_w, self.tile_h = columns, width, height

    def _slot(self, index: int) -> QPointF:
        row, column = divmod(index, self.columns)
        return QPointF(column * (self.tile_w + self.GAP), row * (self.tile_h + self.GAP))

    def tile_rect(self, key: Any) -> QRectF:
        """Where a tile belongs, whether or not it has arrived there."""
        slot = self._slot(self.order.index(key))
        return QRectF(slot.x(), slot.y(), self.tile_w, self.tile_h)

    def _settle(self) -> None:
        self.at = {key: self._slot(i) for i, key in enumerate(self.order)}
        self.slide.stop()

    def _start_slide(self) -> None:
        self.at = {key: self.at.get(key, self._slot(i)) for i, key in enumerate(self.order)}
        self.slide.start()

    def _slide(self) -> None:
        """One step towards the slots, a third of the way each time."""
        moving = False
        for i, key in enumerate(self.order):
            if key == self.lifted:
                continue
            slot = self._slot(i)
            way = slot - self.at[key]
            if way.manhattanLength() < 1:
                self.at[key] = slot
            else:
                self.at[key] += way * 0.34
                moving = True
        if not moving:
            self.slide.stop()
        self.update()

    def resizeEvent(self, _event) -> None:  # noqa: N802
        self._fit()
        self._settle()

    # -- the finger ------------------------------------------------------------------
    def _hit(self, pos: QPointF) -> Any:
        return next((key for key in self.order if self.tile_rect(key).contains(pos)), None)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.pressed, self.pressed_at = self._hit(event.position()), event.position()
        self.update()
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        event.accept()
        if self.pressed is None or not self.movable or len(self.order) < 2:
            return
        pos = event.position()
        if self.lifted is None:
            if (pos - self.pressed_at).manhattanLength() < self.PUSH_PX:
                return
            self.lifted = self.pressed
            self.grip = self.pressed_at - self.at[self.lifted]
        # It stays on the grid: past the edge it would be cut off.
        spot = pos - self.grip
        self.at[self.lifted] = QPointF(
            max(6.0, min(self.width() - self.tile_w - 6, spot.x())),
            max(6.0, min(self.height() - self.tile_h - 6, spot.y())))
        middle = self.at[self.lifted] + QPointF(self.tile_w / 2, self.tile_h / 2)

        def distance(index: int) -> float:
            way = self._slot(index) + QPointF(self.tile_w / 2, self.tile_h / 2) - middle
            return math.hypot(way.x(), way.y())

        target = min(range(len(self.order)), key=distance)
        if self.order[target] != self.lifted:
            self.order.remove(self.lifted)
            self.order.insert(target, self.lifted)
            self._start_slide()
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        event.accept()
        pressed, self.pressed = self.pressed, None
        if self.lifted is not None:
            self.lifted = None
            self._start_slide()
            if self.order != list(self.items):
                self.items = {key: self.items[key] for key in self.order}
                self.arranged.emit(list(self.order))
        elif pressed is not None and self._hit(event.position()) == pressed:
            self.tapped.emit(pressed)
        self.update()

    # -- painting --------------------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        for number, key in enumerate(self.order, 1):
            if key != self.lifted:
                self._put(p, key, number)
        if self.lifted is not None:
            self._put(p, self.lifted, self.order.index(self.lifted) + 1)
        p.end()

    def _put(self, p: QPainter, key: Any, number: int) -> None:
        """One tile where it is at this moment, with its badge."""
        item = self.items[key]
        tile = self._tile(item)
        at = QPointF(round(self.at[key].x()), round(self.at[key].y()))
        p.save()
        if key == self.lifted:
            # A little larger and with a shadow under it: it is in the hand.
            rect = QRectF(at.x(), at.y(), self.tile_w, self.tile_h)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.translate(rect.center())
            p.scale(1.06, 1.06)
            p.translate(-rect.center())
            paint_shadow(p, rect.adjusted(2, 2, -2, -2), 11, 8, 22, QColor(40, 32, 20), 0.30)
        p.drawPixmap(at, tile)
        text = str(number) if self.movable else item.mark
        if text:
            badge = self._badge(text)
            p.drawPixmap(at + QPointF(round(self.tile_w - 7 - badge.deviceIndependentSize().width()),
                                      7), badge)
        p.restore()

    def _blank(self, width: float, height: float) -> QPixmap:
        ratio = self.devicePixelRatioF()
        picture = QPixmap(math.ceil(width * ratio), math.ceil(height * ratio))
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.GlobalColor.transparent)
        return picture

    def _tile(self, item: Item) -> QPixmap:
        """One tile without its badge, drawn once and from then on only moved.

        Drawn afresh for every step of a push, fifteen of them took the Pi
        35 ms, and the tiles stuttered behind the finger.
        """
        shown = item.key == self.shown
        held = item.key == self.pressed and self.lifted is None
        look = (shown, held, self.tile_w, self.devicePixelRatioF())
        kept = self.tiles.get(item.key)
        if kept is not None and kept[0] == look:
            return kept[1]
        tile = self._blank(self.tile_w, self.tile_h)
        p = QPainter(tile)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0, 0, self.tile_w, self.tile_h).adjusted(2, 2, -2, -2)
        p.setPen(QPen(theme.AMBER, 4) if shown else QPen(theme.LINE_2, 2))
        p.setBrush(theme.PRESSED if held else theme.INK_2)
        p.drawRoundedRect(rect, 11, 11)
        sheet = QRectF(rect.left() + 10, rect.top() + 9, rect.width() - 20,
                       (rect.width() - 20) / 1.5)
        paint_template(p, sheet.adjusted(0.5, 0.5, -0.5, -0.5), item.layout, item.picture,
                       item.place, item.over, radius=4)
        name = theme.font(13, bold=shown)
        p.setFont(name)
        p.setPen(theme.BONE if shown or self.movable else theme.DIM)
        top = sheet.bottom() + 2
        p.drawText(QRectF(rect.left() + 5, top, rect.width() - 10, rect.bottom() - top - 1),
                   int(Qt.AlignmentFlag.AlignCenter),
                   QFontMetricsF(name).elidedText(item.name, Qt.TextElideMode.ElideRight,
                                                  rect.width() - 12))
        p.end()
        self.tiles[item.key] = (look, tile)
        return tile

    def _badge(self, text: str) -> QPixmap:
        """The place in the row, or a word about the template, for the corner."""
        key = (text, self.tile_w)
        if key not in self.badges:
            # "propio" is longer than "eigen", and with all templates on one page
            # the tiles are small. The badge must not reach over the next tile.
            room = self.tile_w - 12
            for size in (13, 12, 11):
                face = theme.font(size, bold=True)
                word = QFontMetricsF(face).horizontalAdvance(text)
                if word + 12 <= room:
                    break
            width = max(26.0, min(word + 16, room))
            badge = self._blank(width, 26)
            p = QPainter(badge)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.BONE)
            pill = QRectF(0, 0, width, 26)
            p.drawRoundedRect(pill, 13, 13)
            p.setPen(theme.INK_2)
            p.setFont(face)
            p.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), text)
            p.end()
            self.badges[key] = badge
        return self.badges[key]
