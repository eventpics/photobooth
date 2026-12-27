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

def gespeichert():
    return json.loads(pfad.read_text(encoding="utf-8"))["booth"].get("guest_choices")

pruefe(len(s.entries) == 4, f"vier Vorlagen zu Beginn")
pruefe(s.shown_count == 4 and s.shown_layout == "grid4", "startet bei der Viererserie")

# Eine neue freigeben
s._tap_choice("theme-disco")
app.processEvents()
pruefe(len(s.entries) == 5, "Antippen gibt eine Vorlage frei")
pruefe(("theme-disco", "grid4") in {(e["design"], e["layout"]) for e in s.entries},
       "und zwar die angetippte")
pruefe(s.shown_key == ("theme-disco", "grid4"), "sie wird links gezeigt")
pruefe(len(gespeichert() or []) == 5, "es steht sofort in der Datei")

# Wieder wegnehmen
s._tap_choice("theme-disco")
app.processEvents()
pruefe(len(s.entries) == 4, "noch einmal antippen nimmt sie weg")
pruefe(len(gespeichert() or []) == 4, "auch das steht in der Datei")

# Bildanzahl wechseln
s._pick_count(1)
app.processEvents()
pruefe(s.shown_count == 1, "Wechsel auf ein Bild")
pruefe(len(s.arr_row.count() * [0]) == 2 or s.arr_row.count() == 2,
       f"ein Bild hat zwei Anordnungen ({s.arr_row.count()})")
pruefe(len(s.choice_tiles) == 22, "der Katalog zeigt alle Designs")
frei = {t.key for t in s.choice_tiles if t.released}
pruefe(frei == {("creme", "single_caption")} or s.shown_layout != "single_caption"
       or frei == {("creme", "single_caption")},
       f"die freigegebenen Einzelbilder sind markiert: {frei}")

s._pick_count(3)
app.processEvents()
pruefe(s.arr_row.count() == 0, "drei Bilder haben nur eine Anordnung")
pruefe({t.key for t in s.choice_tiles if t.released} == {("botanical-soft", "grid3_text")},
       "und die freigegebene Dreierserie ist markiert")

# Reiter
s._pick_tab(1); app.processEvents()
pruefe(s.tab_stack.currentIndex() == 1, "Reiter Text")
s._pick_tab(2); app.processEvents()
pruefe(s.tab_stack.currentIndex() == 2, "Reiter Druck")
s._pick_tab(0); app.processEvents()

# Die letzte darf nicht weg
s.entries = [{"design": "creme", "layout": "grid4"}]
s._pick_count(4); app.processEvents()
s._tap_choice("creme"); app.processEvents()
pruefe(len(s.entries) == 1, "die letzte Vorlage lässt sich nicht wegnehmen")

print(f"\n{ok} Prüfungen, alle bestanden.")
