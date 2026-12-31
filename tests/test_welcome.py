"""The first start of a new booth, tapped through from the first page to the last.

Nothing here is real: no Wi-Fi, no lamp and no account. What they would answer
is handed in. Taking over a real Godox lamp cannot be tested without resetting
it, so its library is played as well, step by step in the order it asks for.

    python3 tests/test_welcome.py
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QPushButton

app = QApplication.instance() or QApplication([])

import booth.backend as backend_module
from booth.choices import from_config
from booth.hardware import godox_pairing, wifi
from booth.hardware.light import NoLight
from booth.later import wait_for_writes
from booth.ui import guest, scan, shot, theme, welcome, window
from booth.ui.controls import MenuRow

theme.load_fonts()
work = Path(tempfile.mkdtemp(prefix="welcome-"))
checks = 0


def finish(code: int) -> None:
    sys.stdout.flush()
    shutil.rmtree(work, ignore_errors=True)
    os._exit(code)


def check(true: bool, what: str) -> None:
    global checks
    checks += 1
    print(("  ok   " if true else "  FEHLER ") + what)
    if not true:
        finish(1)


# Whatever goes wrong inside a button or a thread is only printed otherwise.
wrong: list[str] = []


def went_wrong(*exc) -> None:
    wrong.append("".join(traceback.format_exception(*exc)))
    print(wrong[-1], file=sys.stderr)


sys.excepthook = went_wrong
threading.excepthook = lambda args: went_wrong(args.exc_type, args.exc_value, args.exc_traceback)

# Whoever moves the screen waits for no file and for no other program.
waited: list[str] = []


def heard(event: str, args: tuple) -> None:
    if event not in ("open", "subprocess.Popen") \
            or threading.current_thread() is not threading.main_thread() \
            or (event == "open" and not str(args[0]).startswith(str(work))):
        return
    # Frame by frame: `traceback` would open the sources, and be heard itself.
    calls, frame = [], sys._getframe(1)
    while frame is not None:
        name = frame.f_code.co_filename
        if name.endswith(("ui/welcome.py", "ui/networks.py")):
            calls.append(f"{Path(name).name}:{frame.f_lineno}")
        frame = frame.f_back
    if calls:
        waited.append(f"{event} {args[0]}: {' < '.join(calls)}")


# -- a new booth: the example configuration, and nothing else -------------------------
cfg = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
check(cfg["app"].get("first_start") is True, "eine neue Box beginnt mit dem Willkommen")
check(cfg["light"]["kind"] == "none", "und tut nicht so, als hätte sie schon eine Leuchte")
check(len(from_config(cfg["booth"]["guest_choices"])) == len(cfg["booth"]["guest_choices"]) > 1,
      "ein paar Vorlagen sind schon freigegeben")
cfg["app"].update(mock=True, capture_dir=str(work / "captures"))
(work / "captures").mkdir()
if (ROOT / "captures" / "layouts").is_dir():
    shutil.copytree(ROOT / "captures" / "layouts", work / "captures" / "layouts")
stored = work / "config.json"
stored.write_text(json.dumps(cfg), encoding="utf-8")

journal, event_log = backend_module.Journal, backend_module.EventLog
backend_module.Journal = lambda _path: journal(work / "booth.db")
backend_module.EventLog = lambda _path: event_log(work / "events.log")
printers: list[str] = []
backend_module.printer_setup.autoselect = lambda current="": {
    "printer": printers[0] if printers else current, "changed": bool(printers), "found": [],
    "note": "SELPHY erkannt und eingerichtet"}
guest.GuestScreen._status_loop = lambda self: None
scan.ScanScreen._try_once = lambda self: None
shot.COUNTDOWN_S = {"photo": 0, "calibrate": 0}

# The Wi-Fi of a flat, and what it is asked.
air = {"ssid": "", "asked": []}
wifi.device = lambda: "wlan0"
wifi.radio_on = lambda: False
wifi.set_radio = lambda on: air["asked"].append(("radio", on))
wifi.networks = lambda rescan=True: [
    {"ssid": name, "signal": 80, "secure": name != "Café", "saved": False,
     "active": name == air["ssid"]} for name in ("Zuhause", "Café")]
wifi.status = lambda: {"available": True, "radio": True, "connected": bool(air["ssid"]),
                       "ssid": air["ssid"]}


def connect(ssid: str, password: str | None) -> dict:
    air["asked"].append((ssid, password))
    if password != "geheim123":
        return {"ok": False, "error": "Das Passwort stimmt nicht."}
    air["ssid"] = ssid
    return {"ok": True}


wifi.connect = connect

backend = backend_module.build_backend(stored)
win = window.MainWindow(backend)
win.resize(theme.STAGE_W, theme.STAGE_H)
win.show()
w = win.welcome
sys.addaudithook(heard)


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


def tap(widget, at: QPointF | None = None) -> None:
    """A finger. It reaches the widgets as a mouse, so that is what is sent."""
    at = QPointF(widget.rect().center()) if at is None else at
    for kind, held in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                       (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        app.sendEvent(widget, QMouseEvent(kind, at, widget.mapToGlobal(at),
                                          Qt.MouseButton.LeftButton, held,
                                          Qt.KeyboardModifier.NoModifier))
    turn()


def press(text: str) -> None:
    """Tap the button with these words on it."""
    turn()
    tap(next(b for b in w.side.findChildren(QPushButton) if b.text() == text and b.isVisible()))


def row(title: str) -> MenuRow | None:
    turn()
    return next((r for r in w.side.findChildren(MenuRow) if r.title == title), None)


def type_pin(digits: str) -> None:
    for digit in digits:
        tap(w.pad, w.pad.key_rects[digit].center())
    until(lambda: not w.page == "pin" or not w.pad.entered, 2)


def on_disk() -> dict:
    wait_for_writes()
    return json.loads(stored.read_text(encoding="utf-8"))


# -- the first page --------------------------------------------------------------------
turn()
check(w is not None and w.isVisible() and w.page == "hello", "sie liegt über dem Startbildschirm")
check(not backend.guests_allowed.is_set(), "solange löst kein Knopf ein Foto aus")
check(w.next.isVisible() and w.next.label == "Los geht's" and not w.back.isVisible(),
      "von der ersten Seite geht es nur nach vorn")

# -- Wi-Fi -----------------------------------------------------------------------------
tap(w.next)
check(until(lambda: row("Zuhause") is not None), "die Netze stehen von selbst da")
check(("radio", True) in air["asked"], "ein ausgeschaltetes WLAN schaltet sie vorher ein")
check(w.next.label == "Überspringen", "ohne Netz geht es auch weiter")
tap(row("Zuhause"))
check(w.keyboard.isVisible(), "ein gesichertes Netz fragt nach dem Passwort")
w.keyboard.text = "falsch1234"
w.keyboard._finish(True)
check(until(lambda: "stimmt nicht" in w.wifi.says.text()) and "wifi" not in w.done,
      "ein falsches Passwort sagt, woran es liegt")
tap(row("Zuhause"))
w.keyboard.text = "geheim123"
w.keyboard._finish(True)
check(until(lambda: "wifi" in w.done) and air["asked"][-1] == ("Zuhause", "geheim123"),
      "das richtige verbindet")
check(w.next.label == "Weiter", "und der Knopf heißt „Weiter“")

# -- the PIN ---------------------------------------------------------------------------
tap(w.next)
check(w.page == "pin" and not w.next.isVisible(), "die PIN lässt sich nicht überspringen")
type_pin("1234")
check(w.pad.wrong and backend.auth.pin == "1234" and "pin" not in w.done,
      "1234 nimmt sie nicht an")
type_pin("2580")
type_pin("2581")
check(w.pad.wrong and "pin" not in w.done, "zwei verschiedene auch nicht")
type_pin("2580")
check(not w.pad.wrong and "pin" not in w.done, "nach der ersten fragt sie noch einmal")
type_pin("2580")
check(until(lambda: w.page == "eventpics"), "zweimal dieselbe, und es geht von selbst weiter")
check(on_disk()["booth"]["pin"] == "2580", "sie steht in den Einstellungen")
check(oct(stored.stat().st_mode & 0o777) == "0o600", "und nur die Box selbst darf sie lesen")
check(on_disk()["app"]["first_start"] is True, "fertig ist die Box damit noch nicht")

# -- the gallery -----------------------------------------------------------------------
account = {"ok": False, "error": "Keine Verbindung zu event.pics"}
backend.eventpics_events = lambda: account


def type_key() -> None:
    press("Schlüssel eintippen")
    w.keyboard.text = " schluessel-aus-der-app "
    w.keyboard._finish(True)


type_key()
check(until(lambda: "Keine Verbindung" in w.key_state.words.text()),
      "ohne Verbindung sagt EventPics das")
check(on_disk()["eventpics"]["api_key"] == "schluessel-aus-der-app", "der Schlüssel bleibt trotzdem")
check(on_disk()["eventpics"]["enabled"] is False, "eingeschaltet wird erst mit einem Event")
account = {"ok": True, "events": [{"linkId": "a1", "title": "Hochzeit", "albums": []}]}
w._code_found({"ok": True, "purpose": "eventpics"})
check(until(lambda: "eventpics" in w.done), "gibt es nur ein Event, ist es das")
account["events"].append({"linkId": "b2", "title": "Geburtstag", "albums": []})
w._code_found({"ok": True, "purpose": "eventpics"})
check(until(lambda: w.chooser.isVisible()) and "eventpics" not in w.done,
      "bei zweien fragt sie, welches")
w.chooser._pick("b2")
turn()
gallery = on_disk()["eventpics"]
check((gallery["enabled"], gallery["link_id"], gallery["event_title"]) ==
      (True, "b2", "Geburtstag") and w.next.label == "Weiter", "und merkt sich die Antwort")
press("Anderes Event")
check(w.chooser.isVisible(), "das lässt sich gleich noch ändern")
w.chooser._pick(None)

# -- the lamp --------------------------------------------------------------------------
tap(w.next)
signs: list[float] = []
backend.session._set_light = signs.append
backend_module.time = SimpleNamespace(**{**vars(time), "sleep": lambda _s: None})
tap(row("Selbstgebaute LED-Fläche"))
check(until(lambda: len(signs) == 2) and signs[0] > signs[1], "die gewählte Leuchte gibt ein Zeichen")
check(on_disk()["light"]["kind"] == "pwm" and "lamp" in w.done, "und ist gemerkt")
tap(w.back)
check(w.page == "lamp" and row("Selbstgebaute LED-Fläche") is not None,
      "„Zurück“ führt zuerst wieder zur Auswahl")
w.done.discard("lamp")

turns = threading.Event()
answers = [godox_pairing.PairingError("Keine Leuchte gefunden."), "AA:BB:CC:DD:EE:FF"]


def pair(_base, _state, say) -> str:
    say("Die Leuchte wird gesucht …")
    turns.wait(8)
    turns.clear()
    answer = answers.pop(0)
    if isinstance(answer, Exception):
        raise answer
    return answer


class Paired(NoLight):
    kind = "godox"


real_pair, godox_pairing.pair = godox_pairing.pair, pair
real_light = backend_module.create_light
backend_module.create_light = lambda config, gpio: (
    Paired(config) if config.section("light")["kind"] == "godox" else real_light(config, gpio))
tap(row("Godox-Leuchte mit Bluetooth"))
press("Leuchte verbinden")
check(until(lambda: "gesucht" in w.lamp_state.words.text()), "beim Verbinden sagt sie, was sie tut")
check(not w.back.isVisible() and not w.next.isVisible() and not w.pair_btn.isEnabled(),
      "solange geht es weder vor noch zurück")
turns.set()
check(until(lambda: "Keine Leuchte" in w.lamp_state.words.text()) and "lamp" not in w.done,
      "findet sie keine, steht das da")
check(w.pair_btn.isEnabled() and w.next.label == "Überspringen" and
      on_disk()["light"]["kind"] == "pwm", "und alles ist wie vorher")
press("Leuchte verbinden")
turns.set()
check(until(lambda: "lamp" in w.done) and w.next.label == "Weiter", "der zweite Versuch klappt")
light = on_disk()["light"]
check((light["kind"], light["address"]) == ("godox", "AA:BB:CC:DD:EE:FF"),
      "die Leuchte steht in den Einstellungen")
godox_pairing.pair = real_pair

# -- the measuring ----------------------------------------------------------------------
tap(w.next)
check(w.page == "calibrate" and win.guest.preview.parent() is not win.guest,
      "beim Einmessen steht das Livebild da")
backend.calibrate = lambda tune_light=True: {"ok": False, "error": "Zu dunkel"}
press("Einmessen")
tap(w.shot.go)
check(until(lambda: w.shot.close_btn.isVisible()), "geht es schief, kann man es schließen")
tap(w.shot.close_btn)
check("calibrate" not in w.done and w.next.label == "Überspringen", "und der Schritt bleibt offen")


def calibrate(tune_light: bool = True) -> dict:
    backend.config.section("camera")["measured"] = {
        "exposure_time_us": 10000, "analogue_gain": 2.0, "exposure_bias_ev": 0.0,
        "colour_gain_red": 1.8, "colour_gain_blue": 1.6, "lens_position": 1.0, "light": 0.4}
    return {"ok": True, "exposure": {"lux": 100.0, "exposure_time_us": 10000,
                                     "analogue_gain": 2.0},
            "white_balance": {"colour_gain_red": 1.8, "colour_gain_blue": 1.6},
            "focus": {"ok": True, "lens_position": 1.0}}


backend.calibrate = calibrate
press("Einmessen")
tap(w.shot.go)
check(until(lambda: w.shot.close_btn.isVisible()), "beim zweiten Mal gelingt es")
tap(w.shot.close_btn)
check("calibrate" in w.done and w.next.label == "Weiter", "und der Schritt ist erledigt")
win.guest.camera_lost = lambda: True
w.go("calibrate")
turn()                                      # the page before goes away with this
check(win.guest.preview.parent() is win.guest
      and not any(b.isVisible() for b in w.side.findChildren(QPushButton)),
      "ohne Kamera gibt es nichts einzumessen, nur den Hinweis auf das Kabel")
del win.guest.camera_lost

# -- the last page ----------------------------------------------------------------------
welcome.LOOK_MS = 50
state = {"printer_ok": False, "printer": {}, "network": {"up": True, "kind": "LAN"}, "usb": {}}
backend.status = lambda: dict(state)
tap(w.next)
check(win.guest.preview.parent() is win.guest, "das Livebild ist wieder beim Startbildschirm")
check(until(lambda: "Noch kein Drucker" in w.states["printer"].words.text()),
      "die letzte Seite sagt, was noch fehlt")
printers.append("SELPHY")
check(until(lambda: on_disk()["printer"]["name"] == "SELPHY"),
      "einen Drucker, der jetzt eingeschaltet wird, findet sie noch")
state.update(printer_ok=True, printer={"ready": True, "queue": "SELPHY"})
check(until(lambda: "SELPHY" in w.states["printer"].words.text()), "und zeigt ihn gleich")

# -- the plug is pulled just before the end -----------------------------------------------
check(on_disk()["app"]["first_start"] is True, "ohne den letzten Knopf kommt sie wieder")
win.welcome = None
w.hide()
win.open_welcome()
w = win.welcome
check(w.done == {"pin", "eventpics", "lamp", "calibrate"},
      "was schon erledigt war, weiß sie dann noch")
tap(w.next)
tap(w.next)
check(w.page == "pin" and w.next.isVisible(), "auch die PIN muss niemand noch einmal eintippen")

# -- the PIN is forgotten: a folder on the card has set it back, see autostart/card.sh ----
backend.config.section("booth")["pin"] = "1234"
w.open()
check(w.done == {"eventpics", "lamp", "calibrate"}, "ist die PIN vergessen, fehlt nur sie")
w.go("pin")
check(not w.next.isVisible(), "und eine neue muss sein")
type_pin("9731")
type_pin("9731")
check(until(lambda: w.page == "eventpics") and on_disk()["booth"]["pin"] == "9731",
      "danach gilt die neue")

# -- and the party can begin --------------------------------------------------------------
w.go("ready")
turns.clear()
backend.status = lambda: (turns.wait(8), dict(state))[1]
w._ask_state()
tap(w.next)
check(win.welcome is None and backend.guests_allowed.is_set() and win.guest.isVisible(),
      "„Fotobox starten“ öffnet den Startbildschirm")
check(on_disk()["app"]["first_start"] is False, "und das Willkommen kommt nicht wieder")
turns.set()
until(lambda: False, 0.3)
check(not wrong, "eine Antwort, die zu spät kommt, stört niemanden")
second = window.MainWindow(backend)
check(second.welcome is None, "beim nächsten Einschalten ist sie gleich bereit")

# The screen of the booth has 1200 lines and the stage 1080.
def edge(x: int) -> list[str]:
    app.processEvents()
    shown = second.grab().toImage()
    return [shown.pixelColor(x, y).name() for y in (5, 100, 1195)]


second.resize(theme.STAGE_W, 1200)
second.show()
second.open_welcome()
check(edge(20) == [theme.INK_2.name()] * 3 and edge(900) == [theme.INK.name()] * 3,
      "die Spalte links reicht bis an den Rand des Bildschirms")
check(edge(welcome.LEFT_W - 1) == [theme.LINE.name()] * 3
      and edge(welcome.LEFT_W - 2) == [theme.INK_2.name()] * 3,
      "und ihre Linie läuft ohne Versatz durch")
second.welcome.scan.show()
check(edge(20)[0] == theme.INK.name(), "aber nicht hinter dem großen Livebild")
second.welcome.scan.hide()
check(edge(20) == [theme.INK_2.name()] * 3, "danach ist sie wieder da")
second._welcomed()
check(edge(20)[0] == theme.INK.name(), "und am Startbildschirm gibt es sie nicht mehr")
second.hide()
check(not waited, "keine Seite wartet auf eine Datei oder ein Programm" +
      "".join(f"\n         {line}" for line in waited[:5]))


# -- taking over a Godox lamp, with its library played ------------------------------------
@dataclasses.dataclass
class State:
    network_key: str
    app_key: str = "00" * 16
    device_address: str = ""
    sequence_number: int = 1

    def to_json(self) -> str:
        return json.dumps(dataclasses.asdict(self))


def lamp(name: str, rssi: int, godox: bool = True) -> SimpleNamespace:
    return SimpleNamespace(name=name, address=name, rssi=rssi, likely_godox=godox)


class Air:
    """What is in the air, and everything that was done with it."""

    def __init__(self, found, trouble=()) -> None:
        self.found, self.trouble, self.did = found, list(trouble), []

    def library(self, _base) -> SimpleNamespace:
        air = self

        class Scanner:
            @staticmethod
            async def discover(**asked):
                air.did.append(("discover", asked["service_uuids"]))
                return {}

            @staticmethod
            async def find_device_by_address(address, timeout):
                air.did.append(("find", address))
                return None if air.trouble and air.trouble.pop(0) == "gone" else address

        async def scan(*, timeout, discover):
            await discover(timeout=timeout, return_adv=True)
            return air.found

        class Provisioning:
            def __init__(self, address, net_key, **_more) -> None:
                self.address, self.key = address, net_key

            async def run(self) -> State:
                air.did.append(("provision", self.address))
                return State(self.key.hex())

        class Configuring:
            def __init__(self, address, state) -> None:
                self.address, self.final_state = address, state

            async def run(self) -> State:
                self.final_state = dataclasses.replace(
                    self.final_state, sequence_number=self.final_state.sequence_number + 1)
                air.did.append(("bind", self.address))
                if air.trouble and air.trouble.pop(0) == "broken":
                    raise OSError("the lamp hung up")
                return dataclasses.replace(
                    self.final_state, sequence_number=self.final_state.sequence_number + 1)

        return SimpleNamespace(BleakScanner=Scanner, ConfigSession=Configuring,
                               ProvisioningSession=Provisioning, scan=scan, UNOWNED="1827")


keys = work / "godox-mesh-state.json"
said: list[str] = []


def paired(found, trouble=()) -> tuple[Air, str]:
    """What was done, and the address or what went wrong."""
    around = Air(found, trouble)
    godox_pairing._library = around.library
    godox_pairing._forget = lambda address: around.did.append(("forget", address))
    try:
        return around, godox_pairing.pair(ROOT, keys, said.append)
    except godox_pairing.PairingError as exc:
        return around, f"Fehler: {exc}"


around, got = paired([lamp("bulb", -20, godox=False)])
check(got.startswith("Fehler: Keine Leuchte") and ("provision", "bulb") not in around.did,
      "die Glühbirne vom Nachbarn lässt sie in Ruhe")
check(not keys.exists(), "und schreibt keine Schlüssel")
around, got = paired([lamp("far", -80), lamp("near", -40), lamp("bulb", -20, godox=False)])
check(got == "near", "von zwei Leuchten nimmt sie die nähere")
check(around.did == [("discover", ["1827"]), ("provision", "near"), ("find", "near"),
                     ("bind", "near")], "suchen, übernehmen, wiederfinden, Schlüssel übergeben")
first = json.loads(keys.read_text(encoding="utf-8"))
check(first["app_key"] != "00" * 16 and first["device_address"] == "near" and
      first["sequence_number"] == 3, "in der Datei stehen die neuen Schlüssel")
check(oct(keys.stat().st_mode & 0o777) == "0o600", "und nur dieser Benutzer darf sie lesen")
check(len(said) >= 3 and all(text.endswith("…") for text in said), "dabei sagt sie, was sie tut")

around, got = paired([lamp("near", -40)], ["", "broken", "gone", "", ""])
second_keys = json.loads(keys.read_text(encoding="utf-8"))
check(got == "near" and around.did.count(("forget", "near")) == 2,
      "legt die Leuchte auf, versucht sie es noch einmal")
check(second_keys["sequence_number"] == 4, "und zählt dabei weiter, sonst hört die Leuchte weg")
check(json.loads(keys.with_name(keys.name + ".previous").read_text(encoding="utf-8")) == first,
      "die alten Schlüssel liegen noch daneben")
around, got = paired([lamp("near", -40)], ["gone"] * 9)
check(got.startswith("Fehler: Die Leuchte hat sich nicht zurückgemeldet") and
      json.loads(keys.read_text(encoding="utf-8")) == second_keys,
      "gelingt es nie, bleiben die Schlüssel, wie sie waren")
godox_pairing.LIMIT_S = 0.05
real_scan = Air([]).library(ROOT)
real_scan.scan = lambda **_more: asyncio.sleep(5)
godox_pairing._library = lambda _base: real_scan
try:
    godox_pairing.pair(ROOT, keys, said.append)
    got = ""
except godox_pairing.PairingError as exc:
    got = str(exc)
check("antwortet nicht" in got, "und wenn Bluetooth hängt, hört sie irgendwann auf")

check(not wrong, "kein Fehler blieb unbemerkt" + "".join("\n" + text for text in wrong[:3]))
print(f"\n{checks} Prüfungen, alle bestanden.")
finish(0)
