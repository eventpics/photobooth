"""The settings area, native.

Laid out like the old settings page: the sheet preview with caption, layout
and background at the top, then camera, EventPics, the remaining groups and
"Erweitert". Every change takes effect at once; there is no save button anyone
could forget to press.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from PySide6.QtCore import QLineF, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)

from booth import captions, palette
from booth.admin import CAPTION_MM_MAX, CAPTION_MM_MIN, apply_settings, read_settings
from booth.choices import Choice, from_config
from booth.eventpics import StorageFull
from booth.later import later
from booth.memory import give_back

from . import theme
from .controls import (AlignControl, Card, ChoiceControl, ChoiceTile, ChooserOverlay,
                       ColourDot, ColourPickerOverlay, ConfirmOverlay, FontChooser,
                       FontControl, LevelControl, MenuRow, MoreColoursDot,
                       NumberControl, SchemeTile, Segments, SliderControl,
                       StateLine, TabStrip, TextControl, Toggle,
                       button, clear, field, grid, hairline, label, set_on, setting_row,
                       stacked, step_head, style, tile_rows, touch_scrolling)
from .keyboard import KeyboardOverlay
from .notice import WORDS, explained
from .pictures import load
from .scan import ScanScreen
from .figures import StepArrow, StepScreen, UploadFigure
from .shot import ShotScreen, fraction
from .templates import BARE_PLACE, Item, TemplateGrid

log = logging.getLogger(__name__)

#: The picture page is wider than the others and fills the screen, because
#: it has to hold the sheet at a size worth looking at and the catalogue
#: next to it without either one scrolling out of reach.
PICTURE_W = 1820
CONTENT_W = 1644          # 1700 wide with a 28 inset - as on the web page
#: The start page is a list, and a list that stretches 1644 pixels wide leaves
#: the title at one end and the chevron at the other, with nothing between
#: them. Eight entries read better in a column you can take in at once.
MENU_W = 920
#: The usual caption colours, one tap away. They go with the sheet backgrounds
#: the box offers, everything else is in the picker behind the last dot.
CAPTION_COLOURS = [("#1E1B18", "Schwarz"), ("#3C3129", "Dunkelbraun"), ("#4A5568", "Schiefer"),
                   ("#8A6A2F", "Gold"), ("#5E7A5A", "Salbei"), ("#9C5B63", "Altrosa"),
                   ("#2F4A6B", "Nachtblau"), ("#EBCB86", "Hellgold"), ("#FFFFFF", "Weiß")]


#: The sub-pages, in the order they are listed on the start page. Key, title,
#: and the one line underneath it.
#:
#: One long scrolling page had everything on it, which meant finding anything
#: required reading past everything else. A list of eight entries is read in a
#: glance, and each page is then short enough to need no scrolling at all.
PAGES: list[tuple[str, str, str]] = [
    ("picture", "Bild und Druck",
     "Vorlagen, ihre Reihenfolge, Text und Drucken"),
    ("capture", "Kamera und Licht",
     "Licht stellen, einmessen und die Helligkeit der Fotos"),
    ("eventpics", "EventPics-Galerie",
     "Zugang, Event und was hochgeladen wird"),
    ("wlan", "WLAN",
     "Netz suchen und verbinden, ohne Kabel und ohne Tastatur"),
    ("flow", "Ablauf",
     "Countdown und wie lange die Box auf etwas wartet"),
    ("colours", "Farben",
     "Farbschema und einzelne Farben der Oberfläche"),
    ("log", "Meldungen",
     "Was die Box gemeldet hat, mit Uhrzeit"),
    ("advanced", "Erweitert",
     "Anschlüsse, DMX, Bluetooth und USB-Stick"),
]

#: Letters on a scene may be smaller than on the plain sheets: some of them
#: have no more room than a brass plate under a painting.
SCENE_MM_MIN = 1.0

PAGE_TITLES = {key: title for key, title, _ in PAGES}


#: An event with less room than this is running out of it, in bytes.
LITTLE_ROOM = 500 * 1024 ** 2


def amount(size: int) -> str:
    """Bytes the way the EventPics account puts them: "3,2 GB", "312 MB"."""
    if size >= 1024 ** 3:
        return f"{size / 1024 ** 3:.1f} GB".replace(".", ",")
    return f"{size / 1024 ** 2:.0f} MB"


def clock(at: float) -> str:
    """A moment in words: "heute um 22:05 Uhr", "am 24.12. um 18:30 Uhr"."""
    moment = time.localtime(at)
    day = "heute" if moment[:3] == time.localtime()[:3] else time.strftime("am %d.%m.", moment)
    return f"{day} um {time.strftime('%H:%M', moment)} Uhr"


class _Bridge(QObject):
    preview = Signal(object, object)
    wlan = Signal(dict)
    printer = Signal(dict)
    swatch = Signal(str, object)
    uploads = Signal(dict)
    eventpics = Signal(str, dict)


class Header(QFrame):
    """The bar above every settings page.

    The back button means one thing on a sub-page and another on the start
    page - one step back, or out of the settings entirely. Both read as
    "back", which is what people press without thinking about where they are.
    """

    def __init__(self, on_back: Callable[[], None],
                 on_power: Callable[[], None]) -> None:
        super().__init__()
        self.setObjectName("header")
        # Tall enough for the buttons plus the safe margin above them: nothing
        # you can press comes closer than 5 mm to the edge of the screen, here
        # as everywhere else.
        self.setFixedHeight(theme.SAFE_MARGIN_PX + 58 + 14)
        row = QHBoxLayout(self)
        row.setContentsMargins(theme.SAFE_MARGIN_PX, theme.SAFE_MARGIN_PX,
                               theme.SAFE_MARGIN_PX, 14)
        row.setSpacing(16)
        self.back = button("‹  Zurück", "back", on_back)
        row.addWidget(self.back)
        self.title = label("Einstellungen")
        self.title.setStyleSheet("font-size: 21px; font-weight: 600;")
        row.addWidget(self.title)
        self.saved = label("")
        self.saved.setStyleSheet(f"font-size: 16px; color: {theme.OK_INK.name()};")
        row.addWidget(self.saved)
        row.addStretch(1)
        # Only on the start page. On a sub-page nobody is looking for it, and
        # a filled button next to the settings they are changing invites the
        # one press that cannot be taken back.
        self.power = button("Box herunterfahren", "power", on_power)
        row.addWidget(self.power)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.saved.setText(""))

    def show_page(self, title: str, start: bool) -> None:
        self.title.setText(title)
        self.back.setText("‹  Zurück" if start else "‹  Einstellungen")
        self.power.setVisible(start)

    def flash(self, text: str = "Gespeichert", bad: bool = False) -> None:
        self.saved.setText(text)
        self.saved.setStyleSheet("font-size: 16px; color: "
                                 f"{(theme.ERR_INK if bad else theme.OK_INK).name()};")
        self.timer.start(1800)


class PreviewImage(QWidget):
    """The sheet, exactly as it would print, and the text on it to be moved.

    While the finger pushes the text, this lays the finished letters over the
    sheet without them. Both come from the code that prints, so what is let
    go here is what the sheet looks like when it has been drawn again.
    """

    #: How far the text was moved, in fractions of the sheet.
    moved = Signal(float, float)
    #: The text was tapped and not moved: "title" or "subtitle".
    tapped = Signal(str)

    #: From here on a tap is a push, and this close to a middle it snaps.
    PUSH_PX, SNAP_PX = 8, 12
    #: No letter comes closer to the edge of the paper, see captions.EDGE_MM.
    EDGE = 5.0 / 152.4

    def __init__(self) -> None:
        super().__init__()
        self.message = "Vorschau wird erzeugt …"
        self.sheet: QPixmap | None = None
        self.bare: QPixmap | None = None
        self.letters: QPixmap | None = None
        #: Where the picture of the letters goes, and the letters in it.
        self.spot = QRectF()
        self.box = QRectF()
        #: Where the small text begins, in fractions of the sheet, if there is one.
        self.split: float | None = None
        #: Whether the text may be moved at all: on the text tab, and only on
        #: a template that has been released.
        self.movable = False
        #: What can be done with it, written under the sheet.
        self.tip = ""
        #: How far it has been pushed, and whether that is still under way or
        #: waits for the sheet to be drawn again.
        self.way = QPointF()
        self.pressed_at: QPointF | None = None
        self.pushing = False
        self.waiting = False
        #: The middles it is snapped to right now.
        self.lines: tuple[bool, bool] = (False, False)
        self.setMinimumHeight(380)

    def set_preview(self, preview, pictures: tuple[QImage, ...] = ()) -> None:
        """Take over a freshly drawn sheet, a backend.SheetPreview or nothing.

        `pictures` are its parts, see _pictures_of(): nothing is read here.
        """
        if self.pushing:
            return                  # the text hangs on the finger, that one wins
        self.waiting = False
        self.way = QPointF()
        self.lines = (False, False)
        self.bare = self.letters = None
        self.box = QRectF()
        if preview is None:
            self.sheet = None
            self.message = "Für diese Vorlage gibt es keine Vorschau."
        else:
            self.sheet, *parts = map(QPixmap.fromImage, pictures)
            if parts:
                self.bare, self.letters = parts
                self.spot = QRectF(*preview.spot)
                self.box = QRectF(*preview.box)
                self.split = preview.split
        self.update()

    def set_movable(self, on: bool, tip: str = "") -> None:
        if (on, tip) != (self.movable, self.tip):
            self.movable, self.tip = on, tip
            self.update()

    # -- geometry --------------------------------------------------------------------
    def _paper(self) -> QRectF:
        """Where the sheet lies in this widget."""
        inner = QRectF(self.rect()).adjusted(18, 18, -18, -18)
        if self.sheet is None or self.sheet.isNull():
            return inner
        size = self.sheet.size().scaled(round(inner.width()), round(inner.height()),
                                        Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF(inner.center().x() - size.width() / 2,
                      inner.center().y() - size.height() / 2, size.width(), size.height())

    @staticmethod
    def _on(paper: QRectF, part: QRectF) -> QRectF:
        return QRectF(paper.left() + part.left() * paper.width(),
                      paper.top() + part.top() * paper.height(),
                      part.width() * paper.width(), part.height() * paper.height())

    def _frame(self) -> QRectF:
        """The dashed frame around the text, a little larger than the letters."""
        return self._on(self._paper(), self.box.translated(self.way)).adjusted(-12, -10, 12, 10)

    def _can_move(self) -> bool:
        return self.movable and self.letters is not None and not self.box.isEmpty()

    # -- the finger ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        event.accept()
        # Generous: a date in small letters is a poor target for a finger.
        if self._can_move() and self._frame().adjusted(-24, -24, 24, 24).contains(
                event.position()):
            self.pressed_at = event.position()
            self.start = QPointF(self.way)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        event.accept()
        if self.pressed_at is None:
            return
        way = event.position() - self.pressed_at
        if not self.pushing and way.manhattanLength() < self.PUSH_PX:
            return
        self.pushing = True
        self.way, self.lines = self._snapped(way)
        self.update()

    def _snapped(self, way: QPointF) -> tuple[QPointF, tuple[bool, bool]]:
        """The push in fractions of the sheet, on the paper and onto a middle."""
        paper, box = self._paper(), self.box
        x = self.start.x() + way.x() / paper.width()
        y = self.start.y() + way.y() / paper.height()
        middle = 0.5 - box.center().x(), 0.5 - box.center().y()
        hit = (abs(x - middle[0]) * paper.width() < self.SNAP_PX,
               abs(y - middle[1]) * paper.height() < self.SNAP_PX)
        x, y = middle[0] if hit[0] else x, middle[1] if hit[1] else y
        edge_x, edge_y = self.EDGE, self.EDGE * 1.5

        def kept(value: float, low: float, high: float, edge: float) -> float:
            # Text wider than the sheet inside its edges stays where it is.
            least, most = min(0.0, edge - low), max(0.0, 1 - edge - high)
            return max(least, min(most, value))

        return QPointF(kept(x, box.left(), box.right(), edge_x),
                       kept(y, box.top(), box.bottom(), edge_y)), hit

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        event.accept()
        pressed, self.pressed_at = self.pressed_at, None
        if pressed is None:
            return
        if self.pushing:
            self.pushing = False
            self.waiting = True
            self.lines = (False, False)
            self.moved.emit(self.way.x(), self.way.y())
        else:
            paper = self._paper()
            down = (pressed.y() - paper.top()) / paper.height()
            self.tapped.emit("subtitle" if self.split is not None and down > self.split
                             else "title")
        self.update()

    # -- painting --------------------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.INK_3)
        p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        paper = self._paper()
        if self.sheet is None or self.sheet.isNull():
            p.setPen(theme.FAINT)
            p.setFont(theme.font(14))
            p.drawText(paper, Qt.AlignmentFlag.AlignCenter, self.message)
            p.end()
            return
        in_parts = (self.pushing or self.waiting) and self.letters is not None
        sheet = self.bare if in_parts else self.sheet
        p.drawPixmap(paper, sheet, QRectF(sheet.rect()))
        if in_parts:
            p.save()
            p.setClipRect(paper)
            p.drawPixmap(self._on(paper, self.spot.translated(self.way)), self.letters,
                         QRectF(self.letters.rect()))
            p.restore()
        if self._can_move():
            self._paint_frame(p, paper)
        if self.tip:
            p.setPen(theme.DIM)
            p.setFont(theme.font(17))
            p.drawText(QRectF(0, paper.bottom() + 16, self.width(), 34),
                       Qt.AlignmentFlag.AlignCenter, self.tip)
        p.end()

    def _paint_frame(self, p: QPainter, paper: QRectF) -> None:
        """What says that the text can be moved: a frame, and the middles it met."""
        for there, line in zip(self.lines, (
                QLineF(paper.center().x(), paper.top(), paper.center().x(), paper.bottom()),
                QLineF(paper.left(), paper.center().y(), paper.right(), paper.center().y()))):
            if there:
                p.setPen(QPen(theme.AMBER, 2))
                p.drawLine(line)
        frame = self._frame()
        p.setBrush(Qt.BrushStyle.NoBrush)
        # Twice, light under dark: the sheet below may be of any colour.
        p.setPen(QPen(theme.with_alpha(QColor("#FFFFFF"), 0.75), 4))
        p.drawRoundedRect(frame, 8, 8)
        pen = QPen(theme.AMBER, 2.4, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.drawRoundedRect(frame, 8, 8)


class SettingsScreen(QWidget):
    def __init__(self, parent: QWidget, backend, on_close: Callable[[], None]) -> None:
        super().__init__(parent)
        self.setObjectName("settingsRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setGeometry(0, 0, theme.STAGE_W, theme.STAGE_H)
        self.setStyleSheet(style())
        self.backend = backend
        self.on_close = on_close
        self.data: dict[str, Any] = {}
        self.controls: dict[str, QWidget] = {}
        self.capture_light = False
        self.bridge = _Bridge()
        self.printer_state = None
        self.bridge.preview.connect(self._preview_ready)
        self.bridge.swatch.connect(self._swatch_ready)
        self.bridge.eventpics.connect(self._eventpics_result)
        self.bridge.uploads.connect(self._uploads_counted)
        self.bridge.wlan.connect(self._wlan_ready)
        self.bridge.printer.connect(self._printer_done)
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(300)
        self.preview_timer.timeout.connect(self._compose_preview)
        self.preview_busy = False
        self.preview_again = False
        #: The template the last sheet was drawn for.
        self.preview_key: Any = None
        #: Counts the uploads again while their page is open.
        self.upload_timer = QTimer(self)
        self.upload_timer.setSingleShot(True)
        self.upload_timer.setInterval(2500)
        self.upload_timer.timeout.connect(self._ask_uploads)
        #: Asks again for the small sheets while some are still being drawn.
        self.grid_timer = QTimer(self)
        self.grid_timer.setSingleShot(True)
        self.grid_timer.setInterval(400)
        self.grid_timer.timeout.connect(self._grids_again)
        self.epevents: list[dict[str, Any]] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        #: Which page is open. "" is the start page with the list.
        self.page = ""
        self.log_page: Any = None
        self.header = Header(self._back, self._power_ask)
        outer.addWidget(self.header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(self.scroll, 1)
        self._touch_scrolling()

        self.keyboard = KeyboardOverlay(self)
        self.chooser = ChooserOverlay(self)
        self.font_chooser = FontChooser(self)
        self.colour_picker = ColourPickerOverlay(self)
        self.confirm = ConfirmOverlay(self)
        self.shot = ShotScreen(self, backend, on_close=self._shot_closed,
                               on_calibrated=self._calibrated)
        self.scan = ScanScreen(self, backend, on_close=self._scan_closed,
                               on_found=self._scan_found)
        #: Did the scan bring a key? Then the page is rebuilt on the way out,
        #: so the masked key and the connection notice are the new ones.
        self._scan_hit = False
        self.camera_slot: QWidget | None = None
        #: The light of the photographs was changed since the page was opened.
        self.light_moved = False
        #: The small pictures of the catalogue, read once and kept, and those
        #: that are on their way.
        self.swatch_cache: dict[str, QPixmap] = {}
        self.swatches_asked: set[str] = set()
        self.hide()

    def _touch_scrolling(self) -> None:
        touch_scrolling(self.scroll)

    # -- opening ---------------------------------------------------------------------
    def open(self) -> None:
        self.page = ""
        self.data = read_settings(self.backend.config)
        self._build()
        self.raise_()
        self.show()

    def go(self, page: str) -> None:
        """Switch to a sub-page, or back to the list with an empty key."""
        if self.capture_light and page != "capture":
            self._use_light("idle")
        self._stop_log()
        self.page = page
        self.light_moved = False
        # Fresh values on every switch: a sub-page may have changed something
        # another one shows, and there is no cheap way to know which.
        self.data = read_settings(self.backend.config)
        self._build()
        if page == "picture":
            self._compose_soon(0)
            self._load_swatches()

    def ask_to_calibrate(self, what: str) -> None:
        """Straight from the notice on the start screen to what it is about."""
        self.go("capture")
        found = self.backend.measured() or {}
        self.confirm.ask(
            WORDS[what].title,
            explained(what, self.backend.drift.state()["stops"], clock(found.get("at", 0))),
            "Jetzt einmessen", lambda: self._open_shot("calibrate"),
            cancel="So lassen", on_cancel=self._leave_it, danger=False)

    def _leave_it(self) -> None:
        self.backend.drift.accept()
        self.close_screen()

    def _back(self) -> None:
        if self.page == "capture" and self.light_moved \
                and (self.backend.measured() or {}).get("changed", True):
            # An exposure fits only the light it was measured in. Asked once
            # and not again until the light is moved the next time.
            self.light_moved = False
            self.confirm.ask(
                "Das Licht ist verstellt",
                "Du hast das Licht beim Foto geändert. Damit die Fotos wieder die richtige "
                "Helligkeit haben, sollte die Box neu einmessen.",
                "Jetzt einmessen", lambda: self._open_shot("calibrate"),
                cancel="Später", on_cancel=lambda: self.go(""), danger=False)
        elif self.page:
            self.go("")
        else:
            self.close_screen()

    def close_screen(self) -> None:
        if self.capture_light:
            self._use_light("idle")
        self._stop_log()
        self.keyboard.hide()
        self.chooser.hide()
        self.font_chooser.hide()
        self.colour_picker.hide()
        self.confirm.hide()
        self.hide()
        self.on_close()
        QTimer.singleShot(1000, self._put_away)

    def _put_away(self) -> None:
        """Let go of the pages, a second after the guests have their screen back.

        The catalogue alone holds thirty megabytes of small pictures. Kept for
        the rest of the evening, they push something else out of the memory
        that somebody is waiting for.
        """
        if self.isVisible():
            return                      # opened again already
        if self.page == "picture":
            self.preview_image.set_preview(None)
        self.choice_tiles = []
        self.swatches_asked.clear()
        self.swatch_cache.clear()
        self.page = ""
        self._build()
        later(give_back)

    # -- building --------------------------------------------------------------------
    def _build(self) -> None:
        # The page is rebuilt every time it opens, so it shows what currently
        # applies. The live image goes home first: it may be sitting inside
        # the page that is about to be deleted.
        fenster = self.window()
        if hasattr(fenster, "reclaim_preview"):
            fenster.reclaim_preview()
        old = self.scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        # The slot went with the old page; holding on to it would leave a
        # reference to a widget Qt has already taken down.
        self.camera_slot = None
        self.controls = {}
        content = QWidget()
        content.setObjectName("scrollContent")
        page = QHBoxLayout(content)
        page.setContentsMargins(0, 24, 0, 80)
        column_host = QWidget()
        column_host.setFixedWidth(MENU_W if not self.page else CONTENT_W)
        if self.page in ("picture", "capture"):
            # The sheet has to stay put, and so has the live picture.
            # Scrolling the whole page meant the host scrolled the preview
            # away to reach the thing they were changing, and then could not
            # see what it did.
            column_host.setFixedWidth(PICTURE_W)
            page.setContentsMargins(0, 16, 0, 16)
        column = QVBoxLayout(column_host)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(24)
        page.addStretch(1)
        page.addWidget(column_host)
        page.addStretch(1)

        schema = self.data["schema"]
        if not self.page:
            column.addWidget(self._menu_card())
        elif self.page == "picture":
            column.addWidget(self._picture_page())
        elif self.page == "capture":
            column.addWidget(self._camera_page())
        elif self.page == "eventpics":
            column.addWidget(self._eventpics_page(schema.get("EventPics-Galerie", [])))
        elif self.page == "wlan":
            column.addWidget(self._wlan_card())
        elif self.page == "flow":
            column.addWidget(self._flow_page(schema.get("Ablauf", [])))
        elif self.page == "colours":
            column.addWidget(self._colours_card())
        elif self.page == "log":
            column.addWidget(self._log_card())
        elif self.page == "advanced":
            for name, fields in self.data["advanced"].items():
                column.addWidget(self._group_card(name, fields))

        column.addStretch(1)
        self.scroll.setWidget(content)
        self.scroll.verticalScrollBar().setValue(0)
        self.header.show_page(PAGE_TITLES.get(self.page, "Einstellungen"), not self.page)
        if self.page == "eventpics":
            self._show_eventpics()
        # Only the camera page gets the live image, and only once its slot
        # exists - which is the moment the page has been built.
        if self.page == "capture" and self.camera_slot is not None \
                and hasattr(fenster, "lend_preview"):
            fenster.lend_preview(self.camera_slot)

    def _menu_card(self) -> Card:
        """The start page: nothing but the way on.

        No values and no switches, not even the ones people change most. A
        start page that also settles two things is a page you have to read
        before you can navigate it.
        """
        card = Card()
        card.box.setContentsMargins(28, 10, 28, 14)
        for i, (key, title, note) in enumerate(PAGES):
            row = MenuRow(title, note, last=(i == len(PAGES) - 1))
            row.clicked.connect(lambda _=False, k=key: self.go(k))
            card.box.addWidget(row)
        return card

    def _log_card(self) -> QWidget:
        from .log import LogPage  # noqa: PLC0415

        # Rebuilt with the page, like everything else - but it keeps its own
        # timer, so it has to be told when it is no longer on screen.
        self.log_page = LogPage(self.backend.events)
        self.log_page.start()
        return self.log_page

    def _stop_log(self) -> None:
        """Stop the log page's timer, if there still is a log page.

        Rebuilding a page deletes its widgets, but the attribute pointing at
        this one survives. Touching it afterwards raised "Internal C++ object
        already deleted" and took the settings screen down with it, on the
        way out of the settings of all places.
        """
        seite, self.log_page = self.log_page, None
        if seite is None:
            return
        try:
            seite.stop()
        except RuntimeError:
            pass          # already gone with its page

    # -- the picture page ------------------------------------------------------------
    #: How tall the page may be. The header takes the rest, and the page is
    #: built to fit so that nothing on it has to be scrolled to.
    PAGE_H = 936

    def _picture_page(self) -> QWidget:
        """Sheet on the left, everything that changes it on the right.

        The old page was one long column: the sheet at the top left, the
        cards down the right, and the host scrolling the preview off the
        screen to reach the control they wanted. Here the sheet never moves.
        Only the catalogue in the right half scrolls, and only when it has
        more templates than fit.
        """
        self.entries: list[dict[str, Any]] = [dict(e) for e in
                                              (self.data.get("guest_choices") or [])]
        #: The template in the preview. Not a setting and not saved: looking
        #: at a sheet is not a decision about the evening.
        self.shown_key = self._first_shown()
        self.choice_tiles: list[ChoiceTile] = []
        #: The tile tapped last, and when.
        self.last_tile: tuple[Any, float] = (None, 0.0)
        #: Whom the next change on the text tab is for: "all" or "one".
        self.text_scope = "all"
        #: How large the letters in the preview came out, in millimetres, and
        #: on which template. Nothing while a changed sheet is being drawn.
        self.text_mm: tuple[Any, float] = (None, 0.0)
        #: Only once all four tabs stand may anything write into them. Until
        #: then the names still point at the widgets of the page before.
        self.picture_built = False

        wrap = QWidget()
        wrap.setFixedHeight(self.PAGE_H)
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(22)

        left = Card("So sieht das Blatt aus")
        left.box.addWidget(self._sheet_head())
        left.box.addSpacing(10)
        self.preview_image = PreviewImage()
        self.preview_image.moved.connect(self._text_moved)
        self.preview_image.tapped.connect(self._text_tapped)
        self.preview_image.setMinimumHeight(560)
        left.box.addWidget(self.preview_image, 1)
        links = QWidget()
        links.setFixedWidth(944)
        kasten = QVBoxLayout(links)
        kasten.setContentsMargins(0, 0, 0, 0)
        kasten.addWidget(left, 1)
        row.addWidget(links)

        rechts = QVBoxLayout()
        rechts.setSpacing(14)
        self.tabs = TabStrip(self.TABS)
        self.tabs.picked.connect(self._pick_tab)
        rechts.addWidget(self.tabs)
        self.tab_stack = QStackedWidget()
        self.tab_stack.addWidget(self._template_tab())
        self.tab_stack.addWidget(self._order_tab())
        self.tab_stack.addWidget(self._text_tab())
        self.tab_stack.addWidget(self._print_tab())
        rechts.addWidget(self.tab_stack, 1)
        row.addLayout(rechts, 1)
        self.picture_built = True
        self._show_choice()
        return wrap

    def _first_shown(self) -> tuple[str, str]:
        """What the preview opens with: the one chosen on the start screen."""
        keys = [self._entry_key(e) for e in self.entries]
        chosen = self.backend.session.choice_for(self.backend.session.chosen_layout)
        if chosen is not None and self._entry_key(chosen.to_dict()) in keys:
            return self._entry_key(chosen.to_dict())
        return keys[0] if keys else ("", "grid4")

    TABS = ("Vorlagen", "Reihenfolge", "Text", "Druck")
    TAB_TEMPLATES, TAB_ORDER, TAB_TEXT, TAB_PRINT = range(4)

    def _pick_tab(self, index: int) -> None:
        if index == self.TAB_TEMPLATES and self.catalogue_stale:
            self._fill_catalogue()
        self.tab_stack.setCurrentIndex(index)
        self.tabs.set_index(index)
        self._show_movable()
        self._fill_grids()

    # -- the catalogue ---------------------------------------------------------------
    ALL = "Alle"

    def _template_tab(self) -> QWidget:
        """Templates by how many pictures they take, then by occasion.

        How many pictures comes first because it is the one question a host
        can always answer, and because it quietly settles what can be
        combined with what: a motif that only exists as a single picture
        simply does not appear under four, and nobody ever has to be told
        why.
        """
        wrap = QWidget()
        box = QVBoxLayout(wrap)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        box.addWidget(label("Antippen zeigt eine Vorlage links und gibt sie frei, noch "
                            "einmal antippen nimmt sie wieder weg. Die Gäste sehen alle, "
                            "die einen Haken haben.", "help", wrap=True))

        zahlen = sorted({int(lay.get("shots", 1)) for lay in self.data["layouts"]})
        self.count_buttons = {}
        reihe = QHBoxLayout()
        reihe.setSpacing(10)
        for n in zahlen:
            text = "1 Bild" if n == 1 else f"{n} Bilder"
            b = button(text, "quiet")
            b.setFixedHeight(52)
            b.clicked.connect(lambda _=False, k=n: self._pick_count(k))
            self.count_buttons[n] = b
            reihe.addWidget(b, 1)
        box.addLayout(reihe)

        # What the party is about. With eighty templates a list to scroll
        # through is no choice any more.
        self.group_buttons = {}
        anlass = QHBoxLayout()
        anlass.setSpacing(7)
        for name in (self.ALL, *self.data["groups"]):
            b = button(name, "chip")
            b.setFixedHeight(48)
            b.clicked.connect(lambda _=False, g=name: self._pick_group(g))
            self.group_buttons[name] = b
            anlass.addWidget(b, b.sizeHint().width())
        box.addLayout(anlass)

        # A picture count with more than one arrangement needs a third row:
        # two pictures stand side by side or one above the other, and that is
        # a different sheet, not a different design.
        self.arr_row = QHBoxLayout()
        self.arr_row.setSpacing(10)
        box.addLayout(self.arr_row)

        self.catalogue = QScrollArea()
        self.catalogue.setWidgetResizable(True)
        self.catalogue.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.catalogue.setFrameShape(QFrame.Shape.NoFrame)
        touch_scrolling(self.catalogue)
        box.addWidget(self.catalogue, 1)

        self.shown_group = self.ALL
        self.shown_count = self._shots_of(self.shown_key)
        self.shown_layout = self._arrangement_for(self.shown_count)
        self._fill_catalogue()
        return wrap

    def _shots_of(self, key: tuple[str, str]) -> int:
        """How many pictures a template takes, a scene or a design."""
        if key[0] == "scene":
            return next((int(s.get("shots", 1)) for s in self.data.get("scenes") or []
                         if s["id"] == key[1]), 1)
        return int(self._layout_of(key[1]).get("shots", 1))

    def _arrangement_for(self, shots: int) -> str:
        """The arrangement to land on for this many pictures.

        The one in the preview, then one that has something released. Going to
        "2 Bilder" and seeing no marked tile, when the released pair stands
        under the next button along, reads as if the release had been lost.
        """
        passend = [lay["id"] for lay in self._arrangements(shots)]
        if self.shown_key[1] in passend:
            return self.shown_key[1]
        frei = {str(e.get("layout", "")) for e in self.entries}
        return ([lay for lay in passend if lay in frei] or passend or ["grid4"])[0]

    def _arrangements(self, shots: int) -> list[dict[str, Any]]:
        """What the designs of this picture count can be arranged as."""
        return [lay for lay in self._layouts_with(shots) if not lay.get("full_bleed")]

    def _layout_of(self, layout_id: str) -> dict[str, Any]:
        for lay in self.data["layouts"]:
            if lay["id"] == layout_id:
                return lay
        return (self.data["layouts"] or [{}])[0]

    def _layouts_with(self, shots: int) -> list[dict[str, Any]]:
        return [lay for lay in self.data["layouts"] if int(lay.get("shots", 1)) == shots]

    def _pick_count(self, shots: int) -> None:
        self.shown_count = shots
        if self.shown_layout not in {lay["id"] for lay in self._arrangements(shots)}:
            self.shown_layout = self._arrangement_for(shots)
        self._fill_catalogue()
        self._follow_catalogue()

    def _pick_group(self, name: str) -> None:
        self.shown_group = name
        self._fill_catalogue()
        self._follow_catalogue()

    def _pick_arrangement(self, layout_id: str) -> None:
        self.shown_layout = layout_id
        self._fill_catalogue()
        self._follow_catalogue()

    def _follow_catalogue(self) -> None:
        """Keep the preview on a template the catalogue is showing.

        It used to stay where it was. The host tapped "3 Bilder", saw one
        marked tile there, went on to change the text, and was looking at a
        sheet with four pictures.
        """
        keys = [tile.key for tile in self.choice_tiles]
        if not keys or self.shown_key in keys:
            return
        frei = [self._entry_key(e) for e in self.entries]
        self.shown_key = next((k for k in frei if k in keys), keys[0])
        self._sync_tiles()
        QTimer.singleShot(0, self._reveal_shown)
        self._compose_soon(0)

    def _fill_catalogue(self) -> None:
        """Rebuild the grid for the picture count, the occasion and the arrangement."""
        self.catalogue_stale = False
        for n, b in self.count_buttons.items():
            set_on(b, n == self.shown_count)
        self.choice_tiles, groups = self._catalogue_tiles()
        self._show_groups({g for members in groups.values() for g in members})
        self._fill_arrangements(any(tile.key[1] == self.shown_layout
                                    for tile in self.choice_tiles))

        content = QWidget()
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        if self.shown_group == self.ALL:
            # Every template once, at its home. The heading is the occasion.
            for name in self.data["groups"]:
                tiles = [t for t in self.choice_tiles if groups[t.key][0] == name]
                if tiles:
                    column.addSpacing(8)
                    column.addWidget(label(name.upper(), "h3"))
                    column.addWidget(tile_rows(tiles))
        else:
            column.addSpacing(8)
            if self.choice_tiles:
                column.addWidget(tile_rows(self.choice_tiles))
            else:
                column.addWidget(label("Dafür gibt es mit dieser Bilderzahl keine Vorlage.",
                                       "help", wrap=True))
        column.addStretch(1)
        content.setObjectName("scrollContent")    # the page colour, not Qt's grey
        self.catalogue.setWidget(content)
        self.catalogue.verticalScrollBar().setValue(0)
        self._load_swatches()
        self._sync_tiles()
        # Once the new grid has its size: bring the marked tile into view.
        QTimer.singleShot(0, self._reveal_shown)

    def _catalogue_tiles(self) -> tuple[list[ChoiceTile], dict[tuple[str, str], list[str]]]:
        """The tiles that pass the filter, and the occasions of all there are.

        The scenes come first. They are the ones where the picture sits
        inside the artwork instead of on top of it, and that is what somebody
        looking for something special is looking for.
        """
        lay = self._layout_of(self.shown_layout)
        found: list[tuple[ChoiceTile, list[str]]] = [
            (self._scene_tile(scene), scene["groups"]) for scene in self.data["scenes"]
            if int(scene["shots"]) == self.shown_count]
        for bleed in self._layouts_with(self.shown_count):
            if bleed.get("full_bleed"):
                # The picture covers the whole sheet, so there is no sheet
                # left to design. It is one template, and plain.
                found.append((ChoiceTile({"id": "", "name": "Randlos", "base": "#E9E4DA"},
                                         bleed), ["Schlicht"]))
        for bg in self.data["backgrounds"]:
            tile = ChoiceTile(bg, lay)
            ready = self.swatch_cache.get(bg["id"])
            if ready is not None:
                tile.set_pixmap(ready)
            found.append((tile, bg["groups"]))
        groups = {tile.key: members for tile, members in found}
        tiles = [tile for tile, members in found
                 if self.shown_group in (self.ALL, *members)]
        if self.shown_group != self.ALL:
            # First what was made for this occasion, then what goes with it.
            tiles.sort(key=lambda t: groups[t.key].index(self.shown_group))
        for tile in tiles:
            tile.clicked.connect(lambda _=False, t=tile: self._tile_clicked(t))
        return tiles, groups

    def _show_groups(self, there: set[str]) -> None:
        """Mark the occasion, and grey out those without a template here."""
        for name, b in self.group_buttons.items():
            set_on(b, name == self.shown_group)
            b.setEnabled(name in (self.ALL, self.shown_group) or name in there)

    def _fill_arrangements(self, designs: bool) -> None:
        """The third row. It is about the designs; a scene brings its own."""
        while self.arr_row.count():
            old = self.arr_row.takeAt(0).widget()
            if old is not None:
                old.hide()
                old.deleteLater()
        there = self._arrangements(self.shown_count)
        if len(there) < 2 or not designs:
            return
        for lay in there:
            b = button(str(lay.get("name", "")), "quiet")
            b.setFixedHeight(48)
            set_on(b, lay["id"] == self.shown_layout)
            b.clicked.connect(lambda _=False, lid=lay["id"]: self._pick_arrangement(lid))
            self.arr_row.addWidget(b, 1)

    def _reveal_shown(self) -> None:
        """Scroll the catalogue to the template in the preview."""
        for tile in self.choice_tiles:
            if tile.shown:
                self.catalogue.ensureWidgetVisible(tile, 0, 40)
                return

    @staticmethod
    def _entry_key(entry: dict) -> tuple[str, str]:
        if entry.get("scene"):
            return "scene", str(entry["scene"])
        return str(entry.get("design", "")), str(entry.get("layout", ""))

    @staticmethod
    def _new_entry(key: tuple[str, str]) -> dict[str, Any]:
        """What releasing a template adds to the guests' list."""
        return ({"scene": key[1]} if key[0] == "scene"
                else {"design": key[0], "layout": key[1]})

    def _sync_tiles(self) -> None:
        frei = {self._entry_key(e) for e in self.entries}
        for tile in self.choice_tiles:
            tile.set_released(tile.key in frei)
            tile.set_shown(tile.key == self.shown_key)
        if self.picture_built:
            self._show_choice()

    def _scene_tile(self, scene: dict[str, Any]) -> ChoiceTile:
        """A scene is a whole template: artwork, arrangement and lettering in one.

        There is no design to pair it with, so it is one tile and not a row
        of variants.
        """
        tile = ChoiceTile({"id": "", "name": scene["name"], "base": scene["colour"]},
                          scene, scene=scene["id"])
        # Kept, like the design sheets. The catalogue is rebuilt on every tap
        # of a picture count, and reading two dozen files off the card each
        # time is slow enough to feel: it manages about 245 small reads a
        # second.
        kept = self.swatch_cache.get(f"scene:{scene['id']}")
        if kept is not None:
            tile.set_pixmap(kept)
        return tile

    def _tile_clicked(self, tile: ChoiceTile) -> None:
        """A tap by a finger. The second half of a double tap does nothing.

        On the start screen two quick taps show a template large, so people
        try the same here, and the second one took the template away again.
        """
        zuletzt, self.last_tile = self.last_tile, (tile.key, tile.pressed_s)
        if tile.key == zuletzt[0] and tile.pressed_s - zuletzt[1] < 0.4:
            return
        self._tap_tile(tile)

    def _tap_tile(self, tile: ChoiceTile) -> None:
        """Show this template and release it. The one in the preview: take it back.

        A released template that is not in the preview is only shown. It used
        to be taken away by the very tap that was meant to select it.
        """
        gezeigt, self.shown_key = self.shown_key == tile.key, tile.key
        drin = [e for e in self.entries if self._entry_key(e) == tile.key]
        if not drin:
            self.entries.append(self._new_entry(tile.key))
            self._save_entries()
        elif gezeigt:
            if len(self.entries) == 1:
                self.header.flash("Eine Vorlage muss den Gästen bleiben", bad=True)
            else:
                self.entries = [e for e in self.entries if e not in drin]
                self._save_entries()
        self._sync_tiles()
        self._compose_soon(0)

    # -- the order of the guests' row ------------------------------------------------
    def _order_tab(self) -> QWidget:
        """The guests' row, to be put in order with a finger."""
        wrap = QWidget()
        box = QVBoxLayout(wrap)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(12)
        box.addWidget(label("In dieser Reihenfolge stehen die Vorlagen bei den Gästen. "
                            "Zieh eine mit dem Finger an ihren Platz, die anderen rücken "
                            "nach.", "help", wrap=True))
        self.order_grid = TemplateGrid(movable=True)
        self.order_grid.tapped.connect(self._show_template)
        self.order_grid.arranged.connect(self._arranged)
        box.addWidget(self.order_grid, 1)
        return wrap

    def _arranged(self, keys: list[tuple[str, str]]) -> None:
        """A tile was put down somewhere else in the row."""
        self.entries.sort(key=lambda e: keys.index(self._entry_key(e)))
        self._save_entries()

    def _show_template(self, key: tuple[str, str]) -> None:
        """Put a released template into the preview, and change nothing."""
        self.shown_key = key
        self.shown_count = self._shots_of(key)
        self.shown_layout = self._arrangement_for(self.shown_count)
        self.catalogue_stale = True
        self._show_choice()
        self._compose_soon(0)

    def _fill_grids(self) -> None:
        """The released templates as small sheets, on the two tabs showing them."""
        tab = self.tab_stack.currentIndex()
        kacheln = {self.TAB_ORDER: self.order_grid, self.TAB_TEXT: self.pick_grid}.get(tab)
        if kacheln is None:
            return
        # The guest screen has these sheets already, and draws what is missing.
        gast = getattr(self.window(), "guest", None)
        eintraege = {self._entry_key(e): e for e in self.entries}
        items, fehlt = [], False
        for lay in self.backend.session.available_layouts():
            key = self._entry_key(lay)
            fertig = gast.finished_sheet(lay) if gast is not None else None
            fehlt = fehlt or fertig is None
            bild, platz, darueber = fertig or (None, BARE_PLACE, False)
            eigen = tab == self.TAB_TEXT and self._is_own(eintraege.get(key) or {})
            items.append(Item(key, self._describe(key)[0], lay, bild, platz, darueber,
                              "eigen" if eigen else ""))
        kacheln.set_items(items)
        kacheln.set_shown(self.shown_key)
        if fehlt:
            self.grid_timer.start()

    def _grids_again(self) -> None:
        if self.page == "picture" and self.isVisible():
            self._fill_grids()

    # -- the text --------------------------------------------------------------------
    def _text_tab(self) -> QWidget:
        """What stands on the sheet, for all templates or for one of them."""
        wrap = QWidget()
        box = QVBoxLayout(wrap)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(12)
        box.addWidget(self._caption_card())
        self.pick_help = label("", "help", wrap=True)
        box.addWidget(self.pick_help)
        self.pick_grid = TemplateGrid(movable=False)
        self.pick_grid.tapped.connect(self._show_template)
        box.addWidget(self.pick_grid, 1)
        return wrap

    def _print_tab(self) -> QWidget:
        wrap = QWidget()
        box = QVBoxLayout(wrap)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(16)
        # One line each. In columns the longer names were cut off, and the
        # slider for the copies had 24 pixels to move in.
        card = Card()
        card.box.setContentsMargins(24, 10, 24, 10)
        self.print_rows = {spec["key"]: self._row(spec)
                           for spec in self.data["schema"].get("Bilder und Druck", [])}
        card.box.addWidget(stacked(list(self.print_rows.values())))
        box.addWidget(card)
        box.addWidget(self._printer_card())
        box.addStretch(1)
        self._show_print_rows()
        return wrap

    def _show_print_rows(self) -> None:
        """What only matters while something else is on goes grey without it."""
        values = read_settings(self.backend.config)["values"]
        for row, switch in (("print_max_copies", "booth.printing_enabled"),
                            ("gallery_count", "booth.gallery_enabled")):
            self.print_rows[row].setEnabled(bool(values.get(switch)))

    def _sheet_head(self) -> QWidget:
        """Over the sheet: which format this is, and whether the guests see it.

        The second part earns its place. A format can be designed without
        being released, and without this line the host would be looking at a
        sheet the guests never get to choose, with nothing saying so.
        """
        wrap = QWidget()
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.sheet_name = label("", "label")
        self.sheet_shots = label("", "sub")
        self.sheet_state = label("", "help")
        self.sheet_release = button("Freigeben", "quiet", self._release_shown)
        row.addWidget(self.sheet_name)
        row.addWidget(self.sheet_shots)
        row.addStretch(1)
        row.addWidget(self.sheet_state)
        row.addWidget(self.sheet_release)
        return wrap

    def _release_shown(self) -> None:
        """The button over the sheet: release exactly what is on display."""
        for tile in self.choice_tiles:
            if tile.key == self.shown_key and not tile.released:
                self._tap_tile(tile)
                return

    def _design_name(self, design_id: str) -> str:
        for bg in self.data["backgrounds"]:
            if bg["id"] == design_id:
                return str(bg.get("name") or design_id)
        return design_id or "Ohne Hintergrund"

    def _describe(self, key: tuple[str, str]) -> tuple[str, str]:
        """A template in words: its name, and how many pictures it takes."""
        shots = self._shots_of(key)
        zahl = "1 Bild" if shots == 1 else f"{shots} Bilder"
        if key[0] == "scene":
            szene = next((s for s in (self.data.get("scenes") or [])
                          if s["id"] == key[1]), {})
            return str(szene.get("name") or key[1]), zahl
        if self._layout_of(key[1]).get("full_bleed"):
            return "Randlos", zahl
        # The arrangement is only worth naming where there is more than one
        # for this count: "4 Bilder, Vier Bilder" says the same thing twice.
        if len(self._arrangements(shots)) > 1:
            zahl = f"{zahl}, {self._layout_of(key[1]).get('name', '')}"
        return self._design_name(key[0]), zahl

    def _has_text(self, key: tuple[str, str]) -> bool:
        """Whether this sheet has a place for names and a date."""
        if key[0] == "scene":
            return any(s["id"] == key[1] and s.get("has_text") for s in self.data["scenes"])
        return bool(self._layout_of(key[1]).get("has_text"))

    def _entry_of(self, key: tuple[str, str]) -> dict[str, Any] | None:
        """The guests' entry for a template, or None while it is not released."""
        return next((e for e in self.entries if self._entry_key(e) == key), None)

    def _show_choice(self) -> None:
        """Bring everything in line with the template in the preview."""
        name, zahl = self._describe(self.shown_key)
        self.sheet_name.setText(name)
        self.sheet_shots.setText(zahl)
        offen = self._entry_of(self.shown_key) is not None
        self.sheet_state.setText("Freigegeben" if offen
                                 else "Für die Gäste nicht freigegeben")
        self.sheet_release.setVisible(not offen)
        self._show_caption()
        self._fill_grids()

    def _can_have_text(self, key: tuple[str, str]) -> bool:
        """Every scene can, if need be on top of the picture. "Randlos" cannot."""
        return key[0] == "scene" or self._has_text(key)

    def _caption_card(self) -> Card:
        card = Card()
        card.box.setContentsMargins(24, 18, 24, 20)
        # First of all, whom the change is for. Without this the title went
        # onto every sheet at once, and nothing on the page said so.
        reihe = QHBoxLayout()
        reihe.setSpacing(8)
        self.scope_ctl = Segments([("all", "Alle Vorlagen"), ("one", "Nur diese Vorlage")],
                                  "all")
        self.scope_ctl.changed.connect(self._pick_scope)
        reihe.addWidget(self.scope_ctl)
        reihe.addStretch(1)
        self.scope_back = button("Wieder wie alle anderen", "quiet", self._drop_own)
        self.scope_back.setFixedHeight(50)
        reihe.addWidget(self.scope_back)
        card.box.addLayout(reihe)
        card.box.addSpacing(8)
        self.caption_note = label("", "help", wrap=True)
        card.box.addWidget(self.caption_note)
        card.box.addSpacing(14)

        # Both may have several lines. The first is set large, the second small.
        hint = "Mit „Neue Zeile“ beginnt eine weitere Zeile"
        self.title_ctl = TextControl(self.keyboard, "Titel", "", "Anna & Michael",
                                     hint=hint, lines=captions.MOST_LINES)
        self.title_ctl.changed.connect(lambda v: self._caption_changed("title", v))
        self.subtitle_ctl = TextControl(self.keyboard, "Untertitel", "", "12.07.2026",
                                        hint=hint, lines=captions.MOST_LINES)
        self.subtitle_ctl.changed.connect(lambda v: self._caption_changed("subtitle", v))
        card.box.addWidget(grid([field("Titel", "", self.title_ctl),
                                 field("Untertitel", "", self.subtitle_ctl)], 2))
        card.box.addSpacing(12)

        self.font_ctl = FontControl(self.font_chooser,
                                    [(f["id"], f["name"]) for f in self.data["fonts"]],
                                    self._sample_words)
        self.font_ctl.changed.connect(lambda v: self._caption_changed("font", v))
        self.size_ctl = NumberControl(self.keyboard, "Größe", 4.5, CAPTION_MM_MIN,
                                      CAPTION_MM_MAX, step=0.5, unit="mm", decimals=1)
        self.size_ctl.changed.connect(lambda v: self._caption_changed("size_mm", v))
        self.align_ctl = AlignControl()
        self.align_ctl.changed.connect(lambda v: self._caption_changed("align", v))
        look = QHBoxLayout()
        look.setSpacing(24)
        for name, ctl in (("Schrift", self.font_ctl), ("Größe", self.size_ctl),
                          ("Ausrichtung", self.align_ctl)):
            look.addWidget(field(name, "", ctl))
        look.addStretch(1)
        card.box.addLayout(look)
        card.box.addSpacing(4)
        self.size_note = label("", "help", wrap=True)
        card.box.addWidget(self.size_note)
        card.box.addSpacing(12)

        self.colour_hint = label("")
        card.box.addWidget(self.colour_hint)
        card.box.addSpacing(6)
        colour_row = QHBoxLayout()
        colour_row.setSpacing(6)
        self.auto_colour = button("Automatisch", "quiet",
                                  lambda: self._caption_changed("colour", ""))
        colour_row.addWidget(self.auto_colour)
        self.colour_dots: list[ColourDot] = []
        for code, name in CAPTION_COLOURS:
            dot = ColourDot(code, name)
            dot.clicked.connect(lambda _=False, c=code: self._caption_changed("colour", c))
            self.colour_dots.append(dot)
            colour_row.addWidget(dot)
        self.more_colours = MoreColoursDot()
        self.more_colours.clicked.connect(self._pick_colour)
        colour_row.addWidget(self.more_colours)
        colour_row.addStretch(1)
        card.box.addLayout(colour_row)
        card.box.addSpacing(10)

        # Two things that are always about the one template in the preview.
        here = QHBoxLayout()
        here.setSpacing(28)
        self.text_on = Toggle("Text auf dieser Vorlage", "", True)
        self.text_on.clicked.connect(self._switch_text)
        here.addWidget(self.text_on, 1)
        self.place_back = button("Zurück an seinen Platz", "quiet", lambda: self._place_back())
        self.place_back.setFixedHeight(50)
        keeps = self.place_back.sizePolicy()
        keeps.setRetainSizeWhenHidden(True)
        self.place_back.setSizePolicy(keeps)
        here.addWidget(self.place_back, 1)
        card.box.addLayout(here)
        return card

    def _sample_words(self) -> str:
        """The host's own words, to choose a face by."""
        return next((row.strip() for text in (self.title_ctl.value, self.subtitle_ctl.value)
                     for row in text.split("\n") if row.strip()), "Anna & Michael")

    def _pick_colour(self) -> None:
        self.colour_picker.ask("Farbe der Schrift", self._shown_words().style.colour,
                               lambda c: self._caption_changed("colour", c or ""),
                               none="Automatisch")

    # What a scene brings along itself. The rest it takes from the event.
    OWN_LOOK = ("font", "colour", "size_mm", "align")

    def _shared_caption(self) -> dict[str, Any]:
        """The caption of the event, for every template without one of its own."""
        booth = self.backend.config.section("booth")
        return {"title": str(booth.get("event_title", "")),
                "subtitle": str(booth.get("event_subtitle", "")),
                "font": str(booth.get("caption_font", "serif")),
                "colour": str(booth.get("caption_colour", "")),
                "size_mm": float(booth.get("caption_size_mm", 4.5)),
                "align": str(booth.get("caption_align", "center"))}

    def _shown_words(self) -> captions.Words:
        """The text on the sheet in the preview, with its look and its place."""
        choice = self._shown_choice()
        return (choice.words(self.backend.session.settings) if choice is not None
                else captions.Words())

    def _given(self, entry: dict[str, Any], name: str) -> Any:
        """What a template says in this field if nobody has said otherwise."""
        if entry.get("scene") and name in self.OWN_LOOK:
            plain = next(iter(from_config([{"scene": entry["scene"]}])), None)
            style = plain.style(self.backend.session.settings) if plain else captions.Style()
            return getattr(style, name)
        return self._shared_caption()[name]

    def _is_own(self, entry: dict[str, Any]) -> bool:
        """Whether a template differs from the others in its text."""
        own = dict(entry.get("caption") or {})
        if entry.get("scene"):
            # What was set for all templates stands here too, because a scene
            # has a look of its own that would otherwise win.
            shared = self._shared_caption()
            own = {k: v for k, v in own.items()
                   if k not in ("font", "colour", "align") or v != shared[k]}
        return bool(own)

    def _scope(self) -> str:
        """Whom a change is for. A template that cannot differ: always all."""
        kann = self._can_have_text(self.shown_key) and self._entry_of(self.shown_key) is not None
        return self.text_scope if kann else "all"

    def _pick_scope(self, scope: str) -> None:
        self.text_scope = scope
        self._show_caption()

    def _only_here(self, name: str) -> bool:
        """Whether a change of this field stays on the template in the preview.

        The size on a scene always does. Its place is made for letters of two
        millimetres or of six, and one tap on plus over the television would
        otherwise shrink the text on all the other sheets.
        """
        if self._entry_of(self.shown_key) is None:
            return False
        return self._scope() == "one" or (name == "size_mm" and self.shown_key[0] == "scene")

    def _caption_changed(self, name: str, value: Any) -> None:
        """One field of the caption, for the template in the preview or for all.

        For all really means all: whatever a template had of its own in this
        field goes with it.
        """
        shared: dict[str, Any] = {}
        self.text_mm = (None, 0.0)
        if name == "align" and value == self._shown_words().style.align:
            # The side it already has: the way back from a push sideways.
            self._place_back(("dx",))
            return
        if self._only_here(name):
            entry = self._entry_of(self.shown_key)
            self._set_field(entry, name, value)
            if name in ("title", "subtitle") and value and self._shown_words().area is None:
                # Whoever writes something for this sheet wants to see it there.
                self._set_shown(entry, True)
        else:
            for entry in self.entries:
                if entry.get("scene") and name == "size_mm":
                    continue
                self._set_field(entry, name, value if entry.get("scene")
                                and name in self.OWN_LOOK else None)
            group = "event" if name in ("title", "subtitle") else "caption"
            shared = {group: {name: value}}
        self._save_entries(shared)
        if name in ("size_mm", "title", "subtitle"):
            # More text leaves less room for the pictures, and the tiles in
            # the catalogue have to show that.
            self.data["layouts"] = read_settings(self.backend.config)["layouts"]
            self.catalogue_stale = True
        self._show_choice()
        self._compose_soon()

    def _set_field(self, entry: dict[str, Any], name: str, value: Any) -> None:
        """One field of one template. None, or what it says anyway, clears it."""
        own = dict(entry.get("caption") or {})
        own.pop(name, None)
        if name == "align":
            # Left is left: a push sideways from before would only be in the way.
            own.pop("dx", None)
        if value is not None and value != self._given(entry, name) \
                and not (name == "colour" and not value and entry.get("scene")):
            own[name] = value
        self._set_own(entry, own)

    @staticmethod
    def _set_own(entry: dict[str, Any], caption: dict[str, Any]) -> None:
        entry.pop("caption", None)
        if caption:
            entry["caption"] = caption

    def _own_changed(self, delay: int = 0) -> None:
        """Something changed that only concerns the template in the preview."""
        self._save_entries()
        self._show_choice()
        self._compose_soon(delay)

    def _drop_own(self) -> None:
        """The template in the preview goes back to what all the others say."""
        entry = self._entry_of(self.shown_key)
        if entry is not None:
            self._set_own(entry, {})
            self._own_changed()

    # -- the text on the sheet ---------------------------------------------------------
    def _text_moved(self, dx: float, dy: float) -> None:
        """Pushed with the finger. Its place belongs to this one template."""
        entry = self._entry_of(self.shown_key)
        if entry is None:
            return
        own = dict(entry.get("caption") or {})
        for name, way in (("dx", dx), ("dy", dy)):
            own[name] = round(float(own.get(name) or 0.0) + way, 4)
            if abs(own[name]) < 0.001:
                del own[name]
        self._set_own(entry, own)
        self._own_changed()

    def _place_back(self, ways: tuple[str, ...] = ("dx", "dy")) -> None:
        """Back to where the text stands by itself."""
        entry = self._entry_of(self.shown_key)
        own = dict((entry or {}).get("caption") or {})
        if entry is not None and any(own.pop(way, None) for way in ways):
            self._set_own(entry, own)
            self._own_changed()

    def _text_tapped(self, which: str) -> None:
        (self.title_ctl if which == "title" else self.subtitle_ctl).open()

    def _switch_text(self) -> None:
        entry = self._entry_of(self.shown_key)
        if entry is not None:
            self._set_shown(entry, self.text_on.isChecked())
            self._own_changed()

    def _set_shown(self, entry: dict[str, Any], on: bool) -> None:
        """Put the text on a template or take it off."""
        own = {k: v for k, v in (entry.get("caption") or {}).items() if k != "shown"}
        if on != self._has_text(self._entry_key(entry)):
            own["shown"] = on
        self._set_own(entry, own)

    def _show_movable(self) -> None:
        """Whether the text in the preview can be taken hold of, and what to say."""
        if not self.picture_built:
            return
        words = self._shown_words()
        on = (self.tab_stack.currentIndex() == self.TAB_TEXT
              and self._entry_of(self.shown_key) is not None and not words.empty)
        self.preview_image.set_movable(
            on, "Zieh den Text mit dem Finger, wohin du willst. Antippen ändert ihn."
            if on else "")

    def _show_caption(self) -> None:
        """Bring the text tab in line with the template in the preview."""
        name, _ = self._describe(self.shown_key)
        entry = self._entry_of(self.shown_key)
        words, scene = self._shown_words(), self.shown_key[0] == "scene"
        own = [e for e in self.entries if self._is_own(e)]
        scope, possible = self._scope(), self._can_have_text(self.shown_key)
        there = words.area is not None
        self.scope_ctl.set_value(scope)
        self.scope_ctl.buttons["one"].setEnabled(possible and entry is not None)
        self.scope_back.setText("Zurück zum Original" if scene else "Wieder wie alle anderen")
        self.scope_back.setVisible(bool((entry or {}).get("caption")))
        alle = "Gilt für alle Vorlagen"
        if own:
            alle += (", auch für die eine mit eigenem Text" if len(own) == 1
                     else f", auch für die {len(own)} mit eigenem Text")
        if entry is None and possible:
            note = f"{alle}. Ein eigener Text geht, sobald „{name}“ freigegeben ist."
        elif scope == "one":
            note = f"Gilt nur für „{name}“, die anderen Vorlagen bleiben, wie sie sind."
        elif not there:
            note = f"Auf „{name}“ steht kein Text. {alle}."
        elif scene:
            note = (f"{alle}. Nur die Größe gehört zu „{name}“, "
                    "weil der Platz für den Text auf jedem Motiv anders ist.")
        else:
            note = f"{alle}."
        self.caption_note.setText(note)
        self.pick_help.setText("Hier wählst du die Vorlage für die Vorschau. „eigen“ heißt: "
                               "Sie hat einen eigenen Text." if own
                               else "Hier wählst du die Vorlage für die Vorschau.")
        self.title_ctl.set_value(words.title)
        self.subtitle_ctl.set_value(words.subtitle)
        # On a scene nobody has released there is no entry that could keep a
        # look, and without a text there is nothing to look at.
        for ctl in (self.font_ctl, self.align_ctl, self.auto_colour, self.more_colours,
                    *self.colour_dots):
            ctl.setEnabled(not scene or entry is not None)
        self.size_ctl.setEnabled(not scene or (entry is not None and there))
        self.font_ctl.set_value(words.style.font)
        self.align_ctl.set_value(words.style.align)
        self._show_colour(words.style.colour, scene)
        self._show_size()
        self.text_on.setChecked(there)
        self.text_on.setEnabled(possible and entry is not None)
        moved = (entry or {}).get("caption") or {}
        self.place_back.setVisible(there and bool(moved.get("dx") or moved.get("dy")))
        self._show_movable()

    def _show_size(self) -> None:
        """The size asked for, and the one it became if the place is too small."""
        entry, scene = self._entry_of(self.shown_key), self.shown_key[0] == "scene"
        asked = self._shown_words().style.size_mm
        became = self.text_mm[1] if self.text_mm[0] == self.shown_key else 0.0
        small = 0 < became < asked * 0.95
        if scene and small and "size_mm" not in ((entry or {}).get("caption") or {}):
            # Nobody asked for a size here. What counts is what stands there.
            asked, small = round(became, 1), False
        self.size_ctl.minimum = SCENE_MM_MIN if scene else CAPTION_MM_MIN
        self.size_ctl.set_value(asked)
        real = f"{became:.1f}".replace(".", ",")
        self.size_note.setText(
            f"So groß passt der Text nicht hin, er wird {real} mm groß. Kürzere Zeilen helfen."
            if small else "Die Größe ist die Höhe der Großbuchstaben auf dem Abzug."
            + ("" if scene else " Mehr Text macht die Bilder etwas kleiner."))

    def _show_colour(self, colour: str, scene: bool) -> None:
        entry = (self._entry_of(self.shown_key) or {}).get("caption") or {}
        # A scene has a colour made for it, and that is its automatic one.
        automatic = not entry.get("colour") if scene else not colour
        set_on(self.auto_colour, automatic)
        usual = {dot.colour.lower() for dot in self.colour_dots}
        for dot in self.colour_dots:
            dot.set_selected(not automatic and dot.colour.lower() == colour.lower())
        self.more_colours.set_colour("" if automatic or colour.lower() in usual else colour)
        self.colour_hint.setText("Farbe" if not automatic
                                 else "Farbe, passend zum Motiv" if scene
                                 else "Farbe, passt sich dem Hintergrund an")

    def _load_swatches(self) -> None:
        """The small pictures of the catalogue, those on the page first.

        Everything else follows, so that the next tap on a picture count
        finds its tiles ready.
        """
        here = [self._swatch_of(tile) for tile in self.choice_tiles]
        rest = [f"scene:{scene['id']}" for scene in self.data["scenes"]]
        with_art = {bg["id"] for bg in self.data["backgrounds"] if bg.get("art")}
        todo = [name for name in dict.fromkeys([*here, *rest, *sorted(with_art)])
                if (name in with_art or name.startswith("scene:"))
                and name not in self.swatch_cache and name not in self.swatches_asked]
        if not todo:
            return
        self.swatches_asked.update(todo)

        def work() -> None:
            for name in todo:
                if name not in self.swatches_asked:
                    continue            # put away since, or somebody else had it
                image = QImage()
                try:
                    path = (self.backend.scene_thumbnail(name[6:]) if name.startswith("scene:")
                            else self.backend.background_swatch(name))
                    # Read here as well: seventy of them on the interface's
                    # thread are two seconds in which it hardly answers.
                    image = load(path) if path else image
                except Exception:  # noqa: BLE001
                    log.debug("Swatch %s failed", name, exc_info=True)
                self.bridge.swatch.emit(name, image)

        threading.Thread(target=work, name="ui-swatches", daemon=True).start()

    @staticmethod
    def _swatch_of(tile: ChoiceTile) -> str:
        return f"scene:{tile.scene}" if tile.scene else str(tile.design["id"])

    def _swatch_ready(self, name: str, image: QImage) -> None:
        # Kept, because the catalogue is rebuilt whenever the arrangement
        # changes and drawing two dozen sheets again each time would make
        # every tap on "3 Bilder" wait for the disk.
        if name not in self.swatches_asked:
            return                      # put away in the meantime
        self.swatches_asked.discard(name)
        if image.isNull():
            return
        bild = self.swatch_cache[name] = QPixmap.fromImage(image)
        if self.page != "picture":
            return
        for tile in self.choice_tiles:
            if self._swatch_of(tile) == name:
                tile.set_pixmap(bild)

    # -- camera ----------------------------------------------------------------------
    def _camera_page(self) -> QWidget:
        """The live picture, and beside it the three steps to a good one.

        This page used to be a list of nine sliders with nothing to say which
        of them mattered. Three steps are left, in the order they build on
        each other: the light, the measuring, the taste. What the measuring
        sets by itself is on the second tab, with a mark where it was set.
        """
        self.specs = {spec["key"]: spec for name in ("Kamera", "Licht")
                      for spec in self.data["schema"].get(name, [])}
        wrap = QWidget()
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(22)
        links = self._live_card()
        links.setFixedWidth(944)
        row.addWidget(links, 0, Qt.AlignmentFlag.AlignTop)

        rechts = QVBoxLayout()
        rechts.setSpacing(14)
        self.camera_tabs = TabStrip(("Einstellen", "Feineinstellung"))
        rechts.addWidget(self.camera_tabs)
        self.camera_stack = QStackedWidget()
        self.camera_stack.addWidget(self._steps_tab())
        self.camera_stack.addWidget(self._fine_tab())
        self.camera_tabs.picked.connect(self.camera_stack.setCurrentIndex)
        self.camera_tabs.picked.connect(self.camera_tabs.set_index)
        rechts.addWidget(self.camera_stack)
        rechts.addStretch(1)
        row.addLayout(rechts, 1)
        self._show_camera()
        return wrap

    def _live_card(self) -> Card:
        """What the camera sees, in the light the host wants to judge."""
        card = Card("Livebild")
        self.camera_slot = QWidget()
        # Exactly 3:2, like the preview on the guest screen. Anything else and
        # the widget letterboxes the sensor's frame, which shows up as a bright
        # line along one edge.
        self.camera_slot.setFixedSize(894, 596)
        card.box.addWidget(self.camera_slot)
        card.box.addSpacing(18)
        reihe = QHBoxLayout()
        reihe.setSpacing(16)
        # The photograph is a frame of this very stream. In the light of the
        # photograph, what stands here is what comes out of the printer.
        self.light_ctl = Segments([("idle", "Vor dem Foto"), ("capture", "Beim Foto")],
                                  "idle")
        self.light_ctl.changed.connect(self._use_light)
        reihe.addWidget(self.light_ctl)
        self.light_says = label("", "sub", wrap=True)
        reihe.addWidget(self.light_says, 1)
        reihe.addWidget(button("Testfoto", "quiet", lambda: self._open_shot("photo")))
        card.box.addLayout(reihe)
        return card

    def _steps_tab(self) -> QWidget:
        wrap = QWidget()
        box = QVBoxLayout(wrap)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(14)

        licht = Card()
        licht.box.addWidget(step_head(1, "Licht"))
        licht.box.addSpacing(14)
        self.light_body = QVBoxLayout()
        self.light_body.setSpacing(12)
        licht.box.addLayout(self.light_body)
        self._fill_light()
        box.addWidget(licht)

        messen = Card()
        messen.box.addWidget(step_head(2, "Einmessen"))
        messen.box.addSpacing(10)
        reihe = QHBoxLayout()
        reihe.setSpacing(28)
        reihe.addWidget(label("Stell jemanden mit einem Blatt Text dorthin, wo später die Gäste "
                              "stehen. Die Box stellt Belichtung, Farben und Schärfe ein, das "
                              "gilt für den ganzen Abend.", "sub", wrap=True), 1)
        reihe.addWidget(button("Automatisch einmessen", "action",
                               lambda: self._open_shot("calibrate")))
        messen.box.addLayout(reihe)
        messen.box.addSpacing(14)
        self.measured_line = StateLine()
        messen.box.addWidget(self.measured_line)
        box.addWidget(messen)

        geschmack = Card()
        geschmack.box.addWidget(step_head(3, "Nach Geschmack"))
        geschmack.box.addSpacing(14)
        geschmack.box.addWidget(self._level("exposure_bias_ev", self._steps_in_words))
        box.addWidget(geschmack)
        box.addStretch(1)
        return wrap

    def _fine_tab(self) -> QWidget:
        """What the measuring sets. Here to look at, and for the odd exception."""
        card = Card()
        kopf = QHBoxLayout()
        kopf.setSpacing(28)
        kopf.addWidget(label("Hier musst du normalerweise nichts tun, das Einmessen stellt "
                             "alles ein. Die grüne Marke zeigt, was normal ist oder was "
                             "gemessen wurde.", "sub", wrap=True), 1)
        self.back_to_measured = button("Zurück zum Gemessenen", "quiet", self._restore_measured)
        kopf.addWidget(self.back_to_measured)
        card.box.addLayout(kopf)
        card.box.addSpacing(18)
        for key, say in (("exposure_time_us", fraction), ("analogue_gain", None)):
            card.box.addWidget(self._level(key, say))
            card.box.addSpacing(8)
        farben = QHBoxLayout()
        farben.setSpacing(36)
        farben.addWidget(self._level("colour_gain_red"))
        farben.addWidget(self._level("colour_gain_blue"))
        card.box.addLayout(farben)
        card.box.addSpacing(8)
        card.box.addWidget(self._level("lens_position", self._focus_in_words))
        card.box.addSpacing(6)
        card.box.addWidget(hairline())
        card.box.addWidget(stacked([self._row(self.specs[key]) for key in
                                    ("noise_reduction", "light_auto_search", "kind")]))
        card.box.setContentsMargins(24, 20, 24, 8)
        return card

    def _level(self, key: str, say: Callable[[float], str] | None = None) -> LevelControl:
        """A slider with its name, and with a mark where the value usually lies."""
        spec = self.specs[key]
        path = f"{spec['section']}.{key}"
        ctl = LevelControl(spec, self.data["values"].get(path), say)
        ctl.changed.connect(lambda v, p=path: self._value_changed(p, v))
        self.controls[path] = ctl
        return ctl

    def _steps_in_words(self, value: float) -> str:
        """The brightness as steps from the normal one, not in stops."""
        spec = self.specs["exposure_bias_ev"]
        stufen = round((value - spec["normal"][0]) / spec["step"])
        if not stufen:
            return "normal"
        wort = "Stufe" if abs(stufen) == 1 else "Stufen"
        return f"{abs(stufen)} {wort} {'heller' if stufen > 0 else 'dunkler'}"

    def _focus_in_words(self, value: float) -> str:
        """The lens as steps from where it belongs. The number means nothing."""
        ctl = self.controls.get("camera.lens_position")
        mark, _, name = ctl.hint if ctl is not None else (value, value, "normal")
        stufen = round((value - mark) / self.specs["lens_position"]["nudge"])
        if not stufen:
            return name
        wort = "Stufe" if abs(stufen) == 1 else "Stufen"
        return f"{abs(stufen)} {wort} {'näher' if stufen > 0 else 'weiter weg'}"

    #: How strong the lamp of the first booth is when its pictures come out
    #: right. The other kinds are too different from each other for a figure.
    NORMAL_PHOTO_LIGHT = {"godox": (30, 40)}

    def _fill_light(self) -> None:
        """Refill the light step: after a change of lamp it looks different."""
        clear(self.light_body)
        for path in ("gpio.light_idle_duty", "gpio.light_capture_duty", "light.cct"):
            self.controls.pop(path, None)
        lampe = self.backend.light
        self.light_ctl.setVisible(bool(getattr(lampe, "dimmable", True)))
        note = (getattr(lampe, "note", "") or "").strip()
        if note:
            hinweis = label(note, "sub", wrap=True)
            hinweis.setStyleSheet(f"color: {theme.ERR_INK.name()};")
            self.light_body.addWidget(hinweis)
        if not getattr(lampe, "dimmable", True):
            self.light_body.addWidget(label(
                "Diese Leuchte regelt die Box nicht. Sie brennt den ganzen Abend mit der "
                "Helligkeit, die du an ihr eingestellt hast, auch die drei Lichtknöpfe "
                "auf der Gästeseite sind dann weg.", "sub", wrap=True))
            return
        self.light_body.addWidget(self._level("light_idle_duty"))
        foto = self._level("light_capture_duty")
        art = str(self.backend.config.section("light").get("kind", ""))
        if art in self.NORMAL_PHOTO_LIGHT:
            foto.set_hint(*self.NORMAL_PHOTO_LIGHT[art], "normal")
        self.light_body.addWidget(foto)
        # A home-built panel on a MOSFET is the white it was bought as. A
        # kelvin field for it would be a setting without an effect.
        if getattr(lampe, "tunable", False):
            self.light_body.addWidget(self._row(self.specs["cct"]))

    def _use_light(self, which: str) -> None:
        """Which of its two lights the lamp shows while this page is open.

        Nothing is stored: once the page closes, the one before the
        photograph applies again.
        """
        self.capture_light = which == "capture"
        self.backend.set_light_preset(which)
        self.light_ctl.set_value(which)
        # A lamp the booth cannot dim burns the same before and during.
        gleich = not getattr(self.backend.light, "dimmable", True)
        self.light_says.setText("So wird das Foto." if self.capture_light or gleich
                                else "So sehen sich die Gäste, bevor es losgeht.")

    def _show_camera(self) -> None:
        """Bring the page in line with what is set and with what was measured."""
        self.data["values"] = read_settings(self.backend.config)["values"]
        gemessen = self.backend.measured()
        controls = self.backend.config.section("camera").get("controls", {})
        for path, ctl in self.controls.items():
            wert = self.data["values"].get(path)
            if isinstance(ctl, LevelControl) and wert is not None:
                ctl.set_value(float(wert))
        for key in self.backend.MEASURED:
            wert = (gemessen or {}).get(key)
            ctl = self.controls.get(f"camera.{key}")
            if ctl is None:
                continue
            if wert:
                ctl.set_hint(wert, wert, "gemessen")
            elif ctl.spec.get("normal"):
                ctl.set_hint(*ctl.spec["normal"], "normal")
        self.back_to_measured.setEnabled(self.backend.by_hand())
        such = self.controls.get("gpio.light_auto_search")
        if such is not None:
            such.setChecked(bool(self.data["values"].get("gpio.light_auto_search")))
        self.measured_line.say(*self._measured_in_words(
            gemessen, controls, self.backend.drift.state()["what"]))
        self._use_light("capture" if self.capture_light else "idle")

    @staticmethod
    def _measured_in_words(found: dict[str, Any] | None, controls: dict[str, Any],
                           wrong: str = "") -> tuple[str, QColor]:
        if found is None:
            if controls.get("calibrated_lux") is None:
                return "Noch nicht eingemessen.", theme.WARN
            return ("Eingemessen, aber die Box weiß nicht mehr, wann. Im Zweifel neu "
                    "einmessen.", theme.FAINT)
        wann = clock(found["at"])
        if found["changed"]:
            return (f"Eingemessen {wann}, seitdem ist das Licht beim Foto verstellt. "
                    "Bitte neu einmessen.", theme.WARN)
        if wrong:
            return f"Eingemessen {wann}, seitdem {WORDS[wrong].since}", theme.WARN
        if not found.get("lamp", True):
            return (f"Eingemessen {wann}, aber ohne die Leuchte. Bitte noch einmal, sobald "
                    "sie an ist.", theme.WARN)
        if not found.get("sharp", True):
            return (f"Eingemessen {wann}, aber ohne die Schärfe. Bitte noch einmal, mit "
                    "einem Blatt Text am Platz der Gäste.", theme.WARN)
        return f"Passt. Eingemessen {wann}.", theme.SAGE

    def _restore_measured(self) -> None:
        self.backend.restore_measured()
        self.header.flash()
        self._use_light("capture")
        self._show_camera()

    def _open_shot(self, mode: str) -> None:
        self.shot.open(mode)

    def _shot_closed(self) -> None:
        """After a test shot or a calibration, back to the light that was on."""
        if self.capture_light:
            self.backend.set_light_preset("capture")

    def _calibrated(self, _values: str) -> None:
        """The measured values are in the configuration now, so show them."""
        self.light_moved = False
        self._show_camera()
        self.header.flash("Eingemessen")

    # -- EventPics -------------------------------------------------------------------
    def _eventpics_page(self, fields: list[dict[str, Any]]) -> QWidget:
        """How far the upload has come, and beside it where it goes.

        The switch is always there, everything else only when it is on:
        otherwise half the page would be buttons that lead nowhere.
        """
        specs = {spec["key"]: spec for spec in fields}
        wrap = QWidget()
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(22)

        links = Card()
        links.box.setContentsMargins(24, 10, 24, 10)
        links.box.addWidget(self._row(specs["enabled"]))
        self.ep_uploads = QWidget()
        box = QVBoxLayout(self.ep_uploads)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(hairline())
        box.addSpacing(24)
        self.upload_figure = UploadFigure()
        box.addWidget(self.upload_figure)
        box.addSpacing(8)
        self.upload_line = StateLine()
        box.addWidget(self.upload_line)
        box.addSpacing(22)
        box.addWidget(hairline())
        box.addWidget(self._row(specs["upload_shots"]))
        links.box.addWidget(self.ep_uploads)
        row.addWidget(links, 1, Qt.AlignmentFlag.AlignTop)

        self.ep_access = Card()
        self.ep_access.box.setContentsMargins(24, 10, 24, 22)
        ep = self.data["eventpics"]
        knoepfe = QWidget()
        reihe = QHBoxLayout(knoepfe)
        reihe.setContentsMargins(0, 0, 0, 0)
        reihe.setSpacing(12)
        self.qr_btn = button("QR-Code scannen", "action", self._open_scan)
        reihe.addWidget(self.qr_btn)
        reihe.addWidget(button("Eintippen", "quiet", self._type_key))
        schluessel = setting_row("API-Schlüssel", "Aus deinem EventPics-Konto", knoepfe)
        self.key_help = schluessel.findChild(QLabel, "rowHelp")
        self.event_ctl = ChoiceControl(self.chooser, "Event",
                                       [(ep["link_id"], ep["event_title"] or ep["link_id"])]
                                       if ep["link_id"] else [], ep["link_id"])
        self.event_ctl.changed.connect(self._event_chosen)
        self.album_ctl = ChoiceControl(self.chooser, "Album", [("", "Kein Album")], ep["album_id"])
        self.album_ctl.changed.connect(lambda _v: self._save_event())
        self.room = StateLine()
        self.room.words.setWordWrap(False)
        speicher = setting_row("Freier Speicher", " ", self.room)
        self.room_help = speicher.findChild(QLabel, "rowHelp")
        #: Only there while the server says how much room is left.
        self.room_row = QWidget()
        zeilen = QVBoxLayout(self.room_row)
        zeilen.setContentsMargins(0, 0, 0, 0)
        zeilen.setSpacing(0)
        zeilen.addWidget(hairline())
        zeilen.addWidget(speicher)
        self.ep_access.box.addWidget(stacked([
            schluessel,
            setting_row("Event", "Hierhin kommen die Bilder.", self.event_ctl)]))
        self.ep_access.box.addWidget(self.room_row)
        self.ep_access.box.addWidget(hairline())
        self.ep_access.box.addWidget(setting_row("Album", "", self.album_ctl))
        self._show_room()
        self.ep_access.box.addWidget(hairline())
        self.ep_access.box.addSpacing(16)
        stand = QHBoxLayout()
        stand.setSpacing(20)
        self.ep_status = StateLine()
        stand.addWidget(self.ep_status, 1)
        stand.addWidget(button("Neu laden", "quiet", lambda: self._eventpics_task("events")))
        self.ep_access.box.addLayout(stand)
        self.qr_hint = label("", "help", wrap=True)
        self.ep_access.box.addWidget(self.qr_hint)
        row.addWidget(self.ep_access, 1, Qt.AlignmentFlag.AlignTop)
        self._eventpics_task("status")
        self._ask_uploads()
        return wrap

    def _show_eventpics(self) -> None:
        an = bool(read_settings(self.backend.config)["values"].get("eventpics.enabled"))
        self.ep_uploads.setVisible(an)
        self.ep_access.setVisible(an)

    # -- how far the upload has come -------------------------------------------------
    def _ask_uploads(self) -> None:
        """Count again, off this thread, and once more a moment later."""
        if self.page != "eventpics" or not self.isVisible():
            return

        def work() -> None:
            try:
                stats = self.backend.journal.stats("eventpics")
                stats["online"] = self.backend.eventpics_reachable()
                gallery = self.backend.eventpics.status()
                stats.update({key: gallery.get(key) for key in ("configured", "full")})
            except Exception:  # noqa: BLE001 - a count, nothing more
                log.debug("Counting the uploads failed", exc_info=True)
                return
            self.bridge.uploads.emit(stats)

        threading.Thread(target=work, name="ui-uploads", daemon=True).start()
        self.upload_timer.start()

    def _uploads_counted(self, stats: dict) -> None:
        if self.page == "eventpics":
            self.upload_figure.set_counts(stats)
            self.upload_line.say(*self._uploads_in_words(stats))
            self._show_room()

    def _show_room(self) -> None:
        """What is left in the chosen event, and nothing while nobody knows."""
        gallery, event = self.backend.eventpics, self.event_ctl.current
        free, full = gallery.free.get(event), event in gallery.full
        self.room_row.setVisible(full or free is not None)
        said = ""
        if full:
            self.room.say("voll", theme.WARN)
            said = ("Lösch Bilder im Event oder erweitere den Speicher, dann gehen die "
                    "übrigen von selbst hoch.")
        elif free is not None:
            little = free < LITTLE_ROOM
            self.room.say(amount(free), theme.WARN if little else theme.SAGE)
            if little:
                said = "Wird knapp. Ist er voll, warten die Bilder auf der Box."
        self.room_help.setText(said)
        self.room_help.setVisible(bool(said))

    @staticmethod
    def _uploads_in_words(stats: dict[str, Any]) -> tuple[str, QColor]:
        if stats.get("pending"):
            if not stats.get("configured", True):
                return ("Die Bilder warten, bis Schlüssel und Event eingetragen sind.",
                        theme.WARN)
            if not stats.get("online", True):
                return ("Keine Verbindung zu event.pics. Die Bilder bleiben auf der Box und "
                        "gehen von selbst hoch, sobald das Netz wieder da ist, die ältesten "
                        "zuerst.", theme.WARN)
            if stats.get("full"):
                return StorageFull.TEXT, theme.WARN
            if stats.get("waiting_for"):
                return (f"Die Bilder warten und werden immer wieder versucht. "
                        f"{stats['waiting_for']}", theme.WARN)
            return "Wird gerade hochgeladen.", theme.WARN
        if stats.get("failed"):
            wer = ("1 Bild wird" if stats["failed"] == 1 else f"{stats['failed']} Bilder werden")
            return (f"{wer} nicht angenommen, die Box versucht es weiter. "
                    f"{stats.get('last_error') or ''}".strip(), theme.ERR)
        if stats.get("done"):
            return (f"Alles oben. Das letzte Bild ging {clock(stats['last_done_at'])} hoch.",
                    theme.SAGE)
        return "Noch nichts hochgeladen.", theme.FAINT

    # -- the way into the account ----------------------------------------------------
    def _type_key(self) -> None:
        self.keyboard.ask_text("API-Schlüssel", "", self._key_typed,
                               hint="Aus deinem EventPics-Konto", secret=True)

    def _key_typed(self, text: str) -> None:
        text = text.strip()
        if text:
            self._save({"values": {"eventpics.api_key": text}})
            self._eventpics_task("status")

    def _open_scan(self) -> None:
        self._scan_hit = False
        self.scan.open()

    def _scan_found(self, result: dict) -> None:
        if result.get("purpose") == "wifi":
            # Join straight away rather than on the way out: the screen still
            # says "connecting", and that is where it should be true.
            self._wlan_verbinden(result["ssid"], result.get("password"))
            return
        self._scan_hit = True

    def _scan_closed(self) -> None:
        if self.page == "wlan":
            return
        if self._scan_hit:
            self._scan_hit = False
            # Rebuilt rather than patched: the key is shown masked, the
            # connection notice and the event list all hang off it.
            self.go("eventpics")
        else:
            self._eventpics_task("status")

    def _eventpics_task(self, what: str) -> None:
        self.ep_status.say("Events werden geladen …" if what == "events"
                           else "Wird geprüft …", theme.FAINT)
        backend = self.backend

        def work() -> None:
            try:
                if what == "events":
                    result = backend.eventpics_events()
                else:
                    result = {"ok": True, **backend.eventpics_status()}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": str(exc)}
            self.bridge.eventpics.emit(what, result)

        threading.Thread(target=work, name=f"ui-eventpics-{what}", daemon=True).start()

    def _eventpics_result(self, what: str, result: dict) -> None:
        if self.page != "eventpics":
            return
        if not result.get("ok"):
            self.ep_status.say(result.get("error") or "Fehlgeschlagen", theme.ERR)
            return
        if what == "events":
            self._events_loaded(result.get("events") or [])
            return
        self.qr_btn.setVisible(bool(result.get("qr_possible")))
        self.qr_hint.setVisible(not result.get("qr_possible"))
        self.qr_hint.setText("QR-Erkennung fehlt. Mit „sudo apt install zbar-tools“ nachrüsten "
                             "oder den Schlüssel eintippen.")
        maske = result.get("api_key_masked")
        self.key_help.setText(maske or "Aus deinem EventPics-Konto")
        if not maske:
            self.ep_status.say("Es fehlt noch der Schlüssel.", theme.WARN)
            return
        # Straight on to the events. A key is never the goal, the event is,
        # and only the account itself can say whether the way there is open.
        QTimer.singleShot(0, lambda: self._eventpics_task("events"))

    def _events_loaded(self, events: list[dict[str, Any]]) -> None:
        self.epevents = events
        if not events:
            self.ep_status.say("Verbunden, aber im Konto gibt es noch kein Event.", theme.WARN)
            return
        active = self.backend.config.section("eventpics").get("link_id", "")
        known = any(e["linkId"] == active for e in events)
        # If the stored event is not in the list, nothing is preselected:
        # otherwise the evening's pictures would quietly go to a different
        # gallery.
        self.event_ctl.set_options([(e["linkId"], e["title"] or e["linkId"])
                                    for e in events], active if known else "")
        self._fill_albums()
        self._show_goal()

    def _show_goal(self) -> None:
        """Whether the pictures have a gallery to go to."""
        event = self._selected_event()
        active = self.backend.config.section("eventpics").get("link_id", "")
        if event is not None:
            self.ep_status.say(f"Verbunden mit „{event['title'] or event['linkId']}“.",
                               theme.SAGE)
        elif active:
            self.ep_status.say(f"Das gespeicherte Event ({active}) ist im Konto nicht mehr da. "
                               "Bitte neu wählen.", theme.ERR)
        else:
            self.ep_status.say("Verbunden. Jetzt noch ein Event wählen.", theme.WARN)
        self._show_room()

    def _selected_event(self) -> dict[str, Any] | None:
        for ev in self.epevents:
            if ev["linkId"] == self.event_ctl.current:
                return ev
        return None

    def _fill_albums(self) -> None:
        ev = self._selected_event() or {}
        active = self.backend.config.section("eventpics").get("album_id", "")
        options = [("", "Kein Album")] + [(a["id"], a["title"] or a["id"])
                                          for a in ev.get("albums") or []]
        self.album_ctl.set_options(options, active if any(o[0] == active for o in options) else "")

    def _event_chosen(self, _value: str) -> None:
        self._fill_albums()
        self._save_event()

    def _save_event(self) -> None:
        ev = self._selected_event()
        if ev is None:
            self.ep_status.say("Bitte zuerst ein Event wählen.", theme.WARN)
            return
        self._save({"eventpics": {"link_id": ev["linkId"], "album_id": self.album_ctl.current,
                                  "event_title": ev.get("title", "")}})
        self._show_goal()

    # -- groups ----------------------------------------------------------------------
    def _colours_card(self) -> Card:
        """Scheme first, single colours after.

        Almost everyone stops at the first row. Anyone who does go on changes
        one colour, not eight - so the eight sit underneath as what they are,
        the scheme's own values, and an edited one says so.
        """
        card = Card()
        self.scheme_tiles: list[SchemeTile] = []
        reihe = QHBoxLayout()
        reihe.setSpacing(14)
        for key in theme.SCHEMES:
            tile = SchemeTile(key, theme.SCHEME_NAMES.get(key, key))
            tile.clicked.connect(lambda _=False, k=key: self._pick_scheme(k))
            self.scheme_tiles.append(tile)
            reihe.addWidget(tile)
        reihe.addStretch(1)
        card.box.addLayout(reihe)

        card.box.addSpacing(22)
        card.box.addWidget(label("EINZELNE FARBEN", "h3"))
        card.box.addSpacing(12)
        self.role_dots: dict[str, ColourDot] = {}
        self.role_marks: dict[str, QLabel] = {}
        raster = QGridLayout()
        raster.setHorizontalSpacing(18)
        raster.setVerticalSpacing(14)
        for i, role in enumerate(theme.ROLES):
            dot = ColourDot("#000000", role, size=46)
            dot.clicked.connect(lambda _=False, r=role: self._pick_role(r))
            self.role_dots[role] = dot
            beschriftung = QVBoxLayout()
            beschriftung.setSpacing(0)
            beschriftung.addWidget(label(theme.ROLE_NAMES.get(role, role), "label"))
            marke = label("", "help")
            self.role_marks[role] = marke
            beschriftung.addWidget(marke)
            zelle = QHBoxLayout()
            zelle.setSpacing(12)
            zelle.addWidget(dot)
            zelle.addLayout(beschriftung)
            zelle.addStretch(1)
            wrap = QWidget()
            wrap.setLayout(zelle)
            raster.addWidget(wrap, i // 4, i % 4)
        host = QWidget()
        host.setLayout(raster)
        card.box.addWidget(host)
        card.box.addSpacing(14)
        card.box.addWidget(label(
            "Die übrigen Töne werden daraus gerechnet: Kacheln, Linien, graue "
            "Schrift und die lesbaren Varianten von Grün, Orange und Rot. "
            "Deshalb bleibt Text lesbar, auch auf dunklem Grund.", "help", wrap=True))
        self._show_colours()
        return card

    def _show_colours(self) -> None:
        cfg = self.backend.config.section("theme")
        aktiv = str(cfg.get("scheme") or theme.DEFAULT_SCHEME)
        for tile in self.scheme_tiles:
            tile.set_selected(tile.scheme == aktiv)
        gewaehlt = palette.chosen(self.backend.config)
        for role, dot in self.role_dots.items():
            dot.colour = gewaehlt[role]
            dot.update()
            eigen = bool(str(cfg.get(role) or "").strip())
            self.role_marks[role].setText("eigene Farbe" if eigen else gewaehlt[role])

    def _pick_scheme(self, scheme: str) -> None:
        # A new scheme discards the individual colours. Otherwise a red from
        # the old one would stay behind and nobody could work out where it
        # came from.
        payload = {"theme": {"scheme": scheme}}
        payload["theme"].update({role: "" for role in theme.ROLES})
        self._save(payload)
        self._apply_palette()

    def _pick_role(self, role: str) -> None:
        jetzt = palette.chosen(self.backend.config)[role]
        self.colour_picker.ask(theme.ROLE_NAMES.get(role, role), jetzt,
                               lambda value, r=role: self._role_chosen(r, value))

    def _role_chosen(self, role: str, value: str) -> None:
        self._save({"theme": {role: value}})
        self._apply_palette()

    def _apply_palette(self) -> None:
        """Put the new colours on screen without a restart.

        Everything paints straight from the live colour objects, so rewriting
        them and asking for a repaint is enough. Only the stylesheet has to be
        handed over again - Qt copied the old values into it when it parsed it.
        """
        theme.apply(self.backend.config)
        self.setStyleSheet(style())
        # The live image keeps the backing colour it was built with, so it has
        # to be told as well - otherwise a strip of the old background stays
        # along its edge.
        from .preview import set_preview_background  # noqa: PLC0415

        fenster = self.window()
        gaeste = getattr(fenster, "guest", None)
        if gaeste is not None:
            set_preview_background(gaeste.preview, theme.INK)
        self._show_colours()
        oben = self.window()
        if oben is not None:
            oben.update()
        for kind in self.findChildren(QWidget):
            kind.update()

    # -- WLAN --------------------------------------------------------------------
    def _wlan_card(self) -> Card:
        """Scan for networks and join one, right on the screen.

        The booth may do this without any extra privilege: it runs in a real
        local login session, and polkit grants such a session the network
        rights by itself. The same command over SSH would be refused.
        """
        card = Card()
        self.wlan_status = label("", "sub", wrap=True)
        card.box.addWidget(self.wlan_status)
        card.box.addSpacing(14)

        reihe = QHBoxLayout()
        reihe.setSpacing(12)
        self.wlan_scan_btn = button("Netze suchen", "action", self._wlan_scan)
        reihe.addWidget(self.wlan_scan_btn)
        # Beats typing a password of twenty random characters on a
        # touchscreen keyboard, which is what the alternative is.
        reihe.addWidget(button("Mit QR-Code", "quiet", lambda: self.scan.open("wifi")))
        self.wlan_trennen_btn = button("Trennen", "quiet", self._wlan_trennen)
        reihe.addWidget(self.wlan_trennen_btn)
        reihe.addStretch(1)
        card.box.addLayout(reihe)
        card.box.addSpacing(18)

        self.wlan_liste = QVBoxLayout()
        self.wlan_liste.setContentsMargins(0, 0, 0, 0)
        self.wlan_liste.setSpacing(0)
        card.box.addLayout(self.wlan_liste)

        self._wlan_zeigen()
        self._wlan_scan()
        return card

    def _wlan_zeigen(self) -> None:
        """Build the status line and the network list from the last scan."""
        daten = getattr(self, "wlan_daten", None) or {}
        zustand = daten.get("status") or {}
        netze = daten.get("networks") or []
        busy = bool(daten.get("busy"))

        if not daten:
            text = "Wird gesucht …"
        elif not zustand.get("available"):
            text = "Diese Box hat kein WLAN-Modul. Sie läuft am Netzwerkkabel."
        elif zustand.get("connected") and zustand.get("ssid"):
            teile = [f"Verbunden mit {zustand['ssid']}"]
            if zustand.get("ip"):
                teile.append(zustand["ip"])
            if zustand.get("signal"):
                teile.append(f"Signal {zustand['signal']} %")
            if zustand.get("gateway"):
                teile.append(f"Router {zustand['gateway']}")
            text = ", ".join(teile)
        elif busy:
            text = daten.get("note") or "Einen Moment …"
        else:
            # Not just that it failed, but why. "Nicht verbunden" on its own
            # sent the host hunting for an afternoon while the log had said
            # 'no-secrets' the whole time.
            grund = zustand.get("failure") or {}
            if grund.get("text"):
                wo = f" mit „{grund['ssid']}“" if grund.get("ssid") else ""
                text = f"Nicht verbunden{wo}. {grund['text']}"
            else:
                text = "Nicht verbunden. Am Kabel läuft die Box trotzdem."
        if daten.get("error"):
            text = daten["error"]
        self.wlan_status.setText(text)
        self.wlan_status.setStyleSheet(
            f"color: {theme.ERR_INK.name()};" if daten.get("error") else "")

        self.wlan_scan_btn.setEnabled(not busy and zustand.get("available", True))
        self.wlan_trennen_btn.setVisible(bool(zustand.get("connected")))

        clear(self.wlan_liste)
        for i, netz in enumerate(netze):
            teile = [f"{netz['signal']} %"]
            teile.append("gesichert" if netz["secure"] else "offen")
            if netz["saved"]:
                teile.append("gespeichert")
            if netz["active"]:
                teile.append("verbunden")
            zeile = MenuRow(netz["ssid"], " · ".join(teile), last=(i == len(netze) - 1))
            zeile.setEnabled(not busy)
            zeile.clicked.connect(lambda _=False, n=netz: self._wlan_gewaehlt(n))
            self.wlan_liste.addWidget(zeile)

    # -- In the background, never on the paint thread ------------------------------
    def _wlan_arbeit(self, auftrag, note: str) -> None:
        """One Wi-Fi job on its own thread, the result delivered by signal.

        A scan takes seconds, connecting takes longer because DHCP has to
        answer as well. On the paint thread the screen would stand still.
        """
        self.wlan_daten = {**(getattr(self, "wlan_daten", None) or {}),
                           "busy": True, "note": note, "error": ""}
        self._wlan_zeigen()
        brücke = self.bridge

        def arbeit() -> None:
            from booth.hardware import wifi  # noqa: PLC0415

            ergebnis: dict[str, Any] = {"busy": False, "error": ""}
            try:
                fehler = auftrag(wifi)
                if fehler:
                    ergebnis["error"] = fehler
                ergebnis["status"] = wifi.status()
                ergebnis["networks"] = wifi.networks(rescan=False)
            except Exception as exc:  # noqa: BLE001 - must not take the screen down
                log.exception("WLAN task failed")
                ergebnis["error"] = str(exc) or exc.__class__.__name__
            brücke.wlan.emit(ergebnis)

        threading.Thread(target=arbeit, name="ui-wlan", daemon=True).start()

    def _wlan_ready(self, ergebnis: dict) -> None:
        self.wlan_daten = ergebnis
        if self.page == "wlan":
            self._wlan_zeigen()

    def _wlan_scan(self) -> None:
        def auftrag(wifi) -> str:
            if not wifi.device():
                return ""
            if not wifi.radio_on():
                wifi.set_radio(True)
            wifi.networks(rescan=True)
            return ""
        self._wlan_arbeit(auftrag, "Wird gesucht …")

    def _wlan_gewaehlt(self, netz: dict) -> None:
        """A network was tapped: join it, and only ask when that is needed."""
        if netz["active"]:
            return
        if not netz["secure"] or netz["saved"]:
            self._wlan_verbinden(netz["ssid"], None)
            return
        self.keyboard.ask_text(f"Passwort für {netz['ssid']}", "",
                               lambda wert, s=netz["ssid"]: self._wlan_verbinden(s, wert),
                               hint="Mindestens 8 Zeichen", secret=True)

    def _wlan_verbinden(self, ssid: str, passwort: str | None) -> None:
        def auftrag(wifi) -> str:
            ergebnis = wifi.connect(ssid, passwort)
            return "" if ergebnis.get("ok") else (ergebnis.get("error") or "Verbinden fehlgeschlagen")
        self._wlan_arbeit(auftrag, f"Verbinde mit {ssid} …")

    def _wlan_trennen(self) -> None:
        def auftrag(wifi) -> str:
            wifi.disconnect()
            return ""
        self._wlan_arbeit(auftrag, "Wird getrennt …")

    # -- the printer, and what to do when it stops ----------------------------------
    def _printer_card(self) -> QWidget:
        """State, queue and two ways out.

        At the first party the Selphy stopped after twenty prints, the queue
        grew to thirty-six jobs, and the box had no way to say so, let alone
        do anything about it. Both are here now: the queue can be thrown away,
        and the printer can be woken without pulling its power.
        """
        card = Card("Drucker")
        self.printer_state = label("wird geprüft …", "help", wrap=True)
        card.box.addWidget(self.printer_state)
        card.box.addSpacing(14)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(button("Warteschlange leeren", "quiet", lambda: self._printer_task("clear")))
        row.addWidget(button("Drucker aufwecken", "action", lambda: self._printer_task("wake")))
        row.addStretch(1)
        card.box.addLayout(row)
        card.box.addSpacing(10)
        hinweis = label("„Aufwecken“ ist der Weg für einen Drucker, der nichts mehr tut und "
                        "dessen Menü nicht mehr reagiert: Die Box leert die Warteschlange, "
                        "setzt die USB-Verbindung zurück und startet den Druckdienst neu. "
                        "Das ersetzt das Stromtrennen und dauert ein paar Sekunden.", "help",
                        wrap=True)
        card.box.addWidget(hinweis)
        self._printer_task("status")
        return card

    def _printer_task(self, what: str) -> None:
        texte = {"status": "wird geprüft …", "clear": "Warteschlange wird geleert …",
                 "wake": "Drucker wird aufgeweckt, einen Moment …"}
        self.printer_state.setText(texte[what])

        def work() -> None:
            try:
                antwort = self.backend.printer_task(what)
            except Exception as fehler:  # noqa: BLE001 - shown on the card
                antwort = {"ok": False, "text": str(fehler)}
            self.bridge.printer.emit(antwort)

        threading.Thread(target=work, name="ui-printer", daemon=True).start()

    def _printer_done(self, antwort: dict) -> None:
        if not hasattr(self, "printer_state") or self.printer_state is None:
            return
        try:
            self.printer_state.setText(antwort.get("text") or "")
        except RuntimeError:
            # The page was left while the thread was still working.
            return
        self.printer_state.setStyleSheet("" if antwort.get("ok") else f"color: {theme.ERR_INK.name()};")

    def _flow_page(self, fields: list[dict[str, Any]]) -> QWidget:
        """What happens with a photograph, step by step, and how long each takes."""
        wrap = QWidget()
        box = QVBoxLayout(wrap)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(18)
        box.addWidget(label("So läuft ein Foto ab, von links nach rechts. Wenn die Gäste "
                            "selbst tippen, geht es schneller.", "sub", wrap=True))
        row = QHBoxLayout()
        row.setSpacing(9)
        for i, spec in enumerate(fields):
            if i:
                row.addWidget(StepArrow())
            card = Card()
            card.box.addWidget(step_head(i + 1, spec["label"]))
            card.box.addSpacing(16)
            card.box.addWidget(StepScreen(spec["key"]), 0, Qt.AlignmentFlag.AlignHCenter)
            card.box.addSpacing(16)
            text = label(spec["help"], "sub", wrap=True)
            text.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            card.box.addWidget(text, 1)
            card.box.addSpacing(18)
            card.box.addWidget(self._control(spec), 0, Qt.AlignmentFlag.AlignHCenter)
            card.box.addSpacing(8)
            normal = label(f"normal sind {spec['normal']} {spec['unit']}", "help")
            normal.setStyleSheet(f"color: {theme.OK_INK.name()};")
            card.box.addWidget(normal, 0, Qt.AlignmentFlag.AlignHCenter)
            row.addWidget(card, 1)
        box.addLayout(row)
        return wrap

    def _group_card(self, name: str, fields: list[dict[str, Any]], title: bool = True,
                    columns: int = 4) -> QWidget:
        card = Card(name if title else "")
        widgets = [self._field(spec) for spec in fields]
        card.box.addWidget(grid(widgets, max(1, min(len(widgets), columns))))
        return card

    def _power_ask(self) -> None:
        """The question before powering off.

        The computer has no power button: after a shutdown the only way back is
        pulling the plug and putting it in again. So it says that here, before
        anyone presses.
        """
        self.confirm.ask(
            "Box ausschalten",
            "Fährt das System sauber herunter. Das dauert etwa 30 Sekunden. Erst wenn der "
            "Bildschirm dunkel ist, darfst du den Strom trennen, vorher nicht. Zum "
            "Einschalten steckst du die Box einfach wieder an, einen Einschaltknopf hat "
            "sie nicht.",
            "Herunterfahren", self._power_now)

    def _power_now(self) -> None:
        self._power_goodbye()
        try:
            self.backend.shutdown()
        except Exception as fehler:  # noqa: BLE001
            log.exception("Shutdown failed")
            self.header.flash(f"Herunterfahren fehlgeschlagen: {fehler}", bad=True)

    def _power_goodbye(self) -> None:
        """A full-screen farewell, for as long as the screen is still on."""
        schirm = QWidget(self)
        schirm.setGeometry(0, 0, theme.STAGE_W, theme.STAGE_H)
        schirm.setStyleSheet(f"background: {theme.INK.name()};")
        box = QVBoxLayout(schirm)
        box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        gross = label("Die Box fährt herunter", "h1")
        gross.setStyleSheet(f"font-size: 64px; font-weight: 700; color: {theme.BONE.name()};")
        gross.setAlignment(Qt.AlignmentFlag.AlignCenter)
        klein = label("Das dauert etwa 30 Sekunden. Erst wenn der Bildschirm dunkel ist, "
                      "den Strom trennen, vorher nicht.\n"
                      "Zum Einschalten einfach wieder anstecken.", "sub", wrap=True)
        klein.setStyleSheet(f"font-size: 30px; color: {theme.DIM.name()};")
        klein.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(gross)
        box.addSpacing(24)
        box.addWidget(klein)
        schirm.show()
        schirm.raise_()
        schirm.repaint()

    def _field(self, spec: dict[str, Any]) -> QWidget:
        """One setting in a column: name, note, and the control under them."""
        ctl = self._control(spec)
        if isinstance(ctl, Toggle):
            return ctl
        return field(spec["label"], spec.get("help", ""), ctl)

    def _row(self, spec: dict[str, Any]) -> QWidget:
        """One setting on a line of its own, the control at its end."""
        ctl = self._control(spec)
        if isinstance(ctl, Toggle):
            return ctl
        return setting_row(spec["label"], spec.get("help", ""), ctl)

    def _control(self, spec: dict[str, Any]) -> QWidget:
        """The control for one setting, connected and with its value in it."""
        path = f"{spec['section']}.{spec['key']}"
        value = self.data["values"].get(path)
        # `type` is what the value means, `widget` what it is operated with.
        # A percentage can perfectly well be a slider.
        kind = spec.get("widget") or spec["type"]
        if kind == "bool":
            ctl = Toggle(spec["label"], spec.get("help", ""), bool(value))
            ctl.toggled.connect(lambda on, p=path: self._value_changed(p, on))
        elif kind == "segments":
            ctl = Segments([(n, str(n)) for n in range(spec["min"], spec["max"] + 1)],
                           int(value if value is not None else spec["min"]), width=48)
            ctl.changed.connect(lambda v, p=path: self._value_changed(p, v))
        elif kind == "slider":
            ctl = SliderControl(spec, value)
            ctl.changed.connect(lambda v, p=path: self._value_changed(p, v))
        elif kind in ("number", "percent"):
            step = float(spec.get("step", 1))
            ctl = NumberControl(self.keyboard, spec["label"], value, spec.get("min"), spec.get("max"),
                                step=step, unit=str(spec.get("unit", "")),
                                decimals=0 if step >= 1 else 1)
            ctl.changed.connect(lambda v, p=path: self._value_changed(p, v))
        elif kind == "choice":
            ctl = ChoiceControl(self.chooser, spec["label"],
                                [(str(wert), name) for wert, name in spec["options"]],
                                str(value or ""))
            ctl.changed.connect(lambda v, p=path: self._value_changed(p, v))
        elif kind == "secret":
            ctl = TextControl(self.keyboard, spec["label"], value or "", "nicht eingetragen",
                              secret=True, hint=spec.get("help", ""))
            ctl.changed.connect(lambda v, p=path: self._value_changed(p, v))
        else:
            ctl = TextControl(self.keyboard, spec["label"], value or "")
            ctl.changed.connect(lambda v, p=path: self._value_changed(p, v))
        self.controls[path] = ctl
        return ctl

    # -- saving ----------------------------------------------------------------------
    def _value_changed(self, path: str, value: Any) -> None:
        if path == "camera.exposure_bias_ev":
            # Not a value like the others: it moves the exposure with it.
            self.backend.set_brightness(value)
            self.header.flash()
        else:
            self._save({"values": {path: value}})
        if path in ("gpio.light_capture_duty", "light.cct", "light.kind"):
            self.light_moved = True
        if path == "gpio.light_capture_duty" and \
                self.data["values"].get("gpio.light_auto_search"):
            # Whoever sets this light by hand wants it so. The next measuring
            # would search for its own and throw the choice away.
            self._save({"values": {"gpio.light_auto_search": False}})
        if self.page == "capture" and path in self.controls \
                and isinstance(self.controls[path], LevelControl):
            # The lamp goes to the light this slider is about, so that its
            # effect stands in the live picture while the finger is on it.
            self._use_light("idle" if path == "gpio.light_idle_duty" else "capture")
            self._show_camera()
        if path == "eventpics.enabled":
            self._show_eventpics()
            if value:
                self._eventpics_task("status")
        if path == "eventpics.api_key":
            self._eventpics_task("status")
        if path in ("booth.printing_enabled", "booth.gallery_enabled"):
            self._show_print_rows()
        if path == "light.cct":
            # The brightness has not moved, so the lamp's thread would see
            # nothing to do. Push the new colour temperature at it.
            stupsen = getattr(self.backend.light, "nudge", None)
            if stupsen is not None:
                stupsen()
            self._show_camera()
        if path == "light.kind":
            # Without this the change would only take effect on the next start.
            try:
                self.backend.reload_light()
            except Exception as fehler:  # noqa: BLE001
                log.exception("Switching the light failed")
                self.header.flash(f"Leuchte nicht umgestellt: {fehler}", bad=True)
            self._fill_light()
            self._show_camera()

    def _save(self, payload: dict[str, Any], preview: bool = False) -> None:
        try:
            result = apply_settings(self.backend.config, self.backend.camera, payload)
        except Exception as exc:  # noqa: BLE001 - a failure must not take the screen down
            log.exception("Saving settings failed")
            self.header.flash(f"Nicht gespeichert: {exc}", bad=True)
            return
        if any(name.startswith("eventpics.") for name in result.get("changed") or []):
            # Another key or another event may be just what they waited for.
            later(lambda: self.backend.journal.wake("eventpics"))
        if result.get("rejected"):
            self.header.flash("Ein Wert war ungültig", bad=True)
        else:
            self.header.flash()
        if preview:
            self._compose_soon()

    def _save_entries(self, more: dict[str, Any] | None = None) -> None:
        """Save the guests' templates, and whatever changed together with them.

        The one chosen on the start screen stays chosen. Its id carries its
        text, so with a new text it has a new id.
        """
        session = self.backend.session
        gewaehlt = session.choice_for(session.chosen_layout)
        self._save({"guest_choices": self.entries, **(more or {})})
        if gewaehlt is None:
            return
        key = self._entry_key(gewaehlt.to_dict())
        for choice in session.available_choices():
            if self._entry_key(choice.to_dict()) == key:
                session.choose_layout(choice.id)
                return

    # -- preview ---------------------------------------------------------------------
    def _compose_soon(self, delay: int = 300) -> None:
        self.preview_timer.start(delay)

    def _compose_preview(self) -> None:
        if self.preview_busy:
            self.preview_again = True
            return
        choice = self._shown_choice()
        if choice is None:
            self.preview_image.set_preview(None)
            return
        self.preview_busy = True
        self.preview_key = self.shown_key

        def work() -> None:
            started = time.monotonic()
            try:
                sheet = self.backend.compose_preview(choice)
                pictures = self._pictures_of(sheet)
            except Exception:  # noqa: BLE001
                log.exception("Preview failed")
                sheet, pictures = None, ()
            log.debug("Preview in %.0f ms", (time.monotonic() - started) * 1000)
            self.bridge.preview.emit(sheet, pictures)

        threading.Thread(target=work, name="ui-preview", daemon=True).start()

    def _shown_choice(self) -> Choice | None:
        """The template in the preview, the way the guests would get it."""
        entry = self._entry_of(self.shown_key) or self._new_entry(self.shown_key)
        return next(iter(from_config([entry])), None)

    @staticmethod
    def _pictures_of(sheet) -> tuple[QImage, ...]:
        """The sheet, and where its text can be moved also the parts it is made of."""
        if sheet is None:
            return ()
        return tuple(load(each) for each in (
            (sheet.sheet, sheet.bare, sheet.letters) if sheet.letters else (sheet.sheet,)))

    def _preview_ready(self, sheet, pictures: tuple[QImage, ...]) -> None:
        self.preview_busy = False
        if self.page != "picture":
            # The page was left while the sheet was still being drawn.
            self.preview_again = False
            return
        if self.preview_again:
            # Something changed while this one was being drawn. It is out of
            # date, and the text would jump back to where it came from.
            self.preview_again = False
            self._compose_soon(0)
            return
        self.preview_image.set_preview(sheet, pictures)
        self.text_mm = (self.preview_key, sheet.size_mm if sheet is not None else 0.0)
        self._show_size()

