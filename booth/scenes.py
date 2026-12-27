"""Scenes: designs the photographs sit inside rather than on top of.

An ordinary design is a background. It is painted first, the pictures are
laid on it, and whatever the artwork had at that spot disappears underneath.
That is why the Christmas sheet never quite worked: the fir branches were
there, but the pictures and the caption covered them, and what came out of
the printer was a photograph with some greenery around the edge.

A scene is the other way round. The artwork is drawn with holes in it, the
pictures go behind, and the artwork is laid over the top. Everything the
artist put in front of an opening stays in front: ivy across the corner of a
screen, a fir branch over a polaroid. A television whose screen shows the
shot is one object, not two pictures stacked.

That is also why a scene cannot be combined with anything. A television has
one screen; there is no television with four. A scene therefore brings its
own arrangement, its own number of pictures and its own tilt per picture,
and the catalogue sorts it under that number like everything else.

The files are built by tools/build-scenes.py and read here. New scenes need
no code: artwork in, script run, scene appears.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path

from .layouts import CANVAS, Frame, Layout

log = logging.getLogger(__name__)

ASSETS = Path(__file__).resolve().parent / "assets" / "scenes"


def _one(path: Path) -> Layout | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("Scene %s is unreadable, skipped", path.name, exc_info=True)
        return None
    bild = ASSETS / str(raw.get("overlay") or "")
    if not bild.exists():
        log.warning("Scene %s names artwork that is missing: %s", path.name, bild.name)
        return None
    rahmen = []
    for f in raw.get("frames") or []:
        # Stored by its centre, because a tilted picture turns around its
        # centre and the corner it would otherwise be measured from moves.
        breite, hoehe = float(f["w"]), float(f["h"])
        rahmen.append(Frame(x=float(f["cx"]) - breite / 2, y=float(f["cy"]) - hoehe / 2,
                            w=breite, h=hoehe, angle=float(f.get("angle") or 0.0)))
    if len(rahmen) != int(raw.get("shots", 0)):
        log.warning("Scene %s promises %s pictures and has %d openings",
                    path.name, raw.get("shots"), len(rahmen))
        return None
    return Layout(id=str(raw["id"]), name=str(raw.get("name") or raw["id"]),
                  shots=len(rahmen), frames=rahmen, text_area=None, full_bleed=False,
                  canvas=CANVAS, background_colour=str(raw.get("colour") or "#FFFFFF"),
                  description=str(raw.get("description") or ""),
                  overlay=str(raw["overlay"]))


@lru_cache(maxsize=1)
def build_scenes() -> dict[str, Layout]:
    """Every scene this box has, by id. Read once and kept."""
    if not ASSETS.is_dir():
        return {}
    raus: dict[str, Layout] = {}
    for pfad in sorted(ASSETS.glob("*.json")):
        szene = _one(pfad)
        if szene is not None:
            raus[szene.id] = szene
    return raus


def overlay_path(scene_id: str) -> Path | None:
    szene = build_scenes().get(scene_id)
    return (ASSETS / szene.overlay) if szene and szene.overlay else None


def thumbnail(scene_id: str) -> Path | None:
    """The small version, for a tile. Falls back to the full one."""
    szene = build_scenes().get(scene_id)
    if szene is None:
        return None
    # PNG: the interface reads this one, and Qt on the booth has no WebP.
    klein = ASSETS / f"{scene_id}-small.png"
    return klein if klein.exists() else ASSETS / szene.overlay
