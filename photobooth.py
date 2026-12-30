#!/usr/bin/env python3
"""EventPics Photobooth - the native interface.

    python3 photobooth.py                        # full screen, as it runs on the box
    python3 photobooth.py --window --scale 0.5   # for working on a desktop

Copyright (C) 2026 EventPics

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License for more details. You
should have received a copy of the licence along with this program; it is in
the file LICENSE, and also at <https://www.gnu.org/licenses/>.
"""

import faulthandler
import os
import sys
from importlib import import_module
from pathlib import Path

#: A tool that needs the screen and the camera for itself is named in this file
#: by whoever wants to run it, with its options behind the name, as on a command
#: line. It counts for one start: the file is gone before the tool runs, so a
#: crash or a power cut always ends with the booth again.
RUN_ONCE = Path(__file__).resolve().parent / ".run-once"


def booked_tool() -> str:
    try:
        booked = RUN_ONCE.read_text(encoding="utf-8").split()
        RUN_ONCE.unlink()
    except OSError:
        booked = []     # the ordinary start: nobody booked anything
    if booked:
        # Remembered here for a tool that starts itself again for the screen.
        os.environ["PHOTOBOOTH_TOOL"] = booked[0]
        sys.argv[1:] = booked[1:]
    return os.environ.get("PHOTOBOOTH_TOOL", "")


if __name__ == "__main__":
    # A crash inside Qt or the camera leaves no Python error. With this the
    # journal at least says where every thread stood.
    faulthandler.enable()

    from booth.memory import keep_little

    keep_little()       # first, because it only counts for threads still to come
    tool = booked_tool()
    if tool:
        # "camera-test" is tools/camera_test.py. A name that does not exist
        # ends this start, and the next one is the booth.
        main = import_module("tools." + tool.replace("-", "_")).main
    else:
        from booth.ui.app import main
    sys.exit(main())
