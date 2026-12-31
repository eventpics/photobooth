"""The USB stick: the one place where the pictures are kept.

They belong to the people at the party, who take them home on the stick.
Nothing of them stays on the memory card, so nothing can turn up at the next
party either. Without a stick, or with one that is full, no picture is taken.

Files are written to a temporary name, read back, and renamed into place. A
stick that is pulled out in the middle of it never holds half a picture that
the couple finds broken later.
"""

from __future__ import annotations

import errno
import logging
import os
import shutil
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .language import tr
from .memory import forget

log = logging.getLogger(__name__)

#: Written to the booth's own stick, so a guest's one plugged in for charging
#: never silently receives the whole evening.
MARKER = ".eventpics-fotobox"

#: What a picture is called while it is being written. One name for all of
#: them: what is left of one when the stick is pulled out is overwritten by the
#: next, as soon as it is back.
UNFINISHED = "unfinished.part"

#: With less room than this no series is begun. The largest there is, four
#: shots and their sheet, takes a tenth of it.
FULL = 100 * 1024 ** 2

#: A stick that is plugged in for so long and still cannot be written to never
#: will be. Right after switching on it may take 50 seconds, see attached().
MOUNTING_S = 120.0


@dataclass(frozen=True)
class Stick:
    """A stick that is plugged in and can be written to."""

    mount: Path
    #: The same one again tomorrow, in another socket or after a restart.
    id: str


def _identity(mount: Path) -> str:
    """The serial number of the file system. For an ordinary folder, its path."""
    try:
        device = os.stat(mount).st_dev
        for link in Path("/dev/disk/by-uuid").iterdir():
            if os.stat(link).st_rdev == device:
                return link.name
    except OSError:
        pass
    return str(mount)


class UsbTarget:
    """Finds the stick of the evening and puts the pictures onto it."""

    def __init__(self, config, events=None) -> None:
        self.config = config
        self.events = events
        self._mount: Path | None = None
        #: What the last look found: which stick, and how much room there is on
        #: it. The interface goes by this, because it cannot look itself: a
        #: stick that is just being written to takes its time to answer.
        self.id: str | None = None
        self._free: int | None = None
        self._total: int | None = None
        #: Since when there has been no stick. None while there is one.
        self._away_since: float | None = None
        #: Since when there is one that is not ready yet.
        self._mounting_since: float | None = None
        #: Whether it did not take the last picture.
        self._refused = False

    def section(self) -> dict[str, Any]:
        return self.config.section("usb")

    def _search_roots(self) -> list[Path]:
        configured = self.section().get("search_paths")
        if configured:
            return [Path(p) for p in configured]
        roots = [Path("/media"), Path("/mnt")]
        found: list[Path] = []
        for root in roots:
            if not root.is_dir():
                continue
            for child in root.iterdir():
                # /media/<user>/<label> on Raspberry Pi OS, /mnt/<label> elsewhere
                found.append(child)
                if child.is_dir():
                    found.extend(c for c in child.iterdir() if c.is_dir())
        return found

    def find_mount(self) -> Path | None:
        require_marker = bool(self.section().get("require_marker", False))
        # Only a blind search insists on a real mount point. Someone who
        # names a path in the settings means that path, even if it is an
        # ordinary folder - for trying things out, say.
        nur_einhaengepunkte = not self.section().get("search_paths")
        candidates: list[Path] = []
        for path in self._search_roots():
            try:
                if not path.is_dir() or not os.access(path, os.W_OK):
                    continue
                # A writable folder is not yet a stick. On some systems
                # /media/<user> belongs to the user and so looked like a
                # volume - the box then reported the SD card's free space as
                # the stick's.
                if nur_einhaengepunkte and not os.path.ismount(path):
                    continue
                if (path / MARKER).exists():
                    return path                  # our own prepared stick wins
            except OSError:
                continue
            candidates.append(path)
        if require_marker:
            return None
        # A second one plugged in later does not get the rest of the evening.
        if self._mount not in candidates:
            self._mount = candidates[0] if candidates else None
        return self._mount

    def here(self) -> Stick | None:
        """The stick that is plugged in at this moment."""
        mount = self.find_mount()
        return Stick(mount, _identity(mount)) if mount else None

    def attached(self) -> bool:
        """Is a USB partition physically plugged in, mounted or not?

        Two different questions hide behind "is there a stick". Mounting is
        done by a udev rule, and at power-on that rule fires late: measured on
        the Pi, the interface was up after 49 seconds and the stick appeared
        at 98. In between, a stick that was plugged in the whole time looked
        missing, and the box said so in a banner across the screen. Somebody
        unplugged it and plugged it in again, which "helped" - the system was
        up by then and udev answered at once.

        Read from sysfs, so it costs nothing and needs no privilege: a block
        device that is a partition and sits on a USB bus.
        """
        try:
            eintraege = list(Path("/sys/class/block").iterdir())
        except OSError:
            return False
        for geraet in eintraege:
            if not (geraet / "partition").exists():
                continue
            try:
                pfad = str(geraet.resolve())
            except OSError:
                continue
            if "/usb" in pfad:
                return True
        return False

    def poll_presence(self) -> bool:
        """Notice a stick being plugged in, pulled out or filled up, and say so.

        True when there is one now that was not there at the last look.
        """
        first = self.id is None and self._away_since is None
        before, was_full, stick, usage = self.id, self.full, self.here(), None
        if stick:
            try:
                usage = shutil.disk_usage(stick.mount)
            except OSError:
                stick = None                     # pulled out this very moment
        now = time.monotonic()
        self.id = stick.id if stick else None
        self._free, self._total = (usage.free, usage.total) if stick else (None, None)
        self._away_since = None if stick else self._away_since or now
        self._mounting_since = ((self._mounting_since or now)
                                if not stick and self.attached() else None)
        came = stick is not None and self.id != before
        if came or not stick:
            self._refused = False
        if self.events and not first:
            if came:
                self.events.add(tr("USB-Stick angesteckt"), "good")
            elif before and not stick:
                self.events.add(tr("USB-Stick entfernt"), "warn")
        if self.events and self.full and not was_full:
            self.events.add(tr("Der USB-Stick ist voll"), "error")
        return came

    @property
    def missing(self) -> bool:
        """Whether there was no stick the last time somebody looked."""
        return self._away_since is not None

    @property
    def away_s(self) -> float:
        """For how long there has been none."""
        return time.monotonic() - self._away_since if self._away_since is not None else 0.0

    @property
    def full(self) -> bool:
        """Whether there was no room for another series."""
        return self._free is not None and self._free < FULL

    @property
    def stuck(self) -> bool:
        """Whether there is a stick that does not take any pictures."""
        return self._refused or (self._mounting_since is not None
                                 and time.monotonic() - self._mounting_since > MOUNTING_S)

    def status(self) -> dict[str, Any]:
        """What the last look found, for the screen."""
        return {
            "present": self.id is not None,
            # Hardware there but not usable yet: still being mounted, or the
            # mount failed. Both deserve a different sentence than "missing".
            "attached": self.id is not None or self._mounting_since is not None,
            "full": self.full,
            "stuck": self.stuck,
            "free_gb": None if self._free is None else round(self._free / 1e9, 2),
            "total_gb": None if self._total is None else round(self._total / 1e9, 2),
        }

    # -- the pictures ------------------------------------------------------
    def put(self, source: Path, kind: str) -> tuple[str, str]:
        """Copy one picture onto the stick. Raises if it cannot be completed.

        Returns the stick, and where on it the picture is now.
        """
        picture, taken = source.read_bytes(), source.stat().st_mtime_ns
        stick = self.here()
        if stick is None:
            raise FileNotFoundError(tr("Kein USB-Stick angesteckt"))
        try:
            place = self._put(picture, source.name, kind, stick.mount, taken)
        except OSError as exc:
            if self.here() != stick:
                raise FileNotFoundError(tr("Kein USB-Stick angesteckt")) from exc
            self._refused = True
            why = tr("Er ist voll") if exc.errno == errno.ENOSPC else exc.strerror or str(exc)
            raise OSError(tr("Der Stick nimmt keine Bilder mehr an, die letzten warten auf "
                             "einen anderen. {why}.", why=why.rstrip("."))) from exc
        self._refused = False
        return stick.id, str(place.relative_to(stick.mount))

    def _put(self, picture: bytes, name: str, kind: str, mount: Path, taken: int) -> Path:
        folder = mount
        for each in (*Path(self.section().get("folder", "Fotobox")).parts,
                     tr("Bilder" if kind == "result" else "Einzelaufnahmen", about="folder")):
            # One by one, so that this fails if the stick is gone by now. In its
            # place there would otherwise be a folder on the memory card.
            folder = folder / each
            folder.mkdir(exist_ok=True)
        # Nothing on a stick is ever overwritten. A booth without a network has
        # no idea of the time, and two pictures can end up with the same name.
        target, number = folder / name, 1
        while target.exists():
            if _holds(target, picture):
                return target                    # already there, nothing to do
            number += 1
            target = folder / f"{Path(name).stem}-{number}{Path(name).suffix}"

        tmp = folder / UNFINISHED
        try:
            with open(tmp, "wb") as fh:
                fh.write(picture)
                fh.flush()
                os.fsync(fh.fileno())            # survive an unplug right after
                forget(fh)
            # Looked at once more, because it is the only one from here on.
            if not _holds(tmp, picture):
                raise OSError(tr("Er speichert die Bilder nicht richtig"))
            with suppress(OSError):              # the date a computer shows for it
                os.utime(tmp, ns=(taken, taken))
            os.replace(tmp, target)
        except OSError:
            # What there is of it takes up room on a stick that may be full.
            with suppress(OSError):
                tmp.unlink()
            raise
        # The new name as well, and folders that were not there before, or the
        # picture is on the stick and nobody finds it.
        for each in (folder, folder.parent, mount):
            with suppress(OSError):
                names = os.open(each, os.O_RDONLY)
                try:
                    os.fsync(names)
                finally:
                    os.close(names)
        return target

    def find(self, picture: dict[str, Any]) -> Path | None:
        """Where a picture from the journal is now, None if there is none any more.

        Raises when it is on a stick that is not plugged in.
        """
        if not picture["stick"]:
            path = Path(picture["path"])
        else:
            stick = self.here()
            if stick is None or stick.id != picture["stick"]:
                raise FileNotFoundError(tr("Der USB-Stick mit den Bildern steckt nicht"))
            path = stick.mount / picture["place"]
        return path if path.exists() else None


def _holds(path: Path, picture: bytes) -> bool:
    """Whether this file is that picture, to the last byte."""
    if path.stat().st_size != len(picture):
        return False
    with open(path, "rb") as fh:
        same = fh.read() == picture
        forget(fh)
    return same
