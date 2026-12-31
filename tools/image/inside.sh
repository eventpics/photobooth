#!/usr/bin/env bash
# Third part of tools/build-image.sh, runs as root inside the system that is
# going onto the card. It does what install-pi.sh and autostart/setup.sh do on
# a Pi, with the same two scripts, and then what only a card needs that is
# made for strangers.
set -euo pipefail

#: The booth has a user of its own. The first user of Raspberry Pi OS stays
#: what it is: whoever wants a login for themselves gives it a name in the
#: Raspberry Pi Imager, and the booth does not mind.
OWNER=photobooth
FOLDER=/home/$OWNER/eventpics-photobooth
FW=/boot/firmware

say() { echo; echo "-- $*"; }

say "Benutzer"
useradd --create-home --shell /bin/bash --comment "EventPics Photobooth" "$OWNER"
passwd --quiet --lock "$OWNER"
install -d -o "$OWNER" -g "$OWNER" "$FOLDER"
tar -xf /tmp/software.tar -C "$FOLDER" --no-same-owner
install -m 644 /tmp/version "$FOLDER/.version"
chown -R "$OWNER:" "$FOLDER"

say "Pakete"
export DEBIAN_FRONTEND=noninteractive
apt-get -qq update
# git for the library of the Godox lamps, growpart for the first start.
apt-get -qq install -y --no-install-recommends git cloud-guest-utils sudo >/dev/null
# Both scripts are written for the user of the booth and ask for more with
# sudo. That works without a password for as long as this takes.
echo "$OWNER ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/image-build
as_owner() { runuser -u "$OWNER" -- env HOME="/home/$OWNER" DEBIAN_FRONTEND=noninteractive "$@"; }
(cd "$FOLDER" && as_owner bash install-pi.sh)

say "Autostart"
# Screen, sound, camera, printer, lamp: everything the booth touches, and not
# a single right beyond that.
for group in audio dialout gpio i2c input lpadmin netdev plugdev render spi video bluetooth; do
    getent group "$group" >/dev/null && usermod -aG "$group" "$OWNER"
done
(cd "$FOLDER" && as_owner bash autostart/setup.sh </dev/null)
rm -f /etc/sudoers.d/image-build
as_owner python3 -m compileall -q "$FOLDER/booth" "$FOLDER/photobooth.py"
rm -rf "$FOLDER/vendor/godox-mesh/.git"

say "Für jede Karte"
install -d /var/lib/photobooth
touch /var/lib/photobooth/grow-card
echo photobooth > /etc/hostname
sed -i 's/^127\.0\.1\.1.*/127.0.1.1\tphotobooth/' /etc/hosts
ln -sf "/usr/share/zoneinfo/$TIMEZONE" /etc/localtime
echo "$TIMEZONE" > /etc/timezone
# The dialogue that asks for a name for the first user. It waits for a
# keyboard that is not there, on the screen that belongs to the booth.
systemctl mask userconfig.service >/dev/null 2>&1 || true
# The system's own way to grow. It does nothing here, but on every start it
# would still have the whole card trimmed, in the way of the booth.
systemctl disable rpi-resize.service >/dev/null 2>&1 || true
# Housekeeping for computers that run all day. A booth is off for weeks, so it
# would all be overdue and start together with the party.
systemctl disable man-db.timer e2scrub_all.timer dpkg-db-backup.timer >/dev/null 2>&1 || true
# Without a country the Wi-Fi stays blocked, and nothing says so.
rm -f /var/lib/systemd/rfkill/* /var/lib/NetworkManager/NetworkManager.state
words=""
for word in $(cat "$FW/cmdline.txt"); do
    case "$word" in
        # The card is grown by photobooth-card.service, there is no initramfs
        # left that could do it.
        resize|init=*|cfg80211.ieee80211_regdom=*) continue ;;
    esac
    words="$words $word"
done
echo "${words# } cfg80211.ieee80211_regdom=$COUNTRY" > "$FW/cmdline.txt"

say "Aufräumen"
# Nothing that would be the same on every card, and nothing of the building.
rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /var/cache/man/* /home/*/.cache /root/.cache
rm -f /etc/ssh/ssh_host_* /var/lib/systemd/random-seed /var/lib/NetworkManager/secret_key
rm -f /var/lib/dbus/machine-id
# Empty and not missing: without the file systemd takes this for a system that
# was never set up, and switches everything on that has been switched off here.
truncate -s 0 /etc/machine-id
find /var/log -type f -delete
rm -f /root/.bash_history /home/*/.bash_history /etc/*- "$FW"/*.vor-optimize-boot
# Up to date already. Otherwise the first start builds the linker cache and
# the message catalogue once more, while somebody is waiting for a picture.
journalctl --update-catalog
ldconfig
/usr/lib/systemd/systemd-update-done

say "Prüfung"
bad=0
problem() { echo "   FEHLER: $*"; bad=1; }
for private in godox-mesh-state.json booth.db events.log; do
    [ ! -e "$FOLDER/$private" ] || problem "$private liegt im Image"
done
python3 - "$FOLDER/config.json" <<'PY' || problem "die Konfiguration ist nicht die einer neuen Box"
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
sys.exit(not (data["booth"]["pin"] == "1234" and data["app"]["first_start"] is True
              and not data["eventpics"]["api_key"] and not data["eventpics"]["link_id"]
              and data["light"]["kind"] == "none"))
PY
[ -z "$(find "$FOLDER/captures" -type f -name '*.jpg' 2>/dev/null | head -1)" ] || problem "Fotos im Image"
[ -z "$(find /etc/ssh /root /home -name 'ssh_host_*' -o -name 'authorized_keys' -o -name 'id_*' | head -1)" ] \
    || problem "SSH-Schlüssel im Image"
[ -z "$(find /etc/NetworkManager/system-connections -type f 2>/dev/null | head -1)" ] || problem "WLAN im Image"
# A password in the shadow file starts with a dollar sign, a locked one does not.
! grep -qE '^[^:]+:\$' /etc/shadow || problem "jemand hat ein Passwort"
[ ! -e /etc/systemd/system/multi-user.target.wants/ssh.service ] || problem "SSH ist offen"
[ ! -e /etc/sudoers.d/image-build ] || problem "Sonderrechte vom Bauen sind noch da"
for unit in photobooth photobooth-card photobooth-touch photobooth-watchdog photobooth-shutdown; do
    [ -L "/etc/systemd/system/multi-user.target.wants/$unit.service" ] || problem "$unit startet nicht"
done
for unit in rpi-resize.service NetworkManager-wait-online.service apt-daily.timer man-db.timer; do
    [ "$(systemctl is-enabled "$unit" 2>/dev/null)" != enabled ] || problem "$unit bremst den Start"
done
for list in /lib/modules/*/modules.builtin; do echo "   Kernel $(basename "$(dirname "$list")")"; done
grep -q '^auto_initramfs=0' "$FW/config.txt" || problem "der Start braucht noch ein initramfs"
[ "$bad" = 0 ] && echo "   alles in Ordnung"
exit "$bad"
