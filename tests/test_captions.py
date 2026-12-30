"""The lettering on the sheet: lines, sizes, sides, and moving it about.

Nothing here depends on the faces a machine happens to have, apart from the
last part, which goes through all of them:

    python3 tests/test_captions.py
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from booth import captions  # noqa: E402
from booth.captions import EDGE_MM, PAPER_W_MM, Style, Words, arrange  # noqa: E402
from booth.layouts import build_layouts  # noqa: E402
from booth.overlays import FONTS  # noqa: E402

SHEET = (1800, 1200)
MM = SHEET[0] / PAPER_W_MM
#: A band along the foot of the sheet, wide and flat.
BAND = (0.05, 0.75, 0.9, 0.2)
PLAIN = Style(font="inter", size_mm=5.0)

checks = 0


def check(true: bool, what: str) -> None:
    global checks
    checks += 1
    print(("  ok   " if true else "  FEHLER ") + what)
    if not true:
        sys.exit(1)


def near(a: float, b: float, by: float = 1.5) -> bool:
    return abs(a - b) <= by


def edges(setting) -> list[tuple[float, float]]:
    """Left and right end of every line."""
    out = []
    for text, face, x, _ in setting.lines:
        left, _, right, _ = face.getbbox(text, anchor="ls")
        out.append((x + left, x + right))
    return out


def texts(setting) -> list[str]:
    return [line[0] for line in setting.lines]


# -- size and lines --------------------------------------------------------------------
one = arrange(SHEET, Words("Emma & Liam", "30. Dezember 2026", PLAIN, BAND))
check(near(one.size_mm, 5.0, 0.05), "5 mm eingestellt sind 5 mm auf dem Papier")
check(one.box[1] < one.split < one.box[3], "zwischen Titel und Untertitel liegt die Grenze")
check(arrange(SHEET, Words("", "  ", PLAIN, BAND)) is None, "ohne Text wird nichts gesetzt")
check(arrange(SHEET, Words("Emma", "", PLAIN, None)) is None,
      "ohne Platz auf dem Blatt auch nicht")
alone = arrange(SHEET, Words("", "Nur der Untertitel", PLAIN, BAND))
check(near(alone.size_mm, 5.0, 0.05) and alone.split is None,
      "steht nur ein Untertitel da, wird er groß gesetzt")

many = arrange(SHEET, Words("Hochzeit von\nEmma & Liam", "30. Dezember 2026\nSchloss Hof\nam See",
                            PLAIN, (0.05, 0.4, 0.9, 0.55)))
check(texts(many) == ["Hochzeit von", "Emma & Liam", "30. Dezember 2026", "Schloss Hof", "am See"],
      "fünf Zeilen bleiben fünf Zeilen, in dieser Reihenfolge")
feet = [line[3] for line in many.lines]
check(feet == sorted(feet) and len(set(feet)) == 5, "und jede steht unter der vorigen")

narrow = (0.55, 0.55, 0.4, 0.4)
long = arrange(SHEET, Words("Maximiliane und Christopher", "", PLAIN, narrow))
check(len(long.lines) > 1 and near(long.size_mm, 5.0, 0.05),
      "ein langer Name wird umbrochen, bevor er kleiner wird")
small = arrange(SHEET, Words("Donaudampfschifffahrtsgesellschaft", "", PLAIN, narrow))
check(small.size_mm < 4.9, "ein Wort ohne Leerzeichen wird kleiner")
check(small.box[0] >= narrow[0] * SHEET[0] - 1
      and small.box[2] <= (narrow[0] + narrow[2]) * SHEET[0] + 1, "und bleibt in seinem Platz")

# -- the three sides -------------------------------------------------------------------
for side, where in (("left", 0), ("right", 1)):
    ends = [e[where] for e in edges(arrange(SHEET, Words(
        "Hochzeit von\nEmma & Liam", "30. Dezember 2026", replace(PLAIN, align=side), BAND)))]
    check(max(ends) - min(ends) < 1.5, f"{side}: alle Zeilen beginnen oder enden an einer Kante")
middles = [sum(e) / 2 for e in edges(many)]
check(max(middles) - min(middles) < 1.5, "zentriert: alle Zeilen haben dieselbe Mitte")
flush = arrange(SHEET, Words("Emma & Liam", "", replace(PLAIN, align="left"), BAND, (0.2, 0.8)))
check(near(edges(flush)[0][0], 0.2 * SHEET[0]), "links heißt bündig mit den Bildern darüber")

# -- where it stands -------------------------------------------------------------------
foot = [arrange(SHEET, Words(text, "", replace(PLAIN, stand="bottom", size_mm=3.0), BAND))
        for text in ("Eins", "Eins\nEins", "Eins\nEins\nEins")]
check(max(s.box[3] for s in foot) - min(s.box[3] for s in foot) < 1.5
      and foot[0].box[1] > foot[1].box[1] > foot[2].box[1],
      "am Fuß stehender Text wächst mit jeder Zeile nach oben")
moved = arrange(SHEET, Words("Emma & Liam", "30. Dezember 2026",
                             replace(PLAIN, dx=-0.1, dy=-0.3), BAND))
check(near(one.box[0] - moved.box[0], 0.1 * SHEET[0])
      and near(one.box[1] - moved.box[1], 0.3 * SHEET[1]) and near(moved.size_mm, one.size_mm, .01),
      "verschoben steht er genau so weit daneben, in derselben Größe")
for dx, dy in ((9, 0), (-9, 0), (0, 9), (0, -9)):
    far = arrange(SHEET, Words("Emma & Liam", "30. Dezember 2026",
                               replace(PLAIN, dx=dx, dy=dy, free=True), BAND)).box
    edge = EDGE_MM * MM - 1
    check(far[0] >= edge and far[1] >= edge and far[2] <= SHEET[0] - edge
          and far[3] <= SHEET[1] - edge, f"weit hinausgezogen ({dx}, {dy}) bleibt er auf dem Papier")

# -- as large as asked for -------------------------------------------------------------
tiny = (0.12, 0.7, 0.4, 0.07)
held = arrange(SHEET, Words("Emma & Liam", "2026", replace(PLAIN, size_mm=14.0), tiny))
free = arrange(SHEET, Words("Emma & Liam", "2026", replace(PLAIN, size_mm=14.0, free=True), tiny))
check(held.size_mm < 6, "ohne eigene Größe ist der vorgesehene Platz die Grenze")
check(near(free.size_mm, 14.0, 0.2), "selbst eingestellt wird der Text so groß wie verlangt")
huge = arrange(SHEET, Words("Emma & Liam", "2026", replace(PLAIN, size_mm=60.0, free=True), tiny))
check(huge.box[0] >= 0 and huge.box[2] <= SHEET[0] and huge.box[1] >= 0
      and huge.box[3] <= SHEET[1], "größer als das Blatt wird er nie")

# -- the plain sheets make room --------------------------------------------------------
for title, subtitle in (("Emma & Liam", "30. Dezember 2026"),
                        ("Hochzeit von\nEmma & Liam", "30. Dezember 2026\nSchloss Hof")):
    lines = title.count("\n") + subtitle.count("\n") + 2
    for size in (4.5, 6.5):
        for name, layout in build_layouts(size, captions.capitals_tall(title, subtitle)).items():
            area = layout.text_area
            if area is None:
                continue
            setting = arrange(layout.canvas, Words(title, subtitle, Style(size_mm=size),
                                                   (area.x, area.y, area.w, area.h)))
            photos = [frame.px(layout.canvas) for frame in layout.frames]
            check(setting.size_mm > size * 0.97 and not captions._touches(setting.box, photos),
                  f"{name}: {lines} Zeilen mit {size} mm passen und berühren kein Bild")

# -- every face there is ---------------------------------------------------------------
for font in FONTS:
    picture = captions.sample(font, "Größe Äpfel & Jörg", (352, 102), "#1E1B18")
    left, top, right, bottom = picture.getchannel("A").getbbox()
    check(picture.size == (352, 102) and left > 0 and top > 0 and right < 352 and bottom < 102,
          f"die Probe in „{FONTS[font]['name']}“ ist ganz zu sehen")

print(f"\n{checks} Prüfungen, alle bestanden.")
