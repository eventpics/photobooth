"""The window: the fixed stage, centred and bordered when the aspect differs.

The screens are stacked on it: guests, PIN, settings, and on a new booth the
welcome. There is only ever one live image, and it is lent to whichever of them
needs it.
"""

from __future__ import annotations

import logging
import os
import threading
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from booth.language import tr
from booth.memory import fetch_back

from . import theme
from .guest import PREVIEW, GuestScreen
from .pin import PinScreen
from .settings import SettingsScreen
from .widgets import place

log = logging.getLogger(__name__)

#: Exit code the app uses to end itself on purpose, so that systemd restarts it.
RESTART_CODE = 3

#: So many looks in a row, one a second, without a new frame: the camera has
#: stopped. libcamera gives the sensor up after four seconds by itself.
DARK_LOOKS = 5

#: So often within so many seconds the camera is started again. If it still
#: stops after that, the whole booth is.
REVIVALS, WITHIN_S = 3, 600


class MainWindow(QWidget):
    #: The booth speaks another language now.
    spoken = Signal()

    def __init__(self, backend) -> None:
        super().__init__()
        self.setWindowTitle("EventPics Photobooth")
        self.backend = backend
        self.stage = QWidget(self)
        self.stage.setFixedSize(theme.STAGE_W, theme.STAGE_H)
        self.guest = GuestScreen(self.stage, backend, on_settings=self.open_pin,
                                 on_notice=self.open_pin)
        self.pin = PinScreen(self.stage, backend.auth, on_success=self.open_settings,
                             on_back=self.back_to_guests)
        self.settings = SettingsScreen(self.stage, backend, on_close=self.back_to_guests)
        self.spoken.connect(self._say_it_again)
        self.resize(theme.STAGE_W, theme.STAGE_H)

        #: What brought the host to the PIN, if it was the notice.
        self.notice = ""
        self.started = time.monotonic()
        self.failures_in_row = 0
        self.guest.on_state_change = self._state_changed
        self.health = QTimer(self)
        self.health.timeout.connect(self._check_health)
        self.health.start(5000)
        #: What the last looks at the camera have seen, and when it had to be
        #: started again.
        self.frames_seen: int | None = None
        self.dark_looks = 0
        self.revived: list[float] = []
        self.camera_watch = QTimer(self)
        self.camera_watch.timeout.connect(self._watch_camera)
        self.camera_watch.start(1000)

        #: Only on a new booth, until it knows everything it needs.
        self.welcome: QWidget | None = None
        if backend.config.get("app", "first_start", False):
            self.open_welcome()

    # -- self healing ----------------------------------------------------------------
    def _state_changed(self, state: str, previous: str | None) -> None:
        if state == "failed":
            self.failures_in_row += 1
        elif state == "review":
            self.failures_in_row = 0

    def _watch_camera(self) -> None:
        """Start the camera again when no more frames come out of it.

        A box that is overloaded for some seconds loses its camera: libcamera
        gives the sensor up and never asks it again. Restarting the booth
        helped as well, but took more than a minute, and two groups had stood
        in front of it in vain before it even began. This way the live picture
        stands still for some seconds, and a photograph comes that much later.
        """
        camera = self.backend.camera
        frames = camera.frames
        if frames is None or not camera.running:
            return
        if frames != self.frames_seen:
            if self.dark_looks >= DARK_LOOKS:
                self.backend.events.add(tr("Die Kamera läuft wieder"), "good")
            self.frames_seen, self.dark_looks = frames, 0
            return
        self.dark_looks += 1
        now = time.monotonic()
        self.revived = [at for at in self.revived if now - at < WITHIN_S]
        if self.dark_looks % DARK_LOOKS or len(self.revived) >= REVIVALS:
            return
        self.revived.append(now)
        log.error("No frame for %d s, starting the camera again", self.dark_looks)
        self.backend.events.add(
            tr("Die Kamera ist stehen geblieben und wird neu gestartet"), "warn")
        try:
            camera.revive()
        except Exception:  # noqa: BLE001 - there is still the restart of the booth
            log.exception("Could not start the camera again")

    def _check_health(self) -> None:
        """Restart when the box can no longer take pictures by itself.

        Three cases: the camera was unavailable at startup (still held by the
        previous instance, for example), it stays dark although it has been
        started again, or two shots in a row failed. A restart often gets it
        back either way. Only as a service, where systemd will start it again,
        and only while nobody is using the box.
        """
        if "INVOCATION_ID" not in os.environ:
            return
        if self.backend.session.state != "idle" or not self.backend.guests_allowed.is_set():
            return
        reason = None
        if self.guest.camera_lost() and time.monotonic() - self.started > 60:
            reason = tr("Kamera nicht erreichbar")
        elif self.dark_looks > DARK_LOOKS and len(self.revived) >= REVIVALS:
            reason = tr("Kamera liefert keine Bilder")
        elif self.failures_in_row >= 2:
            reason = tr("{n} Aufnahmen in Folge fehlgeschlagen", n=self.failures_in_row)
        if reason is None:
            return
        log.error("Restarting the booth: %s", reason)
        self.backend.events.add(tr("Neustart der Fotobox: {reason}", reason=reason), "error")
        QApplication.exit(RESTART_CODE)

    # -- switching -------------------------------------------------------------------
    def open_pin(self, notice: str = "") -> None:
        """`notice` is what the box has to say, if that is what was tapped."""
        # Only from the idle start screen: nobody has any business in the
        # settings halfway through a shot.
        if self.backend.session.state != "idle":
            return
        self.notice = notice
        self.backend.guests_allowed.clear()
        self.pin.open()
        fetch_back()

    def open_settings(self) -> None:
        self.settings.open()
        if self.notice:
            self.settings.ask_to_calibrate(self.notice)

    def open_welcome(self) -> None:
        from .welcome import WelcomeScreen  # noqa: PLC0415 - needed once in a booth's life

        self.backend.guests_allowed.clear()
        self.welcome = WelcomeScreen(self.stage, self.backend, on_done=self._welcomed)
        self.welcome.open()

    def _welcomed(self) -> None:
        self.welcome.deleteLater()
        self.welcome = None
        self.update()
        self.back_to_guests()

    # -- another language ------------------------------------------------------------
    def speak(self, key: str) -> None:
        """Change the language of the whole booth while it runs."""
        def work() -> None:
            self.backend.set_language(key)
            self.spoken.emit()

        threading.Thread(target=work, name="language", daemon=True).start()

    def _say_it_again(self) -> None:
        """Put every word on the screens again.

        The guests' screen keeps its widgets, one of them is the camera's only
        output. The settings and the welcome are built anew, with everything
        that opens over them.
        """
        self.guest.speak()
        self.reclaim_preview()
        before = [self.settings]
        self.settings = SettingsScreen(self.stage, self.backend, on_close=self.back_to_guests)
        if self.welcome is not None:
            before.append(self.welcome)
            self.open_welcome()
        elif before[0].isVisible():
            self.settings.open()
            self.settings.go(before[0].page)
        for old in before:
            old.hide()
            old.deleteLater()

    def lend_preview(self, slot: QWidget) -> None:
        """Hand the one live image over to a slot on the settings screen.

        There is exactly one preview widget, because the camera delivers its
        frames to exactly one. So it is lent, not copied.
        """
        preview = self.guest.preview
        preview.setParent(slot)
        preview.setGeometry(0, 0, slot.width(), slot.height())
        preview.show()

    def reclaim_preview(self) -> None:
        """Take it back to the guest screen.

        Called before the settings rebuild a page as well as when they close.
        A page change deletes the whole page, and the live image must not be
        inside the part being deleted - taking it down would take the camera's
        only output with it.
        """
        preview = self.guest.preview
        if preview.parent() is not self.guest:
            preview.setParent(self.guest)
            place(preview, *PREVIEW)
            preview.stackUnder(self.guest.preview_corners)
            preview.setVisible(not self.guest.camera_lost())

    def back_to_guests(self) -> None:
        self.reclaim_preview()
        self.pin.hide()
        self.settings.hide()
        self.backend.guests_allowed.set()
        self.guest.refresh_after_settings()

    # -- windows ---------------------------------------------------------------------
    def resizeEvent(self, _event) -> None:  # noqa: N802
        # Qt does the scaling (QT_SCALE_FACTOR); all that is left here is
        # centring, in case the screen has a different aspect ratio.
        self.stage.move((self.width() - theme.STAGE_W) // 2,
                        (self.height() - theme.STAGE_H) // 2)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), theme.INK)
        if self.welcome is not None:
            self.welcome.paint_beyond(p, self.stage.x(), self.height())
        p.end()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        # Only for working on a desktop with a keyboard. The box has none.
        if event.key() == Qt.Key.Key_Escape and not self.isFullScreen():
            self.close()
        else:
            super().keyPressEvent(event)
