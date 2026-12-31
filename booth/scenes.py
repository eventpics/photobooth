"""Scenes: designs the photographs sit inside rather than on top of.

An ordinary design is a background. It is painted first, the pictures are
laid on it, and whatever the artwork had at that spot disappears underneath.

A scene is the other way round. The artwork is drawn with holes in it, the
pictures go behind, and the artwork is laid over the top. Everything the
artist put in front of an opening stays in front: a rose over the corner of
a print, a fir branch over an instant photo. The shadows that fall on a
photograph and the reflections on the glass before it are part of the
artwork too, and the photograph is bent to the opening. A television whose
screen shows the shot is one object, not two pictures stacked.

That is also why a scene cannot be combined with anything. A television has
one screen; there is no television with four. A scene therefore brings its
own arrangement, its own number of pictures and its own lettering, and the
catalogue sorts it under that number like everything else.

The files are built by tools/build-scenes.py and read here. New scenes need
no code: artwork in, script run, scene appears. A scene with a place for a
number becomes one template for every age it names.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from .language import current, tr
from .layouts import SCENE_CANVAS, Bend, Frame, Layout

log = logging.getLogger(__name__)

ASSETS = Path(__file__).resolve().parent / "assets" / "scenes"


def _frame(raw: dict[str, Any]) -> Frame:
    # Stored by its centre, because a tilted picture turns around its centre
    # and the corner it would otherwise be measured from moves.
    w, h, bend = float(raw["w"]), float(raw["h"]), raw["bend"]
    flat = bend["points"]
    return Frame(x=float(raw["cx"]) - w / 2, y=float(raw["cy"]) - h / 2, w=w, h=h,
                 angle=float(raw.get("angle") or 0.0),
                 bend=Bend(box=tuple(bend["box"]), grid=tuple(bend["grid"]),
                           points=list(zip(flat[::2], flat[1::2]))))


def _read(path: Path) -> list[Layout]:
    """The templates one file describes. One, or one for every age."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    look = {k: raw[k] for k in ("photo", "glow", "mirror", "text", "number") if raw.get(k)}
    art = [f"{raw['overlay']}-{size}" for size in ("2400.webp", "900.webp", "small.png")]
    for name in (*art, look.get("glow"), (look.get("mirror") or {}).get("map")):
        if name and not (ASSETS / name).exists():
            raise ValueError(f"{name} is missing")
    frames = [_frame(f) for f in raw["frames"]]
    if len(frames) != int(raw["shots"]):
        raise ValueError(f"promises {raw['shots']} pictures and has {len(frames)} openings")
    text = (look.get("text") or {}).get("box")

    def one(scene_id: str, value: int | None) -> Layout:
        def said(what: str) -> str:
            return tr(str(raw.get(what) or ""), n=value)

        own = dict(look)
        if value is not None:
            own["number"] = {**look["number"], "value": value}
        return Layout(id=scene_id, name=said("name"), shots=len(frames), frames=frames,
                      text_area=Frame(*text) if text else None, canvas=SCENE_CANVAS,
                      background_colour=str(raw.get("colour") or "#FFFFFF"),
                      description=said("description"), overlay=str(raw["overlay"]), look=own,
                      groups=list(raw.get("groups") or []), order=int(raw.get("order") or 0))

    if raw.get("ages"):
        return [one(f"{raw['id']}-{age}", int(age)) for age in raw["ages"]]
    return [one(str(raw["id"]), None)]


def build_scenes() -> dict[str, Layout]:
    """Every scene this box has, by id. Read once for a language and kept."""
    return _all_of_them(current())


@lru_cache(maxsize=1)
def _all_of_them(_language: str) -> dict[str, Layout]:
    if not ASSETS.is_dir():
        return {}
    found: list[Layout] = []
    for path in sorted(ASSETS.glob("*.json")):
        try:
            found += _read(path)
        except Exception:  # noqa: BLE001 - one bad file must not stop the box
            log.warning("Scene %s is unusable, skipped", path.name, exc_info=True)
    return {scene.id: scene for scene in sorted(found, key=lambda s: s.order)}


def thumbnail(scene_id: str, cache: Path) -> Path | None:
    """The small version for a tile, with grey places where the pictures go.

    PNG: the interface reads this one, and Qt on the booth has no WebP. A
    number is painted in on first use, that saves three dozen files.
    """
    scene = build_scenes().get(scene_id)
    if scene is None:
        return None
    small = ASSETS / f"{scene.overlay}-small.png"
    number = (scene.look or {}).get("number")
    if not number:
        return small
    target = cache / f"scene-{scene_id}-small.png"
    if not target.exists() or target.stat().st_mtime < small.stat().st_mtime:
        from PIL import Image  # noqa: PLC0415

        from .overlays import save_atomic  # noqa: PLC0415
        from .scene_paint import put_number  # noqa: PLC0415

        with Image.open(small) as raw:
            picture = raw.convert("RGBA")
        put_number(picture, number)
        cache.mkdir(parents=True, exist_ok=True)
        save_atomic(picture.convert("RGB"), target)
    return target
