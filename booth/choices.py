"""What a guest may pick on the start screen.

Until now the box held two separate settings: which arrangements were
released (`enabled_layouts`) and one background for all of them. That is a
matrix, every design with every arrangement, and it breaks on the first
motif that is a scene. A retro television has one opening, in its screen;
there is no television with four screens, and the table of instant photos
does not exist with a single picture. For a scene the picture and the
arrangement are the same object.

So the unit is no longer "arrangement" but **choice**: one finished thing a
guest can tap. It comes about in one of two ways.

    design + layout   a background, free to combine with any arrangement
    scene             brings its own arrangement and cannot be combined

A host may release as many as wanted, mixed: the television with one
picture, the instant photos with four, a Christmas design with four and a
plain one with one, all at the same time. Three different three-picture
strips with three different backgrounds are no special case either.

Each choice may also carry its own caption style. A script face suits the
hanging frames and would look wrong on the television, and before this the
font was one setting for the whole event. What a choice does not say, it
inherits from the event, so a host who does not care sets it once.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any

from .layouts import build_layouts
from .overlays import BACKGROUNDS

log = logging.getLogger(__name__)

#: Which arrangement an old configuration meant when it named only a
#: background. Released arrangements become one choice each.
_FALLBACK_LAYOUT = "grid4"


@dataclass(frozen=True)
class Caption:
    """A caption style. An empty field means "whatever the event says"."""

    font: str = ""
    colour: str = ""
    size_mm: float | None = None

    def to_dict(self) -> dict[str, Any]:
        raus: dict[str, Any] = {}
        if self.font:
            raus["font"] = self.font
        if self.colour:
            raus["colour"] = self.colour
        if self.size_mm is not None:
            raus["size_mm"] = self.size_mm
        return raus

    @classmethod
    def from_dict(cls, roh: Any) -> "Caption":
        if not isinstance(roh, dict):
            return cls()
        groesse = roh.get("size_mm")
        try:
            groesse = float(groesse) if groesse not in (None, "") else None
        except (TypeError, ValueError):
            groesse = None
        return cls(font=str(roh.get("font") or ""),
                   colour=str(roh.get("colour") or ""),
                   size_mm=groesse)


@dataclass(frozen=True)
class Choice:
    """One entry in the guests' menu."""

    layout: str
    design: str = ""
    scene: str = ""
    caption: Caption = field(default_factory=Caption)

    @property
    def id(self) -> str:
        """Stable and readable, so a config file stays something a person can
        edit. Derived rather than stored: an invented number would change
        every time the host reorders the list.

        The caption goes into it when there is one, because the same design
        in the same arrangement twice, once in a script face and once in a
        serif, is two entries a guest can tell apart and the box must too.
        """
        grund = f"scene:{self.scene}" if self.scene else f"{self.design}:{self.layout}"
        eigen = self.caption.to_dict()
        if not eigen:
            return grund
        roh = repr(sorted(eigen.items())).encode("utf-8")
        return f"{grund}#{hashlib.sha1(roh).hexdigest()[:6]}"

    @property
    def is_scene(self) -> bool:
        return bool(self.scene)

    def name(self) -> str:
        if self.scene:
            return self.scene
        eintrag = BACKGROUNDS.get(self.design) or {}
        return str(eintrag.get("name") or self.design)

    def style(self, settings) -> tuple[str, str, float]:
        """Font, colour and size for this entry, event values where it is silent."""
        return (self.caption.font or settings.caption_font,
                self.caption.colour or settings.caption_colour,
                self.caption.size_mm if self.caption.size_mm is not None
                else float(settings.caption_size_mm))

    def to_dict(self) -> dict[str, Any]:
        raus: dict[str, Any] = {}
        if self.scene:
            raus["scene"] = self.scene
        else:
            raus["design"] = self.design
            raus["layout"] = self.layout
        beschriftung = self.caption.to_dict()
        if beschriftung:
            raus["caption"] = beschriftung
        return raus


def _layout_ids() -> set[str]:
    return set(build_layouts(4.5).keys())


def from_config(roh: Any, bekannte: set[str] | None = None) -> list[Choice]:
    """Read the stored list, dropping entries that name something gone.

    A design removed from the build, or an arrangement renamed, must not
    stop the booth from starting: the entry is logged and skipped.
    """
    bekannte = _layout_ids() if bekannte is None else bekannte
    raus: list[Choice] = []
    for eintrag in roh or []:
        if not isinstance(eintrag, dict):
            continue
        szene = str(eintrag.get("scene") or "").strip()
        if szene:
            # The arrangement of a scene comes from the scene itself. Until
            # scenes exist it is carried along and otherwise left alone.
            raus.append(Choice(layout="", scene=szene,
                               caption=Caption.from_dict(eintrag.get("caption"))))
            continue
        design = str(eintrag.get("design") or "").strip()
        layout = str(eintrag.get("layout") or "").strip()
        if layout not in bekannte:
            log.warning("Choice names an unknown layout %r, skipped", layout)
            continue
        if design and design not in BACKGROUNDS:
            log.warning("Choice names an unknown design %r, skipped", design)
            continue
        raus.append(Choice(layout=layout, design=design,
                           caption=Caption.from_dict(eintrag.get("caption"))))
    return raus


def migrate(enabled_layouts: list[str], background: str,
            bekannte: set[str] | None = None) -> list[Choice]:
    """The old two settings, read as the new list.

    Every released arrangement becomes one choice on the configured
    background. A box that is updated therefore offers its guests exactly
    what it offered before, without anybody opening the settings.
    """
    bekannte = _layout_ids() if bekannte is None else bekannte
    grund = background if background in BACKGROUNDS else ""
    raus = [Choice(layout=lay, design=grund)
            for lay in (enabled_layouts or []) if lay in bekannte]
    if not raus:
        fallback = _FALLBACK_LAYOUT if _FALLBACK_LAYOUT in bekannte else sorted(bekannte)[0]
        raus = [Choice(layout=fallback, design=grund)]
    return raus


def resolve(settings, bekannte: set[str] | None = None) -> list[Choice]:
    """What this box offers, whichever way its settings are written."""
    gespeichert = from_config(getattr(settings, "guest_choices", None), bekannte)
    if gespeichert:
        return gespeichert
    return migrate(list(getattr(settings, "enabled_layouts", []) or []),
                   str(getattr(settings, "background_style", "") or ""), bekannte)
