"""Gives memory back to the box as soon as a picture is done with it.

A shot is thirty megabytes, and a sheet passes through several of them. The C
library learns from the first of those blocks to keep the next ones for later,
one stock per thread, and with two dozen threads the booth ended up with twice
the memory it was using. On a box with one gigabyte the rest goes to the swap,
and everything waits for it.
"""
from __future__ import annotations

import ctypes
import logging

log = logging.getLogger(__name__)

#: From malloc.h.
_M_MMAP_THRESHOLD, _M_ARENA_MAX = -3, -8

#: From this size on a block comes from the system and goes straight back to it.
LARGE = 512 * 1024


def _library():
    try:
        library = ctypes.CDLL("libc.so.6")
        library.mallopt, library.malloc_trim        # not on a Mac, not with musl
    except (OSError, AttributeError):
        return None
    return library


def keep_little() -> None:
    """Set once, before there are any threads."""
    library = _library()
    if library is not None:
        library.mallopt(_M_MMAP_THRESHOLD, LARGE)
        library.mallopt(_M_ARENA_MAX, 2)


def give_back() -> None:
    """Whatever is free now, all of it. Takes a moment, so not on the interface thread."""
    library = _library()
    if library is not None:
        library.malloc_trim(0)
