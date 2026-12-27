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

Each choice may also carry a caption of its own: other words, another face,
colour or size. A script face suits a wedding sheet and looks wrong on the
disco, and the Christmas sheet may say something the birthday one does not.
What a choice does not say, it takes from the event, so a host who does not
care writes the text once.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field, fields
from typing import Any

from .layouts import build_layouts
from .overlays import BACKGROUNDS
from .scenes import build_scenes

log = logging.getLogger(__name__)

#: Which arrangement an old configuration meant when it named only a
#: background. Released arrangements become one choice each.
_FALLBACK_LAYOUT = "grid4"


@dataclass(frozen=True)
class Caption:
    """What one entry says for itself. None means "whatever the event says".

    An empty title is not the same as none: it is a sheet that carries no
    title, whatever stands on the others. The same goes for the colour,
    where empty means that it follows the background.
    """

    font: str | None = None
    colour: str | None = None
    size_mm: float | None = None
    title: str | None = None
    subtitle: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)
                if getattr(self, f.name) is not None}

    @classmethod
    def from_dict(cls, raw: Any) -> "Caption":
        if not isinstance(raw, dict):
            return cls()
        size = raw.get("size_mm")
        try:
            size = float(size) if size not in (None, "") else None
        except (TypeError, ValueError):
            size = None

        def words(name: str) -> str | None:
            return None if raw.get(name) is None else str(raw[name])

        # There is no such thing as an empty font, so that one means none.
        return cls(font=words("font") or None, colour=words("colour"), size_mm=size,
                   title=words("title"), subtitle=words("subtitle"))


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
        base = f"scene:{self.scene}" if self.scene else f"{self.design}:{self.layout}"
        own = self.caption.to_dict()
        if not own:
            return base
        raw = repr(sorted(own.items())).encode("utf-8")
        return f"{base}#{hashlib.sha1(raw).hexdigest()[:6]}"

    @property
    def is_scene(self) -> bool:
        return bool(self.scene)

    def name(self) -> str:
        if self.scene:
            szene = build_scenes().get(self.scene)
            return szene.name if szene else self.scene
        entry = BACKGROUNDS.get(self.design) or {}
        return str(entry.get("name") or self.design)

    def style(self, settings) -> tuple[str, str, float]:
        """Font, colour and size for this entry, event values where it is silent."""
        own = self.caption
        return (own.font or settings.caption_font,
                settings.caption_colour if own.colour is None else own.colour,
                float(settings.caption_size_mm if own.size_mm is None else own.size_mm))

    def words(self, settings) -> tuple[str, str]:
        """Title and second line of this entry, the event's where it has none."""
        own = self.caption
        return (settings.event_title if own.title is None else own.title,
                settings.event_subtitle if own.subtitle is None else own.subtitle)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.scene:
            out["scene"] = self.scene
        else:
            out["design"] = self.design
            out["layout"] = self.layout
        caption = self.caption.to_dict()
        if caption:
            out["caption"] = caption
        return out


def _layout_ids() -> set[str]:
    return set(build_layouts(4.5).keys())


def from_config(raw: Any, known: set[str] | None = None) -> list[Choice]:
    """Read the stored list, dropping entries that name something gone.

    A design removed from the build, or an arrangement renamed, must not
    stop the booth from starting: the entry is logged and skipped.
    """
    known = _layout_ids() if known is None else known
    out: list[Choice] = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        scene_id = str(entry.get("scene") or "").strip()
        if scene_id:
            # The arrangement of a scene comes from the scene itself, so no
            # layout is stored. A scene that is gone is skipped like any
            # other missing name: the box has to start regardless.
            if scene_id not in build_scenes():
                log.warning("Choice names an unknown scene %r, skipped", scene_id)
                continue
            out.append(Choice(layout="", scene=scene_id,
                               caption=Caption.from_dict(entry.get("caption"))))
            continue
        design = str(entry.get("design") or "").strip()
        layout = str(entry.get("layout") or "").strip()
        if layout not in known:
            log.warning("Choice names an unknown layout %r, skipped", layout)
            continue
        if design and design not in BACKGROUNDS:
            log.warning("Choice names an unknown design %r, skipped", design)
            continue
        out.append(Choice(layout=layout, design=design,
                           caption=Caption.from_dict(entry.get("caption"))))
    return out


def migrate(enabled_layouts: list[str], background: str,
            known: set[str] | None = None) -> list[Choice]:
    """The old two settings, read as the new list.

    Every released arrangement becomes one choice on the configured
    background. A box that is updated therefore offers its guests exactly
    what it offered before, without anybody opening the settings.
    """
    known = _layout_ids() if known is None else known
    base = background if background in BACKGROUNDS else ""
    out = [Choice(layout=lay, design=base)
            for lay in (enabled_layouts or []) if lay in known]
    if not out:
        fallback = _FALLBACK_LAYOUT if _FALLBACK_LAYOUT in known else sorted(known)[0]
        out = [Choice(layout=fallback, design=base)]
    return out


def resolve(settings, known: set[str] | None = None) -> list[Choice]:
    """What this box offers, whichever way its settings are written."""
    stored = from_config(getattr(settings, "guest_choices", None), known)
    if stored:
        return stored
    return migrate(list(getattr(settings, "enabled_layouts", []) or []),
                   str(getattr(settings, "background_style", "") or ""), known)
