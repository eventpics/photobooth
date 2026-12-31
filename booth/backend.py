"""Everything behind the booth's interface, minus the interface itself.

Camera, GPIO, LED strip, the sequence of a shot, the queue, the USB stick and
EventPics are wired together here. The interface only displays things and
calls what is in this module - it knows nothing of GPIO pins or queues.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from booth import language
from booth.hardware import printer as printer_mod
from booth.hardware import printer_setup
from booth.hardware.camera import SHARP_US, create_camera, exposure_bias
from booth.hardware.config import Config
from booth.hardware.gpio import create_gpio
from booth.hardware.leds import create_leds
from booth.hardware.light import connection as light_connection
from booth.hardware.light import create_light
from booth.hardware.system import network_status, touch_status
from booth.hardware.platform_probe import resolve_mock
from booth.hardware.system import SystemMonitor
from booth.layouts import build_layouts
from booth.admin import AdminAuth
from booth.choices import Choice
from booth.drift import Drift
from booth.session import PARTY_S, BoothSession, print_background
from booth.journal import Journal
from booth.later import wait_for_writes
from booth.usb import UsbTarget
from booth.eventpics import EventPicsTarget
from booth.eventlog import EventLog
from booth.language import decimal, mark, plural, tr
from booth.workers import SinkWorker

log = logging.getLogger(__name__)

#: How wide the sheet preview is drawn for the settings. The screen shows it
#: about this big; a print sheet is 3600 pixels wide. Drawing the print size
#: for the screen took 1.3 to 2.9 s on the booth, and switching the format
#: felt broken because of it.
PREVIEW_W = 900


@dataclass(frozen=True)
class SheetPreview:
    """A sheet for the settings: whole, and in the parts the host can move.

    `sheet` is what will be printed. While a finger pushes the text about,
    the screen lays `letters` over `bare` instead, because a sheet drawn
    afresh for every step would hang behind the finger.
    """

    sheet: Path
    bare: Path
    letters: Path | None = None
    #: Where the picture of the letters goes, and the letters themselves:
    #: left, top, width and height, in fractions of the sheet.
    spot: tuple[float, float, float, float] | None = None
    box: tuple[float, float, float, float] | None = None
    #: Where the small text begins below the large one, None if there is one.
    split: float | None = None
    #: How large the letters came out. Less than asked for where the place of
    #: the text is too small.
    size_mm: float = 0.0


#: The parts of a preview that carry no text yet, and what they were drawn
#: for. The photographs are most of the work, and a letter more in the title
#: does not touch them.
_bare_sheets: dict[Path, str] = {}


def compose_sheet_preview(capture_dir: Path, choice: Choice, settings: Any,
                          width: int = PREVIEW_W) -> SheetPreview | None:
    """One sheet with the built-in sample pictures, at screen size.

    The same code that prints, the same proportions, the same caption in
    millimetres: only the number of pixels differs. Two things make it quick,
    and they belong together - the sheet is drawn at the size it is shown,
    and the sample pictures are drawn small, because composing grows the
    sheet to the widest picture on it. Measured on the booth: 0.06 to 0.18 s
    instead of 1.3 to 2.9 s.

    Deliberately not a second, hand-drawn preview. A sketch would be quicker
    still and would drift away from the printed sheet the first time anything
    about the layout changes.
    """
    import dataclasses  # noqa: PLC0415

    from PIL import Image  # noqa: PLC0415

    from booth import captions  # noqa: PLC0415
    from booth.layouts import compose  # noqa: PLC0415
    from booth.overlays import build_background, save_atomic  # noqa: PLC0415
    from booth.samples import sample_paths  # noqa: PLC0415

    template = choice.template(settings)
    if template is None:
        return None
    breit = max(300, int(width))
    layout = dataclasses.replace(
        template, canvas=(breit, round(breit * template.canvas[1] / template.canvas[0])))
    shots = sample_paths(capture_dir / "beispiele", width=round(breit * 0.9))
    if len(shots) < layout.shots:
        return None
    out_dir = capture_dir / "layouts"
    name = choice.scene or choice.layout
    bare = out_dir / f"preview-{name}-bare.jpg"
    wanted = _sheet_key(choice, layout, breit)
    if _bare_sheets.get(bare) != wanted or not bare.exists():
        background = None
        if not choice.scene and not layout.full_bleed:
            # The file name carries the size: the print sized background lives
            # next to it, and one would otherwise keep overwriting the other.
            background = build_background(layout.canvas, choice.design,
                                          out_dir / f"bg-{choice.design}-{breit}.png")
        compose(layout, shots[:layout.shots], background_path=background,
                output_path=bare, jpeg_quality=95)
        _bare_sheets[bare] = wanted
    with Image.open(bare) as raw:
        sheet = raw.convert("RGB")
    photos = [frame.px(sheet.size) for frame in layout.frames]
    setting = captions.draw(sheet, choice.words(settings), photos)
    target = out_dir / f"preview-{name}.jpg"
    save_atomic(sheet, target, quality=93)
    if setting is None:
        return SheetPreview(target, bare)
    with Image.open(bare) as raw:
        layer, at = captions.letters(raw.convert("RGB"), setting, photos)
    letters = out_dir / f"preview-{name}-text.png"
    save_atomic(layer, letters)
    w, h = sheet.size
    x0, y0, x1, y1 = setting.box
    return SheetPreview(target, bare, letters,
                        (at[0] / w, at[1] / h, layer.width / w, layer.height / h),
                        (x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h),
                        None if setting.split is None else setting.split / h,
                        setting.size_mm)


def _sheet_key(choice: Choice, layout: Any, width: int, words: Any = None) -> str:
    """Everything that shapes a sheet, as a short name for a file.

    The artwork is part of it with its age: the pictures are kept for good,
    and a design that changes with an update has to be drawn again.
    """
    import hashlib  # noqa: PLC0415

    from booth.overlays import BACKGROUNDS  # noqa: PLC0415
    from booth.scene_paint import overlay_file  # noqa: PLC0415

    if choice.scene:
        stat = overlay_file(layout, width).stat()
        ground: Any = (stat.st_size, int(stat.st_mtime), (layout.look or {}).get("number"))
    else:
        ground = (BACKGROUNDS.get(choice.design) or {}).get("base")
    raw = repr((choice.scene, choice.design, choice.layout, ground, width, words,
                [(round(f.x, 4), round(f.y, 4), round(f.w, 4)) for f in layout.frames]))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def drop_old_sheets(capture_dir: Path, wanted: set[Path | None]) -> int:
    """Delete the sheets of texts nobody uses any more. Returns how many.

    Every change of a text leaves up to one sheet per template behind. They
    are only a cache, so whatever is not wanted now can go.
    """
    out_dir = capture_dir / "layouts"
    # Halves of pictures from a box that was unplugged while it was drawing.
    for path in out_dir.glob(".*.part.*"):
        with contextlib.suppress(OSError):       # finished by its writer just now
            if time.time() - path.stat().st_mtime > 600:
                path.unlink()
    keep = {name for path in wanted if path is not None
            for name in (path.name, path.name.replace("base-", "art-", 1))}
    gone = 0
    # The last one is what previews were called before December 2026.
    for pattern in ("base-*.png", "art-*.png", "*-vorschau.jpg"):
        for path in out_dir.glob(pattern):
            if path.name not in keep:
                path.unlink(missing_ok=True)
                gone += 1
    return gone


def sheet_base(capture_dir: Path, choice: Choice, settings: Any,
               width: int = PREVIEW_W, draw: bool = True) -> Path | None:
    """The printed sheet without the pictures: background and caption.

    Between two shots of a series the guest screen shows the sheet as it
    stands. It draws the photographs itself, because half the places are
    still empty and carry the number of the shot that will fill them, but
    the caption is not something it can draw: the size is given in
    millimetres of the finished print, the host picks the font and the
    colour, and the text shrinks when it will not fit its band. That
    arithmetic belongs to the printing code, so this calls it instead of a
    second version on the screen side that drifts away from the first.

    Drawn at the width the backgrounds are already warmed at, and kept: it
    only changes when the event, the design or the caption changes.

    A scene comes in two pictures. The one returned is flat, and beside it,
    see scene_art, lies the artwork with its openings: the screen puts the
    pictures underneath that one, the way the printer does.
    """
    from PIL import Image  # noqa: PLC0415

    from booth import captions  # noqa: PLC0415
    from booth.overlays import build_background, save_atomic  # noqa: PLC0415

    layout = choice.template(settings)
    if layout is None or layout.full_bleed:
        return None
    breit = max(300, int(width))
    canvas = (breit, round(breit * layout.canvas[1] / layout.canvas[0]))
    words = choice.words(settings)
    out_dir = capture_dir / "layouts"
    target = out_dir / f"base-{_sheet_key(choice, layout, breit, words)}.png"
    art_file = target.with_name(target.name.replace("base-", "art-", 1))
    if target.exists() and (not choice.scene or art_file.exists()):
        return target
    # Asked from a paint, where half a second of drawing would stutter the
    # whole screen: say there is nothing yet and let a worker make it.
    if not draw:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    if choice.scene:
        from booth.scene_paint import artwork  # noqa: PLC0415

        art = artwork(layout, breit)
        if art.size != canvas:
            art = art.resize(canvas, Image.LANCZOS)
        art = art.convert("RGBA")
        captions.draw(art, words)
        save_atomic(art, art_file)
        sheet = Image.new("RGB", canvas, "#FFFFFF")
        sheet.paste(art, (0, 0), art)
    else:
        # The file name carries the size: see compose_sheet_preview, which
        # warms exactly this background at exactly this width.
        source = build_background(canvas, choice.design,
                                  out_dir / f"bg-{choice.design}-{breit}.png")
        with Image.open(source) as raw:
            sheet = raw.convert("RGB")
        captions.draw(sheet, words, [frame.px(canvas) for frame in layout.frames])
    save_atomic(sheet, target)
    log.info("Sheet base %s %s -> %s", choice.scene or choice.layout, canvas, target.name)
    return target


def warm_backgrounds(capture_dir: Path, layout_ids: list[str], size_mm: float,
                     width: int = PREVIEW_W, pause: Any = lambda: None) -> int:
    """Draw every background into the cache, at the sizes the settings use.

    Without this the host pays about half a second the first time they tap
    any background they have not tried before, and again for its thumbnail.
    Drawn here, in the quiet minutes after the start, all of them are ready.
    The paths and sizes must match what compose_sheet_preview and
    Backend.background_swatch ask for, or this warms a cache nobody reads.
    `pause` is called before each of them and may take its time.
    """
    import dataclasses  # noqa: PLC0415

    from booth.overlays import BACKGROUNDS, build_background  # noqa: PLC0415

    out_dir = capture_dir / "layouts"
    breit = max(300, int(width))
    canvases = set()
    for layout_id in layout_ids:
        gross = build_layouts(float(size_mm)).get(str(layout_id))
        if gross is None or gross.full_bleed:
            continue
        klein = dataclasses.replace(
            gross, canvas=(breit, round(breit * gross.canvas[1] / gross.canvas[0])))
        canvases.add(klein.canvas)
    gezeichnet = 0
    for style in BACKGROUNDS:
        for canvas in canvases:
            pause()
            build_background(canvas, style, out_dir / f"bg-{style}-{canvas[0]}.png")
            gezeichnet += 1
        build_background((360, 240), style, out_dir / f"swatch-{style}.png")
        gezeichnet += 1
    return gezeichnet


@dataclass
class Backend:
    config: Any
    camera: Any
    gpio: Any
    leds: Any
    light: Any
    sysmon: Any
    events: Any
    journal: Any
    usb: Any
    eventpics: Any
    session: Any
    auth: Any
    #: The photographs, until they are on the stick. In memory, see _work_dir().
    work_dir: Path
    #: What the booth draws for itself: backgrounds, previews, sample pictures.
    capture_dir: Path
    base_dir: Path
    mock: bool
    printer_ok: Callable[[], bool]
    printer_state: Callable[[], dict[str, Any]]
    #: Whether the pictures still fit the calibration, see drift.py.
    drift: Drift
    workers: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    #: Which settings each format's preview sheet on the card was drawn with.
    #: The warm-up after the start fills it, so opening the settings waits for
    #: nothing.
    previews: dict = field(default_factory=dict)
    #: How many pictures are not on the stick yet. They go when the power does.
    unsaved: int = 0
    #: Photographs nobody needs any more, and since when.
    _spare: dict = field(default_factory=dict)
    #: Set while guests may operate the box - not while the settings are open.
    guests_allowed: threading.Event = field(default_factory=threading.Event)
    #: One change of the language at a time.
    _language: threading.Lock = field(default_factory=threading.Lock)

    #: What a new booth comes with, in the language it speaks. As long as nobody
    #: has put something else there, it changes along with it.
    IN_WORDS = (("booth", "event_title", mark("Unsere Feier"), ""),
                ("usb", "folder", mark("Fotobox"), "folder"))

    # -- The actions every front end needs -------------------------------------
    def set_language(self, key: str) -> None:
        """Speak this language from now on. Reads a file: not on the interface's thread."""
        with self._language:
            untouched = [entry for entry in self.IN_WORDS
                         if self.config.get(*entry[:2]) == tr(entry[2], about=entry[3])]
            language.use(key)
            self.config.section("app")["language"] = language.current()
            for section, name, text, about in untouched:
                self.config.section(section)[name] = tr(text, about=about)
            self.config.save()
        threading.Thread(target=self._draw_start_picture, name="start-picture",
                         daemon=True).start()

    def _draw_start_picture(self) -> None:
        """What the screen says while the booth starts and stops lies there drawn already."""
        if self.mock or not Path("/dev/fb0").exists():
            return
        wait_for_writes()                       # it reads the language from the settings
        script = Path(__file__).resolve().parent.parent / "autostart" / "boot-splash.py"
        try:
            subprocess.run(["nice", sys.executable, str(script), "--render"], check=True,
                           capture_output=True, timeout=180)
        except (OSError, subprocess.SubprocessError):
            log.warning("The start picture keeps its old words", exc_info=True)

    def set_idle_light(self, value: float) -> float:
        """The modelling light, which anyone at the box may change.

        Deliberately not the capture light: that is tied to the calibrated
        exposure, and a guest who changes it ruins every picture afterwards.
        """
        value = round(max(0.0, min(1.0, float(value))), 2)
        self.config.section("gpio")["light_idle_duty"] = value
        self.config.save()
        if self.session.state in ("idle", "await", "choose"):
            self.session._set_light(value)
        self.events.add(tr("Einstelllicht auf {n} % gestellt", n=round(value * 100)))
        return value

    def idle_light(self) -> float:
        return float(self.config.section("gpio").get("light_idle_duty", 0.2))

    def picture(self, name: str) -> Path | None:
        """A picture of this evening: on the stick, or still on its way there."""
        known = self.journal.known(name)
        if known and known["stick"]:
            try:
                return self.usb.find(known)
            except FileNotFoundError:
                log.debug("%s is on a stick that is not there", name)
        path = self.work_dir / Path(name).name
        return path if path.is_file() else None

    #: So many seconds after the last use a photograph goes out of the memory.
    #: The printer may only just have been told about it.
    SPARE_S = 30.0

    def tidy_up(self) -> None:
        """Let go of the photographs that are on the stick, or that nobody wanted.

        Those of a series that failed halfway are among them, and what a crash
        has left behind. The box needs the memory for the next guests.
        """
        # In this order. Whatever is written after this line is not looked at.
        files = [path for path in self.work_dir.iterdir() if path.is_file()]
        needed = self.session.needed()
        if needed is None:
            return
        owed = self.journal.owed("usb") if files else set()
        now = time.monotonic()
        self._spare = {path: self._spare.get(path, now) for path in files
                       if path not in needed and str(path) not in owed}
        for path, since in self._spare.items():
            if now - since >= self.SPARE_S:
                with contextlib.suppress(OSError):
                    path.unlink()

    def wait_for_stick(self, timeout: float) -> bool:
        """Until every picture that was kept is on the stick. False if that does not work.

        Whatever is only in memory by the time the box is switched off is gone.
        """
        end = time.monotonic() + timeout
        while not self.session.settled() or self.journal.owed("usb"):
            if self.usb.missing or time.monotonic() > end:
                return False
            time.sleep(0.1)
        return True

    def stranded(self) -> int:
        """How many pictures are lost if the box is switched off now.

        With a stick that takes them it is none: shutdown() waits for that.
        """
        return self.unsaved if self.session.stick_trouble() else 0

    def _calibrate_step(self, text: str) -> None:
        """What the measurement is doing right now, for the screen to show.

        The first party ended with the box saying "no answer after 75
        seconds, look in the messages". There was nothing to look at: nothing
        had failed, a step was simply still running. Now the screen says
        which one, every second.
        """
        self._calib_step = text
        self._calib_since = time.monotonic()
        log.info("Einmessen: %s", text)

    def calibrate_progress(self) -> dict[str, Any]:
        schritt = getattr(self, "_calib_step", "")
        return {"step": schritt,
                "seconds": round(time.monotonic() - getattr(self, "_calib_since", 0.0), 1)
                if schritt else 0.0}

    def print_picture(self, name: str, copies: int = 1) -> dict[str, Any]:
        path = self.picture(name)
        if path is None:
            return {"ok": False, "error": tr("Bild nicht gefunden")}
        if not self.printer_ok():
            return {"ok": False, "error": tr("Kein Drucker eingerichtet")}
        cfg = self.config.section("printer")
        # A Selphy needs the better part of a minute per picture. At the first
        # party four jobs of the same picture went out inside three minutes,
        # the queue grew to thirty-six, and the printer stopped mid-stream and
        # never came back. So: a short queue, and a clear word instead of
        # another job on the pile.
        try:
            wartet = len(printer_mod.queue())
        except Exception:  # noqa: BLE001 - if the queue cannot be read, carry on
            wartet = 0
        grenze = max(1, int(cfg.get("queue_limit", 3)))
        if wartet >= grenze:
            return {"ok": False,
                    "error": plural(wartet, "Der Drucker hat noch {n} Bild vor sich. Gleich "
                                            "wieder, er braucht pro Bild etwa eine Minute.",
                                    "Der Drucker hat noch {n} Bilder vor sich. Gleich wieder, er "
                                    "braucht pro Bild etwa eine Minute.")}
        try:
            result = printer_mod.print_file(
                path, printer=str(cfg.get("name", "")), media=str(cfg.get("media", "")),
                extra=list(cfg.get("extra_options", [])), copies=copies)
        except Exception as exc:  # noqa: BLE001 - a printer problem must not stop the box
            log.exception("Printing %s failed", path.name)
            self.events.add(tr("Druck fehlgeschlagen: {name}: {error}",
                               name=path.name, error=exc), "error")
            return {"ok": False, "error": str(exc) or tr("Druck fehlgeschlagen")}
        self.events.add(tr("Gedruckt: {name}", name=path.name) if copies <= 1
                        else tr("Gedruckt: {name} ({n}×)", name=path.name, n=copies), "good")
        return {"ok": True, **(result or {})}

    def printer_task(self, what: str) -> dict[str, Any]:
        """What the settings page can do with the printer: look, empty, wake.

        Each of these runs a process and can take seconds, the wake-up most of
        all. The interface calls it on a thread of its own.
        """
        name = str(self.config.section("printer").get("name", ""))
        try:
            if what == "clear":
                weg = printer_mod.cancel_all(name)
                self.events.add(plural(weg, "Warteschlange geleert: {n} Auftrag",
                                       "Warteschlange geleert: {n} Aufträge"),
                                "warn" if weg else "")
                return {"ok": True, "text": self._printer_text(
                    plural(weg, "{n} Auftrag verworfen.", "{n} Aufträge verworfen."), name)}
            if what == "wake":
                printer_mod.wake(name)
                self.events.add(tr("Drucker aufgeweckt: Warteschlange leer, USB neu, Druckdienst "
                                   "neu gestartet"), "good")
                return {"ok": True,
                        "text": self._printer_text(tr("Drucker wurde aufgeweckt."), name)}
            return {"ok": True, "text": self._printer_text("", name)}
        except Exception as fehler:  # noqa: BLE001 - belongs on the screen, not in a crash
            log.exception("Printer task %s failed", what)
            return {"ok": False, "text": str(fehler) or tr("Hat nicht geklappt")}

    def _printer_text(self, vorne: str, name: str = "") -> str:
        """What the printer is, what it has left, and what it is complaining about.

        One line per thing, because this is the page a host opens at eleven
        at night when the queue is not moving. The sheets left come from the
        printer itself: a dye-sub roll is loaded with a fixed number and it
        counts down, which CUPS keeps in the marker attributes.

        `name` is the queue the booth prints on. Without it presence() falls
        back to the CUPS default, which after a change of printer is the
        wrong one - this card reported an idle Selphy while the box was
        printing to the DNP.
        """
        zeilen = [vorne] if vorne else []
        try:
            zustand = printer_mod.presence(name)
        except Exception as fehler:  # noqa: BLE001
            return "\n".join(zeilen + [tr("Drucker nicht erreichbar: {error}",
                                          error=fehler)]).strip()
        if not zustand.get("queue"):
            zeilen.append(tr("Kein Drucker eingerichtet."))
            return "\n".join(zeilen).strip()

        if zustand.get("stopped"):
            lage = mark("Drucker „{name}“ ist angehalten.")
        elif zustand.get("attached") is False:
            lage = mark("Drucker „{name}“ ist nicht angesteckt.")
        elif zustand.get("busy"):
            lage = mark("Drucker „{name}“ druckt gerade.")
        else:
            lage = mark("Drucker „{name}“ ist bereit.")
        zeilen.append(tr(lage, name=zustand["queue"]))

        medien = zustand.get("media") or {}
        if medien.get("sheets") is not None:
            rest = (mark("Medium: {media}, noch {n} Blatt.") if medien.get("percent") is None
                    else mark("Medium: {media}, noch {n} Blatt ({percent} %)."))
            zeilen.append(plural(medien["sheets"], rest, rest,
                                 media=medien.get("media") or tr("unbekannt"),
                                 percent=medien.get("percent")))
        elif medien.get("note"):
            zeilen.append(tr("Medium: {media}", media=medien["note"]))

        meldung = zustand.get("message") or ""
        grund = zustand.get("reason") or ""
        if meldung:
            zeilen.append(tr("Meldung: {message}", message=meldung))
        if grund and grund not in ("none", meldung):
            zeilen.append(tr("Hinweis: {message}", message=grund))

        try:
            wartet = len(printer_mod.queue())
        except Exception:  # noqa: BLE001
            wartet = -1
        if wartet > 0:
            zeilen.append(plural(wartet, "{n} Auftrag wartet.", "{n} Aufträge warten."))
        elif wartet == 0:
            zeilen.append(tr("Warteschlange ist leer."))
        return "\n".join(zeilen).strip()

    def upload_state(self, name: str) -> dict[str, Any]:
        """Where this picture stands on its way into the gallery.

        Five answers, and the screen says each of them in plain words: off,
        on its way, in the gallery, waiting for a network that is not there,
        or for room in the event. Anything else would be an empty space and a
        guest wondering whether the box took the picture at all.
        """
        if not self.eventpics.enabled():
            return {"state": "aus"}
        link = self.link_for(name)
        if link:
            return {"state": "fertig", "link": link}
        zustand = None
        if self.journal is not None:
            try:
                zustand = self.journal.state_for(Path(name).name, "eventpics")
            except Exception:  # noqa: BLE001 - a missing answer must not stop the screen
                log.debug("Upload state for %s unreadable", name, exc_info=True)
        if zustand is None and self.session.keeping(name):
            zustand = "pending"         # kept, but not in the journal yet
        if zustand in ("pending", "working"):
            if not self.eventpics_reachable():
                return {"state": "wartet"}
            return {"state": "voll" if self.eventpics.no_room else "laeuft"}
        if zustand == "failed":
            return {"state": "wartet"}
        return {"state": "aus" if zustand is None else "laeuft"}

    def eventpics_reachable(self) -> bool:
        """Whether the last connection check found the gallery."""
        letzte = getattr(self, "_netz_ok", None)
        return bool(letzte) if letzte is not None else True

    def link_for(self, name: str) -> str | None:
        """The direct link to an uploaded picture, and nothing else."""
        try:
            return self.eventpics.link_fuer(Path(name).name) or None
        except Exception:  # noqa: BLE001 - no link is a perfectly normal state
            return None

    # -- settings area --------------------------------------------------------------
    # Everything here can take seconds and waits on camera frames. The native
    # interface therefore never calls it from its own thread: the camera
    # events run there too, and the call would be waiting on itself.

    def set_light_preset(self, preset: str) -> None:
        """Modelling or capture light for aiming, without storing anything."""
        key = "light_capture_duty" if preset == "capture" else "light_idle_duty"
        duty = float(self.config.section("gpio").get(key, 0.2))
        self.session._set_light(max(0.0, min(1.0, duty)))

    #: What the light search aims for, as exposure time multiplied by gain: the
    #: short frame of SHARP_US, with a gain of four making up for a dimmer
    #: lamp. That much gain costs a good tenth of the detail and nobody sees it
    #: on a print. This used to ask for the short frame without any gain, and
    #: from two metres away only a lamp at full power delivers that.
    LIGHT_TARGET_US = 4.0 * SHARP_US
    #: Close enough to stop searching. Chasing the last few per cent would
    #: cost another measurement for a difference nobody sees.
    LIGHT_TOLERANCE = 0.25
    #: Below this the lamp is off in all but name.
    LIGHT_MIN_DUTY = 0.05
    #: Measurements the search may spend. Each one costs a few seconds.
    LIGHT_TRIES = 3
    #: How long a calibration waits for a lamp that is still being connected.
    #: On a box that was only just switched on that takes half a minute.
    LAMP_WAIT_S = 20.0

    def _lamp_ready(self) -> bool:
        """Whether the lamp can be told anything at all."""
        light = self.light
        if not getattr(light, "monitored", False):
            return True
        if not light.connected:
            self._calibrate_step(tr("Leuchte wird verbunden"))
            until = time.monotonic() + self.LAMP_WAIT_S
            while not light.connected and time.monotonic() < until:
                time.sleep(0.2)
        return bool(light.connected)

    def _light_to(self, duty: float, at_least_s: float) -> None:
        """Set the lamp for a measurement, and wait until it is that bright.

        What is measured on the way there is wrong for the whole evening.
        """
        self.session._set_light(duty)
        time.sleep(at_least_s)
        deadline = time.monotonic() + 5
        while self.light.settles_in() > 0 and time.monotonic() < deadline:
            time.sleep(0.05)

    def _tune_capture_light(self, start: float, ramp_s: float) -> dict[str, Any]:
        """Find the dimmest capture light that still freezes movement.

        Two things pull against each other. Too little light and the exposure
        grows until everyone who moves is a smear. Too much and the guests are
        dazzled - the complaint that started all of this. The best setting is
        the *lowest* one that still hits the target, not the brightest the
        lamp can manage.

        The camera reports what it needed: exposure time multiplied by gain is
        how short of light it was. That scales with the lamp, so one
        measurement predicts the next setting.

        Two rules keep this honest. Every value it can return has been
        measured - an earlier version handed back the last extrapolation and
        proposed 100 % off the back of a reading taken at 56 %. And if more
        lamp does not mean less demand, something else is lighting the scene -
        daylight through a window - and the search gives up instead of
        chasing a number it cannot influence.
        """
        messungen: list[dict[str, Any]] = []

        def miss(wert: float) -> float | None:
            self._light_to(wert, max(ramp_s, 0.4))
            try:
                m = self.camera.measure_exposure()
            except Exception:  # noqa: BLE001 - the search is a bonus, not the job
                log.exception("Light search: measuring failed")
                return None
            us = m.get("exposure_time_us")
            if not us:
                return None
            gain = float(m.get("analogue_gain") or 1.0)
            bedarf = float(us) * gain
            messungen.append({"duty": round(wert, 2), "exposure_time_us": us,
                              "analogue_gain": round(gain, 2), "demand": round(bedarf)})
            return bedarf

        duty = max(self.LIGHT_MIN_DUTY, min(1.0, float(start)))
        bedarf = miss(duty)
        if bedarf is None:
            return {"duty": round(duty, 2), "steps": messungen, "note": "no reading"}

        hinweis = ""
        for _ in range(self.LIGHT_TRIES - 1):
            neu = duty * bedarf / self.LIGHT_TARGET_US
            neu = max(self.LIGHT_MIN_DUTY, min(1.0, neu))
            if abs(neu - duty) < max(0.03, 0.1 * duty):
                break
            neu_bedarf = miss(neu)
            if neu_bedarf is None:
                break
            if neu > duty and neu_bedarf > bedarf * 0.92:
                # More lamp, no less demand: this scene is lit by something
                # the box does not control. Keep what the host had.
                hinweis = "ambient light"
                break
            duty, bedarf = neu, neu_bedarf

        if hinweis:
            return {"duty": round(float(start), 2), "steps": messungen, "note": hinweis}
        grenze = self.LIGHT_TARGET_US * (1 + self.LIGHT_TOLERANCE)
        taugt = [m["duty"] for m in messungen if m["demand"] <= grenze]
        gewaehlt = min(taugt) if taugt else max(m["duty"] for m in messungen)
        return {"duty": gewaehlt, "steps": messungen,
                "note": "" if taugt else "not enough"}

    #: What a calibration finds, and what the way back to it restores.
    MEASURED = ("exposure_time_us", "analogue_gain", "colour_gain_red",
                "colour_gain_blue", "lens_position")

    def _photo_light(self) -> dict[str, Any]:
        """The light the photographs are taken in, as far as the box sets it."""
        light_cfg = self.config.section("light")
        return {"kind": str(light_cfg.get("kind", "pwm")),
                "duty": round(float(self.config.section("gpio")
                                    .get("light_capture_duty", 1.0)), 3),
                "cct": light_cfg.get("cct") if getattr(self.light, "tunable", False)
                else None}

    def measured(self) -> dict[str, Any] | None:
        """What the last calibration found, at the brightness set now.

        `changed` says whether the light has been set differently since: an
        exposure fits only the light it was measured in. None when this box
        has never been calibrated, or only by a version that kept no record.
        """
        camera_cfg = self.config.section("camera")
        found = camera_cfg.get("measured")
        if not found:
            return None
        stops = exposure_bias(camera_cfg.get("controls", {})) - found["exposure_bias_ev"]
        exposure, gain = self.camera.shifted(found["exposure_time_us"],
                                             found["analogue_gain"], stops)
        return {**found, "exposure_time_us": exposure, "analogue_gain": gain,
                "changed": found["light"] != self._photo_light()}

    def by_hand(self, *keys: str) -> bool:
        """Whether one of these stands somewhere else than the calibration left it."""
        found = self.measured() or {}
        controls = self.config.section("camera").get("controls", {})
        for key in keys or self.MEASURED:
            measured, now = found.get(key), controls.get(key)
            if measured is not None and now is not None \
                    and abs(float(now) - measured) > 0.02 * abs(measured):
                return True
        return False

    def restore_measured(self) -> None:
        """Back to what was measured, whatever has been tried by hand since."""
        found = self.measured()
        if found is not None:
            self._use_controls({key: found[key] for key in self.MEASURED
                                if found.get(key) is not None})

    def set_brightness(self, bias: float) -> None:
        """Lighter or darker photographs, at once.

        What was measured stays as it is, only what is made of it moves. It
        used to take another calibration, with somebody standing at the mark,
        to find out what one step does.
        """
        camera_cfg = self.config.section("camera")
        controls = camera_cfg.setdefault("controls", {})
        base = camera_cfg.get("measured")
        if not base or self.by_hand("exposure_time_us", "analogue_gain"):
            base = {"exposure_time_us": controls.get("exposure_time_us", 8000),
                    "analogue_gain": controls.get("analogue_gain", 2.0),
                    "exposure_bias_ev": exposure_bias(controls)}
        # From the measurement itself where there is one, not from the last
        # step. In a dim room the camera reaches the end of what it can do and
        # a step is cut short: counted from there, one up and one down would
        # end darker than it began.
        exposure, gain = self.camera.shifted(float(base["exposure_time_us"]),
                                             float(base["analogue_gain"]),
                                             bias - base["exposure_bias_ev"])
        self._use_controls({"exposure_bias_ev": bias, "exposure_time_us": exposure,
                            "analogue_gain": gain})

    def _use_controls(self, values: dict[str, Any]) -> None:
        controls = self.config.section("camera").setdefault("controls", {})
        controls.update(values)
        self.camera.apply_controls(controls)
        self.config.save()

    def calibrate(self, tune_light: bool = True) -> dict[str, Any]:
        """Measure exposure, white balance and focus, and pin them down.

        Under the capture light, not the modelling light: measured under the
        weaker one, every real picture would be overexposed.

        With `tune_light`, the capture light is searched for first and the
        measurement then happens under what was found. The two belong
        together: an exposure measured under one brightness is wrong under
        another, so either both are kept or neither is.
        """
        gpio_cfg = self.config.section("gpio")
        capture_duty = float(gpio_cfg.get("light_capture_duty", 1.0))
        ramp_s = self.session._light_ramp_s()
        result: dict[str, Any] = {}
        self._calibrate_step(tr("Licht wird gesucht") if tune_light else tr("Wird vorbereitet"))
        lamp = self._lamp_ready()
        if not lamp:
            # Measured all the same: with a broken lamp the light of the room
            # is what the evening has. But it has to be said, because once the
            # lamp is back every picture would be far too bright.
            tune_light = False
            result["lamp"] = {"note": tr("Die Leuchte war nicht verbunden, gemessen wurde ohne "
                                         "sie. Sobald sie an ist, bitte noch einmal einmessen.")}
            self.events.add(tr("Einmessen: Leuchte nicht verbunden, ohne sie gemessen"), "warn")
        # The search sets the lamp so that a moving hand is frozen. That is
        # the right default for somebody setting up their first booth, and
        # the wrong one for a host who has already chosen how bright the
        # pictures should be - so it can be switched off and then nothing
        # touches the capture light.
        if tune_light and not bool(gpio_cfg.get("light_auto_search", True)):
            tune_light = False
            result["light_search"] = "off"
        if tune_light:
            self._calibrate_step(tr("Aufnahmelicht wird gesucht"))
            gefunden = self._tune_capture_light(capture_duty, ramp_s)
            result["light"] = {"before": round(capture_duty, 2),
                               "after": gefunden["duty"], "steps": gefunden["steps"]}
            capture_duty = gefunden["duty"]
        result["measured_at_duty"] = capture_duty
        self._light_to(capture_duty, max(ramp_s, 0.3))
        camera = self.camera
        try:
            # Three steps, and no fourth one: there used to be one that
            # photographed a still and amplified it until it was as bright as
            # the live image. The two came out of two different sensor modes
            # then. Now the photograph is a frame of the stream the guests are
            # looking at, so it is that brightness already.
            schritte = [("exposure", tr("Belichtung wird gemessen"), camera.measure_exposure),
                        ("white_balance", tr("Weißabgleich wird gemessen"),
                         camera.measure_white_balance)]
            if camera.has_autofocus:
                # Last, because it looks at the picture: by now that has the
                # brightness it will have in the evening.
                schritte.append(("focus", tr("Schärfe wird gesucht, bitte still stehen"),
                                 camera.autofocus))
            for name, sagen, func in schritte:
                self._calibrate_step(sagen)
                try:
                    result[name] = func()
                except Exception as exc:  # noqa: BLE001 - report per step
                    log.exception("Calibration step %s failed", name)
                    result[name] = {"error": str(exc) or exc.__class__.__name__}
            seen = self._look()
        finally:
            self.session._set_light(self.idle_light())
        for name, failed, missed in (
                ("exposure", mark("Einmessen: Belichtung fehlgeschlagen: {error}"),
                 mark("Einmessen: Belichtung kam nicht zur Ruhe, alter Wert bleibt")),
                ("white_balance", mark("Einmessen: Weißabgleich fehlgeschlagen: {error}"),
                 mark("Einmessen: Weißabgleich kam nicht zur Ruhe, alter Wert bleibt")),
                ("focus", mark("Einmessen: Schärfe fehlgeschlagen: {error}"),
                 mark("Einmessen: Schärfe nicht gefunden, alter Wert bleibt"))):
            step = result.get(name) or {}
            if step.get("error"):
                self.events.add(tr(failed, error=step["error"]), "error")
            elif step.get("settled") is False:
                self.events.add(tr(missed), "warn")
        exposure = result.get("exposure") or {}
        sharp = bool((result.get("focus") or {}).get("ok"))
        if exposure.get("settled"):
            self.events.add(
                tr("Eingemessen: {us} µs, Verstärkung {gain}, {lux} lx, Linse {lens}" if sharp
                   else "Eingemessen: {us} µs, Verstärkung {gain}, {lux} lx",
                   us=exposure.get("exposure_time_us"),
                   gain=decimal(exposure.get("analogue_gain")),
                   lux=decimal(exposure.get("lux")),
                   lens=decimal(result["focus"]["lens_position"]) if sharp else ""), "good")
        licht = result.get("light")
        if licht and abs(licht["after"] - licht["before"]) > 0.005:
            gpio_cfg["light_capture_duty"] = licht["after"]
            self.events.add(tr("Aufnahmelicht eingestellt: {after} % statt {before} %",
                               after=round(licht["after"] * 100),
                               before=round(licht["before"] * 100)), "good")
        if exposure.get("settled"):
            self._calibrate_step(tr("Licht im Raum wird gemessen"))
            self._light_to(self.idle_light(), max(ramp_s, 0.3))
            # Kept beside the values in use, so that the settings can say
            # what is normal for this room, and find the way back to it.
            camera_cfg = self.config.section("camera")
            controls = camera_cfg.get("controls", {})
            camera_cfg["measured"] = {
                "at": round(time.time()), "light": self._photo_light(),
                "exposure_bias_ev": exposure_bias(controls),
                **{key: controls.get(key) for key in self.MEASURED},
                # What was not found is not a measurement, even though a value
                # is still in use.
                "sharp": sharp or not camera.has_autofocus,
                "lamp": lamp,
                # For drift.py: the same view once with the light of the
                # photographs and once without.
                "look": {**seen, "room": camera.current_lux(), "usual": None} if seen else None}
            if not sharp:
                camera_cfg["measured"]["lens_position"] = None
                if seen:
                    camera_cfg["measured"]["look"]["sharp"] = None
        self.config.save()
        return {"ok": True, **result}

    def _look(self) -> dict[str, Any] | None:
        try:
            return self.camera.look()
        except Exception:  # noqa: BLE001 - the calibration stands without it
            log.exception("Could not look at the calibrated picture")
            return None

    def test_shot(self, countdown_s: float = 3.0) -> dict[str, Any]:
        return self.session.test_shot(countdown_s)

    def _verbindungen_merken(self, data: dict[str, Any]) -> None:
        """Write every change into the log.

        If the radio link to the lamp drops halfway through the evening,
        nobody sees it - the pictures merely lack the capture light, and the
        next day no one knows when it started. So every change is listed
        under "Meldungen", with a time.
        """
        # The screen asks this when it has to tell "on its way" from "waiting
        # for a network": one remembered flag, written where the status is
        # fetched anyway.
        netz = data.get("network") or {}
        was_online = getattr(self, "_netz_ok", None)
        self._netz_ok = bool(netz.get("online", netz.get("reachable", True)))
        if self._netz_ok and was_online is False and self.journal is not None:
            # No point in waiting out the last failure: everything goes up now.
            self.journal.wake("eventpics")
        vorher = getattr(self, "_conn_seen", None)
        lampe = data["lamp"]
        drucker = data["printer"]
        tasten = data["touch"]
        jetzt = {"lamp": bool(lampe["connected"]) if lampe["monitored"] else None,
                 "printer": drucker["attached"],
                 "touch": tasten["present"]}
        if vorher is None:
            self._conn_seen = jetzt
            return
        if jetzt["lamp"] is not None and jetzt["lamp"] != vorher.get("lamp"):
            if jetzt["lamp"]:
                self.events.add(tr("Leuchte wieder verbunden"), "good")
            else:
                self.events.add(tr("Verbindung zur Leuchte verloren"), "error")
        if jetzt["touch"] is not None and jetzt["touch"] != vorher.get("touch"):
            if jetzt["touch"]:
                self.events.add(tr("Touchscreen wieder da"), "good")
            else:
                self.events.add(tr("Touchscreen verloren"), "error")
        if jetzt["printer"] != vorher.get("printer"):
            if jetzt["printer"]:
                self.events.add(tr("Drucker angesteckt"), "good")
            elif jetzt["printer"] is False:
                self.events.add(tr("Drucker abgesteckt"), "warn")
        self._conn_seen = jetzt

    DRIFTED = {"dark": mark("Die Fotos werden zu dunkel, es ist weniger Licht da als beim "
                            "Einmessen"),
               "bright": mark("Die Fotos werden zu hell, es ist mehr Licht da als beim Einmessen"),
               "yellow": mark("Die Fotos werden zu gelb, das Licht ist gelber als beim Einmessen"),
               "blue": mark("Die Fotos werden zu blau, das Licht ist blauer als beim Einmessen"),
               "blurred": mark("Die Fotos werden unscharf, bitte die Linse ansehen")}

    def _note_drift(self, drift: dict[str, Any]) -> None:
        """Once when it begins and once when it is over, never every three seconds."""
        what, calibrated = drift["what"], (self.measured() or {}).get("at")
        before, since = getattr(self, "_drift_noted", ("", calibrated))
        if what and what != before:
            self.events.add(tr(self.DRIFTED[what]), "warn")
        elif before and not what and since == calibrated and not drift["accepted"]:
            self.events.add(tr("Die Fotos passen wieder zum Einmessen"), "good")
        self._drift_noted = (what, calibrated)

    def reload_light(self) -> dict[str, Any]:
        """Rebuild the lamp after the settings switched to a different kind.

        Without this the change would only take effect on the next start - and
        whoever just connected a lamp wants to try it now.
        """
        from booth.hardware.light import describe  # noqa: PLC0415

        try:
            self.light.stop()
        except Exception:  # noqa: BLE001 - the old lamp must not hold up the new one
            log.debug("Could not stop the old light", exc_info=True)
        neu = create_light(self.config, self.gpio)
        self.light = neu
        if self.session is not None:
            self.session.light = neu
        try:
            neu.set(self.idle_light())
        except Exception:  # noqa: BLE001
            log.debug("Could not set the modelling light after switching", exc_info=True)
        self.events.add(tr("Leuchte umgestellt auf {kind}", kind=neu.kind))
        return describe(neu)

    def choose_lamp(self, kind: str) -> dict[str, Any]:
        """Use this kind of lamp from now on, and have it give a sign.

        Takes some seconds, so never on the interface's thread.
        """
        self.config.section("light")["kind"] = kind
        self.config.save()
        self.reload_light()
        self.lamp_sign()
        return {"ok": True}

    def pair_lamp(self, say: Callable[[str], None]) -> dict[str, Any]:
        """Take over a Godox lamp that has been reset, and use it from now on.

        Takes half a minute, so never on the interface's thread. `say` is told
        what is being done.
        """
        from booth.hardware import godox_pairing  # noqa: PLC0415
        from booth.hardware.light import mesh_state_path  # noqa: PLC0415

        if self.light.kind == "godox":
            # Two on the air would be in each other's way. And the last word of
            # this one is still being written: not on top of the new keys.
            self.light.stop()
            wait_for_writes()
        try:
            address = godox_pairing.pair(
                self.base_dir, mesh_state_path(self.config, self.base_dir), say)
        except godox_pairing.PairingError as exc:
            self.reload_light()
            return {"ok": False, "error": str(exc)}
        self.config.section("light").update(kind="godox", address=address)
        self.config.save()
        self.reload_light()
        if not self.light.connected:
            return {"ok": False, "error": tr("Die Leuchte gehört jetzt zur Fotobox, meldet sich "
                                             "aber nicht. Schalte sie einmal aus und wieder ein.")}
        self.lamp_sign()
        return {"ok": True}

    def lamp_sign(self) -> None:
        """The lamp itself says that it listens: it burns brighter for two seconds."""
        self.session._set_light(0.6)
        time.sleep(2.0)
        self.session._set_light(self.idle_light())

    def find_printer(self) -> None:
        """Look for a printer once more. It may have been switched on after the booth."""
        note = _find_printer(self.config)
        if note:
            self.events.add(note, "good")

    def shutdown(self) -> dict[str, Any]:
        """Shut the system down cleanly.

        Via sudo with one narrowly scoped permission that setup.sh installs:
        the box does not run as root, and logind otherwise asks a confirmation
        for powering off that nobody can answer on a touchscreen. The light
        goes out first - otherwise a radio lamp keeps burning with nothing
        left to hear from the box.
        """
        import subprocess  # noqa: PLC0415
        import threading as _threading  # noqa: PLC0415

        self.events.add(tr("Box wird heruntergefahren"))

        def spaeter() -> None:
            # A short wait, so the farewell notice still gets painted.
            time.sleep(0.8)
            # The lamp belongs in here, not on the caller's thread. Switching
            # it off waits for the radio thread, and that wait used to block
            # the interface: under Wayland a painted screen is not on the
            # glass until the event loop turns once more, so the farewell
            # notice appeared seconds after the tap, or not at all.
            try:
                self.light.stop()
            except Exception:  # noqa: BLE001 - switching off comes first
                log.debug("Could not switch the light off before shutdown", exc_info=True)
            if not self.mock:
                # Or it would come out of the printer at the next party.
                try:
                    printer_mod.cancel_all()
                except Exception:  # noqa: BLE001 - no printer, no CUPS: nothing to cancel
                    log.debug("Could not empty the print queue", exc_info=True)
            # From here on the program is ended from outside, without a chance
            # to finish anything.
            if not self.wait_for_stick(20.0):
                log.error("Switched off with pictures that are not on the stick")
            wait_for_writes()
            # Without the message to everybody who is logged in: it would stand
            # on the black screen between this one and the next. A booth set up
            # before 2027 has no permission for that yet and takes the second.
            for befehl in (["sudo", "-n", "/usr/sbin/shutdown", "-h", "--no-wall", "now"],
                           ["sudo", "-n", "/usr/sbin/shutdown", "-h", "now"],
                           ["systemctl", "poweroff"]):
                try:
                    subprocess.run(befehl, timeout=10, capture_output=True, check=True)
                    return
                except Exception:  # noqa: BLE001 - then try the next route
                    log.warning("Shutdown via %s failed", befehl[0], exc_info=True)

        _threading.Thread(target=spaeter, name="shutdown", daemon=True).start()
        return {"ok": True}

    def eventpics_events(self) -> dict[str, Any]:
        """The account's events and albums, to pick from instead of typing out."""
        from booth.eventpics import EventPicsError  # noqa: PLC0415

        full = self.eventpics.no_room
        try:
            data = self.eventpics.events_and_albums()
        except EventPicsError as exc:
            return {"ok": False, "error": str(exc)}
        if full and not self.eventpics.no_room and self.journal is not None:
            self.journal.wake("eventpics")      # there is room again
        events = []
        for ev in ((data.get("events") if isinstance(data, dict) else None) or []):
            events.append({
                "linkId": ev.get("linkId") or ev.get("id"),
                "title": ev.get("title") or ev.get("name") or "",
                "albums": [{"id": a.get("id") or a.get("albumId"),
                            "title": a.get("title") or a.get("name") or ""}
                           for a in (ev.get("albums") or [])],
            })
        return {"ok": True, "events": events}

    def scan_begin(self) -> None:
        """Camera ready for something held up close. Always paired with the end."""
        self.camera.begin_close_up()

    def scan_end(self) -> None:
        self.camera.end_close_up()

    def _scan_text(self) -> tuple[str, dict[str, Any] | None]:
        """The code in front of the lens, or a result saying why there is none."""
        try:
            pixels = self.camera.preview_array()
        except Exception as exc:  # noqa: BLE001 - reported on the screen
            return "", {"ok": False, "gefunden": False, "error": tr("Kein Kamerabild: {error}",
                                                                    error=exc)}
        return self.eventpics.dekodieren(pixels), None

    def wifi_scan_tick(self) -> dict[str, Any]:
        """One look at the live image for a Wi-Fi code.

        The decoder belongs to the EventPics part because that is what it was
        written for; what the characters mean is decided here.
        """
        from booth.hardware import wifi  # noqa: PLC0415

        text, fehler = self._scan_text()
        if fehler is not None:
            return fehler
        if not text:
            return {"ok": False, "gefunden": False}
        daten = wifi.from_code(text)
        if daten is None:
            return {"ok": False, "gefunden": True,
                    "error": tr("Das ist kein WLAN-Code. Am Telefon steht er in den "
                                "WLAN-Einstellungen unter Teilen, sonst auf der Karte vom Router.")}
        return {"ok": True, "gefunden": True, **daten}

    def eventpics_scan_tick(self) -> dict[str, Any]:
        """One look at the live image. Scanning is trying, not photographing."""
        try:
            pixels = self.camera.preview_array()
        except Exception as exc:  # noqa: BLE001 - reported on the screen
            return {"ok": False, "gefunden": False, "error": tr("Kein Kamerabild: {error}",
                                                                error=exc)}
        result = self.eventpics.vom_bild(pixels)
        if result.get("ok") and self.journal is not None:
            self.journal.wake("eventpics")
        return result

    def eventpics_status(self) -> dict[str, Any]:
        data = self.eventpics.status()
        data["queue"] = self.journal.stats("eventpics")
        data["qr_possible"] = self.eventpics.qr_moeglich()
        return data

    def compose_preview(self, choice: Choice) -> SheetPreview | None:
        """The sheet for the settings, kept per template.

        Going back and forth between the templates then costs nothing at
        all; only a changed caption or background draws again.
        """
        settings = self.session.settings
        name = choice.scene or choice.layout
        wanted = (choice, choice.words(settings))
        kept = self.previews.get(name)
        if kept is not None and kept[0] == wanted and kept[1].sheet.exists():
            return kept[1]
        preview = compose_sheet_preview(self.capture_dir, choice, settings)
        if preview is not None:
            self.previews[name] = (wanted, preview)
        return preview

    def _choice(self, choice_id: str) -> Choice:
        """An entry of the guests' row, or the bare arrangement of that name."""
        return self.session.choice_for(choice_id) or self.session.bare_choice(choice_id)

    def sheet_base(self, choice_id: str, draw: bool = True) -> Path | None:
        """The sheet the guest screen shows between two shots of a series.

        Takes the entry and not the arrangement, because the design and the
        caption belong to the entry now: the sheet shown between shots has
        to be the sheet that comes out of the printer.
        """
        return sheet_base(self.capture_dir, self._choice(choice_id), self.session.settings,
                          draw=draw)

    def scene_art(self, choice_id: str) -> Path | None:
        """A scene's artwork with its openings still open, or nothing.

        Only ever looked up. sheet_base writes it beside the flattened
        sheet, so whoever has one has the other.
        """
        if not self._choice(choice_id).scene:
            return None
        flat = self.sheet_base(choice_id, draw=False)
        return flat.with_name(flat.name.replace("base-", "art-", 1)) if flat else None

    def scene_thumbnail(self, scene_id: str) -> Path | None:
        """The small picture of a scene for the catalogue, its number painted in."""
        from booth.scenes import thumbnail  # noqa: PLC0415

        return thumbnail(scene_id, self.capture_dir / "layouts")

    def background_swatch(self, style: str) -> Path:
        from booth.overlays import build_background  # noqa: PLC0415

        target = self.capture_dir / "layouts" / f"swatch-{style}.png"  # see warm_backgrounds
        build_background((360, 240), style, target)
        return target

    def _netz_host(self) -> str:
        """Which host the network check tests against.

        Not some well-known server: all that counts is whether the box can
        reach the one it actually talks to. A guest network that lets Google
        through and nothing else would otherwise report "online".
        """
        from urllib.parse import urlparse  # noqa: PLC0415

        return urlparse(self.eventpics.basis).hostname or "api.event.pics"

    def _look_at_stick(self) -> dict[str, Any]:
        """What there is to know about the stick, and what follows from it."""
        came = self.usb.poll_presence()
        self.journal.stick = self.usb.id
        for worker in self.workers:
            # Pictures may have waited for this one, or are on it and not
            # uploaded yet. And one that does not take any is tried every time:
            # until it does, nobody can take a picture.
            if came or (worker.sink == "usb" and self.usb.stuck):
                self.journal.wake(worker.sink)
                worker.call()
        waiting = len(self.journal.owed("usb"))
        if waiting and self.usb.away_s > PARTY_S:
            self.journal.give_up("usb")
            self.events.add(plural(
                waiting, "Seit Stunden kein USB-Stick: {n} nicht gespeichertes Bild gelöscht",
                "Seit Stunden kein USB-Stick: {n} nicht gespeicherte Bilder gelöscht"), "warn")
            waiting = 0
        self.unsaved = waiting
        self.tidy_up()
        return {**self.usb.status(), "pending": waiting}

    def status(self) -> dict[str, Any]:
        """Everything the status panel shows.

        Some values cost a process (printer, USB stick). The interface
        therefore does not fetch this on the paint tick but on a thread of its
        own.
        """
        usb = self._look_at_stick()
        drucker = self.printer_state()
        data: dict[str, Any] = {
            "usb": usb,
            "camera_ok": getattr(self.camera, "backend", "") != "mock",
            "printer_ok": bool(drucker["ready"]),
            "printer": drucker,
            "lamp": light_connection(self.light),
            "touch": touch_status(),
            "network": network_status(self._netz_host()),
            "eventpics": {**self.eventpics.status(), "queue": self.journal.stats("eventpics")},
        }
        self._verbindungen_merken(data)
        # Calibrated once means: correct only as long as the light stays, see
        # drift.py. The room is only looked at while nobody poses in it and
        # nobody turns the light up and down in the settings.
        lux_now = None
        if self.session.state in ("idle", "await", "review", "done"):
            lux_now = getattr(self.camera, "current_lux", lambda: None)()
            if lux_now and self.session.state == "idle" and self.guests_allowed.is_set():
                self.drift.room(lux_now)
        data["light"] = {"lux": lux_now, "drift": self.drift.state()}
        self._note_drift(data["light"]["drift"])
        sysmon = self.sysmon
        memory = sysmon.memory()
        disk = sysmon.disk()
        data["system"] = {
            "temperature_c": sysmon.temperature(),
            "cpu_percent": sysmon.cpu_percent(),
            "cpu_mhz": sysmon.cpu_mhz(),
            "cpu_mhz_max": sysmon.cpu_mhz_max(),
            "memory_used_percent": memory.get("used_percent"),
            "memory_used_mb": memory.get("used_mb"),
            "memory_total_mb": memory.get("total_mb"),
            "swap_used_mb": memory.get("swap_used_mb"),
            "disk_free_gb": disk.get("free_gb"),
            "disk_total_gb": disk.get("total_gb"),
            "uptime_s": sysmon.uptime_s(),
        }
        return data


def build_backend(config_path: Path | None = None, data_dir: Path | None = None) -> Backend:
    """Builds everything and starts the background workers.

    `data_dir` is where the journal and the messages are kept. A test names a
    folder of its own and leaves no trace in those of the booth.

    The real camera is only prepared, not started: the interface first
    attaches its preview widget to the camera and starts it itself. The other
    way round, picamera2 created an invisible preview of its own.
    """
    config = Config(config_path)
    use_mock = resolve_mock(config.get("app", "mock", "auto"))

    base_dir = Path(__file__).resolve().parent.parent
    data_dir = data_dir or base_dir
    capture_dir = base_dir / config.get("app", "capture_dir", "captures")
    capture_dir.mkdir(parents=True, exist_ok=True)
    # The addresses of uploaded pictures, from before December 2026.
    (capture_dir / "eventpics-links.json").unlink(missing_ok=True)
    work_dir = _work_dir(config, capture_dir)

    camera, camera_note = _start_camera(config, work_dir, use_mock)
    gpio, gpio_note = _start_gpio(config, use_mock)
    leds, leds_note = _start_leds(config, use_mock)
    # What the lamp hangs off is in the configuration: a home-made 12 V panel
    # on a MOSFET, a Godox over Bluetooth, or a bought one with no remote.
    _light_cfg = config.section("light")
    # "cct" has to be written out, not left to a default inside the lamp: the
    # slider in the settings clamps a missing value to its minimum, and the
    # screen would then claim 2800 K while the lamp burns at 5600.
    _ergaenzt = False
    for _schluessel, _vorgabe in (("kind", "pwm"), ("address", ""), ("mesh_state", ""),
                                  ("dmx_port", "/dev/ttyUSB0"), ("dmx_channel", 1),
                                  ("cct", 5600)):
        if _schluessel not in _light_cfg:
            _light_cfg[_schluessel] = _vorgabe
            _ergaenzt = True
    if _ergaenzt:
        # Written to the file, not just held in memory. Otherwise the file and
        # the screen disagree, and the next person to read the file by hand
        # draws the wrong conclusion.
        config.save()
    light = create_light(config, gpio)
    drucker_notiz = _find_printer(config)
    printer_state = _printer_probe(
        printer_mod, name=lambda: str(config.section("printer").get("name", "")))
    sysmon = SystemMonitor(capture_dir)
    sysmon.start()
    notes = [note for note in (camera_note, gpio_note, leds_note, light.note,
                               drucker_notiz) if note]

    events = EventLog(data_dir / "events.log")
    events.add(tr("Fotobox gestartet"))

    # The caption size used to be a percentage of a size derived from the text
    # area, which meant the same number gave a different size on every layout.
    # It is millimetres on the print now; convert once so an existing box keeps
    # the look it had instead of silently changing.
    _booth_cfg = config.section("booth")
    if "caption_size_mm" not in _booth_cfg and "caption_scale" in _booth_cfg:
        try:
            # Only PAPER_MM is fetched locally. Importing build_layouts here
            # would make it a local of build_backend - and every nested
            # function would see it as conditionally assigned.
            from booth.layouts import PAPER_MM  # noqa: PLC0415

            active = (_booth_cfg.get("enabled_layouts") or ["grid4"])[0]
            layout = build_layouts().get(active)
            area = layout.text_area if layout else None
            if area is not None:
                _, _, area_w, area_h = area.px(layout.canvas)
                factor = 0.30 if area_w / max(area_h, 1) > 2.2 else 0.17
                px = area_h * factor * float(_booth_cfg["caption_scale"]) / 100.0
                dpi = layout.canvas[0] / (PAPER_MM[0] / 25.4)
                _booth_cfg["caption_size_mm"] = round(px / dpi * 25.4, 1)
            else:
                _booth_cfg["caption_size_mm"] = 4.5
        except Exception:  # noqa: BLE001 - a default is better than no start
            log.exception("Could not convert caption_scale, using the default")
            _booth_cfg["caption_size_mm"] = 4.5
        _booth_cfg.pop("caption_scale", None)
        config.save()
        log.info("caption_scale converted to %.1f mm", _booth_cfg["caption_size_mm"])

    # The modelling light belongs on from the moment the box is switched on -
    # it is what guests see when they walk up, and it was staying dark until
    # something else happened to set it.
    #
    # Through the light layer, not around it via GPIO: with a bought lamp
    # attached, the home-made panel on the GPIO would otherwise have come on
    # and stayed on all evening. Seen exactly like that on the Pi - both lamps
    # running at once.
    try:
        light.set(float(config.section("gpio").get("light_idle_duty", 0.2)))
    except Exception:  # noqa: BLE001 - no lamp is not a reason to fail the start
        log.debug("Could not set the modelling light at start", exc_info=True)
    journal = Journal(data_dir / "booth.db")
    journal.start_over()
    usb = UsbTarget(config, events=events)
    eventpics = EventPicsTarget(config, events=events)

    def _in_memory(item: dict[str, Any]) -> Path | None:
        """A picture on its way to the stick. None when there is nothing left to do."""
        path = Path(item["path"])
        if path.parent != work_dir:
            return None                 # on the card, from an earlier version and party
        if path.exists():
            return path
        if not item["stick"]:
            events.add(tr("{name} ist verloren, die Box war aus, bevor es auf dem USB-Stick war",
                          name=path.name), "error")
        return None

    # One journal, two destinations. The stick first, and nothing without it.
    # The gallery strictly in order: on the big screen it shows the pictures as
    # they arrive. Its worker is always there, because the gallery is often set
    # up at the party, with the box already running.
    workers = [
        SinkWorker(journal, "usb",
                   lambda path, item: journal.placed(item["id"], *usb.put(path, item["kind"])),
                   events=events, label=mark("USB-Stick"), find=_in_memory,
                   ready=lambda: not usb.missing),
        SinkWorker(journal, "eventpics",
                   lambda path, item: eventpics.upload(path, item["target"] or "",
                                                       item["taken_at"]),
                   events=events, label=mark("EventPics"), strict_order=True, find=usb.find,
                   ready=eventpics.enabled)]
    for worker in workers:
        worker.start()

    #: The previews drawn so far, by template, and what each was drawn for.
    #: The warm-up below fills it and the Backend gets the same object, so the
    #: settings find the sheets already drawn.
    previews: dict[str, tuple[Any, SheetPreview]] = {}

    def _warm_layout_preview() -> None:
        """Draw the sheets the host will want to see, right after the start.

        The first composition pays for everything that is only set up once:
        importing Pillow, finding a font, the rounded corner mask, the sample
        pictures, the decoded background. Doing it here costs nobody any
        waiting; doing it on the host's first tap costs a second.

        One released template of every arrangement, with its own caption. They
        are what the host taps through while setting the text. The sheets on
        the guests' tiles are not drawn here: the guest screen asks for them
        itself, first thing.
        """
        try:
            from booth.choices import resolve  # noqa: PLC0415
            from booth.overlays import build_background  # noqa: PLC0415
            from booth.scenes import build_scenes, thumbnail  # noqa: PLC0415
            from booth.session import BoothSettings  # noqa: PLC0415

            settings = BoothSettings.from_config(config)
            choices = resolve(settings)
            mm = float(settings.caption_size_mm)
            for choice in choices:
                name = choice.scene or choice.layout
                if name in previews:
                    continue
                session.wait_for_series()
                preview = compose_sheet_preview(capture_dir, choice, settings)
                if preview is not None:
                    previews[name] = ((choice, choice.words(settings)), preview)
            log.info("Sheet previews drawn: %s", list(previews))
            # The sheet the guests will actually print, at its full size.
            # That one costs the booth two and a half seconds the first time,
            # and without this the first group of the evening waits for it
            # while standing in front of the camera. The path and the canvas
            # are the ones Session._compose asks for, or this warms nothing.
            for choice in choices:
                voll = None if choice.scene else choice.template(settings)
                if voll is not None and not voll.full_bleed and choice.design:
                    session.wait_for_series()
                    build_background(voll.canvas, choice.design,
                                     print_background(capture_dir, choice.design))
            # Only now, with the sheets that get used already drawn: the rest
            # is for taps that may never come.
            # Every format, not only the released ones: the host designs
            # the others on the same page, and they cost nothing extra here
            # because the formats share their proportions.
            anzahl = warm_backgrounds(capture_dir, list(build_layouts(mm)), mm,
                                      pause=session.wait_for_series)
            log.info("Backgrounds drawn ahead: %d", anzahl)
            # The ages get their number painted in on first use. All three
            # dozen of them at once would hold up the page they stand on.
            for scene_id in build_scenes():
                session.wait_for_series()
                thumbnail(scene_id, capture_dir / "layouts")
            wanted = {sheet_base(capture_dir, c, settings, draw=False) for c in choices}
            log.info("Old sheets deleted: %d", drop_old_sheets(capture_dir, wanted))
        except Exception:  # noqa: BLE001 - a cold cache must never stop the booth
            log.debug("Preview warm-up failed", exc_info=True)

    def _on_keep(result: Path, shots: list[Path], layout_id: str | None = None) -> None:
        """A picture is only queued once the guests decided to keep it.

        The individual shots go first, in the order they were taken, and only
        then the finished sheet. The sheet used to come first - which goes
        unnoticed on a USB stick but not in a gallery, where the result would
        appear before its parts.

        The stick gets all of them, because nothing is kept anywhere else.
        """
        gallery = ["eventpics"] if eventpics.enabled() else []
        parts = gallery if config.section("eventpics").get("upload_shots", True) else []

        # For a borderless single picture the sheet IS the photograph: no
        # frame, no text, no background. Sending both would mean putting the
        # same picture into the gallery twice and onto the stick twice -
        # which is exactly how it ended up there, once at 3888x2592 and once
        # scaled down.
        from booth.layouts import build_layouts  # noqa: PLC0415

        vorlage = build_layouts().get(layout_id or "")
        nur_blatt = bool(vorlage and vorlage.full_bleed and vorlage.shots == 1
                         and vorlage.text_area is None)

        pictures = [(each, "shot", parts) for each in ([] if nur_blatt else shots)
                    if each.exists()]
        pictures.append((result, "result", gallery))
        try:
            journal.add_all([(path, kind, ["usb", *more], path.stat().st_mtime)
                             for path, kind, more in pictures],
                            session=result.stem, target=eventpics.destination())
        except sqlite3.Error:
            # The list is on the memory card, and that one has had enough. The
            # pictures do not go there, so they are not lost along with it.
            log.exception("Could not write down %s", result.name)
            for path, kind, _ in pictures:
                usb.put(path, kind)
            events.add(tr("Die Speicherkarte nimmt nichts mehr an und sollte getauscht werden. "
                          "Die Bilder sind auf dem USB-Stick, gehen aber nicht in die Galerie."),
                       "error")
        for worker in workers:
            worker.call()

    session = BoothSession(config, camera, gpio, work_dir, capture_dir, on_keep=_on_keep,
                           events=events, light=light, usb=usb)
    threading.Thread(target=_warm_layout_preview, name="preview-warmup",
                     daemon=True).start()
    guests_allowed = threading.Event()
    guests_allowed.set()

    def _on_button() -> None:
        """One physical button for everything: start, each shot, keep."""
        # While somebody is in the settings the button triggers nothing - and
        # neither does it without a real camera, or test shots would pile up.
        if not guests_allowed.is_set():
            return
        if not use_mock and getattr(camera, "backend", "") == "mock":
            return
        if session.state == "await":
            session.next_shot()
        elif session.state in BoothSession.STARTABLE:
            session.start()

    gpio.on_press(_on_button)

    auth = AdminAuth(config)
    drift = Drift(config)
    camera.on_look = drift.photo
    if hasattr(camera, "lamp"):
        camera.lamp = session._light_value      # the stand-in has no eyes of its own

    return Backend(config=config, camera=camera, gpio=gpio, leds=leds, light=light,
                   sysmon=sysmon,
                   events=events, journal=journal, usb=usb, eventpics=eventpics,
                   session=session, auth=auth, work_dir=work_dir, capture_dir=capture_dir,
                   base_dir=base_dir, mock=use_mock,
                   printer_ok=lambda: bool(printer_state()["ready"]),
                   printer_state=printer_state, drift=drift,
                   workers=workers, notes=notes, guests_allowed=guests_allowed,
                   previews=previews)


def _work_dir(config, capture_dir: Path) -> Path:
    """Where the photographs are until they are on the stick: in memory.

    Never on the card. They belong to the guests, and whatever is written to
    the card has the whole box waiting for it. What is in memory is gone as
    soon as the box is switched off, and that is how it should be.
    """
    memory = Path("/dev/shm")
    folder = Path(config.get("app", "work_dir", "")
                  or (memory / "photobooth" if memory.is_dir() else capture_dir / "work"))
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def _start_camera(config, capture_dir: Path, use_mock: bool):
    """Start the real camera, fall back to the mock one if it will not come up.

    This is the normal situation while a booth is being built: the Pi is there
    but the camera module has not arrived yet. Everything else must still be
    testable, so a missing camera must never stop the tool from starting.
    """
    if not use_mock:
        camera = create_camera(config, capture_dir, use_mock=False)
        try:
            # Only prepare: it starts once the interface's preview widget is
            # attached to the camera. Right after a restart the previous
            # instance can still hold the camera for a moment ("Device or
            # resource busy") - so give up only after a few attempts.
            for attempt in range(5):
                try:
                    camera.prepare()
                    break
                except Exception as exc:  # noqa: BLE001
                    if attempt == 4:
                        raise
                    log.warning("Camera not ready (%s), retrying", exc)
                    try:
                        camera.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    time.sleep(2)
            return camera, None
        except Exception as exc:  # noqa: BLE001 - degrade instead of dying
            log.warning("Real camera unavailable, falling back to mock: %s", exc)
            note = tr("Camera not available, using the stand-in: {error}", error=exc)
            camera = create_camera(config, capture_dir, use_mock=True)
            camera.start()
            return camera, note

    camera = create_camera(config, capture_dir, use_mock=True)
    camera.start()
    return camera, None


def _find_printer(config) -> str:
    """Print on whatever photo printer is on the cable, without being told.

    Swapping the cable should be the whole job. The booth looks at what is
    attached when it starts: the printer in the settings stays if it is
    there, and otherwise the attached one is taken and a queue made for it
    if it has none.

    Only the name is written back. Paper size, finish and anything else a
    host set by hand belong to them and are left alone - and when the
    printer really did change, the old sizes no longer fit anyway, which the
    status tile says out loud rather than silently printing something wrong.
    """
    cfg = config.section("printer")
    jetzt = str(cfg.get("name", ""))
    try:
        wahl = printer_setup.autoselect(jetzt)
    except Exception:  # noqa: BLE001 - the booth starts with or without a printer
        log.exception("Looking for a printer failed")
        return ""
    log.info("Printer: %s", wahl["note"])
    if not wahl["changed"]:
        return ""
    cfg["name"] = wahl["printer"]
    config.save()
    return tr("Drucker gewechselt: {note}", note=wahl["note"])


def _printer_probe(printer_mod, ttl_s: float = 10.0, name=None):
    """What the printer is doing, asked at most every `ttl_s` seconds.

    presence() runs lpstat as a separate process. With no printer configured
    CUPS takes about a second over it, and the guest screen asks four times a
    second - this one call used to hold up every status update and make the
    countdown jump. A printer does not come and go between two pictures, so a
    remembered answer is not only faster but also closer to the truth.
    """
    import time as _time  # noqa: PLC0415

    leer = {"ready": False, "queue": None, "attached": None, "reason": "not asked yet"}
    state: dict[str, Any] = {"at": 0.0, "value": leer}

    def probe() -> dict[str, Any]:
        now = _time.monotonic()
        if now - state["at"] >= ttl_s:
            try:
                state["value"] = printer_mod.presence(name() if name else "")
            except Exception as fehler:  # noqa: BLE001 - no printer is a perfectly normal state
                state["value"] = {"ready": False, "queue": None, "attached": None,
                                  "reason": str(fehler)}
            state["at"] = now
        return dict(state["value"])

    return probe


def _start_gpio(config, use_mock: bool):
    """Same idea for GPIO: a wiring problem must not take the whole tool down."""
    if not use_mock:
        gpio = create_gpio(config, use_mock=False)
        try:
            gpio.start()
            return gpio, None
        except Exception as exc:  # noqa: BLE001 - degrade instead of dying
            log.warning("Real GPIO unavailable, falling back to mock: %s", exc)
            note = tr("GPIO not available, using the stand-in: {error}", error=exc)
            gpio = create_gpio(config, use_mock=True)
            gpio.start()
            return gpio, note

    gpio = create_gpio(config, use_mock=True)
    gpio.start()
    return gpio, None


def _start_leds(config, use_mock: bool):
    """The LED strip is optional; missing hardware must not stop the tool."""
    if not use_mock:
        leds = create_leds(config, use_mock=False)
        try:
            leds.start()
            return leds, None
        except Exception as exc:  # noqa: BLE001 - degrade instead of dying
            log.warning("LED strip unavailable, falling back to mock: %s", exc)
            note = tr("LED strip not available, using the stand-in: {error}", error=exc)
            leds = create_leds(config, use_mock=True)
            leds.start()
            return leds, note

    leds = create_leds(config, use_mock=True)
    leds.start()
    return leds, None
