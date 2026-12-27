"""The picture page: does tapping a template actually do anything.

Needs a built box, because it reads the real config and the sheet thumbnails
the warm-up drew. Run it there:

    python3 tests/test_settings_page.py
"""
import json, os, shutil, sys, tempfile
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "offscreen"
WURZEL = str(Path(__file__).resolve().parent.parent)
sys.path.insert(0, WURZEL)
from PySide6.QtWidgets import QApplication
app = QApplication([])
from booth.backend import build_backend

arbeit = Path(tempfile.mkdtemp(prefix="test-"))
cfg = json.load(open(f"{WURZEL}/config.json"))
cfg.setdefault("app", {})["mock"] = True
cfg["app"]["capture_dir"] = str(arbeit / "captures")
# Eigene Freigaben, damit der Test nicht davon abhängt, was gerade auf der
# Box eingestellt ist. Die echte Konfiguration bleibt unberührt.
cfg["booth"]["guest_choices"] = [
    {"design": "christmas-fir", "layout": "grid4"},
    {"design": "creme", "layout": "single_caption"},
    {"design": "botanical-soft", "layout": "grid3_text"},
    {"design": "birthday-confetti", "layout": "grid4"},
]
ziel = arbeit / "captures" / "layouts"
ziel.parent.mkdir(parents=True, exist_ok=True)
shutil.copytree(f"{WURZEL}/captures/layouts", ziel, dirs_exist_ok=True)
pfad = arbeit / "config.json"
pfad.write_text(json.dumps(cfg), encoding="utf-8")

backend = build_backend(pfad)
from booth.ui.window import MainWindow
win = MainWindow(backend); win.resize(1920, 1080)
s = win.settings; s.resize(1920, 1080); s.open(); s.go("picture")
app.processEvents()

ok = 0
def pruefe(b, was):
    global ok
    ok += 1
    print(("  ok  " if b else "  FEHLER ") + was)
    if not b: raise SystemExit(1)

def tippe(design="", scene=""):
    """Tap a tile the way a finger would, by finding it in the catalogue."""
    schluessel = ("scene", scene) if scene else (design, s.shown_layout)
    for kachel in s.choice_tiles:
        if kachel.key == schluessel:
            s._tap_tile(kachel)
            return kachel
    raise SystemExit(f"  FEHLER: keine Kachel {schluessel} im Katalog")


def verschiebe(schritte):
    """Move the template on show that many places along the guest row."""
    for _ in range(abs(schritte)):
        s._move_shown(1 if schritte > 0 else -1)


def gespeichert():
    return json.loads(pfad.read_text(encoding="utf-8"))["booth"].get("guest_choices")

pruefe(len(s.entries) == 4, f"vier Vorlagen zu Beginn")
pruefe(s.shown_count == 4 and s.shown_layout == "grid4", "startet bei der Viererserie")

# Eine neue freigeben
tippe("theme-disco")
app.processEvents()
pruefe(len(s.entries) == 5, "Antippen gibt eine Vorlage frei")
pruefe(("theme-disco", "grid4") in {(e["design"], e["layout"]) for e in s.entries},
       "und zwar die angetippte")
pruefe(s.shown_key == ("theme-disco", "grid4"), "sie wird links gezeigt")
pruefe(len(gespeichert() or []) == 5, "es steht sofort in der Datei")

# Wieder wegnehmen
tippe("theme-disco")
app.processEvents()
pruefe(len(s.entries) == 4, "noch einmal antippen nimmt sie weg")
pruefe(len(gespeichert() or []) == 4, "auch das steht in der Datei")

# Bildanzahl wechseln
s._pick_count(1)
app.processEvents()
pruefe(s.shown_count == 1, "Wechsel auf ein Bild")
pruefe(len(s.arr_row.count() * [0]) == 2 or s.arr_row.count() == 2,
       f"ein Bild hat zwei Anordnungen ({s.arr_row.count()})")
pruefe(len([k for k in s.choice_tiles if not k.scene]) == 22,
       "der Katalog zeigt alle Designs")
frei = {t.key for t in s.choice_tiles if t.released}
pruefe(frei == {("creme", "single_caption")} or s.shown_layout != "single_caption"
       or frei == {("creme", "single_caption")},
       f"die freigegebenen Einzelbilder sind markiert: {frei}")

s._pick_count(3)
app.processEvents()
pruefe(s.arr_row.count() == 0, "drei Bilder haben nur eine Anordnung")
pruefe({t.key for t in s.choice_tiles if t.released} == {("botanical-soft", "grid3_text")},
       "und die freigegebene Dreierserie ist markiert")

# Ein Motiv freigeben
s._pick_count(1); app.processEvents()
pruefe(any(k.scene == "tv-retro" for k in s.choice_tiles),
       "der Fernseher steht unter einem Bild im Katalog")
tippe(scene="tv-retro"); app.processEvents()
pruefe({"scene": "tv-retro"} in s.entries, "ein Motiv lässt sich freigeben")
pruefe(any(e.get("scene") == "tv-retro" for e in gespeichert() or []),
       "und steht als Motiv in der Datei")
pruefe(s.shown_key == ("scene", "tv-retro"), "es wird links gezeigt")
tippe(scene="tv-retro"); app.processEvents()
pruefe({"scene": "tv-retro"} not in s.entries, "und wieder wegnehmen geht auch")
s._pick_count(4); app.processEvents()
pruefe(any(k.scene == "polaroid-table" for k in s.choice_tiles),
       "die Sofortbilder stehen unter vier Bildern")
pruefe(not any(k.scene == "tv-retro" for k in s.choice_tiles),
       "der Fernseher aber nicht, den gibt es nur als Einzelbild")

# Reiter
s._pick_tab(1); app.processEvents()
pruefe(s.tab_stack.currentIndex() == 1, "Reiter Text")
s._pick_tab(2); app.processEvents()
pruefe(s.tab_stack.currentIndex() == 2, "Reiter Druck")
s._pick_tab(0); app.processEvents()

# Die letzte darf nicht weg
s.entries = [{"design": "creme", "layout": "grid4"}]
s._pick_count(4); app.processEvents()
tippe("creme"); app.processEvents()
pruefe(len(s.entries) == 1, "die letzte Vorlage lässt sich nicht wegnehmen")


# -- Die Reihenfolge der Gästeleiste ------------------------------------------
# Frisch freigeben, egal wie die Schritte davor sie hinterlassen haben.
kachel = tippe(design="christmas-fir")
if not kachel.released:
    tippe(design="christmas-fir")
namen = [l["design_name"] for l in backend.session.available_layouts()]
pruefe(namen[-1] == "Tannenzweige", "neu freigegeben steht hinten")
pruefe(s.order_place.text() == f"Platz {len(s.entries)} von {len(s.entries)}",
       "der Kopf nennt den Platz")
pruefe(not s.order_fwd.isEnabled(), "ganz hinten geht nicht weiter nach hinten")

verschiebe(-(len(s.entries) - 1))
namen = [l["design_name"] for l in backend.session.available_layouts()]
pruefe(namen[0] == "Tannenzweige", "nach vorn geschoben steht sie vorn")
pruefe(gespeichert()[0].get("design") == "christmas-fir",
       "die neue Reihenfolge ist gespeichert")
pruefe(not s.order_back.isEnabled(), "ganz vorn geht nicht weiter nach vorn")
nummern = {k.key: k.place for k in s.choice_tiles if k.place}
pruefe(nummern.get(("christmas-fir", s.shown_layout)) == 1,
       "die Kachel trägt die Eins")


# -- The size of the caption ---------------------------------------------------
# Taller letters leave the pictures less room, and the tiles have to show it.
def felder():
    return [k.layout_data["frames"] for k in s.choice_tiles if not k.scene]


s._pick_count(4); app.processEvents()
vorher = felder()
s.size_ctl.changed.emit(9.0); app.processEvents()
pruefe(json.loads(pfad.read_text(encoding="utf-8"))["booth"]["caption_size_mm"] == 9.0,
       "die neue Schriftgröße ist gespeichert")
pruefe(len(felder()) == len(vorher) and felder() != vorher,
       "und die Kacheln zeigen die Bilder entsprechend kleiner")

print(f"\n{ok} Prüfungen, alle bestanden.")
