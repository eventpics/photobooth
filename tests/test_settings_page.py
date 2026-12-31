"""The picture page: does tapping a template actually do anything.

Needs no camera, no printer and no config.json. It works on the example
configuration, so what is set on the booth makes no difference. The thumbnails
the warm-up drew are used where there are any, which saves drawing them again.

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
from booth.later import wait_for_writes

arbeit = Path(tempfile.mkdtemp(prefix="test-"))
cfg = json.loads(Path(WURZEL, "config.example.json").read_text(encoding="utf-8"))
cfg["app"].update(mock=True, first_start=False)
cfg["app"]["capture_dir"] = str(arbeit / "captures")
cfg["booth"]["guest_choices"] = [
    {"design": "christmas-fir", "layout": "grid4"},
    {"design": "creme", "layout": "single_caption"},
    {"design": "botanical-soft", "layout": "grid3_text"},
    {"design": "birthday-confetti", "layout": "grid4"},
]
ziel = arbeit / "captures" / "layouts"
ziel.parent.mkdir(parents=True, exist_ok=True)
drawn = Path(WURZEL, "captures", "layouts")
if drawn.is_dir():
    shutil.copytree(drawn, ziel, dirs_exist_ok=True)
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


def datei():
    wait_for_writes()
    return json.loads(pfad.read_text(encoding="utf-8"))["booth"]


def gespeichert():
    return datei().get("guest_choices")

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
pruefe(s.arr_row.count() == 0, "ein Bild hat nur eine Anordnung")
pruefe(len([k for k in s.choice_tiles if not k.scene]) == 23,
       "der Katalog zeigt alle Hintergründe und das randlose Bild")
frei = {t.key for t in s.choice_tiles if t.released}
pruefe(frei == {("creme", "single_caption")},
       f"das freigegebene Einzelbild ist markiert: {frei}")

s._pick_count(2)
app.processEvents()
pruefe([s.arr_row.itemAt(i).widget().text() for i in range(s.arr_row.count())]
       == ["Nebeneinander", "Übereinander"], "zwei Bilder gibt es in zwei Anordnungen")
s.arr_row.itemAt(1).widget().click()
app.processEvents()
pruefe(s.shown_layout == "stack2" and any(t.key[1] == "stack2" for t in s.choice_tiles),
       "und die zweite lässt sich wählen")

# Nach Anlass filtern
s._pick_count(3); s._pick_group("Runde Geburtstage")
app.processEvents()
pruefe([t.design["name"] for t in s.choice_tiles]
       == [f"{n}. Geburtstag" for n in (18, 20, 30, 40, 50, 60, 70, 80, 90)],
       "der Filter zeigt die runden Geburtstage, von 18 bis 90")
pruefe(s.shown_key in {t.key for t in s.choice_tiles},
       "und links steht eine Vorlage, die auch im Katalog zu sehen ist")
for anlass in s.data["groups"]:
    s._pick_group(anlass)
    pruefe(all(t.key for t in s.choice_tiles) and (s.choice_tiles or anlass == "Silvester"),
           f"Filter {anlass}: {len(s.choice_tiles)} Vorlagen mit drei Bildern")
s._pick_group(s.ALL)
app.processEvents()
alle = [t.key for t in s.choice_tiles]
pruefe(len(alle) == len(set(alle)), "ohne Filter steht jede Vorlage genau einmal da")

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
for reiter, name in ((s.TAB_ORDER, "Reihenfolge"), (s.TAB_TEXT, "Text"),
                     (s.TAB_PRINT, "Druck"), (s.TAB_TEMPLATES, "Vorlagen")):
    s.tabs.buttons[reiter].click(); app.processEvents()
    pruefe(s.tab_stack.currentIndex() == reiter and s.tabs.buttons[reiter].text() == name,
           f"Reiter {name}")

# Die letzte darf nicht weg
s.entries = [{"design": "creme", "layout": "grid4"}]
s._pick_count(4); app.processEvents()
tippe("creme"); app.processEvents()
pruefe(len(s.entries) == 1, "die letzte Vorlage lässt sich nicht wegnehmen")


# -- Die Reihenfolge der Gästeleiste ------------------------------------------
# Das Schieben mit dem Finger prüft test_touch.py, hier geht es um die Liste.
# Frisch freigeben, egal wie die Schritte davor sie hinterlassen haben.
kachel = tippe(design="christmas-fir")
if not kachel.released:
    tippe(design="christmas-fir")
namen = [l["design_name"] for l in backend.session.available_layouts()]
pruefe(namen[-1] == "Tannenzweige", "neu freigegeben steht hinten")
s._pick_tab(s.TAB_ORDER); app.processEvents()
pruefe(s.order_grid.order[-1] == ("christmas-fir", "grid4"),
       "auch im Reiter Reihenfolge steht sie hinten")
s._arranged([s.order_grid.order[-1]] + s.order_grid.order[:-1]); app.processEvents()
namen = [l["design_name"] for l in backend.session.available_layouts()]
pruefe(namen[0] == "Tannenzweige", "nach vorn geschoben steht sie vorn")
pruefe(gespeichert()[0].get("design") == "christmas-fir",
       "die neue Reihenfolge ist gespeichert")
s._pick_tab(s.TAB_TEMPLATES); app.processEvents()


# -- The size of the caption ---------------------------------------------------
# Taller letters leave the pictures less room, and the tiles have to show it.
def felder():
    return [k.layout_data["frames"] for k in s.choice_tiles if not k.scene]


s._pick_count(4); app.processEvents()
vorher = felder()
s._pick_tab(s.TAB_TEXT); app.processEvents()
s.size_ctl.changed.emit(9.0); app.processEvents()
s._pick_tab(s.TAB_TEMPLATES); app.processEvents()
pruefe(datei()["caption_size_mm"] == 9.0,
       "die neue Schriftgröße ist gespeichert")
pruefe(len(felder()) == len(vorher) and felder() != vorher,
       "und die Kacheln zeigen die Bilder entsprechend kleiner")

print(f"\n{ok} Prüfungen, alle bestanden.")
shutil.rmtree(arbeit, ignore_errors=True)
sys.stdout.flush()
os._exit(0)                 # some of its threads would still like to draw
