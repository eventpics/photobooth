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

from booth.eventpics import MAX_UPLOAD, EventPicsError, EventPicsTarget  # noqa: E402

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

    def _anfrage(self, url, *, method="GET", daten=None, kopf=None):
        self.anfragen.append({"url": url, "method": method, "daten": daten,
                              "kopf": kopf or {}})
        if url.endswith("/getuploadurl"):
            return 200, json.dumps({"uploadUrl": "https://speicher.invalid/put?x=1",
                                    "mediaUrl": ""}).encode()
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

    print(f"\n{GEPRUEFT} Prüfungen, alle bestanden.")


if __name__ == "__main__":
    main()
