"""Switching the booth off: the question before it, and the farewell after.

The computer has no power button. After a shutdown the only way back is
pulling the plug and putting it in again, so both screens say that.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from . import theme
from .controls import ConfirmOverlay, label


def ask(confirm: ConfirmOverlay, switch_off: Callable[[], None]) -> None:
    confirm.ask(
        "Box ausschalten",
        "Fährt das System sauber herunter. Das dauert etwa 30 Sekunden. Erst wenn der "
        "Bildschirm dunkel ist, darfst du den Strom trennen, vorher nicht. Zum "
        "Einschalten steckst du die Box einfach wieder an, einen Einschaltknopf hat "
        "sie nicht.",
        "Herunterfahren", switch_off)


def goodbye(parent: QWidget) -> None:
    """Full screen, for as long as the screen is still on."""
    screen = QWidget(parent)
    screen.setGeometry(0, 0, theme.STAGE_W, theme.STAGE_H)
    screen.setStyleSheet(f"background: {theme.INK.name()};")
    box = QVBoxLayout(screen)
    box.setAlignment(Qt.AlignmentFlag.AlignCenter)
    large = label("Die Box fährt herunter", "h1")
    large.setStyleSheet(f"font-size: 64px; font-weight: 700; color: {theme.BONE.name()};")
    large.setAlignment(Qt.AlignmentFlag.AlignCenter)
    small = label("Das dauert etwa 30 Sekunden. Erst wenn der Bildschirm dunkel ist, "
                  "den Strom trennen, vorher nicht.\n"
                  "Zum Einschalten einfach wieder anstecken.", "sub", wrap=True)
    small.setStyleSheet(f"font-size: 30px; color: {theme.DIM.name()};")
    small.setAlignment(Qt.AlignmentFlag.AlignCenter)
    box.addWidget(large)
    box.addSpacing(24)
    box.addWidget(small)
    screen.show()
    screen.raise_()
    # Now, not at the next turn: whoever calls this is about to be busy.
    screen.repaint()
