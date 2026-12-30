"""Uploading into an EventPics gallery.

The route has two steps, exactly as the API demo at
event.pics/en/tutorial/api-demo.html shows them:

    POST /getuploadurl   {apiKey, linkId, fileName, takenAt, fileSize, albumId?}
                         -> {uploadUrl, freeBytes}
    PUT  <uploadUrl>     the file contents

Every event has a storage of its own, and it can be full. Then there is a 403
with the code "storage-full" and no uploadUrl. A 403 without a code says that
the key is no good or the event belongs to somebody else.

fileSize is optional in the API, and leaving it out cost a gallery its ZIP:
the server then stores -1 for "unknown", and the download adds those up to
work out how big the archive will be. At an event on 27 December 2026, 84 of
92 pictures had no size, the total came out far too small, and the ZIP was
cut off in the middle. The server measures missing sizes itself since that
day, so an older booth still works, but the number should be right from the
start - and it is the booth that knows it without having to go and look.

The second step does not go to EventPics but to the storage behind it - the
URL is short-lived and carries the authorisation within itself.

Order is not decoration here: a gallery shows pictures in the order they
arrive. This class therefore only ever uploads one file at a time, and the
queue in front of it (see journal.claim_next with strict_order) lets no later
picture past one that is stuck.

Deliberately without an extra dependency: urllib from the standard library is
enough, and on a device somebody assembles themselves from instructions, one
library fewer is one source of failure fewer.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .memory import forget
from .workers import Refused

log = logging.getLogger(__name__)

#: What the gallery accepts in one piece. Above this /getuploadurl answers
#: 400. The booth sends photographs of a few megabytes, so this is a guard
#: rail and not a limit anybody meets: the largest sheet measured on the box
#: was 2.1 MB.
MAX_UPLOAD = 95 * 1024 * 1024

BASIS = "https://api.event.pics"

#: User agent for every request. Without one, urllib sends "Python-urllib/3.x",
#: and EventPics has a firewall in front of it: on 25.09.2026 every upload came
#: back with "HTTP 403 error code: 1010" - Cloudflare's block on known
#: programmatic agents. Tested on the Pi: any other agent string got through.
AGENT = "EventPics-Photobooth/0.7.0"


class EventPicsError(RuntimeError):
    """Something in the way. The pictures wait and are tried again."""

    #: What the server answered, 0 if it did not, and what it said with it.
    status = 0
    answer: dict[str, Any] = {}


class StorageFull(EventPicsError):
    """No room left in the event. The host makes some, and the pictures follow."""

    CODE = "storage-full"
    TEXT = ("Der Speicher des Events ist voll. Die Bilder bleiben auf der Box und gehen von "
            "selbst hoch, sobald wieder Platz ist.")


class PictureRefused(EventPicsError, Refused):
    """This one picture will not be taken. The others may go past it."""


def maskieren(schluessel: str, sichtbar: int = 4) -> str:
    """Show only the beginning, cover the rest.

    The key appears in a web interface reachable on the event network. Enough
    stays visible to tell two keys apart.
    """
    schluessel = (schluessel or "").strip()
    if not schluessel:
        return ""
    if len(schluessel) <= sichtbar:
        return "*" * len(schluessel)
    return schluessel[:sichtbar] + "*" * (len(schluessel) - sichtbar)


def zugang_lesen(text: str) -> dict[str, str]:
    """Pull credentials out of a piece of text.

    Deliberately accepts several spellings, because nobody who makes a QR code
    for this should have to memorise one particular shape:

        abcd1234...                        the key on its own
        apikey=abcd1234...                 lines with = or :
        key: abcd1234...
        event=abcd1234
        {"apiKey": "...", "linkId": "..."} JSON
        eventpics://setup?apiKey=...&linkId=...
    """
    text = (text or "").strip()
    if not text:
        return {}
    gefunden: dict[str, str] = {}

    # Only the key is carried over. Event and album come from the API itself -
    # dragging them along here would mean maintaining the same fact in two
    # places, and the second one would be stale sooner or later.
    namen = {
        "apikey": "api_key", "api_key": "api_key", "key": "api_key",
        "schluessel": "api_key", "schlüssel": "api_key",
    }

    if text.startswith("{"):
        try:
            roh = json.loads(text)
            if isinstance(roh, dict):
                for k, v in roh.items():
                    ziel = namen.get(str(k).strip().lower())
                    if ziel and v:
                        gefunden[ziel] = str(v).strip()
                return gefunden
        except ValueError:
            pass

    if "://" in text and "?" in text:
        try:
            abfrage = urllib.parse.parse_qs(urllib.parse.urlparse(text).query)
            for k, v in abfrage.items():
                ziel = namen.get(k.strip().lower())
                if ziel and v and v[0]:
                    gefunden[ziel] = v[0].strip()
            if gefunden:
                return gefunden
        except ValueError:
            pass

    for zeile in text.splitlines():
        zeile = zeile.strip()
        if not zeile or zeile.startswith("#"):
            continue
        for trenner in ("=", ":"):
            if trenner in zeile:
                name, _, wert = zeile.partition(trenner)
                ziel = namen.get(name.strip().lower())
                if ziel and wert.strip():
                    gefunden[ziel] = wert.strip()
                break
        else:
            # A line with no separator: that is the key itself.
            gefunden.setdefault("api_key", zeile)
    return gefunden


class EventPicsTarget:
    def __init__(self, config, events=None, timeout: float = 45.0) -> None:
        self.config = config
        self.events = events
        self.timeout = timeout
        #: Room left in each event, in bytes, as the server last put it, and
        #: the events that had none for a picture. Not kept on the card: after
        #: a start the server says it again.
        self.free: dict[str, int] = {}
        self.full: set[str] = set()

    # -- settings ----------------------------------------------------------
    @property
    def cfg(self) -> dict[str, Any]:
        return self.config.section("eventpics")

    @property
    def basis(self) -> str:
        """Normally the real API. Configurable so the whole route can be
        checked against a stand-in server, without loading other people's
        pictures into a real gallery."""
        return str(self.cfg.get("base_url") or BASIS).rstrip("/")

    @property
    def api_key(self) -> str:
        return str(self.cfg.get("api_key", "")).strip()

    @property
    def link_id(self) -> str:
        return str(self.cfg.get("link_id", "")).strip()

    def destination(self) -> str:
        """The gallery of this evening, to be kept with every picture."""
        return f"{self.link_id}/{str(self.cfg.get('album_id', '')).strip()}"

    def enabled(self) -> bool:
        return bool(self.cfg.get("enabled", False)) and bool(self.api_key) and bool(self.link_id)

    def status(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.cfg.get("enabled", False)),
            "configured": bool(self.api_key and self.link_id),
            "api_key_masked": maskieren(self.api_key),
            "link_id": self.link_id,
            "album_id": str(self.cfg.get("album_id", "")),
            "event_title": str(self.cfg.get("event_title", "")),
            "free_bytes": self.free.get(self.link_id),
            "full": self.no_room,
        }

    @property
    def no_room(self) -> bool:
        """The event of this evening had no room for the last picture."""
        return self.link_id in self.full

    def _has_free(self, event: str, free: Any) -> None:
        """Keep what the server says about the room in an event, if it says it."""
        if isinstance(free, int) and free >= 0:
            self.free[event] = free
        else:
            self.free.pop(event, None)

    # -- setup without a keyboard -----------------------------------------
    def uebernehmen(self, gefunden: dict[str, str]) -> list[str]:
        """Write the key that was found into the configuration."""
        geaendert = []
        for schluessel in ("api_key",):
            wert = gefunden.get(schluessel)
            if wert and self.cfg.get(schluessel) != wert:
                self.cfg[schluessel] = wert
                geaendert.append(schluessel)
        if geaendert:
            self.config.save()
        return geaendert

    @staticmethod
    def qr_moeglich() -> bool:
        import shutil  # noqa: PLC0415
        return shutil.which("zbarimg") is not None

    def dekodieren(self, pixels) -> str:
        """Read a code off one camera frame. Empty text if there is none.

        Written out as a grey PGM rather than encoded as a JPEG: zbar wants a
        file, a code has no colour, and a header plus the raw bytes is the
        cheapest file there is.
        """
        import subprocess  # noqa: PLC0415
        import tempfile  # noqa: PLC0415

        if pixels is None or not self.qr_moeglich():
            return ""
        feld = pixels
        if getattr(feld, "ndim", 2) == 3:
            # The live image arrives with four channels, the fourth carries no
            # picture. Grey is the mean of the other three.
            feld = feld[:, :, :3].mean(axis=2)
        grau = feld.astype("uint8")
        hoehe, breite = grau.shape[0], grau.shape[1]
        with tempfile.NamedTemporaryFile(suffix=".pgm", delete=False) as fh:
            fh.write(b"P5\n%d %d\n255\n" % (breite, hoehe))
            fh.write(grau.tobytes())
            pfad = Path(fh.name)
        try:
            ergebnis = subprocess.run(["zbarimg", "--quiet", "--raw", "-1", str(pfad)],
                                      capture_output=True, text=True, timeout=10)
            return (ergebnis.stdout or "").strip()
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("zbarimg failed: %s", exc)
            return ""
        finally:
            try:
                pfad.unlink(missing_ok=True)
            except OSError:
                pass

    def vom_bild(self, pixels) -> dict[str, Any]:
        """Take the credentials from one frame of the live image."""
        text = self.dekodieren(pixels)
        if not text:
            return {"ok": False, "gefunden": False}
        gefunden = zugang_lesen(text)
        if not gefunden.get("api_key"):
            return {"ok": False, "gefunden": True,
                    "error": "In dem Code steht kein Schlüssel."}
        geaendert = self.uebernehmen(gefunden)
        if self.events is not None:
            self.events.add("EventPics-Zugang vom QR-Code übernommen", "good")
        return {"ok": True, "gefunden": True, "uebernommen": geaendert, "quelle": "QR-Code"}

    # -- API ---------------------------------------------------------------
    def _anfrage(self, url: str, *, method: str = "GET", daten: bytes | None = None,
                 kopf: dict[str, str] | None = None) -> tuple[int, bytes]:
        req = urllib.request.Request(url, data=daten, method=method,
                                     headers={"User-Agent": AGENT, **(kopf or {})})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as antwort:
                return antwort.status, antwort.read()
        except urllib.error.HTTPError as exc:
            körper = b""
            try:
                körper = exc.read()[:500]
            except Exception:  # noqa: BLE001
                pass
            fehler = EventPicsError(
                f"HTTP {exc.code} {körper.decode('utf-8', 'replace').strip()}".strip())
            fehler.status = exc.code
            try:
                said = json.loads(körper)
            except ValueError:
                said = None
            fehler.answer = said if isinstance(said, dict) else {}
            raise fehler from exc
        except urllib.error.URLError as exc:
            raise EventPicsError(f"Keine Verbindung: {exc.reason}") from exc
        except TimeoutError as exc:
            raise EventPicsError("Zeitüberschreitung") from exc

    def events_and_albums(self) -> dict[str, Any]:
        """The account's events and albums, for the picker in the settings."""
        if not self.api_key:
            raise EventPicsError("Kein API-Schlüssel eingetragen")
        status, körper = self._anfrage(
            f"{self.basis}/geteventsandalbums",
            kopf={"Authorization": f"Bearer {self.api_key}"})
        try:
            found = json.loads(körper.decode("utf-8"))
        except ValueError as exc:
            raise EventPicsError("Unerwartete Antwort beim Laden der Events") from exc
        for event in (found.get("events") if isinstance(found, dict) else None) or []:
            name = event.get("linkId") or event.get("id")
            before = self.free.get(name, 0)
            self._has_free(name, event.get("freeBytes"))
            if self.free.get(name, 0) > before:
                self.full.discard(name)         # somebody has made room
        return found

    # -- One direct link per picture --------------------------------------
    #: A file beside the captures holding file name -> media id.
    LINK_DATEI = "eventpics-links.json"

    def _links_pfad(self) -> Path:
        return Path(self.cfg.get("link_store") or "eventpics-links.json")

    #: What the file holds. The screen asks for a link ten times a second.
    _links: dict[str, Any] | None = None

    def links_lesen(self) -> dict[str, Any]:
        if self._links is None:
            try:
                self._links = json.loads(self._links_pfad().read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._links = {}
        return self._links

    def link_merken(self, name: str, adresse: str, herunterladen: str = "") -> str:
        """Record the URL of this one picture.

        The URL arrives ready-made from the API. Assembling it here from a
        linkId and a document id would mean reimplementing a rule that belongs
        to the server - and that would quietly go stale on its next rebuild.

        The QR code is made from it, the one a guest uses to pull their own
        picture onto their phone without opening everyone else's gallery.
        """
        daten = {**self.links_lesen(),
                 name: {"url": adresse, "download_url": herunterladen or "",
                        "at": time.time()}}
        # Keep only the most recent entries - the file must not grow forever.
        if len(daten) > 400:
            aeltest = sorted(daten.items(), key=lambda kv: kv[1].get("at", 0))
            for schluessel, _ in aeltest[:len(daten) - 400]:
                daten.pop(schluessel, None)
        self._links = daten
        try:
            ziel = self._links_pfad()
            ziel.parent.mkdir(parents=True, exist_ok=True)
            ziel.write_text(json.dumps(daten, ensure_ascii=False), encoding="utf-8")
        except OSError:
            log.warning("Linkliste liess sich nicht schreiben")
        return adresse

    def link_fuer(self, name: str) -> str | None:
        eintrag = self.links_lesen().get(name)
        return eintrag.get("url") if eintrag else None

    def _upload_url(self, pfad: Path, groesse: int,
                    ziel: str) -> tuple[str, dict[str, Any]]:
        """Ask for a URL to upload to. `groesse` is the length of the bytes
        that will actually be sent, not what the file measures right now:
        between a stat and the PUT a file can still change, and the gallery
        would then believe a number nothing ever matched."""
        event, _, album = ziel.partition("/")
        rumpf = {
            "apiKey": self.api_key,
            "linkId": event,
            "fileName": pfad.name,
            # In milliseconds, as in the demo. The capture time decides where
            # the picture is sorted into the gallery.
            "takenAt": int(pfad.stat().st_mtime * 1000),
            "fileSize": int(groesse),
        }
        if album:
            rumpf["albumId"] = album
        try:
            status, körper = self._anfrage(
                f"{self.basis}/getuploadurl", method="POST",
                daten=json.dumps(rumpf).encode("utf-8"),
                kopf={"Content-Type": "application/json"})
        except EventPicsError as exc:
            full = exc.answer.get("code") == StorageFull.CODE
            if full:
                self._has_free(event, exc.answer.get("freeBytes"))
                self.full.add(event)
            # About this file, or about an event of the past that is gone, has
            # no room or belongs to another account. None of that is a reason
            # to hold up the pictures of tonight.
            if (exc.status in (400, 413, 415, 422)
                    or (exc.status in (403, 404) and event != self.link_id)):
                raise PictureRefused(StorageFull.TEXT if full else str(exc)) from exc
            if full:
                raise StorageFull(StorageFull.TEXT) from exc
            raise
        try:
            antwort = json.loads(körper.decode("utf-8"))
        except ValueError as exc:
            raise EventPicsError("Unerwartete Antwort auf getuploadurl") from exc
        url = antwort.get("uploadUrl")
        if not url:
            raise EventPicsError(f"Keine uploadUrl erhalten: {antwort}")
        return str(url), antwort

    @staticmethod
    def _inhaltstyp(url: str, pfad: Path) -> str:
        """The storage behind the URL often dictates the content type itself.

        If it is a parameter in the URL, exactly that type has to be sent -
        otherwise the signature check rejects the upload.
        """
        try:
            aus_url = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("Content-Type")
            if aus_url and aus_url[0]:
                return aus_url[0]
        except ValueError:
            pass
        geraten, _ = mimetypes.guess_type(pfad.name)
        return geraten or "application/octet-stream"

    def upload(self, pfad: Path, ziel: str = "") -> None:
        """Upload one file to the gallery it was taken for, or to the current one.

        Raises on any failure - the queue retries later and lets nothing past
        until then, unless it is this one picture that is not taken.
        """
        if not self.enabled():
            raise EventPicsError("EventPics ist nicht eingerichtet")
        pfad = Path(pfad)
        if not pfad.exists():
            raise EventPicsError(f"{pfad.name} gibt es nicht mehr")

        beginn = time.monotonic()
        # Read before asking for the URL, so the size announced is the size
        # sent. Both checks below are about the file, not about the network,
        # so they happen before anything leaves the box.
        try:
            with open(pfad, "rb") as file:
                inhalt = file.read()
                forget(file)
        except OSError as exc:
            raise PictureRefused(f"{pfad.name} lässt sich nicht lesen") from exc
        if not inhalt:
            # The box is unplugged at the end of the night, sometimes halfway
            # through writing.
            raise PictureRefused(f"{pfad.name} ist leer (0 Bytes)")
        if len(inhalt) > MAX_UPLOAD:
            raise PictureRefused(
                f"{pfad.name} ist {len(inhalt) / 1048576:.1f} MB groß, "
                f"erlaubt sind {MAX_UPLOAD // 1048576} MB")
        ziel = ziel or self.destination()
        url, antwort = self._upload_url(pfad, len(inhalt), ziel)
        typ = self._inhaltstyp(url, pfad)
        status, _ = self._anfrage(url, method="PUT", daten=inhalt,
                                  kopf={"Content-Type": typ,
                                        "Content-Length": str(len(inhalt))})
        if status >= 300:
            raise EventPicsError(f"PUT {status}")
        event = ziel.partition("/")[0]
        self._has_free(event, antwort.get("freeBytes"))
        self.full.discard(event)

        # Recorded only after a successful upload: a URL for a picture that
        # never arrived would be a link into nothing.
        # mediaUrl and not photoUrl: video goes through the same interface, and
        # a field should not be named after what it only sometimes is.
        adresse = str(antwort.get("mediaUrl") or "").strip()
        if adresse:
            self.link_merken(pfad.name, adresse,
                             str(antwort.get("downloadUrl") or "").strip())
        else:
            adresse = None
        log.info("EventPics: %s hochgeladen (%.1f kB, %.1f s)%s",
                 pfad.name, len(inhalt) / 1024, time.monotonic() - beginn,
                 f" -> {adresse}" if adresse
                 else " - ohne Link, dafuer gibt es keinen QR-Code")
