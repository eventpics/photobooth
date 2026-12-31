"""Layout definitions and image composition.

One paper format, always: 10x15 cm landscape, 1800x1200 at 300 dpi. Landscape
because a 2x2 grid then has cells close to 3:2, which suits the 16:9 sensor -
in portrait, half the width of every photo would be cropped away.

A layout is data, not code: frame rectangles plus an optional text area, all in
fractions of the canvas. A sheet is put together in one of two ways:

    background  ->  photos  ->  caption                  an arrangement
    photos bent into their openings  ->  artwork  ->  caption       a scene

The background is what shows through the gaps between pictures. The artwork of
a scene lies on top of them, see scene_paint.py.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import captions
from .language import tr

log = logging.getLogger(__name__)

#: 10x15 cm at 600 dpi, landscape. The only sheet the booth produces.
#:
#: The printer only needs 300 dpi, i.e. 1800 x 1200 - on paper there is no
#: visible difference. But the sheet also goes to the gallery, where it gets
#: stretched to full window width on a desktop; at 1800 pixels that turns to
#: mush. Everything on the sheet is measured as a fraction of the area and the
#: lettering is in millimetres, so nothing about the look changes.
CANVAS = (3600, 2400)

#: A scene is drawn at 400 dpi, a third more than the printer has. That is the
#: size of its artwork, which can then be laid over the photographs as it is.
#: Scaled up to 500 dpi the television took the booth 4.7 seconds.
SCENE_CANVAS = (2400, 1600)

#: The paper itself, in millimetres. Type size is set in millimetres on this
#: sheet, so the resolution of the canvas can change without the caption
#: changing size.
PAPER_MM = (152.4, 101.6)

#: The IMX708 delivers 16:9. Frames keep a landscape shape close to that and
#: are centred inside their slot, so nothing is cropped hard.
FRAME_ASPECT = 3 / 2


@dataclass
class Bend:
    """How a photograph is pulled into an opening of a scene.

    A television has a bulging screen and an instant photo lies askew. `box`
    is the part of the sheet the opening takes up, a grid of `grid` cells
    lies over it, and `points` says for every corner of that grid which point
    of the photograph belongs there. All of it in fractions.
    """

    box: tuple[float, float, float, float]
    grid: tuple[int, int]
    points: list[tuple[float, float]]


@dataclass
class Frame:
    x: float
    y: float
    w: float
    h: float
    #: Degrees anticlockwise, for the stand-ins on the screens. Zero for
    #: everything that sits square on the sheet, which is every arrangement.
    angle: float = 0.0
    #: Only in a scene, and there always.
    bend: Bend | None = None

    def px(self, canvas: tuple[int, int]) -> tuple[int, int, int, int]:
        return (round(self.x * canvas[0]), round(self.y * canvas[1]),
                round(self.w * canvas[0]), round(self.h * canvas[1]))


@dataclass
class Layout:
    id: str
    name: str
    shots: int
    frames: list[Frame]
    #: Where title and date are set. None means the picture carries no text.
    text_area: Frame | None = None
    #: Full bleed layouts leave no border, so the background never shows.
    full_bleed: bool = False
    canvas: tuple[int, int] = CANVAS
    background_colour: str = "#FFFFFF"
    description: str = ""
    #: A strip-style layout could be printed twice per sheet. Kept at one here;
    #: duplication belongs to printing, never to the stored picture.
    print_copies_across: int = 1
    #: Artwork laid over the photographs rather than under them, so that
    #: whatever the artist drew in front of an opening stays in front. The
    #: what the files of a scene's artwork start with, empty for everything else.
    overlay: str = ""
    #: What else belongs to a scene: its light, its number, its lettering.
    look: dict[str, Any] | None = None
    #: The occasions a scene is filed under, and its place among them.
    groups: list[str] = field(default_factory=list)
    order: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "shots": self.shots,
            "canvas": list(self.canvas), "full_bleed": self.full_bleed,
            "has_text": self.text_area is not None,
            "frames": [[f.x, f.y, f.w, f.h] for f in self.frames],
            "angles": [f.angle for f in self.frames],
            "overlay": self.overlay,
            "text_area": ([self.text_area.x, self.text_area.y,
                           self.text_area.w, self.text_area.h] if self.text_area else None),
            "print_copies_across": self.print_copies_across,
            "description": self.description,
        }


def _fit_aspect(slot: Frame, canvas: tuple[int, int], aspect: float) -> Frame:
    """Shrink a slot to the target shape, centred, so nothing is over-cropped."""
    slot_w, slot_h = slot.w * canvas[0], slot.h * canvas[1]
    if slot_w / slot_h > aspect:
        new_w = (slot_h * aspect) / canvas[0]
        return Frame(slot.x + (slot.w - new_w) / 2, slot.y, new_w, slot.h)
    new_h = (slot_w / aspect) / canvas[1]
    return Frame(slot.x, slot.y + (slot.h - new_h) / 2, slot.w, new_h)


#: Margin and gap in millimetres of the finished print, the same on every
#: edge. In millimetres and not as a share of the sheet, because a share is
#: two different distances on a sheet that is not square: .035 meant 5.3 mm
#: at the sides but only 3.6 mm at the top, and a dye-sub printer overprints
#: the paper by two to three millimetres on each edge to leave no white
#: border. Three and a half millimetres minus three is nothing, which is
#: exactly what came out of the printer: the top row stood on the edge.
MARGIN_MM = 6.0
GAP_MM = 3.4
#: The caption below the pictures: this far from them, and from the edge.
CAPTION_AIR_MM = 1.8
CAPTION_FOOT_MM = 4.5


def _cells(cols: int, rows: int, bottom: float = 0.0) -> list[Frame]:
    """Grid cells inside the margins, leaving `bottom` free for a caption."""
    rand_x, rand_y = MARGIN_MM / PAPER_MM[0], MARGIN_MM / PAPER_MM[1]
    luft_x, luft_y = GAP_MM / PAPER_MM[0], GAP_MM / PAPER_MM[1]
    usable_h = 1.0 - rand_y - bottom
    w = (1.0 - 2 * rand_x - luft_x * (cols - 1)) / cols
    h = (usable_h - luft_y * (rows - 1)) / rows
    return [Frame(rand_x + c * (w + luft_x), rand_y + r * (h + luft_y), w, h)
            for r in range(rows) for c in range(cols)]


#: A title and a subtitle of one line each, in heights of a capital.
ONE_LINE_EACH = captions.capitals_tall("A", "B")


def band_fraction(caption_mm: float, capitals: float = ONE_LINE_EACH) -> float:
    """How much of the sheet the caption band needs at that type size.

    `capitals` is how tall the text is, see captions.capitals_tall: every line
    the host adds makes the band taller. It grows with the text instead of the
    text being squeezed into a fixed band - otherwise every setting above about
    six millimetres does nothing at all, which is exactly how it behaved before.

    Never more than 45 % of the sheet: past that it has stopped being a caption.
    """
    needed_mm = (caption_mm * max(ONE_LINE_EACH, capitals)
                 + CAPTION_AIR_MM + CAPTION_FOOT_MM)
    return min(0.45, max(0.12, needed_mm / PAPER_MM[1]))


def build_layouts(caption_mm: float = 4.5,
                  capitals: float = ONE_LINE_EACH) -> dict[str, Layout]:
    """The arrangements the booth can produce.

    Size and height of the caption are parameters because they change the
    geometry: a taller band leaves less room for the pictures above it.
    """
    margin = MARGIN_MM / PAPER_MM[0]               # for the full width frames
    rand_y = MARGIN_MM / PAPER_MM[1]
    band = band_fraction(caption_mm, capitals)     # caption band along the bottom
    # The text keeps a little distance from the pictures above it and may go
    # somewhat lower than they do: a line of letters is not a straight edge,
    # nobody sees when the printer moves it by a millimetre.
    top = 1 - band + CAPTION_AIR_MM / PAPER_MM[1]
    caption = Frame(margin, top, 1 - 2 * margin, 1 - CAPTION_FOOT_MM / PAPER_MM[1] - top)

    grid = _cells(2, 2, bottom=band)
    grid_full = _cells(2, 2, bottom=rand_y)        # no band: text sits in a cell
    # Two pictures side by side are as wide as they can get without covering
    # each other. What is left below is a lot of room for text, so the pair
    # sits a little lower than the margin.
    pair = [_fit_aspect(c, CANVAS, FRAME_ASPECT) for c in grid_full[:2]]
    drop = 3.0 / PAPER_MM[1]
    pair = [Frame(f.x, rand_y + drop, f.w, f.h) for f in pair]
    below = pair[0].y + pair[0].h + GAP_MM / PAPER_MM[1]

    return {
        "single": Layout(
            id="single", name=tr("Einzelbild randlos"), shots=1,
            frames=[Frame(0.0, 0.0, 1.0, 1.0)],
            text_area=None, full_bleed=True,
            description=tr("Ein Bild über das ganze Blatt, ohne Rahmen und ohne Text"),
        ),
        "single_caption": Layout(
            id="single_caption", name=tr("Einzelbild mit Text"), shots=1,
            frames=[_fit_aspect(Frame(margin, rand_y, 1 - 2 * margin,
                                      1 - rand_y - band), CANVAS, FRAME_ASPECT)],
            text_area=caption,
            description=tr("Ein Bild, darunter Namen und Datum, Hintergrund als Rahmen"),
        ),
        "grid2": Layout(
            id="grid2", name=tr("Nebeneinander"), shots=2, frames=pair,
            text_area=Frame(margin, below, 1 - 2 * margin, 1 - rand_y - below),
            description=tr("Zwei Bilder nebeneinander, darunter Namen und Datum"),
        ),
        "stack2": Layout(
            id="stack2", name=tr("Übereinander"), shots=2,
            frames=[_fit_aspect(grid_full[i], CANVAS, FRAME_ASPECT) for i in (0, 2)],
            text_area=Frame(grid_full[1].x, rand_y, grid_full[1].w, 1 - 2 * rand_y),
            description=tr("Zwei Bilder übereinander, daneben Namen und Datum"),
        ),
        "grid4": Layout(
            id="grid4", name=tr("Vier Bilder"), shots=4,
            frames=[_fit_aspect(c, CANVAS, FRAME_ASPECT) for c in grid],
            text_area=caption,
            description=tr("Zwei mal zwei, darunter Namen und Datum"),
        ),
        "grid3_text": Layout(
            id="grid3_text", name=tr("Drei Bilder und Text"), shots=3,
            frames=[_fit_aspect(c, CANVAS, FRAME_ASPECT) for c in grid_full[:3]],
            text_area=grid_full[3],
            description=tr("Zwei Bilder oben, eines unten links, rechts unten der Text"),
        ),
    }


#: Corner radius of a framed picture, as a fraction of its shorter side.
CORNER_RADIUS = .045


def _fit_cover(image, target_w: int, target_h: int):
    """Scale and centre-crop so the frame is filled without distortion."""
    from PIL import Image  # noqa: PLC0415

    src_w, src_h = image.size
    if (src_w, src_h) == (target_w, target_h):
        return image          # already right - a 1:1 LANCZOS only costs time
    scale = max(target_w / src_w, target_h / src_h)
    new = (max(1, round(src_w * scale)), max(1, round(src_h * scale)))
    image = image.resize(new, Image.LANCZOS)
    left, top = (new[0] - target_w) // 2, (new[1] - target_h) // 2
    return image.crop((left, top, left + target_w, top + target_h))


def _load_fitted(path: Path, target_w: int, target_h: int):
    """Open a photo and fit it to the frame, decoding no more than needed.

    A JPEG can be unpacked at half, quarter or eighth size directly in the
    decoder. The sensor delivers 2304x1296 and a grid cell wants roughly a
    third of that, so full decoding throws away most of the work.
    """
    from PIL import Image  # noqa: PLC0415

    with Image.open(path) as image:
        # draft picks the largest reduction that still covers the target, so
        # the following LANCZOS step has the detail it needs.
        image.draft("RGB", (target_w, target_h))
        return _fit_cover(image.convert("RGB"), target_w, target_h)


def _rounded_mask(size: tuple[int, int]):
    """Alpha mask with rounded corners, drawn oversized and scaled down so the
    curve stays smooth instead of showing the staircase of a 1:1 draw."""
    from PIL import Image, ImageDraw  # noqa: PLC0415

    factor = 4
    radius = round(min(size) * factor * CORNER_RADIUS)
    # Only one corner is drawn, the others are its mirror images and the rest
    # is solid. All of it at once is a hundred megabytes for a large picture.
    side = min(radius // factor + 8, *size)
    corner = Image.new("L", (side * factor, side * factor), 0)
    ImageDraw.Draw(corner).rounded_rectangle([0, 0, 4 * side * factor, 4 * side * factor],
                                             radius=radius, fill=255)
    corner = corner.resize((side, side), Image.LANCZOS)
    mask = Image.new("L", size, 255)
    for right in (False, True):
        for low in (False, True):
            mask.paste(corner, (size[0] - side if right else 0, size[1] - side if low else 0))
            corner = corner.transpose(Image.FLIP_TOP_BOTTOM)
        corner = corner.transpose(Image.FLIP_LEFT_RIGHT)
    return mask


def _sheet_size(layout: Layout, photo_width: int) -> tuple[int, int]:
    """The sheet grows to the width of the shots.

    The area in the template is only the lower bound for printing (10x15 cm at
    600 dpi); if the shots are larger, scaling them down would be pure loss.
    Especially for the borderless single picture: nothing but the photograph
    is on that sheet, and 3888x2592 down to 3600x2400 throws away a seventh of
    the width for nothing.

    Growing to fit rather than a second constant that has to match
    capture_size: pairs like that have already drifted apart twice today.
    """
    if photo_width <= layout.canvas[0]:
        return layout.canvas
    return photo_width, round(photo_width * layout.canvas[1] / layout.canvas[0])


def _empty_sheet(layout: Layout, background_path: Path | None, size: tuple[int, int]):
    """The background, for the photographs to be laid on."""
    from PIL import Image  # noqa: PLC0415

    if background_path and Path(background_path).exists() and not layout.full_bleed:
        with Image.open(background_path) as raw:
            return _fit_cover(raw.convert("RGB"), *size)
    return Image.new("RGB", size, layout.background_colour)


def prepare(layout: Layout, background_path: Path | None, photo_width: int):
    """All of a sheet that needs no photograph, for compose() to use up.

    The empty sheet, or the artwork of a scene. Reading and scaling it takes
    the booth longer than everything else. Made while the last picture of a
    series is still being posed for, it costs nobody any time, and none of it
    has to be kept: forty megabytes, where there is one gigabyte in all.
    """
    if layout.overlay:
        from .scene_paint import artwork  # noqa: PLC0415

        return artwork(layout, layout.canvas[0])
    return _empty_sheet(layout, background_path, _sheet_size(layout, photo_width))


def compose(layout: Layout, shot_paths: list[Path],
            background_path: Path | None = None, words=None,
            output_path: Path | None = None, jpeg_quality: int = 92,
            prepared=None) -> Path:
    """One finished sheet: the photographs in their places, and the caption.

    `words` is a captions.Words, or None for a sheet without any. `prepared`
    is what prepare() made of the same layout, and is drawn on.
    """

    if len(shot_paths) < layout.shots:
        raise ValueError(f"{layout.id} needs {layout.shots} pictures and got "
                         f"{len(shot_paths)}")
    if layout.overlay:
        from .scene_paint import paint  # noqa: PLC0415

        canvas = paint(layout, shot_paths, layout.canvas, prepared)
    else:
        canvas = _arranged(layout, shot_paths, background_path, prepared)
    captions.draw(canvas, words, [frame.px(canvas.size) for frame in layout.frames])

    output_path = Path(output_path) if output_path else Path(f"{layout.id}.jpg")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output_path, "JPEG", quality=jpeg_quality)
    log.info("Composed %s -> %s %s", layout.id, output_path.name, canvas.size)
    return output_path


def _arranged(layout: Layout, shot_paths: list[Path], background_path: Path | None, prepared):
    """The photographs laid out on their background."""
    from PIL import Image  # noqa: PLC0415

    from .scene_paint import HANDS  # noqa: PLC0415

    widest = 0
    for path in shot_paths[:layout.shots]:
        try:
            with Image.open(path) as raw:
                widest = max(widest, raw.width)
        except OSError:
            continue
    size = _sheet_size(layout, widest)
    sheet = prepared if prepared is not None and prepared.size == size \
        else _empty_sheet(layout, background_path, size)

    places = [frame.px(size) for frame in layout.frames]
    # Side by side: decoding and scaling leave the interpreter free.
    with ThreadPoolExecutor(HANDS) as hands:
        photos = hands.map(lambda place, path: _load_fitted(Path(path), *place[2:]),
                           places, shot_paths)
        for (x, y, w, h), photo in zip(places, photos):
            # A picture sitting on a background gets rounded corners; a full
            # bleed print has no background to round against.
            sheet.paste(photo, (x, y), None if layout.full_bleed else _rounded_mask((w, h)))
    return sheet


def prepare_for_print(layout: Layout, image_path: Path,
                      output_path: Path | None = None) -> Path:
    """Lay the finished picture out for the sheet.

    Only here may a picture be repeated across the paper. Everything that is
    kept, copied or uploaded stays the single picture the guests approved.
    """
    from PIL import Image  # noqa: PLC0415

    if layout.print_copies_across <= 1:
        return Path(image_path)

    with Image.open(image_path) as single:
        single = single.convert("RGB")
        sheet = Image.new("RGB", (single.width * layout.print_copies_across, single.height),
                          layout.background_colour)
        for index in range(layout.print_copies_across):
            sheet.paste(single, (index * single.width, 0))
    output_path = Path(output_path) if output_path else Path(image_path).with_name(
        Path(image_path).stem + "-druck.jpg")
    sheet.save(output_path, "JPEG", quality=92, optimize=True)
    return output_path
