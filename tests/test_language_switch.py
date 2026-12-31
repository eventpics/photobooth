"""The booth changes its language while it runs.

A new booth is asked for its language on the first page, and later the host
can change it in the settings. Afterwards nothing on any screen may still
speak the old one, what people typed themselves has to stay, and the keyboard
needs every letter the guests' names are written with.

    python3 tests/test_language_switch.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import string
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QRawFont
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from shiboken6 import isValid

app = QApplication.instance() or QApplication([])

import booth.backend as backend_module
from booth import language
from booth.language import LANGUAGES, tr
from booth.later import wait_for_writes
from booth.overlays import FONT_DIR
from booth.ui import guest, keyboard, scan, theme, window

theme.load_fonts()
work = Path(tempfile.mkdtemp(prefix="language-"))
checks = 0


def finish(code: int) -> None:
    sys.stdout.flush()
    shutil.rmtree(work, ignore_errors=True)
    os._exit(code)


def check(true: bool, what: str, detail: str = "") -> None:
    global checks
    checks += 1
    print("  ok   " + what if true else f"  FEHLER {what}: {detail}")
    if not true:
        finish(1)


# Whatever goes wrong inside a button or a thread is only printed otherwise.
wrong: list[str] = []


def went_wrong(*exc) -> None:
    wrong.append("".join(traceback.format_exception(*exc)))
    print(wrong[-1], file=sys.stderr)


sys.excepthook = went_wrong
threading.excepthook = lambda args: went_wrong(args.exc_type, args.exc_value, args.exc_traceback)

# Whoever moves the screen waits for no file.
waited: list[str] = []


def heard(event: str, args: tuple) -> None:
    if event != "open" or threading.current_thread() is not threading.main_thread() \
            or not str(args[0]).startswith((str(language.FILES), str(work))):
        return
    # Only what the booth itself opens, this file reads along as well.
    calls, frame = [], sys._getframe(1)
    while frame is not None:
        name = Path(frame.f_code.co_filename)
        if name.is_relative_to(ROOT / "booth"):
            calls.append(f"{name.name}:{frame.f_lineno}")
        frame = frame.f_back
    if calls:
        waited.append(f"{args[0]}: {' < '.join(calls)}")


#: Every language, and all it says that needs no value put in.
WORDS = {"de": set()}
for key in LANGUAGES:
    if key != language.SOURCE:
        said = json.loads((language.FILES / f"{key}.json").read_text(encoding="utf-8"))
        WORDS[key] = {text for text in said.values() if "{" not in text}
        WORDS["de"] |= {text.split("|")[0] for text in said if "{" not in text}

# -- a new booth: the example configuration, and nothing else -------------------------
cfg = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
check(cfg["app"].get("language") == "de", "eine neue Box spricht zuerst Deutsch")
cfg["app"].update(mock=True, capture_dir=str(work / "captures"))
(work / "captures").mkdir()
if (ROOT / "captures" / "layouts").is_dir():
    shutil.copytree(ROOT / "captures" / "layouts", work / "captures" / "layouts")
stored = work / "config.json"
stored.write_text(json.dumps(cfg), encoding="utf-8")

journal, event_log = backend_module.Journal, backend_module.EventLog
backend_module.Journal = lambda _path: journal(work / "booth.db")
backend_module.EventLog = lambda _path: event_log(work / "events.log")
backend_module.printer_setup.autoselect = lambda current="": {
    "printer": current, "changed": False, "found": [], "note": ""}
guest.GuestScreen._status_loop = lambda self: None
scan.ScanScreen._try_once = lambda self: None

backend = backend_module.build_backend(stored)
win = window.MainWindow(backend)
win.resize(theme.STAGE_W, theme.STAGE_H)
win.show()


def turn() -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    app.processEvents()


def until(done, seconds: float = 8.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        turn()
        if done():
            return True
        time.sleep(0.01)
    return False


def tap(widget) -> None:
    """A finger. It reaches the widgets as a mouse, so that is what is sent."""
    at = QPointF(widget.rect().center())
    for kind, held in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                       (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        app.sendEvent(widget, QMouseEvent(kind, at, widget.mapToGlobal(at),
                                          Qt.MouseButton.LeftButton, held,
                                          Qt.KeyboardModifier.NoModifier))
    turn()


def on_disk() -> dict:
    wait_for_writes()
    return json.loads(stored.read_text(encoding="utf-8"))


def standing() -> dict[str, str]:
    """Every word a widget keeps, whether it can be seen right now or not.

    The templates of the guests are looked at again when the settings close.
    """
    found: dict[str, str] = {}
    for widget in win.findChildren(QWidget):
        if isinstance(widget, guest.FormatTile) and not backend.guests_allowed.is_set():
            continue
        for name in ("text", "label", "sublabel", "title", "note", "hint", "tile_name"):
            value = getattr(widget, name, None)
            if callable(value):
                try:
                    value = value()
                except TypeError:
                    continue
            if isinstance(value, str) and value.strip():
                found[value.replace("&&", "&")] = f"{type(widget).__name__}.{name}"
    return found


def left_over(old: str, new: str) -> str:
    """What still speaks the old language, though the new one has other words.

    The guests' screen looks at everything ten times a second, so it gets a moment.
    """
    def stale() -> str:
        return ", ".join(f"{text!r} ({where})" for text, where in standing().items()
                         if text in WORDS[old] and text not in WORDS[new])

    until(lambda: not stale(), 1.5)
    return stale()


# -- the first page --------------------------------------------------------------------
turn()
sys.addaudithook(heard)
first = win.welcome
check(first is not None and first.page == "hello" and first.languages.isVisible(),
      "eine neue Box fragt auf der ersten Seite nach der Sprache")
check([b.text() for b in first.languages.buttons.values()] == list(LANGUAGES.values()),
      "jede steht dort unter ihrem eigenen Namen")
for name, b in first.languages.buttons.items():
    check(b.fontMetrics().horizontalAdvance(b.text()) < b.width() - 20, f"{b.text()} hat Platz")
tap(first.languages.buttons["en"])
check(until(lambda: win.welcome is not first and language.current() == "en"),
      "ein Tippen, und die Box spricht Englisch")
second = win.welcome
check(second.page == "hello" and second.isVisible() and second.languages.current == "en",
      "sie bleibt dabei auf der ersten Seite")
check(second.next.label == "Let’s go", "auch der große Knopf spricht Englisch", second.next.label)
check(until(lambda: not isValid(first)), "die alte Seite ist weg")
rest = left_over("de", "en")
check(not rest, "nirgends steht noch etwas auf Deutsch", rest)
check(not backend.guests_allowed.is_set(), "Fotos gibt es noch immer keine")
check(on_disk()["app"]["language"] == "en", "die Sprache steht in den Einstellungen")
check(on_disk()["booth"]["event_title"] == backend.config.get("booth", "event_title")
      == tr("Unsere Feier") != "Unsere Feier", "der Titel einer neuen Box heißt jetzt auch so")
check(on_disk()["usb"]["folder"] == tr("Fotobox", about="folder") == "Photobooth",
      "und der Ordner am Stick")
tap(second.next)
check(second.page == "wifi" and not second.languages.isVisible(),
      "auf den anderen Seiten steht die Auswahl nicht")
win._welcomed()
turn()

# -- in the settings -------------------------------------------------------------------
tiles = [tile.tile_name for tile in win.guest.format_btns if not tile.isHidden()]
check(tiles and all(name in WORDS["en"] for name in tiles),
      "die Vorlagen am Startbildschirm heißen englisch", ", ".join(tiles))
title = "Anna & Leo"
backend.config.section("booth")["event_title"] = title
win.settings.open()
win.settings.go("language")
turn()
old = win.settings


def language_row(name: str) -> QPushButton:
    turn()
    return next(b for b in win.settings.findChildren(QPushButton)
                if b.text() == name and b.isVisible())


check([name for name in LANGUAGES.values() if language_row(name)] == list(LANGUAGES.values()),
      "in den Einstellungen stehen alle sechs")
before = "en"
for key in ("fr", "pt", "it", "es", "de", "en", "fr"):
    was = win.settings
    tap(language_row(LANGUAGES[key]))
    check(until(lambda: win.settings is not was and language.current() == key),
          f"{LANGUAGES[before]} wird {LANGUAGES[key]}")
    check(win.settings.isVisible() and win.settings.page == "language",
          "  die Einstellungen bleiben offen, auf derselben Seite")
    check(win.settings.header.title.text() == tr("Sprache"), "  die Überschrift stimmt",
          win.settings.header.title.text())
    rest = left_over(before, key)
    check(not rest, "  nichts spricht noch die alte Sprache", rest)
    before = key
check(until(lambda: not isValid(old)), "die alten Einstellungen sind weg")
check(on_disk()["booth"]["event_title"] == title, "ein eigener Titel bleibt, wie er ist")
win.settings.go("")
win.settings.header.back.click()
turn()
check(not win.settings.isVisible() and backend.guests_allowed.is_set(),
      "aus den neuen Einstellungen geht es zurück zu den Gästen")
tiles = [tile.tile_name for tile in win.guest.format_btns if not tile.isHidden()]
check(tiles and all(name in WORDS["fr"] for name in tiles),
      "die Vorlagen am Startbildschirm heißen jetzt französisch", ", ".join(tiles))
check(win.guest.preview.parent() is win.guest, "das Livebild ist wieder am Startbildschirm")
rest = left_over("en", "fr")
check(not rest, "auch dort ist nichts übrig", rest)

# -- and nobody waited -----------------------------------------------------------------
check(not waited, "am Bildschirm hat dabei niemand auf eine Datei gewartet",
      "\n         ".join(waited))
check(not wrong, "und nichts ist im Hintergrund schiefgegangen")

# -- the keyboard ----------------------------------------------------------------------
NAMES = "Léa Núñez, João Gonçalves, François Lefèvre, Niccolò Forlì, Großmüller, Søren Åberg, Zoë"
for key in LANGUAGES:
    language.use(key)
    pages = ["".join(keyboard.rows(mode))
             for mode in ("lower", "first", "upper", "symbol", "accent", "ACCENT")]
    letters = {*"".join(pages), " "}
    lost = [ch for ch in map(chr, range(32, 127)) if ch not in letters]
    check(not lost, f"{LANGUAGES[key]}: die Tastatur hat jedes Zeichen für ein Passwort",
          " ".join(lost))
    lost = sorted(set(NAMES) - letters)
    check(not lost, "  und jeden Buchstaben für die Namen der Gäste", " ".join(lost))
    twice = [ch for page in pages for ch in set(page) if page.count(ch) > 1]
    check(not twice, "  keines davon steht zweimal auf einer Seite", " ".join(twice))
written = "".join(keyboard.ACCENTS) + "".join(keyboard.ACCENTS).replace("ß", "").upper()
for face in sorted(FONT_DIR.glob("*.ttf")):
    raw = QRawFont(str(face), 40)
    lost = [ch for ch in written + string.printable.strip() if not raw.supportsCharacter(ord(ch))]
    check(not lost, f"{face.stem} hat sie alle", " ".join(lost))

# -- what the stick and the start picture need -----------------------------------------
for key in LANGUAGES:
    language.use(key)
    folders = [tr(name, about="folder") for name in ("Fotobox", "Bilder", "Einzelaufnahmen")]
    # The stick is mounted without a character set, so an accent would come out broken.
    check(all(name.isascii() and name.replace(" ", "").isalnum() for name in folders),
          f"{LANGUAGES[key]}: die Ordner am Stick heißen {', '.join(folders)}")
    check(folders[1] != folders[2], "  Bilder und Einzelaufnahmen liegen getrennt")

spec = importlib.util.spec_from_file_location("boot_splash", ROOT / "autostart" / "boot-splash.py")
splash = importlib.util.module_from_spec(spec)
spec.loader.exec_module(splash)
splash.HIER = work
stamps = {}
for key in LANGUAGES:
    (work / "config.json").write_text(json.dumps({"app": {"language": key}}), encoding="utf-8")
    stamps[key] = splash.stempel()
    check(splash.booth_language() == key, f"das Startbild spricht {LANGUAGES[key]}")
check(len(set(stamps.values())) == len(LANGUAGES), "für jede Sprache wird es neu gezeichnet")
(work / "config.json").write_text("{}", encoding="utf-8")
check(splash.booth_language() == "de", "eine Box ohne Angabe spricht Deutsch, wie bisher")
language.use("xx")
check(language.current() == "de", "eine unbekannte Sprache wird zu Deutsch")

print(f"\n  {checks} Prüfungen bestanden")
finish(0)
