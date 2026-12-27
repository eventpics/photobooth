"""Background, overlay and caption - the parts a host can style.

Three separate things, because they sit in different places:

  * background: fills the sheet and shows through the gaps between pictures
  * overlay:    a transparent PNG laid over everything, for borders or a logo
  * caption:    title and date, drawn into the text area the layout reserves

Until real designs are uploaded, plain defaults are generated so the mechanism
can be seen and the geometry checked.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

log = logging.getLogger(__name__)

#: Groups, in the order the settings page shows them. Plain colours first:
#: whoever knows what they want finds it without scrolling past a party.
GROUPS = ["Schlicht", "Botanisch", "Weihnachten", "Geburtstag", "Mottoparty"]

#: Every sheet the box offers. "art" is a picture file laid over "base",
#: the colour underneath; a sheet without art is that colour and nothing
#: else. "group" is the heading the settings page files it under.
BACKGROUNDS = {
    "weiss":      {"name": "Weiß",       "base": (255, 255, 255), "group": "Schlicht"},
    "creme":      {"name": "Creme",      "base": (248, 243, 232), "group": "Schlicht"},
    "sand":       {"name": "Sand",       "base": (229, 212, 180), "group": "Schlicht"},
    "rose":       {"name": "Altrosa",    "base": (245, 232, 230), "group": "Schlicht"},
    "eukalyptus": {"name": "Eukalyptus", "base": (231, 238, 231), "group": "Schlicht"},
    "anthrazit":  {"name": "Anthrazit",  "base": (34, 32, 29),    "group": "Schlicht"},
    "schwarz":    {"name": "Schwarz",    "base": (16, 16, 16),    "group": "Schlicht"},
    # The watercolour designs from the photo challenge editor, so a booth print
    # and the printed challenge cards of the same wedding look related.
    "botanical-full":  {"name": "Botanisch, rundum", "base": (253, 252, 249),
                        "art": "botanical-full.webp", "group": "Botanisch"},
    "botanical-soft":  {"name": "Botanisch, zart",   "base": (253, 252, 249),
                        "art": "botanical-soft.webp", "group": "Botanisch"},
    "botanical-sides": {"name": "Botanisch, seitlich", "base": (253, 252, 249),
                        "art": "botanical-sides.webp", "group": "Botanisch"},
    # Painted borders for the occasions a rented booth is hired for. Each
    # one keeps its middle clear: that is where the pictures are mounted,
    # and anything underneath them is thrown away.
    "christmas-snow":    {"name": "Schneeflocken", "base": (241, 249, 252),
                          "art": "christmas-snow.webp", "group": "Weihnachten"},
    "christmas-fir":     {"name": "Tannenzweige", "base": (253, 249, 239),
                          "art": "christmas-fir.webp", "group": "Weihnachten"},
    "christmas-stars":   {"name": "Sternennacht", "base": (21, 35, 61),
                          "art": "christmas-stars.webp", "group": "Weihnachten"},
    "christmas-baubles": {"name": "Christbaumkugeln", "base": (251, 244, 232),
                          "art": "christmas-baubles.webp", "group": "Weihnachten"},
    "birthday-confetti": {"name": "Konfetti", "base": (251, 247, 241),
                          "art": "birthday-confetti.webp", "group": "Geburtstag"},
    "birthday-balloons": {"name": "Luftballons", "base": (253, 242, 239),
                          "art": "birthday-balloons.webp", "group": "Geburtstag"},
    "birthday-bunting":  {"name": "Wimpelkette", "base": (252, 250, 245),
                          "art": "birthday-bunting.webp", "group": "Geburtstag"},
    "birthday-stars":    {"name": "Goldene Sterne", "base": (254, 252, 241),
                          "art": "birthday-stars.webp", "group": "Geburtstag"},
    "theme-disco":       {"name": "Disco", "base": (16, 7, 25),
                          "art": "theme-disco.webp", "group": "Mottoparty"},
    "theme-casino":      {"name": "Casino", "base": (29, 76, 54),
                          "art": "theme-casino.webp", "group": "Mottoparty"},
    "theme-tropical":    {"name": "Tropisch", "base": (234, 245, 236),
                          "art": "theme-tropical.webp", "group": "Mottoparty"},
    "theme-fireworks":   {"name": "Silvester", "base": (39, 40, 45),
                          "art": "theme-fireworks.webp", "group": "Mottoparty"},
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
FONTS = {
    "script": {
        "name": "Kalligrafie",
        "files": ["/usr/share/fonts/opentype/urw-base35/Z003-MediumItalic.otf",
                  "/System/Library/Fonts/Supplemental/Snell Roundhand.ttc",
                  "/System/Library/Fonts/Supplemental/Apple Chancery.ttf"],
    },
    "palatino_italic": {
        "name": "Palatino, kursiv",
        "files": ["/usr/share/fonts/opentype/urw-base35/P052-Italic.otf",
                  "/System/Library/Fonts/Supplemental/Palatino.ttc"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/P052-BoldItalic.otf"],
    },
    "palatino": {
        "name": "Palatino, warm",
        "files": ["/usr/share/fonts/opentype/urw-base35/P052-Roman.otf",
                  "/System/Library/Fonts/Supplemental/Palatino.ttc"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/P052-Bold.otf"],
    },
    "century": {
        "name": "Schulbuch-Antiqua",
        "files": ["/usr/share/fonts/opentype/urw-base35/C059-Roman.otf"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/C059-Bold.otf"],
    },
    "bookman": {
        "name": "Bookman, kräftig",
        "files": ["/usr/share/fonts/opentype/urw-base35/URWBookman-Light.otf"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/URWBookman-Demi.otf"],
    },
    "times": {
        "name": "Times",
        "files": ["/usr/share/fonts/opentype/urw-base35/NimbusRoman-Regular.otf",
                  "/System/Library/Fonts/Times.ttc"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/NimbusRoman-Bold.otf"],
    },
    "serif": {
        "name": "Serifen",
        "files": ["DejaVuSerif.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
                  "/System/Library/Fonts/Supplemental/Georgia.ttf"],
        "bold":  ["DejaVuSerif-Bold.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
                  "/System/Library/Fonts/Supplemental/Georgia Bold.ttf"],
    },
    "gothic": {
        "name": "Geometrisch",
        "files": ["/usr/share/fonts/opentype/urw-base35/URWGothic-Book.otf",
                  "/System/Library/Fonts/Supplemental/Futura.ttc"],
        "bold":  ["/usr/share/fonts/opentype/urw-base35/URWGothic-Demi.otf"],
    },
    "nunito": {
        "name": "Modern, leicht",
        "files": ["/usr/share/fonts/truetype/nunito-sans/"
                  "NunitoSans-VariableFont_YTLC,opsz,wdth,wght.ttf",
                  "/System/Library/Fonts/Supplemental/Avenir Next.ttc"],
    },
    "sans": {
        "name": "Serifenlos",
        "files": ["DejaVuSans.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                  "/System/Library/Fonts/Supplemental/Arial.ttf"],
        "bold":  ["DejaVuSans-Bold.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                  "/System/Library/Fonts/Supplemental/Arial Bold.ttf"],
    },
    "mono": {
        "name": "Schreibmaschine",
        "files": ["DejaVuSansMono.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
                  "/System/Library/Fonts/Menlo.ttc"],
    },
}

def _named_font(style: str, size: int, bold: bool):
    """The chosen face, in its bold cut when the family has one.

    A calligraphic face has a single weight - asking for bold there would fall
    back to a completely different typeface, so the regular cut is used and the
    title simply comes out larger than the line below it.
    """
    from PIL import ImageFont  # noqa: PLC0415

    spec = FONTS.get(style) or FONTS["serif"]
    candidates = list(spec.get("bold") or []) if bold else []
    candidates += list(spec.get("files") or [])
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return _font(size, bold)


def _font(size: int, bold: bool = False):
    from PIL import ImageFont  # noqa: PLC0415

    for name in _FONT_CANDIDATES[bold]:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)   # Pillow 10.1 and newer
    except TypeError:
        log.warning("No scalable font found, caption will render tiny")
        return ImageFont.load_default()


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
            pass          # ein unlesbarer Zwischenstand wird einfach neu gebaut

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


def _size_for_cap_height(style: str, target_px: float, bold: bool) -> int:
    """The font size at which a capital letter is `target_px` tall.

    A font size names the em, not the letter. Setting 4.5 mm and getting 3.3 mm
    of visible letter is exactly the kind of number nobody can work with, so the
    size is calibrated against a real capital of the chosen face - which also
    keeps two different fonts at the same setting looking equally large.
    """
    probe = 100
    font = _named_font(style, probe, bold)
    box = font.getbbox("H")
    cap = box[3] - box[1]
    if cap <= 0:
        return max(8, round(target_px))
    return max(8, round(probe * target_px / cap))


def _calm_behind(canvas, box: tuple[float, float, float, float], photos=()) -> None:
    """Soften whatever the sheet has put behind the caption.

    A painted border usually runs along the bottom edge, which is exactly
    where the names go, and branches behind letters are hard to read. This
    lays a soft wash over that spot in the sheet's own tone, so the text sits
    on calm ground. The tone is the median of what is already there, not an
    average: scattered decoration does not shift a median, so on a plain
    background the wash is the same colour as the sheet and invisible, and
    on a busy one it quietly thins the pattern instead of drawing a box.

    It stops at the photographs. It reaches further than the letters do, and
    pictures standing close above the caption came out of the printer with a
    pale haze over their lower corners.
    """
    from PIL import Image, ImageChops, ImageDraw, ImageFilter  # noqa: PLC0415

    x, y, w, h = (round(v) for v in box)
    if w < 8 or h < 8:
        return
    rand = max(4, round(min(w, h) * 0.42))
    x0, y0 = max(0, x - rand), max(0, y - rand)
    x1, y1 = min(canvas.width, x + w + rand), min(canvas.height, y + h + rand)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return
    feld = canvas.crop((x0, y0, x1, y1)).convert("RGB")
    # The sheet and not the photographs: white where the wash may go.
    frei = Image.new("L", feld.size, 255)
    for fx, fy, fw, fh in photos:
        frei.paste(0, (fx - x0, fy - y0, fx + fw - x0, fy + fh - y0))
    # Nearest, not the default: averaging would mix the decoration into
    # every sample and there would be no clean sheet tone left to find.
    proben = [farbe for farbe, blatt in zip(feld.resize((40, 24), Image.NEAREST).getdata(),
                                            frei.resize((40, 24), Image.NEAREST).getdata())
              if blatt]
    if not proben:
        return
    proben.sort(key=lambda c: c[0] * 299 + c[1] * 587 + c[2] * 114)
    ton = proben[len(proben) // 2]
    maske = Image.new("L", feld.size, 0)
    ImageDraw.Draw(maske).rounded_rectangle(
        [rand, rand, feld.width - rand, feld.height - rand],
        radius=max(2, round(rand * 0.8)), fill=242)
    maske = ImageChops.darker(maske.filter(ImageFilter.GaussianBlur(rand * 0.6)), frei)
    canvas.paste(Image.new("RGB", feld.size, ton), (x0, y0), maske)


def draw_caption(canvas, area: tuple[int, int, int, int], title: str, subtitle: str,
                 font_style: str = "serif", colour: str = "",
                 size_mm: float = 4.5, dpi: float = 300.0, photos=()) -> None:
    """Set title and date inside the area the layout reserved for them.

    The size is the height of a capital letter in millimetres on the finished
    print, because that is the only figure a host can hold a ruler against. It
    used to be a percentage of a size derived from the height of the text area -
    so the same setting produced a 4 mm title on one layout and an 8 mm title on
    another, which nobody could have guessed.

    If the text will not fit its area, it is scaled down until it does: a
    caption that runs over the edge is worse than one a little smaller than
    asked for.

    photos are the boxes on the sheet that already hold a picture. Nothing
    is painted there.
    """
    from PIL import ImageDraw  # noqa: PLC0415

    x, y, w, h = area
    if w <= 0 or h <= 0:
        return
    draw = ImageDraw.Draw(canvas)

    def measure(title_size: int):
        title_font = _named_font(font_style, title_size, True)
        sub_font = _named_font(font_style, max(7, round(title_size * 0.55)), False)
        rows = [(text, font) for text, font in ((title, title_font), (subtitle, sub_font))
                if text]
        heights = [draw.textbbox((0, 0), text, font=font)[3] for text, font in rows]
        widths = [draw.textbbox((0, 0), text, font=font)[2] for text, font in rows]
        gap = round(title_size * 0.45)
        total = sum(heights) + gap * max(0, len(rows) - 1)
        return rows, heights, gap, total, (max(widths) if widths else 0)

    title_size = _size_for_cap_height(font_style, size_mm / 25.4 * dpi, True)
    rows, heights, gap, total, widest = measure(title_size)
    if not rows:
        return
    # Shrink to fit, in one step - the relationship is close enough to linear.
    if total > h or widest > w:
        shrink = min(h / total if total else 1.0, w / widest if widest else 1.0)
        title_size = max(8, int(title_size * shrink * 0.98))
        rows, heights, gap, total, widest = measure(title_size)

    cursor = y + (h - total) / 2
    _calm_behind(canvas, (x + (w - widest) / 2 - title_size * 0.8, cursor - title_size * 0.5,
                          widest + title_size * 1.6, total + title_size), photos)

    if colour:
        fill = tuple(int(colour.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    else:
        # No colour chosen: read the sheet underneath so the text keeps contrast
        # on a dark background as well as a light one.
        patch = canvas.crop((x, y, x + w, y + h)).resize((1, 1))
        r, g, b = patch.getpixel((0, 0))
        fill = (28, 22, 16) if (r * 299 + g * 587 + b * 114) / 1000 > 140 else (250, 246, 238)

    for (text, font), height in zip(rows, heights):
        box = draw.textbbox((0, 0), text, font=font)
        draw.text((x + (w - (box[2] - box[0])) / 2 - box[0], cursor - box[1]),
                  text, font=font, fill=fill)
        cursor += height + gap
