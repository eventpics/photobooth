"""Wi-Fi, driven through NetworkManager's own command line tool.

The booth may do this without any extra privilege, and that is worth writing
down because it looks surprising. It runs under cage in a real local login
session on seat0 - that is what `PAMName=login` and `TTYPath=/dev/tty1` in
photobooth.service are for - and polkit grants an active local session
`network-control` and `settings.modify.system` by default. Checked with
pkcheck against the running process: all allowed.

The same commands from an SSH session are refused with "System policy prevents
control of network connections". So this cannot be tested over SSH; it has to
be tried on the box itself.

The password never travels in argv, where every local process could read it
out of `ps`. `nmcli --ask` asks for it on standard input, and that is where it
is fed in.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import time
from typing import Any

from ..language import mark, tr

log = logging.getLogger(__name__)

#: Scanning takes a moment, connecting can take a good deal longer: DHCP has to
#: answer as well. Beyond this the attempt counts as failed.
SCAN_TIMEOUT = 20.0
CONNECT_TIMEOUT = 45.0
SHORT_TIMEOUT = 8.0

#: What nmcli says when the password was wrong. It does not say so plainly -
#: from outside, a wrong key and a lamp out of range look much the same.
_FEHLER_TEXTE = [
    ("secrets were required", mark("Passwort fehlt")),
    ("no network with ssid", mark("Netz nicht gefunden")),
    ("not authorized", mark("Keine Berechtigung")),
    ("system policy prevents", mark("Keine Berechtigung")),
    ("802-11-wireless-security.psk", mark("Passwort zu kurz (mindestens 8 Zeichen)")),
    ("timeout", mark("Zeitüberschreitung")),
]


def from_code(text: str) -> dict[str, Any] | None:
    """Network name and password out of a Wi-Fi code, None if it is not one.

    The format is the one both phones put on screen under "share this
    network" and the one printed on the card that comes with a router:

        WIFI:T:WPA;S:Netzname;P:geheim;H:false;;

    The fields come in any order. A semicolon, comma, colon or backslash
    inside a value is written with a backslash in front of it, so a value
    cannot simply be cut off at the next semicolon - that is what the little
    state machine below is for. A name in quotes is a hexadecimal one; the
    quotes are not part of it.
    """
    if not text or text.strip()[:5].upper() != "WIFI:":
        return None
    fields: dict[str, str] = {}
    key, value, in_value, escaped = "", [], False, False
    for char in text.strip()[5:]:
        if escaped:
            value.append(char) if in_value else None
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == ":" and not in_value:
            in_value = True
        elif char == ";":
            if key:
                fields[key.strip().upper()] = "".join(value)
            key, value, in_value = "", [], False
        elif in_value:
            value.append(char)
        else:
            key += char

    def clean(name: str) -> str:
        raw = fields.get(name, "")
        if len(raw) > 1 and raw[0] == raw[-1] == '"':
            raw = raw[1:-1]
        return raw

    ssid = clean("S")
    if not ssid:
        return None
    kind = clean("T").upper()
    password = clean("P")
    return {
        "ssid": ssid,
        "password": password or None,
        # WPA, WPA2, WPA3 and SAE all take the same key; "nopass" or an empty
        # field means an open network.
        "secure": kind not in ("", "NOPASS"),
        "hidden": clean("H").lower() == "true",
    }


def _lauf(args: list[str], eingabe: str | None = None,
          timeout: float = SHORT_TIMEOUT) -> tuple[int, str]:
    """One nmcli call. Returns the exit code and output, never raises."""
    if not shutil.which("nmcli"):
        return 127, tr("nmcli ist nicht installiert")
    try:
        fertig = subprocess.run(["nmcli", *args], input=eingabe, capture_output=True,
                                text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as fehler:
        return 1, str(fehler)
    return fertig.returncode, (fertig.stdout + fertig.stderr).strip()


def _felder(zeile: str) -> list[str]:
    """Split one -t line into its fields.

    nmcli separates with a colon and escapes a colon inside a value as `\\:`.
    A plain split() would tear an SSID like "Bar:Grill" in half.
    """
    felder, jetzt, schraeg = [], [], False
    for zeichen in zeile:
        if schraeg:
            jetzt.append(zeichen)
            schraeg = False
        elif zeichen == "\\":
            schraeg = True
        elif zeichen == ":":
            felder.append("".join(jetzt))
            jetzt = []
        else:
            jetzt.append(zeichen)
    felder.append("".join(jetzt))
    return felder


def _klartext(ausgabe: str) -> str:
    """Turn an nmcli complaint into something a host can act on."""
    klein = ausgabe.lower()
    for muster, text in _FEHLER_TEXTE:
        if muster in klein:
            return tr(text)
    # The last line is usually the actual complaint; the ones before it are
    # progress notes.
    zeilen = [z.strip() for z in ausgabe.splitlines() if z.strip()]
    return zeilen[-1] if zeilen else tr("Verbinden fehlgeschlagen")


def device() -> str:
    """The name of the Wi-Fi device, or "" when the box has none."""
    code, aus = _lauf(["-t", "-f", "DEVICE,TYPE", "device", "status"])
    if code:
        return ""
    for zeile in aus.splitlines():
        teile = _felder(zeile)
        if len(teile) >= 2 and teile[1] == "wifi":
            return teile[0]
    return ""


def radio_on() -> bool:
    code, aus = _lauf(["radio", "wifi"])
    return code == 0 and aus.strip().lower().startswith("enabled")


def set_radio(an: bool) -> bool:
    code, _ = _lauf(["radio", "wifi", "on" if an else "off"])
    return code == 0


def status() -> dict[str, Any]:
    """What the box is connected to right now.

    `available` is False when there is no Wi-Fi device at all. The settings
    then leave the page out rather than showing an empty list.
    """
    gerät = device()
    if not gerät:
        return {"available": False, "radio": False, "connected": False,
                "ssid": "", "signal": 0, "ip": "", "device": ""}

    daten = {"available": True, "radio": radio_on(), "device": gerät,
             "connected": False, "ssid": "", "signal": 0, "ip": ""}
    code, aus = _lauf(["-t", "-f",
                       "GENERAL.STATE,GENERAL.CONNECTION,IP4.ADDRESS,IP4.GATEWAY",
                       "device", "show", gerät])
    if code:
        return daten
    for zeile in aus.splitlines():
        teile = _felder(zeile)
        if len(teile) < 2:
            continue
        schlüssel, wert = teile[0], ":".join(teile[1:]).strip()
        if schlüssel.startswith("GENERAL.STATE"):
            daten["connected"] = "connected" in wert.lower() and "dis" not in wert.lower()
        elif schlüssel.startswith("GENERAL.CONNECTION"):
            daten["ssid"] = "" if wert in ("--", "") else wert
        elif schlüssel.startswith("IP4.ADDRESS") and wert and wert != "--":
            daten["ip"] = wert.split("/")[0]
        elif schlüssel.startswith("IP4.GATEWAY") and wert and wert != "--":
            daten["gateway"] = wert
    for netz in networks(rescan=False):
        if netz["active"]:
            daten["signal"] = netz["signal"]
            break
    if not daten["connected"]:
        daten["failure"] = last_failure()
    return daten


#: What NetworkManager calls a failure, in words a host can act on. The
#: codes come straight out of its log; the sentences say what to do.
_GRUENDE = {
    "no-secrets": mark("Für dieses Netz ist kein Passwort hinterlegt. Einmal von Hand verbinden, "
                       "dann merkt die Box es sich."),
    "ssid-not-found": mark("Das Netz war nicht in Reichweite."),
    "no-supplicant": mark("Der WLAN-Dienst läuft nicht."),
    "supplicant-timeout": mark("Der Zugangspunkt hat nicht geantwortet."),
    "supplicant-disconnect": mark("Der Zugangspunkt hat die Verbindung abgewiesen."),
    "auth-failed": mark("Das Passwort wurde nicht angenommen."),
    "config-failed": mark("Die Verbindung ließ sich nicht aufbauen."),
    "ip-config-unavailable": mark("Verbunden, aber ohne Adresse vom Router."),
    "dhcp-error": mark("Der Router hat keine Adresse vergeben."),
}


def last_failure() -> dict[str, str]:
    """Why the last attempt to get onto a network did not work.

    Worth the journal call. For a whole afternoon this box sat next to a
    router it knew and would not join it, and all the settings page could
    say was "nicht verbunden". The log knew the answer the entire time:
    reason 'no-secrets', the profile had no password. One line of plain
    German here saves an evening of guessing.

    Empty when nothing failed, or when the journal cannot be read - this is
    a nicety on a status page, never a reason to break it.
    """
    if not shutil.which("journalctl"):
        return {}
    try:
        fertig = subprocess.run(
            ["journalctl", "-u", "NetworkManager", "-n", "400", "--no-pager", "-o", "cat"],
            capture_output=True, text=True, timeout=SHORT_TIMEOUT)
    except (subprocess.TimeoutExpired, OSError):
        return {}

    netz, code = "", ""
    for zeile in fertig.stdout.splitlines():
        if "Activation: failed for connection" in zeile:
            netz = zeile.rsplit("'", 2)[-2] if zeile.count("'") >= 2 else ""
        elif "-> failed (reason '" in zeile:
            code = zeile.split("-> failed (reason '", 1)[1].split("'", 1)[0]
        elif "Activation: successful" in zeile and "wlan" in zeile:
            netz, code = "", ""        # a later success cancels the failure
    if not code or code == "none":
        return {}
    return {"ssid": netz, "code": code,
            "text": tr(_GRUENDE[code]) if code in _GRUENDE
            else tr("NetworkManager meldet „{code}“.", code=code)}


def saved() -> set[str]:
    """The networks the box already knows the password for."""
    code, aus = _lauf(["-t", "-f", "NAME,TYPE", "connection", "show"])
    if code:
        return set()
    namen = set()
    for zeile in aus.splitlines():
        teile = _felder(zeile)
        if len(teile) >= 2 and "wireless" in teile[1]:
            namen.add(teile[0])
    return namen


def networks(rescan: bool = True) -> list[dict[str, Any]]:
    """Everything in range, strongest first, one entry per name.

    A network often answers on several channels at once, 2.4 and 5 GHz under
    the same name. Showing it three times would only make the list longer, so
    the strongest of them wins.
    """
    code, aus = _lauf(["-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi",
                       "list", "--rescan", "yes" if rescan else "no"],
                      timeout=SCAN_TIMEOUT if rescan else SHORT_TIMEOUT)
    if code:
        log.debug("Wi-Fi scan failed: %s", aus)
        return []
    bekannt = saved()
    beste: dict[str, dict[str, Any]] = {}
    for zeile in aus.splitlines():
        teile = _felder(zeile)
        if len(teile) < 4:
            continue
        benutzt, ssid, stärke, sicherheit = teile[0], teile[1], teile[2], teile[3]
        if not ssid:
            continue        # a hidden network has nothing to tap on
        try:
            signal = int(stärke)
        except ValueError:
            signal = 0
        eintrag = {"ssid": ssid, "signal": signal,
                   "secure": bool(sicherheit.strip()),
                   "security": sicherheit.strip(),
                   "active": benutzt.strip() == "*",
                   "saved": ssid in bekannt}
        alt = beste.get(ssid)
        if alt is None or eintrag["signal"] > alt["signal"]:
            if alt is not None:
                eintrag["active"] = eintrag["active"] or alt["active"]
            beste[ssid] = eintrag
    return sorted(beste.values(), key=lambda n: (-n["active"], -n["signal"], n["ssid"].lower()))


def connect(ssid: str, password: str | None = None) -> dict[str, Any]:
    """Join a network. Takes seconds, so never call this on the UI thread.

    With no password, the stored profile is used - that is the case for a
    network the box has been on before.
    """
    if not ssid:
        return {"ok": False, "error": tr("Kein Netz gewählt")}
    if not radio_on():
        set_radio(True)
        time.sleep(1.5)

    if password:
        # --ask makes nmcli read the secret from standard input instead of
        # taking it from the command line, where `ps` would show it to every
        # process on the box.
        code, aus = _lauf(["--ask", "device", "wifi", "connect", ssid],
                          eingabe=password + "\n", timeout=CONNECT_TIMEOUT)
    else:
        code, aus = _lauf(["device", "wifi", "connect", ssid], timeout=CONNECT_TIMEOUT)

    if code == 0:
        jetzt = status()
        return {"ok": True, "ssid": jetzt.get("ssid") or ssid, "ip": jetzt.get("ip", "")}
    # A failed attempt leaves a profile behind that would be retried on every
    # boot. Away with it, or a mistyped password haunts the box.
    if password:
        forget(ssid)
    return {"ok": False, "error": _klartext(aus)}


def disconnect() -> bool:
    gerät = device()
    if not gerät:
        return False
    code, _ = _lauf(["device", "disconnect", gerät], timeout=SHORT_TIMEOUT)
    return code == 0


def forget(ssid: str) -> bool:
    """Delete the stored profile, so the box stops joining this network."""
    if not ssid:
        return False
    code, _ = _lauf(["connection", "delete", ssid], timeout=SHORT_TIMEOUT)
    return code == 0
