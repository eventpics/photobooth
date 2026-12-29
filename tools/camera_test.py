"""Camera test: one sheet on the wall, many settings, several distances.

Answers which settings give a sharp photograph, and from how far away. Hang
docs/sharpness-test-a4.pdf on a wall at the height of the lens, put the booth
in front of it and choose the distance on the screen. The booth then takes a
series of almost two hundred pictures by itself, one folder per question:

    1-focus                every focus position, everything else held still
    2-autofocus            the positions the calibration would have chosen
    3-exposure             every exposure time, from dark to bright
    4-noise-and-sharpness  every noise filter with every sharpening, clean and grainy
    5-contrast             flat to hard
    6-light                the lamp from off to full, the sheet equally bright
    7-repeat               the first setting again: did the booth move?

Every picture carries its settings in its name, in its EXIF data and in
series.csv. The pictures come out of the same stream as the photographs of an
evening, so what is sharp here is sharp there. What a sheet cannot show is
movement: it holds still, guests do not.

The camera belongs to one program at a time, so this runs instead of the booth,
for one start. On the booth, in its folder:

    echo camera-test > .run-once

and then restart it. Closing the test brings the booth back. The pictures lie
under ~/camera-test, one folder per day and distance.
"""

from __future__ import annotations

import csv
import json
import logging
import os
import queue
import shutil
import signal
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import numpy as np

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from PySide6.QtCore import QRectF, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPen  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget  # noqa: E402

from booth.hardware.camera import split_light  # noqa: E402
from booth.ui import theme  # noqa: E402

log = logging.getLogger("camera-test")

#: Where the pictures go. Not into captures/: those are the guests' own.
TARGET = Path(os.environ.get("CAMERA_TEST_DIR", Path.home() / "camera-test"))

#: Guests stand between one and a half and two metres away. The outer ones show
#: how quickly it gets worse on either side.
DISTANCES_M = (1.25, 1.5, 1.75, 2.0, 2.25, 2.5)

#: Focal length of the Camera Module 3 in pixels of the full sensor: 4.74 mm
#: over 1.4 micrometres. Says how large the sheet appears at which distance.
FOCAL_PX = 3390.0
SHEET_MM = (210.0, 297.0)

#: Focus positions in dioptres, one over the distance in metres. The motor is
#: not calibrated per module, so the right position for two metres need not be
#: 0.5: on the first booth measured it was 1.1. The sweep therefore starts at
#: infinity and goes well past one metre.
FOCUS = tuple(round(0.1 * i, 2) for i in range(21))
FOCUS_STEP = 0.1
#: Then once more around the sharpest one, this many steps to either side.
FINE_STEP = 0.05
FINE_STEPS = 5
AUTOFOCUS_RUNS = 5
#: As far as the sweep goes on when the sharpest picture was its last one.
FOCUS_END = 3.5

#: Exposure times, each of them at every brightness. Brightness is in stops:
#: minus one is half the light.
TIMES_US = (1000, 2000, 2857, 4000, 5714, 8000, 11111, 16667, 22222, 33333, 50000, 66667)
STOPS = (-1.5, -1.0, -0.5, 0.0, 0.5)
#: Frames arrive twelve times a second, so nothing longer than this fits.
LONGEST_US = 66667
#: What the sensor can do. Its smallest gain is not one: asked for one, it takes
#: 1.12 and says so, and whoever waits for the one waits for ever.
GAIN_RANGE = (1.123, 16.0)
#: Noise filters and sharpening are compared with little, some and much grain:
#: in a clean picture all the filters look the same.
FILTER_GAINS = (2.0, 5.0, 10.0)
NOISE = ("off", "minimal", "fast", "high")
NOISE_MODES = {"off": 0, "fast": 1, "high": 2, "minimal": 3}
NOISE_NAMES = {"off": "aus", "minimal": "gering", "fast": "mittel", "high": "stark"}
SHARPEN = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0)
CONTRAST = (0.8, 1.2, 1.4)
LAMP = (1.0, 0.75, 0.5, 0.35, 0.2, 0.1, 0.0)
LAMP_TIMES_US = (2000, 4000, 8000, 16667, 33333, 66667)
#: How long the lamp gets to reach a new level.
LAMP_SETTLE_S = 1.5
REPEATS = 3

#: One series is about three hundred megabytes. Three times that has to be free.
NEEDED_BYTES = 1_000_000_000

#: How bright the paper is in every picture, of 255. Equal brightness is what
#: makes the pictures comparable: the lamp is on the booth, and at one metre
#: the sheet gets six times the light it gets at two and a half.
PAPER = 200

#: Frames that must arrive with the new settings before the picture is taken.
#: The sensor reports its values itself, the lens reports where it is going
#: rather than where it is, and the filters report nothing at all.
SETTLE_FRAMES = 4
#: Sharpening, noise filter and contrast come later than exposure and focus, and
#: no frame says when. After five frames the picture still had the old ones.
FILTER_FRAMES = 14

COUNTDOWN_S = 5

#: The rounds of a series: the folder for the pictures, and the name on screen.
ROUNDS = {
    "focus": ("1-focus", "Fokus"),
    "autofocus": ("2-autofocus", "Autofokus"),
    "exposure": ("3-exposure", "Belichtung"),
    "filters": ("4-noise-and-sharpness", "Rauschfilter und Nachschärfen"),
    "contrast": ("5-contrast", "Kontrast"),
    "light": ("6-light", "Leuchte"),
    "repeat": ("7-repeat", "Gegenprobe"),
}


@dataclass
class Shot:
    round: str
    lens: float
    time_us: float
    gain: float
    sharpness: float = 1.0
    noise: str = "fast"
    contrast: float = 1.0
    #: Brighter or darker than the paper white of the other pictures, in stops.
    ev: float = 0.0


def done_today() -> set[float]:
    """The distances with a finished series from today."""
    day = TARGET / datetime.now().strftime("%Y-%m-%d")
    return {d for d in DISTANCES_M if any(day.glob(f"{d:.2f}m*/series.json"))}


def reachable(gain: float) -> bool:
    return GAIN_RANGE[0] <= gain <= GAIN_RANGE[1] * 1.001


def split(light: float) -> tuple[float, float]:
    """Time and gain the way the booth divides them, but further into the dark."""
    time_us, _gain = split_light(light, LONGEST_US)
    gain = max(GAIN_RANGE[0], min(GAIN_RANGE[1], light / time_us))
    return min(LONGEST_US, light / gain), gain


def metres(lens: float) -> str:
    return "inf" if lens < 0.05 else f"{1 / lens:.2f}m"


def file_name(distance: float, number: int, shot: Shot, duty: float) -> str:
    """The settings, readable in the file name. Metres and dioptres are the
    lens's own scale: a sheet at 1.25 m can be sharpest at a nominal 0.75 m."""
    return (f"{distance:.2f}m_{number:03d}"
            f"_focus-{metres(shot.lens)}-{shot.lens:.2f}dpt"
            f"_time-1-{round(1e6 / shot.time_us)}s_gain-{shot.gain:.1f}_ev{shot.ev:+.1f}"
            f"_sharp-{shot.sharpness:.1f}_noise-{shot.noise}_contrast-{shot.contrast:.1f}"
            f"_light-{round(duty * 100)}.jpg")


def spoken(shot: Shot, duty: float) -> str:
    """The same for the screen."""
    lens = "unendlich" if shot.lens < 0.05 else f"{1 / shot.lens:.2f} m"
    values = (f"Fokus {lens}, 1/{round(1e6 / shot.time_us)} s, Verstärkung {shot.gain:.1f}, "
              f"Nachschärfen {shot.sharpness:.1f}, Rauschfilter {NOISE_NAMES[shot.noise]}, "
              f"Leuchte {round(duty * 100)} %")
    return f"{ROUNDS[shot.round][1]}: {values.replace('.', ',')}"


def sheet_box(size: tuple[int, int], centre: tuple[float, float], distance: float,
              share: float = 1.0) -> tuple[int, int, int, int]:
    """Where the sheet is expected in a picture of this size, in its pixels."""
    width, height = size
    scale = FOCAL_PX / (distance * 1000.0) * width / 3888.0 * share
    w, h = SHEET_MM[0] * scale, SHEET_MM[1] * scale
    cx, cy = centre[0] * width, centre[1] * height
    return (max(0, round(cx - w / 2)), max(0, round(cy - h / 2)),
            min(width, round(cx + w / 2)), min(height, round(cy + h / 2)))


def paper_level(pixels, box: tuple[int, int, int, int]) -> float:
    """How bright the paper is. Text covers a tenth of it, so the middle value."""
    x0, y0, x1, y1 = box
    return float(np.median(pixels[y0:y1:2, x0:x1:2, 1]))


def edge_energy(pixels, box: tuple[int, int, int, int]) -> float:
    """How hard the edges are. Only good for comparing equal exposures."""
    x0, y0, x1, y1 = box
    # Every other line is plenty for a mean, and a Pi 4 has two hundred to do.
    rows = pixels[y0:y1:2, x0:x1, 1].astype(np.int32)
    columns = pixels[y0:y1, x0:x1:2, 1].astype(np.int32)
    across = rows[:, 2:] - rows[:, :-2]
    down = columns[2:] - columns[:-2]
    return float(np.mean(across * across) + np.mean(down * down))


def peak(points: list[tuple[float, float]], reach: float = 0.26) -> float:
    """The focus position where the curve is highest, between the measured ones.

    A parabola through everything near the sharpest picture, not through its two
    neighbours: near the top the differences are smaller than the grain.
    """
    top = max(points, key=lambda point: point[1])[0]
    near = [(x, y) for x, y in points if abs(x - top) <= reach]
    if len({x for x, _y in near}) < 3:
        return round(top, 3)
    bend, slope, _ = np.polyfit([x - top for x, _y in near], [y for _x, y in near], 2)
    shift = -slope / (2 * bend) if bend < 0 else 0.0
    return round(max(0.0, top + max(-reach / 2, min(reach / 2, float(shift)))), 3)


class Rig:
    """The camera and the lamp, as the series needs them."""

    def __init__(self, config) -> None:
        from booth.backend import _start_camera  # noqa: PLC0415
        from booth.hardware.gpio import create_gpio  # noqa: PLC0415
        from booth.hardware.light import create_light  # noqa: PLC0415

        self.config = config
        self.camera, note = _start_camera(config, TARGET, use_mock=False)
        if note:
            raise RuntimeError(note)
        home_made = config.section("light").get("kind", "pwm") == "pwm"
        self.gpio = create_gpio(config, use_mock=not home_made)
        self.gpio.start()
        self.lamp = create_light(config, self.gpio)
        #: Sharpening, noise filter and contrast of the last picture.
        self.filters: tuple | None = None
        self.duty = float(config.section("gpio").get("light_capture_duty", 1.0))
        # The lamp stays at the level of a photograph for the whole test.
        self.lamp.set(self.duty)

    def live_image(self, parent: QWidget, width: int, height: int) -> QWidget:
        """Not mirrored, unlike the guests' picture: the sheet is to be read."""
        from libcamera import Transform  # noqa: PLC0415 - Pi only
        from picamera2.previews.qt import QGlSide6Picamera2  # noqa: PLC0415

        widget = QGlSide6Picamera2(self.camera.picam2, parent=parent, width=width,
                                   height=height, keep_ar=True, bg_colour=(11, 12, 14),
                                   transform=Transform())
        self.camera.start()
        return widget

    def lamp_ready(self) -> bool:
        return bool(getattr(self.lamp, "connected", True))

    def lamp_dims(self) -> bool:
        return self.lamp_ready() and bool(self.lamp.dimmable)

    def remind_lamp(self) -> None:
        """Send the level once more. A lamp does not confirm, and one series was
        started in the dark because the only command had been lost."""
        nudge = getattr(self.lamp, "nudge", None)
        if nudge is not None:
            nudge()
            time.sleep(LAMP_SETTLE_S)

    def set_lamp(self, duty: float) -> None:
        if duty == self.duty:
            return
        self.duty = duty
        self.lamp.set(duty)
        time.sleep(LAMP_SETTLE_S)
        self.remind_lamp()

    def start_values(self) -> dict[str, float]:
        """What the booth itself photographs with at the moment."""
        controls = self.config.section("camera").get("controls", {})
        return {"light": float(controls.get("exposure_time_us", 33000))
                * float(controls.get("analogue_gain", 2.0)),
                "lens": float(controls.get("lens_position", 0.556)),
                "sharpness": float(controls.get("sharpness", 1.0)),
                "contrast": float(controls.get("contrast", 1.0)),
                "noise": str(controls.get("noise_reduction", "fast"))}

    def _is_true(self, meta: dict, shot: Shot) -> bool:
        return (abs(meta.get("ExposureTime", 0) / shot.time_us - 1) < 0.05
                and abs(meta.get("AnalogueGain", 0) / shot.gain - 1) < 0.05
                and abs(meta.get("LensPosition", shot.lens) - shot.lens) < 0.045)

    def take(self, shot: Shot, timeout: float = 3.0) -> tuple[Any, dict]:
        """Set everything, wait until the camera really does it, take one frame."""
        camera = self.camera
        camera.picam2.set_controls({
            "AeEnable": False, "ExposureTime": int(round(shot.time_us)),
            "AnalogueGain": float(shot.gain), "AfMode": 0,
            "LensPosition": float(shot.lens), "Sharpness": float(shot.sharpness),
            "Contrast": float(shot.contrast),
            "NoiseReductionMode": NOISE_MODES[shot.noise]})
        filters = (shot.sharpness, shot.noise, shot.contrast)
        enough = SETTLE_FRAMES if filters == self.filters else FILTER_FRAMES
        self.filters = filters
        deadline = time.monotonic() + timeout
        good = 0
        while good <= enough and time.monotonic() < deadline:
            good = good + 1 if self._is_true(camera._metadata(), shot) else 0
        request = camera._job(lambda: camera.picam2.capture_request(wait=False), 5.0, "Bild")
        try:
            pixels = request.make_array("main")
            meta = dict(request.get_metadata())
        finally:
            request.release()
        meta["settled"] = good > enough
        return pixels, meta

    def autofocus(self, timeout: float = 12.0) -> float | None:
        """The position the camera's own autofocus settles on, or None.

        Asked frame by frame instead of through picamera2's autofocus_cycle:
        that one cannot be given up on, and every later picture would wait
        behind it.
        """
        camera = self.camera
        # From infinity every time, or the second search starts at its answer.
        camera.picam2.set_controls({"AfMode": 0, "LensPosition": 0.0})
        camera._let_controls_land()
        camera.picam2.set_controls({"AfMode": 1, "AfTrigger": 0})
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            meta = camera._metadata()
            state = int(meta.get("AfState", 0))        # 1 scanning, 2 focused, 3 failed
            if state in (2, 3):
                return round(float(meta.get("LensPosition", 0.0)), 3) if state == 2 else None
        return None

    def write(self, pixels, path: Path) -> None:
        self.camera._write_jpeg(pixels, path,
                                int(self.config.section("camera").get("jpeg_quality", 90)))

    def close(self) -> None:
        for step in (self.lamp.stop, self.camera.stop, self.gpio.stop):
            try:
                step()
            except Exception:  # noqa: BLE001 - nothing here may hold up the exit
                log.exception("Closing failed")


def add_exif(path: Path, distance: float, shot: Shot, text: str) -> None:
    """The settings inside the picture too, where a file manager shows them."""
    try:
        import piexif  # noqa: PLC0415 - comes with picamera2
    except ImportError:
        return
    piexif.insert(piexif.dump({
        "0th": {piexif.ImageIFD.ImageDescription: text.encode(),
                piexif.ImageIFD.Software: b"EventPics Photobooth camera test"},
        "Exif": {piexif.ExifIFD.ExposureTime: (int(round(shot.time_us)), 1000000),
                 piexif.ExifIFD.ISOSpeedRatings: int(round(shot.gain * 100)),
                 piexif.ExifIFD.FNumber: (18, 10),
                 piexif.ExifIFD.FocalLength: (474, 100),
                 piexif.ExifIFD.SubjectDistance: (int(round(distance * 100)), 100)},
    }), str(path))


class Aborted(Exception):
    """Somebody pressed the button while the series was running."""


class Series:
    """All pictures for one distance."""

    COLUMNS = ("file", "distance_m", "round", "lens_dpt", "time_us", "gain", "sharpness",
               "noise", "contrast", "ev", "light_duty", "paper_level", "edge_energy",
               "actual_lens_dpt", "actual_time_us", "actual_gain", "digital_gain", "lux",
               "settled", "taken_at")

    def __init__(self, rig, distance: float, centre: tuple[float, float],
                 say: Callable[[int, int, str], None], stop: threading.Event) -> None:
        self.rig = rig
        self.distance = distance
        self.centre = centre
        self.say = say
        self.stop = stop
        self.number = 0
        self.total = 190
        #: Light the sheet needs to come out as paper white, per lamp level.
        self.needed: dict[str, int] = {}
        self.rows: list[dict[str, Any]] = []
        self.failures: list[str] = []
        self.folder = self._folder()
        # Two waiting at most: one uncompressed picture is forty megabytes.
        self.waiting: queue.Queue = queue.Queue(maxsize=2)

    def _folder(self) -> Path:
        day = TARGET / datetime.now().strftime("%Y-%m-%d")
        folder, n = day / f"{self.distance:.2f}m", 1
        while folder.exists():
            n += 1
            folder = day / f"{self.distance:.2f}m-{n}"
        for name, _title in ROUNDS.values():
            (folder / name).mkdir(parents=True)
        return folder

    # -- one picture ---------------------------------------------------------------
    def _take(self, shot: Shot) -> dict[str, Any]:
        if self.stop.is_set():
            raise Aborted
        self.number += 1
        self.total = max(self.total, self.number)
        self.say(self.number, self.total, spoken(shot, self.rig.duty))
        pixels, meta = self.rig.take(shot)
        size = (pixels.shape[1], pixels.shape[0])
        name = (f"{ROUNDS[shot.round][0]}/"
                f"{file_name(self.distance, self.number, shot, self.rig.duty)}")
        row = {
            "file": name, "distance_m": self.distance, "round": shot.round,
            "lens_dpt": shot.lens, "time_us": round(shot.time_us), "gain": round(shot.gain, 3),
            "sharpness": shot.sharpness, "noise": shot.noise, "contrast": shot.contrast,
            "ev": shot.ev, "light_duty": self.rig.duty,
            "paper_level": round(paper_level(pixels, self._box(size, 0.7)), 1),
            "edge_energy": round(edge_energy(pixels, self._box(size, 1.3)), 2),
            "actual_lens_dpt": meta.get("LensPosition"),
            "actual_time_us": meta.get("ExposureTime"), "actual_gain": meta.get("AnalogueGain"),
            "digital_gain": meta.get("DigitalGain"), "lux": meta.get("Lux"),
            "settled": int(bool(meta.get("settled", True))),
            "taken_at": datetime.now().isoformat(timespec="milliseconds"),
        }
        self.rows.append(row)
        self.waiting.put((pixels, name, shot))
        return row

    def _box(self, size: tuple[int, int], share: float) -> tuple[int, int, int, int]:
        return sheet_box(size, self.centre, self.distance, share)

    def _writer(self) -> None:
        while True:
            job = self.waiting.get()
            if job is None:
                return
            pixels, name, shot = job
            try:
                self.rig.write(pixels, self.folder / name)
                add_exif(self.folder / name, self.distance, shot, Path(name).stem)
            except Exception as exc:  # noqa: BLE001 - one lost picture is not the series
                log.exception("Writing %s failed", name)
                self.failures.append(f"{name}: {exc}")

    # -- the series ----------------------------------------------------------------
    def _meter(self, light: float, lens: float) -> float:
        """How much light makes the paper come out equally white every time."""
        def linear(level: float) -> float:
            return (max(level, 4.0) / 255.0) ** 2.2

        for _ in range(8):
            if self.stop.is_set():
                raise Aborted
            time_us, gain = split(light)
            pixels, _meta = self.rig.take(Shot("meter", lens, time_us, gain))
            level = paper_level(pixels, self._box((pixels.shape[1], pixels.shape[0]), 0.7))
            log.info("Metering: light %.0f gives paper %.0f", light, level)
            if abs(level - PAPER) <= 3:
                break
            # A white that is already clipped says only "too much", not how much.
            light *= 0.25 if level >= 250 else min(8.0, linear(PAPER) / linear(level))
            light = max(200.0, min(LONGEST_US * GAIN_RANGE[1], light))
        return light

    def run(self) -> dict[str, Any]:
        free = shutil.disk_usage(self.folder).free
        if free < NEEDED_BYTES:
            raise RuntimeError(f"Auf der Karte sind nur noch {free / 1e9:.1f} GB frei")
        writer = threading.Thread(target=self._writer, name="camera-test-writer")
        writer.start()
        normal = self.rig.duty
        try:
            best = self._run()
        finally:
            self.rig.set_lamp(normal)
            self.waiting.put(None)
            writer.join()
            self._write_table()
        summary = {"distance_m": self.distance, "best_lens_dpt": best,
                   "sheet_centre": [round(v, 4) for v in self.centre],
                   "pictures": len(self.rows), "failures": self.failures,
                   "light_needed": self.needed, "booth_values": self.rig.start_values()}
        (self.folder / "series.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.sync()
        summary["folder"] = str(self.folder)
        return summary

    def _run(self) -> float:
        start = self.rig.start_values()
        plain = {key: start[key] for key in ("sharpness", "noise", "contrast")}
        self.say(0, self.total, "Helligkeit wird gemessen")
        self.rig.remind_lamp()
        light = self._meter(start["light"], start["lens"])
        time_us, gain = split(light)
        exposures = [(t, ev) for ev in STOPS for t in TIMES_US if reachable(light * 2 ** ev / t)]
        grains = self._grains(light)
        lamps = LAMP if self.rig.lamp_dims() else ()
        self.total = (2 * len(FOCUS) + 2 * FINE_STEPS + 1 + AUTOFOCUS_RUNS + len(exposures)
                      + len(grains) * len(NOISE) * len(SHARPEN) + len(CONTRAST)
                      + 3 * len(lamps) + REPEATS)

        best = self._focus_round(time_us, gain, plain)
        self._autofocus_round(time_us, gain, plain)
        for t, ev in exposures:
            self._take(Shot("exposure", best, t, light * 2 ** ev / t, ev=ev, **plain))
        for t, g in grains:
            for noise in NOISE:
                for sharpness in SHARPEN:
                    self._take(Shot("filters", best, t, g, sharpness=sharpness, noise=noise,
                                    contrast=plain["contrast"]))
        for contrast in CONTRAST:
            self._take(Shot("contrast", best, time_us, gain, sharpness=plain["sharpness"],
                            noise=plain["noise"], contrast=contrast))
        for _ in range(REPEATS):
            self._take(Shot("repeat", best, time_us, gain, **plain))
        self._write_table()
        for duty in lamps:
            light = self._light_round(duty, light, best, plain)
        return best

    def _focus_round(self, time_us: float, gain: float, plain: dict) -> float:
        """Out and back over the whole range, then finely around the sharpest."""
        def sharpness_at(lens: float) -> float:
            return self._take(Shot("focus", lens, time_us, gain, **plain))["edge_energy"]

        out = [(lens, sharpness_at(lens)) for lens in FOCUS]
        while max(out, key=lambda point: point[1])[0] == out[-1][0] < FOCUS_END:
            self.total += 1
            further = round(out[-1][0] + FOCUS_STEP, 2)
            out.append((further, sharpness_at(further)))
        # The motor has a little play. Whether it matters shows on the way back;
        # the position to work with comes from one direction only.
        for lens in reversed(FOCUS):
            sharpness_at(lens)
        middle = round(peak(out) / FINE_STEP) * FINE_STEP
        for i in range(-FINE_STEPS, FINE_STEPS + 1):
            lens = round(max(0.0, middle + i * FINE_STEP), 3)
            out.append((lens, sharpness_at(lens)))
        best = peak(out)
        log.info("Sharpest at %.3f dpt for %.2f m", best, self.distance)
        self._write_table()
        return best

    def _autofocus_round(self, time_us: float, gain: float, plain: dict) -> None:
        """Several times, because once can be luck."""
        for _ in range(AUTOFOCUS_RUNS):
            if self.stop.is_set():
                raise Aborted
            self.say(self.number, self.total, "Autofokus sucht")
            found = self.rig.autofocus()
            if found is None:
                self.total -= 1
                log.warning("Autofocus did not settle")
            else:
                self._take(Shot("autofocus", found, time_us, gain, **plain))

    def _light_round(self, duty: float, light: float, best: float, plain: dict) -> float:
        """The same sheet, equally bright, with more or less help from the lamp."""
        self.say(self.number, self.total, f"Leuchte auf {round(duty * 100)} %")
        self.rig.set_lamp(duty)
        light = self._meter(light, best)
        self.needed[f"{round(duty * 100)}"] = round(light)
        times = [t for t in LAMP_TIMES_US if reachable(light / t)]
        self.total += len(times) - 3
        for t in times:
            self._take(Shot("light", best, t, light / t, **plain))
        return light

    @staticmethod
    def _grains(light: float) -> list[tuple[float, float]]:
        """Clean, middling and grainy, as far as this much light allows."""
        found: list[tuple[float, float]] = []
        for gain in FILTER_GAINS:
            time_us = min(LONGEST_US, light / gain)
            real = light / time_us
            if reachable(real) and all(abs(real - other) > 0.5 for _t, other in found):
                found.append((time_us, real))
        return found

    def _write_table(self) -> None:
        with (self.folder / "series.csv").open("w", newline="", encoding="utf-8") as fh:
            table = csv.DictWriter(fh, self.COLUMNS)
            table.writeheader()
            table.writerows(self.rows)


# -- the screen ----------------------------------------------------------------------

LIVE = (40, 120, 1296, 864)
RIGHT_X, RIGHT_W = 1376, 504

STYLE = "* { font-family: " + theme.CSS_FAMILY + """; }
QLabel { color: #F2F4F7; background: transparent; }
QLabel#title { font-size: 40px; font-weight: 600; }
QLabel#head { font-size: 26px; font-weight: 600; }
QLabel#hint { font-size: 21px; color: #C9CDD4; }
QLabel#status { font-size: 25px; }
QPushButton { font-size: 27px; border-radius: 10px; }
QPushButton#pick { background: #23262B; color: #E6E8EC; border: 2px solid #3A3F47; }
QPushButton#done { background: #16281D; color: #86EFAC; border: 2px solid #2F6B45; }
QPushButton#picked { background: #FFFFFF; color: #111827; border: 2px solid #FFFFFF;
                     font-weight: 600; }
QPushButton#go { background: #FFFFFF; color: #111827; border: 0; font-size: 32px;
                 font-weight: 600; }
QPushButton#go:pressed { background: #D1D5DB; }
QPushButton#go:disabled { background: #2B2F35; color: #8A9099; }
"""


def german(value: float) -> str:
    text = f"{value:.2f}".rstrip("0")
    return (text + "0" if text.endswith(".") else text).replace(".", ",")


class SheetFrame(QWidget):
    """Lies over the live image and shows where the sheet has to be."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.centre = (0.5, 0.5)
        self.distance = DISTANCES_M[0]
        self.locked = False

    def show_distance(self, distance: float) -> None:
        self.distance = distance
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.locked:
            return
        at = event.position()
        self.centre = (max(0.06, min(0.94, at.x() / self.width())),
                       max(0.06, min(0.94, at.y() / self.height())))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        x0, y0, x1, y1 = sheet_box((self.width(), self.height()), self.centre, self.distance)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        frame = QRectF(x0, y0, x1 - x0, y1 - y0)
        for colour, thick in ((QColor(0, 0, 0, 170), 7), (QColor("#4ADE80"), 3)):
            p.setPen(QPen(colour, thick))
            p.drawRect(frame)
        p.end()


class Bar(QWidget):
    """How far the series is."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.share = 0.0

    def set_share(self, share: float) -> None:
        self.share = max(0.0, min(1.0, share))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        half = self.height() / 2
        p.setBrush(QColor("#23262B"))
        p.drawRoundedRect(QRectF(self.rect()), half, half)
        if self.share > 0:
            p.setBrush(QColor("#4ADE80"))
            p.drawRoundedRect(QRectF(0, 0, max(self.height(), self.width() * self.share),
                                     self.height()), half, half)
        p.end()


class CloseCross(QPushButton):
    """The X at the top right, as on every full screen of the booth."""

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#30343A" if self.isDown() else "#23262B"))
        p.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        p.setPen(QPen(QColor("#E6E8EC"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        a, b = self.width() * 0.34, self.width() * 0.66
        p.drawLine(int(a), int(a), int(b), int(b))
        p.drawLine(int(b), int(a), int(a), int(b))
        p.end()


class TestWindow(QWidget):
    progressed = Signal(int, int, str)
    ended = Signal(dict)

    #: A lamp on Bluetooth needs about twenty seconds. One that has not come by
    #: then is switched off, and the test runs in the light there is.
    LAMP_PATIENCE_S = 45

    def __init__(self) -> None:
        super().__init__()
        self.setStyleSheet(STYLE)
        self.resize(theme.STAGE_W, theme.STAGE_H)
        self.rig = None
        self.live: QWidget | None = None
        self.worker: threading.Thread | None = None
        self.stop = threading.Event()
        self.closing = False
        self.done = done_today()
        self.distance = next((d for d in DISTANCES_M if d not in self.done), DISTANCES_M[0])
        self.opened = time.monotonic()
        self.left = 0
        self.count = QTimer(self)
        self.count.timeout.connect(self._count)

        self.stage = QWidget(self)
        self.stage.setFixedSize(theme.STAGE_W, theme.STAGE_H)
        self._label("title", "Kameratest", 40, 38, 900, 56)
        self.cross = CloseCross(self.stage)
        self.cross.setGeometry(theme.STAGE_W - 40 - 64, 34, 64, 64)
        self.cross.clicked.connect(lambda _=False: self.leave())

        self._label("head", "1. Abstand von der Linse zur Wand", RIGHT_X, 120, RIGHT_W, 36)
        self.picks: dict[float, QPushButton] = {}
        for i, distance in enumerate(DISTANCES_M):
            btn = self._button(f"{german(distance)} m", "pick",
                               lambda d=distance: self.pick(d))
            btn.setGeometry(RIGHT_X + (i % 2) * 258, 172 + (i // 2) * 88, 246, 76)
            self.picks[distance] = btn
        self._label("head", "2. Zettel in den grünen Rahmen", RIGHT_X, 548, RIGHT_W, 36)
        self._label("hint", "Der Rahmen ist so groß, wie der Zettel bei diesem Abstand sein "
                            "muss. Hängt der Zettel woanders im Bild, dann tippe im Bild "
                            "auf ihn: Der Rahmen springt dorthin.",
                    RIGHT_X, 592, RIGHT_W, 120)
        self._label("head", "3. Starten und nicht mehr berühren", RIGHT_X, 736, RIGHT_W, 36)
        self._label("hint", "Die Box macht rund 190 Bilder von selbst und dimmt dabei auch die "
                            "Leuchte.", RIGHT_X, 780, RIGHT_W, 64)
        self.go = self._button("Kamera startet …", "go", self.toggle)
        self.go.setGeometry(RIGHT_X, 868, RIGHT_W, 116)
        self.go.setEnabled(False)

        self.status = self._label("status", "Kamera und Leuchte werden gestartet …",
                                  40, 996, 1840, 38)
        self.bar = Bar(self.stage)
        self.bar.setGeometry(40, 1044, 1840, 14)

        self.frame = SheetFrame(self.stage)
        self.frame.setGeometry(*LIVE)
        self.pick(self.distance)

        self.progressed.connect(self._progress)
        self.ended.connect(self._ended)
        self.tick = QTimer(self)
        self.tick.timeout.connect(self._tick)
        self.tick.start(500)

    def _label(self, name: str, text: str, x: int, y: int, w: int, h: int) -> QLabel:
        lab = QLabel(text, self.stage)
        lab.setObjectName(name)
        lab.setWordWrap(name == "hint")
        lab.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        lab.setGeometry(x, y, w, h)
        return lab

    def _button(self, text: str, name: str, on_click: Callable[[], None]) -> QPushButton:
        btn = QPushButton(text, self.stage)
        btn.setObjectName(name)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.clicked.connect(lambda _=False: on_click())
        return btn

    # -- getting ready -------------------------------------------------------------
    def attach(self, rig) -> None:
        self.rig = rig
        self.live = rig.live_image(self.stage, LIVE[2], LIVE[3])
        self.live.setGeometry(*LIVE)
        self.live.show()
        self.frame.raise_()
        self._tick()
        self.status.setText("Häng den Zettel in Höhe der Kamera an die Wand und stell die Box "
                            "davor.")

    def busy(self) -> bool:
        return self.worker is not None or self.count.isActive()

    def _tick(self) -> None:
        """The start button says what it is waiting for."""
        if self.rig is None or self.busy():
            return
        waited = time.monotonic() - self.opened
        ready = self.rig.lamp_ready() or waited > self.LAMP_PATIENCE_S
        self.go.setEnabled(ready)
        self.go.setText("Start" if ready else "Leuchte wird verbunden …")

    def pick(self, distance: float) -> None:
        if self.busy():
            return
        self.distance = distance
        self.frame.show_distance(distance)
        self._paint_picks()

    def _paint_picks(self) -> None:
        for distance, btn in self.picks.items():
            name = ("picked" if distance == self.distance
                    else "done" if distance in self.done else "pick")
            text = f"{german(distance)} m" + (" fertig" if distance in self.done else "")
            btn.setText(text)
            btn.setObjectName(name)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    # -- a series ------------------------------------------------------------------
    def toggle(self) -> None:
        if self.count.isActive():
            self.count.stop()
            self.frame.locked = False
            self.status.setText("Abgebrochen.")
            self._tick()
            return
        if self.worker is not None:
            self.stop.set()
            self.go.setEnabled(False)
            self.go.setText("Wird abgebrochen …")
            return
        self.stop.clear()
        self.frame.locked = True
        self.bar.set_share(0)
        self.left = COUNTDOWN_S
        self.go.setText("Abbrechen")
        self._count_text()
        self.count.start(1000)

    def _count_text(self) -> None:
        self.status.setText(f"Bitte nicht mehr berühren. Es geht los in {self.left} …")

    def _count(self) -> None:
        self.left -= 1
        if self.left > 0:
            self._count_text()
            return
        self.count.stop()
        distance, centre = self.distance, self.frame.centre

        def work() -> None:
            try:
                result = Series(self.rig, distance, centre, self.progressed.emit,
                                self.stop).run()
            except Aborted:
                result = {"aborted": True}
            except Exception as exc:  # noqa: BLE001 - say it on the screen
                log.exception("The series failed")
                result = {"error": str(exc) or exc.__class__.__name__}
            result["distance_m"] = distance
            self.ended.emit(result)

        self.worker = threading.Thread(target=work, name="camera-test", daemon=True)
        self.worker.start()

    def _progress(self, number: int, total: int, text: str) -> None:
        self.bar.set_share(number / max(1, total))
        self.status.setText(f"Bild {number} von {total}, {text}"
                            if number else f"{german(self.distance)} m: {text} …")

    def _ended(self, result: dict) -> None:
        self.worker = None
        self.frame.locked = False
        if self.closing:
            QApplication.quit()
            return
        if result.get("error"):
            self.status.setText(f"Das ging schief: {result['error']}")
        elif result.get("aborted"):
            self.status.setText("Abgebrochen. Mit Start beginnt der Abstand von vorn.")
        else:
            self.bar.set_share(1)
            self._finished(result)
        self._tick()

    def _finished(self, result: dict) -> None:
        distance = result["distance_m"]
        self.done.add(distance)
        text = f"{german(distance)} m ist fertig, {result['pictures']} Bilder."
        if result["failures"]:
            text += f" {len(result['failures'])} ließen sich nicht speichern."
        open_ones = [d for d in DISTANCES_M if d not in self.done]
        if open_ones:
            later = [d for d in open_ones if d > distance]
            self.distance = (later or open_ones)[0]
            self.frame.show_distance(self.distance)
            text += f" Stell die Box jetzt auf {german(self.distance)} m."
        else:
            text += " Alle Abstände sind geschafft. Das X bringt die Fotobox zurück."
        self._paint_picks()
        self.status.setText(text)

    def leave(self) -> None:
        self.count.stop()
        if self.worker is not None:
            self.closing = True
            self.stop.set()
            self.status.setText("Wird beendet …")
            return
        QApplication.quit()

    # -- windows -------------------------------------------------------------------
    def resizeEvent(self, _event) -> None:  # noqa: N802
        self.stage.move((self.width() - theme.STAGE_W) // 2,
                        (self.height() - theme.STAGE_H) // 2)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0B0C0E"))
        p.end()


def main() -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    from booth.hardware.config import Config  # noqa: PLC0415
    from booth.ui.app import _stage_factor, heartbeat  # noqa: PLC0415

    app = QApplication(sys.argv[:1])
    theme.load_fonts()
    if "QT_SCALE_FACTOR" not in os.environ:
        factor = _stage_factor(app)
        if abs(factor - 1.0) > 0.005:
            # Qt takes the factor only before it starts, so start once more.
            os.environ["QT_SCALE_FACTOR"] = f"{factor:.4f}"
            os.execv(sys.executable, [sys.executable, *sys.argv])
    app.setOverrideCursor(Qt.CursorShape.BlankCursor)
    heartbeat()
    window = TestWindow()
    window.showFullScreen()
    app.processEvents()

    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    # Python sees a signal only while it is running itself, and the watchdog
    # restarts whatever does not renew its sign of life.
    awake = QTimer()
    awake.timeout.connect(lambda: None)
    awake.start(250)
    alive = QTimer()
    alive.timeout.connect(heartbeat)
    alive.start(5000)

    try:
        rig = Rig(Config())
    except Exception as exc:  # noqa: BLE001 - say it on the screen, then leave
        log.exception("The camera did not start")
        window.status.setText(f"Die Kamera ließ sich nicht starten: {exc}")
        QTimer.singleShot(15000, app.quit)
        app.exec()
        return 1
    window.attach(rig)
    app.exec()
    window.stop.set()
    if window.worker is not None:
        window.worker.join(timeout=10)
    rig.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
