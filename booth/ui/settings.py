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
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from booth import palette
from booth.admin import apply_settings, read_settings

from . import theme
from .controls import (Card, ChoiceControl, ChoiceTile, ChooserOverlay, ColourDot,
                       ColourPickerOverlay, ConfirmOverlay,
                       MenuRow, NumberControl, SchemeTile, Segments, SliderControl,
                       TextControl, Toggle,
                       button, field, grid, label, set_on, setting_row, stacked, style,
                       tile_rows, touch_scrolling)
from .keyboard import KeyboardOverlay
from .scan import ScanScreen
from .shot import ShotScreen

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
#: A fixed set of caption colours. A gradient picker is near impossible to hit
#: with a finger; these go with the sheet backgrounds the box offers.
CAPTION_COLOURS = [("#1E1B18", "Schwarz"), ("#3C3129", "Dunkelbraun"), ("#4A5568", "Schiefer"),
                   ("#8A6A2F", "Gold"), ("#5E7A5A", "Salbei"), ("#9C5B63", "Altrosa"),
                   ("#2F4A6B", "Nachtblau"), ("#FFFFFF", "Weiß")]


#: The sub-pages, in the order they are listed on the start page. Key, title,
#: and the one line underneath it.
#:
#: One long scrolling page had everything on it, which meant finding anything
#: required reading past everything else. A list of eight entries is read in a
#: glance, and each page is then short enough to need no scrolling at all.
PAGES: list[tuple[str, str, str]] = [
    ("picture", "Bild und Druck",
     "Beschriftung, Aufteilung, Hintergrund und Drucken"),
    ("capture", "Kamera und Licht",
     "Einmessen, Testfoto, Belichtung, Fokus und die Leuchte"),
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

PAGE_TITLES = {key: title for key, title, _ in PAGES}


class _Bridge(QObject):
    preview = Signal(object)
    wlan = Signal(dict)
    printer = Signal(dict)
    swatch = Signal(str, object)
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
    """The sheet, exactly as it would print."""

    def __init__(self) -> None:
        super().__init__()
        self.pixmap: QPixmap | None = None
        self.message = "Vorschau wird erzeugt …"
        self.setMinimumHeight(380)

    def set_path(self, path: Path | None) -> None:
        if path is None:
            self.pixmap = None
            self.message = "Für diese Aufteilung gibt es keine Vorschau."
        else:
            self.pixmap = QPixmap(str(path))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(self.rect())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.INK_3)
        p.drawRoundedRect(area, 10, 10)
        inner = area.adjusted(18, 18, -18, -18)
        if self.pixmap is None or self.pixmap.isNull():
            p.setPen(theme.FAINT)
            p.setFont(theme.font(14))
            p.drawText(inner, Qt.AlignmentFlag.AlignCenter, self.message)
        else:
            size = self.pixmap.size().scaled(round(inner.width()), round(inner.height()),
                                             Qt.AspectRatioMode.KeepAspectRatio)
            target = QRectF(inner.center().x() - size.width() / 2,
                            inner.center().y() - size.height() / 2, size.width(), size.height())
            p.drawPixmap(target, self.pixmap, QRectF(self.pixmap.rect()))
        p.end()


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
        self.bridge.wlan.connect(self._wlan_ready)
        self.bridge.printer.connect(self._printer_done)
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(300)
        self.preview_timer.timeout.connect(self._compose_preview)
        self.preview_busy = False
        self.preview_again = False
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
        #: Sheet thumbnails by design, drawn once and kept.
        self.swatch_cache: dict[str, QPixmap] = {}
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
            self._toggle_capture_light()
        self._stop_log()
        self.page = page
        # Fresh values on every switch: a sub-page may have changed something
        # another one shows, and there is no cheap way to know which.
        self.data = read_settings(self.backend.config)
        self._build()
        if page == "picture":
            self._compose_soon(0)
            self._load_swatches()

    def _back(self) -> None:
        if self.page:
            self.go("")
        else:
            self.close_screen()

    def close_screen(self) -> None:
        if self.capture_light:
            self._toggle_capture_light()
        self._stop_log()
        self.keyboard.hide()
        self.chooser.hide()
        self.confirm.hide()
        self.hide()
        self.on_close()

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
        if self.page == "picture":
            # The sheet has to stay put. Scrolling the whole page meant the
            # host scrolled the preview away to reach the thing they were
            # changing, and then could not see what it did.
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
            column.addWidget(self._camera_card(schema.get("Licht", [])))
        elif self.page == "eventpics":
            self.ep_card = self._eventpics_card(schema.get("EventPics-Galerie", []))
            column.addWidget(self.ep_card)
        elif self.page == "wlan":
            column.addWidget(self._wlan_card())
        elif self.page == "flow":
            column.addWidget(self._group_card("Ablauf", schema.get("Ablauf", []),
                                              title=False))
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
            self._show_eventpics_card()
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

        wrap = QWidget()
        wrap.setFixedHeight(self.PAGE_H)
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(22)

        left = Card("So sieht das Blatt aus")
        left.box.addWidget(self._sheet_head())
        left.box.addSpacing(10)
        self.preview_image = PreviewImage()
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
        rechts.addWidget(self._tab_strip())
        self.tab_stack = QStackedWidget()
        self.tab_stack.addWidget(self._template_tab())
        self.tab_stack.addWidget(self._text_tab())
        self.tab_stack.addWidget(self._print_tab())
        rechts.addWidget(self.tab_stack, 1)
        row.addLayout(rechts, 1)
        self._show_choice()
        return wrap

    def _first_shown(self) -> tuple[str, str]:
        """What the preview opens with: the one chosen on the start screen."""
        keys = [self._entry_key(e) for e in self.entries]
        chosen = self.backend.session.choice_for(self.backend.session.chosen_layout)
        if chosen is not None and self._entry_key(chosen.to_dict()) in keys:
            return self._entry_key(chosen.to_dict())
        return keys[0] if keys else ("", "grid4")

    TABS = ("Vorlagen", "Text", "Druck")

    def _tab_strip(self) -> QWidget:
        """Three words instead of three cards stacked down a scrolling page."""
        wrap = QWidget()
        wrap.setFixedHeight(54)
        reihe = QHBoxLayout(wrap)
        reihe.setContentsMargins(0, 0, 0, 0)
        reihe.setSpacing(10)
        self.tab_buttons = []
        for i, name in enumerate(self.TABS):
            b = button(name, "quiet")
            b.setFixedHeight(54)
            set_on(b, i == 0)
            b.clicked.connect(lambda _=False, k=i: self._pick_tab(k))
            self.tab_buttons.append(b)
            reihe.addWidget(b, 1)
        return wrap

    def _pick_tab(self, index: int) -> None:
        self.tab_stack.setCurrentIndex(index)
        for i, b in enumerate(self.tab_buttons):
            set_on(b, i == index)

    # -- the catalogue ---------------------------------------------------------------
    def _template_tab(self) -> QWidget:
        """Templates sorted by how many pictures they take, then by occasion.

        How many pictures comes first because it is the one question a host
        can always answer, and because it quietly settles what can be
        combined with what: a motif that only exists as a single picture
        simply does not appear under four, and nobody ever has to be told
        why.
        """
        wrap = QWidget()
        box = QVBoxLayout(wrap)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(12)
        box.addWidget(label("Antippen zeigt eine Vorlage links und gibt sie frei. "
                            "Noch einmal antippen nimmt sie wieder weg. Die Zahl "
                            "auf der Kachel ist ihr Platz in der Leiste der Gäste.",
                            "help", wrap=True))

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

        # A picture count with more than one arrangement needs a second row:
        # a single picture is either borderless or has a caption under it,
        # and that is a different sheet, not a different design.
        self.arr_row = QHBoxLayout()
        self.arr_row.setSpacing(10)
        box.addLayout(self.arr_row)

        self.catalogue = QScrollArea()
        self.catalogue.setWidgetResizable(True)
        self.catalogue.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.catalogue.setFrameShape(QFrame.Shape.NoFrame)
        touch_scrolling(self.catalogue)
        box.addWidget(self.catalogue, 1)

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
        "1 Bild" and seeing an empty grid, when the single picture with a
        caption is released under the next button along, reads as if the
        release had been lost.
        """
        passend = [lay["id"] for lay in self._layouts_with(shots)]
        if self.shown_key[1] in passend:
            return self.shown_key[1]
        frei = {str(e.get("layout", "")) for e in self.entries}
        return ([lay for lay in passend if lay in frei] or passend or ["grid4"])[0]

    def _layout_of(self, layout_id: str) -> dict[str, Any]:
        for lay in self.data["layouts"]:
            if lay["id"] == layout_id:
                return lay
        return (self.data["layouts"] or [{}])[0]

    def _layouts_with(self, shots: int) -> list[dict[str, Any]]:
        return [lay for lay in self.data["layouts"] if int(lay.get("shots", 1)) == shots]

    def _pick_count(self, shots: int) -> None:
        self.shown_count = shots
        if self.shown_layout not in {lay["id"] for lay in self._layouts_with(shots)}:
            self.shown_layout = self._arrangement_for(shots)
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
        """Rebuild the grid for the arrangement on show."""
        for n, b in self.count_buttons.items():
            set_on(b, n == self.shown_count)
        while self.arr_row.count():
            alt = self.arr_row.takeAt(0).widget()
            if alt is not None:
                alt.deleteLater()
        passend = self._layouts_with(self.shown_count)
        if len(passend) > 1:
            for lay in passend:
                b = button(str(lay.get("name", "")), "quiet")
                b.setFixedHeight(48)
                set_on(b, lay["id"] == self.shown_layout)
                b.clicked.connect(lambda _=False, lid=lay["id"]: self._pick_arrangement(lid))
                self.arr_row.addWidget(b, 1)

        lay = self._layout_of(self.shown_layout)
        self.choice_tiles = []
        self.scene_tiles = self._scene_tiles()
        if lay.get("full_bleed"):
            # The picture covers the whole sheet, so there is no sheet left
            # to design. Offering two dozen backgrounds here was nonsense:
            # every one of them would have come out looking the same.
            self._fill_single()
            return
        gruppen: dict[str, list[ChoiceTile]] = {}
        self.choice_tiles.extend(self.scene_tiles)
        for bg in self.data["backgrounds"]:
            tile = ChoiceTile(bg, lay)
            fertig = self.swatch_cache.get(bg["id"])
            if fertig is not None:
                tile.set_pixmap(fertig)
            tile.clicked.connect(lambda _=False, k=tile: self._tile_clicked(k))
            self.choice_tiles.append(tile)
            gruppen.setdefault(str(bg.get("group") or "Schlicht"), []).append(tile)
        inhalt = QWidget()
        spalte = QVBoxLayout(inhalt)
        spalte.setContentsMargins(0, 0, 0, 0)
        spalte.setSpacing(6)
        # The scenes first. They are the ones where the picture sits inside
        # the artwork instead of on top of it, and that is what somebody
        # looking for something special is looking for.
        if self.scene_tiles:
            spalte.addSpacing(8)
            spalte.addWidget(label("MOTIVE, DAS BILD LIEGT IM BILD", "h3"))
            spalte.addWidget(tile_rows(self.scene_tiles))
        for name in (self.data.get("background_groups") or list(gruppen)):
            kacheln = gruppen.get(name)
            if not kacheln:
                continue
            spalte.addSpacing(8)
            spalte.addWidget(label(name.upper(), "h3"))
            spalte.addWidget(tile_rows(kacheln))
        spalte.addStretch(1)
        inhalt.setObjectName("scrollContent")    # the page colour, not Qt's grey
        self.catalogue.setWidget(inhalt)
        self.catalogue.verticalScrollBar().setValue(0)
        self._load_swatches()
        self._sync_tiles()
        # Once the new grid has its size: bring the marked tile into view.
        QTimer.singleShot(0, self._reveal_shown)

    def _reveal_shown(self) -> None:
        """Scroll the catalogue to the template in the preview."""
        for tile in self.choice_tiles:
            if tile.shown:
                self.catalogue.ensureWidgetVisible(tile, 0, 40)
                return

    def _fill_single(self) -> None:
        """A borderless sheet is one template, not a catalogue of them."""
        lay = self._layout_of(self.shown_layout)
        kachel = ChoiceTile({"id": "", "name": "Randlos", "base": "#E9E4DA"}, lay)
        kachel.clicked.connect(lambda _=False, k=kachel: self._tile_clicked(k))
        self.choice_tiles = [kachel] + self.scene_tiles
        inhalt = QWidget()
        spalte = QVBoxLayout(inhalt)
        spalte.setContentsMargins(0, 0, 0, 0)
        spalte.setSpacing(10)
        spalte.addSpacing(8)
        spalte.addWidget(label("Das Bild deckt das ganze Blatt. Es gibt hier keinen "
                               "Hintergrund zu wählen, weil keiner zu sehen wäre, und "
                               "auch keinen Text.", "help", wrap=True))
        spalte.addWidget(tile_rows([kachel]))
        if self.scene_tiles:
            spalte.addSpacing(10)
            spalte.addWidget(label("MOTIVE, DAS BILD LIEGT IM BILD", "h3"))
            spalte.addWidget(tile_rows(self.scene_tiles))
        spalte.addStretch(1)
        inhalt.setObjectName("scrollContent")    # the page colour, not Qt's grey
        self.catalogue.setWidget(inhalt)
        self.catalogue.verticalScrollBar().setValue(0)
        self._sync_tiles()

    @staticmethod
    def _entry_key(entry: dict) -> tuple[str, str]:
        if entry.get("scene"):
            return "scene", str(entry["scene"])
        return str(entry.get("design", "")), str(entry.get("layout", ""))

    def _sync_tiles(self) -> None:
        platz = {self._entry_key(e): i + 1 for i, e in enumerate(self.entries)}
        for tile in self.choice_tiles:
            tile.set_released(tile.key in platz)
            tile.set_place(platz.get(tile.key, 0))
            tile.set_shown(tile.key == self.shown_key)
        if hasattr(self, "sheet_name"):
            self._show_choice()

    def _scene_tiles(self) -> list[ChoiceTile]:
        """The scenes that take as many pictures as the chosen count.

        A scene is a whole template: artwork, arrangement and the tilt of
        every opening in one. There is no design to pair it with, so it
        appears as one tile and not as a row of variants.
        """
        from booth.scenes import thumbnail  # noqa: PLC0415

        raus = []
        for szene in self.data.get("scenes") or []:
            if int(szene.get("shots", 0)) != self.shown_count:
                continue
            kachel = ChoiceTile({"id": "", "name": szene["name"],
                                 "base": szene.get("colour", "#FFFFFF")},
                                szene, scene=szene["id"])
            # Kept, like the design sheets. The catalogue is rebuilt on
            # every tap of a picture count, and reading three 900x600 files
            # off the card each time is slow enough to feel: the card
            # manages about 245 small reads a second.
            bild = self.swatch_cache.get(f"scene:{szene['id']}")
            if bild is None:
                pfad = thumbnail(szene["id"])
                if pfad is not None and Path(pfad).exists():
                    bild = QPixmap(str(pfad))
                    self.swatch_cache[f"scene:{szene['id']}"] = bild
            if bild is not None:
                kachel.set_pixmap(bild)
            kachel.clicked.connect(lambda _=False, k=kachel: self._tile_clicked(k))
            raus.append(kachel)
        return raus

    def _tile_clicked(self, tile: ChoiceTile) -> None:
        """A tap by a finger. The second half of a double tap does nothing.

        On the start screen two quick taps show a template large, so people
        try the same here, and the second one took the template away again.
        """
        jetzt = time.monotonic()
        zuletzt, self._last_click = getattr(self, "_last_click", ("", 0.0)), (tile.key, jetzt)
        if tile.key == zuletzt[0] and jetzt - zuletzt[1] < 0.4:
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
            self.entries.append({"scene": tile.scene} if tile.scene
                                else {"design": tile.key[0], "layout": tile.key[1]})
            self._save({"guest_choices": self.entries})
        elif gezeigt:
            if len(self.entries) == 1:
                self.header.flash("Eine Vorlage muss den Gästen bleiben", bad=True)
            else:
                self.entries = [e for e in self.entries if e not in drin]
                self._save({"guest_choices": self.entries})
        self._sync_tiles()
        self._show_choice()
        self._compose_soon(0)

    def _text_tab(self) -> QWidget:
        wrap = QWidget()
        box = QVBoxLayout(wrap)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(16)
        box.addWidget(self._caption_card())
        box.addStretch(1)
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
        # Where it stands in the guest row, and two buttons to move it. The
        # catalogue is grouped by picture count, so the order the guests
        # actually see is not visible anywhere else on this page.
        # Words and not arrow glyphs: the house font has no triangles, so
        # the buttons came out as two empty boxes.
        self.order_back = button("nach vorn", "quiet", lambda: self._move_shown(-1))
        self.order_place = label("", "sub")
        self.order_fwd = button("nach hinten", "quiet", lambda: self._move_shown(1))
        for b in (self.order_back, self.order_fwd):
            # Held down they keep going. One step a tap is right for a
            # nudge, but a template released last sits in thirteenth place,
            # and nobody taps thirteen times to move it to the front.
            b.setAutoRepeat(True)
            b.setAutoRepeatDelay(500)
            b.setAutoRepeatInterval(140)
        self.order_place.setMinimumWidth(104)
        self.order_place.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.sheet_name)
        row.addWidget(self.sheet_shots)
        row.addStretch(1)
        row.addWidget(self.order_back)
        row.addWidget(self.order_place)
        row.addWidget(self.order_fwd)
        row.addWidget(self.sheet_state)
        row.addWidget(self.sheet_release)
        return wrap

    def _move_shown(self, step: int) -> None:
        """Move the template on show one place along the guest row."""
        i = next((n for n, e in enumerate(self.entries)
                  if self._entry_key(e) == self.shown_key), -1)
        ziel = i + step
        if i < 0 or not 0 <= ziel < len(self.entries):
            return
        self.entries[i], self.entries[ziel] = self.entries[ziel], self.entries[i]
        self._save({"guest_choices": self.entries})
        self._sync_tiles()

    def _show_order(self) -> None:
        """The place of the template on show, or nothing when it has none."""
        if not hasattr(self, "order_place"):
            return
        i = next((n for n, e in enumerate(self.entries)
                  if self._entry_key(e) == self.shown_key), -1)
        offen = i >= 0
        for teil in (self.order_back, self.order_place, self.order_fwd):
            teil.setVisible(offen)
        if offen:
            self.order_place.setText(f"Platz {i + 1} von {len(self.entries)}")
            self.order_back.setEnabled(i > 0)
            self.order_fwd.setEnabled(i < len(self.entries) - 1)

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

    def _show_choice(self) -> None:
        """Bring the head over the sheet in line with the template on show."""
        design_id, layout_id = self.shown_key
        if design_id == "scene":
            szene = next((s for s in (self.data.get("scenes") or [])
                          if s["id"] == layout_id), {})
            self.sheet_name.setText(str(szene.get("name") or layout_id))
            anzahl = int(szene.get("shots", 1))
            self.sheet_shots.setText(f"{anzahl} Bild" if anzahl == 1 else f"{anzahl} Bilder")
            frei = {str(e.get("scene", "")) for e in self.entries}
            offen = layout_id in frei
            self.sheet_state.setText(
                "Freigegeben" if offen
                else "Für die Gäste nicht freigegeben")
            self.sheet_release.setVisible(not offen)
            self._show_order()
            if hasattr(self, "caption_note"):
                self.caption_note.setText("Dieses Motiv trägt keinen Text.")
                self.caption_note.setVisible(True)
            return
        lay = self._layout_of(layout_id)
        shots = int(lay.get("shots", 1))
        self.sheet_name.setText(self._design_name(design_id))
        zahl = "1 Bild" if shots == 1 else f"{shots} Bilder"
        # The arrangement is only worth naming where there is more than one
        # for this count: "4 Bilder, Vier Bilder" says the same thing twice.
        if len(self._layouts_with(shots)) > 1:
            zahl = f"{zahl}, {lay.get('name', '')}"
        self.sheet_shots.setText(zahl)
        frei = {(str(e.get("design", "")), str(e.get("layout", ""))) for e in self.entries}
        offen = self.shown_key in frei
        self.sheet_state.setText(
            "Freigegeben" if offen
            else "Für die Gäste nicht freigegeben")
        self.sheet_release.setVisible(not offen)
        self._show_order()
        # The borderless single picture carries no text at all.
        ohne_text = not lay.get("has_text")
        if hasattr(self, "caption_note"):
            self.caption_note.setText(
                "Auf dem randlosen Einzelbild steht kein Text." if ohne_text else "")
            self.caption_note.setVisible(ohne_text)

    def _caption_card(self) -> Card:
        card = Card("Beschriftung")
        self.caption_note = label("", "help", wrap=True)
        self.caption_note.setContentsMargins(0, 0, 0, 14)
        self.caption_note.setVisible(False)
        card.box.addWidget(self.caption_note)
        event = self.data["event"]
        caption = self.data["caption"]
        self.title_ctl = TextControl(self.keyboard, "Titel", event.get("title", ""), "Anna & Michael")
        self.title_ctl.changed.connect(lambda v: self._save({"event": {"title": v}}, preview=True))
        self.subtitle_ctl = TextControl(self.keyboard, "Untertitel", event.get("subtitle", ""),
                                        "12.07.2026")
        self.subtitle_ctl.changed.connect(lambda v: self._save({"event": {"subtitle": v}},
                                                               preview=True))
        fonts = [(f["id"], f["name"]) for f in self.data["fonts"]]
        self.font_ctl = ChoiceControl(self.chooser, "Schrift", fonts, caption.get("font", "serif"))
        self.font_ctl.changed.connect(lambda v: self._save({"caption": {"font": v}}, preview=True))
        self.size_ctl = NumberControl(self.keyboard, "Größe", float(caption.get("size_mm", 4.5)),
                                      2, 16, step=0.5, unit="mm", decimals=1)
        self.size_ctl.changed.connect(self._size_changed)

        colours = QWidget()
        colour_row = QHBoxLayout(colours)
        colour_row.setContentsMargins(0, 0, 0, 0)
        colour_row.setSpacing(6)
        self.auto_colour = button("Automatisch", "quiet", lambda: self._pick_colour(""))
        colour_row.addWidget(self.auto_colour)
        self.colour_dots: list[ColourDot] = []
        for code, name in CAPTION_COLOURS:
            dot = ColourDot(code, name)
            dot.clicked.connect(lambda _=False, c=code: self._pick_colour(c))
            self.colour_dots.append(dot)
            colour_row.addWidget(dot)
        colour_row.addStretch(1)
        self.colour_hint = label("", "help")
        self._show_colour(caption.get("colour", ""))

        card.box.addWidget(grid([
            field("Titel", "", self.title_ctl),
            field("Untertitel", "", self.subtitle_ctl),
            field("Schrift", "", self.font_ctl),
            field("Größe", "Höhe der Großbuchstaben auf dem 10 × 15 cm Abzug. Das Textfeld "
                  "wächst mit, die Bilder werden entsprechend kleiner.", self.size_ctl),
        ], 2))
        card.box.addSpacing(18)
        card.box.addWidget(label("Farbe"))
        card.box.addSpacing(6)
        card.box.addWidget(colours)
        card.box.addSpacing(4)
        card.box.addWidget(self.colour_hint)
        return card

    def _show_colour(self, colour: str) -> None:
        self.data["caption"]["colour"] = colour
        set_on(self.auto_colour, not colour)
        for dot in self.colour_dots:
            dot.set_selected(dot.colour.lower() == (colour or "").lower())
        self.colour_hint.setText("Feste Farbe" if colour else "Passt sich dem Hintergrund an")

    def _pick_colour(self, colour: str) -> None:
        self._show_colour(colour)
        self._save({"caption": {"colour": colour}}, preview=True)

    def _size_changed(self, value: float) -> None:
        self._save({"caption": {"size_mm": value}}, preview=True)
        # A taller caption band leaves less room for the pictures, and the
        # tiles in the catalogue have to show that.
        self.data["layouts"] = read_settings(self.backend.config)["layouts"]
        self._fill_catalogue()

    def _load_swatches(self) -> None:
        art = [bg["id"] for bg in self.data["backgrounds"]
               if bg.get("art") and bg["id"] not in self.swatch_cache]
        if not art:
            return

        def work() -> None:
            for style in art:
                try:
                    self.bridge.swatch.emit(style, self.backend.background_swatch(style))
                except Exception:  # noqa: BLE001
                    log.debug("Swatch %s failed", style, exc_info=True)

        threading.Thread(target=work, name="ui-swatches", daemon=True).start()

    def _swatch_ready(self, style: str, path) -> None:
        # Kept, because the catalogue is rebuilt whenever the arrangement
        # changes and drawing two dozen sheets again each time would make
        # every tap on "3 Bilder" wait for the disk.
        bild = QPixmap(str(path))
        self.swatch_cache[style] = bild
        for tile in getattr(self, "choice_tiles", []):
            if tile.design["id"] == style:
                tile.set_pixmap(bild)

    # -- camera ----------------------------------------------------------------------
    def _camera_card(self, light_fields: list[dict[str, Any]]) -> Card:
        """Camera and light together, because nobody sets one without the other.

        The lamp sits directly under the live picture: its sliders change the
        light at once, and the effect is in view while the finger is still on
        the slider. The camera's own values go beside it, so that everything
        fits on the screen without scrolling the picture out of sight.
        """
        card = Card()
        row = QHBoxLayout()
        row.setSpacing(22)

        left = QVBoxLayout()
        left.setSpacing(0)
        self.camera_slot = QWidget()
        # Exactly 3:2, like the preview on the guest screen. Anything else and
        # the widget letterboxes the sensor's frame, which shows up as a bright
        # line along one edge.
        self.camera_slot.setFixedSize(576, 384)
        left.addWidget(self.camera_slot, 0, Qt.AlignmentFlag.AlignTop)
        left.addSpacing(22)
        trenner = QFrame()
        trenner.setFixedHeight(1)
        trenner.setStyleSheet(f"background: {theme.LINE.name()};")
        left.addWidget(trenner)
        left.addSpacing(16)
        self.light_fields = light_fields
        self.light_body = QVBoxLayout()
        self.light_body.setContentsMargins(0, 0, 0, 0)
        self.light_body.setSpacing(18)
        left.addLayout(self.light_body)
        self._fill_light()
        left.addStretch(1)
        row.addLayout(left, 0)

        side = QVBoxLayout()
        side.setSpacing(0)
        side.addWidget(label("Stell jemanden auf den späteren Standabstand und lass die Box "
                             "einmessen. Belichtung, Weißabgleich und Fokus werden festgehalten "
                             "und gelten dann den ganzen Abend.", "sub", wrap=True))
        side.addSpacing(14)
        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        buttons.addWidget(button("Automatisch einmessen", "action", lambda: self._open_shot("calibrate")))
        buttons.addWidget(button("Testfoto", "quiet", lambda: self._open_shot("photo")))
        self.light_btn = button("Aufnahmelicht", "quiet", self._toggle_capture_light)
        buttons.addWidget(self.light_btn)
        buttons.addStretch(1)
        side.addLayout(buttons)
        side.addSpacing(10)
        self.measured = label("", "measured", wrap=True)
        side.addWidget(self.measured)
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {theme.LINE.name()};")
        side.addSpacing(8)
        side.addWidget(line)
        side.addSpacing(18)
        for spec in self.data["schema"].get("Kamera", []):
            side.addWidget(self._field(spec))
            side.addSpacing(20)
        side.addStretch(1)
        row.addLayout(side, 1)
        card.box.addLayout(row)
        return card

    def _toggle_capture_light(self) -> None:
        """While aiming, see what it will look like at the moment of the shot.

        Only sets the light, not the stored value: once closed, the modelling
        light applies again.
        """
        self.capture_light = not self.capture_light
        self.backend.set_light_preset("capture" if self.capture_light else "idle")
        if self.light_btn is not None:
            set_on(self.light_btn, self.capture_light)
            self.light_btn.setText("Aufnahmelicht aus" if self.capture_light else "Aufnahmelicht")

    def _open_shot(self, mode: str) -> None:
        self.shot.open(mode)

    def _shot_closed(self) -> None:
        """After a test shot or a calibration, back to the light that was on."""
        if self.capture_light:
            self.backend.set_light_preset("capture")

    def _calibrated(self, values: str) -> None:
        self.measured.setText(values.replace("\n", " · "))
        self.header.flash("Eingemessen")
        # The measured values are in the configuration now; the sliders
        # should show them.
        fresh = read_settings(self.backend.config)["values"]
        for path, ctl in self.controls.items():
            if isinstance(ctl, SliderControl) and fresh.get(path) is not None:
                ctl.set_value(float(fresh[path]))
        self.data["values"] = fresh

    # -- EventPics -------------------------------------------------------------------
    def _eventpics_card(self, fields: list[dict[str, Any]]) -> Card:
        """Everything about the gallery on one card.

        The switch is always there, everything under it only when the switch is
        on - otherwise half the page would be buttons that lead nowhere.
        """
        specs = {spec["key"]: spec for spec in fields}
        card = Card("EventPics-Galerie")
        card.box.addWidget(self._field(specs["enabled"]))
        self.ep_body = QWidget()
        box = QVBoxLayout(self.ep_body)
        box.setContentsMargins(0, 20, 0, 0)
        box.setSpacing(0)
        card.box.addWidget(self.ep_body)

        self.ep_status = label("", "sub", wrap=True)
        box.addWidget(self.ep_status)
        box.addSpacing(14)
        way = QFrame()
        way.setObjectName("keyway")
        way_box = QVBoxLayout(way)
        way_box.setContentsMargins(16, 16, 16, 16)
        way_box.setSpacing(12)
        way_box.addWidget(label("API-Schlüssel", "label"))
        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        self.qr_btn = button("QR-Code scannen", "action", self._open_scan)
        buttons.addWidget(self.qr_btn)
        buttons.addWidget(button("Eintippen", "quiet", self._type_key))
        buttons.addStretch(1)
        way_box.addLayout(buttons)
        self.qr_hint = label("", "help", wrap=True)
        way_box.addWidget(self.qr_hint)
        box.addWidget(way)
        box.addSpacing(16)
        actions = QHBoxLayout()
        actions.setSpacing(12)
        actions.addWidget(button("Events laden", "action", lambda: self._eventpics_task("events")))
        actions.addWidget(button("Verbindung prüfen", "quiet", lambda: self._eventpics_task("status")))
        actions.addStretch(1)
        box.addLayout(actions)
        box.addSpacing(16)
        ep = self.data["eventpics"]
        self.event_ctl = ChoiceControl(self.chooser, "Event",
                                       [(ep["link_id"], ep["event_title"] or ep["link_id"])]
                                       if ep["link_id"] else [], ep["link_id"])
        self.event_ctl.changed.connect(self._event_chosen)
        self.album_ctl = ChoiceControl(self.chooser, "Album", [("", "Kein Album")], ep["album_id"])
        self.album_ctl.changed.connect(lambda _v: self._save_event())
        self.ep_choice = grid([field("Event", "", self.event_ctl),
                               field("Album", "", self.album_ctl)], 2)
        box.addWidget(self.ep_choice)
        box.addSpacing(18)
        box.addWidget(self._field(specs["upload_shots"]))
        self._eventpics_task("status")
        return card

    def _show_eventpics_card(self) -> None:
        values = read_settings(self.backend.config)["values"]
        self.ep_body.setVisible(bool(values.get("eventpics.enabled")))

    def _type_key(self) -> None:
        self.keyboard.ask_text("API-Schlüssel", "", self._key_typed,
                               hint="Aus deinem EventPics-Konto", secret=True)

    def _key_typed(self, text: str) -> None:
        text = text.strip()
        if text:
            self._save({"values": {"eventpics.api_key": text}})
            self._ep_autoload = True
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
            # And straight on to the events: a key is never the goal, the
            # event is, and whoever has just held up a code does not want to
            # hunt for a second button afterwards.
            self._ep_autoload = True
            self.go("eventpics")
        else:
            self._eventpics_task("status")

    def _eventpics_task(self, what: str) -> None:
        texts = {"events": "Events werden geladen …",
                 "status": "Verbindung wird geprüft …"}
        self.ep_status.setText(texts[what])
        self.ep_status.setStyleSheet("")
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
        def status(text: str, bad: bool = False) -> None:
            self.ep_status.setText(text)
            self.ep_status.setStyleSheet(f"color: {theme.ERR_INK.name()};" if bad else "")

        if not result.get("ok"):
            status(result.get("error") or "Fehlgeschlagen", True)
            return
        if what == "events":
            self.epevents = result.get("events") or []
            if not self.epevents:
                status("Keine Events im Konto gefunden.", True)
                return
            active = self.backend.config.section("eventpics").get("link_id", "")
            known = any(e["linkId"] == active for e in self.epevents)
            # If the stored event is not in the list, nothing is preselected:
            # otherwise the evening's pictures would quietly go to a different
            # gallery.
            self.event_ctl.set_options([(e["linkId"], e["title"] or e["linkId"])
                                        for e in self.epevents], active if known else "")
            self._fill_albums()
            if known or not active:
                status(f"{len(self.epevents)} Event(s) geladen.")
            else:
                status(f"Das gespeicherte Event ({active}) ist im Konto nicht mehr da. "
                       "Bitte neu wählen.", True)
            return
        if getattr(self, "_ep_autoload", False):
            self._ep_autoload = False
            if result.get("configured"):
                QTimer.singleShot(0, lambda: self._eventpics_task("events"))
        self.qr_btn.setVisible(bool(result.get("qr_possible")))
        self.qr_hint.setText(
            "" if result.get("qr_possible") else
            "QR-Erkennung fehlt. Mit „sudo apt install zbar-tools“ nachrüsten "
            "oder den Schlüssel eintippen.")
        if not result.get("configured"):
            status("Es fehlt noch der Schlüssel oder das Event.", True)
            return
        queue = result.get("queue") or {}
        status(f"Eingerichtet für {result.get('event_title') or result.get('link_id')} · "
               f"Schlüssel {result.get('api_key_masked')} · {queue.get('done', 0)} geladen, "
               f"{queue.get('pending', 0)} offen"
               + (f" · zuletzt: {queue['last_error']}" if queue.get("last_error") else ""),
               bool(queue.get("last_error")))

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
            self.ep_status.setText("Bitte zuerst Events laden und ein Event wählen.")
            return
        self._save({"eventpics": {"link_id": ev["linkId"], "album_id": self.album_ctl.current,
                                  "event_title": ev.get("title", "")}})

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

        while self.wlan_liste.count():
            item = self.wlan_liste.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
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

    def _group_card(self, name: str, fields: list[dict[str, Any]], title: bool = True,
                    columns: int = 4) -> QWidget:
        card = Card(name if title else "")
        widgets = [self._field(spec) for spec in fields]
        card.box.addWidget(grid(widgets, max(1, min(len(widgets), columns))))
        return card

    def _fill_light(self) -> None:
        """Refill the light block: after a change of kind it looks different.

        The choice of lamp is always there, even for one with no remote
        control. Otherwise the block would vanish the moment somebody picked
        "no control", and with it the only way back.
        """
        while self.light_body.count():
            item = self.light_body.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        art = [spec for spec in self.light_fields if spec["key"] == "kind"]
        regler = [spec for spec in self.light_fields if spec["key"] != "kind"]
        # A home-built panel on a MOSFET is the white it was bought as. A
        # kelvin field for it would be a setting without an effect.
        if not getattr(self.backend.light, "tunable", False):
            regler = [spec for spec in regler if spec["key"] != "cct"]
        if art:
            self.light_body.addWidget(grid([self._field(art[0])], 1))
        note = (getattr(self.backend.light, "note", "") or "").strip()
        if note:
            hinweis = label(note, "help", wrap=True)
            hinweis.setStyleSheet(f"font-size: 13px; color: {theme.ERR.name()};")
            self.light_body.addWidget(hinweis)
        if getattr(self.backend.light, "dimmable", True):
            self.light_body.addWidget(grid([self._field(spec) for spec in regler], 1))
        else:
            self.light_body.addWidget(label(
                "Diese Leuchte regelt die Box nicht. Sie brennt den ganzen Abend mit der "
                "Helligkeit, die du an ihr eingestellt hast, auch die drei Lichtknöpfe "
                "auf der Gästeseite sind dann weg.", "help", wrap=True))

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
        elif kind in ("slider", "distance"):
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
        self._save({"values": {path: value}})
        if path == "eventpics.enabled":
            self._show_eventpics_card()
            if value:
                self._eventpics_task("status")
        if path == "eventpics.api_key":
            self._eventpics_task("status")
        if path in ("booth.printing_enabled", "booth.gallery_enabled"):
            self._show_print_rows()
        if path in ("gpio.light_idle_duty", "gpio.light_capture_duty"):
            # Camera and light share a page so that the lamp can be judged in
            # the live picture beside the slider. For that it has to follow the
            # slider at once, not on the next shot.
            self.backend.set_light_preset("capture" if self.capture_light else "idle")
        if path == "light.cct":
            # The brightness has not moved, so the lamp's thread would see
            # nothing to do. Push the new colour temperature at it.
            stupsen = getattr(self.backend.light, "nudge", None)
            if stupsen is not None:
                stupsen()
            self.header.flash("Farbtemperatur gesetzt, bitte neu einmessen")
        if path == "light.kind":
            # Without this the change would only take effect on the next start.
            try:
                self.backend.reload_light()
            except Exception as fehler:  # noqa: BLE001
                log.exception("Switching the light failed")
                self.header.flash(f"Leuchte nicht umgestellt: {fehler}", bad=True)
            self._fill_light()

    def _save(self, payload: dict[str, Any], preview: bool = False) -> None:
        try:
            result = apply_settings(self.backend.config, self.backend.camera, payload)
        except Exception as exc:  # noqa: BLE001 - a failure must not take the screen down
            log.exception("Saving settings failed")
            self.header.flash(f"Nicht gespeichert: {exc}", bad=True)
            return
        if result.get("rejected"):
            self.header.flash("Ein Wert war ungültig", bad=True)
        else:
            self.header.flash()
        if preview:
            self._compose_soon()

    # -- preview ---------------------------------------------------------------------
    def _compose_soon(self, delay: int = 300) -> None:
        self.preview_timer.start(delay)

    def _compose_preview(self) -> None:
        if self.preview_busy:
            self.preview_again = True
            return
        self.preview_busy = True
        booth = self.backend.config.section("booth")
        # The format the host is designing, not the first released one: those
        # two were the same thing until the formats became several.
        gezeigt = getattr(self, "shown_key", None)
        layout_id = gezeigt[1] if gezeigt else \
            (booth.get("enabled_layouts") or ["grid4"])[0]
        design = gezeigt[0] if gezeigt else str(booth.get("background_style", "creme"))
        args = (layout_id, design,
                str(booth.get("event_title", "")), str(booth.get("event_subtitle", "")),
                str(booth.get("caption_font", "serif")), str(booth.get("caption_colour", "")),
                float(booth.get("caption_size_mm", 4.5)))

        def work() -> None:
            started = time.monotonic()
            try:
                path = self.backend.compose_preview(*args)
            except Exception:  # noqa: BLE001
                log.exception("Preview failed")
                path = None
            log.debug("Preview in %.0f ms", (time.monotonic() - started) * 1000)
            self.bridge.preview.emit(path)

        threading.Thread(target=work, name="ui-preview", daemon=True).start()

    def _preview_ready(self, path) -> None:
        self.preview_busy = False
        self.preview_image.set_path(Path(path) if path else None)
        if self.preview_again:
            self.preview_again = False
            self._compose_soon(0)

