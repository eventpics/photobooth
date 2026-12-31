"""Find the printer that is plugged in and make it printable.

The booth should print on whatever photo printer is on the cable, with
nothing installed by hand. That is possible because CUPS already knows how:
`lpinfo -v` lists what is attached, and for a dye-sub printer the Gutenprint
backend writes the model straight into the address it reports -

    gutenprint53+usb://dnp-qw410/QW4C00000000
                       ^^^^^^^^^ the model

- while the driver for that model is called `gutenprint.5.3://dnp-qw410/expert`.
One is the other with the words swapped, so there is no table of printers to
keep up to date here: every dye-sub printer Gutenprint supports is found by
the same rule, DNP, Mitsubishi, Shinko, Sony, HiTi and the older Canon
Selphys alike.

Only printers that announce themselves as a plain USB device need help, and
only when their own model is too new for the installed Gutenprint. There is
a short list of those below, each line saying which older driver speaks the
same language.

Nothing here needs root. Creating a queue takes membership of the `lpadmin`
group, which the booth user has, and which the setup guide asks for.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from typing import Any
from urllib.parse import unquote

from ..language import plural, tr

log = logging.getLogger(__name__)

#: How long a CUPS call may take before it is given up on. Scanning the USB
#: bus is the slow one, and a printer that has just been plugged in can take
#: a moment to answer.
TIMEOUT_S = 25.0

#: Printers whose own model has no driver in the installed Gutenprint, and
#: the older model that drives them. Checked against the make and model in
#: the device address, upper case, spaces and all.
#:
#: SELPHY CP1500: Gutenprint 5.3.4 stops at the CP1300. The CP1500 is the
#: same print engine with a different case and speaks the same protocol, so
#: the CP1300 driver prints on it correctly.
_SUBSTITUTES = (
    ("SELPHY CP1500", "gutenprint.5.3://canon-cp1300/expert", "Selphy"),
)

#: What the printer says is loaded, and the page size that means. A dye-sub
#: printer reports its media in the marker attributes, so a fresh queue can
#: be set to the paper that is actually in the machine instead of to the
#: driver's guess. Sizes are in PostScript points, which is how Gutenprint
#: names them: 288 points is four inches.
_MEDIA_SIZES = {
    "4x6": "w288h432",
    "4x4": "w288h288",
    "4x8": "w288h576",
    "4.5x6": "w324h432",
    "4.5x8": "w324h576",
    "5x7": "w360h504",
    "6x8": "w432h576",
    "6x9": "w432h648",
}


def _run(args: list[str]) -> str:
    """A CUPS command, with its own binaries findable.

    lpinfo and lpadmin live in /usr/sbin, which is not on the path of a
    plain login shell. Calling them by name alone works from a terminal and
    fails from a service, which is a difference nobody should have to find
    out the hard way.
    """
    binary = shutil.which(args[0]) or f"/usr/sbin/{args[0]}"
    try:
        result = subprocess.run([binary, *args[1:]], capture_output=True,
                                text=True, timeout=TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("%s failed: %s", args[0], exc)
        return ""
    if result.returncode != 0:
        log.debug("%s returned %d: %s", args[0], result.returncode,
                  result.stderr.strip()[:200])
    return result.stdout


def attached() -> list[dict[str, Any]]:
    """Every photo printer on the cable right now.

    Each entry carries the address CUPS would print to, the driver for it,
    and a short name a person would recognise. An address with no driver to
    go with it is left out: listing a printer the booth cannot drive only
    raises hopes.
    """
    gefunden: list[dict[str, Any]] = []
    for zeile in _run(["lpinfo", "-v"]).splitlines():
        teile = zeile.split(None, 1)
        if len(teile) != 2 or teile[0] not in ("direct", "usb", "network"):
            continue
        uri = teile[1].strip()
        geraet = describe(uri)
        if geraet:
            gefunden.append(geraet)
    return gefunden


def describe(uri: str) -> dict[str, Any] | None:
    """The driver and a name for one device address, or None for no idea."""
    # The Gutenprint backend puts the model in the host part of the address.
    treffer = re.match(r"gutenprint(5\d)\+usb://([^/]+)/(.*)$", uri)
    if treffer:
        fassung, modell, seriennummer = treffer.groups()
        punkt = f"{fassung[0]}.{fassung[1]}"
        return {"uri": uri, "driver": f"gutenprint.{punkt}://{modell}/expert",
                "model": modell, "serial": seriennummer,
                "name": _queue_name(modell)}
    # A plain USB printer. Its make and model are in the address, so a
    # substitute driver can be recognised by them.
    if uri.startswith("usb://"):
        klartext = unquote(uri).upper()
        for muster, treiber, name in _SUBSTITUTES:
            if muster in klartext:
                return {"uri": uri, "driver": treiber, "model": muster.lower(),
                        "serial": _serial(uri), "name": name}
    return None


def _serial(uri: str) -> str:
    treffer = re.search(r"serial=([^&]+)", uri)
    return unquote(treffer.group(1)) if treffer else ""


def _queue_name(modell: str) -> str:
    """A queue name a person would recognise, from the Gutenprint model id.

    "dnp-qw410" becomes "QW410", "canon-cp1300" becomes "CP1300". The maker
    is dropped: nobody with one printer calls it by its manufacturer, and
    CUPS will not take a space or a slash in a queue name anyway.
    """
    rest = modell.split("-", 1)[1] if "-" in modell else modell
    sauber = re.sub(r"[^A-Za-z0-9_]", "", rest).upper()
    return sauber or modell.upper()


def queues() -> dict[str, str]:
    """Which queue prints to which address."""
    gefunden = {}
    for zeile in _run(["lpstat", "-v"]).splitlines():
        # "device for QW410: gutenprint53+usb://dnp-qw410/QW4C00000000"
        treffer = re.match(r"device for ([^:]+): (.*)$", zeile.strip())
        if treffer:
            gefunden[treffer.group(1)] = treffer.group(2).strip()
    return gefunden


def _free_name(wunsch: str, vergeben: set[str]) -> str:
    if wunsch not in vergeben:
        return wunsch
    for n in range(2, 20):
        kandidat = f"{wunsch}-{n}"
        if kandidat not in vergeben:
            return kandidat
    return f"{wunsch}-neu"


def ensure_queue(geraet: dict[str, Any], media: str = "") -> str:
    """The name of a queue that prints to this device, making one if needed.

    An existing queue for the same address is used as it is. Nobody's own
    settings are overwritten here: a host who has set the paper, the finish
    or a colour profile by hand keeps them, and this only ever adds what was
    not there.
    """
    vorhanden = queues()
    for name, uri in vorhanden.items():
        if uri == geraet["uri"]:
            return name
    name = _free_name(geraet["name"], set(vorhanden))
    args = ["lpadmin", "-p", name, "-E", "-v", geraet["uri"], "-m", geraet["driver"],
            # A job that cannot be printed must not sit in the queue blocking
            # the next one. The booth says what went wrong; the sheet is
            # reprinted with one tap.
            "-o", "printer-error-policy=abort-job"]
    groesse = _MEDIA_SIZES.get(_media_key(media))
    if groesse:
        args += ["-o", f"PageSize={groesse}"]
    _run(args)
    if name not in queues():
        raise RuntimeError(tr("Warteschlange {name} ließ sich nicht anlegen", name=name))
    log.info("Created print queue %s for %s", name, geraet["uri"])
    return name


def _media_key(media: str) -> str:
    """"4x6 (PC) SD" is 4x6. Everything after the size is the make's wording."""
    treffer = re.match(r"\s*(\d+(?:\.\d+)?x\d+(?:\.\d+)?)", media or "")
    return treffer.group(1) if treffer else ""


def autoselect(current: str = "") -> dict[str, Any]:
    """Which queue the booth should print on now.

    Called when the booth starts and whenever the printer in the settings is
    not answering. The rules, in order:

    1. The configured printer is attached: nothing changes. A host who set
       one up on purpose keeps it, even with a second printer on the bus.
    2. Exactly one photo printer is attached: that one, with a queue made
       for it if it has none. This is the "just swap the cable" case.
    3. Several are attached and none of them is the configured one: the
       first, and a note saying which others there were. Guessing between
       two is better than printing nowhere, and the settings page can still
       be used to choose.
    4. Nothing is attached: the configured one stays, so the settings keep
       saying what the booth is waiting for.

    Returns the queue, what was found, and a sentence for the log.
    """
    geraete = attached()
    vorhanden = queues()
    laufend = vorhanden.get(current, "")
    if current and any(g["uri"] == laufend for g in geraete):
        return {"printer": current, "changed": False, "found": geraete,
                "note": tr("{name} ist angesteckt", name=current)}
    if not geraete:
        return {"printer": current, "changed": False, "found": [],
                "note": tr("kein Drucker angesteckt")}
    gewaehlt = geraete[0]
    try:
        name = ensure_queue(gewaehlt)
    except Exception as exc:  # noqa: BLE001 - the booth runs on without a printer
        log.warning("Could not set up %s: %s", gewaehlt["uri"], exc)
        return {"printer": current, "changed": False, "found": geraete,
                "note": tr("Drucker gefunden, aber nicht einrichtbar: {error}", error=exc)}
    weitere = len(geraete) - 1
    note = tr("{name} erkannt und eingerichtet", name=name)
    if weitere:
        note = plural(weitere, "{name} erkannt und eingerichtet, {n} weiterer angesteckt",
                      "{name} erkannt und eingerichtet, {n} weitere angesteckt", name=name)
    return {"printer": name, "changed": name != current, "found": geraete,
            "note": note}
