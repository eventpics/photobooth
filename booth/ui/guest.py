"""The guest screen: start, countdown, review, result.

Every measurement is a pixel of the fixed 1920 x 1080 stage. The sequence
itself still lives in BoothSession; this screen only shows its state and calls
its actions - exactly as the web page did, only without a network in between.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QImageReader, QPainter,
                           QPainterPath, QPen,
                           QPixmap)
from PySide6.QtWidgets import QAbstractButton, QWidget

from booth.session import MAX_COPIES, BoothSession, BoothSettings

from . import theme
from .preview import create_preview
from .sheets import LightCard, NoteOverlay, Overlay, PictureCard, StatusCard, overall
from .widgets import (Banner, Button, CountdownText, Flash, Label, Panel, Picture,
                      RoundedCorners, SvgView, TimeBar, Toast, load_picture,
                      paint_shadow, place, put, put_centered, qr_svg)

log = logging.getLogger(__name__)

SHADOW = QColor(60, 50, 35)

# -- Geometry of the stage ----------------------------------------------------------
#: 5 mm stay clear all round (theme.SAFE_MARGIN_PX). Not by shrinking the
#: stage - that would stop the dimmer behind an enlarged picture covering the
#: screen - but by insetting the elements that far.
RAND = theme.SAFE_MARGIN_PX
BAR_X, BAR_Y, BAR_H = RAND, RAND, 68
#: The live image. It comes within 32 pixels of the galleries and leaves room
#: at the bottom for the START button, which floats over it.
#:
#: Exactly 3:2 (1392 / 928), which matters more than it looks. The widget
#: letterboxes whatever does not fit, and at 1394 x 930 the sensor's 3:2 frame
#: was 0.67 pixels too short - which came out as a single bright line along the
#: top edge. Any size here must divide cleanly by 3:2.
PREVIEW = (264, 108, 1392, 928)
#: Corner radius of the live image. Big enough to actually be seen.
PREVIEW_RADIUS = 48
#: During the shot: as large as it goes, but always 3:2.
PREVIEW_FULL = (192, RAND, 1536, 1024)
#: The finished sheet during review and at the end. Smaller than the live
#: image, because labelled buttons sit underneath it - and they must not cover
#: the picture that is being decided about.
#:
#: Ninety pixels shorter than it was. At the first party the question under
#: the picture was read as "print", and the quiet way out beside it was not
#: read at all: children pressed print again and again. So the picture gives
#: up some height, the buttons take it, and the question above them is set
#: large enough to be read from a step back.
STAGE_TOP, STAGE_H = 108, 660
ACTIONS_CY = 952
GALLERY_W, GALLERY_H, GALLERY_GAP = 192, 128, 12
#: The galleries line up with the bar buttons above them: flush left with the
#: status button, flush right with the plus button.
GALLERY_LEFT_X = RAND
GALLERY_RIGHT_X = 1920 - RAND - GALLERY_W
#: The two answers to every question on this screen: keep or delete, yes or
#: no, and the numbers beside them. One size for all of them, wide enough for
#: a thumb and low enough to stay clear of the time bar at the bottom edge.
PILL_W, PILL_H = 300, 148
#: How long the result screen stays when it has nothing left to offer: no
#: printer, no gallery, no code to scan. Long enough to see the picture, short
#: enough that the next guests are not kept waiting.
DONE_QUICK_S = 10.0
#: The format tiles on the start screen. They sit over the top edge of the
#: live image: between the bar and the picture there is no room, and what the
#: camera shows up there is ceiling anyway.
#: Wide enough that two designs can be told apart at a glance, and tall
#: enough for a name under the sheet. The old 164 x 124 showed four
#: sketches that all read as "a sheet with boxes on it".
FORMAT_W, FORMAT_H, FORMAT_GAP, FORMAT_Y = 220, 170, 18, 20
#: The strip under the sheet that carries the name.
FORMAT_NAME_H = 30
#: Where the row of templates may stand. Left of it sit the power and
#: settings buttons, right of it the light controls, and a tile that runs
#: under either one cannot be tapped. Measured, not guessed: with eleven
#: templates released the row centred itself and put the first tile at
#: x = -348 and the last at 2048, four of them off the screen entirely.
FORMAT_BAND = (238, 1682)
#: How large a tile is in the full grid, and how many stand in a row there.
SHEET_W, SHEET_H, SHEET_COLS, SHEET_GAP = 280, 214, 6, 16
#: Hold this long and the grid opens instead of the template being chosen.
HOLD_MS = 520
#: How much larger the chosen sheet is drawn. Size says "this one" from across
#: the room, where a border colour does not.
FORMAT_GROW = 16


def close_over_picture(parent, *, on_click=None, icon_ratio: float = 0.40, shadow=None):
    """The X that sits on top of a picture: abort a series, close an enlargement.

    Those two are the only buttons that stand on something else rather than on
    the page, so they are the only ones allowed their own look: dark glass
    with a white symbol, which reads on a bright wall and on a dark suit alike.
    One red and one grey X for the same gesture was a difference without a
    meaning.
    """
    return Button(parent, shape="circle", bg=theme.with_alpha(theme.BONE, 0.72),
                  fg=QColor("#FFFFFF"), border=None, icon=theme.ICON_CLOSE,
                  icon_ratio=icon_ratio, shadow=shadow, on_click=on_click)


def answer(parent, *, text: str = "", icon=None, icon_colour=None, on_click=None,
           shape: str = "pill", icon_ratio: float = 0.42, shadow=None) -> "Button":
    """Every answer a guest gives looks the same.

    There used to be five different fills on this screen: amber for start,
    green for keep, bone for delete, a third shade for yes and no, and a bare
    outline for done. Nobody could say what the colours meant, and the one
    that mattered least was the loudest.

    So: one style for every answer. What the button does is in its word or its
    symbol, and only the symbol carries colour - a green check, a red bin.
    Loud is reserved for START, quiet for the way back.
    """
    return Button(parent, shape=shape, bg=theme.INK_3,
                  fg=icon_colour or theme.BONE, border=theme.LINE, border_w=2,
                  font=theme.font(38, bold=True), text=text, icon=icon,
                  icon_ratio=icon_ratio, shadow=shadow, on_click=on_click)
ROW_GAP = 38

#: How far a round button beside START stays clear of the bottom edge. START
#: itself runs into the edge; a circle doing the same would look sawn off.
FLOAT_LIFT = 30
THUMB_W, THUMB_H, THUMB_FRAME = 112, 75, 4

#: States in which only the picture matters: no buttons, no gallery.
ONLY_PICTURE = ("ready", "countdown", "capturing")

#: States in which a run is under way and nothing has been decided yet. The
#: abort button only appears there - review and result already have labelled
#: buttons that say the same thing more plainly.
ABBRECHBAR = ("ready", "await", "countdown", "capturing", "composing")


#: Paper with nothing drawn on it yet, and what a place on it looks like. As
#: soon as the sheet is there, its places take their tint from it: see
#: theme.place_on.
BARE_SHEET = QColor("#EFEBE1")
BARE_PLACE = theme.place_on(BARE_SHEET)


class SheetProgress(QWidget):
    """The sheet as it stands, between two shots of a series.

    What used to be here was the live image, and then the shot just taken.
    Both answer a question nobody asked. The question on this screen is
    whether to repeat the last one or carry on, and to decide it a guest
    needs to know two things: how the last one came out, and how many are
    still to come.

    So this is the sheet itself: the pictures already taken sit in their
    places, the empty places carry the number of the shot that will land
    there. Four boxes with a two, a three and a four in them say "three
    more" without a word of text, in any language, from across the room.
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.frames: list[list[float]] = []
        self.text_area: list[float] | None = None
        self.shots: list[Path] = []
        self.sheet: QPixmap | None = None
        self.place = BARE_PLACE
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_plan(self, layout: dict[str, Any], shots: list[Path],
                 sheet: QPixmap | None, place: QColor) -> None:
        neu = (layout.get("frames") or [], layout.get("text_area"), list(shots), sheet, place)
        alt = (self.frames, self.text_area, self.shots, self.sheet, self.place)
        if neu == alt:
            return
        self.frames, self.text_area, self.shots, self.sheet, self.place = neu
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        if not self.frames:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        blatt = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        weg = QPainterPath()
        weg.addRoundedRect(blatt, 14, 14)
        paint_shadow(p, blatt, 14, 10, 30, QColor(60, 50, 35), 0.16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BARE_SHEET)
        p.drawPath(weg)
        if self.sheet is not None and not self.sheet.isNull():
            p.save()
            p.setClipPath(weg)
            p.drawPixmap(blatt.toRect(), self.sheet)
            p.restore()
        platz = self.place
        for i, f in enumerate(self.frames):
            kasten = QRectF(blatt.left() + f[0] * blatt.width(),
                            blatt.top() + f[1] * blatt.height(),
                            f[2] * blatt.width(), f[3] * blatt.height())
            radius = min(kasten.width(), kasten.height()) * 0.045
            if i < len(self.shots):
                self._picture(p, kasten, radius, self.shots[i])
            else:
                self._empty(p, kasten, radius, platz, i + 1)
        p.end()

    @staticmethod
    def _picture(p: QPainter, kasten: QRectF, radius: float, pfad: Path) -> None:
        pm = load_picture(pfad, round(kasten.width()), round(kasten.height()), cover=True)
        feld = QPainterPath()
        feld.addRoundedRect(kasten, radius, radius)
        p.save()
        p.setClipPath(feld)
        if pm.isNull():
            p.fillPath(feld, QColor("#DCD6C9"))
        else:
            p.drawPixmap(kasten.toRect(), pm)
        p.restore()

    @staticmethod
    def _empty(p: QPainter, kasten: QRectF, radius: float,
               platz: QColor, nummer: int) -> None:
        """A place still to be filled, with the number of the shot that fills it.

        Opaque, like the photograph that is going to cover it. Letting the
        design show through showed a sheet that will never be printed: in a
        moment there is a face there, not a fir branch.
        """
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(platz)
        p.drawRoundedRect(kasten, radius, radius)
        p.setPen(QColor(255, 255, 255, 165))
        p.setFont(theme.font(kasten.height() * 0.52, bold=True))
        p.drawText(kasten, Qt.AlignmentFlag.AlignCenter, str(nummer))


class FormatTile(QAbstractButton):
    """What the sheet will look like, as a small sketch to tap.

    The guests pick the format here, so the tile shows the thing itself: a
    sheet of paper with the pictures on it. A word like "grid3_text" says
    nothing to anyone standing in front of the booth.
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.layout_data: dict[str, Any] = {}
        self.layout_id = ""
        #: What is written under the sheet. The design when the host released
        #: several, otherwise the arrangement: four tiles all saying
        #: "Tannenzweige" would tell a guest nothing.
        self.tile_name = ""
        self.selected = False
        #: The chosen background, as the thumbnail the warm-up drew. Without
        #: it the tile showed a blank cream sheet, so a guest picking a format
        #: at Christmas saw no trace of the Christmas design they would get.
        self.sheet: QPixmap | None = None
        self.place = BARE_PLACE
        #: Whether the sheet goes over the pictures instead of behind them.
        #: A scene is artwork with holes cut in it and the photographs sit
        #: underneath, so a place drawn on top of it would stand over the
        #: edge of its frame wherever that frame is tilted.
        self.sheet_over = False
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.BlankCursor)
        #: Held down rather than tapped. A guest who wants to know what a
        #: template really looks like should not have to start a session to
        #: find out, and a sketch at this size cannot answer the question.
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.setInterval(HOLD_MS)
        self._hold.timeout.connect(self._held)
        self._was_held = False
        self._from = 0.0
        self._moved = 0.0
        #: Where on the screen the finger came down last.
        self.pressed_at = QPointF()
        self.pressed.connect(self._hold.start)
        self.released.connect(self._hold.stop)

    held = Signal(str)
    dragged = Signal(float)

    def _held(self) -> None:
        self._was_held = True
        self.held.emit(self.layout_id)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._from = event.position().x()
        self._moved = 0.0
        self.pressed_at = event.globalPosition()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        # Sideways means the row is being pushed along, not that this tile
        # is being chosen. Ten pixels, because a finger on glass never
        # stands still and three would fire on every tap.
        dx = event.position().x() - getattr(self, "_from", event.position().x())
        if abs(dx) > 10 or self._moved:
            self._moved += dx
            self._hold.stop()
            self._was_held = True
            self.dragged.emit(dx)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        # A hold or a drag has already done its work; letting go must not
        # also count as choosing, or looking would start a session.
        if self._was_held:
            self._was_held = False
            self._moved = 0.0
            self._hold.stop()
            self.setDown(False)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def set_layout(self, layout: dict[str, Any], name: str = "") -> None:
        self.layout_data = layout
        self.layout_id = layout.get("id", "")
        self.tile_name = name or layout.get("name", "")
        self.update()

    def set_sheet(self, bild: QPixmap | None, place: QColor,
                  ueber: bool = False) -> None:
        if (bild is self.sheet and place == self.place
                and ueber == self.sheet_over):
            return
        self.sheet, self.place, self.sheet_over = bild, place, ueber
        self.update()

    def set_selected(self, on: bool) -> None:
        if on != self.selected:
            self.selected = on
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        # The chosen sheet is marked three times over, because a thin dark
        # border was not read at a glance: it is larger, it is the only one at
        # full strength, and it carries the accent ring the rest do not.
        if self.selected:
            rect = rect.adjusted(2, 2, -2, -2)
            p.setPen(QPen(theme.AMBER, 5))
            p.setBrush(theme.INK_2)
            p.drawRoundedRect(rect.adjusted(-3, -3, 3, 3), 16, 16)
        p.setPen(QPen(theme.AMBER if self.selected else theme.with_alpha(theme.BONE, 0.30),
                      5 if self.selected else 2))
        # The card itself is opaque even when it is not the chosen one. The
        # row of tiles reaches down over the dark preview, and a translucent
        # card turned the name under the sheet into grey on near black.
        p.setBrush(theme.INK_2)
        p.drawRoundedRect(rect, 14, 14)
        # Only the contents are held back, not the card: that is enough,
        # because the chosen tile is also larger and carries the ring.
        if not self.selected:
            p.setOpacity(0.62)
        # The sheet itself, in the proportions it is printed in.
        innen = rect.adjusted(11, 10, -11, -(FORMAT_NAME_H + 4))
        blatt = QRectF(innen.left(), innen.top(), innen.width(), innen.width() / 1.5)
        if blatt.height() > innen.height():
            blatt.setHeight(innen.height())
            blatt.setWidth(blatt.height() * 1.5)
        blatt.moveCenter(innen.center())
        p.setPen(QPen(theme.with_alpha(theme.BONE, 0.25), 1))
        p.setBrush(BARE_SHEET)
        p.drawRoundedRect(blatt, 5, 5)

        def blatt_malen() -> None:
            if self.sheet is None or self.sheet.isNull():
                return
            weg = QPainterPath()
            weg.addRoundedRect(blatt, 5, 5)
            p.save()
            p.setClipPath(weg)
            p.drawPixmap(blatt.toRect(), self.sheet)
            p.restore()

        if not self.sheet_over:
            blatt_malen()
        p.setPen(Qt.PenStyle.NoPen)
        # Opaque, and at full strength even on a tile that is not chosen.
        # A photograph is opaque: letting the motif show through promised a
        # sheet where it runs on behind the pictures, and it does not, there
        # will be a face there. The dimming of an unchosen tile has to stop
        # at these four boxes, because dimming is done against what is
        # already painted, which here is the motif itself.
        p.save()
        p.setOpacity(1.0)
        fuellung = self.place
        winkel = self.layout_data.get("angles") or []
        for i, f in enumerate(self.layout_data.get("frames") or []):
            kasten = QRectF(blatt.left() + f[0] * blatt.width(),
                            blatt.top() + f[1] * blatt.height(),
                            f[2] * blatt.width(), f[3] * blatt.height())
            dreh = float(winkel[i]) if i < len(winkel) else 0.0
            p.save()
            if dreh:
                p.translate(kasten.center())
                p.rotate(-dreh)
                kasten = QRectF(-kasten.width() / 2, -kasten.height() / 2,
                                kasten.width(), kasten.height())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fuellung)
            p.drawRoundedRect(kasten, 2, 2)
            # Numbered, because a guest standing in front of a four picture
            # sheet wants to know which box the next shot goes into, and a
            # row of identical grey rectangles does not say.
            if min(kasten.width(), kasten.height()) >= 16:
                p.setPen(QColor("#3C372F"))
                p.setFont(theme.font(min(15.0, kasten.height() * 0.5), bold=True))
                p.drawText(kasten, int(Qt.AlignmentFlag.AlignCenter), str(i + 1))
            p.restore()
        p.restore()
        if self.sheet_over:
            blatt_malen()
        p.setPen(Qt.PenStyle.NoPen)
        if self.tile_name:
            p.setOpacity(1.0)
            schild = QRectF(rect.left(), blatt.bottom() + 3,
                            rect.width(), rect.bottom() - blatt.bottom() - 5)
            p.setPen(theme.BONE if self.selected else theme.DIM)
            p.setFont(theme.font(21, bold=self.selected))
            # Elided, because "Botanisch, zart" is longer than the tile and a
            # name cut off mid-letter looks like a fault rather than a choice.
            masse = QFontMetrics(p.font())
            p.drawText(schild, int(Qt.AlignmentFlag.AlignCenter),
                       masse.elidedText(self.tile_name, Qt.TextElideMode.ElideRight,
                                        int(schild.width()) - 8))
        p.end()


class RowArrow(QAbstractButton):
    """A chevron at the end of the row, shown only when more is that way.

    The row can be dragged, but a guest at a party does not try dragging a
    thing that looks like it already shows everything. The chevron is the
    only sign that there is more, so it appears exactly when there is.
    """

    W, H = 46, 92

    def __init__(self, parent: QWidget, rechts: bool) -> None:
        super().__init__(parent)
        self.rechts = rechts
        self.setFixedSize(self.W, self.H)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.BlankCursor)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.INK_2 if not self.isDown() else theme.PRESSED)
        p.drawRoundedRect(rect, 14, 14)
        p.setPen(QPen(theme.DIM, 4, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        m, b = rect.center(), 9
        weg = QPainterPath()
        if self.rechts:
            weg.moveTo(m.x() - b / 2, m.y() - b)
            weg.lineTo(m.x() + b / 2, m.y())
            weg.lineTo(m.x() - b / 2, m.y() + b)
        else:
            weg.moveTo(m.x() + b / 2, m.y() - b)
            weg.lineTo(m.x() - b / 2, m.y())
            weg.lineTo(m.x() + b / 2, m.y() + b)
        p.drawPath(weg)
        p.end()


class FormatRow(QWidget):
    """The band the template tiles live in, and the only thing that scrolls.

    A container and not loose tiles, because a container clips: a tile
    dragged past the edge has to disappear under the buttons rather than
    over them. With eleven templates released the old row centred itself and
    put the first tile at x = -348 and the last at 2048, four of them off
    the screen and untappable.
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.offset = 0.0
        self.content = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)

    def clamp(self) -> None:
        kleinst = min(0.0, self.width() - self.content)
        self.offset = max(kleinst, min(0.0, self.offset))

    def pan(self, dx: float) -> None:
        self.offset += dx
        self.clamp()

    def can_pan(self, rechts: bool) -> bool:
        if self.content <= self.width():
            return False
        return self.offset < -0.5 if not rechts else self.offset > self.width() - self.content + 0.5


class FormatZoom(Overlay):
    """One template, large. What a 220 pixel sketch cannot answer.

    Tapped twice or held down. A single tap only chooses, so that looking
    closely never gets in the way of taking the picture.

    The same enlargement as a picture from the gallery: the screen behind
    goes dark, the X sits in the top right corner, and a tap beside the
    sheet closes. A second way of leaving a full screen view, explained in
    words at the bottom, was one too many.
    """

    SHEET_W, SHEET_H = 1180, 787
    CLOSE = 88

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, dim=0.92)
        self.close_btn = close_over_picture(
            self, icon_ratio=0.42, shadow=(SHADOW, 0.25, 4, 14),
            on_click=self.close_overlay)
        put(self.close_btn, theme.STAGE_W - RAND - self.CLOSE, RAND,
            self.CLOSE, self.CLOSE)
        self.sheet: QPixmap | None = None
        self.place = BARE_PLACE
        #: Whether the sheet goes over the pictures instead of behind them.
        #: A scene is artwork with holes cut in it and the photographs sit
        #: underneath, so a place drawn on top of it would stand over the
        #: edge of its frame wherever that frame is tilted.
        self.sheet_over = False
        self.data: dict[str, Any] = {}
        self.title = ""
        self.hide()

    def show_one(self, lay: dict[str, Any], name: str, blatt: QPixmap | None,
                 place: QColor, ueber: bool = False) -> None:
        self.data, self.title, self.sheet, self.place = lay, name, blatt, place
        self.sheet_over = ueber
        self.open()
        self.close_btn.raise_()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        blatt = QRectF(0, 0, self.SHEET_W, self.SHEET_H)
        blatt.moveCenter(QRectF(self.rect()).center() + QPointF(0, 10))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BARE_SHEET)
        p.drawRoundedRect(blatt, 14, 14)
        def blatt_malen() -> None:
            if self.sheet is None or self.sheet.isNull():
                return
            weg = QPainterPath()
            weg.addRoundedRect(blatt, 14, 14)
            p.save()
            p.setClipPath(weg)
            p.drawPixmap(blatt, self.sheet, QRectF(self.sheet.rect()))
            p.restore()

        if not self.sheet_over:
            blatt_malen()
        winkel = self.data.get("angles") or []
        for i, f in enumerate(self.data.get("frames") or []):
            kasten = QRectF(blatt.left() + f[0] * blatt.width(),
                            blatt.top() + f[1] * blatt.height(),
                            f[2] * blatt.width(), f[3] * blatt.height())
            dreh = float(winkel[i]) if i < len(winkel) else 0.0
            p.save()
            if dreh:
                p.translate(kasten.center())
                p.rotate(-dreh)
                kasten = QRectF(-kasten.width() / 2, -kasten.height() / 2,
                                kasten.width(), kasten.height())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.place)
            p.drawRoundedRect(kasten, 6, 6)
            p.setPen(QColor("#3C372F"))
            p.setFont(theme.font(min(84.0, kasten.height() * 0.46), bold=True))
            p.drawText(kasten, int(Qt.AlignmentFlag.AlignCenter), str(i + 1))
            p.restore()
        if self.sheet_over:
            blatt_malen()
        p.setPen(QColor("#FAF3E4"))
        p.setFont(theme.font(40, bold=True))
        p.drawText(QRectF(0, blatt.top() - 76, self.width(), 54),
                   int(Qt.AlignmentFlag.AlignCenter), self.title)
        p.end()


class _Bridge(QObject):
    """Carries results from background threads back into the interface."""

    toast = Signal(str)
    status = Signal(dict)


class GuestScreen(QWidget):
    def __init__(self, parent: QWidget, backend, on_settings=None) -> None:
        super().__init__(parent)
        self.setFixedSize(theme.STAGE_W, theme.STAGE_H)
        self.backend = backend
        self.session: BoothSession = backend.session
        self.on_settings = on_settings
        #: Called on every change of state: (new, previous).
        self.on_state_change = None

        self.state: str | None = None
        self.view: dict[str, Any] = {}
        self.settings = BoothSettings.from_config(backend.config)
        self.status: dict[str, Any] = {}
        self.gallery_key: tuple = ()
        self.gallery_read = 0.0
        self.selected: Path | None = None
        #: Where the printing question stands: ask, copies, sent, or nothing
        #: to ask because no printer is attached.
        self.print_step = "ask"
        #: The answer to that question, written where it was asked.
        self.print_note = ""
        self.thumb_key: tuple = ()
        self.qr_for: tuple[str, str] | None = None
        self.links_checked = 0.0
        self.printing = False
        self.buttons_key: tuple = ()
        self.blink_on = True
        self._aspects: dict[Path, float] = {}

        self.bridge = _Bridge()
        self.bridge.toast.connect(self._toast)
        self.bridge.status.connect(self._on_status)

        self._build()
        self._layout_bar()

        self.poll = QTimer(self)
        self.poll.timeout.connect(self._tick)
        self.poll.start(100)
        #: The digit is driven by the clock, not by the poll - it jumped otherwise.
        self.count_timer = QTimer(self)
        self.count_timer.timeout.connect(self._update_count)
        self.blink = QTimer(self)
        self.blink.timeout.connect(self._blink)
        self.blink.start(800)

        threading.Thread(target=self._status_loop, name="ui-status", daemon=True).start()
        self._tick()

    # -- building -------------------------------------------------------------------
    def _build(self) -> None:
        bar_shadow = (SHADOW, 0.08, 2, 8)
        self.lamp = Button(self, shadow=bar_shadow, on_click=self._on_lamp)
        self.lamp.dot = theme.FAINT
        self.gear = Button(self, icon=theme.ICON_GEAR, icon_ratio=0.48, shadow=bar_shadow,
                           on_click=self._on_settings)
        self.light_down = Button(self, text="−", font=theme.font(24), shadow=bar_shadow,
                                 on_click=lambda: self._light_step(-1))
        self.light_value = Button(self, text="", font=theme.font(16), fg=theme.DIM,
                                  shadow=bar_shadow, on_click=self._on_light_value)
        self.light_up = Button(self, text="+", font=theme.font(24), shadow=bar_shadow,
                               on_click=lambda: self._light_step(1))
        self.bar = [self.lamp, self.gear, self.light_down, self.light_value, self.light_up]
        self._sync_light_buttons()

        self.gallery: list[Picture] = []

        self.preview = create_preview(self, self.backend.camera)
        place(self.preview, *PREVIEW)
        # Round off the corners of the live image. Sits above the image and
        # below everything that stands on it.
        self.preview_corners = RoundedCorners(self, radius=PREVIEW_RADIUS)
        place(self.preview_corners, *PREVIEW)
        # Explicitly raised: the live image is underneath and already exists,
        # otherwise the corners would have no effect.
        self.preview_corners.raise_()
        self.count = CountdownText(self)
        place(self.count, *PREVIEW)
        # On a Pi with no real camera: do not quietly show a test pattern,
        # say what is going on.
        self.camera_banner = Banner(self, "Kamera nicht erreichbar",
                                    "Die Box versucht es gleich noch einmal. Hilft das nicht: "
                                    "Kamerakabel prüfen und die Box neu starten.")
        place(self.camera_banner, PREVIEW[0] + 175, PREVIEW[1] + 300, PREVIEW[2] - 350, 300)
        self.camera_banner.setVisible(self.camera_lost())
        # No stick, no pictures. This has to sit above everything, the live
        # image and the buttons included - otherwise somebody taps START and
        # wonders why nothing happens.
        self.usb_banner = Banner(
            self, "USB-Stick fehlt",
            "Die Bilder gehören euch und ihr nehmt sie auf dem Stick mit. "
            "Ohne ihn macht die Box keine Aufnahmen. Steckt den Stick an, "
            "dann geht es sofort weiter.")
        place(self.usb_banner, theme.STAGE_W / 2 - 540, theme.STAGE_H / 2 - 190, 1080, 380)
        self.usb_banner.hide()

        #: The sheet between two shots of a series, with the places still to
        #: be filled. Behind the enlarged picture, never over it.
        self.sheet_view = SheetProgress(self)
        self.sheet_view.hide()
        #: How far the series has come, in words, above the sheet.
        self.progress = Label(self, theme.font(68, bold=True, spacing=2), theme.BONE)
        self.progress.hide()
        self.result = Picture(self, radius=5, cover=False, shadow_alpha=0.22,
                              background=theme.INK_2)
        self.result.hide()

        self.qr_panel = Panel(self)
        self.qr = SvgView(self.qr_panel)
        place(self.qr, 14, 14, 190, 190)
        self.qr_text = Label(self.qr_panel, theme.font(16), theme.DIM)
        self.qr_text.set_text("Scannen und\naufs Handy holen")
        place(self.qr_text, 0, 212, 218, 46)
        # The same box before the code exists. Until now the space beside the
        # picture stayed empty while the upload ran, and nothing said whether
        # anything was happening at all.
        self.qr_wait = Label(self.qr_panel, theme.font(19, bold=True), theme.BONE)
        place(self.qr_wait, 10, 60, 198, 120)
        self.qr_wait.hide()
        self.qr_panel.resize(218, 270)
        self.qr_panel.hide()

        self.thumbs: list[Picture] = []

        # The line above the buttons. It asks the question, so it is set in
        # the same size as the answers rather than as a caption.
        self.kicker = Label(self, theme.font(42, bold=True, spacing=1), theme.BONE)
        # A tab on the bottom edge, not a pill in the middle of the picture:
        # see how the row is placed below.
        self.start_btn = Button(self, shape="pill",
                                bg=theme.AMBER, fg=theme.START_TEXT, border=None,
                                font=theme.font(57, bold=True), text="START",
                                subfont=theme.font(24, weight=QFont.Weight.DemiBold),
                                shadow=(theme.AMBER, 0.28, 6, 18),
                                on_click=self._on_start)
        round_shadow = (SHADOW, 0.16, 6, 18)
        self.redo_btn = answer(self, shape="circle", icon=theme.ICON_REDO, icon_ratio=0.48,
                               shadow=round_shadow, on_click=lambda: self._act("redo_last"))
        # Stadium, not circle: as circles at this size they reached down over
        # the time bar at the bottom edge. The wider shape also matches the
        # answers to the printing question right beside them in the flow.
        self.keep_btn = answer(self, icon=theme.ICON_CHECK, icon_colour=theme.SAGE,
                               shadow=round_shadow, on_click=lambda: self._act("keep"))
        self.discard_btn = answer(self, icon=theme.ICON_TRASH, icon_colour=theme.ERR,
                                  shadow=round_shadow, on_click=lambda: self._act("discard"))
        # Abort, top right. One press, two meanings: if a shot is running it
        # alone is thrown away and the series waits on; if none is running the
        # series is meant. Deliberately without a confirmation - that would
        # cost exactly the seconds you press the button for.
        self.abort_btn = close_over_picture(self, icon_ratio=0.38, shadow=bar_shadow,
                                            on_click=self._on_abort)
        place(self.abort_btn, theme.STAGE_W - RAND - 72, RAND, 72, 72)
        self.abort_btn.hide()
        # Drucken ist eine Frage, kein Knopf, der mehrfach gedrückt werden kann.
        # Am ersten Abend haben Kinder den alten Knopf gedrückt, so oft er sich
        # drücken liess: vier Ausdrucke desselben Bildes, und das Fertig daneben
        # hat niemand gesehen.
        self.print_yes = answer(self, text="Ja", on_click=lambda: self._print_step("copies"))
        self.print_no = answer(self, text="Nein", on_click=lambda: self._act("cancel"))
        self.copy_btns: list[Button] = []
        self.print_cancel = self._ghost("Zurück", lambda: self._print_step("ask"))
        self.done_btn = answer(self, text="Fertig", on_click=lambda: self._act("cancel"))
        self.back_btn = self._ghost("Zurück", lambda: self._act("cancel"))
        self.layout_btns: list[Button] = []
        #: The format switch at the top of the start screen. One chip per
        #: enabled format; with a single one enabled there is nothing to
        #: switch and the row stays away entirely.
        self.format_btns: list[FormatTile] = []
        #: When, where and on which template the last tap in the row landed.
        self._last_tap: tuple[float, QPointF, str] | None = None
        #: The last tile in the row when not everything fits, and the grid
        #: it opens. Built once: a guest holding a tile down must not wait
        #: for widgets to be created.
        self._format_data: tuple[list, dict] = ([], {})
        self._row_for: tuple = ()
        #: The band the tiles live in, and the two chevrons that say there
        #: is more to either side. Built once: a guest pushing the row must
        #: not wait for widgets to be made.
        self.format_row = FormatRow(self)
        self.row_left = RowArrow(self, rechts=False)
        self.row_right = RowArrow(self, rechts=True)
        self.row_left.clicked.connect(lambda: self._scroll_row(+1))
        self.row_right.clicked.connect(lambda: self._scroll_row(-1))
        self.row_left.hide()
        self.row_right.hide()
        self.format_zoom = FormatZoom(self)
        self.actions = [self.kicker, self.start_btn, self.redo_btn, self.keep_btn,
                        self.discard_btn, self.done_btn, self.back_btn,
                        self.print_yes, self.print_no, self.print_cancel]
        for w in self.actions:
            w.hide()

        self.timebar = TimeBar(self)
        place(self.timebar, RAND, theme.STAGE_H - RAND - 4,
              theme.STAGE_W - 2 * RAND, 4)
        self.flash = Flash(self)
        place(self.flash, 0, 0, theme.STAGE_W, theme.STAGE_H)

        # The panels at top left and top right sit under the bar, in the same
        # place they had on the web page.
        self.status_overlay = Overlay(self, dim=0.25)
        self.status_card = StatusCard(self.status_overlay)
        self.status_card.move(RAND, 78)
        # Over the status panel, not inside it: the notice has to cover the
        # tile it came from, and the panel is only as wide as six tiles.
        self.note_overlay = NoteOverlay(self)
        self.status_card.tile_tapped.connect(self._show_tile_note)
        self.light_overlay = Overlay(self, dim=0.25)
        self.light_card = LightCard(self.light_overlay, self._light_dragged)
        self.light_card.move(theme.STAGE_W - RAND - self.light_card.width(), 78)
        # Nearly solid: in the enlarged view the picture is the whole point,
        # and the start screen behind it only distracts.
        self.picture_overlay = Overlay(self, dim=0.92)
        self.picture_card = PictureCard(self.picture_overlay, on_print=self._print)
        # Close as a round red button in the top right corner - that is where
        # people look for it, and at 88 pixels (about 15 mm) any finger hits it.
        self.picture_close = close_over_picture(
            self.picture_overlay, icon_ratio=0.42, shadow=(SHADOW, 0.25, 4, 14),
            on_click=lambda: self.picture_overlay.close_overlay())
        self.overlays = [self.status_overlay, self.light_overlay, self.picture_overlay]
        #: The light follows the finger at once; it is saved only once it rests.
        self.light_commit = QTimer(self)
        self.light_commit.setSingleShot(True)
        self.light_commit.setInterval(600)
        self.light_commit.timeout.connect(self._light_commit)
        self.light_pending: int | None = None

        self.toast = Toast(self)

    def _ghost(self, text: str, on_click) -> Button:
        return Button(self, shape="pill", bg=None, fg=theme.DIM, border=theme.LINE, border_w=2,
                      font=theme.font(20), text=text, shadow=None, on_click=on_click)

    def _sync_light_buttons(self) -> None:
        """The three light buttons only exist when the box can dim the lamp.

        With a bought lamp that nobody can control remotely, they disappear. A
        control that does nothing confuses more than it helps. Switch over in
        the settings and they are back immediately.
        """
        dimmbar = bool(getattr(self.backend.light, "dimmable", True))
        for knopf in (self.light_down, self.light_value, self.light_up):
            drin = knopf in self.bar
            if dimmbar and not drin:
                self.bar.append(knopf)
            elif not dimmbar and drin:
                self.bar.remove(knopf)
                knopf.hide()

    def _show_tile_note(self, title: str, value: str, small: str) -> None:
        """The whole text of a status tile, which is cut off on the tile."""
        kopf = f"{title}: {value}" if value else title
        self.note_overlay.show_note(kopf, small or "Nichts weiter zu melden.")
        self.note_overlay.raise_()

    def _sheet_thumb(self, stil: str | None = None) -> tuple[QPixmap | None, QColor]:
        """The thumbnail of one design, and whether it is dark.

        One per design and not one for the box: every tile on the start
        screen now carries its own design, and a guest choosing between a
        Christmas sheet and a plain one has to see which is which.

        Only ever read, never drawn here: the thumbnails are the ones the
        warm-up puts next to the sheet previews after the start. If one is
        not there yet the tile keeps its plain sheet and the next refresh
        picks the picture up, which is better than the guest screen stopping
        to render a background.
        """
        if stil is None:
            stil = str(getattr(self.session.settings, "background_style", "") or "")
        zwischen = self.__dict__.setdefault("_blatt_cache", {})
        if stil in zwischen:
            return zwischen[stil]
        pfad = self.backend.capture_dir / "layouts" / f"swatch-{stil}.png"
        if not pfad.exists():
            return None, BARE_PLACE
        bild = QPixmap(str(pfad))
        zwischen[stil] = (bild, self._place_on(bild))
        return zwischen[stil]

    #: How wide a sheet is kept for a tile. The tile draws it 214 pixels
    #: across, so twice that is sharp on any edge the screen can show, and
    #: a dozen of them cost seven megabytes instead of twenty-eight. The
    #: box has a gigabyte in all.
    TILE_PX = 2 * FORMAT_W

    def _sheet_file(self, layout_id: str) -> tuple[Path | None, Path | None]:
        """Where one entry's sheet and, for a scene, its artwork lie.

        Looked up only, never drawn: a sheet costs about half a second and
        the row holds a dozen. Whatever is missing is drawn by a worker,
        and the refresh a moment later finds it.
        """
        try:
            blatt = self.backend.sheet_base(layout_id, draw=False)
            kunst = self.backend.scene_art(layout_id) if blatt else None
        except Exception:  # noqa: BLE001 - a missing sheet must not stop the screen
            log.exception("Looking for the sheet failed")
            return None, None
        if blatt is None or not Path(blatt).exists():
            return None, None
        return Path(blatt), (Path(kunst) if kunst else None)

    @staticmethod
    def _place_on(bild: QPixmap) -> QColor:
        """What an empty place on this sheet looks like."""
        return BARE_PLACE if bild.isNull() else theme.place_on(theme.tone_of(bild))

    def _small(self, bild: QPixmap) -> QPixmap:
        """The same picture, no wider than a tile can show."""
        if bild.isNull() or bild.width() <= self.TILE_PX:
            return bild
        return bild.scaledToWidth(self.TILE_PX,
                                  Qt.TransformationMode.SmoothTransformation)

    def _sheet_base(self, layout_id: str,
                    draw: bool = True) -> tuple[QPixmap | None, QColor]:
        """The printed sheet without the pictures, at its full size.

        Kept until something about it changes. The backend draws it with the
        code that prints, so the names and the date stand where they will
        stand on the paper, in the host's font and at the millimetres they
        set. Drawing it again here would be a second caption that slowly
        stops matching the first.

        One slot, because only one sheet is ever shown at this size: the one
        a series is filling, or the one a guest is holding a tile down to
        look at. The row has its own, smaller, in _tile_sheet.
        """
        s = self.session.settings
        schluessel = (layout_id, s.background_style, s.event_title,
                      s.event_subtitle, s.caption_font, s.caption_colour,
                      s.caption_size_mm)
        if schluessel == getattr(self, "_basis_key", None):
            return self._basis_pix, self._basis_platz
        try:
            pfad = self.backend.sheet_base(layout_id, draw=draw)
        except Exception:  # noqa: BLE001 - a missing sheet must not stop the screen
            log.exception("Drawing the sheet failed")
            pfad = None
        if pfad is None or not Path(pfad).exists():
            return None, BARE_PLACE
        bild = QPixmap(str(pfad))
        if bild.isNull():
            # Unreadable, so not kept: an empty picture in the slot would
            # leave the sheet blank for the rest of the evening.
            return None, BARE_PLACE
        self._basis_key = schluessel
        self._basis_pix, self._basis_platz = bild, self._place_on(bild)
        return self._basis_pix, self._basis_platz

    def _tile_sheet(self, lay: dict[str, Any]
                    ) -> tuple[QPixmap | None, QColor, bool]:
        """The sheet behind one tile of the row, and which way round it goes.

        The tile used to get the background pattern alone, so a guest saw a
        cream rectangle with grey boxes on it and no sign of what they were
        choosing: no caption, and for a scene not even the television or the
        frames that give it its name. It gets the whole sheet now, the one
        the printer would produce, and draws nothing on top but the numbered
        places where the photographs will go.

        A scene comes back as the artwork with its openings still open, and
        the third value says so: there the places go underneath, as the
        photographs will.

        Kept at the size a tile shows, not at the size it was drawn: a dozen
        full sheets are twenty-eight megabytes, which this box does not have
        to spare.
        """
        kennung = str(lay.get("id") or "")
        s = self.session.settings
        schluessel = (s.background_style, s.event_title, s.event_subtitle,
                      s.caption_font, s.caption_colour, s.caption_size_mm)
        zwischen = self.__dict__.setdefault("_kachel_cache", {})
        eintrag = zwischen.get(kennung)
        if eintrag is not None and eintrag[0] == schluessel:
            return eintrag[1], eintrag[2], eintrag[3]
        ersatz = (*self._sheet_thumb(lay.get("design") or ""), False)
        blatt, kunst = self._sheet_file(kennung)
        if blatt is None:
            self._draw_sheets_soon()
            # The design on its own until then, which is at least the right
            # colour, and for a scene the plain sheet.
            return ersatz
        voll = QPixmap(str(blatt))
        if voll.isNull():
            return ersatz
        platz = self._place_on(voll)
        bild = self._small(voll if kunst is None else QPixmap(str(kunst)))
        if bild.isNull():
            return ersatz
        zwischen[kennung] = (schluessel, bild, platz, kunst is not None)
        return bild, platz, kunst is not None

    def _zoom_sheet(self, lay: dict[str, Any]
                    ) -> tuple[QPixmap | None, QColor, bool]:
        """The same sheet at full size, for the enlargement.

        Read when the view opens and dropped when the next one does: at this
        size one is worth two megabytes.
        """
        kennung = str(lay.get("id") or "")
        bild, platz = self._sheet_base(kennung, draw=False)
        if bild is None:
            self._draw_sheets_soon()
            return self._tile_sheet(lay)
        _, kunst = self._sheet_file(kennung)
        if kunst is None:
            self._zoom_art = None
            return bild, platz, False
        self._zoom_art = QPixmap(str(kunst))
        if self._zoom_art.isNull():
            return bild, platz, False
        return self._zoom_art, platz, True

    def _draw_sheets_soon(self) -> None:
        """Draw the missing sheets of the row, off the interface thread."""
        if getattr(self, "_blaetter_laeuft", False):
            return
        self._blaetter_laeuft = True
        layouts = [str(x.get("id") or "") for x in self._format_data[0]]

        def arbeit() -> None:
            try:
                for kennung in layouts:
                    self.backend.sheet_base(kennung)
            except Exception:  # noqa: BLE001 - a cold cache must never stop the booth
                log.exception("Drawing the tile sheets failed")
            finally:
                self._blaetter_laeuft = False

        threading.Thread(target=arbeit, name="tile-sheets", daemon=True).start()

    def _hide_row(self) -> None:
        """Everything belonging to the template row, gone in one go.

        Hiding the tiles alone was not enough: the chevrons stayed behind
        over the live picture during the countdown and the review, where
        there is no row for them to scroll.
        """
        for kachel in self.format_btns:
            kachel.hide()
        self.format_row.hide()
        self.row_left.hide()
        self.row_right.hide()
        self.format_zoom.hide()

    #: Two taps this close together, in seconds and in pixels, open the large
    #: view. Qt has a double click of its own, but it wants the second one
    #: within five pixels of the first, and no fingertip on glass does that.
    DOUBLE_TAP_S, DOUBLE_TAP_PX = 0.5, 70

    def _tap_format(self, kachel: FormatTile) -> None:
        """One tap chooses a template, two in a row show it large."""
        jetzt, vorher = time.monotonic(), self._last_tap
        self._last_tap = (jetzt, kachel.pressed_at, kachel.layout_id)
        if vorher is not None and jetzt - vorher[0] < self.DOUBLE_TAP_S:
            weg = kachel.pressed_at - vorher[1]
            if math.hypot(weg.x(), weg.y()) < self.DOUBLE_TAP_PX:
                # The one the first tap was meant for. Being chosen makes a
                # tile grow, and by now another may lie under the finger.
                self._last_tap = None
                self._zoom_format(vorher[2])
                return
        self._pick_format(kachel.layout_id)

    def _zoom_format(self, layout_id: str) -> None:
        """Tap a tile twice or hold it down, and it fills the screen."""
        layouts, namen = self._format_data
        lay = next((x for x in layouts if x["id"] == layout_id), None)
        if lay is None:
            return
        self.format_zoom.show_one(lay, namen.get(layout_id, ""),
                                  *self._zoom_sheet(lay))

    def _scroll_row(self, richtung: int) -> None:
        """One tile further along, for whoever would rather tap than push."""
        self.format_row.pan(richtung * (FORMAT_W + FORMAT_GAP))
        self._place_row()

    def _drag_row(self, dx: float) -> None:
        self.format_row.pan(dx)
        self._place_row()

    def _place_row(self) -> None:
        """Put the tiles where the current offset says, and set the arrows."""
        x = self.format_row.offset
        unten = self.format_row.height()
        gewaehlt = self.session.chosen_layout
        for kachel in self.format_btns:
            if kachel.isHidden():
                continue
            w = FORMAT_W + (FORMAT_GROW if kachel.layout_id == gewaehlt else 0)
            h = FORMAT_H + (FORMAT_GROW if kachel.layout_id == gewaehlt else 0)
            put(kachel, x, unten - h, w, h)
            x += w + FORMAT_GAP
        mitte = self.format_row.y() + self.format_row.height() - FORMAT_H / 2 - RowArrow.H / 2
        links = self.format_row.can_pan(False)
        rechts = self.format_row.can_pan(True)
        # Inside the band and over the tiles, not beside it. Outside they
        # reached under the gear on one end and the light controls on the
        # other, which is the very thing the measured band was meant to
        # prevent.
        put(self.row_left, self.format_row.x() + 4, mitte, RowArrow.W, RowArrow.H)
        put(self.row_right,
            self.format_row.x() + self.format_row.width() - RowArrow.W - 4, mitte,
            RowArrow.W, RowArrow.H)
        self.row_left.setVisible(links)
        self.row_right.setVisible(rechts)
        if links:
            self.row_left.raise_()
        if rechts:
            self.row_right.raise_()
        if not self.format_zoom.isHidden():
            # The row is raised on every refresh, ten times a second, and
            # that put it back over the open large view a tick later.
            self.format_zoom.raise_()

    def _sync_formats(self) -> None:
        """One chip per enabled format, centred in the top bar.

        Yesterday the host switched between single picture and the three
        picture strip all evening, and every switch meant going into the
        settings. Now it is where the guests stand: visible before the start,
        gone the moment only one format is enabled.
        """
        layouts = self.session.available_layouts()
        # One design released: the tiles differ by arrangement, so that is what
        # is written. Several: the design is what tells them apart.
        viele = len({lay.get("design") for lay in layouts}) > 1
        namen = {lay["id"]: (lay["design_name"] if viele else lay["name"])
                 for lay in layouts}
        self._format_data = (layouts, namen)
        gewaehlt = self.session.chosen_layout
        if gewaehlt not in {lay["id"] for lay in layouts}:
            gewaehlt = layouts[0]["id"] if layouts else None
            if gewaehlt:
                self.session.choose_layout(gewaehlt)
        while len(self.format_btns) < len(layouts):
            kachel = FormatTile(self.format_row)
            kachel.clicked.connect(lambda _=False, k=kachel: self._tap_format(k))
            kachel.held.connect(self._zoom_format)
            kachel.dragged.connect(self._drag_row)
            kachel.hide()
            self.format_btns.append(kachel)
        for kachel in self.format_btns[len(layouts):]:
            kachel.hide()
        if len(layouts) < 2:
            self.format_row.hide()
            self.row_left.hide()
            self.row_right.hide()
            return

        # The band is measured and not assumed. The buttons on either side
        # move with the safe margin, and a row that ran under the light
        # controls put its last tile out of reach: the minus button caught
        # the tap instead.
        links = self.gear.geometry().right() + 18
        rechts = self.light_down.geometry().left() - 18
        hoehe = FORMAT_H + FORMAT_GROW
        put(self.format_row, links, FORMAT_Y, max(240, rechts - links), hoehe)
        self.format_row.show()
        self.format_row.raise_()

        for kachel, lay in zip(self.format_btns, layouts):
            kachel.set_layout(lay, namen[lay["id"]])
            kachel.set_sheet(*self._tile_sheet(lay))
            kachel.set_selected(lay["id"] == gewaehlt)
            kachel.show()
        breiten = [FORMAT_W + (FORMAT_GROW if lay["id"] == gewaehlt else 0) for lay in layouts]
        self.format_row.content = sum(breiten) + (len(layouts) - 1) * FORMAT_GAP
        if self.format_row.content <= self.format_row.width():
            # Everything fits, so it sits in the middle rather than crowding
            # the left edge.
            self.format_row.offset = (self.format_row.width() - self.format_row.content) / 2
        elif self._row_for != (len(layouts), gewaehlt):
            # Only when the selection actually changed. Doing it on every
            # refresh fought the guest: the screen redraws ten times a
            # second, and each one dragged the row back to the chosen tile,
            # so pushing it sideways did nothing at all.
            self._keep_visible(layouts, breiten, gewaehlt)
        self._row_for = (len(layouts), gewaehlt)
        self.format_row.clamp()
        self._place_row()

    def _keep_visible(self, layouts, breiten, gewaehlt) -> None:
        """Scroll so the chosen template is in the band, if it is not already.

        A guest who picked the ninth has to keep seeing which one is theirs,
        and the row remembers where it was pushed to between refreshes.
        """
        self.format_row.clamp()
        i = next((n for n, lay in enumerate(layouts) if lay["id"] == gewaehlt), -1)
        if i < 0:
            return
        start = sum(breiten[:i]) + i * FORMAT_GAP
        ende = start + breiten[i]
        sicht = -self.format_row.offset
        if start < sicht:
            self.format_row.offset = -start
        elif ende > sicht + self.format_row.width():
            self.format_row.offset = self.format_row.width() - ende

    def _pick_format(self, layout_id: str | None) -> None:
        if layout_id and self.session.choose_layout(layout_id):
            self.buttons_key = None
            self._sync_formats()
            self._redraw()

    def _layout_bar(self) -> None:
        BW, GAP, WERT = 76, 14, 120
        put(self.lamp, BAR_X, BAR_Y, BW, BAR_H)
        put(self.gear, BAR_X + BW + GAP, BAR_Y, BW, BAR_H)
        right = theme.STAGE_W - BAR_X
        put(self.light_up, right - BW, BAR_Y, BW, BAR_H)
        put(self.light_value, right - BW - GAP - WERT, BAR_Y, WERT, BAR_H)
        put(self.light_down, right - BW - GAP - WERT - GAP - BW, BAR_Y, BW, BAR_H)
        self._show_light(self.backend.idle_light())

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), theme.INK)
        p.end()

    # -- tick -----------------------------------------------------------------------
    def _zeige_stick_hinweis(self) -> None:
        """Show and hide the notice as the stick comes and goes.

        Two different sentences, because there are two different situations.
        A stick that is plugged in but not mounted yet is normal right after
        switching on: the udev rule that mounts it needs its time, measured at
        98 seconds on the Pi while the interface was up after 49. Telling the
        guests the stick is missing would send somebody hunting for a stick
        that is sitting right there.
        """
        usb = self.status.get("usb") or {}
        fehlt = usb.get("present") is False
        wartet = fehlt and bool(usb.get("attached"))
        if fehlt:
            if wartet:
                self.usb_banner.set_text(
                    "USB-Stick wird eingebunden",
                    "Der Stick steckt, die Box richtet ihn gerade ein. Das dauert "
                    "nach dem Einschalten einen Moment. Gleich geht es los.")
            else:
                self.usb_banner.set_text(
                    "USB-Stick fehlt",
                    "Die Bilder gehören euch und ihr nehmt sie auf dem Stick mit. "
                    "Ohne ihn macht die Box keine Aufnahmen. Steckt den Stick an, "
                    "dann geht es sofort weiter.")
        if fehlt == self.usb_banner.isVisible():
            return
        self.usb_banner.setVisible(fehlt)
        if fehlt:
            self.usb_banner.raise_()
        else:
            # Under the notice lies the live image, straight off the GPU. It
            # does not repaint itself when something above it disappears -
            # the outline would stay behind otherwise.
            self.preview.update()
            self.update()

    def _tick(self) -> None:
        self.session.tick()
        view = self.session.view()
        self.view = view
        state = view["state"]
        if state != self.state:
            previous, self.state = self.state, state
            self.settings = BoothSettings.from_config(self.backend.config)
            self._enter(state, previous)
        self._zeige_stick_hinweis()
        self._render(view)

    def camera_lost(self) -> bool:
        """On real hardware, but running on the stand-in camera."""
        return not self.backend.mock and getattr(self.backend.camera, "backend", "") == "mock"

    def _enter(self, state: str, previous: str | None) -> None:
        if self.on_state_change is not None:
            self.on_state_change(state, previous)
        # If someone triggers a shot while an overlay is open, the screen
        # belongs to the sequence again.
        if previous is not None:
            for overlay in self.overlays:
                overlay.close_overlay()
        only_picture = state in ONLY_PICTURE
        # Status, settings and light exist only on the start screen. Halfway
        # through a series they distract, and tapping the gear there aborts
        # nothing - it only puzzles.
        for w in self.bar:
            w.setVisible(state == "idle")
        self.abort_btn.setVisible(state in ABBRECHBAR)
        self.abort_btn.raise_()
        if state == "capturing" and previous != "capturing":
            self.flash.fire()
        if state == "countdown":
            self.count_timer.start(20)
        else:
            self.count_timer.stop()

        rahmen = PREVIEW_FULL if only_picture else PREVIEW
        place(self.preview_corners, *rahmen)
        place(self.count, *rahmen)
        showing_result = state in ("review", "done")
        # With no real camera, no test pattern for the guests - just the notice.
        bild_sichtbar = not showing_result and not self.camera_lost()
        # The live image only takes orders here while it is actually here.
        # There is only one of it, and during a test photo from the settings
        # it is lent to that page. A test photo runs through the same states
        # as a guest's picture, so this used to stretch it to the guest
        # screen's 1392 by 928 inside a 576 by 384 slot - which is why the
        # live image came back from a test photo cut off - and hide it while
        # the result was up.
        if self.preview.parent() is self:
            place(self.preview, *rahmen)
            self.preview.setVisible(bild_sichtbar)
        # The same condition, not isVisible() of the live image: that used to
        # sit here one pass too early, and while the window was not open yet
        # it reported False regardless. The corners stayed invisible.
        self.preview_corners.setVisible(bild_sichtbar)
        self.preview_corners.raise_()
        self.count.setVisible(state in ONLY_PICTURE)
        if state == "ready":
            self.count.set_text("Stellt euch auf!", medium=True)
        elif state == "capturing":
            self.count.set_text("0")
        elif state != "countdown":
            self.count.set_text("")
        if state == "countdown":
            self._update_count()

        if state != "done":
            self.selected = None
            # A new picture asks anew. Without this the question would stay on
            # "already printed" for the next guests.
            self.print_step = "ask"
            self.print_note = ""
            self.thumb_key = ()
            self.qr_for = None
            self.qr_panel.hide()
            for t in self.thumbs:
                t.hide()
        if state == "idle":
            self.gallery_key = ()
        else:
            for g in self.gallery:
                g.hide()
        self.buttons_key = ()
        self.flash.raise_()
        for overlay in self.overlays:
            overlay.raise_()
        self.toast.raise_()

    def _redraw(self) -> None:
        """Draw again right away, with the view of the last tick.

        A press should show its effect at once rather than at the next tick,
        and the tick is only four times a second.
        """
        if self.view:
            self._render(self.view)

    def _render(self, view: dict[str, Any]) -> None:
        state = view["state"]
        # The format is only switched before anything has started. During a
        # run the chips would change what is being shot halfway through.
        if state == "idle":
            # Not while an enlarged picture is open: the tiles would float on
            # top of it, and nothing can be chosen there anyway.
            if any(o.isVisible() for o in self.overlays):
                self._hide_row()
            else:
                self._sync_formats()
            self._render_gallery()
        else:
            self._hide_row()
        if state in ("review", "done"):
            self._render_result(view)
            self._show_sheet(False)
        elif state == "await":
            # The sheet as it stands instead of the live image, so the choice
            # between repeating and carrying on is made with eyes open. The
            # buttons keep standing near the bottom edge: the sheet ends well
            # above them, so nothing covers a face.
            if not self._render_sheet(view):
                self.result.hide()
        else:
            self.result.hide()
            self._show_sheet(False)
        self._render_actions(view)
        self._render_timebar(view)

    # -- countdown ------------------------------------------------------------------
    def _update_count(self) -> None:
        shutter_at = self.view.get("shutter_at") if self.view else None
        if self.state != "countdown" or shutter_at is None:
            return
        rest = shutter_at - time.monotonic()
        self.count.set_text(str(max(0, math.ceil(rest))))

    # -- gallery --------------------------------------------------------------------
    def _render_gallery(self) -> None:
        settings = self.settings
        if not settings.gallery_enabled:
            if self.gallery_key != ("off",):
                self.gallery_key = ("off",)
                for g in self.gallery:
                    g.hide()
            return
        # The list lives on the SD card. Re-reading it ten times a second
        # only costs - new pictures appear every few seconds at best, and
        # going back to the start screen reads it immediately anyway.
        now = time.monotonic()
        if self.gallery_key and now - self.gallery_read < 2.0:
            return
        self.gallery_read = now
        per_side = max(1, int(settings.gallery_count or 6))
        pictures: list[Path] = []
        for entry in self.session.recent(per_side * 2):
            result = self.session.result_dir / Path(entry["result_url"]).name
            pictures.append(result)
            # A single-shot session yields exactly one picture. Newest first:
            # the sheet is made after the shots, the last one after the first.
            shots = [self.session.capture_dir / Path(u).name for u in entry.get("shot_urls", [])]
            if len(shots) > 1:
                pictures.extend(reversed(shots))
        pictures = pictures[:per_side * 2]
        key = tuple(pictures)
        if key == self.gallery_key:
            return
        self.gallery_key = key

        while len(self.gallery) < len(pictures):
            pic = Picture(self, radius=7, cover=True, shadow_alpha=0.14)
            pic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
            pic.clicked.connect(lambda _=False, p=pic: self._view_picture(p.path))
            pic.stackUnder(self.flash)
            self.gallery.append(pic)
        # Newest at top right, the next ones below it; the rest down the left.
        right, left = pictures[:per_side], pictures[per_side:per_side * 2]
        index = 0
        for column, x in ((right, GALLERY_RIGHT_X), (left, GALLERY_LEFT_X)):
            height = len(column) * GALLERY_H + max(0, len(column) - 1) * GALLERY_GAP
            top = PREVIEW[1] + PREVIEW[3] / 2 - height / 2
            for row, path in enumerate(column):
                pic = self.gallery[index]
                index += 1
                pic.set_path(path)
                put(pic, x, top + row * (GALLERY_H + GALLERY_GAP), GALLERY_W, GALLERY_H)
                pic.show()
        for pic in self.gallery[index:]:
            pic.hide()

    # -- between two shots of a series ----------------------------------------------
    def _show_live(self, on: bool) -> None:
        """The live image and its rounded corners together, never one alone."""
        on = on and not self.camera_lost()
        # Only while it is actually here: during a test photo from the
        # settings page the live image is lent to that page.
        if self.preview.parent() is self:
            self.preview.setVisible(on)
        self.preview_corners.setVisible(on)
        self.preview_corners.raise_()

    def _chosen_layout(self) -> dict[str, Any]:
        """The format this run is using, as the session describes it."""
        layouts = self.session.available_layouts()
        passend = [lay for lay in layouts
                   if lay["id"] == self.session.chosen_layout] or layouts
        return passend[0] if passend else {}

    def _show_sheet(self, on: bool) -> None:
        """The sheet and the count above it together, never one alone."""
        self.sheet_view.setVisible(on)
        self.progress.setVisible(on)

    def _render_sheet(self, view: dict[str, Any]) -> bool:
        """How far the series has come, as the sheet it is going to be.

        A guest is asked here whether to repeat the last shot or carry on,
        and until now the screen gave them nothing to answer with: first the
        live image, which shows the pose of this moment rather than the
        picture that was taken, then the picture alone, which says nothing
        about how many are still to come.

        The sheet says both at once. The pictures taken sit in the places
        they will be printed in, and every place still empty carries the
        number of the shot that will fill it. Three boxes with a two, a
        three and a four in them need no translation.
        """
        shots = [Path(s) for s in (view.get("shot_paths") or [])]
        # A shot is written under another name and only moved to its own once
        # it is whole, so a file that is there is a file that can be shown.
        # Until it arrives the live image stays and the swap happens by
        # itself a tick later.
        if not shots or not shots[-1].exists():
            self._show_live(True)
            self._show_sheet(False)
            return False
        plan = self._chosen_layout()
        frames = plan.get("frames") or []
        if len(frames) < 2:
            # A single picture is no series: there is nothing to count, and
            # the shot fills the screen as it did before.
            self._show_sheet(False)
            return self._render_shot(view)
        leinwand = plan.get("canvas") or [3, 2]
        bild, platz = self._sheet_base(plan.get("id", ""))
        if bild is None:
            # Better the background on its own than a blank screen: the next
            # refresh picks the sheet up once it is there.
            bild, platz = self._sheet_thumb()
        self.sheet_view.set_plan(plan, shots, bild, platz)
        hoehe = STAGE_H - 24
        breite = hoehe * (leinwand[0] / leinwand[1])
        place(self.sheet_view, (theme.STAGE_W - breite) / 2,
              STAGE_TOP + (STAGE_H - hoehe) / 2, breite, hoehe)
        self.progress.set_text(f"{len(shots)} von {len(frames)}")
        place(self.progress, 0, 20, theme.STAGE_W, 76)
        self._show_sheet(True)
        self.sheet_view.lower()
        self.result.hide()
        self._show_live(False)
        return True

    def _render_shot(self, view: dict[str, Any]) -> bool:
        """The shot just taken, while the series waits for the next one.

        The live image used to stay up here, and the question on screen is
        whether to repeat that shot. The live image is the one thing that
        cannot answer it: it shows the pose of this moment, not the picture
        that was taken, so the choice was made blind.

        A shot is written under another name and only moved to its own once
        it is whole, so a file that is there is a file that can be shown.
        Until it arrives the live image stays and the swap happens by itself
        a tick later.
        """
        shots = view.get("shot_paths") or []
        last = Path(shots[-1]) if shots else None
        if last is None or not last.exists():
            self._show_live(True)
            return False
        width, height = self._fit(last, theme.STAGE_W - 2 * 58, STAGE_H)
        self.result.set_path(last)
        put(self.result, (theme.STAGE_W - width) / 2,
            STAGE_TOP + (STAGE_H - height) / 2, width, height)
        self.result.show()
        self._show_live(False)
        return True

    # -- result ---------------------------------------------------------------------
    def _render_result(self, view: dict[str, Any]) -> None:
        result: Path | None = view.get("result_path")
        if result is None:
            self.result.hide()
            return
        shots = [p for p in view.get("shot_paths") or []]
        state = view["state"]
        # With a single shot the sheet IS the photograph; showing both would
        # mean putting the same picture up twice.
        choices = [result, *shots] if (state == "done" and len(shots) >= 2) else []
        if self.selected is None or (choices and self.selected not in choices):
            self.selected = result
        link = self._link_for(self.selected) if state == "done" else None
        hochladen = (self.backend.upload_state(self.selected.name)
                     if state == "done" and self.selected and not link else {"state": "aus"})

        stage_h = STAGE_H
        if choices:
            stage_h = STAGE_H - (12 + THUMB_H + 2 * THUMB_FRAME) - 26
        # The picture area with the QR box beside it, centred as a group.
        # The box beside the picture stays the same size whether it shows the
        # code or the sentence before it, so the picture does not jump sideways
        # the moment the upload lands.
        zeigt_feld = bool(link) or hochladen["state"] in ("laeuft", "wartet")
        qr_w = 218 if zeigt_feld else 0
        gap = 31 if zeigt_feld else 0
        max_w = theme.STAGE_W - 2 * 58 - qr_w - gap
        img_w, img_h = self._fit(self.selected, max_w, stage_h)
        group_w = img_w + gap + qr_w
        left = (theme.STAGE_W - group_w) / 2
        cy = STAGE_TOP + stage_h / 2
        self.result.set_path(self.selected)
        put(self.result, left, cy - img_h / 2, img_w, img_h)
        self.result.show()

        # Nothing to print, nothing to scan, nothing on its way: then this
        # screen has done its job and should not hold the booth for a minute.
        if (state == "done" and not zeigt_feld
                and not (self.status.get("printer_ok") and self.settings.printing_enabled)):
            self.session.shorten(DONE_QUICK_S)
        if zeigt_feld:
            place(self.qr_panel, left + img_w + gap, cy - 135, 218, 270)
            if link:
                self._show_qr(self.selected, link)
                self.qr.show()
                self.qr_wait.hide()
                self.qr_text.set_text("Scannen und\naufs Handy holen")
            else:
                self.qr.hide()
                self.qr_wait.set_text("Bild wird\nhochgeladen …"
                                      if hochladen["state"] == "laeuft"
                                      else "Kommt in die Galerie,\nsobald wieder Netz da ist")
                self.qr_wait.show()
                self.qr_text.set_text("")
            self.qr_panel.show()
        else:
            self.qr_panel.hide()

        key = tuple(choices)
        if key != self.thumb_key:
            self.thumb_key = key
            while len(self.thumbs) < len(choices):
                pic = Picture(self, radius=7, cover=True, shadow_alpha=0,
                              frame_colour=theme.AMBER, frame_w=THUMB_FRAME)
                pic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
                pic.clicked.connect(lambda _=False, p=pic: self._select(p.path))
                pic.stackUnder(self.flash)
                self.thumbs.append(pic)
            full_w = THUMB_W + 2 * THUMB_FRAME
            full_h = THUMB_H + 2 * THUMB_FRAME
            row_w = len(choices) * full_w + max(0, len(choices) - 1) * 10
            x = (theme.STAGE_W - row_w) / 2
            y = STAGE_TOP + stage_h + 26 + 12
            for i, path in enumerate(choices):
                pic = self.thumbs[i]
                pic.set_path(path)
                place(pic, x + i * (full_w + 10), y, full_w, full_h)
                pic.show()
            for pic in self.thumbs[len(choices):]:
                pic.hide()
        for pic in self.thumbs[:len(choices)]:
            pic.set_selected(pic.path == self.selected)

    def _fit(self, path: Path | None, max_w: float, max_h: float) -> tuple[float, float]:
        """As large as will fit in max_w x max_h, keeping the picture's aspect ratio."""
        aspect = self._aspect(path)
        if aspect is None:
            return max_w, max_h
        if max_w / max_h > aspect:
            return max_h * aspect, max_h
        return max_w, max_w / aspect

    def _aspect(self, path: Path | None) -> float | None:
        if path is None:
            return None
        aspect = self._aspects.get(path)
        if aspect is None:
            size = QImageReader(str(path)).size()
            if not size.isValid() or size.height() == 0:
                return None
            aspect = self._aspects[path] = size.width() / size.height()
        return aspect

    def _select(self, path: Path) -> None:
        """Tap a thumbnail: that picture goes large in the middle."""
        self.selected = path
        self._render(self.view)

    def _link_for(self, path: Path | None) -> str | None:
        if path is None:
            return None
        # The link only exists once the upload is through. Looking once a
        # second is enough; re-reading the file every time buys nothing.
        now = time.monotonic()
        if self.qr_for and self.qr_for[0] == path.name and now - self.links_checked < 1.0:
            return self.qr_for[1]
        self.links_checked = now
        return self.backend.link_for(path.name)

    def _show_qr(self, path: Path, link: str) -> None:
        if self.qr_for == (path.name, link):
            return
        self.qr_for = (path.name, link)
        self.qr.set_svg(qr_svg(link))

    # -- buttons at the bottom ------------------------------------------------------
    def _render_actions(self, view: dict[str, Any]) -> None:
        state = view["state"]
        shot, shots = view.get("shot", 0), view.get("shots", 0)
        n_taken = len(view.get("shot_paths") or [])
        printer = bool(self.status.get("printer_ok"))
        key = (state, shot, shots, n_taken, printer, self.settings.printing_enabled,
               self.print_step, self.session.chosen_layout, view.get("error"))
        if key == self.buttons_key:
            return
        self.buttons_key = key
        for w in self.actions + self.layout_btns:
            w.hide()
        self.kicker.set_text("")

        row: list[tuple[QWidget, float, float]] = []
        if state == "idle" and self.camera_lost():
            # Without a camera a dummy picture would be shot, printed and
            # uploaded. Better to offer no start at all.
            pass
        elif state == "idle":
            # How many pictures the chosen format takes, written under START.
            # It used to appear only when a single format was enabled; now the
            # chips above say which one is meant, so the number always fits.
            count = self._chosen_layout().get("shots", 0)
            row.append(self._start_sized(self._counter(1, count)))
        elif state == "await":
            gross = self._start_sized(self._counter(shot, shots), "WEITER")
            row.append(gross)
            if n_taken:
                # Exactly as tall as the big button beside it, and round, so
                # the pair reads as one row and not as two sizes.
                hoch = gross[2]
                row.append((self.redo_btn, hoch, hoch))
        elif state == "review":
            self.kicker.set_text("Behalten oder löschen?")
            row += [(self.keep_btn, PILL_W, PILL_H), (self.discard_btn, PILL_W, PILL_H)]
        elif state == "done":
            can = printer and self.settings.printing_enabled
            if not can:
                # Without a printer there is nothing to ask. One way out, and
                # it is the only button on the screen - so it gets the size of
                # one.
                self.done_btn.set_text("Fertig")
                row.append((self.done_btn, PILL_W, PILL_H))
            elif self.print_step == "ask":
                self.kicker.set_text("Ausdrucken?")
                # Both answers the same size and both filled in: at the first
                # party the quiet "done" beside the print button was simply
                # not seen. Which one is which comes from the colour, not from
                # one of them being louder.
                breit, hoch = PILL_W + 60, PILL_H
                row.append((self.print_yes, breit, hoch))
                row.append((self.print_no, breit, hoch))
            elif self.print_step == "copies":
                self.kicker.set_text("Wie oft?")
                for btn, _n in self._copy_buttons():
                    row.append((btn, PILL_H, PILL_H))
                row.append((self.print_cancel, 240, PILL_H))
            else:
                # Where "Ausdrucken?" and "Wie oft?" stood, the answer now
                # stands too. This used to be a small note at the bottom
                # edge, and after forty prints in one evening it was forty
                # notes nobody could read.
                if self.print_note:
                    self.kicker.set_text(self.print_note)
                self.done_btn.set_text("Fertig")
                row.append((self.done_btn, PILL_W, PILL_H))
        elif state == "choose":
            self.kicker.set_text("Was soll es werden?")
            layouts = self.session.available_layouts()
            while len(self.layout_btns) < len(layouts):
                btn = self._ghost("", None)
                btn.layout_id = None
                btn.clicked.connect(lambda _=False, b=btn: self._act("start", b.layout_id))
                self.layout_btns.append(btn)
            for btn, lay in zip(self.layout_btns, layouts):
                btn.set_text(lay["name"])
                btn.layout_id = lay["id"]
                size = btn.natural_size(44, 18)
                row.append((btn, size.width(), size.height()))
        elif state == "failed":
            self.kicker.set_text(view.get("error") or "Da ging etwas schief")
            size = self.back_btn.natural_size(44, 18)
            row.append((self.back_btn, size.width(), size.height()))

        if not row:
            return
        total = sum(w for _, w, _ in row) + ROW_GAP * (len(row) - 1)
        x = (theme.STAGE_W - total) / 2
        # While the live image runs, the button row floats over it - like the
        # shutter of a camera app. That gives the image the full height. Not
        # during review or at the end: there a finished picture is being judged,
        # and a button on top of it covers exactly the face.
        schwebt = state in ("idle", "await")
        cy = ACTIONS_CY
        if self.kicker.text:
            tallest = max(h for _, _, h in row)
            cy = ACTIONS_CY + 14
            place(self.kicker, 0, cy - tallest / 2 - 18 - 54, theme.STAGE_W, 54)
            self.kicker.show()
        for widget, w, h in row:
            mitte = cy
            if schwebt:
                # Standing near the bottom edge of the screen, not floating in
                # the middle of the live image: children stand low in the
                # frame, and the row used to sit exactly where their faces
                # were. START keeps the same margin as the round buttons
                # beside it, because it is a stadium and half of it would be
                # off the screen otherwise.
                mitte = theme.STAGE_H - FLOAT_LIFT - h / 2
            put_centered(widget, x + w / 2, mitte, w, h)
            widget.show()
            x += w + ROW_GAP

    def _start_sized(self, subline: str, word: str = "START") -> tuple[QWidget, float, float]:
        """The big button, with the word that fits what it does.

        It said START on every screen it appeared on, and on the second shot
        of a series that is simply not true: nothing starts there, a run that
        is already going carries on. A guest who reads START after the first
        picture has to wonder whether the series was thrown away.
        """
        self.start_btn.set_text(word, subline)
        # Less padding when there is a subline, or the button hits the bottom.
        size = self.start_btn.natural_size(170, 26 if subline else 40)
        return self.start_btn, size.width(), size.height()

    @staticmethod
    def _counter(number: int, total: int) -> str:
        return f"Bild {number} von {total}" if total > 1 else ""

    def _render_timebar(self, view: dict[str, Any]) -> None:
        totals = {"review": self.settings.review_s, "done": self.settings.done_s,
                  "await": self.settings.await_s}
        deadline = view.get("deadline")
        total = totals.get(view["state"])
        if deadline is None or not total:
            self.timebar.set_fraction(0)
            return
        self.timebar.set_fraction((deadline - time.monotonic()) / total)

    # -- actions --------------------------------------------------------------------
    def _act(self, name: str, *args) -> dict[str, Any]:
        try:
            result = getattr(self.session, name)(*args)
        except Exception as exc:  # noqa: BLE001 - one failure must not take the screen down
            log.exception("Action %s failed", name)
            result = {"ok": False, "error": str(exc)}
        if (isinstance(result, dict) and result.get("ok") is False
                and result.get("error") and not result.get("stale")):
            self._toast(result["error"])
        self._tick()
        return result if isinstance(result, dict) else {}

    def _on_abort(self) -> None:
        """Just the shot or the whole series - the session decides which.

        In the first case the box says what happened. Otherwise you are left
        in front of a screen waiting for the shutter again, with no way of
        knowing whether the press registered at all.
        """
        if self._act("abort").get("scope") == "shot":
            self._toast("Aufnahme abgebrochen. Noch einmal auslösen, oder × zum Beenden")

    def _on_start(self) -> None:
        if self.state == "await":
            self._act("next_shot")
        else:
            self._act("start", self.session.chosen_layout)

    def _print_state(self) -> tuple[bool, str]:
        if not self.settings.printing_enabled:
            return False, "in den Einstellungen ausgeschaltet"
        if not self.status.get("printer_ok"):
            drucker = self.status.get("printer") or {}
            if drucker.get("queue") and drucker.get("attached") is False:
                return False, "Drucker eingerichtet, aber nicht angesteckt"
            return False, "kein Drucker angeschlossen"
        return True, ""

    def _copy_buttons(self) -> list[tuple[Button, int]]:
        """One button per number of copies, as many as the settings allow."""
        hoechstens = max(1, min(MAX_COPIES, int(self.settings.print_max_copies)))
        while len(self.copy_btns) < hoechstens:
            n = len(self.copy_btns) + 1
            # The first parameter swallows the button state Qt sends with
            # every click. Without it the count arrived as False, the line
            # above the button read "False Bilder werden gedruckt", and the
            # printer, which takes max(1, ...), printed one copy whichever
            # button was pressed.
            btn = answer(self, text=f"{n}\u00d7",
                         on_click=lambda _=False, _n=n: self._print_copies(_n))
            btn.hide()
            self.copy_btns.append(btn)
            self.actions.append(btn)
        for btn in self.copy_btns[hoechstens:]:
            btn.hide()
        return [(btn, i + 1) for i, btn in enumerate(self.copy_btns[:hoechstens])]

    def _print_step(self, step: str) -> None:
        """Move the printing question on: ask, copies, sent."""
        self.print_step = step
        self.buttons_key = None
        self._redraw()

    def _print_copies(self, copies: int) -> None:
        """Print this picture, this many times, and only once.

        The job goes to the printer as a single job with a copy count, not as
        several jobs. The Selphy works its way through a job; a queue of
        separate jobs is what it choked on at the first party.
        """
        if self.selected is None or self.printing:
            return
        self.print_note = ("Wird gedruckt …" if copies == 1
                           else f"{copies} Bilder werden gedruckt …")
        self._print_step("sent")
        self._print(self.selected, copies)

    def _print(self, path: Path, copies: int = 1) -> None:
        if self.printing:
            return
        self.printing = True
        name = path.name

        def run() -> None:
            try:
                res = self.backend.print_picture(name, copies=copies)
                # Only when it did not work. That it did is already on the
                # screen, in the line that asked the question.
                if not res.get("ok"):
                    self.bridge.toast.emit(res.get("error") or "Druck fehlgeschlagen")
            finally:
                self.printing = False

        threading.Thread(target=run, name="ui-print", daemon=True).start()

    def _light_step(self, direction: int) -> None:
        current = round(self.backend.idle_light() * 100)
        value = max(0, min(100, current + direction * 5))
        self._show_light(self.backend.set_idle_light(value / 100))

    def _show_light(self, value: float) -> None:
        self.light_value.set_text(f"{round(value * 100)} %")

    def _on_light_value(self) -> None:
        self.light_card.set_value(round(self.backend.idle_light() * 100))
        self.light_overlay.open()
        self.toast.raise_()

    def _light_dragged(self, percent: int) -> None:
        self._show_light(percent / 100)
        if self.session.state in ("idle", "await", "choose"):
            self.session._set_light(percent / 100)
        self.light_pending = percent
        self.light_commit.start()

    def _light_commit(self) -> None:
        if self.light_pending is not None:
            self._show_light(self.backend.set_idle_light(self.light_pending / 100))
            self.light_pending = None

    def _on_lamp(self) -> None:
        self.status_card.set_status(self.status)
        self.status_overlay.open()
        self.toast.raise_()

    def _view_picture(self, path: Path | None) -> None:
        """One gallery picture full size, with QR code and printing, outside the sequence."""
        if path is None or not path.exists():
            return
        can, reason = self._print_state()
        self.picture_card.show_picture(path, self._aspect(path) or 1.5,
                                       self.backend.link_for(path.name), can, reason)
        card = self.picture_card
        card.move(0, 0)
        size = 88
        # Inside the card now, not hanging off its corner: there is no corner
        # left over once the card is the whole screen.
        put(self.picture_close, theme.STAGE_W - RAND - size, RAND, size, size)
        self.picture_close.raise_()
        self.picture_overlay.open()
        self.toast.raise_()

    def _on_settings(self) -> None:
        if self.on_settings is not None:
            self.on_settings()

    def refresh_after_settings(self) -> None:
        """Back from the settings: re-read everything that may have changed."""
        self.settings = BoothSettings.from_config(self.backend.config)
        self.gallery_key = ()
        self.buttons_key = ()
        self._sync_light_buttons()
        self._layout_bar()
        for knopf in self.bar:
            knopf.setVisible(self.state == "idle")
        self._show_light(self.backend.idle_light())
        self._tick()

    def _toast(self, text: str) -> None:
        self.toast.show_text(text)

    # -- State of the booth ---------------------------------------------------------
    def _status_loop(self) -> None:
        """Printer, USB stick, temperature - own thread, every three seconds.

        Some of these checks start processes and occasionally take a second.
        Doing that on the paint tick is what would make the countdown stutter.
        """
        while True:
            try:
                self.bridge.status.emit(self.backend.status())
            except Exception:  # noqa: BLE001
                log.debug("Status poll failed", exc_info=True)
            time.sleep(3)

    def _on_status(self, status: dict) -> None:
        self.status = status
        if self.status_overlay.isVisible():
            self.status_card.set_status(status)
        self.lamp.dot = {"ok": theme.OK, "warn": theme.WARN, "bad": theme.ERR}[overall(status)]
        self.lamp.update()

    def _blink(self) -> None:
        """A fault blinks, so it is noticed in passing too."""
        if not self.status or overall(self.status) != "bad":
            return
        self.blink_on = not self.blink_on
        self.lamp.dot = theme.ERR if self.blink_on else theme.with_alpha(theme.ERR, 0.35)
        self.lamp.update()
