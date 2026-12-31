"""Configuration loading and persistence.

Settings live in a plain JSON file so the web UI can write them back after
the values have been dialled in interactively. Whatever ends up in this file
is what the real booth software should start from.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from booth.later import later, wait_for_writes

log = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parent.parent.parent / "config.json"

_lock = threading.Lock()


class Config:
    """Mutable configuration backed by a JSON file."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_PATH
        self.data: dict[str, Any] = {}
        #: Why the last writing failed: the card is full, or read-only.
        self._trouble: OSError | None = None
        self.load()

    def load(self) -> None:
        """Read the configuration, and write one first if this box has none.

        config.json carries the PIN and, once the gallery is set up, the API
        key of a real box, so it is deliberately not in the repository. A
        fresh clone therefore has none, and without this the booth stopped
        before it had drawn anything. The example beside it is a complete
        configuration: it is copied once, and from then on this is an
        ordinary file that the settings write back to.
        """
        frisch = not self.path.exists()
        quelle = self.path.with_name("config.example.json") if frisch else self.path
        if frisch and not quelle.exists():
            raise FileNotFoundError(
                f"Neither {self.path} nor {quelle} is there. The booth cannot start "
                f"without a configuration.")
        with _lock:
            with quelle.open(encoding="utf-8") as fh:
                self.data = json.load(fh)
        if frisch:
            self.save()
            wait_for_writes()       # the next one to look for it has to find it
            log.warning("Keine %s gefunden, aus %s angelegt", self.path.name, quelle.name)
        else:
            log.info("Configuration loaded from %s", self.path)

    def save(self) -> None:
        """Write the current configuration back to disk, without waiting for the card.

        So it cannot tell whether this time went well, only about the last
        one. A card that takes nothing any more is found out one change late.
        """
        with _lock:             # or an older state could end up behind a newer one
            text = json.dumps(self.data, indent=2, ensure_ascii=False) + "\n"
            later(lambda: self._write(text))
        if self._trouble is not None:
            raise self._trouble

    def _write(self, text: str) -> None:
        # Never half a file: written beside it and put in its place. The PIN
        # and the API key are in it, so nobody else on this box may read it.
        tmp = self.path.with_suffix(".json.tmp")
        try:
            tmp.touch()
            tmp.chmod(0o600)
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            self._trouble = exc
            raise
        self._trouble = None
        log.info("Configuration written to %s", self.path)

    def section(self, name: str) -> dict[str, Any]:
        return self.data.setdefault(name, {})

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.section(section).get(key, default)
