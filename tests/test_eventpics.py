#!/usr/bin/env python3
"""Checks around the upload to an EventPics gallery.

Runs on its own, with nothing installed:

    python3 tests/test_eventpics.py

The project deliberately carries no test framework, so this is a plain
script. It talks to no server: every request is caught and inspected.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from booth.eventpics import (MAX_UPLOAD, EventPicsError, EventPicsTarget,  # noqa: E402
                             PictureRefused, StorageFull)

GEPRUEFT = 0


def pruefe(bedingung: bool, was: str) -> None:
    global GEPRUEFT
    GEPRUEFT += 1
    if not bedingung:
        print(f"  FEHLGESCHLAGEN: {was}")
        raise SystemExit(1)
    print(f"  ok  {was}")


class FakeConfig:
    """Just enough of the real config for the uploader."""

    def __init__(self) -> None:
        self.daten = {"eventpics": {"enabled": True, "api_key": "k-test",
                                    "link_id": "ye8Itau4",
                                    "base_url": "https://example.invalid/api"}}

    def section(self, name: str) -> dict:
        return self.daten.get(name, {})


class Mitschnitt(EventPicsTarget):
    """Records every request instead of sending it."""

    def __init__(self) -> None:
        super().__init__(FakeConfig())
        self.anfragen: list[dict] = []
        #: What the server adds to its answer, or the error it gives instead.
        self.dazu: dict = {}
        self.fehler: tuple[int, dict] | None = None
        self.events: list[dict] = []

    def _anfrage(self, url, *, method="GET", daten=None, kopf=None):
        self.anfragen.append({"url": url, "method": method, "daten": daten,
                              "kopf": kopf or {}})
        if url.endswith("/geteventsandalbums"):
            return 200, json.dumps({"events": self.events}).encode()
        if url.endswith("/getuploadurl"):
            if self.fehler:
                fehler = EventPicsError(f"HTTP {self.fehler[0]} {self.fehler[1]}")
                fehler.status, fehler.answer = self.fehler
                raise fehler
            return 200, json.dumps({"uploadUrl": "https://speicher.invalid/put?x=1",
                                    "mediaUrl": "", **self.dazu}).encode()
        return 200, b""


def datei(ordner: Path, name: str, bytes_: int) -> Path:
    p = ordner / name
    p.write_bytes(b"\xff\xd8" + b"J" * max(0, bytes_ - 2) if bytes_ else b"")
    return p


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="eventpics-test-") as tmp:
        ordner = Path(tmp)

        # 1. fileSize goes out, and it is the real size
        bild = datei(ordner, "sheet-1.jpg", 20_000)
        ziel = Mitschnitt()
        ziel.upload(bild)
        erste = ziel.anfragen[0]
        rumpf = json.loads(erste["daten"].decode())
        pruefe(erste["url"].endswith("/getuploadurl"), "erst wird eine Upload-Adresse geholt")
        pruefe("fileSize" in rumpf, "der Rumpf enthält fileSize")
        pruefe(rumpf["fileSize"] == bild.stat().st_size,
               f"fileSize ist die echte Größe ({bild.stat().st_size} Bytes)")
        pruefe(isinstance(rumpf["fileSize"], int), "fileSize ist eine ganze Zahl")

        # 2. The announced size is exactly what the PUT then carries
        put = ziel.anfragen[1]
        pruefe(put["method"] == "PUT", "danach folgt der PUT")
        pruefe(len(put["daten"]) == rumpf["fileSize"],
               "der PUT schickt genau so viele Bytes, wie angekündigt wurden")
        pruefe(put["kopf"].get("Content-Length") == str(rumpf["fileSize"]),
               "Content-Length stimmt mit fileSize überein")

        # 3. The other fields are still there
        for feld in ("apiKey", "linkId", "fileName", "takenAt"):
            pruefe(feld in rumpf, f"{feld} ist unverändert dabei")

        # 4. An empty file never leaves the box
        leer = datei(ordner, "leer.jpg", 0)
        ziel = Mitschnitt()
        try:
            ziel.upload(leer)
            pruefe(False, "eine leere Datei wird abgelehnt")
        except EventPicsError as fehler:
            pruefe("leer" in str(fehler), "eine leere Datei wird abgelehnt")
        pruefe(not ziel.anfragen, "bei einer leeren Datei geht keine Anfrage hinaus")

        # 5. Too large is caught here, not by a 400 from the server. The
        # limit is lowered for the test instead of writing a 95 MB file.
        import booth.eventpics as modul
        gross = datei(ordner, "gross.jpg", 4096)
        ziel = Mitschnitt()
        alt, modul.MAX_UPLOAD = modul.MAX_UPLOAD, gross.stat().st_size - 1
        try:
            ziel.upload(gross)
            pruefe(False, "eine zu große Datei wird abgelehnt")
        except EventPicsError as fehler:
            pruefe("gross" in str(fehler) or "groß" in str(fehler),
                   "eine zu große Datei wird abgelehnt")
        finally:
            modul.MAX_UPLOAD = alt
        pruefe(not ziel.anfragen, "bei einer zu großen Datei geht keine Anfrage hinaus")
        pruefe(MAX_UPLOAD == 95 * 1024 * 1024, "die Grenze ist 95 MB, wie vom Server verlangt")

        # 6. The storage of the event: how much is left, and none left at all
        ziel = Mitschnitt()
        pruefe(ziel.status()["free_bytes"] is None and not ziel.status()["full"],
               "solange der Server nichts sagt, weiß die Box nichts über den Speicher")
        ziel.dazu = {"freeBytes": 310378496}
        ziel.upload(bild)
        pruefe(ziel.status()["free_bytes"] == 310378496, "nach jedem Bild gilt der neue Rest")
        for dazu in ({"freeBytes": None}, {}):
            ziel.dazu = dazu
            ziel.upload(bild)
            pruefe(ziel.status()["free_bytes"] is None and len(ziel.anfragen) % 2 == 0,
                   f"bei {dazu or 'fehlendem Feld'} geht das Bild normal hoch, ohne Angabe")

        voll = (403, {"error": "Storage of this event is full.", "code": "storage-full",
                      "freeBytes": 1200000})
        ziel.fehler = voll
        try:
            ziel.upload(bild)
            pruefe(False, "ein volles Event wird erkannt")
        except PictureRefused:
            pruefe(False, "ein volles Event lässt die Bilder von heute warten")
        except StorageFull as fehler:
            pruefe(str(fehler) == "Der Speicher des Events ist voll. Die Bilder sind auf dem "
                   "USB-Stick und gehen von selbst hoch, sobald wieder Platz ist.",
                   "ein volles Event wird erkannt und in klaren Worten gemeldet")
        pruefe(ziel.status()["full"] and ziel.status()["free_bytes"] == 1200000,
               "die Box merkt sich, dass es voll ist, und den Rest")
        try:
            ziel.upload(bild, "samstag/")
            pruefe(False, "ein volles Event von früher hält die Bilder von heute nicht auf")
        except PictureRefused as fehler:
            pruefe("HTTP" not in str(fehler),
                   "ein volles Event von früher hält die Bilder von heute nicht auf")
        ziel.fehler = (403, {"error": "Invalid API key."})
        try:
            ziel.upload(bild)
            pruefe(False, "ein 403 ohne code bleibt, was es war")
        except StorageFull:
            pruefe(False, "ein 403 ohne code bleibt, was es war")
        except EventPicsError as fehler:
            pruefe("403" in str(fehler), "ein 403 ohne code bleibt, was es war")

        ziel.events = [{"title": "Heute", "linkId": "ye8Itau4", "freeBytes": 1200000},
                       {"title": "Samstag", "linkId": "samstag", "freeBytes": None},
                       {"title": "Alt", "linkId": "alt"}]
        ziel.events_and_albums()
        pruefe(ziel.status()["full"] and "samstag" not in ziel.free and "alt" not in ziel.free,
               "die Liste der Events sagt, wo noch wie viel frei ist, und voll bleibt voll")
        ziel.events[0]["freeBytes"] = 5 * 1024 ** 3
        ziel.events_and_albums()
        pruefe(not ziel.status()["full"] and ziel.status()["free_bytes"] == 5 * 1024 ** 3,
               "ist wieder Platz, weiß die Box das nach dem Laden der Liste")
        ziel.fehler = voll
        try:
            ziel.upload(bild)
        except StorageFull:
            pass
        ziel.fehler, ziel.dazu = None, {"freeBytes": 900}
        ziel.upload(bild)
        pruefe(not ziel.status()["full"] and ziel.status()["free_bytes"] == 900,
               "und auch, sobald ein Bild wieder durchgeht")

    print(f"\n{GEPRUEFT} Prüfungen, alle bestanden.")


if __name__ == "__main__":
    main()
