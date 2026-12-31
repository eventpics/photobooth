"""Where the photographs are: on the USB stick, and nowhere else.

They belong to the people at the party. Nothing of them stays on the memory
card, nothing stays in the memory of the box, and nothing of one party turns
up at the next. This goes through the evenings where that could go wrong, with
a booth that has no camera, no printer and folders for sticks:

    python3 tests/test_storage.py
"""
from __future__ import annotations

import errno
import json
import logging
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from collections import namedtuple
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
logging.disable(logging.CRITICAL)

import booth.backend as backend_module  # noqa: E402
import booth.usb as usb_module  # noqa: E402
from booth.eventpics import EventPicsError  # noqa: E402
from booth.later import wait_for_writes  # noqa: E402

checks = 0
work = Path(tempfile.mkdtemp(prefix="storage-"))
card, memory = work / "captures", work / "memory"
sticks = {name: work / f"stick-{name}" for name in ("one", "two", "three")}
away = work / "drawer"                  # where a stick is that is not plugged in
away.mkdir()

cfg = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
cfg["app"].update(mock=True, first_start=False, capture_dir=str(card), work_dir=str(memory))
cfg["usb"]["search_paths"] = [str(path) for path in sticks.values()]
cfg["booth"].update(countdown_s=1, event_title="Emma & Liam", printing_enabled=True,
                    guest_choices=[{"design": "theme-disco", "layout": "single_caption"},
                                   {"design": "sand", "layout": "grid3_text"},
                                   {"design": "", "layout": "single"}])
card.mkdir()
if (ROOT / "captures" / "layouts").is_dir():
    shutil.copytree(ROOT / "captures" / "layouts", card / "layouts")
stored = work / "config.json"
stored.write_text(json.dumps(cfg), encoding="utf-8")
backend_module.printer_setup.autoselect = lambda current="": {
    "printer": current, "changed": False, "found": [], "note": ""}
backend_module.Backend.SPARE_S = 0.3


def check(true: bool, what: str) -> None:
    global checks
    checks += 1
    print(("  ok   " if true else "  FEHLER ") + what, flush=True)
    if not true:
        sys.exit(1)


def until(true, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        backend._look_at_stick()        # what the screen does every three seconds
        if true():
            return True
        time.sleep(0.05)
    return bool(true())


def plug(name: str) -> None:
    kept = away / name
    kept.rename(sticks[name]) if kept.exists() else sticks[name].mkdir()
    backend._look_at_stick()


def pull(name: str) -> None:
    sticks[name].rename(away / name)
    backend._look_at_stick()


def photographs(folder: Path) -> list[str]:
    """The names of all pictures in there, but not what the booth has drawn itself."""
    return sorted(path.name for path in folder.rglob("*")
                  if path.is_file() and path.suffix in (".jpg", ".part")
                  and not {"layouts", "beispiele"} & set(path.relative_to(folder).parts))


def on(name: str) -> list[str]:
    there = sticks[name] if sticks[name].exists() else away / name
    return photographs(there) if there.exists() else []


def strip() -> list[str]:
    """The last pictures on the start screen, as GuestScreen._read_gallery finds them."""
    return [name for name in session.recent(6) if backend.picture(name)]


def said() -> str:
    return " / ".join(each["text"] for each in backend.events.recent(12))


def begin(design: str) -> None:
    session.choose_layout(next(c.id for c in session.available_choices() if c.design == design))
    began = session.start()
    assert began["ok"], began


def series(design: str = "theme-disco") -> list[str]:
    """Guests who take a picture and keep it. Returns the names of its files."""
    begin(design)
    while not until(lambda: session.state in ("await", "review"), 20) or session.state == "await":
        assert session.state == "await", session.error
        session.next_shot()
        until(lambda: session.state != "await")
    names = [path.name for path in (*session.shot_paths, session.result_path)]
    session.keep()
    until(session.settled)
    return names


def leave() -> None:
    """The guests are gone, the next ones may come."""
    session.cancel()


def booth(name: str = "booth"):
    """The program, started. Its journal is kept from one start to the next."""
    (work / name).mkdir(exist_ok=True)
    fresh = backend_module.build_backend(stored, data_dir=work / name)
    # Switched on only now, so that nothing ever goes to the real one.
    fresh.eventpics.upload = gallery.take
    fresh.config.section("eventpics").update(enabled=EVENT != "", api_key="epk_nur-ein-test",
                                             link_id=EVENT)
    return fresh, fresh.session


class Gallery:
    """Takes pictures, or does not."""

    def __init__(self) -> None:
        self.online = True
        self.got: list[tuple[str, str, float]] = []         # name, event, time taken
        self.places: list[Path] = []

    def take(self, path: Path, event: str, taken: float) -> None:
        if not self.online:
            raise EventPicsError("Keine Verbindung")
        self.got.append((path.name, event, taken))
        self.places.append(path.parent)

    @property
    def names(self) -> list[str]:
        return [name for name, _, _ in self.got]


EVENT = ""
gallery = Gallery()
backend, session = booth()

# -- no stick, no pictures -------------------------------------------------------------
backend._look_at_stick()
check(session.start() == {"ok": False, "error": "Ohne USB-Stick keine Aufnahme"},
      "ohne Stick macht die Box keine Aufnahme")
plug("one")
check("USB-Stick angesteckt" in said(), "mit einem geht es sofort weiter")

# -- a picture that is kept ------------------------------------------------------------
first = series()
showing = session.result_path
check(until(lambda: not backend.unsaved) and on("one") == sorted(first),
      "ein behaltenes Bild ist auf dem Stick, die Aufnahme und das Blatt")
check((sticks["one"] / "Fotobox/Bilder" / showing.name).read_bytes() == showing.read_bytes(),
      "es ist dort bis zum letzten Byte dasselbe")
time.sleep(0.5)
until(lambda: False, 0.5)
check(showing.exists(), "solange es am Bildschirm steht, ist es auch noch im Arbeitsspeicher")
leave()
check(until(lambda: not photographs(memory)), "danach nicht mehr")
check(photographs(card) == [], "auf der Speicherkarte war und ist keines")
check(strip() == [first[-1]] and sticks["one"] in backend.picture(first[-1]).parents,
      "die Bildleiste zeigt es vom Stick")

borderless = series("")
leave()
check(until(lambda: not photographs(memory)) and len(on("one")) == 3
      and borderless[-1] in on("one") and borderless[0] not in on("one"),
      "ein randloses Bild liegt nur einmal dort, und nichts davon bleibt in der Box")

# -- a picture nobody wants ------------------------------------------------------------
before = on("one")
begin("theme-disco")
until(lambda: session.state == "review", 20)
session.discard()
check(until(lambda: not photographs(memory)) and on("one") == before,
      "ein verworfenes Bild ist nirgends mehr")

begin("sand")
until(lambda: session.state == "await", 20)
session.redo_last()
until(lambda: session.state == "await" and session.shot_paths, 20)
session.abort()
check(until(lambda: session.state == "idle" and not photographs(memory)) and on("one") == before,
      "von einer abgebrochenen Serie bleibt nichts, auch nicht von der wiederholten Aufnahme")

tried = session.test_shot(1)
check(tried["ok"] and tried["path"].parent == memory and on("one") == before,
      "ein Testfoto kommt weder auf die Karte noch auf den Stick")
until(lambda: False, 0.8)
check(tried["path"].exists(), "es bleibt, solange es jemand ansieht")
session.test_path = None
check(until(lambda: not photographs(memory)), "und ist dann weg")

(memory / "capture-19990101-000000-000.jpg").write_bytes(b"left behind by a crash")
check(until(lambda: not photographs(memory)), "auch was ein Absturz zurücklässt, verschwindet")

# -- the stick is pulled out too early -------------------------------------------------
begin("sand")
while not until(lambda: session.state in ("await", "review"), 20) or session.state == "await":
    session.next_shot()
    until(lambda: session.state != "await")
late = [path.name for path in (*session.shot_paths, session.result_path)]
pull("one")
session.keep()
check(until(lambda: backend.unsaved == 4) and backend.stranded() == 4,
      "ist der Stick weg, bevor die Bilder darauf sind, weiß die Box, wie viele fehlen")
leave()
until(lambda: False, 0.8)
check(photographs(memory) == sorted(late) and not backend.wait_for_stick(5),
      "sie warten im Arbeitsspeicher")
check(strip() == [late[-1], *reversed(late[:-1])],
      "was auf dem Stick ist, zeigt auch die Bildleiste nicht mehr")
plug("one")
check(until(lambda: not photographs(memory)) and set(late) <= set(on("one"))
      and backend.stranded() == 0, "steckt er wieder, sind sie gleich darauf")
check(strip() == [late[-1], *reversed(late[:-1]), borderless[-1], first[-1]],
      "und die Bildleiste zeigt wieder alle, die neuesten zuerst")

# -- the stick is full, or takes nothing -----------------------------------------------
usage = shutil.disk_usage
Usage = namedtuple("Usage", "total used free")
usb_module.shutil.disk_usage = lambda _path: Usage(16e9, 16e9 - 5e7, 5e7)
backend._look_at_stick()
check(session.start()["error"] == "Der USB-Stick ist voll" and "voll" in said(),
      "auf einen vollen Stick macht die Box keine Aufnahme mehr")
usb_module.shutil.disk_usage = usage
backend._look_at_stick()

replace, usb_module.os.replace = usb_module.os.replace, None


def no_room(*_: object) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


usb_module.os.replace = no_room
half = series()
leave()
check(until(lambda: backend.usb.stuck)
      and session.start()["error"] == "Der USB-Stick nimmt keine Bilder an",
      "nimmt der Stick das letzte Bild nicht, macht die Box kein weiteres")
check("Er ist voll." in said(), "in den Meldungen steht der Grund")
pull("one")
usb_module.os.replace = replace
plug("two")
check(until(lambda: not photographs(memory)) and on("two") == sorted(half)
      and not set(half) & set(on("one")), "ein leerer Stick bekommt es sofort")
check(session.stick_trouble() == "", "und die Box macht wieder Bilder")

holds, usb_module._holds = usb_module._holds, lambda *_: False
lying = series()
leave()
check(until(lambda: backend.usb.stuck) and not set(lying) & set(on("two")),
      "ein Stick, der etwas anderes speichert als die Box schreibt, fällt auf")
usb_module._holds = holds
check(until(lambda: set(lying) <= set(on("two"))) and not backend.usb.stuck,
      "das Bild ist deshalb nicht verloren")

for contents, where in ((b"one", "same.jpg"), (b"two", "same-2.jpg"), (b"two", "same-2.jpg")):
    (work / "same.jpg").write_bytes(contents)
    place = sticks["two"] / backend.usb.put(work / "same.jpg", "result")[1]
    assert place.name == where and place.read_bytes() == contents, place
check(True, "ein Bild mit demselben Namen wird nie überschrieben, und keines ist doppelt")
for each in ("same.jpg", "same-2.jpg"):
    (sticks["two"] / "Fotobox/Bilder" / each).unlink()

mount = backend.usb.here().mount
pull("two")
try:
    backend.usb._put(b"a picture", "late.jpg", "result", mount, 0)
    check(False, "der Stick ist weg")
except FileNotFoundError:
    check(not mount.exists(), "ist er im letzten Moment weg, entsteht dafür kein Ordner auf der Karte")
plug("two")


def worn_out(*_: object, **__: object) -> None:
    raise sqlite3.OperationalError("attempt to write a readonly database")


backend.journal.add_all = worn_out
unlisted = series()
leave()
del backend.journal.add_all
check(until(lambda: not photographs(memory)) and set(unlisted) <= set(on("two"))
      and "Speicherkarte nimmt nichts mehr an" in said(),
      "macht die Speicherkarte schlapp, kommen die Bilder trotzdem auf den Stick")

# -- printing --------------------------------------------------------------------------
printed: list[Path] = []
backend.printer_ok = lambda: True
backend_module.printer_mod.queue = lambda: []
backend_module.printer_mod.print_file = lambda path, **_: printed.append(path) or {}
check(backend.print_picture(half[-1])["ok"] and printed[0].read_bytes()
      and sticks["two"] in printed[0].parents, "gedruckt wird vom Stick")
check(not backend.print_picture(first[-1])["ok"],
      "ein Bild auf einem anderen Stick lässt sich nicht mehr drucken")

# -- the next party --------------------------------------------------------------------
until(lambda: not photographs(memory))
pull("two")
plug("three")
check(strip() == [] and on("three") == [],
      "am nächsten Stick ist kein Bild vom letzten Fest, und die Bildleiste ist leer")
EVENT = "saturday"
backend.config.section("eventpics").update(enabled=True, link_id=EVENT)
gallery.online = False
offline = series("sand")
leave()
check(until(lambda: not photographs(memory)) and set(on("three")) == set(offline),
      "ohne Internet sind die Bilder trotzdem nur auf dem Stick")
stats = backend.journal.stats("eventpics")
check(stats["pending"] == 4 and gallery.got == [], "und warten dort auf die Galerie")
pull("three")
check(backend.journal.stats("eventpics")["pending"] == 0
      and backend.journal.elsewhere("eventpics", "saturday") == 4
      and backend.journal.elsewhere("eventpics", "sunday") == 0,
      "ohne ihren Stick zählen sie nicht, aber die Box weiß noch von ihnen")

backend.config.section("eventpics")["link_id"] = "sunday"
gallery.online = True
plug("one")
known = set(on("one"))
sunday = series()
check(until(lambda: gallery.names == sunday), "das nächste Fest wartet nicht auf sie")
leave()
check({event for _, event, _ in gallery.got} == {"sunday/"}
      and set(on("one")) - known == set(sunday),
      "in seine Galerie und auf seinen Stick kommt nur, was dort aufgenommen wurde")
pull("one")
plug("three")
check(until(lambda: len(gallery.got) == 6) and gallery.names[2:] == offline
      and {event for _, event, _ in gallery.got[2:]} == {"saturday/"},
      "steckt der Stick vom Samstag wieder, gehen seine Bilder in ihre eigene Galerie")
taken = [at for _, _, at in gallery.got[2:]]
check(taken == sorted(taken) and time.time() - 120 < taken[0] < time.time()
      and {place.parent.parent for place in gallery.places[2:]} == {sticks["three"]},
      "vom Stick, in der richtigen Reihenfolge und mit der Zeit der Aufnahme")

# -- switched off and on again ---------------------------------------------------------
gallery.online = False
check(backend.wait_for_stick(5), "zum Ausschalten ist alles auf dem Stick")
for each in backend.workers:
    each.stop()
    each.join(5)
shutil.rmtree(memory)
(card / "capture-old.jpg").write_bytes(b"from an earlier version")
backend.journal.add(card / "capture-old.jpg", "shot", ["usb", "eventpics"], target="friday/")
backend.journal.add(memory / "capture-lost.jpg", "shot", ["usb"], target="saturday/")
gallery.online = True
gallery.got.clear()
known = set(on("three"))
backend, session = booth()
check(until(lambda: not backend.journal.owed("usb")) and strip() == []
      and set(on("three")) == known,
      "nach dem Einschalten ist die Bildleiste leer, und kein altes Bild kommt auf den Stick")
check("capture-lost.jpg ist verloren" in said() and "capture-old.jpg" not in said(),
      "was beim Ausstecken noch nicht gespeichert war, steht in den Meldungen")
check(until(lambda: gallery.names == ["capture-old.jpg"]) and gallery.got[0][1] == "friday/",
      "was eine ältere Version noch hochladen wollte, geht in seine eigene Galerie")
(card / "capture-old.jpg").unlink()

# -- the program is started again in the middle of the evening -------------------------
backend.usb.poll_presence()
for each in backend.workers:
    each.stop()
    each.join(5)
(memory / "capture-kept.jpg").write_bytes(b"kept, and then it crashed")
backend.journal.add(memory / "capture-kept.jpg", "shot", ["usb"], target="saturday/")
backend, session = booth()
check(until(lambda: "capture-kept.jpg" in on("three") and not photographs(memory)),
      "stürzt das Programm ab, kommt ein behaltenes Bild danach auf den Stick")

# -- nobody plugs the stick in any more ------------------------------------------------
pull("three")
(memory / "capture-left.jpg").write_bytes(b"of a party that is over")
backend.journal.add(memory / "capture-left.jpg", "shot", ["usb"], target="saturday/")
until(lambda: False, 0.6)
check(photographs(memory) == ["capture-left.jpg"], "ein Bild wartet auf seinen Stick")
backend.usb._away_since -= backend_module.PARTY_S + 1
backend._look_at_stick()
check(until(lambda: not photographs(memory)) and "1 nicht gespeicherte" in said(),
      "nach sechs Stunden ist das Fest vorbei, und die Box löscht es")
plug("two")
until(lambda: False, 0.5)
check("capture-left.jpg" not in on("two"), "auf den Stick vom nächsten Fest kommt es nicht")

# -- and all in all --------------------------------------------------------------------
wait_for_writes()
check(photographs(card) == [] and photographs(memory) == [],
      "nach alldem ist weder auf der Karte noch im Arbeitsspeicher ein Bild")
halves = [str(path.relative_to(work)) for path in work.rglob("*.part*")]
check(not halves, "und nirgends ein halbes" + "".join(f", {each}" for each in halves))
backend.camera.stop()
shutil.rmtree(work, ignore_errors=True)
print(f"\n{checks} Prüfungen, alle bestanden.")
sys.stdout.flush()
threading.excepthook = lambda *_: None
import os  # noqa: E402

os._exit(0)
