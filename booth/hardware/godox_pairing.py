"""Taking over a Godox lamp from the screen, without a command line.

A lamp that has been reset belongs to nobody and says so over Bluetooth. The
booth makes up a set of keys, hands them to the lamp and keeps them in a file
of its own. From then on the lamp listens to this booth and to nobody else,
the Godox app included, until somebody resets it again.

These are the two steps called "provision" and "rebind" in the library under
vendor/godox-mesh, one right after the other. It takes half a minute, so never
call it on the interface's thread.
"""

from __future__ import annotations

import asyncio
import dataclasses
import functools
import logging
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

from ..language import tr
from .light import find_library

log = logging.getLogger(__name__)

#: How long to look for a lamp that belongs to nobody.
SEARCH_S = 15.0
#: With its keys the lamp comes back as something else, and has to be found
#: once more before anybody can talk to it.
RETURN_S = 20.0
#: So often the second step is tried. The keys are in the lamp by then, and
#: giving up means that somebody has to reset it again.
TRIES = 3
#: When all of it has to be over. Bluetooth sometimes simply never answers.
LIMIT_S = 150.0
#: The addresses the library uses for its first lamp.
BOOTH_ADDRESS, LAMP_ADDRESS = 1, 2


class PairingError(RuntimeError):
    """What went wrong, in words for whoever stands in front of the booth."""


def _library(base_dir: Path) -> SimpleNamespace:
    """What this needs of the library, fetched only when somebody needs it."""
    find_library(base_dir)
    try:
        from bleak import BleakScanner  # noqa: PLC0415
        from godox_mesh_bt.config_session import ConfigSession  # noqa: PLC0415
        from godox_mesh_bt.provisioning import ProvisioningSession  # noqa: PLC0415
        from godox_mesh_bt.scanner import MESH_PROVISIONING_SERVICE_UUID, scan  # noqa: PLC0415
    except ImportError as exc:
        log.warning("The Godox library is missing: %s", exc)
        raise PairingError(tr("Auf dieser Box fehlt das Programm für Godox-Leuchten.")) from exc
    return SimpleNamespace(BleakScanner=BleakScanner, ConfigSession=ConfigSession,
                           ProvisioningSession=ProvisioningSession, scan=scan,
                           UNOWNED=MESH_PROVISIONING_SERVICE_UUID)


def pair(base_dir: Path, state_path: Path, say: Callable[[str], None]) -> str:
    """Find the lamp and make it this booth's. Returns its Bluetooth address.

    `say` is told what is being done right now. Raises PairingError with a
    sentence for the screen, and leaves the keys of the lamp before alone.
    """
    library = _library(base_dir)
    try:
        address, state = asyncio.run(asyncio.wait_for(_pair(library, say), LIMIT_S))
    except PairingError:
        raise
    except (asyncio.TimeoutError, TimeoutError) as exc:
        log.warning("Pairing the lamp took too long")
        raise PairingError(tr("Die Leuchte antwortet nicht. Setz sie zurück und versuch es noch "
                              "einmal.")) from exc
    except Exception as exc:  # noqa: BLE001 - whatever Bluetooth comes up with
        log.warning("Pairing the lamp failed", exc_info=True)
        raise PairingError(tr("Das Verbinden hat nicht geklappt. Setz die Leuchte zurück und "
                              "versuch es noch einmal.")) from exc
    _keep(state_path, state.to_json())
    log.info("Paired with a Godox lamp (%s)", address)
    return address


async def _pair(library: SimpleNamespace, say: Callable[[str], None]) -> tuple[str, Any]:
    say(tr("Die Leuchte wird gesucht …"))
    found = await library.scan(timeout=SEARCH_S, discover=functools.partial(
        library.BleakScanner.discover, service_uuids=[library.UNOWNED]))
    # Only what is certainly a Godox. A bulb that the neighbour is setting up
    # right now says the same thing over Bluetooth, and is not ours to take.
    lamps = [device for device in found if device.likely_godox]
    if not lamps:
        raise PairingError(tr("Keine Leuchte gefunden. Ist sie eingeschaltet und zurückgesetzt?"))
    address = max(lamps, key=lambda lamp: lamp.rssi if lamp.rssi is not None else -999).address

    say(tr("Gefunden, die Leuchte wird übernommen …"))
    fresh = await library.ProvisioningSession(
        address=address, net_key=os.urandom(16), key_index=0, iv_index=0,
        unicast_address=LAMP_ADDRESS, provisioner_address=BOOTH_ADDRESS).run()
    state = dataclasses.replace(fresh, app_key=os.urandom(16).hex(), device_address=address)

    say(tr("Gleich fertig …"))
    for attempt in range(1, TRIES + 1):
        session = library.ConfigSession(address, state)
        try:
            if await library.BleakScanner.find_device_by_address(
                    address, timeout=RETURN_S) is None:
                raise ConnectionError("the lamp has not come back")
            return address, await session.run()
        except Exception as exc:  # noqa: BLE001 - the next attempt may well work
            log.warning("Attempt %d to hand over the keys failed: %s", attempt, exc)
            # The lamp ignores a number it has heard before, so go on counting.
            state = session.final_state
            _forget(address)
    raise PairingError(tr("Die Leuchte hat sich nicht zurückgemeldet. Setz sie noch einmal zurück "
                          "und versuch es dann erneut."))


def _forget(address: str) -> None:
    """Have the system forget what it knows about the lamp.

    It remembers what a device can do, and a lamp with an owner can do other
    things than one without.
    """
    try:
        subprocess.run(["bluetoothctl", "remove", address], capture_output=True, timeout=10,
                       check=False)
    except (OSError, subprocess.SubprocessError):
        log.debug("bluetoothctl is not there", exc_info=True)


def _keep(path: Path, text: str) -> None:
    """Never half a file, for this user only, and the keys before beside it."""
    if path.exists():
        path.replace(path.with_name(path.name + ".previous"))
    fresh = path.with_name(path.name + ".tmp")
    fresh.unlink(missing_ok=True)
    with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w",
                   encoding="utf-8") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    fresh.replace(path)
