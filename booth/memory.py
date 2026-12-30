"""Gives memory back to the box as soon as a picture is done with it.

A shot is thirty megabytes, and a sheet passes through several of them. The C
library learns from the first of those blocks to keep the next ones for later,
one stock per thread, and with two dozen threads the booth ended up with twice
the memory it was using. On a box with one gigabyte the rest goes to the swap,
and everything waits for it.

Linux makes room as well, by throwing out what has not been used for a while.
That is the pictures that are long on their way, but it is also the program
itself wherever nobody has pressed anything for some minutes.
"""
from __future__ import annotations

import ctypes
import logging
import os
import threading

log = logging.getLogger(__name__)

#: From malloc.h.
_M_MMAP_THRESHOLD, _M_ARENA_MAX = -3, -8

#: From this size on a block comes from the system and goes straight back to it.
LARGE = 512 * 1024

#: The files the booth works with, by what is in their names: the interface,
#: then whatever takes a photograph, measures it, and makes a sheet out of it.
PROGRAM = ("libQt6", "PySide6", "libpyside6", "shiboken", "bin/python3",
           "simplejpeg", "turbojpeg", "_multiarray_umath", "PIL/_imaging", "libjpeg.",
           "libsqlite3")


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


def forget(file) -> None:
    """Nobody is going to read this open file again soon, so let go of it."""
    try:
        os.posix_fadvise(file.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    except (OSError, AttributeError):           # not on a Mac, not on every stick
        log.debug("Could not let go of a file", exc_info=True)


def fetch_back() -> threading.Thread:
    """Have the whole program back in memory, before somebody asks for it.

    The settings are the part that nobody opens all evening. Their code is
    long gone by then, and it came back from the card bit by bit while the
    page was being built, with the screen standing still for a second or two.
    In one go it takes less time than a PIN. The first photograph and the
    first calibration waited in the same way, five seconds at worst, because
    the card was busy with something else.

    Where nothing is missing it takes a tenth of a second.
    """
    thread = threading.Thread(target=_fetch_back, name="fetch-back", daemon=True)
    thread.start()
    return thread


def _fetch_back() -> None:
    try:
        with open("/proc/self/maps", encoding="utf-8") as maps:
            files = {line.split(None, 5)[-1].strip() for line in maps if "/" in line}
    except OSError:
        return                                  # not Linux
    room = bytearray(LARGE)
    for name in sorted(files):
        if any(part in name for part in PROGRAM):
            try:
                # Really read, because asking Linux to do it (WILLNEED) gets
                # no further than the first half megabyte of each file.
                with open(name, "rb", buffering=0) as file:
                    while file.readinto(room):
                        pass
            except OSError:
                log.debug("Could not read %s ahead", name, exc_info=True)
