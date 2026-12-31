#!/usr/bin/env bash
# Builds the finished memory card: one file that the Raspberry Pi Imager
# writes to a card, and the Pi it is put into starts as a photo booth. No
# keyboard, no command line, the booth asks for the rest on its own screen.
#
#   tools/build-image.sh <base image> [folder]
#
#   <base image>  Raspberry Pi OS Lite (64-bit), the .img.xz as it comes from
#                 https://www.raspberrypi.com/software/operating-systems/
#   [folder]      where the result goes, dist/ by default
#
# Needs Docker, and nothing else is changed on this computer. On a Mac with an
# Apple chip and on a Raspberry Pi it runs at full speed, everything else has
# to emulate the processor. The packages stay in the Docker volume
# photobooth-packages, so only the first run has to fetch them.
#
# DRAFT=1 leaves the image as it is, without compressing it. That is half of
# the time, and good enough for trying something out.
#
# What goes in is the last commit and nothing that lies around it: no
# configuration of an actual booth, no keys, no photographs. The image is
# checked for that at the end.
#
# The same file serves a Pi 4 and a Pi 5.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE="${1:-}"
OUT="${2:-$HERE/dist}"

if [ -z "$BASE" ] || [ ! -f "$BASE" ]; then
    sed -n '2,/^set /p' "$0" | grep '^#' | sed 's/^# \{0,1\}//'
    exit 2
fi
if ! docker info >/dev/null 2>&1; then
    echo "Docker läuft nicht. Bitte starten und noch einmal versuchen." >&2
    exit 1
fi

cd "$HERE"
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo "Achtung: Es gibt Änderungen ohne Commit. Ins Image kommt nur der letzte Commit." >&2
fi

NAME="eventpics-photobooth-$(git log -1 --format=%cd --date=format:%Y-%m-%d)-$(git rev-parse --short HEAD)"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$OUT"
git archive --format=tar HEAD > "$STAGE/software.tar"
git show HEAD:tools/image/build.sh > "$STAGE/build.sh"
git show HEAD:tools/image/inside.sh > "$STAGE/inside.sh"
git log -1 --format='%H %cI' > "$STAGE/version"
cp "$BASE" "$STAGE/base.img.xz"

echo "Baue $NAME aus $(basename "$BASE")"
# Privileged, because the image is mounted in there and its system started in
# a chroot. The container is gone afterwards.
docker run --rm --privileged --platform linux/arm64 \
    -v "$STAGE:/in:ro" -v "$(cd "$OUT" && pwd):/out" -v photobooth-packages:/packages \
    -e "COUNTRY=${COUNTRY:-AT}" -e "TIMEZONE=${TIMEZONE:-Europe/Vienna}" -e "DRAFT=${DRAFT:-}" \
    debian:trixie-slim bash /in/build.sh "$NAME"

echo
echo "Fertig: $OUT/$NAME.img$([ -n "${DRAFT:-}" ] || echo .xz)"
