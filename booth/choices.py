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
colour or size, another place on the sheet. A script face suits a wedding
sheet and looks wrong on the disco, and the Christmas sheet may say something
the birthday one does not. What a choice does not say, it takes from the
event, so a host who does not care writes the text once.

A scene takes the words from the event but not their look. White capitals
belong to the television and golden script to the birthday wall; the face
picked for the plain sheets would spoil both.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field, fields
from typing import Any

from .captions import Style, Words, capitals_tall
from .language import tr
from .layouts import Layout, build_layouts
from .overlays import BACKGROUNDS
from .scenes import build_scenes

log = logging.getLogger(__name__)

#: Which arrangement an old configuration meant when it named only a
#: background. Released arrangements become one choice each.
_FALLBACK_LAYOUT = "grid4"


ALIGNMENTS = ("left", "center", "right")
#: Where a caption starts out on a scene that has no place for one.
ADDED_AREA = (0.2, 0.80, 0.6, 0.13)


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
    align: str | None = None
    #: Moved away from its place, in fractions of the sheet.
    dx: float | None = None
    dy: float | None = None
    #: False takes the caption off a template that has one, True puts one on
    #: a scene that comes without.
    shown: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)
                if getattr(self, f.name) is not None}

    @classmethod
    def from_dict(cls, raw: Any) -> "Caption":
        if not isinstance(raw, dict):
            return cls()

        def number(name: str) -> float | None:
            try:
                return float(raw[name]) if raw.get(name) not in (None, "") else None
            except (TypeError, ValueError):
                return None

        def words(name: str) -> str | None:
            return None if raw.get(name) is None else str(raw[name])

        def moved(name: str) -> float | None:
            way = number(name)
            return None if way is None else max(-1.0, min(1.0, round(way, 4))) or None

        align = words("align")
        # There is no such thing as an empty font, so that one means none.
        return cls(font=words("font") or None, colour=words("colour"),
                   size_mm=None if number("size_mm") is None
                   else max(0.5, min(60.0, number("size_mm"))),
                   title=words("title"), subtitle=words("subtitle"),
                   align=align if align in ALIGNMENTS else None,
                   dx=moved("dx"), dy=moved("dy"),
                   shown=None if raw.get("shown") is None else bool(raw["shown"]))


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
        return tr(str(entry["name"])) if entry.get("name") else self.design

    def groups(self) -> list[str]:
        """The occasions this one is meant for."""
        if self.scene:
            scene = build_scenes().get(self.scene)
            return list(scene.groups) if scene else []
        return list((BACKGROUNDS.get(self.design) or {}).get("groups") or [])

    def template(self, settings) -> Layout | None:
        """Its arrangement. Large letters and many lines leave the pictures less room."""
        if self.scene:
            return build_scenes().get(self.scene)
        return build_layouts(self.style(settings).size_mm,
                             capitals_tall(*self.texts(settings))).get(self.layout)

    def texts(self, settings) -> tuple[str, str]:
        """The large text and the small one, its own or those of the event."""
        own = self.caption
        return (settings.event_title if own.title is None else own.title,
                settings.event_subtitle if own.subtitle is None else own.subtitle)

    def style(self, settings) -> Style:
        """The look of the caption, taken from the event or the scene where this
        entry is silent."""
        own = self.caption
        way = {"dx": own.dx or 0.0, "dy": own.dy or 0.0}
        if not self.scene:
            return Style(
                font=own.font or settings.caption_font,
                colour=settings.caption_colour if own.colour is None else own.colour,
                size_mm=float(settings.caption_size_mm if own.size_mm is None else own.size_mm),
                align=own.align or settings.caption_align, **way)
        scene = build_scenes().get(self.scene)
        text = ((scene.look or {}).get("text") or {}) if scene else {}
        # Letters in a colour of the host's lose the shadow that was made for
        # the others: a pale seam around dark letters is a stain around pale ones.
        shadow = None if own.colour else text.get("shadow")
        return Style(
            font=own.font or text.get("font") or settings.caption_font,
            small_font="" if own.font else text.get("small_font") or "",
            colour=own.colour or text.get("colour") or "",
            size_mm=float(own.size_mm or text.get("size") or 4.5),
            align=own.align or text.get("align") or "center",
            stand=text.get("stand") or "middle",
            capitals=bool(text.get("capitals")), one_line=bool(text.get("one_line")),
            shadow=tuple(shadow) if shadow else None,
            plate=tuple(text["plate"]) if text.get("plate") else None, wash=False,
            # The place of a scene's text suits the size it came with. Whoever
            # wants it larger sees what it covers.
            free=own.size_mm is not None, **way)

    def words(self, settings) -> Words:
        """Everything about the caption: what it says, how, and where."""
        own, template = self.caption, self.template(settings)
        area = template.text_area if template else None
        box = (area.x, area.y, area.w, area.h) if area else None
        if own.shown is False:
            box = None
        elif own.shown and box is None and self.scene:
            box = ADDED_AREA
        flush = None
        if box and not self.scene and area.y >= max(f.y + f.h for f in template.frames):
            flush = (min(f.x for f in template.frames),
                     max(f.x + f.w for f in template.frames))
        return Words(*self.texts(settings), self.style(settings), box, flush)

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
