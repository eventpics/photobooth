"""The box wants to be calibrated again: how it says so, on every screen."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractButton, QWidget

from . import theme


@dataclass(frozen=True)
class Words:
    short: str          # on the tile of the status sheet
    card: str           # on the start screen
    todo: str           # under it
    title: str          # over the question in the settings
    since: str          # behind "Eingemessen …, seitdem"


#: What booth/drift.py finds out, and "lamp" where the lamp is the reason.
WORDS = {
    "dark": Words("zu dunkel", "Fotos zu dunkel", "Bitte neu einmessen",
                  "Die Fotos werden zu dunkel",
                  "ist es dunkler geworden. Bitte neu einmessen."),
    "bright": Words("zu hell", "Fotos zu hell", "Bitte neu einmessen",
                    "Die Fotos werden zu hell",
                    "ist es heller geworden. Bitte neu einmessen."),
    "yellow": Words("zu gelb", "Fotos zu gelb", "Bitte neu einmessen",
                    "Die Fotos werden zu gelb",
                    "ist das Licht gelber geworden. Bitte neu einmessen."),
    "blue": Words("zu blau", "Fotos zu blau", "Bitte neu einmessen",
                  "Die Fotos werden zu blau",
                  "ist das Licht blauer geworden. Bitte neu einmessen."),
    "blurred": Words("unscharf", "Fotos unscharf", "Bitte Linse abwischen",
                     "Die Fotos werden unscharf",
                     "sind die Fotos unscharf geworden. Bitte die Linse abwischen oder "
                     "neu einmessen."),
    "lamp": Words("zu dunkel", "Leuchte ist aus", "Bitte einschalten",
                  "Die Leuchte antwortet nicht",
                  "ist die Leuchte ausgefallen. Bitte einschalten."),
}


def about_the_stick(usb: dict[str, Any]) -> tuple[str, str] | None:
    """Why there are no pictures without another stick, None while there is one.

    Two different sentences while there is none, because there are two
    different situations. A stick that is plugged in but not mounted yet is
    normal right after switching on: the udev rule that mounts it needs its
    time, measured at 98 seconds on the Pi while the interface was up after
    49. Telling the guests the stick is missing would send somebody hunting
    for a stick that is sitting right there.
    """
    missing = usb.get("present") is False
    if usb.get("stuck"):
        return ("USB-Stick nimmt keine Bilder an",
                "Die Box kann auf diesem Stick nichts speichern. Steckt bitte einen anderen "
                "an, dann geht es sofort weiter.")
    if missing and usb.get("attached"):
        return ("USB-Stick wird eingebunden",
                "Der Stick steckt, die Box richtet ihn gerade ein. Das dauert nach dem "
                "Einschalten einen Moment. Gleich geht es los.")
    if missing and usb.get("pending"):
        return ("Den USB-Stick bitte noch einmal anstecken",
                "Die letzten Bilder sind noch nicht darauf und wären sonst verloren. Lasst "
                "ihn eine Minute stecken und schaltet die Box vorher nicht aus.")
    if missing:
        return ("USB-Stick fehlt",
                "Die Bilder gehören euch und ihr nehmt sie auf dem Stick mit. Ohne ihn macht "
                "die Box keine Aufnahmen. Steckt den Stick an, dann geht es sofort weiter.")
    if usb.get("full"):
        return ("USB-Stick ist voll",
                "Alle Bilder bis jetzt sind darauf, für weitere ist kein Platz mehr. Steckt "
                "einen leeren Stick an, dann geht es sofort weiter.")
    return None


def explained(what: str, stops: float | None, when: str) -> str:
    """The reason in whole sentences, for whoever has to decide."""
    if what == "lamp":
        return ("Ohne sie werden die Fotos zu dunkel. Schau nach, ob sie an ist und Strom hat. "
                "Bleibt sie aus, kann die Box ohne sie neu einmessen.")
    if what == "blurred":
        return ("In den letzten Fotos ist nichts richtig scharf. Wisch zuerst die Linse mit "
                "einem weichen Tuch ab. Hilft das nicht, stell dich an den Platz der Gäste, "
                "halt ein Blatt mit Text vor dich und miss neu ein.")
    if what in ("yellow", "blue"):
        colour, why = (("gelber", "das Tageslicht weg") if what == "yellow"
                       else ("blauer", "Tageslicht dazugekommen"))
        return (f"Das Licht ist {colour} als beim Einmessen {when}. Meistens ist dann {why}. "
                "Stell dich an den Platz der Gäste und miss neu ein, dann stimmen die Farben "
                "wieder.")
    share = 2 ** (stops or 0.0)
    if what == "dark":
        light = f"nur noch etwa {max(5, round(share * 20) * 5)} Prozent vom Licht"
    else:
        light = f"etwa {share:.1f}-mal so viel Licht wie".replace(".", ",")
    return (f"Die Fotos bekommen {light} beim Einmessen {when}. Stell dich an den Platz "
            "der Gäste und miss neu ein, dann passt die Helligkeit wieder.")


class Notice(QAbstractButton):
    """Low in the corner of the live picture. The party goes on around it.

    Its colours are fixed: it stands on whatever the camera sees, not on the
    page, and has to be readable on a white shirt and on a dark wall alike.
    """

    W, H = 336, 104

    def __init__(self, parent: QWidget, on_click) -> None:
        super().__init__(parent)
        self.what = ""
        self.setFixedSize(self.W, self.H)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda: on_click(self.what))
        self.hide()

    def say(self, what: str) -> None:
        if what != self.what:
            self.what = what
            self.update()

    @property
    def lines(self) -> tuple[str, str]:
        words = WORDS.get(self.what)
        return (words.card, words.todo) if words else ("", "")

    #: Where the two lines stand, and in which letters.
    TEXT_X, TEXT_W = 92, W - 92 - 22
    FONTS = ((26, True), (19, False))

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(62, 54, 42, 235) if self.isDown() else theme.GLASS)
        p.drawRoundedRect(QRectF(self.rect()), 26, 26)
        middle = self.H / 2
        p.setBrush(QColor("#F5A524"))
        p.drawEllipse(QPointF(54, middle), 21, 21)
        p.setPen(QColor("#241A08"))
        p.setFont(theme.font(28, bold=True))
        p.drawText(QRectF(33, middle - 21, 42, 42), Qt.AlignmentFlag.AlignCenter, "!")
        for text, top, (size, bold), colour in zip(
                self.lines, (middle - 36, middle + 3), self.FONTS, ("#FFFFFF", "#E6E0D6")):
            p.setPen(QColor(colour))
            p.setFont(theme.font(size, bold=bold))
            p.drawText(QRectF(self.TEXT_X, top, self.TEXT_W, 34),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)
        p.end()


def what_is_wrong(status: dict[str, Any]) -> str:
    """The key into WORDS from what the backend reports, "" while all is well."""
    drift = (status.get("light") or {}).get("drift") or {}
    lamp = status.get("lamp") or {}
    what = drift.get("what") or ""
    return "lamp" if what == "dark" and lamp.get("monitored") and not lamp.get("connected") else what
