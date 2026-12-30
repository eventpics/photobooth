"""Names and date on the sheet: broken into lines, set, and moved about.

Everything about the lettering happens here and nowhere else. The printed
sheet, the preview in the settings and the text that hangs on the host's
finger while it is moved all come out of the same few functions, so none of
them can promise something the others do not keep.

Two texts make up a caption, a large one and a small one below it, and each
may have several lines. Lines come from the host, who can break them, and
from here: a name that is too long for its place is broken before it is made
smaller. The same words then fill a narrow and tall place as well as a wide
and flat one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from .overlays import _named_font

#: The paper, in millimetres. See layouts.PAPER_MM, which cannot be imported
#: here because that module needs this one.
PAPER_W_MM = 152.4
#: No letter comes closer to the edge of the paper than this. The printer
#: loses two to three millimetres on every side.
EDGE_MM = 5.0
#: Capitals of the small text, as a share of those of the large one. Less if
#: the small one has a face of its own, next to a script it looks larger.
SMALL, SMALL_OTHER = 0.55, 0.47
#: Distances in capitals: between two lines of the same text, and from the
#: foot of the large text to the head of the small one. Below the last line
#: comes the tail of a g.
STEP, GAP, TAIL = 1.75, 0.85, 0.3
#: What one more line costs. A line is broken when that lets the letters be
#: a good deal larger, not for two percent.
BREAK_COST = 0.88
MOST_LINES = 5


@dataclass(frozen=True)
class Style:
    """How a caption looks and where it stands."""

    font: str = "serif"
    #: Empty follows what lies underneath: dark on light, light on dark.
    colour: str = ""
    #: Height of a capital on the finished print.
    size_mm: float = 4.5
    align: str = "center"
    #: "bottom" stands on the foot of its place and grows upwards.
    stand: str = "middle"
    #: Moved away from its place, in fractions of the sheet.
    dx: float = 0.0
    dy: float = 0.0
    #: A face of its own for the small text, empty for the same.
    small_font: str = ""
    capitals: bool = False
    #: Both texts in one line, with a comma between them.
    one_line: bool = False
    #: Colour, right, down, softness (all in millimetres), strength.
    shadow: tuple | None = None
    #: A label behind the text: fill, line, thickness, air around the text,
    #: shadow, the last three in millimetres.
    plate: tuple | None = None
    #: Thin out the pattern behind the letters. For painted backgrounds, a
    #: scene keeps a calm spot of its own.
    wash: bool = True
    #: As large as asked for, even beyond its place. Without this the place is
    #: the limit, so that a long name never runs into a picture by itself.
    free: bool = False


@dataclass(frozen=True)
class Words:
    """What a sheet says, how, and in which box (fractions of the sheet)."""

    title: str = ""
    subtitle: str = ""
    style: Style = field(default_factory=Style)
    area: tuple[float, float, float, float] | None = None
    #: Left and right edge of the pictures above the text. Set to one side, it
    #: lines up with them and not with the end of its place.
    flush: tuple[float, float] | None = None

    @property
    def empty(self) -> bool:
        return self.area is None or not (self.title.strip() or self.subtitle.strip())


@dataclass
class Setting:
    """A caption with every line in its place, in pixels."""

    #: Text, face, left edge, foot of the letters.
    lines: list[tuple[str, Any, float, float]]
    #: Around all the letters.
    box: tuple[float, float, float, float]
    #: Height of a capital of the large text.
    capital: float
    style: Style
    per_mm: float
    #: Between the large text and the small one, None if there is only one.
    split: float | None = None

    @property
    def size_mm(self) -> float:
        """How large the letters came out, which may be less than asked for."""
        return self.capital / self.per_mm


@lru_cache(maxsize=64)
def _capital(font: str, bold: bool) -> float:
    """How tall a capital letter is, as a share of the size of the face.

    A font size names the em, not the letter. Asking for 4.5 mm and getting
    3.3 mm of visible letter is the kind of number nobody can work with.
    """
    left, top, right, bottom = _named_font(font, 200, bold).getbbox("H", anchor="ls")
    return max(0.3, -top / 200) if top < 0 else 0.7


def capitals_tall(title: str, subtitle: str) -> float:
    """How tall a caption is with the lines the host gave it, in capitals."""
    big, small = (len(text.strip().split("\n")) if text.strip() else 0
                  for text in (title, subtitle))
    if not big:
        big, small = small, 0
    return _tall(max(1, big), small, SMALL)


def _tall(big: int, small: int, share: float) -> float:
    """The same for a number of lines, with the tails of the last one."""
    tall = 1.0 + STEP * (big - 1)
    if not small:
        return tall + TAIL
    return tall + GAP + share * (1.0 + STEP * (small - 1) + TAIL)


def _width(text: str, face) -> float:
    left, _, right, _ = face.getbbox(text, anchor="ls")
    return right - left


def _split(text: str, count: int, face) -> list[str]:
    """One line as `count` lines, broken at spaces, all about equally long."""
    parts = text.split()
    count = min(count, len(parts))
    if count < 2:
        return [text]

    @lru_cache(maxsize=None)
    def best(start: int, left: int) -> tuple[float, tuple[int, ...]]:
        if left == 1:
            return _width(" ".join(parts[start:]), face), ()
        found = (float("inf"), ())
        for cut in range(start + 1, len(parts) - left + 2):
            here = _width(" ".join(parts[start:cut]), face)
            if here >= found[0]:
                break
            rest, cuts = best(cut, left - 1)
            if max(here, rest) < found[0]:
                found = (max(here, rest), (cut, *cuts))
        return found

    cuts = [0, *best(0, count)[1], len(parts)]
    return [" ".join(parts[a:b]) for a, b in zip(cuts, cuts[1:])]


def _ways(text: str, face, most: int) -> list[list[str]]:
    """The text in its own lines, then with one more break each time."""
    rows = [row.strip() for row in text.split("\n")]
    while rows and not rows[-1]:
        rows.pop()
    while rows and not rows[0]:
        rows.pop(0)
    if not rows:
        return [[]]
    pieces = [1] * len(rows)
    out = [list(rows)]
    while sum(pieces) < most:
        broken = [_split(row, n, face) for row, n in zip(rows, pieces)]
        # The longest line decides how large the letters can be.
        longest = max(range(len(rows)),
                      key=lambda i: max(_width(line, face) for line in broken[i]))
        if pieces[longest] >= len(rows[longest].split()):
            break
        pieces[longest] += 1
        out.append([line for row, n in zip(rows, pieces) for line in _split(row, n, face)])
    return out


def arrange(size: tuple[int, int], words: Words) -> Setting | None:
    """Break, measure and place a caption on a sheet of this size."""
    if words.empty:
        return None
    style = words.style
    x, y, w, h = (v * s for v, s in zip(words.area, (size[0], size[1]) * 2))
    per_mm = size[0] / PAPER_W_MM
    title, subtitle = words.title, words.subtitle
    if style.capitals:
        title, subtitle = title.upper(), subtitle.upper()
    if style.one_line:
        title, subtitle = ", ".join(" ".join(t.split()) for t in (title, subtitle)
                                    if t.strip()), ""
    if not title.strip():
        # Nothing large: the small text takes its place.
        title, subtitle = subtitle, ""
    small = style.small_font or style.font
    share = SMALL_OTHER if small != style.font else SMALL
    capital = style.size_mm * per_mm
    # Measured at one size and scaled from there: letters grow evenly enough.
    big_face = _named_font(style.font, 200, True)
    small_face = _named_font(small, 200, False)
    big_k = 1 / (_capital(style.font, True) * 200)
    small_k = share / (_capital(small, False) * 200)

    # A size picked for this very sheet may leave the place of the text. How
    # wide that is still says where a line gets broken.
    edge = EDGE_MM * per_mm
    paper_w, paper_h = size[0] - 2 * edge, size[1] - 2 * edge
    room = paper_h if style.free else h
    best = None
    most = 1 if style.one_line else MOST_LINES
    big_ways, small_ways = _ways(title, big_face, most), _ways(subtitle, small_face, most)
    for big in big_ways:
        for little in small_ways:
            if len(big) + len(little) > most + 2 and (len(big) > len(big_ways[0])
                                                      or len(little) > len(small_ways[0])):
                continue
            wide = max([_width(t, big_face) * big_k for t in big]
                       + [_width(t, small_face) * small_k for t in little])
            tall = _tall(len(big), len(little), share)
            fit = min(1.0, w / (wide * capital) if wide else 1.0, room / (tall * capital))
            more = len(big) - len(big_ways[0]) + len(little) - len(small_ways[0])
            worth = fit * BREAK_COST ** more
            if best is None or worth > best[0] + 1e-6:
                best = (worth, fit, big, little, wide, tall)
    _, fit, big, little, wide, tall = best
    if style.free:
        fit = min(1.0, paper_w / (wide * capital) if wide else 1.0, paper_h / (tall * capital))
    capital *= fit * (0.995 if fit < 1 else 1)

    big_face = _named_font(style.font, max(8, round(capital / _capital(style.font, True))), True)
    small_face = _named_font(small, max(7, round(capital * share / _capital(small, False))),
                             False)
    rows = [(t, big_face, 1.0) for t in big] + [(t, small_face, share) for t in little]
    tail = TAIL * (share if little else 1.0)
    # In the middle by its letters: a tail is hardly there. At the foot it counts.
    foot = (y + h - capital * tall if style.stand == "bottom"
            else y + (h - capital * (tall - tail)) / 2)
    left_edge, right_edge = x, x + w
    if words.flush:
        longest = max(_width(text, face) for text, face, _ in rows)
        left_edge = max(x, min(words.flush[0] * size[0], x + w - longest))
        right_edge = min(x + w, max(words.flush[1] * size[0], x + longest))
    split = None
    placed: list[tuple[str, Any, float, float]] = []
    x0 = y0 = float("inf")
    x1 = y1 = float("-inf")
    for i, (text, face, scale) in enumerate(rows):
        if i == 0:
            foot += capital
        elif i == len(big):
            split = foot + capital * GAP / 2
            foot += capital * (GAP + share)
        else:
            foot += capital * scale * STEP
        if not text:
            continue
        left, top, right, bottom = face.getbbox(text, anchor="ls")
        start = {"left": left_edge, "right": right_edge - (right - left)}.get(
            style.align, x + (w - (right - left)) / 2)
        placed.append((text, face, start - left, foot))
        x0, x1 = min(x0, start), max(x1, start + right - left)
        y0, y1 = min(y0, foot + top), max(y1, foot + bottom)
    if not placed:
        return None

    def shift(way: float, low: float, high: float, whole: float) -> float:
        """Moved by the host, but never off the paper."""
        least, most_ = edge - low, whole - edge - high
        if not style.free:
            # Where the text stands by itself is good enough.
            least, most_ = min(0.0, least), max(0.0, most_)
        elif least > most_:
            least = most_ = (least + most_) / 2
        return max(least, min(most_, way))

    dx = shift(style.dx * size[0], x0, x1, size[0])
    dy = shift(style.dy * size[1], y0, y1, size[1])
    return Setting([(t, f, a + dx, b + dy) for t, f, a, b in placed],
                   (x0 + dx, y0 + dy, x1 + dx, y1 + dy), capital, style, per_mm,
                   None if split is None else split + dy)


def sample(font: str, text: str, size: tuple[int, int], colour: str):
    """A few words in one face, in the middle of a transparent picture.

    For choosing it. Every face comes with capitals of the same height, or as
    much smaller as it takes to fit in.
    """
    from PIL import Image, ImageDraw  # noqa: PLC0415

    points = size[1] * 0.42 / _capital(font, True)
    wide = _width(text, _named_font(font, 200, True)) / 200
    face = _named_font(font, max(8, int(min(points, size[0] * 0.98 / max(wide, 0.01)))), True)
    layer = Image.new("RGBA", size, (*_rgb(colour), 0))
    left, _, right, _ = face.getbbox(text, anchor="ls")
    capital = _capital(font, True) * face.size
    ink = Image.new("L", size, 0)
    ImageDraw.Draw(ink).text(((size[0] - right + left) / 2 - left, (size[1] + capital) / 2),
                             text, font=face, fill=255, anchor="ls")
    layer.putalpha(ink)
    return layer


def _rgb(colour: str) -> tuple[int, int, int]:
    raw = colour.lstrip("#")
    return tuple(int(raw[i:i + 2], 16) for i in (0, 2, 4))    # type: ignore[return-value]


def _light(rgb) -> float:
    return (rgb[0] * 299 + rgb[1] * 587 + rgb[2] * 114) / 1000


def _ink(canvas, setting: Setting) -> tuple[int, int, int]:
    """The colour of the letters: the host's, or whichever can be read."""
    from PIL import Image  # noqa: PLC0415

    if setting.style.colour:
        return _rgb(setting.style.colour)
    x0, y0, x1, y1 = (round(v) for v in setting.box)
    patch = canvas.crop((max(0, x0), max(0, y0), min(canvas.width, max(x1, x0 + 1)),
                         min(canvas.height, max(y1, y0 + 1))))
    if patch.mode == "RGBA":
        ground = Image.new("RGBA", patch.size, "#8C8780")
        patch = Image.alpha_composite(ground, patch)
    under = patch.convert("RGB").resize((1, 1), Image.BOX).getpixel((0, 0))
    return (28, 22, 16) if _light(under) > 140 else (250, 246, 238)


def _touches(box, photos) -> bool:
    x0, y0, x1, y1 = box
    return any(x0 < fx + fw and fx < x1 and y0 < fy + fh and fy < y1 for fx, fy, fw, fh in photos)


def letters(canvas, setting: Setting, photos=()) -> tuple[Any, tuple[int, int]]:
    """The caption as a picture of its own, and where it belongs on the sheet.

    With everything that moves along with it: its shadow and its label.
    """
    from PIL import Image, ImageDraw, ImageFilter  # noqa: PLC0415

    style, mm = setting.style, setting.per_mm
    ink = _ink(canvas, setting)
    shadow = style.shadow
    if shadow is None and _touches(setting.box, photos):
        # On a photograph no colour is safe, there is always a spot as bright
        # as the letters. A soft seam in the opposite tone holds them apart.
        shadow = ("#FFFFFF" if _light(ink) < 128 else "#000000", 0, 0,
                  max(0.35, setting.capital / mm * 0.16), 0.9)
    pad = round(mm * 1.2 + setting.capital * 0.5)
    if style.plate:
        pad += round(mm * (style.plate[2] + style.plate[3] * 1.6 + style.plate[4]))
    x0, y0 = round(setting.box[0]) - pad, round(setting.box[1]) - pad
    size = (round(setting.box[2]) + pad - x0, round(setting.box[3]) + pad - y0)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    pen = ImageDraw.Draw(layer)

    if style.plate:
        fill, line, thick, air, drop = style.plate
        box = [setting.box[0] - x0 - air * 1.5 * mm, setting.box[1] - y0 - air * mm,
               setting.box[2] - x0 + air * 1.5 * mm, setting.box[3] - y0 + air * mm]
        pen.rectangle([v + drop * mm for v in box], fill=(*_rgb(line), 255))
        pen.rectangle(box, fill=(*_rgb(fill), 255), outline=(*_rgb(line), 255),
                      width=max(1, round(thick * mm)))

    mask = Image.new("L", size, 0)
    pen = ImageDraw.Draw(mask)
    for text, face, x, y in setting.lines:
        pen.text((x - x0, y - y0), text, font=face, fill=255, anchor="ls")
    if shadow:
        colour, right, down, soft, amount = shadow
        cast = Image.new("L", size, 0)
        cast.paste(mask, (round(right * mm), round(down * mm)))
        cast = cast.filter(ImageFilter.GaussianBlur(soft * mm))
        # A blur thins the letters out, so it is made up for.
        cast = cast.point([min(255, round(v * float(amount) * 1.7)) for v in range(256)])
        layer.alpha_composite(Image.merge("RGBA", [Image.new("L", size, c)
                                                   for c in _rgb(colour)] + [cast]))
    layer.alpha_composite(Image.merge("RGBA", [Image.new("L", size, c) for c in ink] + [mask]))
    return layer, (x0, y0)


def draw(canvas, words: Words | None, photos=()) -> Setting | None:
    """Set the caption on the sheet, whether that is finished or still has openings.

    photos are the boxes that already hold a picture. A caption may lie on
    one, if the host wants it there, but nothing else is painted on them.
    """
    if words is None:
        return None
    setting = arrange(canvas.size, words)
    if setting is None:
        return None
    if words.style.wash and canvas.mode == "RGB":
        x0, y0, x1, y1 = setting.box
        c = setting.capital
        _calm_behind(canvas, (x0 - c * 1.1, y0 - c * 0.5, x1 - x0 + c * 2.2, y1 - y0 + c), photos)
    layer, at = letters(canvas, setting, photos)
    _lay(canvas, layer, at)
    return setting


def _lay(canvas, layer, at: tuple[int, int]) -> None:
    """The letters onto the sheet, which may well be smaller than their shadow."""
    left, top = max(0, -at[0]), max(0, -at[1])
    right = min(layer.width, canvas.width - at[0])
    bottom = min(layer.height, canvas.height - at[1])
    if right <= left or bottom <= top:
        return
    part = layer.crop((left, top, right, bottom))
    spot = (at[0] + left, at[1] + top)
    if canvas.mode == "RGBA":
        canvas.alpha_composite(part, spot)
    else:
        canvas.paste(part, spot, part)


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
    rim = max(4, round(min(w, h) * 0.42))
    left, top = x - rim, y - rim
    x0, y0 = max(0, left), max(0, top)
    x1, y1 = min(canvas.width, x + w + rim), min(canvas.height, y + h + rim)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return
    patch = canvas.crop((x0, y0, x1, y1))
    # The sheet and not the photographs: white where the wash may go.
    free = Image.new("L", patch.size, 255)
    for fx, fy, fw, fh in photos:
        free.paste(0, (fx - x0, fy - y0, fx + fw - x0, fy + fh - y0))
    # Nearest, not the default: averaging would mix the decoration into
    # every sample and there would be no clean sheet tone left to find.
    samples = [colour for colour, sheet in zip(patch.resize((40, 24), Image.NEAREST).getdata(),
                                               free.resize((40, 24), Image.NEAREST).getdata())
               if sheet]
    if not samples:
        return
    samples.sort(key=_light)
    # Drawn whole and then cut: text at the edge of the paper used to lose
    # the wash where the sheet ended, with the letters still going on.
    mask = Image.new("L", (w + 2 * rim, h + 2 * rim), 0)
    ImageDraw.Draw(mask).rounded_rectangle([rim, rim, w + rim, h + rim],
                                           radius=max(2, round(rim * 0.8)), fill=242)
    mask = mask.filter(ImageFilter.GaussianBlur(rim * 0.6)).crop(
        (x0 - left, y0 - top, x1 - left, y1 - top))
    mask = ImageChops.darker(mask, free)
    canvas.paste(Image.new("RGB", patch.size, samples[len(samples) // 2]), (x0, y0), mask)
