"""Pictures for the screen, read and shrunk away from the interface.

A photograph takes a good tenth of a second to decode, and the memory card can
keep anybody waiting for seconds while the next one is written to it. On the
interface's own thread the whole screen stood still for that long and a finger
found nobody at home. So others do the reading, and the interface paints what
has arrived.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, QSizeF, Qt, Signal
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

log = logging.getLogger(__name__)


class Fetcher(QObject):
    """Has something read on another thread and hands it over on this one."""

    _came = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        # Two, so that a big picture does not hold up the small ones. More
        # would take the memory and the cores the camera needs.
        self._pool = ThreadPoolExecutor(2, thread_name_prefix="fetch")
        self._wanted: dict[Any, Callable[[Any], None]] = {}
        self._came.connect(self._hand_over, Qt.ConnectionType.QueuedConnection)

    def fetch(self, key: Any, read: Callable[[], Any], then: Callable[[Any], None]) -> None:
        """`then(read())`, later. Asking again before it has come changes nothing."""
        if key not in self._wanted:
            self._wanted[key] = then
            self._pool.submit(self._read, key, read)

    def busy(self) -> bool:
        return bool(self._wanted)

    def _read(self, key: Any, read: Callable[[], Any]) -> None:
        try:
            found = read()
        except Exception:  # noqa: BLE001 - a missing picture must not stop the screen
            log.exception("Reading %s failed", key)
            found = None
        try:
            self._came.emit(key, found)
        except RuntimeError:
            pass            # the program is closing, nobody is waiting any more

    def _hand_over(self, key: Any, found: Any) -> None:
        self._wanted.pop(key)(found)


_fetcher: Fetcher | None = None


def fetcher() -> Fetcher:
    """The one for the whole interface. Made on first use, which is after the start of Qt."""
    global _fetcher
    if _fetcher is None:
        _fetcher = Fetcher()
    return _fetcher


#: The most recently used pictures at display size, oldest evicted first.
#: Bounded by memory rather than by count, because the sizes differ wildly:
#: A full-screen picture takes over 6 MB, a gallery thumbnail 0.1 MB. Eighty
#: entries counted without regard to size came to several hundred MB on a Pi
#: with 1 GB. This is a sheet with its four photographs, one of them enlarged,
#: and a gallery beside it. More would only be series that are long over.
_cache: "OrderedDict[tuple[str, int, int, bool], QPixmap]" = OrderedDict()
_CACHE_BYTES = 28 * 1024 * 1024

#: Who has to be painted again once a picture is there.
_waiting: dict[tuple, list[QWidget]] = {}

#: Width by height of every photograph that has been read, by its path.
_aspects: dict[str, float] = {}


def picture(path: Path | str, width: int, height: int, cover: bool,
            widget: QWidget) -> QPixmap | None:
    """A photograph at display size.

    While it is still being read, the same one in another size if there is
    one, otherwise nothing. The widget is painted again as soon as it is there.
    cover: fill the area completely and crop what hangs over; otherwise fit
    the whole picture inside.
    """
    key = (str(path), width, height, cover)
    here = _cache.get(key)
    if here is not None:
        _cache.move_to_end(key)
        return here
    widgets = _waiting.setdefault(key, [])
    if widget not in widgets:
        widgets.append(widget)
    fetcher().fetch(key, lambda: _decode(*key), lambda found: _arrived(key, found))
    return max((other for name, other in _cache.items() if name[0] == key[0]),
               key=QPixmap.width, default=None)


def part(pixmap: QPixmap, box: QRectF) -> QRectF:
    """What of a picture fills a box of other proportions without being stretched."""
    area = QRectF(QPointF(), box.size().scaled(QSizeF(pixmap.size()),
                                               Qt.AspectRatioMode.KeepAspectRatio))
    area.moveCenter(QRectF(pixmap.rect()).center())
    return area


def aspect(path: Path | str, then: Callable[[], None] = lambda: None) -> float | None:
    """The proportions of a photograph, or None as long as nobody has looked.

    Somebody does from now on, and calls `then` if it is there. A picture is
    written under another name and only moved to its own once it is whole. So
    this is also the way to ask for that: a look into the folder would have the
    screen wait for the picture that is being written into it.
    """
    def came(found: float | None) -> None:
        if found is not None:
            know(path, found)
            then()

    known = _aspects.get(str(path))
    if known is None:
        fetcher().fetch(("aspect", str(path)), lambda: _proportions(str(path)), came)
    return known


def know(path: Path | str, proportions: float) -> None:
    """Said by whoever knows them already, so nobody has to look."""
    _aspects.setdefault(str(path), proportions)


def for_screen(image: QImage) -> QImage:
    """In the screen's own format. The interface would have to convert it otherwise."""
    return image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied
                                 if image.hasAlphaChannel() else QImage.Format.Format_RGB32)


def _size(path: str) -> QSize:
    """How large a picture is. Not valid when it is not there, or not yet.

    Pillow is asked and not Qt. While Qt looks into a file for that, no other
    thread gets a turn, the interface included, and with a busy card that look
    took more than a second. Its read() is different, that lets the others go
    on. But only from a file: with a QBuffer from here it has to ask Python in
    the middle of it, and then two readers can wait for each other for ever.
    """
    from PIL import Image  # noqa: PLC0415 - not needed for the first screen

    try:
        with Image.open(path) as image:
            return QSize(*image.size)
    except (OSError, SyntaxError):
        return QSize()


def load(path: Path | str) -> QImage:
    """A picture off the card as it is, for whoever is not the interface."""
    image = QImageReader(str(path)).read()
    return image if image.isNull() else for_screen(image)


def _proportions(path: str) -> float | None:
    size = _size(path)
    return size.width() / size.height() if size.isValid() else None


def _decode(path: str, width: int, height: int, cover: bool) -> tuple[QImage, float] | None:
    """Read a picture at display size, scaled down during decoding already.

    A photograph from this box is 3888 x 2592 pixels. Decoding it in full and
    then shrinking it to a 192 x 128 thumbnail costs several times what the
    JPEG decoder needs when it scales while decoding.
    """
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = _size(path)
    proportions = 0.0
    if size.isValid():
        proportions = size.width() / size.height()
        mode = (Qt.AspectRatioMode.KeepAspectRatioByExpanding if cover
                else Qt.AspectRatioMode.KeepAspectRatio)
        target = size.scaled(QSize(width, height), mode)
        # Never decode larger than the file actually is.
        if target.width() < size.width():
            reader.setScaledSize(target)
    image: QImage = reader.read()
    if image.isNull():
        return None
    if cover and (image.width() > width or image.height() > height):
        x = max(0, (image.width() - width) // 2)
        y = max(0, (image.height() - height) // 2)
        image = image.copy(x, y, min(width, image.width()), min(height, image.height()))
    return for_screen(image), proportions


def _arrived(key: tuple, found: tuple[QImage, float] | None) -> None:
    widgets = _waiting.pop(key, [])
    if found is None:
        return              # not kept: the next one to paint it asks again
    image, proportions = found
    if proportions:
        know(key[0], proportions)
    _cache[key] = QPixmap.fromImage(image)
    total = sum(p.width() * p.height() * 4 for p in _cache.values())
    while total > _CACHE_BYTES and len(_cache) > 1:
        _, old = _cache.popitem(last=False)
        total -= old.width() * old.height() * 4
    for widget in widgets:
        if isValid(widget):
            widget.update()
