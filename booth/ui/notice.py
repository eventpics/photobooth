"""The box wants to be calibrated again: how it says so, on every screen."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractButton, QWidget

from booth.language import decimal, mark, tr

from . import theme


@dataclass(frozen=True)
class Words:
    short: str          # on the tile of the status sheet
    card: str           # on the start screen
    todo: str           # under it
    title: str          # over the question in the settings
    since: str          # when it was calibrated, and what has happened since


#: What booth/drift.py finds out, and "lamp" where the lamp is the reason.
WORDS = {
    "dark": Words(mark("zu dunkel"), mark("Fotos zu dunkel"), mark("Bitte neu einmessen"),
                  mark("Die Fotos werden zu dunkel"),
                  mark("Eingemessen {when}, seitdem ist es dunkler geworden. Bitte neu "
                       "einmessen.")),
    "bright": Words(mark("zu hell"), mark("Fotos zu hell"), mark("Bitte neu einmessen"),
                    mark("Die Fotos werden zu hell"),
                    mark("Eingemessen {when}, seitdem ist es heller geworden. Bitte neu "
                         "einmessen.")),
    "yellow": Words(mark("zu gelb"), mark("Fotos zu gelb"), mark("Bitte neu einmessen"),
                    mark("Die Fotos werden zu gelb"),
                    mark("Eingemessen {when}, seitdem ist das Licht gelber geworden. Bitte neu "
                         "einmessen.")),
    "blue": Words(mark("zu blau"), mark("Fotos zu blau"), mark("Bitte neu einmessen"),
                  mark("Die Fotos werden zu blau"),
                  mark("Eingemessen {when}, seitdem ist das Licht blauer geworden. Bitte neu "
                       "einmessen.")),
    "blurred": Words(mark("unscharf"), mark("Fotos unscharf"), mark("Bitte Linse abwischen"),
                     mark("Die Fotos werden unscharf"),
                     mark("Eingemessen {when}, seitdem sind die Fotos unscharf geworden. Bitte "
                          "die Linse abwischen oder neu einmessen.")),
    "lamp": Words(mark("zu dunkel"), mark("Leuchte ist aus"), mark("Bitte einschalten"),
                  mark("Die Leuchte antwortet nicht"),
                  mark("Eingemessen {when}, seitdem ist die Leuchte ausgefallen. Bitte "
                       "einschalten.")),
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
        return (tr("USB-Stick nimmt keine Bilder an"),
                tr("Die Box kann auf diesem Stick nichts speichern. Steckt bitte einen anderen an, "
                   "dann geht es sofort weiter."))
    if missing and usb.get("attached"):
        return (tr("USB-Stick wird eingebunden"),
                tr("Der Stick steckt, die Box richtet ihn gerade ein. Das dauert nach dem "
                   "Einschalten einen Moment. Gleich geht es los."))
    if missing and usb.get("pending"):
        return (tr("Den USB-Stick bitte noch einmal anstecken"),
                tr("Die letzten Bilder sind noch nicht darauf und wären sonst verloren. Lasst ihn "
                   "eine Minute stecken und schaltet die Box vorher nicht aus."))
    if missing:
        return (tr("USB-Stick fehlt"),
                tr("Die Bilder gehören euch und ihr nehmt sie auf dem Stick mit. Ohne ihn macht "
                   "die Box keine Aufnahmen. Steckt den Stick an, dann geht es sofort weiter."))
    if usb.get("full"):
        return (tr("USB-Stick ist voll"),
                tr("Alle Bilder bis jetzt sind darauf, für weitere ist kein Platz mehr. Steckt "
                   "einen leeren Stick an, dann geht es sofort weiter."))
    return None


def explained(what: str, stops: float | None, when: str) -> str:
    """The reason in whole sentences, for whoever has to decide."""
    if what == "lamp":
        return tr("Ohne sie werden die Fotos zu dunkel. Schau nach, ob sie an ist und Strom hat. "
                  "Bleibt sie aus, kann die Box ohne sie neu einmessen.")
    if what == "blurred":
        return tr("In den letzten Fotos ist nichts richtig scharf. Wisch zuerst die Linse mit "
                  "einem weichen Tuch ab. Hilft das nicht, stell dich an den Platz der Gäste, halt "
                  "ein Blatt mit Text vor dich und miss neu ein.")
    if what == "yellow":
        return tr("Das Licht ist gelber als beim Einmessen {when}. Meistens ist dann das "
                  "Tageslicht weg. Stell dich an den Platz der Gäste und miss neu ein, dann "
                  "stimmen die Farben wieder.", when=when)
    if what == "blue":
        return tr("Das Licht ist blauer als beim Einmessen {when}. Meistens ist dann Tageslicht "
                  "dazugekommen. Stell dich an den Platz der Gäste und miss neu ein, dann "
                  "stimmen die Farben wieder.", when=when)
    share = 2 ** (stops or 0.0)
    if what == "dark":
        return tr("Die Fotos bekommen nur noch etwa {percent} Prozent vom Licht beim Einmessen "
                  "{when}. Stell dich an den Platz der Gäste und miss neu ein, dann passt die "
                  "Helligkeit wieder.", percent=max(5, round(share * 20) * 5), when=when)
    return tr("Die Fotos bekommen etwa {times}-mal so viel Licht wie beim Einmessen {when}. "
              "Stell dich an den Platz der Gäste und miss neu ein, dann passt die Helligkeit "
              "wieder.", times=decimal(f"{share:.1f}"), when=when)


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
        return (tr(words.card), tr(words.todo)) if words else ("", "")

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
