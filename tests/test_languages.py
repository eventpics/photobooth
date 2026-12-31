"""Is every text of the booth there in every language?

The German texts stand in the code, wrapped in tr(), mark() or plural(). This
reads them out of the source and compares them with booth/languages: nothing
may be missing, nothing left over, and every translation has to take the same
values as the German text. It also finds German texts that nobody wrapped.

    python3 tests/test_languages.py
    python3 tests/test_languages.py --missing fr

The second form prints what still has to be translated, in the order of the
code, ready to be filled in.
"""
from __future__ import annotations

import ast
import json
import re
import string
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from booth import language

FILES = [*sorted((ROOT / "booth").rglob("*.py")), ROOT / "autostart" / "boot-splash.py"]

#: German that is meant for people who work on the box, or that is a name.
NOT_SHOWN = {
    "booth/language.py": r".*",
    "booth/ui/app.py": r"Pfad zur config\.json|Im Fenster statt .*|Fester Zoomfaktor .*",
    "booth/ui/keyboard.py": r"1234567890ß|qwertzuiopü|asdfghjklöä|[^ a-zA-Z]+",
    "booth/hardware/system.py": r"Fotobox Touchscreen",
    "booth/admin.py": r"Schlicht|Kamera|Bilder und Druck|Licht",
    "booth/backend.py": r"aus",
    "booth/eventpics.py": r"schlüssel",
    "booth/journal.py": r"\s*CREATE TABLE.*",
    "booth/ui/guest.py": r"aus",
    "booth/overlays.py": r"Hochzeit|Geburtstag|Runde Geburtstage|Weihnachten|Silvester|Party"
                         r"|Schlicht",
    "booth/ui/settings.py": r"Schlicht|Kamera|Licht|Bilder und Druck|EventPics-Galerie|Ablauf",
    "booth/usb.py": r"Fotobox",
}
#: What gives a German text away.
GERMAN = re.compile(
    r"[äöüÄÖÜß„]|\b(der|die|das|den|dem|ein|eine|einen|ist|sind|wird|und|oder|nicht|kein|keine"
    r"|noch|mit|für|von|vom|zum|zur|auf|aus|bei|nach|wie|was|bitte|Bild|Bilder|Fotobox|Leuchte"
    r"|Drucker|Kamera|Einstellungen|Farbe|Vorlage|Vorlagen|Fehler|Netz|Abbrechen|Weiter|Fertig"
    r"|Ja|Nein|Heute|Gestern|Druck|Text|Licht|Speicher|Uhr)\b")
#: A translation may say a day another way round than German does.
MAY_DIFFER = {"am {day}.{month}. um {time} Uhr"}
#: French has a space here, and the line must not break at it.
FRENCH_GAP = re.compile(r" [:;?!»%]|« ")

done = 0
faults: list[str] = []


def german(text: str) -> bool:
    """Capitals as well: the big button says WEITER."""
    return bool(GERMAN.search(text) or text.isupper() and GERMAN.search(text.capitalize()))


def check(ok: bool, text: str, detail: str = "") -> None:
    global done
    done += 1
    if not ok:
        faults.append(f"{text}{': ' + detail if detail else ''}")


def called(node: ast.AST) -> str:
    return node.func.id if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) else ""


def constants(node: ast.AST) -> list[ast.Constant] | None:
    """The plain texts an argument can be, or None for a value from a table."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node]
    if isinstance(node, ast.IfExp):
        both = [constants(node.body), constants(node.orelse)]
        return None if None in both else both[0] + both[1]
    if isinstance(node, ast.JoinedStr):
        raise SystemExit(f"  FEHLER ein f-String in tr(), Zeile {node.lineno}")
    return None


def texts() -> dict[str, tuple[str, set[str] | None]]:
    """Every text of the booth: where it stands, and the values it is given."""
    found: dict[str, tuple[str, set[str] | None]] = {}
    for path in FILES:
        name = str(path.relative_to(ROOT))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            kind = called(node)
            if kind not in ("tr", "mark", "plural"):
                continue
            given: set[str] | None = {k.arg for k in node.keywords if k.arg and k.arg != "about"}
            if any(k.arg is None for k in node.keywords) or kind == "mark":
                given = None                     # only known where it is shown
            slots = node.args[1:3] if kind == "plural" else node.args[:1]
            if kind == "plural" and given is not None:
                given |= {"n"}
            for slot in slots:
                for text in constants(slot) or []:
                    where, before = found.get(text.value, (f"{name}:{node.lineno}", given))
                    found[text.value] = (where, before if before is not None else given)
    for path in sorted((ROOT / "booth" / "assets" / "scenes").glob("*.json")):
        scene = json.loads(path.read_text(encoding="utf-8"))
        for text in (scene["name"], scene["description"], *scene["groups"]):
            found.setdefault(text, (path.name, {"n"} if "{n}" in text else set()))
    return found


def values(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def unwrapped() -> list[str]:
    """German in the code that goes past tr()."""
    out = []
    for path in FILES:
        name = str(path.relative_to(ROOT))
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and german(node.value)):
                continue
            up, inside = node, False
            while up in parents and not isinstance(up, ast.stmt):
                up = parents[up]
                if called(up) in ("tr", "mark", "plural"):
                    inside = True
                if isinstance(up, ast.Call) and getattr(up.func, "value", None) is not None \
                        and getattr(up.func.value, "id", "") in ("log", "re"):
                    inside = True                # the journal, and patterns
            if inside or isinstance(up, ast.Expr) and up.value is node:
                continue                         # wrapped, or a docstring
            if name in NOT_SHOWN and re.fullmatch(NOT_SHOWN[name], node.value, re.S):
                continue
            out.append(f"{name}:{node.lineno} {node.value[:90]!r}")
    return out


def main() -> None:
    known = texts()

    if "--missing" in sys.argv:
        want = sys.argv[sys.argv.index("--missing") + 1]
        path = language.FILES / f"{want}.json"
        have = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        print(json.dumps({text: "" for text in known if text not in have}, ensure_ascii=False,
                         indent=1))
        raise SystemExit(0)

    print(f"  {len(known)} Texte")
    loose = unwrapped()
    check(not loose, "Deutscher Text ohne tr()", "\n         " + "\n         ".join(loose))
    for text, (where, given) in known.items():
        if given is not None:
            check(values(text) <= given, f"{where} {text!r}", "bekommt nicht alle Werte")

    for key in language.LANGUAGES:
        if key == language.SOURCE:
            continue
        path = language.FILES / f"{key}.json"
        if not path.exists():
            check(False, f"{key}.json fehlt")
            continue
        words = json.loads(path.read_text(encoding="utf-8"))
        absent = [text for text in known if text not in words]
        check(not absent, f"{key}: {len(absent)} nicht übersetzt", ", ".join(map(repr, absent[:5])))
        spare = [text for text in words if text not in known and text.split("|")[0] not in known]
        check(not spare, f"{key}: {len(spare)} überzählig", ", ".join(map(repr, spare[:5])))
        for text, said in words.items():
            source = text.split("|")[0] if text not in known else text
            if source not in known:
                continue
            check(bool(said.strip()), f"{key}: leer", repr(text))
            if source not in MAY_DIFFER:
                check(values(said) == values(source), f"{key}: andere Werte",
                      f"{text!r} -> {said!r}")
            # The booth tells a sentence for the host by its full stop.
            ends = [t.rstrip()[-1:] in ".!?…:" and t.rstrip()[-1:] for t in (source, said)]
            check(ends[0] == ends[1], f"{key}: anderes Satzende", f"{text!r} -> {said!r}")
            check(source.count("\n") == said.count("\n"), f"{key}: andere Zeilen", repr(text))
            check(said == said.strip() or source != source.strip(), f"{key}: Leerzeichen am Rand",
                  repr(said))
            check(not re.search("[—–]", text + said), f"{key}: Gedankenstrich", repr(said))
            check(key != "fr" or not FRENCH_GAP.search(said),
                  "fr: gewöhnliches statt geschütztes Leerzeichen", repr(said))

    if faults:
        print(f"  FEHLER, {len(faults)} von {done} Prüfungen:")
        for fault in faults[:60]:
            print(f"    {fault}")
        raise SystemExit(1)
    print(f"  ok   {done} Prüfungen, alle bestanden.")


if __name__ == "__main__":
    main()
