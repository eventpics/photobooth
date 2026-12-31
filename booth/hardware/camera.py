"""Camera interface: live preview plus full resolution stills.

On a Raspberry Pi this drives picamera2/libcamera; the live picture goes straight
from the camera to the graphics chip through the preview widget of the UI. Everywhere
else a mock camera renders a synthetic test pattern so the UI stays testable.

The manual controls exposed here are the ones that actually matter for a
photo booth: fixed exposure, fixed gain and fixed white balance, so every
photo of an evening looks the same. Auto modes are available for comparison
but should not be used in production.
"""

from __future__ import annotations

import io
import logging
import os
import re
import threading
import time
from concurrent.futures import CancelledError
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..language import mark, tr

log = logging.getLogger(__name__)

class FrameBuffer:
    """The newest frame of the mock camera, for the preview on a computer."""

    def __init__(self) -> None:
        self.frame: bytes | None = None
        self.frame_count = 0
        self.lock = threading.Lock()

    def write(self, buf: bytes) -> int:
        with self.lock:
            self.frame = bytes(buf)
            self.frame_count += 1
        return len(buf)


class CameraBase:
    """Common interface shared by the real and the mock camera."""

    backend = "base"
    has_autofocus = False
    #: How many frames have come in so far, None where nobody counts them.
    frames: int | None = None

    def __init__(self, config, capture_dir: Path) -> None:
        self.config = config
        self.capture_dir = capture_dir
        self.capture_dir.mkdir(parents=True, exist_ok=True)
        self.buffer = FrameBuffer()
        #: One after the other for a frame. Not for the interface thread:
        #: whoever holds this waits for a frame, and frames only come in while
        #: that thread is free to take them.
        self.lock = threading.RLock()
        self.running = False
        self.last_error: str | None = None
        self.last_capture: dict[str, Any] | None = None
        #: Told how light, how yellow and how sharp each photograph is.
        self.on_look: Callable[[dict[str, Any]], None] = lambda look: None

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError

    def revive(self) -> None:
        """Start a sensor again from which no more frames come. Interface thread only."""

    # -- controls ----------------------------------------------------------
    def apply_controls(self, controls: dict[str, Any]) -> None:
        raise NotImplementedError

    def capture_still(self) -> dict[str, Any]:
        raise NotImplementedError

    def wait_for_writes(self, timeout: float = 30.0) -> None:
        """Warten, bis alle Aufnahmen wirklich auf der Karte stehen."""

    def measure_white_balance(self, timeout: float = 14.0) -> dict[str, Any]:
        raise NotImplementedError

    def measure_exposure(self, timeout: float = 14.0) -> dict[str, Any]:
        raise NotImplementedError

    def shifted(self, exposure: float, gain: float, stops: float) -> tuple[int, float]:
        """The same exposure, so many stops lighter, split up anew.

        What the automatic exposure calls correct is an average, and an
        average is not a taste: measured against a bright wall it aims higher
        than most people want their guests to look. One step here is one
        stop, so minus one gives half the light.
        """
        licht = max(1.0, exposure * max(0.01, gain) * 2.0 ** stops)
        zeit, neue_gain = split_light(licht, self._exposure_limit())
        return int(round(zeit)), round(neue_gain, 2)

    def _exposure_limit(self) -> float | None:
        """The longest exposure in microseconds, or None when nothing says so."""
        return None

    def preview_array(self):
        """One frame of the live image, as pixels. No file, no mode switch."""
        raise NotImplementedError

    def look(self) -> dict[str, Any] | None:
        """How light, how yellow and how sharp the picture is now, see look.py."""
        return None

    def begin_close_up(self) -> None:
        """Let the camera see something held right in front of it.

        The booth is focused on the spot where the guests stand, two or three
        metres away, with an exposure measured for exactly that. A phone held
        up to the lens is then a bright blur, which is why reading a code off
        one did not work. For as long as this is on, the camera focuses and
        exposes by itself; end_close_up puts the measured values back.
        """

    def end_close_up(self) -> None:
        """Back to the values the booth was calibrated to."""

    def set_capture_size(self, width: int, height: int) -> None:
        """Remember the resolution of the photographs.

        The camera streams at this size the whole time it is running, so a
        change only reaches the sensor the next time the box starts.
        """
        self.config.section("camera")["capture_size"] = [int(width), int(height)]

    def status(self) -> dict[str, Any]:
        cam = self.config.section("camera")
        return {
            "backend": self.backend,
            "running": self.running,
            "frames": self.buffer.frame_count,
            "preview_size": cam.get("preview_size"),
            "capture_size": cam.get("capture_size"),
            "last_error": self.last_error,
            "last_capture": self.last_capture,
            "sensor": cam.get("sensor", "unbekannt"),
            "has_autofocus": self.has_autofocus,
        }

    def _capture_path(self, suffix: str = ".jpg") -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
        return self.capture_dir / f"capture-{stamp}{suffix}"


_MIN_SETTLE_S = 2.0


def _close(a: tuple[float, float], b: tuple[float, float], tolerance: float = 0.02) -> bool:
    return all(abs(x - y) < tolerance * max(x, 1.0) for x, y in zip(a, b))


#: How bright the box aims for when it measures itself, in stops. Automatic
#: exposure aims at an average grey, and that average is brighter than a print
#: wants to be: faces wash out and the sheet loses its depth. Half a stop under
#: it is the house taste. The host moves it under "Bildhelligkeit".
EXPOSURE_BIAS_EV = -0.25

#: The longest frame a booth should choose on its own, in microseconds: a
#: hundredth of a second. It used to be a thirtieth, and there a head that
#: turns slowly, ten centimetres in a second, already smears across six pixels
#: at two metres. Now it is less than two.
#:
#: And not a hundred-and-twenty-fifth: lamps on the mains flicker a hundred
#: times a second, and this sensor exposes line by line. A frame as long as one
#: flicker gives every line the same light, a shorter one shows it as stripes.
#: Where the mains run at sixty hertz, 8333 does the same.
SHARP_US = 10000

#: What the chip may do about grain. The numbers are libcamera's own
#: (draft.NoiseReductionModeEnum) and are written out so this module does
#: not have to import libcamera just to name them.
_NOISE_MODES = {"off": 0, "fast": 1, "high": 2, "minimal": 3, "zsl": 4}

#: As far as the gain is allowed to go instead. Grain, not blur: a grainy
#: picture is still a picture of the evening, a smeared one is not. Measured
#: with a printed sheet, a gain of four costs a good tenth of the detail and
#: eight a fifth. Sixteen is what the sensor offers, and there it is a quarter.
GAIN_MAX = 8.0

#: The least the sensor of the Camera Module 3 can do. Asked for one it takes
#: this and says nothing, and the picture comes out an eighth too bright.
GAIN_MIN = 1.123

#: Where the lens stands when nobody has measured it. The unit is called
#: dioptres, one over the distance in metres, but the scale is the same for
#: every module and fits none of them exactly: on the first booth two metres
#: were at 1.1 and not at 0.5. One is what libcamera falls back to as well.
#: Nothing but a measurement makes it right, see focus.py.
LENS_DEFAULT = 1.0

#: Frames to let pass once the lens reports its new position. It reports where
#: it is going, not where it is.
LENS_FRAMES = 2


def exposure_bias(controls: dict) -> float:
    """The host's brightness offset, or the house default when none is stored."""
    value = controls.get("exposure_bias_ev")
    if value is None or value == "":
        return EXPOSURE_BIAS_EV
    try:
        return float(value)
    except (TypeError, ValueError):
        return EXPOSURE_BIAS_EV


#: How long a value has to stay put before it counts as found. Two consecutive
#: frames are not enough: while auto exposure or auto white balance walks slowly
#: towards its answer - and in a dim room it walks very slowly - two neighbouring
#: frames always look alike, so the old test declared victory halfway there and
#: stored whatever the algorithm happened to be passing through.
_HOLD_S = 1.5


def _await_stable(read, tolerance: float, timeout: float,
                  hold_s: float = _HOLD_S) -> tuple[Any, bool, int]:
    """Poll `read` until its value stops moving for `hold_s`.

    Returns (value, settled, samples). A False `settled` means the deadline
    passed while the value was still travelling. Such a reading must not be
    kept: it is a snapshot of an algorithm mid-flight, not a measurement.
    """
    started = time.monotonic()
    deadline = started + timeout
    value = first = anchor = None
    stable_since = started
    samples = 0
    moved = False

    while time.monotonic() < deadline:
        current = read()
        samples += 1
        if current is None:
            time.sleep(0.15)
            continue
        value = current
        if first is None:
            first = current
        elif not _close(current, first, tolerance):
            moved = True
        now = time.monotonic()
        if anchor is None or not _close(current, anchor, tolerance):
            anchor = current            # weggewandert: die Haltezeit beginnt neu
            stable_since = now
        elif now - stable_since >= hold_s and (moved or now - started >= _MIN_SETTLE_S):
            return current, True, samples
        time.sleep(0.15)
    return value, False, samples


def split_light(light: float, limit: float | None) -> tuple[float, float]:
    """Divide the wanted amount of light between frame length and gain.

    Light is the product of the two: twice as long or twice the gain is twice
    the light, and the camera does not care which. A booth does. A long frame
    smears every face that moves and nothing afterwards brings it back; gain
    costs grain, which is ugly and still a picture of the evening. So the
    frame is held at SHARP_US for as long as the gain can carry the rest, and
    only a room too dark even for that gets a longer one.

    This used to go the other way round, spending on the frame first because
    that is the quieter lever. On a Christmas afternoon in a dim room the
    measurement then landed at an eighth of a second with the gain still at
    1.26, and the only reason the test picture looked sharp was that the man
    in it was sitting still.
    """
    obergrenze = min(SHARP_US, limit) if limit else SHARP_US
    zeit = min(obergrenze, light)
    gain = light / zeit if zeit else 1.0
    if gain > GAIN_MAX:
        # Darker than the gain alone can carry. Now the frame does grow, and
        # whoever reads the numbers afterwards can see why.
        gain = GAIN_MAX
        zeit = light / GAIN_MAX
        if limit:
            zeit = min(zeit, limit)
    elif gain < GAIN_MIN:
        # Bright enough that the sensor's own floor is already too much.
        gain = GAIN_MIN
        zeit = light / GAIN_MIN
    return max(1.0, zeit), gain


def build_libcamera_controls(settings: dict[str, Any], include_af: bool = False) -> dict[str, Any]:
    """Map our flat settings dict onto libcamera control names.

    include_af is only set for sensors that actually have a focus motor. The
    Camera Module 3 has one, the HQ Camera does not, and sending AfMode to a
    fixed focus sensor raises.
    """
    controls: dict[str, Any] = {}

    if settings.get("ae_enable"):
        controls["AeEnable"] = True
    else:
        controls["AeEnable"] = False
        controls["ExposureTime"] = int(settings.get("exposure_time_us", 8000))
        controls["AnalogueGain"] = float(settings.get("analogue_gain", 1.0))

    if settings.get("awb_enable"):
        controls["AwbEnable"] = True
    else:
        controls["AwbEnable"] = False
        controls["ColourGains"] = (
            float(settings.get("colour_gain_red", 1.8)),
            float(settings.get("colour_gain_blue", 1.6)),
        )

    for key, name in (
        ("brightness", "Brightness"),
        ("contrast", "Contrast"),
        ("saturation", "Saturation"),
        ("sharpness", "Sharpness"),
    ):
        if key in settings:
            controls[name] = float(settings[key])

    # How hard the chip smooths away grain. Left alone it runs on
    # "HighQuality", which is right for a phone snapshot in daylight and
    # wrong here: a booth works at gain 6 or 7, and at that gain the
    # smoothing takes the skin texture, the eyelashes and the hair with the
    # grain. Faces came back from a party looking like wax. "Fast" keeps the
    # detail and leaves a little grain, which a 10 by 15 print swallows.
    mode = str(settings.get("noise_reduction", "fast")).lower()
    if mode in _NOISE_MODES:
        controls["NoiseReductionMode"] = _NOISE_MODES[mode]

    if include_af:
        af_mode = int(settings.get("af_mode", 0))
        controls["AfMode"] = af_mode
        if af_mode == 0:
            # Manual focus is what a booth wants: guests always stand at the
            # same distance, and an autofocus between two pictures may hunt.
            controls["LensPosition"] = float(settings.get("lens_position", LENS_DEFAULT))

    return controls


def _lores_size(voll: tuple[int, int], wunsch: tuple[int, int]) -> tuple[int, int]:
    """A preview stream with the same shape as the photograph.

    picamera2 wants the small stream no larger than the big one, and a shape
    that differs would show guests something other than what is taken.
    """
    breit = min(int(wunsch[0]), int(voll[0]))
    breit = max(640, breit - breit % 32)
    hoch = int(round(breit * voll[1] / voll[0]))
    return breit, hoch - hoch % 2


class CameraStalled(RuntimeError):
    """The sensor stopped delivering frames. The text is for the guests."""

    TEXT = mark("Die Kamera setzt gerade aus. Versucht es gleich noch einmal.")


#: Longest wait for the next frame. The sensor delivers a dozen a second. When
#: it stops, the window notices after five or six seconds and starts it again,
#: and whoever is waiting gets the frame after all. This is for when that did
#: not help.
FRAME_TIMEOUT_S = 10.0

#: How long libcamera itself waits for a frame before it gives the sensor up,
#: in milliseconds. Its own answer is one second, and that is too short here:
#: with the memory full, the thread that fetches the frames was once held up for
#: longer than that, and a sensor that was given up stays dark.
PIPELINE_PATIENCE_MS = 4000


def _teach_patience() -> None:
    """Hand libcamera its own settings with the longer wait written in.

    It reads them from the file this variable names, once, when the camera is
    opened. picamera2 fills it in when it is imported.
    """
    name = "LIBCAMERA_RPI_CONFIG_FILE"
    try:
        text = Path(os.environ[name]).read_text(encoding="utf-8")
        text, found = re.subn(r'(?:#\s*)?"camera_timeout_value_ms"\s*:\s*\d+',
                              f'"camera_timeout_value_ms": {PIPELINE_PATIENCE_MS}', text)
        if not found:
            raise ValueError("no such setting")
        own = Path("/dev/shm/photobooth-camera.yaml")
        own.write_text(text, encoding="utf-8")
        os.environ[name] = str(own)
    except (KeyError, OSError, ValueError) as exc:
        log.info("libcamera keeps its own timeout: %r", exc)


class PiCamera(CameraBase):
    """picamera2 backed implementation."""

    backend = "picamera2"

    def __init__(self, config, capture_dir: Path) -> None:
        super().__init__(config, capture_dir)
        self.picam2 = None
        self._video_config = None
        self._crop: tuple[int, int, int, int] | None = None
        self._writes: list[threading.Thread] = []
        self._write_errors: list[str] = []

    def start(self) -> None:
        """Start the camera once the preview widget is attached to it.

        picamera2 then delivers frames to that widget. Start the camera first
        and picamera2 creates its own empty preview instead, and the widget in
        the interface never gets a frame.
        """
        with self.lock:
            if self.picam2 is None:
                raise RuntimeError(tr("Kamera ist nicht vorbereitet"))
            self.picam2.start()
            self.running = True
        self.apply_controls(self.config.section("camera").get("controls", {}))
        log.info("picamera2 started")

    def prepare(self) -> None:
        """Open and configure the camera, but start nothing yet."""
        from libcamera import Transform  # noqa: PLC0415 - Pi only import
        from picamera2 import Picamera2  # noqa: PLC0415

        _teach_patience()
        cam = self.config.section("camera")
        transform = Transform(
            hflip=bool(cam.get("hflip", False)),
            vflip=bool(cam.get("vflip", False)),
        )

        with self.lock:
            self.picam2 = Picamera2()
            # The paper is 3:2, the sensor is 16:9 and has no 3:2 mode - every
            # mode of the IMX708 is 4608x2592 or a binned version of it. So the
            # shape has to come from using less of the sensor, and it has to
            # happen here rather than later: cropping at print time would show
            # guests a wider picture than they get, and cut people off at the
            # edges without warning. ScalerCrop applies to preview and still
            # alike, so the screen shows exactly what the printer receives.
            crop = self._crop = self._frame_crop(float(cam.get("frame_aspect", 1.5)))
            # The sensor mode matters here, not just the output size: the small
            # IMX708 modes read only the centre of the sensor (1536x864 uses a
            # 3072x1728 crop), so a preview left to pick its own mode shows a
            # tighter field of view than the still - guests frame themselves
            # against a picture that is not the one being taken. Pinning the raw
            # size to a full-sensor mode makes preview and capture agree.
            # One configuration, two streams: the big one is the photograph,
            # the small one is what the screen shows. Nothing is ever
            # switched, and that is the whole point of it.
            #
            # The box used to change the sensor mode for every picture. That
            # switch runs on the interface's thread, because that is where the
            # camera delivers its frames: measured in the stress test it held
            # the interface for 0.4 s usually and 8.3 s at worst, and at the
            # first party it froze the box four times. Taking the photograph
            # out of the running stream instead costs frames per second - the
            # sensor reads its full mode and the ISP carries ten megapixels
            # through every one of them - and keeps every pixel.
            voll = tuple(cam.get("capture_size", [3888, 2592]))
            klein = _lores_size(voll, tuple(cam.get("preview_size", [1296, 864])))
            # No raw stream: picamera2 would allocate one at full sensor size,
            # and two of those are thirty megabytes of contiguous memory that
            # nothing here reads. The sensor mode still comes out of the size
            # of the main stream.
            self._video_config = self.picam2.create_video_configuration(
                main={"size": voll}, lores={"size": klein}, display="lores",
                raw=None, queue=False,
                buffer_count=int(cam.get("full_buffers", 2)),
                controls={"FrameRate": float(cam.get("full_fps", 12)),
                          "ScalerCrop": crop},
                transform=transform)
            log.info("Kamera läuft dauerhaft auf %s, Vorschau %s", voll, klein)
            self.picam2.configure(self._video_config)

    def _frame_crop(self, aspect: float) -> tuple[int, int, int, int]:
        """The part of the sensor that has the shape of the paper.

        Returned in full sensor coordinates, centred. Going from 16:9 to 3:2
        costs about a sixth of the width - that width was never printed anyway,
        it was only shown.
        """
        array = self.picam2.camera_properties.get("PixelArraySize") or (4608, 2592)
        width, height = int(array[0]), int(array[1])
        if width / height > aspect:
            keep_w, keep_h = int(round(height * aspect)), height
        else:
            keep_w, keep_h = width, int(round(width / aspect))
        crop = ((width - keep_w) // 2, (height - keep_h) // 2, keep_w, keep_h)
        log.info("Sensor %dx%d -> %s for %.3f:1", width, height, crop, aspect)
        return crop

    def stop(self) -> None:
        self.running = False
        while not self.lock.acquire(timeout=0.1):
            # Somebody waits for a frame in there. None comes any more, so
            # send him away instead of waiting for him.
            if self.picam2 is not None:
                self.picam2.cancel_all_and_flush()
        try:
            if self.picam2 is not None:
                try:
                    self.picam2.stop()
                except Exception:  # noqa: BLE001 - shutdown must not raise
                    log.exception("Stopping the camera failed")
                self.picam2.close()
                self.picam2 = None
        finally:
            self.lock.release()

    @property
    def frames(self) -> int | None:
        """Counted by picamera2 as they come in, so nobody has to wait for one."""
        return self.picam2.frames if self.picam2 is not None else None

    def revive(self) -> None:
        """Stop the sensor and start it again, the way it was.

        Once libcamera has given it up ("Camera frontend has timed out"), it
        stays dark until this. `self.lock` is left alone on purpose: somebody
        is waiting for a frame inside of it, and frames only come in while
        this thread is free to take them.
        """
        controls = build_libcamera_controls(self.config.section("camera").get("controls", {}),
                                            include_af=self.has_autofocus)
        self.picam2.cancel_all_and_flush()
        self.picam2.stop()
        self.picam2.set_controls({**self._video_config["controls"], **controls})
        self.picam2.start()

    # -- waiting with a limit -------------------------------------------------------
    def _job(self, start, timeout: float, was: str):
        """Run a picamera2 call that waits for frames, but give up in time.

        `capture_metadata()` and the capture calls wait for the next frame and
        never give up. When the sensor stalls - "Camera frontend has timed
        out" in the journal, seen at the first party - that wait never ends.
        It happens under `self.lock`, so everybody else who wants a frame
        queues up behind it: the picture stands still, the touchscreen still
        reacts, and only the power switch helps.

        picamera2 can hand back a job instead of a result, and a job can be
        waited on with a timeout. So the box now notices a dead sensor in
        seconds and says so, instead of standing there.
        """
        while True:
            job = start()
            try:
                return self.picam2.wait(job, timeout=timeout)
            except CancelledError:
                if not self.running:
                    raise CameraStalled(tr("Die Kamera ist aus")) from None
                # The sensor has been started again, see revive(). The frames
                # come from now on, so ask for one again.
                log.info("Asking the camera again (%s)", was)
            except Exception as exc:  # noqa: BLE001 - TimeoutError and whatever else
                log.error("Die Kamera antwortet nicht (%s, %.0f s gewartet)", was, timeout)
                raise CameraStalled(tr(CameraStalled.TEXT)) from exc

    def _metadata(self, timeout: float = FRAME_TIMEOUT_S) -> dict:
        return self._job(lambda: self.picam2.capture_metadata(wait=False), timeout, "metadata")

    def _array(self, name: str = "main", timeout: float = FRAME_TIMEOUT_S):
        return self._frame(name, timeout)[0]

    def _frame(self, name: str = "main", timeout: float = FRAME_TIMEOUT_S):
        """One frame, and what the camera has to say about this very one."""
        arrays, seen = self._job(lambda: self.picam2.capture_arrays([name], wait=False),
                                 timeout, "a frame")
        return arrays[0], seen

    @property
    def has_autofocus(self) -> bool:
        if self.picam2 is None:
            return False
        try:
            return "AfMode" in self.picam2.camera_controls
        except Exception:  # noqa: BLE001 - never let probing break the UI
            return False

    def apply_controls(self, settings: dict[str, Any]) -> None:
        """Hand the sensor other values. From any thread, and at once.

        Without `self.lock`. "Abbrechen" on the QR scanner used to ask for it
        while the scanner was waiting for a frame inside of it, and that frame
        was waiting for the interface: both stood still for ten seconds.
        picamera2 looks after its controls itself.
        """
        picam2 = self.picam2
        if picam2 is None:
            return
        try:
            picam2.set_controls(build_libcamera_controls(settings, include_af=self.has_autofocus))
            self.last_error = None
        except Exception as exc:  # noqa: BLE001 - surface to the UI
            self.last_error = f"set_controls: {exc}"
            log.exception("Applying camera controls failed")

    #: What to tell the host when the sharp position was not found: what
    #: happened, and what helps. The old value stays in every case.
    FOCUS_HELP = mark("Die bisherige Schärfe bleibt. Stell dich an den Platz der Gäste, "
                      "halt ein Blatt mit Text vor dich und miss noch einmal ein.")
    FOCUS_NOTES = {
        # The housing is here for a reason: the lens of the first booth could
        # not move because the module touched it, and every picture was soft.
        "blank": mark("Die Box hat nichts gefunden, worauf sie scharf stellen kann. {help} "
                      "Bleibt es dabei, steht vielleicht die Kamera am Gehäuse an."),
        "near": mark("Da war jemand zu nah an der Box. {help}"),
        "moved": mark("Beim Scharfstellen hat sich im Bild etwas bewegt. {help}"),
    }

    def autofocus(self) -> dict[str, Any]:
        """Find the lens position at which the guests are sharp, and keep it.

        Not with the autofocus of the camera. That one always comes back with
        an answer, also from a blank wall, and nothing in the answer says
        which of the two it was. Here every position is photographed and the
        picture decides, see focus.py. What it found is then set and checked
        on one more frame.
        """
        with self.lock:
            if self.picam2 is None:
                raise RuntimeError(tr("Kamera ist nicht gestartet"))
            if not self.has_autofocus:
                raise RuntimeError(tr("Diese Kamera hat keinen Fokusmotor (z. B. HQ Camera)."))
        controls = self.config.section("camera").setdefault("controls", {})
        self._let_controls_land()
        # Twice, because one person walking past must not cost a calibration.
        for _attempt in range(2):
            found, why = self._search_focus()
            if why != "moved":
                break
        controls["af_mode"] = 0
        if found is not None:
            controls["lens_position"] = found.lens
        self.apply_controls(controls)
        self.config.save()
        if found is None:
            return {"ok": False, "settled": False, "reason": why,
                    "lens_position": controls.get("lens_position", LENS_DEFAULT),
                    "note": tr(self.FOCUS_NOTES[why], help=tr(self.FOCUS_HELP))}
        return {"ok": True, "settled": True, "lens_position": found.lens,
                "tiles": int(found.tiles.sum())}

    def _search_focus(self) -> tuple[Any, str]:
        """One pass over the lens positions: what was found, or why nothing was."""
        from . import focus  # noqa: PLC0415 - needs numpy, which a desktop may not have

        seen = [focus.structure(self._frame_at(lens)) for lens in focus.SWEEP]
        found = focus.sharpest(focus.SWEEP, seen)
        if found is None:
            log.warning("Focus: nothing in the picture to focus on")
            return None, "blank"
        if found.lens > focus.NEAREST:
            log.warning("Focus: sharp at %.3f, that is right at the box", found.lens)
            return None, "near"
        if not found.confirmed_by(focus.structure(self._frame_at(found.lens))):
            log.warning("Focus: %.3f did not hold on the next frame", found.lens)
            return None, "moved"
        log.info("Focus: sharp at %.3f, %d tiles agree", found.lens, found.tiles.sum())
        return found, ""

    def _frame_at(self, lens: float, timeout: float = 3.0):
        """One frame, taken once the lens has really arrived at this position."""
        with self.lock:
            self.picam2.set_controls({"AfMode": 0, "LensPosition": float(lens)})
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if abs(float(self._metadata().get("LensPosition", lens)) - lens) < 0.05:
                break
        self._let_controls_land(LENS_FRAMES)
        return self.preview_array()

    def measure_white_balance(self, timeout: float = 14.0) -> dict[str, Any]:
        """Let the auto white balance settle once, then keep what it found.

        ColourGains only carries red and blue - green is the fixed reference
        at 1.0. Guessed gains that are too low therefore show up as a green
        cast, which is why these values have to be measured under the light
        that will actually be used rather than estimated.
        """
        with self.lock:
            if self.picam2 is None:
                raise RuntimeError(tr("Kamera ist nicht gestartet"))
        self._let_controls_land()
        with self.lock:
            self.picam2.set_controls({"AwbEnable": True})

        temperature = None

        def read():
            nonlocal temperature
            metadata = self._metadata()
            temperature = metadata.get("ColourTemperature", temperature)
            raw = metadata.get("ColourGains")
            return (float(raw[0]), float(raw[1])) if raw else None

        gains, settled, samples = _await_stable(read, 0.02, timeout)

        controls = self.config.section("camera").setdefault("controls", {})
        controls["awb_enable"] = False

        if gains is None:
            self.apply_controls(controls)
            raise RuntimeError(tr("Die Kamera hat keine ColourGains gemeldet"))

        if not settled:
            # Half converged is worse than not measured at all: gains caught in
            # flight turn the picture magenta or green. Keep what was set and
            # say so, rather than storing a number nobody can trust.
            self.apply_controls(controls)
            log.warning("White balance did not settle within %.0fs (last %s)", timeout, gains)
            return {
                "colour_gain_red": controls.get("colour_gain_red"),
                "colour_gain_blue": controls.get("colour_gain_blue"),
                "colour_temperature_k": int(temperature) if temperature else None,
                "settled": False,
                "samples": samples,
                "note": tr("Der Weißabgleich kam nicht zur Ruhe. Die bisherigen Werte bleiben "
                           "erhalten."),
            }

        controls["colour_gain_red"] = round(gains[0], 3)
        controls["colour_gain_blue"] = round(gains[1], 3)
        self.apply_controls(controls)
        # Measured values are meant to be kept - otherwise a restart
        # silently reverts to the defaults that were just replaced.
        self.config.save()

        return {
            "colour_gain_red": round(gains[0], 3),
            "colour_gain_blue": round(gains[1], 3),
            "colour_temperature_k": int(temperature) if temperature else None,
            "settled": True,
            "samples": samples,
        }

    def _let_controls_land(self, frames: int = 4) -> None:
        """Wait a few frames until previously set values really apply.

        picamera2 batches everything set before the next frame into one
        packet. If a fixed white balance from the previous calibration step
        was still in it, that immediately switched off what had just been
        switched on - and the measurement then reported the old values as
        newly measured. Observed exactly like that on the Pi.
        """
        for _ in range(frames):
            try:
                self._metadata()
            except Exception:  # noqa: BLE001
                return

    @staticmethod
    def _write_jpeg(pixels, path: Path, quality: int) -> None:
        """Write the JPEG under another name first: half a picture must never be left behind.

        The preview stream hands over four channels (XBGR8888), the still
        stream three. The fourth carries no picture, and the encoder refuses
        an array it did not expect - so it goes here, in one place, rather
        than at every call site.
        """
        if getattr(pixels, "ndim", 0) == 3 and pixels.shape[2] == 4:
            import numpy as np  # noqa: PLC0415

            pixels = np.ascontiguousarray(pixels[:, :, :3])
        try:
            import simplejpeg  # noqa: PLC0415 - kommt mit picamera2
            data = simplejpeg.encode_jpeg(pixels, quality=quality, colorspace="RGB")
        except ImportError:
            import io as _io  # noqa: PLC0415
            from PIL import Image  # noqa: PLC0415
            buffer = _io.BytesIO()
            Image.fromarray(pixels).save(buffer, format="JPEG", quality=quality)
            data = buffer.getvalue()
        partial = path.with_suffix(".part")
        partial.write_bytes(data)
        partial.replace(path)

    def current_lux(self) -> float | None:
        """The brightness the sensor currently estimates - even at fixed exposure."""
        if self.picam2 is None or not self.running:
            return None
        try:
            lux = self._metadata().get("Lux")
        except Exception:  # noqa: BLE001 - a readout, nothing more
            return None
        return round(float(lux), 1) if lux else None

    def measure_exposure(self, timeout: float = 14.0) -> dict[str, Any]:
        """Let auto exposure settle once, then keep the values it found.

        Measured on the running stream, and the photograph is a frame of that
        same stream: what fits here fits there. How the light is divided
        between time and gain is not left to the camera, see split_light().

        Also reports the estimated illuminance in lux, which answers the
        question this whole build hinges on: is there enough light?
        """
        with self.lock:
            if self.picam2 is None:
                raise RuntimeError(tr("Kamera ist nicht gestartet"))
        self._let_controls_land()
        with self.lock:
            self.picam2.set_controls({"AeEnable": True})

        lux = None

        def read():
            nonlocal lux
            metadata = self._metadata()
            lux = metadata.get("Lux", lux)
            exposure = metadata.get("ExposureTime")
            gain = metadata.get("AnalogueGain")
            return (float(exposure), float(gain)) if exposure and gain else None

        current, settled, samples = _await_stable(read, 0.03, timeout)

        controls = self.config.section("camera").setdefault("controls", {})
        controls["ae_enable"] = False

        if current is None:
            self.apply_controls(controls)
            raise RuntimeError(tr("Die Kamera hat keine Belichtungswerte gemeldet"))

        if not settled:
            self.apply_controls(controls)
            log.warning("Exposure did not settle within %.0fs (last %s)", timeout, current)
            return {
                "exposure_time_us": controls.get("exposure_time_us"),
                "analogue_gain": controls.get("analogue_gain"),
                "lux": round(lux, 1) if lux else None,
                "settled": False,
                "samples": samples,
                "note": tr("Die Belichtung kam nicht zur Ruhe, meist weil sich im Bild etwas "
                           "bewegt hat. Die bisherigen Werte bleiben erhalten."),
            }

        bias = exposure_bias(controls)
        belichtung, verstaerkung = self.shifted(current[0], current[1], bias)
        log.info("Exposure bias %+.2f EV: %.0f us / gain %.2f -> %d us / gain %.2f",
                 bias, current[0], current[1], belichtung, verstaerkung)
        controls["exposure_time_us"] = belichtung
        controls["analogue_gain"] = verstaerkung
        if lux:
            # Remembered so that a later change of light can be noticed.
            controls["calibrated_lux"] = round(float(lux), 1)
        self.apply_controls(controls)
        # Measured values are meant to be kept - otherwise a restart
        # silently reverts to the defaults that were just replaced.
        self.config.save()

        return {
            "exposure_time_us": belichtung,
            "analogue_gain": verstaerkung,
            "metered_exposure_time_us": int(round(current[0])),
            "exposure_bias_ev": round(bias, 2),
            "lux": round(float(lux), 1) if lux else None,
            "settled": settled,
            "samples": samples,
        }

    def _exposure_limit(self) -> float | None:
        """The longest exposure the current mode allows, in microseconds."""
        try:
            return float(self.picam2.camera_controls["ExposureTime"][1])
        except Exception:  # noqa: BLE001 - only used to keep a value in range
            return None

    def preview_array(self):
        with self.lock:
            if self.picam2 is None:
                raise RuntimeError(tr("Kamera ist nicht gestartet"))
            return self._array("main")

    def look(self) -> dict[str, Any] | None:
        from .look import figures  # noqa: PLC0415 - numpy comes with picamera2

        with self.lock:
            if self.picam2 is None:
                return None
            pixels, seen = self._frame("main")
        return figures(pixels, seen)

    def begin_close_up(self) -> None:
        picam2 = self.picam2                # without the lock, see apply_controls()
        if picam2 is None:
            return
        controls: dict[str, Any] = {"AeEnable": True, "AwbEnable": True}
        if self.has_autofocus:
            # Continuous over the whole range, and quickly: whoever holds a
            # code up moves it, and the sensor focuses from three centimetres
            # to infinity.
            controls.update({"AfMode": 2, "AfRange": 2, "AfSpeed": 1})
        try:
            picam2.set_controls(controls)
        except Exception as exc:  # noqa: BLE001 - reading a code is not worth a crash
            log.warning("Close-up mode failed: %s", exc)

    def end_close_up(self) -> None:
        self.apply_controls(self.config.section("camera").get("controls", {}))

    def capture_still(self) -> dict[str, Any]:
        """The photograph: one frame out of the stream that is already running.

        Nothing is switched, nothing is allocated, nothing waits for a second
        exposure. The frame is the one the guests just saw, at the full size
        of the sensor's main stream, and it is as bright as the live image
        because it is the live image.

        Only the pixels are copied here. Encoding and writing the JPEG happen
        on a thread of their own: with a busy card that took up to two seconds
        in the stress test, and a shot that waits for the card is a shot the
        interface waits for too.
        """
        cam = self.config.section("camera")
        path = self._capture_path()
        started = time.monotonic()
        with self.lock:
            if self.picam2 is None:
                raise RuntimeError(tr("Kamera ist nicht gestartet"))
            pixels, seen = self._frame("main")
        fertig = time.monotonic()
        info = {
            "file": path.name,
            "duration_ms": round((fertig - started) * 1000),
            "camera_ms": round((fertig - started) * 1000),
            "save_ms": None,
            "size": list(pixels.shape[1::-1]),
        }
        self._save_async(pixels, seen, path, int(cam.get("jpeg_quality", 90)), info)
        self.last_capture = info
        return info

    def _save_async(self, pixels, seen: dict[str, Any], path: Path, quality: int,
                    info: dict[str, Any]) -> None:
        """Write the JPEG on a thread of its own.

        With a busy card this took up to two seconds in the stress test, and
        for all of that time the guests were looking at a "0" on the screen.
        Anyone who needs the file waits for it with wait_for_writes().
        """
        def write() -> None:
            began = time.monotonic()
            try:
                self._write_jpeg(pixels, path, quality)
                info["bytes"] = path.stat().st_size
            except Exception as exc:  # noqa: BLE001
                log.exception("Writing %s failed", path.name)
                self._write_errors.append(f"{path.name}: {exc}")
            info["save_ms"] = round((time.monotonic() - began) * 1000)
            try:
                from .look import figures  # noqa: PLC0415 - numpy comes with picamera2
                info["look"] = figures(pixels, seen)
                self.on_look(info["look"])
            except Exception:  # noqa: BLE001 - the photograph is safe, that is what counts
                log.exception("Could not measure %s", path.name)
            log.info("Still captured: %s", info)

        writer = threading.Thread(target=write, name="jpeg-writer")
        writer.start()
        self._writes = [t for t in self._writes if t.is_alive()] + [writer]

    def wait_for_writes(self, timeout: float = 30.0) -> None:
        deadline = time.monotonic() + timeout
        for writer in list(self._writes):
            writer.join(max(0.0, deadline - time.monotonic()))
        self._writes = [t for t in self._writes if t.is_alive()]
        if self._writes:
            raise RuntimeError(tr("Aufnahme ließ sich nicht rechtzeitig speichern"))
        if self._write_errors:
            errors, self._write_errors = self._write_errors, []
            raise RuntimeError(tr("Aufnahme nicht gespeichert: ") + "; ".join(errors))


class MockCamera(CameraBase):
    """Synthetic camera so the UI can be exercised without hardware.

    The generated frame reacts to the exposure and gain settings, which makes
    the settings form testable end to end before the real camera arrives.
    """

    backend = "mock"
    has_autofocus = True

    def __init__(self, config, capture_dir: Path) -> None:
        super().__init__(config, capture_dir)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        #: How far the lamp is turned up, nought to one.
        self.lamp: Callable[[], float] = lambda: 0.0

    def look(self) -> dict[str, Any] | None:
        """A room with some daylight in it, and what the lamp adds."""
        light = 120.0 + 500.0 * self.lamp()
        return {"lux": light, "levels": [light / 4, light / 8, light / 16], "white": 0,
                "yellow": 0.0, "sharp": 0.9}

    def current_lux(self) -> float | None:
        return self.look()["lux"]

    def start(self) -> None:
        self.running = True
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="mock-camera", daemon=True)
        self._thread.start()
        log.info("Mock camera started (no hardware detected)")

    def stop(self) -> None:
        self.running = False
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        cam = self.config.section("camera")
        fps = float(cam.get("preview_fps", 20))
        while not self._stop.is_set():
            size = tuple(cam.get("preview_size", [1440, 960]))
            frame = self._render(size, live=True)
            self.buffer.write(frame)
            self._stop.wait(1.0 / max(fps, 1.0))

    def _exposure_factor(self) -> float:
        """Rough stand-in for how bright the sensor image would be."""
        settings = self.config.section("camera").get("controls", {})
        if settings.get("ae_enable"):
            return 1.0
        exposure = float(settings.get("exposure_time_us", 8000))
        gain = float(settings.get("analogue_gain", 1.0))
        # 8000 us at gain 2.0 is treated as a correctly exposed reference.
        return max(0.05, min(4.0, (exposure / 8000.0) * (gain / 2.0)))

    def _render(self, size: tuple[int, int], live: bool) -> bytes:
        from PIL import Image, ImageDraw  # noqa: PLC0415

        width, height = int(size[0]), int(size[1])
        factor = self._exposure_factor()
        settings = self.config.section("camera").get("controls", {})
        r_gain = float(settings.get("colour_gain_red", 1.8))
        b_gain = float(settings.get("colour_gain_blue", 1.6))

        image = Image.new("RGB", (width, height), (20, 20, 24))
        draw = ImageDraw.Draw(image)

        # Colour bars, scaled by the simulated exposure and white balance.
        bars = [
            (255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0),
            (255, 0, 255), (255, 0, 0), (0, 0, 255), (40, 40, 40),
        ]
        bar_w = width / len(bars)
        for index, (r, g, b) in enumerate(bars):
            r = min(255, int(r * factor * (r_gain / 1.8)))
            g = min(255, int(g * factor))
            b = min(255, int(b * factor * (b_gain / 1.6)))
            draw.rectangle(
                [index * bar_w, 0, (index + 1) * bar_w, height * 0.6],
                fill=(r, g, b),
            )

        # A moving marker so it is obvious the stream is live, not a still.
        if live:
            phase = (time.time() % 3.0) / 3.0
            x = int(phase * (width - 60))
            draw.ellipse([x, height * 0.65, x + 60, height * 0.65 + 60], fill=(255, 140, 0))

        lines = [
            "STAND-IN CAMERA - no hardware found",
            f"{width}x{height}  exposure {settings.get('exposure_time_us')} us  "
            f"Gain {settings.get('analogue_gain')}",
            f"AWB {'auto' if settings.get('awb_enable') else f'fix R{r_gain} B{b_gain}'}",
            f"Focus {'manual' if int(settings.get('af_mode', 0)) == 0 else 'auto'} "
            f"LensPosition {settings.get('lens_position', LENS_DEFAULT)}",
            datetime.now().strftime("%H:%M:%S.%f")[:-3],
        ]
        for index, text in enumerate(lines):
            draw.text((16, height * 0.8 + index * 16), text, fill=(255, 255, 255))

        out = io.BytesIO()
        image.save(out, format="JPEG", quality=int(self.config.section("camera").get("jpeg_quality", 90)))
        return out.getvalue()

    def apply_controls(self, settings: dict[str, Any]) -> None:
        # Nothing to send anywhere; the renderer reads the config directly.
        log.info("Mock camera controls: %s", build_libcamera_controls(settings, include_af=True))
        self.last_error = None

    def autofocus(self) -> dict[str, Any]:
        # Pretend that the lens already stood in the right place.
        controls = self.config.section("camera").setdefault("controls", {})
        time.sleep(0.6)
        return {"ok": True, "settled": True,
                "lens_position": round(float(controls.setdefault("lens_position",
                                                                 LENS_DEFAULT)), 3)}

    def measure_white_balance(self, timeout: float = 14.0) -> dict[str, Any]:
        time.sleep(0.8)
        controls = self.config.section("camera").setdefault("controls", {})
        controls["awb_enable"] = False
        return {
            "colour_gain_red": controls.get("colour_gain_red"),
            "colour_gain_blue": controls.get("colour_gain_blue"),
            "colour_temperature_k": None,
            "settled": True,
            "samples": 0,
            "note": "Mock: no real sensor",
        }

    def measure_exposure(self, timeout: float = 14.0) -> dict[str, Any]:
        time.sleep(0.8)
        controls = self.config.section("camera").setdefault("controls", {})
        controls["ae_enable"] = False
        return {
            "exposure_time_us": controls.get("exposure_time_us"),
            "analogue_gain": controls.get("analogue_gain"),
            "lux": None,
            "settled": True,
            "samples": 0,
            "note": "Mock: no real sensor",
        }

    def preview_array(self):
        """The stand-in camera draws a test pattern; there is no code in it."""
        raise RuntimeError(tr("Die Ersatzkamera liefert kein Bild zum Scannen"))

    def capture_still(self) -> dict[str, Any]:
        cam = self.config.section("camera")
        size = tuple(cam.get("capture_size", [4056, 3040]))
        path = self._capture_path()
        started = time.monotonic()
        # Render at a sane size; a 12 MP mock frame is pointless and slow.
        preview = tuple(cam.get("preview_size", [1440, 960]))
        path.write_bytes(self._render(preview, live=False))
        info = {
            "file": path.name,
            "bytes": path.stat().st_size,
            "duration_ms": round((time.monotonic() - started) * 1000),
            "size": list(size),
            "note": "Mock: the size of the preview, not the one in the configuration",
            "look": self.look(),
        }
        self.on_look(info["look"])
        self.last_capture = info
        return info


def create_camera(config, capture_dir: Path, use_mock: bool) -> CameraBase:
    if use_mock:
        return MockCamera(config, capture_dir)
    return PiCamera(config, capture_dir)
