#!/usr/bin/env python3
"""The guests' menu: migration, mixing, and the caption style per entry.

    python3 tests/test_choices.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from booth.choices import (Caption, Choice, from_config as resolve_from,
                           migrate, resolve)  # noqa: E402
from booth.layouts import build_layouts  # noqa: E402
from booth.session import BoothSettings  # noqa: E402

GEPRUEFT = 0


def pruefe(bedingung: bool, was: str) -> None:
    global GEPRUEFT
    GEPRUEFT += 1
    if not bedingung:
        print(f"  FEHLGESCHLAGEN: {was}")
        raise SystemExit(1)
    print(f"  ok  {was}")


def main() -> None:
    bekannt = set(build_layouts(4.5).keys())
    print(f"  (Aufteilungen in diesem Stand: {', '.join(sorted(bekannt))})")

    # 1. A box that has never been touched keeps exactly what it had
    alt = BoothSettings()
    alt.enabled_layouts = ["single", "grid4"]
    alt.background_style = "christmas-fir"
    gewandelt = resolve(alt, bekannt)
    pruefe(len(gewandelt) == 2, "zwei freigegebene Aufteilungen werden zwei Einträge")
    pruefe(all(c.design == "christmas-fir" for c in gewandelt),
           "beide behalten den eingestellten Hintergrund")
    pruefe([c.layout for c in gewandelt] == ["single", "grid4"],
           "die Reihenfolge bleibt erhalten")

    # 2. Nothing released at all still gives a usable box
    leer = BoothSettings()
    leer.enabled_layouts = []
    leer.background_style = "creme"
    pruefe(len(resolve(leer, bekannt)) == 1, "ohne Freigabe bleibt ein Eintrag übrig")

    # 3. Several entries at once, mixed, is the normal case
    neu = BoothSettings()
    neu.guest_choices = [
        {"scene": "tv-retro"},
        {"scene": "polaroid-table"},
        {"design": "christmas-fir", "layout": "grid4"},
        {"design": "creme", "layout": "grid4"},
        {"design": "botanical-soft", "layout": "grid4"},
    ]
    liste = resolve(neu, bekannt)
    pruefe(len(liste) == 5, "fünf Einträge nebeneinander")
    pruefe(sum(1 for c in liste if c.is_scene) == 2, "zwei davon sind Motive")
    pruefe(sum(1 for c in liste if c.layout == "grid4") == 3,
           "drei Viererserien mit drei verschiedenen Hintergründen")
    pruefe(len({c.id for c in liste}) == 5, "alle fünf haben eine eigene Kennung")

    # 3b. A scene that is not installed must not take the box down
    fehlend = resolve_from([{"scene": "gibtsnicht"},
                            {"design": "creme", "layout": "grid4"}], bekannt)
    pruefe(len(fehlend) == 1, "ein fehlendes Motiv wird übersprungen")

    # 4. guest_choices wins over the old settings
    neu.enabled_layouts = ["single"]
    pruefe(len(resolve(neu, bekannt)) == 5,
           "die neue Liste sticht die alten Einstellungen")

    # 5. The caption style per entry, and what it inherits
    rahmen = BoothSettings()
    rahmen.caption_font = "serif"
    rahmen.caption_colour = ""
    rahmen.caption_size_mm = 4.5
    schlicht = Choice(layout="grid4", design="creme")


    def aussehen(eintrag):
        stil = eintrag.style(rahmen)
        return stil.font, stil.colour, stil.size_mm

    def text(eintrag):
        worte = eintrag.words(rahmen)
        return worte.title, worte.subtitle

    pruefe(aussehen(schlicht) == ("serif", "", 4.5),
           "ein Eintrag ohne eigene Angaben erbt alles vom Event")
    eigen = Choice(layout="grid4", design="creme",
                   caption=Caption(font="script", size_mm=6.0))
    pruefe(aussehen(eigen) == ("script", "", 6.0),
           "eigene Schrift und Größe stechen, die Farbe wird weiter geerbt")

    # 5a. The words of its own, and an empty text that is meant to be empty
    rahmen.event_title, rahmen.event_subtitle = "Emma & Liam", "Am See"
    pruefe(text(schlicht) == ("Emma & Liam", "Am See"),
           "ein Eintrag ohne eigenen Text trägt den vom Event")
    lisa = Choice(layout="single_caption", design="creme",
                  caption=Caption(title="Lisa wird 30", subtitle=""))
    pruefe(text(lisa) == ("Lisa wird 30", ""),
           "ein eigener Titel sticht, ein leerer Untertitel bleibt leer")
    rahmen.caption_colour = "#5E7A5A"
    pruefe(Choice(layout="grid4", design="creme",
                  caption=Caption(colour="")).style(rahmen).colour == ""
           and schlicht.style(rahmen).colour == "#5E7A5A",
           "„Automatisch“ geht auch nur für eine, obwohl das Event eine Farbe hat")
    pruefe(resolve_from([lisa.to_dict()], bekannt)[0] == lisa,
           "der leere Untertitel übersteht Speichern und Lesen")

    # 5c. A scene takes the words of the event, but keeps its own lettering
    fernseher = Choice(layout="", scene="tv-retro")
    pruefe(text(fernseher) == ("Emma & Liam", "Am See"),
           "ein Motiv trägt den Text vom Event")
    pruefe(fernseher.style(rahmen).colour != "#5E7A5A" and fernseher.style(rahmen).capitals,
           "aber in seiner eigenen Schrift und Farbe")
    bunt = Choice(layout="", scene="tv-retro", caption=Caption(font="script", colour="#112233"))
    pruefe(aussehen(bunt)[:2] == ("script", "#112233") and bunt.style(rahmen).shadow is None,
           "außer der Gastgeber wählt für dieses Motiv etwas anderes")
    kino = Choice(layout="", scene="cinema")
    pruefe(kino.words(rahmen).empty, "ein Motiv ohne Platz für Text trägt keinen")
    pruefe(not Choice(layout="", scene="cinema",
                      caption=Caption(shown=True)).words(rahmen).empty,
           "es sei denn, er wird eigens eingeschaltet")
    pruefe(Choice(layout="grid4", design="creme",
                  caption=Caption(shown=False)).words(rahmen).empty,
           "und ausschalten lässt er sich überall")

    # 5d. Alignment and place survive the file, nonsense does not
    gerueckt = Choice(layout="grid4", design="creme",
                      caption=Caption(align="right", dx=0.1, dy=-0.05))
    pruefe(resolve_from([gerueckt.to_dict()], bekannt)[0] == gerueckt,
           "Ausrichtung und Platz überstehen Speichern und Lesen")
    krumm = resolve_from([{"design": "creme", "layout": "grid4",
                          "caption": {"align": "schräg", "dx": "weit", "dy": 40}}], bekannt)[0]
    pruefe(krumm.caption.align is None and krumm.caption.dx is None and krumm.caption.dy == 1.0,
           "unsinnige Angaben dazu werden übergangen oder begrenzt")

    # 5b. The same design twice, styled differently, stays two entries
    zwei = resolve_from([{"design": "creme", "layout": "grid4"},
                        {"design": "creme", "layout": "grid4",
                         "caption": {"font": "script"}}], bekannt)
    pruefe(len(zwei) == 2, "dasselbe Design zweimal, verschieden beschriftet")
    pruefe(zwei[0].id != zwei[1].id, "und sie haben verschiedene Kennungen")
    pruefe(Choice(layout="grid4", design="creme").id == "creme:grid4",
           "ohne eigene Beschriftung bleibt die Kennung lesbar")

    # 6. It survives a round trip through the config
    zurueck = resolve_from([eigen.to_dict()], bekannt)[0]
    pruefe(zurueck == eigen, "ein Eintrag übersteht Speichern und Lesen unverändert")
    pruefe("caption" not in schlicht.to_dict(),
           "ein Eintrag ohne eigene Angaben schreibt keinen leeren Block")

    # 7. Rubbish in the file must not stop the box
    kaputt = resolve_from([{"design": "creme", "layout": "gibtsnicht"},
                          {"design": "gibtsauchnicht", "layout": "grid4"},
                          "kein Objekt",
                          {"design": "creme", "layout": "grid4"}], bekannt)
    pruefe(len(kaputt) == 1, "unbekannte Namen werden übersprungen, der Rest bleibt")

    # 8. Migration never invents a background that does not exist
    weg = migrate(["grid4"], "ein-geloeschtes-design", bekannt)
    pruefe(weg[0].design == "", "ein verschwundener Hintergrund wird nicht erfunden")

    print(f"\n{GEPRUEFT} Prüfungen, alle bestanden.")


if __name__ == "__main__":
    main()
