"""The backgrounds a host can choose, and the faces for the lettering.

A background fills the sheet and shows in the gaps between the pictures. How
the lettering is set is in captions.py, and the designs a photograph sits
inside of are in scenes.py.
"""

from __future__ import annotations

import logging
import os
import threading
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from .language import mark

log = logging.getLogger(__name__)

#: The occasions, in the order the settings page shows them. A design may be
#: filed under several; the first one is where it stands when nothing is
#: picked out.
GROUPS = [mark("Hochzeit"), mark("Geburtstag"), mark("Runde Geburtstage"),
          mark("Weihnachten"), mark("Silvester"), mark("Party"), mark("Schlicht")]

#: Every sheet the box offers. "art" is a picture file laid over "base",
#: the colour underneath; a sheet without art is that colour and nothing
#: else. "groups" are the occasions the settings page files it under.
BACKGROUNDS = {
    "weiss":      {"name": mark("Weiß"),       "base": (255, 255, 255), "groups": ["Schlicht"]},
    "creme":      {"name": mark("Creme"),      "base": (248, 243, 232), "groups": ["Schlicht"]},
    "sand":       {"name": mark("Sand"),       "base": (229, 212, 180), "groups": ["Schlicht"]},
    "rose":       {"name": mark("Altrosa"),    "base": (245, 232, 230), "groups": ["Schlicht"]},
    "eukalyptus": {"name": mark("Eukalyptus"), "base": (231, 238, 231), "groups": ["Schlicht"]},
    "anthrazit":  {"name": mark("Anthrazit"),  "base": (34, 32, 29),    "groups": ["Schlicht"]},
    "schwarz":    {"name": mark("Schwarz"),    "base": (16, 16, 16),    "groups": ["Schlicht"]},
    # The watercolour designs from the photo challenge editor, so a booth print
    # and the printed challenge cards of the same wedding look related.
    "botanical-full":  {"name": mark("Botanisch, rundum"), "base": (253, 252, 249),
                        "art": "botanical-full.webp", "groups": ["Hochzeit"]},
    "botanical-soft":  {"name": mark("Botanisch, zart"),   "base": (253, 252, 249),
                        "art": "botanical-soft.webp", "groups": ["Hochzeit"]},
    "botanical-sides": {"name": mark("Botanisch, seitlich"), "base": (253, 252, 249),
                        "art": "botanical-sides.webp", "groups": ["Hochzeit"]},
    # Painted borders for the occasions a rented booth is hired for. Each
    # one keeps its middle clear: that is where the pictures are mounted,
    # and anything underneath them is thrown away.
    "christmas-snow":    {"name": mark("Schneeflocken"), "base": (241, 249, 252),
                          "art": "christmas-snow.webp", "groups": ["Weihnachten"]},
    "christmas-fir":     {"name": mark("Tannenzweige"), "base": (253, 249, 239),
                          "art": "christmas-fir.webp", "groups": ["Weihnachten"]},
    "christmas-stars":   {"name": mark("Sternennacht"), "base": (21, 35, 61),
                          "art": "christmas-stars.webp", "groups": ["Weihnachten"]},
    "christmas-baubles": {"name": mark("Christbaumkugeln"), "base": (251, 244, 232),
                          "art": "christmas-baubles.webp", "groups": ["Weihnachten"]},
    "birthday-confetti": {"name": mark("Konfetti"), "base": (251, 247, 241),
                          "art": "birthday-confetti.webp", "groups": ["Geburtstag"]},
    "birthday-balloons": {"name": mark("Luftballons"), "base": (253, 242, 239),
                          "art": "birthday-balloons.webp", "groups": ["Geburtstag"]},
    "birthday-bunting":  {"name": mark("Wimpelkette"), "base": (252, 250, 245),
                          "art": "birthday-bunting.webp", "groups": ["Geburtstag"]},
    "birthday-stars":    {"name": mark("Goldene Sterne"), "base": (254, 252, 241),
                          "art": "birthday-stars.webp", "groups": ["Geburtstag"]},
    "theme-disco":       {"name": mark("Disco"), "base": (16, 7, 25),
                          "art": "theme-disco.webp", "groups": ["Party"]},
    "theme-casino":      {"name": mark("Casino"), "base": (29, 76, 54),
                          "art": "theme-casino.webp", "groups": ["Party"]},
    "theme-tropical":    {"name": mark("Tropisch"), "base": (234, 245, 236),
                          "art": "theme-tropical.webp", "groups": ["Party"]},
    "theme-fireworks":   {"name": mark("Silvester"), "base": (39, 40, 45),
                          "art": "theme-fireworks.webp", "groups": ["Silvester"]},
}

ASSET_DIR = Path(__file__).resolve().parent / "assets" / "backgrounds"

#: The largest sheet a small copy of the artwork still serves, and the size
#: those copies have: exactly the preview the settings page draws, see
#: backend.PREVIEW_W. The themed designs are stored at the full 3600x2400 of
#: the printed sheet, and decoding one of those costs the booth about three
#: quarters of a second. Nothing on the screen is anywhere near that big, so
#: a second file named "<stem>-small.webp" sits beside each of them and the
#: previews and thumbnails read that one. At this exact size the sheet is
#: not even scaled: the file is the canvas.
SMALL_MAX = (900, 600)


def _art_file(spec: dict, size: tuple[int, int]) -> Path | None:
    """The artwork to read for this canvas, the small copy where it serves."""
    name = spec.get("art")
    if not name:
        return None
    voll = ASSET_DIR / name
    if size[0] <= SMALL_MAX[0] and size[1] <= SMALL_MAX[1]:
        klein = voll.with_name(f"{voll.stem}-small{voll.suffix}")
        if klein.exists():
            return klein
    return voll


#: What a host can choose for the caption, ordered from festive to plain.
#:
#: Every entry lists candidate files: the Raspberry Pi first, then the places a
#: development Mac keeps its equivalents. The URW and GFS families come with
#: Debian's ghostscript and font packages, so nothing has to be shipped or
#: downloaded - and they are the classic book faces, which is exactly what an
#: invitation or a print for a wedding wants.
FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
FONTS = {
    "inter": {
        "name": mark("Inter, klar"),
        "files": [str(FONT_DIR / "Inter_18pt-Regular.ttf")],
        "bold":  [str(FONT_DIR / "Inter_18pt-Bold.ttf")],
    },
    "script": {
        "name": mark("Kalligrafie"),
        "files": ["/usr/share/fonts/opentype/urw-base35/Z003-MediumItalic.otf",
                  "/System/Library/Fonts/Supplemental/Snell Roundhand.ttc",
                  "/System/Library/Fonts/Supplemental/Apple Chancery.ttf"],
    },
    "palatino_italic": {
        "name": mark("Palatino, kursiv"),
        "files": ["/usr/share/fonts/opentype/urw-base35/P052-Italic.otf",
                  "/System/Library/Fonts/Supplemental/Palatino.ttc"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/P052-BoldItalic.otf"],
    },
    "palatino": {
        "name": mark("Palatino, warm"),
        "files": ["/usr/share/fonts/opentype/urw-base35/P052-Roman.otf",
                  "/System/Library/Fonts/Supplemental/Palatino.ttc"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/P052-Bold.otf"],
    },
    "century": {
        "name": mark("Schulbuch-Antiqua"),
        "files": ["/usr/share/fonts/opentype/urw-base35/C059-Roman.otf"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/C059-Bold.otf"],
    },
    "bookman": {
        "name": mark("Bookman, kräftig"),
        "files": ["/usr/share/fonts/opentype/urw-base35/URWBookman-Light.otf"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/URWBookman-Demi.otf"],
    },
    "times": {
        "name": mark("Times"),
        "files": ["/usr/share/fonts/opentype/urw-base35/NimbusRoman-Regular.otf",
                  "/System/Library/Fonts/Times.ttc"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/NimbusRoman-Bold.otf"],
    },
    "serif": {
        "name": mark("Serifen"),
        "files": ["DejaVuSerif.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
                  "/System/Library/Fonts/Supplemental/Georgia.ttf"],
        "bold":  ["DejaVuSerif-Bold.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
                  "/System/Library/Fonts/Supplemental/Georgia Bold.ttf"],
    },
    "gothic": {
        "name": mark("Geometrisch"),
        "files": ["/usr/share/fonts/opentype/urw-base35/URWGothic-Book.otf",
                  "/System/Library/Fonts/Supplemental/Futura.ttc"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/URWGothic-Demi.otf"],
    },
    "nunito": {
        "name": mark("Modern, leicht"),
        "files": ["/usr/share/fonts/truetype/nunito-sans/"
                  "NunitoSans-VariableFont_YTLC,opsz,wdth,wght.ttf",
                  "/System/Library/Fonts/Supplemental/Avenir Next.ttc"],
    },
    "sans": {
        "name": mark("Serifenlos"),
        "files": ["DejaVuSans.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                  "/System/Library/Fonts/Supplemental/Arial.ttf"],
        "bold":  ["DejaVuSans-Bold.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                  "/System/Library/Fonts/Supplemental/Arial Bold.ttf"],
    },
    "mono": {
        "name": mark("Schreibmaschine"),
        "files": ["DejaVuSansMono.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
                  "/System/Library/Fonts/Menlo.ttc"],
    },
}

@lru_cache(maxsize=64)
def _font_file(style: str, bold: bool) -> str:
    """The first file of a family that this machine really has.

    A calligraphic face has a single weight. Asking for bold there would fall
    back to a completely different typeface, so the regular cut is used and
    the title simply comes out larger than the line below it.
    """
    from PIL import ImageFont  # noqa: PLC0415

    spec = FONTS.get(style) or FONTS["serif"]
    for name in [*((spec.get("bold") or []) if bold else []), *(spec.get("files") or [])]:
        try:
            # With its folder. A bare name would be searched for every time.
            return str(ImageFont.truetype(name, 20).path)
        except OSError:
            continue
    # Always there: it lies in this repository.
    return str(FONT_DIR / f"Inter_18pt-{'Bold' if bold else 'Regular'}.ttf")


@lru_cache(maxsize=4)
def _font_data(path: str) -> bytes:
    """A font, whole and from memory.

    Given the name of the file, Pillow gets it off the card bit by bit while it
    draws, and while it waits for one no other thread gets a turn. The screen
    stood still for as long.
    """
    return Path(path).read_bytes()


def _named_font(style: str, size: int, bold: bool):
    """The chosen face, in its bold cut when the family has one."""
    from PIL import ImageFont  # noqa: PLC0415

    return ImageFont.truetype(BytesIO(_font_data(_font_file(style, bold))), size)


def save_atomic(image, target: Path, **options) -> None:
    """Write the picture beside its place, then move it there.

    Saved straight to its name, a sheet is readable while it is still being
    written, and whoever looked for it a tenth of a second later got half a
    file: an empty picture on the guest screen, or a photograph that could
    not be put together. A move within one directory cannot be seen half
    done. The thread is part of the name, because two of them may well draw
    the same sheet at the same time.
    """
    part = target.with_name(f".{target.stem}.{threading.get_ident():x}.part{target.suffix}")
    try:
        image.save(part, **options)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)


def build_background(size: tuple[int, int], style: str, target: Path) -> Path:
    """The sheet behind the pictures: a plain colour, or a watercolour design.

    No drawn border any more - a frame belongs to the design, not to every
    background by default.
    """
    from PIL import Image  # noqa: PLC0415

    spec = BACKGROUNDS.get(style, BACKGROUNDS["creme"])

    # The sheet behind the pictures depends on nothing but style and size, yet
    # it was redrawn and written to the card for every single preview - by far
    # the most expensive part of composing a layout. Reuse it when it is still
    # current, and treat this file as newer than both the artwork and the
    # palette in this module.
    if target.exists():
        try:
            sources = [Path(__file__).resolve()]
            kunst = _art_file(spec, size)
            if kunst is not None:
                sources.append(kunst)
            newest = max(p.stat().st_mtime for p in sources if p.exists())
            if target.stat().st_mtime >= newest:
                with Image.open(target) as done:
                    if done.size == tuple(size):
                        return target
        except (OSError, ValueError):
            pass          # an unreadable leftover is simply drawn again

    image = Image.new("RGB", size, spec["base"])

    art_path = _art_file(spec, size)
    if art_path is not None:
        if art_path.exists():
            with Image.open(art_path) as raw:
                art = raw.convert("RGBA")
                if art.size != size:
                    # Cover the sheet: these designs carry their motif at the
                    # edges, so scaling to fit would leave bare strips exactly
                    # there. The themed artwork is stored at print size, so
                    # for the print this is skipped and only the previews
                    # pay for it.
                    scale = max(size[0] / art.width, size[1] / art.height)
                    art = art.resize((max(1, round(art.width * scale)),
                                      max(1, round(art.height * scale))), Image.LANCZOS)
                    left = (art.width - size[0]) // 2
                    top = (art.height - size[1]) // 2
                    art = art.crop((left, top, left + size[0], top + size[1]))
                image = Image.alpha_composite(image.convert("RGBA"), art).convert("RGB")
        else:
            log.warning("Background art %s missing", art_path)

    target.parent.mkdir(parents=True, exist_ok=True)
    # This PNG is an intermediate step, not a result: hunting for the smallest
    # possible file costs more time here than it saves on reading later.
    save_atomic(image, target, compress_level=1)
    return target
