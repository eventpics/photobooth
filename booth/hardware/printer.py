"""Printer interface via CUPS command line tools.

Everything the booth needs to print goes through lpstat and lp: they are on
every Raspberry Pi OS install that has CUPS, so a fresh box can print without
anything being added.

One thing is not on the command line, and it is the one a host most wants to
know: how many sheets are left on the roll. A dye-sub printer counts that
itself and CUPS keeps it in the IPP marker attributes, which lpstat does not
print. That is read through the python3-cups binding where it happens to be
installed, and simply left out where it is not - printing never depends on it.

The generated test page is built to reveal the two things that actually go
wrong on a Selphy: wrong media size and cropped borders.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path
from typing import Any

from ..language import decimal, mark, tr

log = logging.getLogger(__name__)

_TIMEOUT = 15


class PrinterError(RuntimeError):
    pass


def cups_available() -> bool:
    return shutil.which("lpstat") is not None and shutil.which("lp") is not None


def _run(args: list[str]) -> str:
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, timeout=_TIMEOUT, check=False
        )
    except FileNotFoundError as exc:
        raise PrinterError(tr("Befehl nicht gefunden: {name}", name=args[0])) from exc
    except subprocess.TimeoutExpired as exc:
        raise PrinterError(tr("Zeitüberschreitung bei: {command}", command=" ".join(args))) from exc
    if result.returncode != 0:
        message = (result.stderr or result.stdout).strip() or f"Exit-Code {result.returncode}"
        raise PrinterError(message)
    return result.stdout


def list_printers() -> dict[str, Any]:
    if not cups_available():
        return {"available": False, "printers": [], "default": None,
                "note": tr("CUPS ist nicht installiert (lpstat/lp fehlen).")}

    printers: list[dict[str, Any]] = []
    try:
        for line in _run(["lpstat", "-p"]).splitlines():
            # Format: "printer NAME is idle.  enabled since ..."
            if line.startswith("printer "):
                parts = line.split()
                printers.append({
                    "name": parts[1],
                    "state": " ".join(parts[2:]).rstrip("."),
                    "message": "",
                })
            elif printers and line[:1] in (" ", "\t"):
                # What the device itself complains about stands on the next
                # line, indented: "Printer not ready: Paper End, please
                # correct...". This is the only place it ever appears, and it
                # used to be dropped on the floor here. The box then said
                # "ready" while the error lamp on the printer was blinking.
                text = line.strip().rstrip(". ")
                if text:
                    printers[-1]["message"] = text
    except PrinterError as exc:
        return {"available": True, "printers": [], "default": None, "error": str(exc)}

    default = None
    try:
        out = _run(["lpstat", "-d"]).strip()
        if ":" in out:
            default = out.split(":", 1)[1].strip()
    except PrinterError:
        pass

    return {"available": True, "printers": printers, "default": default}


#: Dye sublimation printers do not hang off the plain usb backend. Gutenprint
#: brings its own, and its address reads gutenprint53+usb://dnp-qw410/QW4C000.
#: Matching "usb:" alone made the DNP look like a network printer, and a
#: network printer is never reported as missing.
_USB_SCHEMES = ("usb:", "gutenprint53+usb:", "gutenprint52+usb:")

#: What the printer says, in words the host can act on. Anything not listed
#: is passed through unchanged: a wrong guess would be worse than English.
_MELDUNGEN = {
    "paper end": mark("Papier zu Ende oder nicht eingelegt"),
    "ribbon end": mark("Farbband zu Ende"),
    "media unit roll end": mark("Rolle zu Ende"),
    "cover open": mark("Klappe offen"),
    "paper jam": mark("Papierstau"),
    "ribbon error": mark("Farbband sitzt nicht richtig"),
    "paper definition error": mark("Falsches Papier eingelegt"),
    "no scrap box": mark("Schnipselbox fehlt"),
    "cutter error": mark("Schneider klemmt"),
    "head failure": mark("Druckkopf defekt"),
    "system error": mark("Fehler im Drucker"),
}


#: Words the driver uses while it is working, not while it is broken. A
#: dye-sub printer holds only a couple of pictures at a time; send them
#: faster than it prints and it says so, the driver waits, and everything
#: comes out. At a party in December that filled the status tile with
#: "Insufficient printer buffers (1 vs 2), retrying..." in red while all
#: forty prints were landing in the tray.
_WORKING = ("retry", "buffers full", "insufficient printer buffer",
            "checking memory", "free buffers", "available memory banks",
            "sending data", "printing page", "processing page",
            "loading", "waiting for job")


def working(message: str) -> bool:
    """Is this the printer busy rather than the printer in trouble?"""
    if not message:
        return False
    klein = message.lower()
    return any(wort in klein for wort in _WORKING)


def translate(message: str) -> str:
    """The device's own words, in the language of the booth where they are known."""
    if not message:
        return ""
    klein = message.lower()
    for englisch, deutsch in _MELDUNGEN.items():
        if englisch in klein:
            return tr(deutsch)
    # CUPS wraps the printer's words: "Printer not ready: Paper End, please
    # correct...". With nothing to match, at least that wrapping comes off.
    rest = message.split(":", 1)[1] if ":" in message else message
    return rest.replace(", please correct", "").strip(". ") or message


#: USB device class 7 is "Printer". The number is in the device's own
#: descriptor and stays there even while CUPS holds the port - unlike
#: /dev/usb/lp0, which can disappear during a print.
_USB_PRINTER_CLASS = "07"
_USB_DEVICES = Path("/sys/bus/usb/devices")


def usb_printer_attached() -> bool | None:
    """Is a USB printer attached to this machine?

    None means: cannot be told from here (no sysfs, on a Mac for instance).
    """
    if not _USB_DEVICES.is_dir():
        return None
    try:
        for datei in _USB_DEVICES.glob("*/bInterfaceClass"):
            if datei.read_text().strip() == _USB_PRINTER_CLASS:
                return True
    except OSError:
        return None
    return False


def device_uris() -> dict[str, str]:
    """Welche Warteschlange an welchem Anschluss haengt."""
    if not cups_available():
        return {}
    out: dict[str, str] = {}
    try:
        for line in _run(["lpstat", "-v"]).splitlines():
            # Format: "device for NAME: usb://Canon/SELPHY%20CP1500?serial=..."
            if not line.startswith("device for ") or ":" not in line:
                continue
            kopf, rest = line[len("device for "):].split(":", 1)
            out[kopf.strip()] = rest.strip()
    except PrinterError as exc:
        log.debug("Could not read the device URIs: %s", exc)
    return out


def presence(prefer: str = "") -> dict[str, Any]:
    """Whether printing is possible - really possible.

    `prefer` is the queue the booth is configured to print on. Without it this
    went by the CUPS default, and after a change of printer that is the wrong
    one: the box reported an idle Selphy while it was printing to a DNP.

    CUPS keeps a queue forever once it has been set up. "idle, enabled"
    therefore only means somebody created it, not that a device is on the end
    of the cable: this box reported a printer that was not there at all. The
    question is about the device, so sysfs is checked as well for an actual
    USB printer.

    "attached" is None when that cannot be answered - for a network printer,
    say. The queue then has the last word, because nobody knows more.
    """
    info = list_printers()
    if not info.get("available"):
        return {"ready": False, "queue": None, "attached": None,
                "reason": info.get("note") or tr("CUPS fehlt")}
    namen = [d["name"] for d in info.get("printers") or []]
    if not namen:
        return {"ready": False, "queue": None, "attached": None,
                "reason": tr("keine Warteschlange eingerichtet")}
    if prefer and prefer in namen:
        name = prefer
    elif info.get("default") in namen:
        name = info["default"]
    else:
        name = namen[0]
    uri = device_uris().get(name, "")
    if uri.startswith(_USB_SCHEMES):
        angesteckt = usb_printer_attached()
    else:
        angesteckt = None          # Netzdrucker: nicht am Kabel zu erkennen
    eintrag = next((d for d in info["printers"] if d["name"] == name), {})
    zustand = str(eintrag.get("state") or "")
    roh = str(eintrag.get("message") or "")
    # A printer that is busy is not a printer with a fault. Only what is left
    # after that counts against readiness.
    beschaeftigt = working(roh)
    meldung = "" if beschaeftigt else translate(roh)
    # CUPS stops a queue by itself as soon as the backend reports a fault, and
    # it stays stopped after the fault is cleared. Both halves belong on the
    # screen: what the printer said, and that somebody has to start it again.
    gestoppt = "disabled" in zustand or "stopped" in zustand
    bereit = angesteckt is not False and not gestoppt and not meldung
    grund = meldung or (tr("Warteschlange angehalten") if gestoppt
                        else "" if bereit else tr("kein Drucker am USB-Anschluss"))
    auftraege = job_lines(name)
    return {"ready": bereit, "queue": name, "attached": angesteckt, "uri": uri,
            "state": zustand, "message": meldung, "stopped": gestoppt,
            "busy": beschaeftigt, "jobs": auftraege, "reason": grund,
            "media": media_left(name)}


def media_left(printer: str) -> dict[str, Any]:
    """How much is left on the roll, as the printer itself counts it.

    A dye-sub printer knows: the ribbon and the paper come as one cassette
    with a fixed number of sheets, and it counts down. CUPS keeps that in the
    standard marker attributes - "105 native prints remaining on 4x6 (PC) SD
    media", level 70 of 100 - so this is the printer's own figure, not ours.
    It survives a restart, a different machine and a roll swapped in halfway
    through, which no counter kept by the booth would.

    Empty when the binding is missing or the printer does not report it. The
    status then simply has one tile less; nothing else changes.
    """
    if not printer:
        return {}
    try:
        import cups  # noqa: PLC0415 - optional, read the module docstring
    except ImportError:
        return {}
    try:
        attrs = cups.Connection().getPrinterAttributes(printer)
    except Exception:  # noqa: BLE001 - a status read must never raise
        log.debug("Could not read the marker attributes of %s", printer, exc_info=True)
        return {}
    stufen = attrs.get("marker-levels") or []
    namen = attrs.get("marker-names") or []
    nachricht = str(attrs.get("marker-message") or "")
    if not stufen and not nachricht:
        return {}
    ergebnis: dict[str, Any] = {}
    if stufen:
        try:
            ergebnis["percent"] = max(0, min(100, int(stufen[0])))
        except (TypeError, ValueError):
            pass
    if namen:
        ergebnis["media"] = str(namen[0])
    # "105 native prints remaining on 4x6 (PC) SD media" - the number in front
    # of the first word is the one that matters.
    for wort in nachricht.split():
        if wort.isdigit():
            ergebnis["sheets"] = int(wort)
            break
    if nachricht:
        ergebnis["note"] = nachricht
    return ergebnis


def job_lines(printer: str = "") -> list[str]:
    """What is waiting, one readable line each, oldest first.

    lpstat writes "QW410-87  fotobox  56320  Sat 26 Dec 2026 11:30:23 CET".
    Nobody standing in front of the booth wants to read that, and the year is
    never the question - the question is how many and since when.
    """
    if not cups_available():
        return []
    args = ["lpstat", "-o"] + ([printer] if printer else [])
    try:
        roh = _run(args).splitlines()
    except PrinterError as exc:
        return [tr("Fehler: {error}", error=exc)]
    zeilen = []
    for line in roh:
        teile = line.split()
        if len(teile) < 3:
            continue
        name = teile[0]
        try:
            kb = round(int(teile[2]) / 1024)
            groesse = (f"{kb} KB" if kb < 1024
                       else tr("{n} MB", n=decimal(round(kb / 1024, 1))))
        except ValueError:
            groesse = ""
        # The time of day is in the tail, as "11:30:23". Picked out by shape,
        # because the rest of the date differs with the machine's language.
        uhr = next((t[:5] for t in teile[3:] if len(t) == 8 and t.count(":") == 2), "")
        zeilen.append(" · ".join(x for x in (name, groesse, uhr) if x))
    return zeilen


def queue() -> list[str]:
    if not cups_available():
        return []
    try:
        return [line for line in _run(["lpstat", "-o"]).splitlines() if line.strip()]
    except PrinterError as exc:
        return [tr("Fehler: {error}", error=exc)]


def print_file(path: Path, printer: str = "", media: str = "",
               extra: list[str] | None = None, copies: int = 1) -> dict[str, Any]:
    """One job, however many copies.

    Copies go to CUPS as a count, never as several jobs. At the first party
    the same picture was sent four times in three minutes, the queue grew to
    thirty-six jobs, and the Selphy stopped mid-stream and never came back.
    One job per picture is what the printer can work through.
    """
    if not cups_available():
        raise PrinterError(tr("CUPS ist nicht installiert (lpstat/lp fehlen)."))
    if not path.exists():
        raise PrinterError(tr("Datei nicht gefunden: {name}", name=path))

    args = ["lp"]
    if printer:
        args += ["-d", printer]
    copies = max(1, int(copies or 1))
    if copies > 1:
        args += ["-n", str(copies)]
    if media:
        args += ["-o", f"media={media}"]
    for option in extra or []:
        args += ["-o", option]
    args.append(str(path))

    output = _run(args).strip()
    log.info("Print job submitted: %s (%d copies)", output, copies)
    return {"command": " ".join(args), "output": output, "copies": copies,
            "job": _job_id(output)}


def _job_id(output: str) -> str:
    """The job name out of lp's answer: "request id is Selphy-7 (1 file(s))"."""
    teile = output.split()
    return teile[3] if len(teile) > 3 and teile[0] == "request" else ""


def cancel_all(printer: str = "") -> int:
    """Throw the whole queue away. Returns how many jobs there were."""
    jobs = queue()
    which = ["-a", printer] if printer else ["-a"]
    _run(["cancel", *which])
    try:
        # And what has been printed. CUPS keeps a copy of that on the card, for
        # a day unless setup.sh has told it not to.
        _run(["cancel", "-x", *which])
    except PrinterError as exc:
        log.warning("Printed pictures stay in the spool of CUPS: %s", exc)
    return len(jobs)


#: The helper that autostart/setup.sh installs, with its one sudo permission.
RESET = "/usr/local/sbin/photobooth-printer-reset"


def enable_queue(printer: str = "") -> bool:
    """Start a queue that CUPS stopped by itself.

    On any fault the backend reports - paper gone, cover open - CUPS stops
    the queue, and it stays stopped once the fault is cleared. Nothing else
    in the booth undid that, so after a new roll of paper the box kept
    saying "stopped" until somebody logged in over the network.

    No sudo: the booth's user is in the lpadmin group, which is all CUPS
    wants for this. Returns whether it worked, and never raises - a printer
    that will not start is a thing to report, not to fall over.
    """
    if not printer:
        return False
    befehl = shutil.which("cupsenable") or "/usr/sbin/cupsenable"
    try:
        result = subprocess.run([befehl, printer], capture_output=True,
                                text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        log.debug("cupsenable failed", exc_info=True)
        return False
    if result.returncode != 0:
        log.warning("cupsenable %s: %s", printer,
                    (result.stderr or result.stdout).strip())
        return False
    log.info("Print queue %s enabled again", printer)
    return True


def wake(printer: str = "") -> dict[str, Any]:
    """Get a wedged printer going again: queue away, USB reset, CUPS restart.

    This is what an evening of unplugging the Selphy taught us, put into one
    button. It takes a few seconds, most of it the CUPS restart.
    """
    # First, and even without the helper script: a queue CUPS stopped on a
    # fault. That is the common case with a dye sublimation printer, where
    # the paper runs out every few hundred prints, and it needs no root.
    gestartet = enable_queue(printer)
    if not Path(RESET).exists():
        if gestartet:
            return {"ok": True, "output": tr("Warteschlange wieder gestartet.")}
        raise PrinterError(
            tr("Das Hilfsskript fehlt. Auf der Box einmal „bash autostart/setup.sh“ laufen "
               "lassen."))
    try:
        result = subprocess.run(["sudo", "-n", RESET, printer or ""],
                                capture_output=True, text=True, timeout=60, check=False)
    except subprocess.TimeoutExpired as exc:
        raise PrinterError(tr("Der Drucker antwortet auch nach einer Minute nicht.")) from exc
    output = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0:
        raise PrinterError(output.strip() or f"Exit-Code {result.returncode}")
    # Once more after the reset: restarting CUPS does not start a stopped
    # queue, and the reset script restarts CUPS as its last step.
    enable_queue(printer)
    log.info("Printer woken: %s", " / ".join(output.split()))
    return {"ok": True, "output": output.strip()}


def build_test_page(target: Path, size: tuple[int, int] = (1800, 1200)) -> Path:
    """Renders a 10x15 test page at 300 dpi.

    Deliberately includes a frame right at the paper edge and corner markers:
    if any of them is missing on the print, the media setting or the bleed
    configuration is wrong.
    """
    from PIL import Image, ImageDraw  # noqa: PLC0415

    width, height = size
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)

    # Outer frame, 1 mm in from the edge at 300 dpi.
    inset = 12
    draw.rectangle([inset, inset, width - inset - 1, height - inset - 1],
                   outline=(0, 0, 0), width=4)

    # Corner markers - if one is cut off, the page is being scaled or cropped.
    marker = 120
    for x0, y0, x1, y1 in (
        (0, 0, marker, marker),
        (width - marker, 0, width, marker),
        (0, height - marker, marker, height),
        (width - marker, height - marker, width, height),
    ):
        draw.rectangle([x0, y0, x1, y1], fill=(220, 0, 0))

    # Grey wedge to judge tonal response of the dye sublimation ribbon.
    steps = 11
    wedge_h = 160
    wedge_y = height // 2 - wedge_h // 2
    for index in range(steps):
        value = int(255 * index / (steps - 1))
        x0 = inset + 40 + index * ((width - 2 * inset - 80) / steps)
        x1 = x0 + ((width - 2 * inset - 80) / steps)
        draw.rectangle([x0, wedge_y, x1, wedge_y + wedge_h], fill=(value, value, value))

    # Primary colour patches.
    colours = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (0, 255, 255), (255, 0, 255), (255, 255, 0)]
    patch_h = 140
    patch_y = wedge_y + wedge_h + 40
    for index, colour in enumerate(colours):
        x0 = inset + 40 + index * ((width - 2 * inset - 80) / len(colours))
        x1 = x0 + ((width - 2 * inset - 80) / len(colours))
        draw.rectangle([x0, patch_y, x1, patch_y + patch_h], fill=colour)

    draw.text((inset + 40, inset + 40), "EventPics Photobooth - printer test", fill=(0, 0, 0))
    draw.text((inset + 40, inset + 60),
              f"{width}x{height} px @ 300 dpi = 15.2 x 10.2 cm", fill=(0, 0, 0))
    draw.text((inset + 40, inset + 80),
              "All four red corners and the frame have to be visible.", fill=(0, 0, 0))

    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format="JPEG", quality=95)
    return target
