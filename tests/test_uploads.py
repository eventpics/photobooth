"""The way of the pictures to the stick and into the gallery.

What happens without a network, for how long, and in which order everything
goes up afterwards. The clock is a made up one, so two days pass at once:

    python3 tests/test_uploads.py

Talks to nobody but itself: the last part runs against a small server on this
machine.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
logging.disable(logging.CRITICAL)

from booth import journal as journal_module  # noqa: E402
from booth.eventpics import (EventPicsError, EventPicsTarget, PictureRefused,  # noqa: E402
                             StorageFull)
from booth.journal import Journal  # noqa: E402
from booth.workers import Refused, SinkWorker  # noqa: E402

checks = 0
work = Path(tempfile.mkdtemp(prefix="uploads-"))


def check(true: bool, what: str) -> None:
    global checks
    checks += 1
    print(("  ok   " if true else "  FEHLER ") + what)
    if not true:
        sys.exit(1)


class Clock:
    now = 1_000_000.0

    def time(self) -> float:
        return self.now


class Gallery:
    """Takes pictures, or does not."""

    def __init__(self) -> None:
        self.got: list[str] = []
        self.tried: list[tuple[float, str]] = []
        self.online = True
        self.broken: set[str] = set()       # answered with an error every time
        self.refused: set[str] = set()      # not taken, and said so

    def take(self, path: Path, _item: dict) -> None:
        self.tried.append((clock.now, path.name))
        if not self.online:
            raise EventPicsError("Keine Verbindung")
        if path.name in self.refused:
            raise Refused("ist leer")
        if path.name in self.broken:
            raise EventPicsError("HTTP 500")
        self.got.append(path.name)


class Log(list):
    def add(self, text: str, level: str = "") -> None:
        self.append(text)


def evening(count: int, name: str) -> tuple[Journal, Gallery, SinkWorker, list[str], Log]:
    """A fresh journal with so many pictures, all of them waiting."""
    folder = work / name
    folder.mkdir()
    book, gallery, said = Journal(folder / "booth.db"), Gallery(), Log()
    names = [f"{i:02d}.jpg" for i in range(count)]
    for each in names:
        (folder / each).write_bytes(b"x")
        book.add(folder / each, "result", ["eventpics"], target="party/")
    return book, gallery, SinkWorker(book, "eventpics", gallery.take, events=said,
                                     label="EventPics", strict_order=True), names, said


def told(book: Journal) -> dict[str, str]:
    """What the screen hears about every picture. It has to be what the file says."""
    with book._look() as db:
        written = {Path(row["path"]).name: row["state"] for row in db.execute(
            "SELECT i.path, s.state FROM items i JOIN sink_state s ON s.item_id = i.id")}
    heard = {name: book.state_for(name, "eventpics") for name in book._numbers}
    if heard != {name: written[name] for name in heard}:
        check(False, f"die Anzeige hört {heard}, in der Datei steht {written}")
    return heard


def run(worker: SinkWorker, hours: float = 0.0) -> None:
    """Let the worker go on for so long, from one attempt straight to the next."""
    end = clock.now + hours * 3600
    while True:
        while worker.step():
            told(worker.journal)
        told(worker.journal)
        with worker.journal._open() as db:
            due = db.execute("SELECT MIN(not_before) FROM sink_state WHERE state != 'done' "
                             "AND not_before > ?", (clock.now,)).fetchone()[0]
        if due is None or due > end:
            clock.now = end
            return
        clock.now = due


clock = journal_module.time = Clock()

# -- in order --------------------------------------------------------------------------
book, gallery, worker, names, _ = evening(5, "order")
run(worker)
check(gallery.got == names and book.stats("eventpics")["done"] == 5,
      "mit Netz gehen alle hoch, die ältesten zuerst")

# -- two days without a network --------------------------------------------------------
book, gallery, worker, names, said = evening(20, "offline")
gallery.online = False
run(worker, hours=48)
stats = book.stats("eventpics")
check(stats["pending"] == 20 and stats["done"] == 0 and stats["failed"] == 0,
      "nach zwei Tagen ohne Netz ist kein Bild aufgegeben")
first = [at for at, name in gallery.tried if name == names[0]]
waits = [round(b - a) for a, b in zip(first, first[1:])]
check(waits[:7] == [5, 10, 20, 40, 80, 160, 300] and set(waits[6:]) == {300},
      "die Abstände werden länger: 5 s, 10 s, 20 s und so weiter bis 5 Minuten")
check(len(said) == 1 and "warten" in said[0], "in den Meldungen steht das einmal, nicht 600 Mal")
check(stats["waiting_for"] == "Keine Verbindung" and stats["last_error"] is None,
      "und die Einstellungen wissen, worauf die Bilder warten")
gallery.online = True
before = clock.now
book.wake("eventpics")
run(worker)
check(gallery.got == names and clock.now == before,
      "ist das Netz wieder da, gehen sofort alle hoch, die ältesten zuerst")
check("geht weiter" in said[1], "und auch das steht in den Meldungen")

book, gallery, worker, names, _ = evening(6, "slow")
gallery.online = False
run(worker, hours=2)
gallery.online = True
run(worker, hours=0.1)
check(gallery.got == names,
      "auch wenn niemand das Netz bemerkt: nach höchstens 5 Minuten geht alles hoch")

# -- a new picture does not overtake ---------------------------------------------------
book, gallery, worker, names, _ = evening(1, "late")
gallery.online = False
run(worker)
(work / "late" / "new.jpg").write_bytes(b"x")
book.add(work / "late" / "new.jpg", "result", ["eventpics"])
gallery.online = True
run(worker)
check(gallery.got == [], "ein neues Bild überholt ein wartendes nicht")
run(worker, hours=0.01)
check(gallery.got == [names[0], "new.jpg"], "es kommt danach")

# -- one picture that is not taken -----------------------------------------------------
book, gallery, worker, names, said = evening(5, "refused")
gallery.refused.add(names[1])
run(worker)
check(gallery.got == [names[0], *names[2:]], "ein Bild, das nicht angenommen wird, hält keins auf")
stats = book.stats("eventpics")
check(stats["failed"] == 1 and stats["last_error"] == "ist leer",
      "es gilt nicht als hochgeladen, und der Grund ist bekannt")
run(worker, hours=5)
check(5 <= len([1 for _, name in gallery.tried if name == names[1]]) <= 10
      and len([1 for text in said if "nimmt" in text]) == 1,
      "es wird weiter versucht, in größeren Abständen und mit nur einer Meldung")
gallery.refused.clear()
run(worker, hours=1.1)
check(gallery.got[-1] == names[1], "und geht hoch, sobald es angenommen wird")

# -- one picture that always fails, without a reason -----------------------------------
book, gallery, worker, names, _ = evening(6, "broken")
gallery.broken.add(names[0])
run(worker, hours=0.15)
check(gallery.got == [], "die ersten Minuten warten die anderen auf das älteste")
run(worker, hours=0.1)
check(gallery.got == names[1:], "dann hält es sie nicht länger auf, und sie bleiben in der Reihe")
gallery.broken.clear()
run(worker, hours=0.2)
check(gallery.got[-1] == names[0], "und das eine kommt nach")

# -- what the screen hears -------------------------------------------------------------
book, gallery, worker, names, _ = evening(4, "screen")
gallery.refused.add(names[0])
run(worker, hours=0.01)
gallery.online = False
(work / "screen" / "new.jpg").write_bytes(b"x")
book.add(work / "screen" / "new.jpg", "result", ["eventpics"])
run(worker)
check(told(book) == {names[0]: "failed", **dict.fromkeys(names[1:], "done"), "new.jpg": "pending"}
      and book.state_for("other.jpg", "eventpics") is None
      and book.state_for("new.jpg", "usb") is None,
      "die Anzeige erfährt von jedem Bild, wie weit es ist")
try:
    with book._open() as db:
        db.execute("UPDATE sink_state SET state='done'")
        book._changed.update({(5, "eventpics"): "done"})
        raise OSError("card full")
except OSError:
    pass
check(told(book)["new.jpg"] == "pending", "was nicht auf die Karte kam, hört sie auch nicht")


def busy(*_: object) -> None:
    raise AssertionError("waits for the memory card")


book._open = book._look = busy
check(book.state_for("new.jpg", "eventpics") == "pending",
      "und dafür wartet sie nie auf die Speicherkarte")

# -- the plug is pulled ----------------------------------------------------------------
book, gallery, worker, names, _ = evening(4, "restart")
gallery.online = False
run(worker, hours=3)
book.claim_next("eventpics", strict_order=True, after=1)      # cut off in the middle of one
again = Journal(work / "restart" / "booth.db")
again.start_over()
gallery.online = True
run(SinkWorker(again, "eventpics", gallery.take, strict_order=True))
check(gallery.got == names, "nach einem Neustart geht es sofort und in der Reihenfolge weiter")

# -- a journal from before -------------------------------------------------------------
old = work / "old.db"
with sqlite3.connect(old) as db:
    db.executescript("""
        CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL,
            kind TEXT NOT NULL, session TEXT, taken_at REAL, created REAL NOT NULL);
        CREATE TABLE sink_state (item_id INTEGER NOT NULL, sink TEXT NOT NULL,
            state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            not_before REAL NOT NULL DEFAULT 0, last_error TEXT, updated REAL NOT NULL,
            PRIMARY KEY (item_id, sink));""")
    for i, state in ((1, "done"), (2, "failed"), (3, "pending")):
        db.execute("INSERT INTO items VALUES (?,?,?,?,?,?)",
                   (i, str(work / "order" / names[i]), "shot", "", 0, 0))
        db.execute("INSERT INTO sink_state VALUES (?,?,?,?,?,?,?)",
                   (i, "eventpics", state, 3, 9e9, "x" if i == 2 else None, 0))
book, gallery = Journal(old), Gallery()
book.start_over()
run(SinkWorker(book, "eventpics", gallery.take, strict_order=True))
check(gallery.got == [names[2], names[3]], "die Liste einer älteren Version wird übernommen")

# -- the right gallery -----------------------------------------------------------------


class Config:
    data = {"eventpics": {"enabled": True, "api_key": "k", "link_id": "today", "album_id": "a1"}}

    def section(self, name: str) -> dict:
        return self.data.setdefault(name, {})


class Answers(EventPicsTarget):
    """Never leaves this machine."""

    def __init__(self) -> None:
        super().__init__(Config())
        self.asked: list[dict] = []
        self.answer = 200

    def _anfrage(self, url, *, method="GET", daten=None, kopf=None):
        if not url.endswith("/getuploadurl"):
            return 200, b""
        self.asked.append(json.loads(daten))
        if self.answer != 200:
            error = EventPicsError(f"HTTP {self.answer}")
            error.status = self.answer
            raise error
        return 200, b'{"uploadUrl": "https://example.invalid/put"}'


def outcome(target: Answers, answer: int, where: str) -> str:
    target.answer = answer
    try:
        target.upload(work / "order" / names[0], where)
    except PictureRefused:
        return "refused"
    except EventPicsError:
        return "waits"
    return "sent"


target = Answers()
check(target.destination() == "today/a1", "zu jedem Bild gehört die Galerie des Abends")
outcome(target, 200, "saturday/x9")
check(target.asked[-1]["linkId"] == "saturday" and target.asked[-1]["albumId"] == "x9",
      "ein Bild von Samstag geht in die Galerie von Samstag, auch wenn ein neues Event gilt")
outcome(target, 200, "")
check(target.asked[-1]["linkId"] == "today" and target.asked[-1]["albumId"] == "a1",
      "ohne Vermerk zählt das eingestellte Event")
check(outcome(target, 403, "saturday/") == "refused" and outcome(target, 403, "today/") == "waits",
      "ein Event von früher, das es nicht mehr gibt, hält die Bilder von heute nicht auf")
check(outcome(target, 503, "saturday/") == "waits" and outcome(target, 400, "today/") == "refused",
      "eine Störung heißt warten, ein abgelehntes Bild lässt die anderen vorbei")

# -- switched off, and on again --------------------------------------------------------
journal_module.time = time
book, gallery, worker, names, _ = evening(3, "switch")
on = threading.Event()
worker = SinkWorker(book, "eventpics", gallery.take, interval=0.02, strict_order=True,
                    ready=on.is_set)
worker.start()
time.sleep(0.2)
check(gallery.tried == [], "ausgeschaltet wird nichts versucht")
on.set()
end = time.monotonic() + 5
while len(gallery.got) < 3 and time.monotonic() < end:
    time.sleep(0.02)
worker.stop()
check(gallery.got == names, "eingeschaltet geht alles hoch, was wartet")

# -- the whole way, over a real connection ---------------------------------------------
arrived: list[str] = []
#: How many more pictures there is room for.
room = 1000


class Server(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if room <= 0:
            return self.answer(b'{"error": "Storage of this event is full.", '
                               b'"code": "storage-full", "freeBytes": 1200000}', 403)
        self.answer(json.dumps({"uploadUrl": f"http://127.0.0.1:{port}/{body['fileName']}",
                                "mediaUrl": "", "freeBytes": room * 2_000_000}).encode())

    def do_PUT(self) -> None:  # noqa: N802
        global room
        self.rfile.read(int(self.headers["Content-Length"]))
        arrived.append(self.path[1:])
        room -= 1
        self.answer(b"")

    def answer(self, body: bytes, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


server = HTTPServer(("127.0.0.1", 0), Server)
port = server.server_port
server.server_close()                       # nobody answers there for now
Config.data["eventpics"]["base_url"] = f"http://127.0.0.1:{port}"
book, _, _, names, _ = evening(8, "real")
real = EventPicsTarget(Config())
worker = SinkWorker(book, "eventpics", lambda path, item: real.upload(path, item["target"]),
                    interval=0.02, strict_order=True, ready=real.enabled)
worker.start()
time.sleep(0.4)
stats = book.stats("eventpics")
check(not arrived and stats["pending"] == 8 and "Keine Verbindung" in stats["waiting_for"],
      "ohne Gegenstelle warten alle acht")
server = HTTPServer(("127.0.0.1", port), Server)
threading.Thread(target=server.serve_forever, daemon=True).start()
book.wake("eventpics")
end = time.monotonic() + 10
while len(arrived) < 8 and time.monotonic() < end:
    time.sleep(0.02)
worker.stop()
check(arrived == names, "ist sie wieder da, kommen alle an, die ältesten zuerst")

# The storage of the event is full in the middle of the evening.
arrived.clear()
room = 3
Config.data["eventpics"]["link_id"] = "party"
book, _, _, names, said = evening(8, "full")
real = EventPicsTarget(Config())
worker = SinkWorker(book, "eventpics", lambda path, item: real.upload(path, item["target"]),
                    interval=0.02, strict_order=True, ready=real.enabled, events=said,
                    label="EventPics")
worker.start()
end = time.monotonic() + 10
while not real.status()["full"] and time.monotonic() < end:
    time.sleep(0.02)
time.sleep(0.2)
stats = book.stats("eventpics")
check(arrived == names[:3] and stats["pending"] == 5 and stats["failed"] == 0,
      "ist das Event voll, warten die übrigen, und keins wird verworfen")
check(stats["waiting_for"] == StorageFull.TEXT and real.status()["free_bytes"] == 1200000,
      "die Box weiß warum, und wie wenig noch frei ist")
check([each for each in said if "warten" in each or "voll" in each]
      == [f"EventPics: {StorageFull.TEXT}"], "in den Meldungen steht es einmal und ohne HTTP 403")
room = 1000
book.wake("eventpics")
end = time.monotonic() + 10
while len(arrived) < 8 and time.monotonic() < end:
    time.sleep(0.02)
worker.stop()
server.shutdown()
check(arrived == names and not real.status()["full"],
      "ist wieder Platz, gehen sie von selbst hoch, der Reihe nach")

print(f"\n{checks} Prüfungen, alle bestanden.")
