"""Finding a Wi-Fi and joining it, right on the screen.

It stands on its own page in the settings, and it is the first thing the
welcome screen of a new booth asks for.

The booth may do this without any extra privilege: it runs in a real local
login session, and polkit grants such a session the network rights by itself.
The same command over SSH would be refused.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout

from booth.language import tr

from . import theme
from .controls import Card, MenuRow, button, clear, label

log = logging.getLogger(__name__)


class _Bridge(QObject):
    done = Signal(dict)


class WifiPanel(Card):
    """How the booth is connected, the networks in range, and the way onto one of them."""

    #: What is known now, after every search and every attempt: see `known`.
    news = Signal(dict)

    #: What the last panel knew. The next one begins with it, so the list does
    #: not start empty every time the page is opened.
    last: dict[str, Any] = {}

    def __init__(self, keyboard, scan_code: Callable[[], None], scale: float = 1.0) -> None:
        super().__init__()
        self.keyboard = keyboard
        self.scale = scale
        #: The state, the networks, and whether something is under way.
        self.known: dict[str, Any] = dict(self.last)
        # Kept alive by the thread that uses it. The panel may be gone by the
        # time its answer arrives, and then nobody is listening any more.
        self.bridge = _Bridge()
        self.bridge.done.connect(self._done)

        self.says = label("", "sub", wrap=True)
        self.box.addWidget(self.says)
        self.box.addSpacing(14)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.search_btn = button(tr("Netze suchen"), "action", self.search)
        row.addWidget(self.search_btn)
        # Beats typing a password of twenty random characters on a
        # touchscreen keyboard, which is what the alternative is.
        row.addWidget(button(tr("Mit QR-Code"), "quiet", scan_code))
        self.leave_btn = button(tr("Trennen"), "quiet", self.leave)
        row.addWidget(self.leave_btn)
        row.addStretch(1)
        self.box.addLayout(row)
        self.box.addSpacing(18)

        self.list = QVBoxLayout()
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(0)
        self.box.addLayout(self.list)

        self.refresh()
        self.search()

    # -- what it shows ---------------------------------------------------------------
    def refresh(self) -> None:
        """The line about the connection and the list, from what is known."""
        state = self.known.get("status") or {}
        busy = bool(self.known.get("busy"))
        error = self.known.get("error")
        self.says.setText(error or self._in_words(state, busy))
        self.says.setStyleSheet(f"color: {theme.ERR_INK.name()};" if error else "")
        self.search_btn.setEnabled(not busy and state.get("available", True))
        self.leave_btn.setVisible(bool(state.get("connected")))

        clear(self.list)
        networks = self.known.get("networks") or []
        for i, network in enumerate(networks):
            notes = [tr("{n} %", n=network["signal"]),
                     tr("gesichert") if network["secure"] else tr("offen")]
            if network["saved"]:
                notes.append(tr("gespeichert"))
            if network["active"]:
                notes.append(tr("verbunden", about="network"))
            row = MenuRow(network["ssid"], " · ".join(notes), last=(i == len(networks) - 1),
                          scale=self.scale)
            row.setEnabled(not busy)
            row.clicked.connect(lambda _=False, n=network: self._picked(n))
            self.list.addWidget(row)

    def _in_words(self, state: dict[str, Any], busy: bool) -> str:
        note = self.known.get("note") or tr("Einen Moment …")
        if busy and not state.get("connected"):
            return note
        if not state.get("available"):
            return tr("Diese Box hat kein WLAN-Modul. Sie läuft am Netzwerkkabel.")
        if state.get("connected") and state.get("ssid"):
            parts = [tr("Verbunden mit {name}", name=state["ssid"])]
            if state.get("ip"):
                parts.append(state["ip"])
            if state.get("signal"):
                parts.append(tr("Signal {n} %", n=state["signal"]))
            if state.get("gateway"):
                parts.append(tr("Router {address}", address=state["gateway"]))
            return ", ".join(parts) + (f". {note}" if busy else "")
        if self.known.get("cable"):
            return tr("Die Box hängt am Netzwerkkabel, WLAN braucht sie dann nicht.")
        # Not just that it failed, but why. "Nicht verbunden" on its own sent
        # the host hunting for an afternoon while the log had said
        # 'no-secrets' the whole time.
        reason = state.get("failure") or {}
        if reason.get("text"):
            where = (tr("Nicht verbunden mit „{ssid}“.", ssid=reason["ssid"])
                     if reason.get("ssid") else tr("Nicht verbunden."))
            return f"{where} {reason['text']}"
        return tr("Nicht verbunden. Am Kabel läuft die Box trotzdem.")

    # -- in the background, never on the thread that paints --------------------------
    def _work(self, job: Callable[[Any], str | None], note: str) -> None:
        """One job on a thread of its own, the result delivered by signal.

        A search takes seconds, connecting takes longer because DHCP has to
        answer as well. On the paint thread the screen would stand still.
        `job` gets the Wi-Fi module and gives back what went wrong, if it did.
        """
        self.known = {**self.known, "busy": True, "note": note, "error": ""}
        self.refresh()
        bridge = self.bridge

        def work() -> None:
            from booth.hardware import wifi  # noqa: PLC0415
            from booth.hardware.system import network_status  # noqa: PLC0415

            found: dict[str, Any] = {"busy": False, "error": ""}
            try:
                found["error"] = job(wifi) or ""
                found["status"] = wifi.status()
                found["networks"] = wifi.networks(rescan=False)
                network = network_status()
                found["cable"] = network["up"] and network["kind"] == "LAN"
            except Exception as exc:  # noqa: BLE001 - must not take the screen down
                log.exception("Wi-Fi task failed")
                found["error"] = str(exc) or exc.__class__.__name__
            bridge.done.emit(found)

        threading.Thread(target=work, name="ui-wlan", daemon=True).start()

    def _done(self, found: dict[str, Any]) -> None:
        self.known = WifiPanel.last = found
        self.refresh()
        self.news.emit(found)

    def search(self) -> None:
        def job(wifi) -> None:
            if not wifi.device():
                return
            if not wifi.radio_on():
                wifi.set_radio(True)
            wifi.networks(rescan=True)
        self._work(job, tr("Wird gesucht …"))

    def _picked(self, network: dict[str, Any]) -> None:
        """A network was tapped: join it, and only ask when that is needed."""
        if network["active"]:
            return
        if not network["secure"] or network["saved"]:
            self.join(network["ssid"], None)
            return
        self.keyboard.ask_text(tr("Passwort für {name}", name=network["ssid"]), "",
                               lambda typed, s=network["ssid"]: self.join(s, typed),
                               hint=tr("Mindestens 8 Zeichen"), secret=True)

    def join(self, ssid: str, password: str | None) -> None:
        def job(wifi) -> str:
            result = wifi.connect(ssid, password)
            return "" if result.get("ok") else result.get("error") or tr("Verbinden fehlgeschlagen")
        self._work(job, tr("Verbinde mit {name} …", name=ssid))

    def leave(self) -> None:
        def job(wifi) -> None:
            wifi.disconnect()
        self._work(job, tr("Wird getrennt …"))
