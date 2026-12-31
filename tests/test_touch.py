"""What a finger does on the box: tapping, pushing, sliding, and what is kept.

Works the real screens the way a hand would, on a booth without camera,
printer or config.json, and leaves the booth's own journal, log and settings
alone. Run it after changing the start screen or a page of the settings:

    python3 tests/test_touch.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import CancelledError, Future
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QCoreApplication, QEvent, QMargins, QObject, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

app = QApplication([])

import booth.backend as backend_module
import booth.captions as captions
import booth.session as session_module
from booth.eventpics import StorageFull
from booth.hardware.camera import PiCamera
from booth.hardware.light import NoLight
from booth.later import later, wait_for_writes
from booth.ui import guest, networks, pictures, scan, settings, theme, window

theme.load_fonts()

FIR, SAND, DISCO = (("christmas-fir", "grid4"), ("sand", "grid3_text"),
                    ("theme-disco", "single_caption"))
CREAM, TELEVISION = ("creme", "grid4"), ("scene", "tv-retro")

work = Path(tempfile.mkdtemp(prefix="touch-"))
cfg = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
cfg["app"].update(mock=True, first_start=False, capture_dir=str(work / "captures"))
cfg["light"]["kind"] = "pwm"            # a new booth has none, and no buttons for it
(work / "stick").mkdir()
cfg["usb"]["search_paths"] = [str(work / "stick")]
cfg["booth"].update(
    event_title="Emma & Liam", event_subtitle="", printing_enabled=False,
    guest_choices=[{"design": d, "layout": lay} for d, lay in (FIR, SAND, DISCO, CREAM)]
    + [{"scene": TELEVISION[1]}])
(work / "captures").mkdir()
if (ROOT / "captures" / "layouts").is_dir():
    shutil.copytree(ROOT / "captures" / "layouts", work / "captures" / "layouts")
stored = work / "config.json"
stored.write_text(json.dumps(cfg), encoding="utf-8")

# Its own journal and its own log, and nothing that asks real hardware or the
# network in the background.
journal, event_log = backend_module.Journal, backend_module.EventLog
backend_module.Journal = lambda _path: journal(work / "booth.db")
backend_module.EventLog = lambda _path: event_log(work / "events.log")
backend_module.printer_setup.autoselect = lambda current="": {
    "printer": current, "changed": False, "found": [], "note": ""}
guest.GuestScreen._status_loop = lambda self: None
# The scanner looks when the test says so, not on its own clock.
scan.ScanScreen._try_once_for_real = scan.ScanScreen._try_once
scan.ScanScreen._try_once = lambda self: None
networks.WifiPanel._work = lambda self, *_: None
for quiet in ("_printer_task", "_eventpics_task"):
    setattr(settings.SettingsScreen, quiet, lambda self, *_: None)

# The Mac has no program that makes QR codes. This one always makes the same.
(work / "bin").mkdir()
qrencode = work / "bin" / "qrencode"
qrencode.write_text("""#!/bin/sh
echo '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2 2"><path d="M0 0h1v1H0z"/></svg>'
""", encoding="utf-8")
qrencode.chmod(0o755)
os.environ["PATH"] = f"{work / 'bin'}:{os.environ['PATH']}"

backend = backend_module.build_backend(stored)
win = window.MainWindow(backend)
win.resize(theme.STAGE_W, theme.STAGE_H)
win.show()
g, s = win.guest, win.settings
session = backend.session

# While a photograph is being written, whoever looks at the memory card waits for
# it, for a second or two. So that is nothing for the thread that moves the
# screen, whatever is pressed. Everything the screens do here is watched for it.
looked: Counter = Counter()


def witness(what: str, path) -> None:
    if threading.current_thread() is not threading.main_thread() \
            or not str(path).startswith(str(work)):
        return
    calls = [f"{Path(f.filename).relative_to(ROOT)}:{f.lineno} {f.name}"
             for f in traceback.extract_stack() if f.filename.startswith(str(ROOT / "booth"))]
    if any(each.startswith("booth/ui/") for each in calls):
        looked[f"{what} {Path(str(path)).name}: {' > '.join(calls[-3:])}"] += 1


def noted(what: str, real):
    def ask(first="", *args, **more):
        witness(what, first)
        return real(first, *args, **more) if first != "" else real(*args, **more)
    return ask


def heard(event: str, args: tuple) -> None:
    if event in ("open", "os.listdir", "os.scandir", "os.remove", "os.rename"):
        witness(event, args[0])
    elif event == "subprocess.Popen":
        # A program comes off the card as well, wherever it lies.
        witness(event, work / str(args[0]))


sys.addaudithook(heard)
Path.stat = noted("stat", Path.stat)
for way_in in ("_open", "_look"):
    setattr(backend.journal, way_in, lambda real=getattr(backend.journal, way_in): (
        witness("sqlite", backend.journal.path), real())[1])


def reads(kind: type) -> type:
    """The same class of Qt, but it tells when it is given a file."""
    return type(kind.__name__, (kind,), {"__init__": lambda self, *args: (
        witness(kind.__name__, args[0] if args else ""), kind.__init__(self, *args))[1]})


for module in (guest, settings, pictures):
    for kind in (QImage, QPixmap):
        if hasattr(module, kind.__name__):
            setattr(module, kind.__name__, reads(kind))

checks = 0


def finish(code: int) -> None:
    """Leave without waiting for any thread, and leave nothing behind.

    On the box the work directory lies in memory, and there it is missed.
    """
    sys.stdout.flush()
    shutil.rmtree(work, ignore_errors=True)
    os._exit(code)


def check(true: bool, what: str) -> None:
    global checks
    checks += 1
    print(("  ok   " if true else "  FEHLER ") + what)
    if not true:
        finish(1)


#: The time by the finger's watch. It runs with the waits the test asks for
#: and not with the time the box takes, so a slow box is tapped just as fast.
watch = 1000.0


def turn(seconds: float = 0.0) -> None:
    """Let the event loop run, as it would on the box."""
    global watch
    watch += seconds
    end = time.monotonic() + seconds
    while True:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        app.processEvents()
        if time.monotonic() >= end:
            return
        time.sleep(0.01)


# The finger. A touch reaches the widgets as a mouse, so that is what is sent.
# QtTest could do it too, but the booth does not have that part of Qt.
def _finger(kind, widget, at: QPointF, held: bool) -> None:
    left, nothing = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    button = nothing if kind == QEvent.Type.MouseMove else left
    event = QMouseEvent(kind, at, widget.mapToGlobal(at), button, left if held else nothing,
                        Qt.KeyboardModifier.NoModifier)
    event.setTimestamp(round(watch * 1000))
    app.sendEvent(widget, event)


def press(widget, at: QPointF) -> None:
    _finger(QEvent.Type.MouseButtonPress, widget, at, True)


def move(widget, at: QPointF) -> None:
    _finger(QEvent.Type.MouseMove, widget, at, True)


def release(widget, at: QPointF) -> None:
    _finger(QEvent.Type.MouseButtonRelease, widget, at, False)


def click(widget, at: QPointF | None = None) -> None:
    at = QPointF(widget.rect().center()) if at is None else at
    press(widget, at)
    release(widget, at)


def until(done, seconds: float = 8.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        turn()
        if done():
            return True
        time.sleep(0.02)
    return False


def on_disk() -> dict:
    wait_for_writes()
    return json.loads(stored.read_text(encoding="utf-8"))


# -- the start screen: one tap chooses, two show it large ------------------------------
turn(0.4)
g._sync_formats()
turn(0.1)
tiles = [t for t in g.format_btns if not t.isHidden()]


def round_corners(moment: str) -> None:
    """The live picture has round corners, and nothing but the picture has them.

    Looks at what is on the screen: both have been wrong while every widget
    said that all was well.
    """
    x, y, width, _height = guest.PREVIEW
    tile = next(t for t in g.format_btns if not t.isHidden())
    on_it = QRect(tile.mapTo(win, QPoint(16, 16)), tile.size().shrunkBy(QMargins(16, 16, 16, 16)))
    shown = win.grab().toImage()
    g.preview_corners.hide()
    without = win.grab().toImage()
    g.preview_corners.show()
    corner = (x + width - 3, y + 3)
    check(shown.pixelColor(*corner).rgb() == theme.INK.rgb() != without.pixelColor(*corner).rgb(),
          f"{moment} hat das Livebild runde Ecken")
    check(shown.copy(on_it) == without.copy(on_it), f"{moment} liegt keine davon über einer Vorlage")


round_corners("nach dem Einschalten")


def tap(tile, dx: int = 0, dy: int = 0) -> None:
    click(tile, QPointF(100 + dx, 60 + dy))
    turn()


tap(tiles[1])
check(session.chosen_layout == tiles[1].layout_id and g.format_zoom.isHidden(),
      "einmal tippen wählt die Vorlage und macht sie nicht groß")
turn(0.6)
choose = session.choose_layout


def slowly(layout_id):
    """Choosing on a box that has its hands full at that moment."""
    time.sleep(0.6)
    return choose(layout_id)


session.choose_layout = slowly
tap(tiles[2])
turn(0.12)
tap(tiles[2], 14, 9)
session.choose_layout = choose
check(not g.format_zoom.isHidden(),
      "zweimal tippen macht sie groß, auch etwas daneben und wenn die Box gerade langsam ist")
check(session.chosen_layout == tiles[2].layout_id, "und gewählt ist sie auch")
g.format_zoom.close_overlay()
turn(0.6)
tap(tiles[0])
turn(0.1)
tap(tiles[3])
check(g.format_zoom.isHidden() and session.chosen_layout == tiles[3].layout_id,
      "schnell hintereinander auf zwei Vorlagen wählt nur die zweite")
turn(0.6)
tap(tiles[3])
check(g.format_zoom.isHidden(), "zweimal langsam tippen macht nichts groß")

# -- the memory card is slow, the screen is not ----------------------------------------
class Paints(QObject):
    """Counts how often a widget is painted."""

    count = 0

    def eventFilter(self, _widget, event) -> bool:  # noqa: N802
        self.count += event.type() == QEvent.Type.Paint
        return False


check(until(lambda: all(t.layout_id in g._tiles for t in tiles)), "jede Kachel hat ihr Blatt")
# Unlike the one of the box, the stand-in for the live image is painted by Qt,
# and takes the tiles above it along.
g.preview.hide()
turn(0.3)
paints = Paints()
for tile in tiles:
    tile.installEventFilter(paints)
turn(0.5)
check(paints.count == 0, "Kacheln werden nur neu gemalt, wenn sich etwas ändert")
tap(tiles[1])
turn(0.1)
check(paints.count > 0, "und dann auch wirklich")
for tile in tiles:
    tile.removeEventFilter(paints)
g.preview.show()


def longest_pause(done, seconds: float = 8.0) -> float:
    """How long the interface was away at the worst, until `done`."""
    worst, last, end = 0.0, time.monotonic(), time.monotonic() + seconds
    while not done():
        app.processEvents()
        now = time.monotonic()
        worst, last = max(worst, now - last), now
        if now > end:
            return seconds
        time.sleep(0.005)
    return worst


photos = work / "photos"
photos.mkdir()
for i, shape in enumerate(((3000, 2000), (3000, 2000), (1000, 1500))):
    picture = QImage(*shape, QImage.Format.Format_RGB32)
    picture.fill(QColor("#C02020"))
    # A frame of another colour shows whether anything was cut off or squeezed.
    painter = QPainter(picture)
    painter.fillRect(shape[0] // 10, shape[1] // 10, shape[0] * 8 // 10, shape[1] * 8 // 10,
                     QColor("#2040C0"))
    painter.end()
    picture.save(str(photos / f"photo-{i}.jpg"))

read = pictures._decode


def slow_card(*key):
    time.sleep(0.4)
    return read(*key)


pictures._decode = slow_card
g._show_gallery([photos / "photo-0.jpg", photos / "photo-1.jpg", photos / "photo-2.jpg"])
shown = lambda: sum(1 for key in pictures._cache if key[0].startswith(str(photos)))  # noqa: E731
worst = longest_pause(lambda: shown() == 3)
check(shown() == 3 and worst < 0.2,
      f"drei Fotos von einer langsamen Karte, längste Pause {worst * 1000:.0f} ms")

card = g.picture_card
g._view_picture(photos / "photo-0.jpg")
turn()
first = card.picture.grab().toImage()
check(first.pixelColor(first.width() // 2, first.height() // 2) == QColor("#2040C0")
      or first.pixelColor(first.width() // 2, first.height() // 2).blue() > 150,
      "ein Foto steht sofort groß da, erst aus der kleinen Fassung")
until(lambda: shown() == 4)
turn(0.05)
large = card.picture.grab().toImage()
edge = [large.pixelColor(large.width() * x // 100, large.height() * y // 100)
        for x, y in ((3, 50), (97, 50), (50, 3), (50, 97))]
check(all(c.red() > 150 and c.blue() < 90 for c in edge),
      "und dann scharf, mit allen vier Rändern")
g.picture_overlay.close_overlay()
pictures._decode = read

later(lambda: time.sleep(0.5))              # the card is busy with a photograph
began = time.monotonic()
backend.events.add("Zuerst")
backend.set_idle_light(0.31)
backend.events.add("Danach")
gone = time.monotonic() - began
check(gone < 0.1, f"Speichern hält niemanden auf ({gone * 1000:.0f} ms)")
check(on_disk()["gpio"]["light_idle_duty"] == 0.31, "und gespeichert ist es trotzdem")
lines = [line.split("\t")[2] for line
         in backend.events.path.read_text(encoding="utf-8").splitlines()]
check(lines[-3] == "Zuerst" and "31 %" in lines[-2] and lines[-1] == "Danach",
      "die Meldungen stehen in ihrer Reihenfolge da")

sheet = backend.sheet_base(tiles[0].layout_id, draw=False)
whole = sheet.stat().st_size
sheet.write_bytes(sheet.read_bytes()[:whole // 2])      # unplugged while it was written
del g._tiles[tiles[0].layout_id]
check(until(lambda: tiles[0].layout_id in g._tiles and sheet.stat().st_size == whole),
      "ein halbes Blatt nach einem Stromausfall wird neu gezeichnet")

asked = []
sync, g._sync_formats = g._sync_formats, lambda: asked.append(1)
s.open()
backend.guests_allowed.clear()
turn(0.3)
check(not asked, "hinter den Einstellungen ruht die Startseite")
win.back_to_guests()
turn(0.15)
check(asked, "und danach ist sie wieder da")
g._sync_formats = sync

# -- the order of the guests' row ------------------------------------------------------
session.choose_layout(next(c.id for c in session.available_choices() if c.design == "sand"))
s.open()
s.go("picture")
turn(0.1)

# -- releasing a template --------------------------------------------------------------
s._pick_count(4)
turn()
black = next(t for t in s.choice_tiles if t.key == ("schwarz", "grid4"))
click(black)
turn(0.15)
click(black)
turn()
check(black.released and len(s.entries) == 6,
      "zweimal schnell getippt gibt eine Vorlage frei und nimmt sie nicht wieder weg")
turn(0.6)
click(black)
turn()
check(not black.released and len(s.entries) == 5, "später noch einmal getippt nimmt sie weg")
s._pick_tab(s.TAB_ORDER)
turn(0.1)
order = s.order_grid


def push(source: int, target: int) -> None:
    """Hold a tile, push it to another place, let go."""
    start = order.tile_rect(order.order[source]).center()
    end = order.tile_rect(order.order[target]).center()
    press(order, start)
    for i in range(1, 9):
        move(order, start + (end - start) * (i / 8))
        turn()
    release(order, end)
    turn(0.3)


def row() -> list:
    return [s._entry_key(c.to_dict()) for c in session.available_choices()]


check(order.order == [FIR, SAND, DISCO, CREAM, TELEVISION],
      "der Reiter zeigt die Vorlagen in der Reihenfolge der Gäste")
push(4, 0)
check(row() == [TELEVISION, FIR, SAND, DISCO, CREAM],
      "die letzte nach vorn gezogen steht vorn, die anderen rücken nach")
push(0, 2)
check(row() == [FIR, SAND, TELEVISION, DISCO, CREAM], "und genauso geht es nach hinten")
check([e.get("design") or "scene" for e in on_disk()["booth"]["guest_choices"]]
      == ["christmas-fir", "sand", "scene", "theme-disco", "creme"],
      "die Reihenfolge steht in der Datei")
before = row()
click(order, order.tile_rect(DISCO).center())
turn()
check(s.shown_key == DISCO and row() == before,
      "antippen zeigt die Vorlage links und verschiebt nichts")

# -- the text: for all of them, or for one ---------------------------------------------
s._pick_tab(s.TAB_TEXT)
turn(0.1)


def words() -> dict:
    """What stands on every released template."""
    return {s._entry_key(c.to_dict()): c.words(session.settings).title
            for c in session.available_choices() if not c.is_scene}


click(s.scope_ctl.buttons["one"])
s.title_ctl.changed.emit("Lisa wird 30")
turn()
check(words() == {FIR: "Emma & Liam", SAND: "Emma & Liam", CREAM: "Emma & Liam",
                  DISCO: "Lisa wird 30"},
      "„Nur diese Vorlage“ ändert den Text nur auf der gezeigten")
s.font_ctl.changed.emit("script")
s._show_template(SAND)
turn()
check(s.title_ctl.value == "Emma & Liam" and s.scope_back.isHidden(),
      "eine andere Vorlage zeigt wieder den gemeinsamen Text")
s.title_ctl.changed.emit("Sommerfest")
turn()
chosen = session.choice_for(session.chosen_layout)
check(chosen is not None and chosen.design == "sand",
      "die auf der Startseite gewählte Vorlage bleibt gewählt, auch mit neuem Text")
s._show_template(DISCO)
turn()
check(not s.scope_back.isHidden(), "eine mit eigenem Text bietet den Weg zurück an")
click(s.scope_back)
turn()
check(words()[DISCO] == "Emma & Liam" and words()[SAND] == "Sommerfest",
      "„Wieder wie alle anderen“ nimmt nur der einen den eigenen Text")
click(s.scope_ctl.buttons["all"])
s.title_ctl.changed.emit("Emma & Liam's Wedding")
turn()
check(set(words().values()) == {"Emma & Liam's Wedding"},
      "„Alle Vorlagen“ ändert wirklich alle, auch die mit eigenem Text")
s._show_template(TELEVISION)
turn()
check(s.scope_ctl.buttons["one"].isEnabled(), "auch ein Motiv trägt den Text, und auch einen eigenen")


def look(key) -> object:
    """How the text on one template looks and where it stands."""
    return next(c for c in session.available_choices()
                if s._entry_key(c.to_dict()) == key).style(session.settings)


# A scene has a look of its own, and "alle" has to reach it all the same.
s.font_ctl.changed.emit("times")
turn()
check(look(TELEVISION).font == "times" and look(FIR).font == "times",
      "die Schrift für alle gilt auch auf dem Fernseher")
check(s.scope_back.text() == "Zurück zum Original" and not s.scope_back.isHidden(),
      "und der Fernseher bietet den Weg zu seiner eigenen an")
size_before = look(FIR).size_mm
s.size_ctl.changed.emit(5.0)
turn()
check(look(TELEVISION).size_mm == 5.0 and look(FIR).size_mm == size_before,
      "die Größe auf dem Fernseher ändert die anderen nicht")
s._show_template(FIR)
s.size_ctl.changed.emit(6.0)
turn()
check(look(FIR).size_mm == 6.0 and look(SAND).size_mm == 6.0 and look(TELEVISION).size_mm == 5.0,
      "und die Größe für alle lässt dem Fernseher seine")
s._show_template(TELEVISION)
click(s.scope_back)
turn()
check(look(TELEVISION).font == "sans" and look(TELEVISION).size_mm < 3,
      "„Zurück zum Original“ gibt dem Fernseher Schrift und Größe zurück")

# -- the text under the finger ---------------------------------------------------------
view = s.preview_image


def shown(key) -> bool:
    """Bring a template into the preview and wait until its sheet is drawn."""
    s._show_template(key)
    return until(lambda: s.text_mm[0] == key and s.text_mm[1] > 0 and not s.preview_busy)


check(shown(CREAM) and view._can_move(), "auf dem Reiter Text lässt sich der Text anfassen")
grip = view._frame().center()
paper = view._paper()
press(view, grip)
for i in range(1, 9):
    move(view, grip + QPointF(-15 * i, -5 * i))
    turn()
release(view, grip + QPointF(-120, -40))
turn()
there = look(CREAM)
check(abs(there.dx + 120 / paper.width()) < 0.002 and abs(there.dy + 40 / paper.height()) < 0.002,
      "gezogen steht der Text genau dort, wo der Finger losgelassen hat")
check(look(FIR).dx == 0 and look(SAND).dx == 0, "und nur auf dieser einen Vorlage")
kept = next(e for e in on_disk()["booth"]["guest_choices"] if e.get("design") == "creme")
check(kept["caption"]["dx"] == there.dx, "die Stelle steht in der Datei")
check(until(lambda: not s.preview_busy and s.place_back.isVisible()),
      "danach gibt es den Weg zurück an seinen Platz")
click(s.align_ctl.buttons["left"])
turn()
check(look(CREAM).align == "left" and look(CREAM).dx == 0 and look(CREAM).dy == there.dy,
      "linksbündig heißt ganz links, die Höhe bleibt")
check(look(TELEVISION).align == "left" and look(FIR).align == "left",
      "die Ausrichtung gilt für alle Vorlagen")
click(s.place_back)
turn()
check(look(CREAM).dy == 0 and s.place_back.isHidden(), "„Zurück an seinen Platz“ tut genau das")
click(s.align_ctl.buttons["center"])
turn()

s.subtitle_ctl.changed.emit("30. Dezember 2026")
check(shown(CREAM), "das Blatt mit zwei Texten ist gezeichnet")
paper = view._paper()
for share, title in ((0.25, "Titel"), (0.85, "Untertitel")):
    frame = view._frame()
    click(view, QPointF(frame.center().x(), frame.top() + share * frame.height()))
    turn()
    check(s.keyboard.isVisible() and s.keyboard.title == title,
          f"ein Tipp auf den Text öffnet die Tastatur für: {title}")
    s.keyboard._finish(False)
s._pick_tab(s.TAB_TEMPLATES)
turn()
check(not view._can_move(), "auf den anderen Reitern bleibt der Text, wo er ist")
s._pick_tab(s.TAB_TEXT)
turn()

# -- the text on or off ----------------------------------------------------------------
s._show_template(TELEVISION)
turn()
check(s.text_on.isChecked(), "der Fernseher trägt Text")
click(s.text_on)
turn()
check(session.choice_for("tv-retro") is None or
      next(c for c in session.available_choices() if c.scene == "tv-retro")
      .words(session.settings).empty, "der Schalter nimmt ihn weg")
click(s.text_on)
turn()
check(not next(c for c in session.available_choices() if c.scene == "tv-retro")
      .words(session.settings).empty, "und bringt ihn wieder")

# -- writing several lines -------------------------------------------------------------
board = s.keyboard


def key(label: str) -> None:
    """Tap a key by what is written on it."""
    found = next(k for k in board.keys if k.label == label or k.action == label)
    click(board, found.rect.center())
    turn()


s.title_ctl.changed.emit("")
s.title_ctl.open()
turn()
for letter in ("L", "i", "s", "a"):
    key(letter)
check(board.text == "Lisa", "der erste Buchstabe wird von selbst groß, die anderen klein")
key("line")
key("W")
check(board.text == "Lisa\nW", "„Neue Zeile“ beginnt eine Zeile, wieder mit großem Buchstaben")
key("left")
key("left")
key("space")

check(board.text == "Lisa \nW" and board.at == 5, "mit den Pfeilen geht es in den Text hinein")
key("back")
check(board.text == "Lisa\nW" and board.at == 4, "gelöscht wird vor der Schreibmarke")
_, fm, rows = board._text_rows()
click(board, QPointF(rows[0][2].x() + fm.horizontalAdvance("Li") + 1, rows[0][2].y() + 20))
check(board.at == 2, "ein Tipp in das Feld setzt die Schreibmarke dorthin")
for _ in range(8):
    key("line")
check(board.text.count("\n") == 4, "mehr als fünf Zeilen lässt die Tastatur nicht zu")
key("ok")
check(s.title_ctl.value.startswith("Li") and session.settings.event_title == s.title_ctl.value,
      "„Übernehmen“ schreibt den Text auf das Blatt")
s.title_ctl.changed.emit("Hochzeit von\nEmma & Liam")
s.title_ctl.open()
wipe = next(k for k in board.keys if k.action == "back").rect.center()
press(board, wipe)
check(until(lambda: len(board.text) < 18), "lange gedrückt löscht die Taste weiter")
release(board, wipe)
turn()
board._finish(False)
check(session.settings.event_title == "Hochzeit von\nEmma & Liam", "„Abbrechen“ ändert nichts")

# -- choosing a face -------------------------------------------------------------------
set_by = []
sample = captions.sample
captions.sample = lambda *words: set_by.append(threading.current_thread()) or sample(*words)
click(s.font_ctl)
turn()
check(s.font_chooser.isVisible() and len(s.font_chooser.tiles) == len(s.font_ctl.fonts),
      "die Schriftauswahl zeigt alle Schriften")
check(until(lambda: not any(t.picture.isNull() for t in s.font_chooser.tiles), 20)
      and len(set_by) >= len(s.font_chooser.tiles) and threading.main_thread() not in set_by,
      "jede an den Worten des Gastgebers, und gesetzt werden sie nicht dort, "
      "wo der Finger bedient wird")
captions.sample = sample
click(next(t for t in s.font_chooser.tiles if t.font_id == "script"))
turn()
check(not s.font_chooser.isVisible() and look(SAND).font == "script",
      "ein Tipp nimmt die Schrift und schließt die Auswahl")
s.more_colours.click()
turn()
check(s.colour_picker.isVisible(), "hinter dem letzten Punkt liegen alle anderen Farben")
parts = len(s.findChildren(QWidget))
for _ in range(5):
    s.colour_picker._pick(None)
    s.more_colours.click()
    turn()
check(len(s.findChildren(QWidget)) == parts, "und jedes Mal dieselben, von früher bleibt keiner übrig")
s.colour_picker._pick("#2D7D46")
turn()
check(look(SAND).colour == "#2D7D46" and s.more_colours.selected
      and not any(d.selected for d in s.colour_dots),
      "eine Farbe von dort steht dann auf dem letzten Punkt")
s._caption_changed("colour", "")
turn()
check(look(SAND).colour == "", "„Automatisch“ nimmt die Farbe wieder weg")

# -- printing --------------------------------------------------------------------------
s._pick_tab(s.TAB_PRINT)
turn()
copies = s.controls["booth.print_max_copies"]
check(list(copies.buttons) == [1, 2, 3, 4], "Ausdrucke je Bild: genau 1, 2, 3 und 4")
check(not copies.isEnabled(), "ohne Drucken ist die Zahl der Ausdrucke grau")
s.controls["booth.printing_enabled"].click()
turn()
check(copies.isEnabled(), "mit Drucken lässt sie sich einstellen")
click(copies.buttons[2])
turn()
check(on_disk()["booth"]["print_max_copies"] == 2, "ein Tipp stellt die Zahl um")

# -- camera and light ------------------------------------------------------------------
backend.config.section("gpio").pop("light_auto_search", None)
s.go("capture")
turn(0.1)
controls = backend.config.section("camera")["controls"]
check(s.controls["camera.noise_reduction"].current == "fast",
      "„Körnung glätten“ steht auf einem Wert")
check(not s.back_to_measured.isEnabled() and "Noch nicht" in s.measured_line.words.text(),
      "vor dem Einmessen sagt die Seite das auch")


def nudge(path: str, direction: int, times: int = 1) -> None:
    """Tap minus or plus and wait until the value has gone out."""
    ctl = s.controls[path]
    for _ in range(times):
        click(ctl.plus if direction > 0 else ctl.minus)
    until(lambda: not ctl.emit_timer.isActive(), 2)


backend.calibrate(tune_light=False)
s._calibrated("")
turn()
check(s.measured_line.words.text().startswith("Passt."), "nach dem Einmessen steht da „Passt“")
lens = s.controls["camera.lens_position"]
check(lens.text() == "gemessen", "die Schärfe steht auf „gemessen“ und nicht auf einer Meterzahl")
nudge("camera.lens_position", 1, 2)
check(lens.text() == "2 Stufen näher" and s.back_to_measured.isEnabled(),
      "von Hand verstellt zählt sie Stufen vom Gemessenen aus")
backend.restore_measured()

# Nothing to focus on, a blank wall for example.
found, before = backend.camera.autofocus, controls["lens_position"]
backend.camera.autofocus = lambda: {"ok": False, "settled": False, "note": "Nichts gefunden."}
result = backend.calibrate(tune_light=False)
s._calibrated("")
turn()
check(controls["lens_position"] == before and "Blatt Text" in s.measured_line.words.text(),
      "ohne gefundene Schärfe bleibt die alte, und die Seite sagt, was fehlt")
check(lens.hint[2] == "normal", "und nennt sie nicht gemessen")
s.shot.open("calibrate")
s.shot.running = True
s.shot._done(result)
check(s.shot.again.isVisible() and s.shot.again.text() == "Noch einmal",
      "der Bildschirm bietet gleich einen zweiten Versuch an")
s.shot.close_screen()
backend.camera.autofocus = found

# The lamp is off, or its radio link is not up yet.
wired = backend.light


class Lost(NoLight):
    monitored = True


backend.light = Lost(backend.config)
backend.light.connected = False
backend.LAMP_WAIT_S = 0.3
result = backend.calibrate()
s._calibrated("")
turn()
check("ohne sie" in result["lamp"]["note"] and "light" not in result
      and "ohne die Leuchte" in s.measured_line.words.text(),
      "ohne Leuchte wird gemessen, aber es steht auf dem Bildschirm und auf der Seite")
backend.light = wired
backend.calibrate(tune_light=False)
s._calibrated("")
turn()
light = controls["exposure_time_us"] * controls["analogue_gain"]
nudge("camera.exposure_bias_ev", 1, 2)
now = controls["exposure_time_us"] * controls["analogue_gain"]
check(1.38 < now / light < 1.45, "zwei Schritte heller wirken sofort, eine halbe Blende")
check(s.capture_light, "und das Livebild zeigt dabei das Licht des Fotos")
nudge("camera.exposure_bias_ev", -1, 2)
now = controls["exposure_time_us"] * controls["analogue_gain"]
check(abs(now / light - 1) < 0.01, "zwei Schritte zurück sind wieder der alte Wert")

# A dim room, where a step lighter is cut short by what the camera can do.
backend.camera._exposure_limit = lambda: 66000.0
record = backend.config.section("camera")["measured"]
keep = dict(record)
record.update(exposure_time_us=60000, analogue_gain=8.0)
backend.restore_measured()
s._show_camera()
nudge("camera.exposure_bias_ev", 1, 4)
check(controls["exposure_time_us"] == 66000, "im dunklen Raum ist am Anschlag Schluss")
nudge("camera.exposure_bias_ev", -1, 4)
check(abs(controls["exposure_time_us"] - 60000) < 700,
      "und der Weg zurück endet, wo er angefangen hat")
del backend.camera._exposure_limit
record.update(keep)
backend.restore_measured()
s._show_camera()

nudge("camera.colour_gain_red", 1, 3)
check(s.back_to_measured.isEnabled(), "von Hand verstellt geht es zurück zum Gemessenen")
red = record["colour_gain_red"]
s.back_to_measured.click()
turn()
check(controls["colour_gain_red"] == red and not s.back_to_measured.isEnabled(),
      "und danach steht der gemessene Wert wieder da")
check(s.data["values"]["gpio.light_auto_search"] is True, "die Lichtsuche ist erst einmal an")
nudge("gpio.light_capture_duty", -1, 2)
check(on_disk()["gpio"]["light_auto_search"] is False,
      "wer das Licht beim Foto selbst stellt, schaltet die Suche ab")
check("neu einmessen" in s.measured_line.words.text(),
      "und die Seite sagt, dass neu eingemessen werden muss")

# Leaving the page now: the box asks, once.
s._back()
turn()
asked = {b.text(): b for b in s.confirm.panel.findChildren(QPushButton) if b.isVisible()}
check(s.confirm.isVisible() and s.page == "capture" and "Jetzt einmessen" in asked,
      "mit verstelltem Licht fragt die Box beim Verlassen, ob sie neu einmessen soll")
click(asked["Jetzt einmessen"])
turn()
check(s.shot.isVisible() and s.shot.mode == "calibrate" and s.page == "capture",
      "„Jetzt einmessen“ öffnet das Einmessen")
s.shot.close_screen()
turn()
nudge("gpio.light_capture_duty", -1, 1)
s._back()
turn()
click(next(b for b in s.confirm.panel.findChildren(QPushButton)
           if b.isVisible() and b.text() == "Später"))
turn()
check(s.page == "" and not s.confirm.isVisible(), "„Später“ geht zurück, ohne einzumessen")
s.go("capture")
turn()
s._back()
turn()
check(s.page == "" and not s.confirm.isVisible(),
      "wer am Licht nichts ändert, wird nicht noch einmal gefragt")
s.go("capture")
turn()
nudge("gpio.light_capture_duty", -1, 1)
backend.calibrate(tune_light=False)
s._calibrated("")
s._back()
turn()
check(s.page == "" and not s.confirm.isVisible(), "und nach dem Einmessen auch nicht")
s.go("capture")
turn()

# A slider sends its value when the finger rests, not on every pixel.
level = s.controls["gpio.light_idle_duty"]
sent: list[float] = []
level.changed.connect(sent.append)
track = level._track()
for _ in range(2):                       # the second drag used to be the bad one
    sent.clear()
    press(level, QPointF(track.left(), track.center().y()))
    for i in range(20):
        move(level, QPointF(track.left() + 6 * i, track.center().y()))
        turn(0.01)
    during = len(sent)
    release(level, QPointF(track.left() + 114, track.center().y()))
    turn(0.1)
check(during == 0 and len(sent) == 1, "ein Regler speichert einmal, nicht bei jedem Pixel")
check(not s.capture_light, "beim Licht vor dem Foto zeigt das Livebild dieses Licht")

# Another lamp: its sliders are gone, everything else goes on working.
lamp, backend.light = backend.light, NoLight(backend.config)
s._fill_light()
turn()
s._show_camera()
check("gpio.light_capture_duty" not in s.controls and s.light_ctl.isHidden(),
      "eine Leuchte ohne Regelung hat keine Lichtregler")
nudge("camera.exposure_bias_ev", 1)
check(controls["exposure_bias_ev"] == 0.0, "die Helligkeit der Fotos lässt sich weiter stellen")
backend.light = lamp
s.close_screen()
turn()
win.back_to_guests()
turn(0.2)
round_corners("zurück aus den Einstellungen")

# -- the light has gone since the calibration ------------------------------------------
def seen(light: float, yellow: float = 0.0) -> dict:
    """What look.py says about a picture in such light."""
    return {"lux": 313.0 * light, "levels": [each * light for each in (80.0, 40.0, 20.0)],
            "white": 0, "yellow": 0.8 + yellow, "sharp": 0.9}


backend.camera.look = lambda: seen(1.0)
backend.camera.current_lux = lambda: 200.0
backend.calibrate(tune_light=False)
kept = backend.config.section("camera")["measured"]["look"]
check(kept["lux"] == 313.0 and kept["room"] == 200.0,
      "das Einmessen merkt sich das Licht im Foto und das Licht im Raum")


def at_the_notice():
    """What a finger in the corner of the live picture would touch."""
    return win.stage.childAt(g.notice.mapTo(win.stage, g.notice.rect().center()))


def photographed(light: float, yellow: float = 0.0, times: int = 7) -> None:
    """Pictures in such light, and what the start screen makes of them."""
    for _ in range(times):
        backend.camera.on_look(seen(light, yellow))
    g._on_status({**backend.status(), "usb": {"present": True}})
    turn()


def to_the_question() -> dict:
    """Tap the notice, type the PIN, and give back the buttons that are there."""
    click(g.notice)
    turn()
    check(win.pin.isVisible(), "ein Tipp darauf fragt nach der PIN")
    for digit in backend.config.section("booth")["pin"]:
        click(win.pin, win.pin.key_rects[digit].center())
    check(until(s.confirm.isVisible), "danach steht die Frage da")
    return {each.text(): each for each in s.confirm.panel.findChildren(QPushButton)
            if each.isVisible()}


photographed(0.9)
check(at_the_notice() is not g.notice, "passen die Fotos, steht auf der Startseite nichts")
photographed(0.45)
check(at_the_notice() is g.notice and g.notice.lines[0] == "Fotos zu dunkel",
      "sind sie nur halb so hell, steht links unten im Livebild „Fotos zu dunkel“")
g._on_status({**backend.status(), "usb": {"present": False}})
check(at_the_notice() is not g.notice, "fehlt der Stick, ist nur das zu sehen")
photographed(0.45)
asked = to_the_question()
check(s.page == "capture" and "seitdem ist es dunkler" in s.measured_line.words.text(),
      "auf der Seite dahinter steht es auch")
click(asked["So lassen"])
turn()
photographed(0.45, times=1)
check(not s.isVisible() and at_the_notice() is not g.notice,
      "„So lassen“ führt zurück, und der Hinweis ist weg")
photographed(0.2)
check(at_the_notice() is g.notice, "wird es noch einmal viel dunkler, kommt er wieder")
click(to_the_question()["Jetzt einmessen"])
turn()
check(s.shot.isVisible() and s.shot.mode == "calibrate", "„Jetzt einmessen“ öffnet das Einmessen")
backend.calibrate(tune_light=False)
s._calibrated("")
s.shot.close_screen()
check(s.measured_line.words.text().startswith("Passt."), "danach steht wieder „Passt“ da")
s.close_screen()
photographed(1.0)
check(at_the_notice() is not g.notice, "und die Startseite ist wieder leer")
said = [each["text"] for each in backend.events.recent(12)]
check(sum("zu dunkel" in each for each in said) == 2
      and not any("passen wieder" in each for each in said),
      "in den Meldungen steht es zweimal, einmal für jedes Mal")
photographed(0.7, yellow=0.8)
check(at_the_notice() is g.notice and g.notice.lines[0] == "Fotos zu gelb",
      "ist mit dem Tageslicht die Farbe gegangen, steht „Fotos zu gelb“ da")
asked = to_the_question()
words = " ".join(each.text() for each in s.confirm.panel.findChildren(QLabel))
check("Tageslicht weg" in words and "gelber geworden" in s.measured_line.words.text(),
      "und die Frage dahinter spricht von der Farbe")
click(asked["So lassen"])
turn()
photographed(0.7, yellow=0.8)
check(at_the_notice() is not g.notice, "„So lassen“ gilt auch dafür")
photographed(1.0)
s.open()

# -- the gallery -----------------------------------------------------------------------
backend.config.section("eventpics")["enabled"] = True
stats = {"done": 93, "pending": 11, "failed": 0, "last_done_at": time.time(), "last_error": None}
backend.journal.stats = lambda _sink: dict(stats)
backend.eventpics.status = lambda: {"configured": True}
online = True
backend.eventpics_reachable = lambda: online
s.go("eventpics")
check(until(lambda: s.upload_figure.counts == {"done": 93, "pending": 11, "failed": 0}),
      "die Galerie zeigt, wie viele Bilder oben sind und wie viele warten")
check(s.upload_line.words.text() == "Wird gerade hochgeladen.", "und dass gerade geladen wird")
online = False
s._ask_uploads()
check(until(lambda: "von selbst hoch" in s.upload_line.words.text()),
      "ohne Netz sagt sie, dass nichts verloren geht")
stats.update(done=104, pending=0)
s._ask_uploads()
check(until(lambda: s.upload_line.words.text().startswith("Alles oben.")),
      "sind alle geladen, steht das da")

# How much room is left in the event, as long as the server says so.
room, online = backend.eventpics, True
s.event_ctl.set_options([("e1", "Feier"), ("e2", "Taufe")], "e1")
s._ask_uploads()
turn(0.2)
check(not s.room_row.isVisible(), "sagt der Server nichts zum Speicher, steht nichts da")
for free, words, note in ((3.2 * 1024 ** 3, "3,2 GB", ""), (312 * 1024 ** 2, "312 MB", "knapp"),
                          (500 * 1024 ** 2, "500 MB", "")):
    room.free = {"e1": int(free)}                       # as after every upload
    s._ask_uploads()
    check(until(lambda: s.room.words.text() == words and s.room_row.isVisible())
          and s.room_help.isVisible() == bool(note) and note in s.room_help.text(),
          f"freier Speicher: {words}{', mit Warnung' if note else ''}")
room.free["e2"] = 5 * 1024 ** 3
s.event_ctl.set_options([("e1", "Feier"), ("e2", "Taufe")], "e2")
s._show_goal()
check(s.room.words.text() == "5,0 GB", "zu einem anderen Event gehört ein anderer Speicher")
s.event_ctl.set_options([("e1", "Feier"), ("e2", "Taufe")], "e1")
room.full, stats["pending"] = {"e1"}, 4
backend.eventpics.status = lambda: {"configured": True, "full": True}
s._ask_uploads()
check(until(lambda: s.room.words.text() == "voll")
      and s.upload_line.words.text() == StorageFull.TEXT,
      "ein volles Event steht in klaren Worten da")
check(guest.GuestScreen.UPLOAD_WORDS["voll"] and "Netz" not in guest.GuestScreen.UPLOAD_WORDS["voll"],
      "und den Gästen wird kein fehlendes Netz erzählt")
room.free, room.full, stats["pending"] = {}, set(), 0
backend.eventpics.status = lambda: {"configured": True}
s._ask_uploads()
check(until(lambda: not s.room_row.isVisible()), "weiß es der Server nicht mehr, verschwindet die Zeile")

# The key comes in as a code held up to the camera. The way back out of the
# scan has to end on a page that shows it, not in the old one.
backend.eventpics.cfg["api_key"] = ""
backend.eventpics_scan_tick = lambda: backend.eventpics.vom_bild(None)
look = scan.ScanScreen._try_once_for_real
for code, text in (("https://example.invalid/etwas", "kein Schlüssel"),
                   ("epk_nur-ein-test", "Schlüssel übernommen")):
    backend.eventpics.dekodieren = lambda _pixels, c=code: c
    s.go("eventpics")
    turn()
    check(s.qr_btn.isVisible() and s.qr_btn.text() == "QR-Code scannen",
          "„QR-Code scannen“ steht auf der Galerieseite")
    click(s.qr_btn)
    turn()
    check(s.scan.isVisible() and s.scan.purpose == "eventpics", "ein Tipp öffnet den Scanner")
    look(s.scan)
    check(until(lambda: text in s.scan.status.text()), f"der Code wird gelesen: {text}")
    s.scan.close_screen()
    turn()
check(on_disk()["eventpics"]["api_key"] == "epk_nur-ein-test",
      "der Schlüssel aus dem Code ist gespeichert")
check(s.page == "eventpics" and s.isVisible() and not s.scan.isVisible(),
      "und danach steht wieder die Galerieseite da")
s.close_screen()
s.upload_timer.stop()
s._ask_uploads()
check(not s.upload_timer.isActive(), "mit geschlossenen Einstellungen wird nicht weiter gezählt")

# -- the flow and the messages ---------------------------------------------------------
s.open()
s.go("flow")
turn()
for key, value in (("countdown_s", 6), ("await_s", 125), ("review_s", 65), ("done_s", 65)):
    s.controls[f"booth.{key}"].plus.click()
    turn()
    check(on_disk()["booth"][key] == value, f"Ablauf: Plus stellt {key} auf {value} s")

for i in range(400):
    backend.events.add(f"Meldung {i}", ("", "good", "warn", "error")[i % 4])
began = time.monotonic()
s.go("log")
turn()
opened = time.monotonic() - began
check(opened < 1.0, f"400 Meldungen öffnen in {opened * 1000:.0f} ms")
s.log_page._filter("error")
turn()
check(s.log_page.level == "error" and "100" in s.log_page.filter.buttons["error"].text(),
      "nach Schweregrad gefiltert bleiben die hundert Fehler")

# -- closed settings weigh nothing -----------------------------------------------------
read_on = []
load = settings.load
settings.load = lambda image: read_on.append(threading.current_thread()) or load(image)


def catalogue_is_drawn() -> bool:
    drawn = [t for t in s.choice_tiles if t.scene or t.design.get("art")]
    return bool(drawn) and all(t.pixmap and not t.pixmap.isNull() for t in drawn)


s.swatch_cache.clear()
s.go("picture")
check(until(catalogue_is_drawn, 30), "im Katalog hat jede Vorlage ihr Bild")
check(read_on and threading.main_thread() not in read_on,
      "gelesen werden die Bilder nicht dort, wo der Finger bedient wird")
parts = len(s.findChildren(QWidget))
s.close_screen()
turn(1.3)
check(not s.swatch_cache and not s.choice_tiles and len(s.findChildren(QWidget)) < parts / 2,
      "sind die Einstellungen zu, ist davon nichts mehr im Speicher")
s.open()
s.go("picture")
check(until(catalogue_is_drawn, 30), "und beim nächsten Mal steht alles wieder da")
s.close_screen()
s.open()
turn(1.3)
check(s.isVisible() and s.page == "" and len(s.findChildren(QWidget)) > 50,
      "gleich wieder geöffnet bleibt die Seite stehen")
s.close_screen()
win.back_to_guests()

# -- the sheet is begun while the last picture is being posed for ----------------------
backend.config.section("booth")["countdown_s"] = 2
prepare, begun = session_module.prepare, []


def begin(*args):
    begun.append(len(session.shot_paths))
    return prepare(*args)


class Late(NoLight):
    """A lamp that is not there yet when the countdown is over."""

    ready = 0.0

    def set(self, duty: float) -> None:
        super().set(duty)
        self.ready = time.monotonic() + 0.9

    def settles_in(self) -> float:
        return max(0.0, self.ready - time.monotonic())


def photograph() -> dict:
    missing.append(session.light.settles_in())
    return take()


take, missing = backend.camera.capture_still, []
backend.camera.capture_still = photograph
session.light = Late(backend.config)
session_module.prepare = begin
session.choose_layout(next(c.id for c in session.available_choices() if c.design == "sand"))
check(session.start()["ok"], "eine Dreierserie beginnt")



def waits_for(shot: int) -> bool:
    return until(lambda: session.state == "await" and session.shot == shot, 20)


check(waits_for(2), "nach der ersten Aufnahme wartet die Box")
session.next_shot()
check(waits_for(3) and not begun, "nach der zweiten auch, und vorbereitet ist noch nichts")
session.next_shot()
check(until(lambda: session.state == "countdown"), "der letzte Countdown läuft")
session.abort()
check(waits_for(3), "abgebrochen wird nur diese Aufnahme")
session.next_shot()
check(until(lambda: session.state == "review", 30), "nach der dritten Aufnahme kommt das Bild")
check(begun == [2], "vorbereitet wurde es ein einziges Mal, vor der letzten Aufnahme")
check(session.result_path.stat().st_size > 50_000, "und das Bild ist da")
check(missing == [0, 0, 0], "die Leuchte kam jedes Mal zu spät, und jedes Foto hat auf sie gewartet")
session.discard()
session.light, backend.camera.capture_still = backend.light, take

# -- the picture is on its way into the gallery -------------------------------------------
let_through = threading.Event()


def upload(path: Path, _event: str, _taken: float) -> None:
    let_through.wait(30)
    backend.eventpics.link_merken(path.name, "https://example.invalid/bild")


backend.eventpics.upload = upload
backend.config.section("eventpics").update(enabled=True, api_key="epk_nur-ein-test",
                                           link_id="nirgends")
online = True
session.choose_layout(next(c.id for c in session.available_choices()
                           if c.design == "theme-disco"))
check(session.start()["ok"] and until(lambda: session.state == "review", 30),
      "ein einzelnes Bild ist gemacht")
session.keep()
check(until(lambda: g.qr_wait.isVisible() and "hochgeladen" in g.qr_wait.text, 10),
      "behalten: daneben steht, dass es gerade hochgeladen wird")
turn(1.0)
let_through.set()
check(until(lambda: g.qr.isVisible() and g.qr.renderer and not g.qr_wait.isVisible(), 10),
      "ist es oben, steht dort der QR-Code")
g._view_picture(g.selected)
check(until(lambda: card.qr_panel.isVisible() and card.qr.renderer),
      "ebenso daneben, wenn man das Bild groß ansieht")
g._view_picture(photos / "photo-0.jpg")
check(not card.qr_panel.isVisible(), "ein Bild, das nicht oben ist, hat keinen")
g.picture_overlay.close_overlay()
for each, times in looked.most_common(30):
    print(f"       {times:4d} Mal {each}")
check(not looked, "bei alldem hat die Anzeige nie auf die Speicherkarte gewartet")
backend.config.section("eventpics")["enabled"] = False
session.cancel()

# -- the camera stops halfway through the evening ----------------------------------------
class Sensor:
    """Stands in for the picamera2 of a real camera: frames, and jobs that wait for them."""

    camera_controls: dict = {}

    def __init__(self) -> None:
        self.frames, self.jobs, self.done = 0, [], []

    def capture_arrays(self, _names, wait):
        self.jobs.append(Future())
        return self.jobs[-1]

    def wait(self, job, timeout):
        return job.result(timeout)

    def cancel_all_and_flush(self) -> None:
        for job in self.jobs:
            job.set_exception(CancelledError())
        self.jobs = []
        self.done.append("flush")

    def frame(self) -> None:
        self.frames += 1
        for job in self.jobs:
            job.set_result((["Bild"], {}))
        self.jobs = []

    def stop(self) -> None:
        self.done.append("stop")

    def set_controls(self, controls) -> None:
        self.done.append(sorted(controls))

    def start(self) -> None:
        self.done.append("start")

    def close(self) -> None:
        self.done.append("close")


camera = PiCamera(backend.config, backend.capture_dir)
camera.picam2, camera._video_config, camera.running = Sensor(), {"controls": {"FrameRate": 12}}, True
sensor, mock = camera.picam2, backend.camera
mock.stop()
backend.camera, session.camera = camera, camera
win.camera_watch.stop()                     # this test counts the seconds itself


def seconds(count: int, frames: bool) -> None:
    for _ in range(count):
        if frames:
            sensor.frame()
        win._watch_camera()


seconds(60, True)
check(not sensor.done, "solange Bilder kommen, lässt die Box die Kamera in Ruhe")
seconds(4, False)
seconds(1, True)
check(not sensor.done, "vier Sekunden ohne Bild sind noch kein Ausfall")
taken: list = []
threading.Thread(target=lambda: taken.append(camera._frame("main")), daemon=True).start()
check(until(lambda: sensor.jobs), "jemand löst aus, und es kommt kein Bild")
seconds(5, False)
check(sensor.done[:2] == ["flush", "stop"] and sensor.done[-1] == "start"
      and {"FrameRate", "ExposureTime", "ColourGains"} <= set(sensor.done[2]),
      "nach fünf Sekunden startet die Box die Kamera neu, mit den eingemessenen Werten")
check(until(lambda: sensor.jobs) and not taken, "wer auf sein Foto wartet, wartet weiter")
seconds(1, True)
check(until(lambda: taken) and taken[0][0] == "Bild", "und bekommt es, sobald sie wieder läuft")
said = [each["text"] for each in backend.events.recent(2)]
check(any("neu gestartet" in each for each in said) and any("läuft wieder" in each for each in said),
      "beides steht in den Meldungen")

# Somebody waits for a frame, and the frame waits for the interface. The
# interface may not wait for either of them.
got: list = []


def wants_a_frame() -> None:
    try:
        got.append(camera.preview_array())
    except Exception as exc:  # noqa: BLE001 - what it says is part of the test
        got.append(str(exc))


def at_once(step) -> bool:
    """Whether this is done in no time while somebody waits for a frame."""
    got.clear()
    threading.Thread(target=wants_a_frame, daemon=True).start()
    assert until(lambda: sensor.jobs), "nobody asked for a frame"
    began = time.monotonic()
    step()
    return time.monotonic() - began < 1


session.cancel()
s.open()
s.go("wlan")
turn()
backend.scan_begin()
check(at_once(backend.scan_end), "„Abbrechen“ beim QR-Code wartet nicht auf das Bild, das gerade kommt")
sensor.frame()
check(until(lambda: got == ["Bild"]), "und das Bild kommt trotzdem an")
check(at_once(backend.scan_begin), "den Scanner zu öffnen auch nicht")
sensor.frame()
sensor.done.clear()
check(at_once(lambda: s._save({"values": {"camera.analogue_gain": 3.3}}))
      and "AnalogueGain" in sensor.done[-1], "und keine Einstellung an der Kamera")
sensor.frame()
s.close_screen()

ended: list = []
os.environ["INVOCATION_ID"] = "test"
window.QApplication = type("Ended", (), {"exit": staticmethod(ended.append)})
sensor.done.clear()
seconds(11, False)
check(sensor.done.count("start") == 2, "bleibt sie dunkel, versucht es die Box noch zweimal")
seconds(30, False)
check(sensor.done.count("start") == 2, "dann lässt sie es sein")
win._check_health()
check(ended == [window.RESTART_CODE], "und startet sich selbst neu")
window.QApplication = QApplication
del os.environ["INVOCATION_ID"]
check(at_once(camera.stop) and sensor.done[-1] == "close"
      and until(lambda: "Die Kamera ist aus" in got),
      "beim Ausschalten wird niemand abgewartet, der noch auf ein Bild hofft")

print(f"\n{checks} Prüfungen, alle bestanden.")
finish(0)
