"""Does every text still fit where it is drawn?

Walks through every screen of the booth with the longest texts it can carry.
Qt cuts a text off at the box it is given, so each one is drawn once more
with nothing to stop it, and any ink outside its box is a letter the booth
cuts off. A text may not reach over the edge of its own widget either, a
button needs some air on both sides of its word, and no character may come
from another typeface.

Run it after changing the typeface, a text or the size of a box:

    python3 tests/test_text_fits.py
    python3 tests/test_text_fits.py --pictures /tmp/screens

    python3 tests/test_text_fits.py --scheme night

The second form also saves every screen, to look at them all. The third walks
through them in another colour scheme. In each one every text has to stand
out from what it is written on: white letters on a white ground fit perfectly
and still say nothing. Needs no camera, no printer and no config.json, and
leaves the booth's own journal, log and settings alone.
"""
from __future__ import annotations

import ast
import json
import logging
import math
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (QColor, QFont, QFontInfo, QFontMetrics, QFontMetricsF,
                           QImage, QPainter, QPixmap, QRawFont)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QLabel, QPushButton,
                               QStyle, QStyleOptionButton, QWidget)
from shiboken6 import isValid

app = QApplication([])

from booth.ui import theme

theme.load_fonts()

PICTURES = None
if "--pictures" in sys.argv:
    PICTURES = Path(sys.argv[sys.argv.index("--pictures") + 1])
    PICTURES.mkdir(parents=True, exist_ok=True)

#: Room a drawn button keeps between its word and its edge, on each side.
AIR = 10

SCHEME = sys.argv[sys.argv.index("--scheme") + 1] if "--scheme" in sys.argv else ""

#: How much letters have to stand out from their ground. theme.on() aims for
#: 3.0, and a key that has nothing to do right now is a shade below that.
STANDS_OUT = 2.8
#: The texts painted in this look: who, where, in which colour. And those that
#: have been compared with their ground already.
painted: list = []
compared: set = set()

checked: set = set()
faults: dict[str, str] = {}
shortened: dict[str, str] = {}
screen_name = ""


# -- looking at one text -------------------------------------------------------
def missing(font: QFont, box: QRectF, flags: int, text: str) -> int:
    """How many pixels of a text its box cuts off."""
    if box.contains(QFontMetricsF(font).boundingRect(box, flags, text)):
        return 0
    edge = 160
    # Lines of a grey picture are padded to four bytes, and nobody clears
    # the padding: a width that needs none keeps it out of the count.
    size = QSize(4 * math.ceil(box.width() / 4) + 2 * edge, math.ceil(box.height()) + 2 * edge)
    place = QRectF(edge + box.x() % 1, edge + box.y() % 1, box.width(), box.height())
    image = QImage(size, QImage.Format.Format_Grayscale8)
    image.fill(0)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    p.setPen(QColor("#FFFFFF"))
    p.setFont(font)
    p.drawText(place, flags | int(Qt.TextFlag.TextDontClip), text)
    p.end()
    # Everything inside the box is allowed. What is left is lost ink.
    p = QPainter(image)
    p.fillRect(place.toAlignedRect(), QColor("#000000"))
    p.end()
    return sum(value > 60 for value in bytes(image.constBits()))


def fault(text: str, why: str) -> None:
    faults.setdefault(f"{screen_name}: {text!r}", why)


def borrowed(font: QFont, text: str) -> None:
    """Characters the house font does not have.

    Qt takes them from whatever else is installed: an arrow comes out in
    another style, and as an empty box where no face has it.
    """
    face = QRawFont.fromFont(font)
    foreign = sorted({c for c in text if not c.isspace() and not face.supportsCharacter(ord(c))})
    if foreign:
        fault(text, f"{' '.join(foreign)} gibt es in Inter nicht")


def drawn(p: QPainter, widget: QWidget | QPixmap, where, *rest) -> None:
    """One text the booth has just painted itself."""
    text = str(rest[-1])
    if not text.strip():
        return
    font = p.font()
    metrics = QFontMetricsF(font)
    if isinstance(widget, QWidget) and widget.isEnabled() and p.opacity() == 1:
        flags = int(rest[0]) if len(rest) > 1 else 0
        spot = metrics.boundingRect(where, flags, text) if isinstance(where, QRectF) \
            else metrics.tightBoundingRect(text).translated(QPointF(where))
        painted.append((widget, p.transform().mapRect(spot), p.pen().color(), text))
    key = (type(widget).__name__, text, font.key(), str(where), widget.width())
    if key in checked:
        return
    checked.add(key)
    borrowed(font, text)
    if isinstance(where, QRectF):
        flags = int(rest[0]) if len(rest) > 1 else 0
        cut = missing(font, where, flags, text)
        if cut:
            fault(text, f"{cut} Pixel abgeschnitten, Platz {where.width():.0f} x "
                        f"{where.height():.0f}, {font.pixelSize()} px")
        box = metrics.boundingRect(where, flags, text)
        if box.height() < 1.5 * metrics.height():
            # One line: what counts is the ink, not the line box around it.
            ink = metrics.tightBoundingRect(text)
            box = QRectF(box.left(), box.top() + metrics.ascent() + ink.top(),
                         box.width(), ink.height())
    else:
        ink = metrics.tightBoundingRect(text)
        box = ink.translated(QPointF(where))
    box = p.transform().mapRect(box)
    edge = QRectF(widget.rect())
    if isinstance(widget, widgets.Button):
        edge = edge.adjusted(widget.pad + AIR, widget.pad, -widget.pad - AIR, -widget.pad)
    over = max(edge.left() - box.left(), box.right() - edge.right(),
               edge.top() - box.top(), box.bottom() - edge.bottom())
    if over > 0.5:
        fault(text, f"reicht {over:.0f} Pixel über den Rand, {font.pixelSize()} px")


class Watcher(QPainter):
    """The painter of the booth, except that it looks at every text."""

    def __init__(self, *target) -> None:
        super().__init__(*target)
        self.target = target[0] if target else None

    def drawText(self, *args):  # noqa: N802 - Qt name
        # A tile that slides is drawn into a picture first, and only moved.
        if isinstance(self.target, (QWidget, QPixmap)):
            drawn(self, self.target, *args)
        return super().drawText(*args)


def watch_shortening(base):
    class Metrics(base):
        def elidedText(self, text, mode, width, *more):  # noqa: N802 - Qt name
            out = super().elidedText(text, mode, width, *more)
            if out != text:
                shortened.setdefault(text, out)
            return out
    return Metrics


def covered(widget: QWidget, window: QWidget, at) -> bool:
    """Whether something else lies on top of this widget there."""
    top = window.childAt(at)
    if top is None or top is widget or top.isAncestorOf(widget) or widget.isAncestorOf(top):
        return False
    mine, other = widget, top
    while not mine.parentWidget().isAncestorOf(top):
        mine = mine.parentWidget()
    while other.parentWidget() is not mine.parentWidget():
        other = other.parentWidget()
    order = mine.parentWidget().children()
    return order.index(other) > order.index(mine)


def stands_out(grabbed: QPixmap, window: QWidget, wall: str = "") -> None:
    """Whether the letters painted just now can be told from what is under them."""
    ratio = grabbed.devicePixelRatio()
    image = grabbed.toImage().convertToFormat(QImage.Format.Format_RGB888)
    picture = Image.frombuffer("RGB", (image.width(), image.height()), bytes(image.constBits()),
                               "raw", "RGB", image.bytesPerLine(), 1)
    for widget, spot, colour, text in painted:
        if not isValid(widget) or not widget.isVisible() or not (
                widget is window or window.isAncestorOf(widget)):
            continue
        spot = spot.intersected(QRectF(widget.visibleRegion().boundingRect()))
        spot = QRectF(widget.mapTo(window, spot.topLeft().toPoint()), spot.size())
        key = (text, colour.rgb(), str(spot), type(widget).__name__, wall)
        if key in compared or spot.width() < 4 or spot.height() < 8 \
                or covered(widget, window, spot.center().toPoint()):
            continue
        compared.add(key)
        area = QRectF(spot.topLeft() * ratio, spot.size() * ratio).toAlignedRect() \
            .intersected(image.rect())
        if area.isEmpty():
            continue
        part = picture.crop((area.left(), area.top(), area.right() + 1, area.bottom() + 1))
        pen = (colour.red(), colour.green(), colour.blue())
        letters = every = 0
        ground: dict = {}                # what shows through a pane is never one colour
        for count, at in part.getcolors(part.width * part.height):
            every += count
            if max(abs(a - b) for a, b in zip(at, pen)) < 12:
                letters += count
            else:
                place = ground.setdefault(tuple(part // 24 for part in at), [0, at])
                place[0] += count
        if not letters:
            continue                     # it was painted over again in the meantime
        # Letters never fill the box around them. If they seem to, the ground
        # has their colour.
        under = colour if letters > 0.9 * every else QColor(*max(ground.values())[1])
        # The figures in the grey places of a sheet are meant to be faint.
        if theme.contrast(colour, under) < (2.0 if text.isdigit() else STANDS_OUT):
            fault(text, f"{colour.name()} auf {under.name()}, Kontrast nur "
                        f"{theme.contrast(colour, under):.1f} ({type(widget).__name__})")


def standard_widgets(window: QWidget) -> None:
    """The labels and buttons Qt draws itself, from the stylesheet."""
    for w in window.findChildren(QLabel) + window.findChildren(QPushButton):
        text = w.text()
        if not text.strip() or not w.isVisible():
            continue
        w.ensurePolished()
        key = (w.objectName(), text, w.font().key(), w.width(), w.height())
        if key in checked:
            continue
        checked.add(key)
        borrowed(w.font(), re.sub(r"<[^>]*>", " ", text) if text.startswith("<") else text)
        if w.isEnabled() and not text.startswith("<"):
            painted.append((w, QRectF(w.contentsRect()), w.palette().color(w.foregroundRole()), text))
        if isinstance(w, QLabel):
            if text.startswith("<"):         # a line of the log, a small table
                need = w.heightForWidth(w.width())
                if need > w.height():
                    fault(text, f"braucht {need} Pixel Höhe, hat {w.height()}")
                continue
            m = w.margin()
            box = QRectF(w.contentsRect().adjusted(m, m, -m, -m))
            flags = int(w.alignment())
            if w.wordWrap():
                flags |= int(Qt.TextFlag.TextWordWrap)
        else:
            option = QStyleOptionButton()
            w.initStyleOption(option)
            box = QRectF(w.style().subElementRect(
                QStyle.SubElement.SE_PushButtonContents, option, w))
            left = w.objectName() in ("row", "input", "choice")
            flags = int(Qt.AlignmentFlag.AlignVCenter) | int(Qt.TextFlag.TextShowMnemonic)
            flags |= int(Qt.AlignmentFlag.AlignLeft if left else Qt.AlignmentFlag.AlignHCenter)
        cut = missing(w.font(), box, flags, text)
        if cut:
            fault(text, f"{cut} Pixel abgeschnitten, Platz {box.width():.0f} x "
                        f"{box.height():.0f}, {w.font().pixelSize()} px")


# -- the booth, without its hardware and without its files ---------------------
import booth.backend as backend_module
from booth.ui import controls, figures, guest, keyboard, log, networks, pin, power, scan
from booth.ui import preview, settings, sheets, shot, splash, templates, welcome, widgets
from booth.ui import window
from booth.admin import all_fields
from booth.eventpics import StorageFull
from booth.hardware.camera import CameraStalled, PiCamera
from booth.overlays import BACKGROUNDS
from booth.scenes import build_scenes

for module in (controls, figures, guest, keyboard, log, pin, scan, settings, sheets, shot,
               splash, templates, welcome, widgets, window):
    for name, stand_in in (("QPainter", Watcher),
                           ("QFontMetrics", watch_shortening(QFontMetrics)),
                           ("QFontMetricsF", watch_shortening(QFontMetricsF))):
        if hasattr(module, name):
            setattr(module, name, stand_in)

work = Path(tempfile.mkdtemp(prefix="text-fits-"))
cfg = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
cfg["app"].update(mock=True, first_start=False, capture_dir=str(work / "captures"))
cfg["light"]["kind"] = "pwm"            # a new booth has none, and no buttons for it
if SCHEME:
    cfg.setdefault("theme", {})["scheme"] = SCHEME
cfg["booth"].update(print_max_copies=6, guest_choices=(
    [{"scene": key} for key in build_scenes()]
    + [{"design": key, "layout": "grid4"} for key in BACKGROUNDS]
    + [{"design": "", "layout": "single"}]))
(work / "captures").mkdir()
if (ROOT / "captures" / "layouts").is_dir():
    shutil.copytree(ROOT / "captures" / "layouts", work / "captures" / "layouts")
(work / "config.json").write_text(json.dumps(cfg), encoding="utf-8")

# Its own journal and its own log: the running booth uses the real ones.
journal, event_log = backend_module.Journal, backend_module.EventLog
backend_module.Journal = lambda _path: journal(work / "booth.db")
backend_module.EventLog = lambda _path: event_log(work / "events.log")
# Everything that would ask real hardware in the background stays quiet. The
# answers are handed in below, the longest ones there are. Nothing looks for a
# printer either: on a booth that would set up a queue.
backend_module.printer_setup.autoselect = lambda current="": {
    "printer": current, "changed": False, "found": [], "note": ""}
guest.GuestScreen._status_loop = lambda self: None
scan.ScanScreen._try_once = lambda self: None
networks.WifiPanel._work = lambda self, *_: None
settings.SettingsScreen._printer_task = lambda self, *_: None
settings.SettingsScreen._eventpics_task = lambda self, *_: None



class Wall(preview.MockPreview):
    """The live picture, or one colour in its place."""

    wall = None

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt name
        if self.wall is None:
            super().paintEvent(event)
        else:
            QPainter(self).fillRect(self.rect(), self.wall)


preview.MockPreview = Wall
backend = backend_module.build_backend(work / "config.json")
theme.apply(backend.config)
win = window.MainWindow(backend)
win.resize(theme.STAGE_W, theme.STAGE_H)
win.show()
g, s = win.guest, win.settings
g.poll.stop()
g.blink.stop()
number = 0


def look(name: str, target: QWidget | None = None, picture: bool = True) -> None:
    """Paint what is on screen now and look at every text in it."""
    global screen_name, number
    screen_name = name
    for _ in range(3):
        # A widget thrown away goes with the next turn of the event loop.
        # There is no loop here, and it would stay on screen as a ghost.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        app.processEvents()
    shown = target or win
    painted.clear()
    grabbed = shown.grab()
    standard_widgets(shown)
    stands_out(grabbed, shown)
    if shown is win and g.preview.isVisible():
        # Whoever puts words on the live picture does not know what is in it.
        for wall in ("#FFFFFF", "#000000"):
            preview.MockPreview.wall = QColor(wall)
            stands_out(shown.grab(), shown, wall)
        preview.MockPreview.wall = None
    # Whatever is scrolled out of sight was not painted just now.
    for w in shown.findChildren(QAbstractButton):
        if w.isVisible() and not isinstance(w, QPushButton):
            w.grab()
    if PICTURES and picture:
        number += 1
        safe = "".join(c if c.isalnum() else "-" for c in name.lower())
        grabbed.save(str(PICTURES / f"{number:03d}-{safe}.png"))


def spoken_errors() -> list[str]:
    """Every refusal the booth can put into words, read from its source."""
    out = set()
    for path in (ROOT / "booth").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            found = []
            if isinstance(node, ast.Dict):
                found = [v for k, v in zip(node.keys, node.values)
                         if isinstance(k, ast.Constant) and k.value == "error"]
            elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "_toast":
                found = node.args[:1]
            for value in found:
                parts = value.values if isinstance(value, ast.JoinedStr) else [value]
                text = "".join(str(x.value) if isinstance(x, ast.Constant) else "123"
                               for x in parts)
                if text.strip() and " " in text:
                    out.add(text)
    return sorted(out, key=len, reverse=True)


# -- the typeface itself -------------------------------------------------------
print("  Schrift")
for weight, wanted in ((None, 400), (QFont.Weight.DemiBold, 600), (QFont.Weight.Bold, 700)):
    got = QFontInfo(theme.font(20, weight=weight))
    if (got.family(), int(got.weight())) != ("Inter 18pt", wanted):
        print(f"  FEHLER {got.family()} {got.weight()} statt Inter 18pt {wanted}")
        raise SystemExit(1)
print("  ok   Inter in drei Schnitten: normal, halbfett, fett")

# -- the start screen of the box -----------------------------------------------
start = splash.SplashScreen()
for note in ("startet …", "Kamera und Leuchte werden gestartet …",
             "Oberfläche wird aufgebaut …"):
    start.note = note
    look(f"start {note}", start, picture=note == "startet …")

# -- the guests ----------------------------------------------------------------
photos = []
for i, tone in enumerate(("#7E8C9A", "#9A8C7E", "#7E9A86", "#947E9A")):
    image = QImage(1500, 1000, QImage.Format.Format_RGB32)
    image.fill(QColor(tone))
    path = work / "captures" / f"photo-{i}.jpg"
    image.save(str(path))
    photos.append(path)


def view(state: str, **more) -> None:
    """Put the guest screen into one state, the way the session would."""
    now = {"state": state, "layout": None, "shot": 0, "shots": 0, "shot_paths": [],
           "result_path": None, "error": None, "deadline": time.monotonic() + 40,
           "shutter_at": None, **more}
    g.session.view = lambda: now
    g.session.tick = lambda: None
    g.buttons_key = ()
    g._tick()


view("idle")
if PICTURES:                 # the sheets on the tiles are drawn by a worker
    patience = time.monotonic() + 12
    while time.monotonic() < patience and any(t.sheet is None for t in g.format_btns[:6]):
        app.processEvents()
        time.sleep(0.2)
        view("idle")
look("gaeste start")
for tile in g.format_btns:
    tile.set_selected(True)
    look("gaeste vorlagen", tile, picture=False)
    tile.set_selected(False)
    look("gaeste vorlagen", tile, picture=False)
for percent in (0, 45, 100):
    g._show_light(percent / 100)
    look("gaeste licht", picture=False)

view("ready")
look("gaeste aufstellen")
view("countdown", shutter_at=time.monotonic() + 3)
g.count_timer.stop()
for n in range(15, 0, -1):
    g.count.set_text(str(n))
    look(f"countdown {n:02d}")
view("capturing")
g.flash.hide()
look("countdown 00")

four = next(lay["id"] for lay in g.session.available_layouts() if lay["shots"] == 4)
g.session.choose_layout(four)
view("await", shot=2, shots=4, shot_paths=photos[:1])
look("gaeste serie")
view("review", result_path=photos[0], shot_paths=photos[:1])
look("gaeste behalten")

for name, printer, upload, link in (
        ("fertig ohne drucker", False, "aus", None),
        ("fertig laedt hoch", False, "laeuft", None),
        ("fertig wartet auf netz", False, "wartet", None),
        ("fertig wartet auf platz", False, "voll", None),
        ("fertig mit drucker", True, "aus", "https://event.pics/w/abc")):
    g.status = {"printer_ok": printer}
    backend.upload_state = lambda _name, state=upload: {"state": state}
    g._link_for = lambda _path, link=link: link
    view("idle")
    view("done", result_path=photos[0], shot_paths=photos)
    look(f"gaeste {name}")
g._print_step("copies")
look("gaeste wie oft")
for note in ("Wird gedruckt …", "6 Bilder werden gedruckt …"):
    g.print_note = note
    g._print_step("sent")
    look(f"gaeste {note}")
view("choose")
look("gaeste auswahl")
for error in ("Aufnahme ließ sich nicht rechtzeitig speichern", CameraStalled.TEXT):
    view("failed", error=error)
    look(f"gaeste fehler {error[:12]}")

view("idle")
g.camera_banner.show()
g.camera_banner.raise_()
look("gaeste keine kamera")
g.camera_banner.hide()
gone = {"present": False}
for what, usb in {"fehlt": gone, "kommt": {**gone, "attached": True},
                  "fehlt zu frueh": {**gone, "pending": 5},
                  "voll": {"present": True, "full": True},
                  "nimmt nichts": {"present": True, "stuck": True}}.items():
    g.status = {"usb": usb}
    g._zeige_stick_hinweis()
    look(f"gaeste stick {what}")
g.status = {}
g._zeige_stick_hinweis()

long_print = ("Papier eingeklemmt. Klappe öffnen, Papier entfernen und die Taste am "
              "Drucker drücken, danach druckt er von selbst weiter.")
system = {"temperature_c": 78.4, "memory_used_percent": 100, "memory_used_mb": 904,
          "memory_total_mb": 904, "cpu_percent": 100, "cpu_mhz": 1000, "cpu_mhz_max": 1800,
          "disk_free_gb": 104.8, "disk_total_gb": 116.9, "uptime_s": 400000,
          "swap_used_mb": 1234}
good = {"camera_ok": True, "system": system,
        "usb": {"present": True, "attached": True, "free_gb": 104.8, "total_gb": 116.9},
        "printer": {"queue": "x", "attached": True,
                    "media": {"sheets": 105, "percent": 100, "media": "Postkarte"},
                    "jobs": []},
        "lamp": {"monitored": True, "connected": True, "since": time.time() - 36000},
        "network": {"up": True, "online": True, "kind": "WLAN", "ssid": "Gasthof Hirschen"},
        "eventpics": {"configured": True, "enabled": True, "queue": {},
                      "event_title": "Emma & Liam's Wedding"}}
bad = {**good, "light": {"drift": {"what": "dark"}},
       "usb": {"present": False, "attached": True},
       "printer": {"queue": "x", "message": long_print,
                   "media": {"sheets": 3, "percent": 3, "media": "Postkarte"},
                   "jobs": ["Auftrag 1, 3 Bilder", "Auftrag 2, 1 Bild"] * 6},
       "lamp": {"monitored": True, "connected": False, "since": time.time() - 4000},
       "network": {"up": True, "online": False, "kind": "WLAN"},
       "eventpics": {"configured": False}}
others = [*({**good, "light": {"drift": {"what": what}}} for what in ("bright", "yellow", "blue", "blurred")),
          *({**good, "usb": {**good["usb"], **usb}}
            for usb in ({"pending": 128}, {"full": True, "free_gb": 0.05}, {"stuck": True})),
          {**good, "eventpics": {"configured": True, "enabled": True, "full": True,
                                 "queue": {"pending": 1234}}},
          {**good, "usb": {}, "network": {}, "printer": {}, "eventpics": {"configured": True}},
          {**good, "printer": {"queue": "x", "stopped": True}, "camera_ok": False},
          {**good, "printer": {"queue": "x", "attached": False}},
          {**good, "printer": {"queue": "x", "attached": True, "busy": True}}, {}]
for i, status in enumerate([good, bad, *others]):
    g.status = status
    g._on_lamp()
    look(f"zustand {i + 1}", picture=i < 2 or 6 <= i <= 8)
g.status_overlay.close_overlay()
g._show_tile_note("Drucker", "Fehler", long_print)
look("zustand hinweis")
g.note_overlay.close_overlay()
g._on_light_value()
g.light_card.big.set_text("100 %")
look("licht")
g.light_overlay.close_overlay()

backend.link_for = lambda _name: "https://event.pics/w/abc"
for i, printer in enumerate(({"queue": "x", "attached": False}, {}, None)):
    g.status = {"printer_ok": printer is None, "printer": printer or {}}
    g._view_picture(photos[0])
    look(f"bild gross {i + 1}")
g.picture_overlay.close_overlay()
g.status = {}
layouts, names = g._format_data
for i, lay in enumerate(layouts):
    g._zoom_format(lay["id"])
    look(f"vorlage gross {names[lay['id']]}", picture=i in (0, 10))
g.format_zoom.close_overlay()
for i, text in enumerate(spoken_errors()):
    g._toast(text)
    look(f"meldung {i + 1}", picture=i == 0)
# A host may pick a pale text for a pale page. The messages do not go along.
theme.apply({"background": "#FFFFFF", "text": "#FFFFFF"})
look("meldung bei eigenen farben", target=g.toast)
theme.apply(backend.config)
g.toast.hide()

# -- the welcome of a new booth ------------------------------------------------
def through_the_networks(screen, name: str) -> None:
    """Everything the list of networks can say, on the page it stands on."""
    nets = [{"ssid": n, "signal": 100 - i * 9, "secure": i != 2, "saved": i < 2,
             "active": i == 0}
            for i, n in enumerate(("Gasthof Hirschen", "FRITZ!Box 7590 AX Gäste", "Freifunk"))]
    for i, (state, more) in enumerate((
            ({"available": True, "connected": True, "ssid": "Gasthof Hirschen",
              "ip": "192.168.178.123", "signal": 100, "gateway": "192.168.178.1"}, {}),
            ({"available": True, "failure": {"ssid": "Gasthof Hirschen", "text":
              "Für dieses Netz ist kein Passwort hinterlegt. Einmal von Hand verbinden, "
              "dann merkt die Box es sich."}}, {}),
            ({"available": True}, {"cable": True}),
            ({"available": False}, {"error": "Passwort zu kurz (mindestens 8 Zeichen)"}))):
        screen.wifi.known = {"status": state, "networks": nets, **more}
        screen.wifi.refresh()
        look(f"{name} {i + 1}", picture=i < 2)


def raised(error: str) -> list[str]:
    """Every sentence this error is raised with, read from the source."""
    return ["".join(ast.literal_eval(node.args[0]))
            for path in (ROOT / "booth").rglob("*.py")
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == error]


win.open_welcome()
w = win.welcome
# Nothing is really looked for, and the answers come from here.
w._work = lambda *_: None
# The first picture stands in the installation guide: a new booth, where
# nothing is done yet.
w.done.clear()
w.go("hello")
look("willkommen")
w._next()
through_the_networks(w, "willkommen wlan")
w._network_known({"cable": True})
look("willkommen wlan fertig")
w._next()
look("willkommen pin")
for i, typed in enumerate(("1234", "2468", "8642")):
    w.pad.entered = typed
    w.pad._submit()
    look(f"willkommen pin {i + 1}")
w.done.add("pin")
w.go("pin")
look("willkommen pin steht")
w._next()
look("willkommen eventpics")
w._save({"values": {"eventpics.api_key": "x" * 40}})
w._key_there()
events = [{"linkId": f"e{i}", "title": name, "albums": []} for i, name in enumerate(
    ("Emma & Liam's Wedding", "Sommerfest der Freiwilligen Feuerwehr Oberndorf 2027"))]
for i, result in enumerate((
        {"ok": False, "error": "Keine Verbindung zu event.pics. Ist die Box im Netz?"},
        {"ok": True, "events": []}, {"ok": True, "events": events})):
    w._events_loaded(result)
    look(f"willkommen events {i + 1}")
w.chooser._pick("e1")
look("willkommen eventpics fertig")
w._next()
look("willkommen leuchte")
for kind in welcome.LAMPS:
    w._lamp_chosen(kind)
    look(f"willkommen leuchte {kind}")
    if kind == "godox":
        w._pair()
        w._lamp_says("Gefunden, die Leuchte wird übernommen …")
        look("willkommen leuchte wird verbunden")
        for text in raised("PairingError"):
            w.busy = True
            w._lamp_done({"ok": False, "error": text})
            look(f"willkommen leuchte {text[:20]}", picture=False)
        w.busy = True
        w._lamp_done({"ok": True})
        look("willkommen leuchte verbunden")
    w._back()
w._next()
look("willkommen einmessen")
w.done.add("calibrate")
w.go("calibrate")
look("willkommen eingemessen")
g.camera_lost = lambda: True
w.go("calibrate")
look("willkommen ohne kamera")
w._next()
w._state_known({})
look("willkommen fertig, alles fehlt")
del g.camera_lost
for i, network in enumerate(({"up": True, "kind": "WLAN", "ssid": "Gasthof Hirschen"},
                             {"up": True, "kind": "LAN"})):
    w._state_known({"network": network, "usb": {"present": True},
                    "printer": {"ready": True, "queue": "Canon_SELPHY_CP1500"}})
    look(f"willkommen fertig {i + 1}", picture=not i)
for i, usb in enumerate(({}, {"present": True, "full": True}, {"present": True, "stuck": True})):
    w._state_known({"usb": usb})
    look(f"willkommen stick {i + 1}", picture=not i)
for unsaved in (0, 1, 12):
    power.ask(w.confirm, lambda: None, unsaved)
    look(f"willkommen ausschalten {unsaved}", picture=unsaved != 1)
    w.confirm._close(None)
w._next()

# -- PIN and settings ----------------------------------------------------------
win.open_pin()
win.pin.entered = "12"
for i, text in enumerate(("", "Gesperrt, noch 300 Sekunden", "Falsche PIN, noch 4 Versuche",
                          "Zu viele Versuche, 300 Sekunden gesperrt")):
    win.pin.error = text
    look(f"pin {i + 1}", picture=i in (0, 3))
win.pin.close_screen()

s.open()
look("einstellungen")
for text in ("Gespeichert", "Eine Vorlage muss den Gästen bleiben",
             "Leuchte nicht umgestellt: Bluetooth-Adresse fehlt"):
    s.header.flash(text, bad=True)
    look(f"einstellungen {text}", picture=False)
s._power_ask()
look("ausschalten")
s.confirm._close(None)

s.go("picture")
s.preview_timer.stop()
if PICTURES:
    s._compose_preview()
    patience = time.monotonic() + 6
    while time.monotonic() < patience and s.preview_image.sheet is None:
        app.processEvents()
        time.sleep(0.1)
look("bild vorlagen")
for count in (1, 3, 4):
    s._pick_count(count)
    for lay in s._layouts_with(count):
        s._pick_arrangement(lay["id"])
        look(f"bild {lay['name']}", picture=count == 1)
for entry in s.entries:                  # the head over the sheet, with every name
    s.shown_key = s._entry_key(entry)
    s._show_choice()
    look("bild kopfzeile", picture=False)
s.shown_key = ("botanical-sides", "single_caption")
s._show_choice()
look("bild nicht freigegeben")
s._pick_tab(s.TAB_ORDER)
look("bild reihenfolge")
s._pick_tab(s.TAB_TEXT)
look("bild text nicht freigegeben")
for control in s.tab_stack.currentWidget().findChildren(controls.ChoiceControl):
    control.click()
    look(f"auswahl {control.title}")
    s.chooser._pick(None)
for control in s.tab_stack.currentWidget().findChildren(controls.FontControl):
    control.click()
    look("auswahl schrift")
    s.font_chooser._pick(None)
for control in s.tab_stack.currentWidget().findChildren(controls.MoreColoursDot):
    control.click()
    look("auswahl farbe")
    s.colour_picker._pick(None)
released = [s._entry_key(e) for e in s.entries]
for key in released:                     # the note under the switch, with every name
    s._show_template(key)
    look("bild text", picture=key == released[0])
    s._pick_scope("one")
    s._caption_changed("title", "Maximiliane & Christopher")
    look("bild text eigener", picture=key == released[-2])
    s._pick_scope("all")
    look("bild text alle", picture=key == released[-2])
s._pick_tab(s.TAB_PRINT)
s._printer_done({"ok": False, "text": long_print})
look("bild druck")

# Every lamp there is, and every state the measuring can be in.
lamp = backend.light
type(lamp).tunable = True                # like the lamp of the first booth
record = {"at": time.time() - 9e5, "light": backend._photo_light(), "exposure_bias_ev": -0.25,
          "exposure_time_us": 33000, "analogue_gain": 7.75, "colour_gain_red": 2.35,
          "colour_gain_blue": 2.15, "lens_position": 1.083, "sharp": True}
camera_cfg = backend.config.section("camera")
for i, (found, lux, light) in enumerate((
        (None, None, "Leuchte nicht erreichbar: Bluetooth-Adresse fehlt"), (None, 123.4, ""),
        (record, 123.4, ""), ({**record, "light": {"kind": "other"}}, 123.4, ""),
        ({**record, "lens_position": None, "sharp": False}, 123.4, ""),
        ({**record, "lamp": False}, 123.4, ""))):
    camera_cfg["measured"], camera_cfg["controls"]["calibrated_lux"] = found, lux
    lamp.note = light
    s.go("capture")
    look(f"kamera {i + 1}")
for value in (-2, -1.75, 0, 1):
    s.controls["camera.exposure_bias_ev"].set_value(value)
    look("kamera helligkeit", picture=False)
s._use_light("capture")
look("kamera licht beim foto")
s.camera_tabs.buttons[1].click()
look("kamera feineinstellung")
for path, spec in all_fields().items():
    level = s.controls.get(path)
    if isinstance(level, controls.LevelControl):
        for value in (level.minimum, level.minimum + level.step, level.maximum):
            level.set_value(value)
            look("kamera regler", picture=False)
type(lamp).tunable = False
type(lamp).dimmable = False
s.go("capture")
look("kamera leuchte ohne regelung")
type(lamp).dimmable = True
s.go("capture")
s.camera_tabs.buttons[1].click()
for control in s.findChildren(controls.ChoiceControl):
    if control.isVisible():
        control.click()
        look(f"auswahl {control.title}")
        s.chooser._pick(None)

backend.config.section("eventpics")["enabled"] = True
s.go("eventpics")
long_title = "Hochzeit von Maximiliane und Christopher im Schlosshotel"
events = [{"linkId": f"e{i}", "title": t, "albums": [{"id": "a", "title": "Fotobox"}]}
          for i, t in enumerate(("Emma & Liam's Wedding", long_title, "Sommerfest 2026"))]
key = {"ok": True, "configured": True, "qr_possible": True, "api_key_masked": "epk_" + "*" * 28}
backend.config.section("eventpics")["link_id"] = "e1"
for i, (what, answer) in enumerate((
        ("status", key), ("events", {"ok": True, "events": events}),
        ("events", {"ok": True, "events": []}),
        ("events", {"ok": True, "events": events[2:]}),
        ("events", {"ok": False, "error": "event.pics antwortet nicht, bitte später noch "
                                          "einmal versuchen"}),
        ("status", {"ok": True, "configured": False, "qr_possible": False}))):
    s._eventpics_result(what, answer)
    look(f"galerie konto {i + 1}")
some = {"done": 1234, "pending": 12, "failed": 0, "last_done_at": time.time() - 9e5,
        "last_error": None, "online": True, "configured": True}
for i, more in enumerate(({"pending": 0}, {}, {"online": False}, {"configured": False},
                          {"done": 0, "pending": 0, "last_done_at": None},
                          {"done": 0, "pending": 1}, {"done": 1, "pending": 0},
                          {"waiting_for": "event.pics antwortet nicht, bitte später noch "
                                          "einmal versuchen (HTTP 503)"},
                          {"pending": 0, "elsewhere": 1}, {"pending": 0, "elsewhere": 1234},
                          {"pending": 0, "failed": 1}, {"pending": 0, "failed": 123, "last_error":
                           "event.pics hat das Bild abgelehnt: Die Datei ist größer als "
                           "erlaubt, höchstens 25 MB"})):
    s._uploads_counted({**some, **more})
    look(f"galerie stand {i + 1}")
s._uploads_counted({**some, "full": True, "waiting_for": StorageFull.TEXT})
s._eventpics_result("events", {"ok": True, "events": events})
for free, full in ((3.2 * 1024 ** 3, False), (199.9 * 1024 ** 3, False),
                   (312 * 1024 ** 2, False), (1200000, True)):
    backend.eventpics.free, backend.eventpics.full = {"e1": int(free)}, {"e1"} if full else set()
    s._show_room()
    look(f"galerie speicher {free / 1024 ** 2:.0f}")
backend.eventpics.free, backend.eventpics.full = {}, set()
s._show_room()
s.event_ctl.click()
look("auswahl event")
s.chooser._pick(None)

s.go("wlan")
through_the_networks(s, "wlan")

s.go("flow")
look("ablauf")
s.go("colours")
look("farben")
for role in theme.ROLES:
    s._pick_role(role)
    look(f"farbe waehlen {role}", picture=role == "background")
    s.colour_picker._pick(None)
for level, text in (("", "Fotobox gestartet"), ("good", "Leuchte verbunden"),
                    ("warn", "Upload verschoben: keine Verbindung zu event.pics, nächster "
                             "Versuch in 60 Sekunden. " * 3),
                    ("error", "Neustart der Fotobox: 2 Aufnahmen in Folge fehlgeschlagen")):
    backend.events.add(text, level)
s.go("log")
look("meldungen")
for level in s.log_page.filter.buttons:
    s.log_page._filter(level)
    look(f"meldungen {level or 'alle'}", picture=level == "error")
s.go("advanced")
look("erweitert")

s.go("")
for path, spec in all_fields().items():
    kind = spec.get("widget") or spec["type"]
    if kind in ("text", "secret"):
        s.keyboard.ask_text(spec["label"], "", lambda _t: None,
                            hint=spec.get("help", "") if kind == "secret" else "",
                            secret=kind == "secret")
        look(f"tastatur {spec['label']}", picture=False)
    elif kind in ("number", "percent"):
        s.keyboard.ask_number(spec["label"], spec["max"], lambda _t: None,
                              hint=f"Von {spec['min']:g} bis {spec['max']:g}")
        look(f"zahlen {spec['label']}", picture=path == "booth.countdown_s")
s.keyboard.ask_text("Passwort für FRITZ!Box 7590 AX Gäste", "Feier am See 2026", lambda _t: None,
                    hint="Mindestens 8 Zeichen", secret=True)
for mode in ("lower", "upper", "symbol"):
    s.keyboard.mode = mode
    s.keyboard._layout()
    look(f"tastatur {mode}")
s.keyboard._finish(False)
s.keyboard.ask_text("Titel", "Runder Geburtstag von\nMaximiliane\nund\nChristopher\n2026",
                    lambda _t: None, lines=5)
look("tastatur mehrere zeilen")
s.keyboard._finish(False)

s.go("capture")
s._value_changed("gpio.light_capture_duty", 0.31)
s._back()
look("frage nach dem licht")
s.confirm._close(None)

for purpose in ("eventpics", "wifi"):
    s.scan.open(purpose)
    look(f"code scannen {purpose}")
s.scan._result({"ok": False, "gefunden": True, "error":
                "Das ist kein WLAN-Code. Am Telefon steht er in den WLAN-Einstellungen "
                "unter Teilen."})
look("code scannen falsch")
s.scan.open("eventpics")
s.scan._timed_out()
look("code scannen nichts gefunden")
s.scan.close_screen()

s.go("capture")                          # the page this screen opens from
for mode in ("photo", "calibrate"):
    s.shot.open(mode)
    look(f"aufnahme {mode}")
s.shot.count.setText("3")
s.shot._show_only(s.shot.count)
look("aufnahme zaehlt")
s.shot._say(s.shot.busy, "Wird eingemessen, bitte still stehen bleiben …")
s.shot.clock.setText("12 s")
s.shot._show_only(s.shot.busy, s.shot.clock)
look("aufnahme misst")
measured = {"exposure": {"lux": 123.4, "exposure_time_us": 33000, "analogue_gain": 12.75},
            "white_balance": {"colour_gain_red": 2.35, "colour_gain_blue": 2.15},
            "focus": {"ok": True, "lens_position": 1.083},
            "light": {"before": 1.0, "after": 0.35}}
missed = [{**measured, "focus": {"ok": False, "note": note}}
          for note in PiCamera.FOCUS_NOTES.values()]
missed.append({**missed[0], "lamp": {"note": "Die Leuchte war nicht verbunden, gemessen wurde "
               "ohne sie. Sobald sie an ist, bitte noch einmal einmessen."}})
for i, result in enumerate((measured, *missed,
        {"ok": False, "error": "Einmessen nach 120 Sekunden abgebrochen. Letzter Schritt: "
                               "helligkeit. Die Box bitte neu starten und erneut einmessen."})):
    s.shot.running = True
    s.shot._done(result)
    look(f"aufnahme ergebnis {i + 1}")
s.shot.close_screen()
power.goodbye(s)
look("auf wiedersehen")

# -- the verdict ---------------------------------------------------------------
if shortened:
    print("\n  Mit Auslassungspunkten gekürzt:")
    for text, out in shortened.items():
        print(f"       {out}   ({text[:70]!r})".replace("\\n", " / "))
print(f"\n  {len(checked)} Texte angesehen")
if faults:
    print(f"  FEHLER, {len(faults)} passen nicht:")
    for text, why in faults.items():
        print(f"    {text[:110]}\n         {why}")
print("  ok   jeder Text passt" if not faults else "", flush=True)
# The workers of the booth never end by themselves, and one that is still drawing
# would complain here that its folder is gone.
logging.disable(logging.CRITICAL)
threading.excepthook = lambda _args: None
shutil.rmtree(work, ignore_errors=True)
os._exit(1 if faults else 0)
