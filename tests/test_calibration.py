"""The calibration against a camera made of numbers.

Needs numpy and Pillow, nothing else. The booth has both:

    python3 tests/test_calibration.py

A wall, a sheet, a person and a string of lights are drawn at the size they
have on a real photograph, each blurred by how far the lens is from its own
sharp position. Then the calibration has to find that position, and it has to
say so when there is nothing to find.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import threading
import time
import types
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR))

from booth.backend import Backend  # noqa: E402
from booth.hardware import camera as cam  # noqa: E402
from booth.hardware import focus  # noqa: E402
from booth.hardware.light import GodoxLight  # noqa: E402
from booth.later import wait_for_writes  # noqa: E402
from booth.session import BoothSession  # noqa: E402

W, H = 1944, 1296
checks = 0


def check(ok: bool, text: str) -> None:
    global checks
    checks += 1
    print(f"  {'ok  ' if ok else 'FALSCH'} {text}")
    if not ok:
        sys.exit(1)


# -- things in front of the camera ------------------------------------------------------
rng = np.random.default_rng(7)


def layer() -> tuple[Image.Image, ImageDraw.ImageDraw, Image.Image, ImageDraw.ImageDraw]:
    picture, mask = Image.new("L", (W, H), 165), Image.new("L", (W, H), 0)
    return picture, ImageDraw.Draw(picture), mask, ImageDraw.Draw(mask)


def sheet() -> tuple[Image.Image, Image.Image]:
    """Printed paper, as large as A4 is at two metres."""
    picture, ink, mask, shape = layer()
    x, y = W // 2 - 178, H // 2 - 250
    for draw, colour in ((ink, 215), (shape, 255)):
        draw.rectangle((x, y, x + 356, y + 503), fill=colour)
    line = y + 30
    for size in (22, 18, 14, 12, 10, 9, 8, 7, 6, 6, 5, 5, 5, 5):
        at = x + 24
        while at < x + 320:
            wide = int(size * rng.uniform(0.2, 0.9)) + 1
            ink.rectangle((at, line, at + wide, line + size), fill=45)
            at += wide + max(2, size // 3)
        line += int(size * 1.6) + 14
    return picture, mask


def person() -> tuple[Image.Image, Image.Image]:
    """A head and shoulders in a plain shirt. Not much to hold on to."""
    picture, ink, mask, shape = layer()
    middle = W // 2
    for draw, colours in ((ink, (110, 60, 175)), (shape, (255, 255, 255))):
        draw.rounded_rectangle((middle - 330, 640, middle + 330, H + 200), 160, fill=colours[0])
        draw.ellipse((middle - 160, 190, middle + 160, 640), fill=colours[1])
        draw.ellipse((middle - 135, 270, middle + 135, 650), fill=colours[2])
    for side in (-60, 60):
        ink.ellipse((middle + side - 24, 420, middle + side + 24, 440), fill=70)
        ink.rectangle((middle + side - 34, 384, middle + side + 34, 394), fill=60)
    ink.rectangle((middle - 45, 565, middle + 45, 577), fill=120)
    return picture, mask


def lights() -> tuple[Image.Image, Image.Image]:
    """A wall full of small lamps, much livelier than any guest."""
    picture, ink, mask, shape = layer()
    shape.rectangle((0, 0, W, H), fill=255)
    for x, y in zip(rng.integers(0, W, 900), rng.integers(0, H, 900)):
        ink.ellipse((x - 5, y - 5, x + 5, y + 5), fill=250)
    return picture, mask


THINGS = {"sheet": sheet(), "person": person(), "lights": lights()}
SLOPE = np.linspace(-18, 18, W, dtype=np.float32)[None]
GRAIN = rng.normal(0, 1.6, (H, W)).astype(np.float32)


@lru_cache(maxsize=48)
def blurred(name: str, off: float) -> list[np.ndarray]:
    blur = ImageFilter.GaussianBlur(3.2 * off + 0.6)
    return [np.asarray(part.filter(blur)) for part in THINGS[name]]


def photograph(lens: float, scene: dict[str, float]) -> np.ndarray:
    """What the camera sees: every thing in the scene, sharp at its own position."""
    seen = np.full((H, W), 165, np.float32)
    for name, own in scene.items():
        picture, mask = blurred(name, round(abs(lens - own), 3))
        seen += (picture - seen) * (mask / np.float32(255))
    seen += SLOPE + np.roll(GRAIN, tuple(rng.integers(0, 1000, 2)), (0, 1))
    return np.repeat(np.clip(seen, 0, 255).astype(np.uint8)[:, :, None], 3, axis=2)


def answer(scene: dict[str, float]) -> focus.Sharpest | None:
    return focus.sharpest(focus.SWEEP, [focus.structure(photograph(lens, scene))
                                        for lens in focus.SWEEP])


print("Die Schärfe im Bild")
for own in (0.62, 1.05, 1.31):
    found = answer({"sheet": own})
    check(found is not None and abs(found.lens - own) < 0.06,
          f"ein Blatt mit Text bei {own}: gefunden bei {found.lens}")
check(answer({}) is None, "eine leere Wand: nichts gefunden, und es wird nicht geraten")
found = answer({"person": 1.25})
check(found is not None and abs(found.lens - 1.25) < 0.1,
      f"ein Mensch ohne Blatt bei 1.25: gefunden bei {found.lens}")
found = answer({"lights": 0.85, "person": 1.25})
check(found is not None and abs(found.lens - 1.25) < 0.12,
      f"derselbe vor einer Lichterwand bei 0.85: gefunden bei {found.lens}")
found = answer({"lights": 0.85, "sheet": 1.25})
check(found is not None and abs(found.lens - 1.25) < 0.12,
      f"das Blatt vor der Lichterwand: gefunden bei {found.lens}")


# -- the whole step, with a camera that takes its time ----------------------------------
class FakeSensor:
    """Answers like picamera2. New values arrive two frames after they were
    set, and the lens is one frame behind what it reports."""

    camera_controls = {"AfMode": (0, 2, 0), "ExposureTime": (1, 66666, 20000)}

    def __init__(self, scene) -> None:
        self.scene = scene
        self.frames = 0
        self.waiting: list[tuple[int, dict]] = []
        self.now = {"LensPosition": 1.0, "AfMode": 0}
        self.lens = 1.0
        self.taken: list[float] = []

    def set_controls(self, controls) -> None:
        self.waiting.append((self.frames + 2, dict(controls)))

    def _next_frame(self) -> None:
        self.frames += 1
        self.lens = self.now["LensPosition"]
        while self.waiting and self.waiting[0][0] <= self.frames:
            self.now.update(self.waiting.pop(0)[1])

    def capture_metadata(self, wait=False):
        self._next_frame()
        return dict(self.now)

    def capture_arrays(self, _names, wait=False):
        self._next_frame()
        self.taken.append(self.lens)
        return [photograph(self.lens, self.scene(len(self.taken), self.lens))], dict(self.now)

    @staticmethod
    def wait(job, timeout):
        return job


class Settings(dict):
    saved = 0

    def section(self, name):
        return self.setdefault(name, {})

    def save(self) -> None:
        self.saved += 1


def camera_in_front_of(scene) -> cam.PiCamera:
    settings = Settings(camera={"controls": {"lens_position": 0.577, "af_mode": 0}})
    camera = cam.PiCamera(settings, Path(tempfile.mkdtemp()))
    camera.picam2 = FakeSensor(scene)
    camera.running = True
    return camera


print("\nDer ganze Schritt")
camera = camera_in_front_of(lambda _n, _lens: {"sheet": 1.09})
result = camera.autofocus()
controls = camera.config["camera"]["controls"]
check(result["ok"] and abs(result["lens_position"] - 1.09) < 0.06,
      f"gefunden bei {result['lens_position']}, richtig ist 1.09")
check(controls["lens_position"] == result["lens_position"] and camera.config.saved == 1,
      "der gefundene Wert ist gespeichert")
check([round(v, 2) for v in camera.picam2.taken[:11]] == list(focus.SWEEP),
      "jedes Bild entsteht erst, wenn die Linse wirklich dort steht")
for _ in range(4):
    camera.picam2._next_frame()
check(camera.picam2.lens == result["lens_position"], "danach steht die Linse dort und bleibt dort")

for name, scene, reason in (
        ("eine leere Wand", lambda _n, _lens: {}, "blank"),
        ("jemand direkt an der Box", lambda _n, _lens: {"sheet": 2.05}, "near"),
        # Twelve pictures a pass, the last of them the check.
        ("jemand läuft zweimal durchs Bild",
         lambda n, _lens: {"person": 1.2} if (n - 1) % 12 in (5, 6, 7) else {}, "moved")):
    camera = camera_in_front_of(scene)
    result = camera.autofocus()
    kept = camera.config["camera"]["controls"]["lens_position"]
    check(not result["ok"] and result["reason"] == reason and kept == 0.577,
          f"{name}: der alte Wert bleibt")
    check("Blatt mit Text" in result["note"], f"und die Box sagt, was hilft: {result['note'][:48]} …")

camera = camera_in_front_of(
    lambda n, _lens: {"sheet": 1.2, "person": 1.9} if n in (9, 10, 11) else {"sheet": 1.2})
result = camera.autofocus()
check(result["ok"] and abs(result["lens_position"] - 1.2) < 0.1,
      f"läuft nur einmal jemand durch, stimmt es trotzdem: {result['lens_position']}")


# -- light ------------------------------------------------------------------------------
print("\nDas Licht")
for light, limit, want in ((30000, 66666, (10000, 3.0)), (80000, 66666, (10000, 8.0)),
                           (100000, 66666, (12500, 8.0)), (900000, 66666, (66666, 8.0)),
                           (5000, 66666, (4452, 1.12)), (30000, None, (10000, 3.0))):
    time_us, gain = cam.split_light(light, limit)
    check(abs(time_us - want[0]) < 1 and abs(gain - want[1]) < 0.01,
          f"{light:>6} Licht: 1/{round(1e6 / time_us)} s, Verstärkung {gain:.2f}")


class Lamp:
    """A lamp on the box and some light in the room that it cannot change."""

    def __init__(self, strong: float, room: float) -> None:
        self.strong, self.room, self.duty = strong, room, 1.0

    def _set_light(self, duty: float) -> None:
        self.duty = duty

    def measure_exposure(self) -> dict:
        wanted = 10000 / (self.strong * self.duty + self.room)
        time_us, gain = cam.split_light(wanted, 66666)
        return {"exposure_time_us": time_us, "analogue_gain": gain}


for name, strong, room, low, high in (
        ("Leuchte wie zu Hause, zwei Meter weg", 0.50, 0.02, 0.38, 0.52),
        ("dieselbe, viel näher", 1.30, 0.02, 0.12, 0.2),
        ("eine schwache Leuchte", 0.12, 0.01, 1.0, 1.0),
        ("heller Tag", 0.10, 1.50, 0.05, 0.05)):
    backend = Backend.__new__(Backend)
    backend.session = backend.camera = Lamp(strong, room)
    backend.light = types.SimpleNamespace(settles_in=lambda: 0.0)
    found = backend._tune_capture_light(1.0, 0.0)
    check(low <= found["duty"] <= high, f"{name}: {round(found['duty'] * 100)} %, "
          f"in {len(found['steps'])} Messungen")


@dataclass(frozen=True)
class Keys:
    """What the lamp's library keeps: every command uses up a number."""

    sequence_number: int = 100

    def to_json(self) -> str:
        return json.dumps({"sequence_number": self.sequence_number})


def saved() -> int:
    return json.loads(keys.read_text(encoding="utf-8")).get("sequence_number", 0)


class Radio:
    """Stands in for the lamp's library. A command takes a moment, as on air."""

    sent: list[int] = []
    is_connected = True

    def __init__(self, _address, state, state_writer) -> None:
        self.state, self.write = state, state_writer
        Radio.at_first = saved()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def set_params(self, brightness, cct=None) -> None:
        self.state = replace(self.state, sequence_number=self.state.sequence_number + 1)
        self.write(self.state)
        await asyncio.sleep(0.05)
        self.sent.append(brightness)


async def in_reach(_address, timeout):
    return True


for name, inside in (("bleak", {"BleakScanner": types.SimpleNamespace(
                         find_device_by_address=in_reach)}),
                     ("godox_mesh_bt", {"GodoxController": Radio}),
                     ("godox_mesh_bt.state", {"MeshState": types.SimpleNamespace(
                         load=lambda _path: Keys())})):
    sys.modules[name] = types.ModuleType(name)
    vars(sys.modules[name]).update(inside)

keys = Path(tempfile.mkdtemp()) / "keys.json"
keys.write_text("{}", encoding="utf-8")
lamp = GodoxLight(Settings(light={"address": "A4", "mesh_state": str(keys)}), keys.parent)
check(lamp.settles_in() == 0, "auf eine Leuchte, die nicht verbunden ist, wartet niemand")
lamp.start()
check(Radio.at_first == 100 + lamp.SEQUENCE_MARGIN,
      "der Vorsprung des Zählers steht auf der Karte, bevor die Leuchte etwas hört")
lamp.set(0.05)
time.sleep(0.02)
lamp.set(0.97)          # while "down" is still on its way
check(lamp.settles_in() == lamp.rise_s, "bevor die Leuchte es weiß, zählt der Anstieg nicht")
time.sleep(0.3)
check(Radio.sent[-1] == 97, f"runter und sofort wieder hoch: die Leuchte ist oben {Radio.sent}")
check(0.2 < lamp.settles_in() < 0.6, "danach zählt er herunter")
time.sleep(0.6)
check(lamp.settles_in() == 0, "und nach 0,7 s ist das Licht ganz da")


class BusyCard(type(keys)):
    """A memory card that is in the middle of writing a photograph."""

    def write_text(self, *args, **named) -> int:
        time.sleep(0.6)
        return super().write_text(*args, **named)


lamp.state_path = BusyCard(keys)
lamp.set(0.05)
time.sleep(0.1)
lamp.set(0.97)
time.sleep(0.3)
check(Radio.sent[-2:] == [5, 97],
      f"die Speicherkarte ist beschäftigt: die Leuchte erfährt es trotzdem sofort {Radio.sent}")
lamp.state_path = keys

for kind, wanted in ((lamp, 0.7), (types.SimpleNamespace(rise_s=0.0), 0.2)):
    session = types.SimpleNamespace(light=kind, config=Settings(gpio={"light_ramp_ms": 200}))
    check(BoothSession._light_ramp_s(session) == wanted,
          f"bei 200 ms Vorlauf geht das Licht {wanted} s vor dem Auslösen an")
lamp.set(0.05)
time.sleep(0.2)
lamp.stop()
check(Radio.sent[-2:] == [5, 0], "beim Beenden geht sie aus")
wait_for_writes()
check(saved() == 100 + lamp.SEQUENCE_MARGIN + len(Radio.sent),
      f"und die Karte kennt am Ende den letzten Zählerstand ({saved()})")

# The command reached the lamp late. The photograph waits for the light.
session = BoothSession.__new__(BoothSession)
session._cancel, session._skip = threading.Event(), threading.Event()
session.LIGHT_PATIENCE_S = 0.8
for name, late, cancelled, low, high, answer in (
        ("die Leuchte ist so weit: das Foto wartet nicht", 0.0, False, 0.0, 0.05, ""),
        ("sie hört es 0,3 s zu spät: das Foto wartet so lange", 0.3, False, 0.28, 0.45, ""),
        ("sie hört es nie: nach einer Weile wird trotzdem fotografiert", 99, False, 0.75, 1.0, ""),
        ("abgebrochen wird auch in dieser Zeit sofort", 99, True, 0.0, 0.1, "cancel")):
    there = time.monotonic() + late
    session.light = types.SimpleNamespace(
        settles_in=lambda there=there: max(0.0, min(0.7, there - time.monotonic())))
    (session._cancel.set if cancelled else session._cancel.clear)()
    began = time.monotonic()
    said = session._await_light()
    took = time.monotonic() - began
    check(said == answer and low <= took <= high, f"{name} ({took:.2f} s)")

print(f"\n{checks} Prüfungen, alle bestanden.")
