#!/usr/bin/env bash
# Second part of tools/build-image.sh, runs as root in a throwaway container:
# opens the base image, has tools/image/inside.sh turn it into a booth, and
# closes it again as small as it gets.
set -euo pipefail

NAME="$1"
W=/work
ROOT=$W/root
CARD=$W/card.img
#: Room for what the installation needs. What is left over is cut off again.
MORE=5G
#: Free space that stays, in MB. The first start grows the system to the size
#: of the card, but until then the journal and the settings need a place.
SPARE=400

say() { echo; echo "== $* =="; }

say "Werkzeuge"
export DEBIAN_FRONTEND=noninteractive
apt-get -qq update
apt-get -qq install -y --no-install-recommends \
    ca-certificates e2fsprogs fdisk util-linux xz-utils zerofree >/dev/null

say "Grundsystem entpacken"
mkdir -p "$ROOT"
xz -T0 -dc /in/base.img.xz > "$CARD"
truncate -s "+$MORE" "$CARD"
echo ', +' | sfdisk --quiet --no-reread -N 2 "$CARD"

# Two loop devices with an offset instead of one with partitions: a container
# does not get to see the partitions, nobody creates their device nodes in it.
partitions() { partx --noheadings --raw --output START,SECTORS "$CARD" | xargs; }
read -r BOOT_AT BOOT_LEN ROOT_AT ROOT_LEN <<<"$(partitions)"
for i in $(seq 0 15); do [ -e "/dev/loop$i" ] || mknod "/dev/loop$i" b 7 "$i"; done
attach() { losetup --find --show --offset $(($1 * 512)) --sizelimit $(($2 * 512)) "$CARD"; }
BOOT_DEV="$(attach "$BOOT_AT" "$BOOT_LEN")"
ROOT_DEV="$(attach "$ROOT_AT" "$ROOT_LEN")"
close() {
    set +e
    umount -R "$ROOT" 2>/dev/null
    losetup -d "$ROOT_DEV" "$BOOT_DEV" 2>/dev/null
}
trap close EXIT
e2fsck -fy "$ROOT_DEV" >/dev/null 2>&1 || true
resize2fs "$ROOT_DEV" >/dev/null 2>&1
mount "$ROOT_DEV" "$ROOT"
mount "$BOOT_DEV" "$ROOT/boot/firmware"
mount --rbind /dev "$ROOT/dev"
mount -t proc proc "$ROOT/proc"
mount -t sysfs -o ro sysfs "$ROOT/sys"
mount -t tmpfs tmpfs "$ROOT/run"
mount -t tmpfs tmpfs "$ROOT/tmp"
echo "   $(. "$ROOT/etc/os-release"; echo "$PRETTY_NAME"), $(cat "$ROOT/etc/rpi-issue" 2>/dev/null | head -1)"

say "Fotobox einrichten"
# The internet for the packages, and no service that starts in here.
[ -e "$ROOT/etc/resolv.conf" ] || [ -L "$ROOT/etc/resolv.conf" ] \
    && mv "$ROOT/etc/resolv.conf" "$ROOT/etc/resolv.conf.image"
cp /etc/resolv.conf "$ROOT/etc/resolv.conf"
printf '#!/bin/sh\nexit 101\n' > "$ROOT/usr/sbin/policy-rc.d"
chmod 755 "$ROOT/usr/sbin/policy-rc.d"
# What has been fetched once stays outside, for the next image.
mount --bind /packages "$ROOT/var/cache/apt/archives"
echo 'Binary::apt::APT::Keep-Downloaded-Packages "true";' > "$ROOT/etc/apt/apt.conf.d/99image-build"
cp /in/software.tar /in/version /in/inside.sh "$ROOT/tmp/"
chroot "$ROOT" /usr/bin/env -i HOME=/root TERM=dumb LANG=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    COUNTRY="$COUNTRY" TIMEZONE="$TIMEZONE" bash /tmp/inside.sh
umount "$ROOT/var/cache/apt/archives"
rm -f "$ROOT/usr/sbin/policy-rc.d" "$ROOT/etc/resolv.conf" "$ROOT/etc/apt/apt.conf.d/99image-build"
[ -e "$ROOT/etc/resolv.conf.image" ] || [ -L "$ROOT/etc/resolv.conf.image" ] \
    && mv "$ROOT/etc/resolv.conf.image" "$ROOT/etc/resolv.conf"

say "Verkleinern"
umount -R "$ROOT"
zerofree "$ROOT_DEV"
e2fsck -fy "$ROOT_DEV" >/dev/null 2>&1 || true
resize2fs -M "$ROOT_DEV" >/dev/null 2>&1
blocks="$(dumpe2fs -h "$ROOT_DEV" 2>/dev/null | sed -n 's/^Block count: *//p')"
blocks=$((blocks + SPARE * 256))                       # of 4 KB each
resize2fs "$ROOT_DEV" "$blocks" >/dev/null 2>&1
e2fsck -fn "$ROOT_DEV" >/dev/null
losetup -d "$ROOT_DEV" "$BOOT_DEV"
trap - EXIT
echo "$ROOT_AT, $((blocks * 8))" | sfdisk --quiet --no-reread -N 2 "$CARD"
truncate -s $(((ROOT_AT + blocks * 8) * 512)) "$CARD"
echo "   $(($(stat -c %s "$CARD") / 1000000)) MB auf der Karte"

if [ -n "${DRAFT:-}" ]; then
    cp --sparse=always "$CARD" "/out/$NAME.img"
    exit
fi
say "Komprimieren"
xz -T0 -6 --stdout "$CARD" > "/out/$NAME.img.xz.part"
mv "/out/$NAME.img.xz.part" "/out/$NAME.img.xz"
(cd /out && sha256sum "$NAME.img.xz" > "$NAME.img.xz.sha256")
# What the Raspberry Pi Imager wants to know about it, for later.
printf 'extract_size=%s\nextract_sha256=%s\nimage_download_size=%s\n' \
    "$(stat -c %s "$CARD")" "$(sha256sum "$CARD" | cut -d' ' -f1)" \
    "$(stat -c %s "/out/$NAME.img.xz")" > "/out/$NAME.txt"
echo "   $(($(stat -c %s "/out/$NAME.img.xz") / 1000000)) MB zum Herunterladen"
