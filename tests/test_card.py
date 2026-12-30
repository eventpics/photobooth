"""What somebody can leave on the memory card for the booth, see autostart/card.sh.

Only the parts that work on any computer: growing the card and opening SSH
need a Raspberry Pi, or the image that tools/build-image.sh starts for that.

    python3 tests/test_card.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
checks = 0


def check(true: bool, what: str) -> None:
    global checks
    checks += 1
    print(("  ok   " if true else "  FEHLER ") + what)
    if not true:
        sys.exit(1)


with tempfile.TemporaryDirectory(prefix="card-") as folder:
    work = Path(folder)
    boot, booth = work / "bootfs", work / "booth"
    boot.mkdir()
    booth.mkdir()
    stored = booth / "config.json"

    def start() -> str:
        """The booth is switched on with this card."""
        done = subprocess.run(
            ["bash", str(ROOT / "autostart" / "card.sh"), str(booth), "nobody"],
            env={**os.environ, "BOOT": str(boot), "STATE": str(work / "state")},
            capture_output=True, text=True, timeout=30)
        return done.stdout + done.stderr

    def set_up() -> dict:
        """A booth that has been in use for a while, as its file is."""
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        data["app"]["first_start"] = False
        data["booth"].update(pin="8350", event_title="Käthes Fünfziger")
        data["light"].update(kind="godox", address="AA:BB")
        stored.write_text(json.dumps(data), encoding="utf-8")
        stored.chmod(0o644)
        return data

    before = set_up()
    (boot / "config.txt").write_text("arm_64bit=1\n")
    (boot / "my-new-pin.txt").write_text("")
    text = start()
    check(json.loads(stored.read_text(encoding="utf-8")) == before and not text,
          "liegt nichts für sie auf der Karte, bleibt alles, wie es ist")

    for name, folder_too in (("new-pin", True), ("new-pin.txt", False), ("New-PIN.rtf", False)):
        before = set_up()
        (boot / name).mkdir() if folder_too else (boot / name).write_text("")
        text = start()
        after = json.loads(stored.read_text(encoding="utf-8"))
        check(after["booth"]["pin"] == "1234" and after["app"]["first_start"] is True,
              f"„{name}“ vergisst die PIN, und das Willkommen fragt nach einer neuen")
        check(not (boot / name).exists(), "das gilt nur einmal")
        after["booth"]["pin"], after["app"]["first_start"] = "8350", False
        check(after == before, "und sonst ändert sich nichts")
    check(oct(stored.stat().st_mode & 0o777) == "0o600", "lesen darf die Datei nur die Box selbst")
    check("8350" not in text and "1234" not in text, "keine PIN steht im Protokoll")
    check((boot / "config.txt").exists() and (boot / "my-new-pin.txt").exists(),
          "andere Dateien auf der Karte rührt sie nicht an")

    stored.write_text("{ kaputt", encoding="utf-8")
    (boot / "new-pin").mkdir()
    start()
    check(stored.read_text(encoding="utf-8") == "{ kaputt" and (boot / "new-pin").exists(),
          "eine kaputte Konfiguration überschreibt sie nicht")
    (boot / "new-pin").rmdir()

    set_up()
    (boot / "ssh-key.pub").write_text("das ist kein Schlüssel\n")
    text = start()
    check("SSH stays closed" in text and (boot / "ssh-key.pub").exists(),
          "ein Text, der kein Schlüssel ist, öffnet keinen Zugang")

print(f"\n{checks} Prüfungen, alle bestanden.")
