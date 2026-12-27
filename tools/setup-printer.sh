#!/usr/bin/env bash
# Teaches the booth another printer: builds the CUPS queue and writes the
# printer section of config.json.
#
# Run it on the box, with the printer plugged in and switched on:
#
#   tools/setup-printer.sh                   DNP QW410 on 4x6 media
#   tools/setup-printer.sh --media 4.5x6     the wider roll
#   tools/setup-printer.sh --finish matte    matte overcoat instead of glossy
#   tools/setup-printer.sh --test            print one sample sheet afterwards
#   tools/setup-printer.sh --selphy          back to the Canon Selphy
#
# No sudo anywhere. The booth's user is in the lpadmin group, and that is all
# CUPS asks for. Nothing outside the one queue and the printer section of the
# configuration is touched.
set -eu

PATH="$PATH:/usr/sbin:/sbin"
HIER="$(cd "$(dirname "$0")/.." && pwd)"
CONFIG="$HIER/config.json"

ZIEL="qw410"
MEDIA="4x6"
FINISH="Glossy"
TEST=0

while [ $# -gt 0 ]; do
    case "$1" in
        --selphy) ZIEL="selphy" ;;
        --media) MEDIA="${2:-}"; shift ;;
        --finish) FINISH="${2:-}"; shift ;;
        --test) TEST=1 ;;
        -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unbekannte Option: $1" >&2; exit 2 ;;
    esac
    shift
done

# The driver names paper in PostScript points, 72 to the inch. w288h432 is
# four by six. Nothing else in the booth ever has to know that.
case "$MEDIA" in
    4x4)    SEITE="w288h288" ;;
    4x6)    SEITE="w288h432" ;;
    4x8)    SEITE="w288h576" ;;
    4.5x6)  SEITE="w324h432" ;;
    4.5x8)  SEITE="w324h576" ;;
    *) echo "Unbekanntes Format: $MEDIA (erlaubt: 4x4 4x6 4x8 4.5x6 4.5x8)" >&2; exit 2 ;;
esac

case "$FINISH" in
    glossy|Glossy) FINISH="Glossy" ;;
    matte|Matte)   FINISH="Matte" ;;
    *) echo "Unbekannte Oberfläche: $FINISH (erlaubt: glossy matte)" >&2; exit 2 ;;
esac

if [ "$ZIEL" = "selphy" ]; then
    NAME="Selphy"
    echo "Stelle auf den Canon Selphy zurück"
    python3 - "$CONFIG" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1])
d = json.loads(p.read_text(encoding="utf-8"))
d.setdefault("printer", {}).update({
    "name": "Selphy",
    "media": "Postcard",
    "extra_options": ["StpBorderless=True", "StpImageType=Photo"],
})
t = p.with_suffix(".json.tmp")
t.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
t.replace(p)
print("  config.json: Selphy, Postcard")
PY
    echo
    echo "Fertig. Box einmal aus- und wieder einschalten, damit sie es liest."
    exit 0
fi

NAME="QW410"
TREIBER="gutenprint.5.3://dnp-qw410/expert"

echo "Suche den Drucker am USB"
URI="$(lpinfo -v 2>/dev/null | grep -i -E 'qw410|dai nippon|dnp' | head -1 | awk '{print $2}' || true)"
if [ -z "$URI" ]; then
    echo >&2
    echo "Kein QW410 gefunden. Steckt er und ist er eingeschaltet?" >&2
    echo "Das sieht CUPS gerade:" >&2
    lpinfo -v 2>/dev/null | grep -v "^network" | sed 's/^/  /' >&2
    exit 1
fi
echo "  $URI"

echo "Richte die Warteschlange \"$NAME\" ein"
lpadmin -p "$NAME" -E -v "$URI" -m "$TREIBER" \
        -o "PageSize=$SEITE" -o "StpImageType=Photo" -o "StpLaminate=$FINISH" \
        -o printer-error-policy=abort-job 2>&1 | grep -v "deprecated" || true

echo "Trage ihn in die Konfiguration ein"
python3 - "$CONFIG" "$NAME" "$SEITE" "$FINISH" <<'PY'
import json, sys
from pathlib import Path
p, name, seite, finish = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
d = json.loads(p.read_text(encoding="utf-8"))
# No StpBorderless here: that option does not exist on this driver. A dye
# sublimation printer lays the picture over the whole sheet anyway, the
# border is cut off by the machine and not by an option.
d.setdefault("printer", {}).update({
    "name": name,
    "media": seite,
    "extra_options": ["StpImageType=Photo", f"StpLaminate={finish}"],
})
t = p.with_suffix(".json.tmp")
t.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
t.replace(p)
print(f"  config.json: {name}, {seite}, {finish}")
PY

echo
lpstat -p "$NAME" 2>&1 | sed 's/^/  /'

if [ "$TEST" = "1" ]; then
    PROBE="$(ls -t "$HIER"/captures/sessions/*.jpg 2>/dev/null | head -1 || true)"
    [ -z "$PROBE" ] && PROBE="$(ls -t "$HIER"/captures/beispiele/beispiel-1.jpg 2>/dev/null | head -1 || true)"
    if [ -z "$PROBE" ]; then
        echo "Kein Bild für den Probedruck gefunden."
    else
        echo
        echo "Probedruck: $(basename "$PROBE")"
        lp -d "$NAME" -o "media=$SEITE" -o StpImageType=Photo -o "StpLaminate=$FINISH" "$PROBE"
    fi
fi

echo
echo "Fertig. Box einmal aus- und wieder einschalten, damit sie die neue"
echo "Konfiguration liest. Der Selphy bleibt als Warteschlange bestehen,"
echo "zurück geht es mit: tools/setup-printer.sh --selphy"
