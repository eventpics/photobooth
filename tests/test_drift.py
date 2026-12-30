"""Whether the box notices that the light has gone, and keeps quiet when it has not.

Plays whole evenings in a moment: a box calibrated in daylight, a wedding in
black suits, a dance with the lights out, a thumb on the lens. Needs numpy and
Pillow, nothing else. The booth has both:

    python3 tests/test_drift.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR))

from booth.drift import Drift  # noqa: E402
from booth.hardware.look import figures  # noqa: E402

checks = 0


def check(ok: bool, text: str) -> None:
    global checks
    checks += 1
    print(f"  {'ok  ' if ok else 'FALSCH'} {text}")
    if not ok:
        sys.exit(1)


class Box:
    """A booth reduced to its settings, its clock and what drift.py makes of them."""

    #: Calibrated in daylight: a third of the light in a photograph is the lamp's.
    DAY = {"lux": 313.0, "levels": [80.0, 40.0, 20.0], "white": 0, "yellow": 0.8,
           "sharp": 0.9, "room": 200.0, "usual": None}
    #: And in the evening, where nearly all of it is.
    NIGHT = {"lux": 172.0, "levels": [45.0, 22.0, 11.0], "white": 0, "yellow": 1.7,
             "sharp": 0.9, "room": 40.0, "usual": None}

    def __init__(self, look: dict | None, data: dict | None = None) -> None:
        self.data = data or {"camera": {"controls": {"ae_enable": False}}}
        self.now, self.saved = 0.0, 0
        if data is None:
            self.calibrate(look)
        self.drift = Drift(self, clock=lambda: self.now)

    def section(self, name: str) -> dict:
        return self.data.setdefault(name, {})

    def save(self) -> None:
        self.saved += 1

    def calibrate(self, look: dict | None) -> None:
        before = self.section("camera").get("measured") or {"at": 0}
        self.section("camera")["measured"] = {"at": before["at"] + 1,
                                              "look": dict(look) if look else None}

    @property
    def look(self) -> dict:
        return self.section("camera")["measured"]["look"]

    def photos(self, *stops: float, clothes: float = 0.0, sharp: float = 0.85,
               yellow: float = 0.0, white: int = 0) -> str:
        """Photographs so many stops from the calibration, in light or dark clothes.

        `white` says how many of the brighter levels have reached the end of
        the scale: they stay there, however much light is added.
        """
        for each in stops:
            levels = [level * 2 ** (each + clothes / 6) for level in self.look["levels"]]
            levels[:white] = [self.look["levels"][0] * 1.2] * white
            self.drift.photo({"lux": self.look["lux"] * 2 ** (each + clothes), "levels": levels,
                              "white": white, "yellow": self.look["yellow"] + yellow,
                              "sharp": sharp})
        return self.drift.state()["what"]

    def idle(self, minutes: float, lux: float) -> str:
        """Nobody is photographed, and the live picture is so light."""
        for _ in range(round(minutes * 20)):
            self.now += 3
            self.drift.room(lux)
        return self.drift.state()["what"]

    def stops(self) -> float:
        return self.drift.state()["stops"]


# -- the photographs tell ---------------------------------------------------------------
box = Box(None)
check(box.drift.state()["what"] == "" and not box.idle(30, 5.0),
      "nie eingemessen: die Box vergleicht nichts und meldet nichts")

box = Box(Box.DAY)
check(box.photos(0.1, -0.3, 0.2, -0.5, -0.2) == "", "Fotos wie beim Einmessen: keine Meldung")
box = Box(Box.DAY)
check(box.photos(*[-1.4] * 4) == "", "eine ganze Serie einer Gruppe ist noch kein Urteil")
check(box.photos(-1.4) == "dark", "fünf Fotos mit weniger als halb so viel Licht: „zu dunkel“")
check(box.photos(*[-0.8] * 7) == "dark", "wird es nur ein wenig heller, bleibt die Meldung")
check(box.photos(*[-0.5] * 7) == "", "passt es wieder, geht sie von selbst")
box = Box(Box.NIGHT)
check(box.photos(*[1.0] * 7) == "", "doppelt so viel Licht geht noch")
check(box.photos(*[1.4] * 7) == "bright", "mehr davon ist „zu hell“")
box = Box(Box.NIGHT)
check(box.photos(*[2.0] * 7, white=1) == "bright" and box.photos(*[2.0] * 7, white=3) == "bright",
      "auch dann, wenn die hellsten Stellen schon weiß sind und nicht heller werden können")
box = Box(Box.NIGHT)
check(box.photos(*[0.0] * 7, clothes=0.9, white=1) == "",
      "ein paar weiße Hemden dicht an der Leuchte lösen nichts aus")

box = Box(Box.DAY)
check(box.photos(*[0.0] * 5, clothes=-1.5) == "",
      "eine Gruppe in Schwarz ist im Schnitt dunkler, aber nicht zu dunkel")
check(box.photos(*[0.0] * 5, clothes=1.5) == "", "eine Gruppe in Weiß ist nicht zu hell")
box = Box(Box.DAY)
for clothes in (0.0, -1.0, 1.0, 0.0, -0.5):
    said = box.photos(-1.4, clothes=clothes)
check(said == "dark", "fehlt das Licht wirklich, fällt es bei gemischten Gruppen auf")

# -- and the colour of the light ------------------------------------------------------------
box = Box(Box.DAY)
check(box.photos(*[-0.5] * 7, yellow=0.4) == "", "ein wenig gelber: keine Meldung")
check(box.photos(*[-0.6] * 7, yellow=0.8) == "yellow",
      "Tageslicht weg, nicht halb so dunkel, aber gelb: „zu gelb“")
check(box.photos(*[-1.3] * 7, yellow=0.9) == "dark", "ist beides der Fall, geht dunkel vor")
box.drift.accept()
check(box.drift.state()["what"] == "" and box.photos(*[-1.3] * 7, yellow=0.9) == "",
      "„So lassen“ gilt dann für beides")
check(box.photos(*[0.0] * 7) == "" and box.photos(*[-0.6] * 7, yellow=0.8) == "yellow",
      "war das Tageslicht dazwischen wieder da, gilt es nicht mehr")
box = Box(Box.NIGHT)
check(box.photos(*[0.5] * 7, yellow=-0.8) == "blue",
      "abends eingemessen, am nächsten Tag Tageslicht: „zu blau“")
box = Box({**Box.DAY, "yellow": None})
for _ in range(7):
    box.drift.photo({**Box.DAY, "yellow": 2.0})
check(box.drift.state()["what"] == "" and box.drift.state()["colour"] is None,
      "ohne gemessene Farbe wird über die Farbe nicht geurteilt")

# -- the room tells -----------------------------------------------------------------------
box = Box(Box.DAY)
check(box.idle(12, 180.0) == "" and box.look["usual"] == 180.0 and box.saved == 1,
      "nach dem Einmessen merkt sich die Box einmal, wie hell der Raum ohne Gäste ist")
for lux in range(170, 10, -10):
    said = box.idle(12, float(lux))
    if said:
        break
check(said == "dark" and lux <= 60,
      f"nachmittags eingemessen, abends finster, kein einziges Foto: „zu dunkel“ bei {lux} lx")
check(-1.35 < box.stops() < -0.95, f"erwartet werden {box.stops()} Blenden")

later = Box(None, data=box.data)
check(later.drift.state()["what"] == "" and later.idle(2, 12.0) == "",
      "nach einem Neustart schaut die Box erst drei Minuten zu")
check(later.idle(2, 12.0) == "dark" and later.saved == 0, "und meldet sich dann wieder")

box = Box(Box.NIGHT)
box.idle(12, 30.0)
check(box.idle(12, 60.0) == "", "eine Lampe mehr im Raum: noch keine Meldung")
check(box.idle(12, 200.0) == "bright", "abends eingemessen, mittags Sonne: „zu hell“")

box = Box(Box.DAY)
box.idle(12, 180.0)
check(box.idle(4, 3.0) == "" and box.idle(8, 180.0) == "",
      "vier Minuten Tanz im Dunkeln: keine Meldung")
check(box.idle(4, 25.0) == "", "vier Minuten steht jemand vor der Linse: keine Meldung")

# The photographs know better than the room.
box = Box(Box.DAY)
box.idle(12, 180.0)
box.idle(12, 45.0)
check(box.drift.state()["what"] == "" and -0.95 < box.stops() < -0.6,
      f"das Tageslicht geht: erwartet werden {box.stops()} Blenden")
check(box.photos(0.0, 0.1, 0.0, 0.0, 0.1) == "" and abs(box.stops()) < 0.1,
      "sind die Fotos trotzdem richtig, glaubt die Box den Fotos")
check(box.idle(30, 45.0) == "" and abs(box.stops()) < 0.1, "und bleibt auch danach dabei")
check(box.idle(12, 5.0) == "dark", "bis es noch einmal viel dunkler wird")

# -- the host decides ----------------------------------------------------------------------
box = Box(Box.DAY)
box.photos(*[-1.2] * 7)
box.drift.accept()
check(box.drift.state()["what"] == "" and box.photos(-1.3, -1.1, -1.4, -1.2, -1.3) == "",
      "„So lassen“: die Meldung kommt für dieses Licht nicht wieder")
check(box.photos(*[-2.3] * 7) == "dark", "erst wenn noch einmal die Hälfte fehlt")
box.drift.accept()
box.photos(*[0.0] * 7)
check(box.photos(*[-1.2] * 7) == "dark",
      "war das Licht dazwischen wieder da, gilt „So lassen“ nicht mehr")
box.calibrate(Box.NIGHT)
check(box.drift.state()["what"] == "" and box.photos(0.0, 0.1) == "",
      "neu eingemessen: alles beginnt von vorne")
check(box.photos(*[-1.5] * 7) == "dark", "und wird es noch einmal dunkler, meldet sie sich wieder")
box.section("camera")["controls"]["ae_enable"] = True
check(box.drift.state()["what"] == "", "regelt die Kamera selbst nach, gibt es nichts zu melden")

# -- sharp or not --------------------------------------------------------------------------
box = Box(Box.DAY)
check(box.photos(0, 0, 0, 0, sharp=0.4) == "", "eine unscharfe Serie ist noch kein Urteil")
check(box.photos(0, sharp=0.4) == "blurred", "fünf Fotos hintereinander: „unscharf“")
check(box.photos(0, sharp=0.9) == "", "ein scharfes Foto, und die Meldung geht")
check(box.photos(0, 0, 0, 0, sharp=0.4) == "", "vier Leute, die springen, lösen nichts aus")
box.photos(0, 0, sharp=0.4)
box.drift.accept()
check(box.drift.state()["what"] == "" and box.photos(0, 0, 0, 0, 0, sharp=0.9) == "",
      "nach dem Abwischen entscheiden die nächsten Fotos")
box = Box({**Box.DAY, "sharp": None})
check(box.photos(*[0] * 7, sharp=0.2) == "",
      "ohne gemessene Schärfe wird über die Schärfe nicht geurteilt")

# -- the figures themselves ----------------------------------------------------------------
W, H = 1944, 1296


def scene(light: float, blur: float = 0.0, blank: bool = False) -> np.ndarray:
    """Cloth and hair in front of a wall, in so much light."""
    picture = np.full((H, W), 0.18)
    if not blank:
        rng = np.random.default_rng(3)
        across, down = np.arange(W), np.arange(H)[:, None]
        for top in range(0, H, 162):
            for left in range(0, W, 162):
                part = np.s_[top:top + 162, left:left + 162]
                shade, thread = rng.choice((0.05, 0.12, 0.3)), rng.uniform(4, 14)
                lean, fold = rng.uniform(-1, 1), rng.uniform(60, 160)
                weave = np.sin((across + lean * down) * 2 * np.pi / thread)
                drape = np.sin((across - down) * 2 * np.pi / fold)
                picture[part] = (shade * (1 + 0.5 * weave + 0.6 * drape))[part]
    picture = np.clip(picture * light, 0, 1)
    coded = np.where(picture <= 0.0031308, picture * 12.92, 1.055 * picture ** (1 / 2.4) - 0.055)
    image = Image.fromarray(np.round(coded * 255).astype(np.uint8))
    grey = np.asarray(image.filter(ImageFilter.GaussianBlur(blur)) if blur else image)
    return np.repeat(grey[..., None], 3, axis=2)


SEEN = {"Lux": 300.0, "ExposureTime": 10000, "AnalogueGain": 4.0, "DigitalGain": 1.0}
normal = figures(scene(1.0), SEEN)
half = figures(scene(0.5), SEEN)
half_long = figures(scene(1.0), {**SEEN, "ExposureTime": 20000})
check(0.45 < half["levels"][0] / normal["levels"][0] < 0.55,
      "halbes Licht ist in den Zahlen halb so viel")
check(0.45 < half_long["levels"][0] / normal["levels"][0] < 0.55,
      "auch dann, wenn doppelt so lang belichtet wurde")
check([figures(scene(light), SEEN)["white"] for light in (1, 4, 8, 20)] == [0, 1, 2, 3],
      "je mehr weiß geworden ist, desto weniger Helligkeiten zählen noch")


def coloured(red: float, blue: float, gains: tuple = (2.0, 2.0), dress: bool = False) -> float:
    """What the figures say about the colour of the light in such a picture."""
    picture = (scene(1.0) * np.array([red, 1.0, blue]) ** (1 / 2.4)).round().astype(np.uint8)
    if dress:
        picture[400:1000, 700:1100] = (150, 20, 30)
    return figures(picture, {**SEEN, "ColourGains": gains})["yellow"]


white, warm = coloured(1.0, 1.0), coloured(1.0, 0.5)
check(abs(white) < 0.05 and 0.85 < warm - white < 1.15,
      f"halb so viel Blau ist eine Blende gelber: {warm - white:.2f}")
check(abs(coloured(1.0, 1.0, gains=(2.0, 4.0)) - white - 1.0) < 0.05,
      "gleicht die Kamera ein gelbes Licht aus, bleibt es in den Zahlen gelb")
check(abs(coloured(1.0, 1.0, dress=True) - white) < 0.2, "ein rotes Kleid ist noch kein gelbes Licht")
found = [figures(scene(1.0, blur), SEEN)["sharp"] for blur in (0.0, 1.5, 4.0)]
check(found[0] > found[1] > found[2] and found[2] < 0.6 * found[0],
      "je unschärfer das Bild, desto kleiner die Zahl: "
      + ", ".join(f"{each:.2f}" for each in found))
check(figures(scene(1.0, blank=True), SEEN)["sharp"] is None, "eine leere Wand ist nichts von beidem")

print(f"\n{checks} Prüfungen, alle bestanden.")
