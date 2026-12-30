#!/usr/bin/env bash
# What the memory card needs before the booth starts.
#
#   card.sh <folder of the booth> <its user>
#
# Three things, and most of the time there is nothing to do at all:
# photobooth-card.service then does not even start this script.
#
#   1. The first start of the finished image. It is written to cards of every
#      size, so the system grows until the card is full.
#   2. The PIN is forgotten. There is no keyboard and no login on a booth made
#      from the image, but its card fits into any computer. A folder or a file
#      called "new-pin" on the drive that shows up there makes the booth ask
#      for a new PIN on its screen. Everything else stays as it was.
#   3. Somebody wants to look after the booth over the network. A public key
#      called "ssh-key.pub" on the same drive opens SSH for it, and only for
#      it: no user of the image has a password.
#
# Whoever holds the card has the whole booth anyway, so none of this opens a
# door that was closed before; see docs/decision-admin-pin.md.
set -u

FOLDER="$1"
OWNER="$2"
BOOT="${BOOT:-/boot/firmware}"
STATE="${STATE:-/var/lib/photobooth}"

grow() {
    [ -e "$STATE/grow-card" ] || return 0
    # The root partition by its number and not by its name: a card, a stick
    # and an NVMe drive all count their partitions differently.
    local part disk number result
    part="$(basename "$(readlink -f "/sys/dev/block/$(mountpoint -d /)")")"
    disk="$(basename "$(dirname "$(readlink -f "/sys/class/block/$part")")")"
    number="$(cat "/sys/class/block/$part/partition")" || return 0
    growpart "/dev/$disk" "$number"
    result=$?
    # 1 means that it is as large as it can be already.
    if [ "$result" -le 1 ] && resize2fs "/dev/$part"; then
        rm -f "$STATE/grow-card"
        echo "The system fills the card now: $(df -h --output=size / | tail -1 | tr -d ' ')"
    fi
}

forget_pin() {
    local found
    found="$(find "$BOOT" -maxdepth 1 -iname 'new-pin*' | head -1)"
    [ -n "$found" ] || return 0
    # The welcome of a new booth asks for the PIN, and shows everything else
    # as done.
    if python3 - "$FOLDER/config.json" <<'PY'
import json
import os
import sys

path = sys.argv[1]
with open(path, encoding="utf-8") as fh:
    data = json.load(fh)
data.setdefault("booth", {})["pin"] = "1234"
data.setdefault("app", {})["first_start"] = True
owner = os.stat(path)
beside = path + ".tmp"
with open(beside, "w", encoding="utf-8") as fh:
    os.chmod(beside, 0o600)
    json.dump(data, fh, indent=2, ensure_ascii=False)
    fh.write("\n")
    fh.flush()
    os.fsync(fh.fileno())
os.chown(beside, owner.st_uid, owner.st_gid)
os.replace(beside, path)
PY
    then
        find "$BOOT" -maxdepth 1 -iname 'new-pin*' -exec rm -rf {} +
        echo "The PIN is forgotten, the booth asks for a new one"
    fi
}

let_in() {
    local key home user
    key="$BOOT/ssh-key.pub"
    [ -f "$key" ] || return 0
    if ! ssh-keygen -l -f "$key" >/dev/null 2>&1; then
        echo "ssh-key.pub is not a public key, SSH stays closed"
        return 0
    fi
    for user in root "$OWNER"; do
        home="$(getent passwd "$user" | cut -d: -f6)"
        install -d -m 700 -o "$user" -g "$(id -gn "$user")" "$home/.ssh"
        # Taken over from a Windows computer it may end in a carriage return.
        tr -d '\r' < "$key" >> "$home/.ssh/authorized_keys"
        chown "$user:" "$home/.ssh/authorized_keys"
        chmod 600 "$home/.ssh/authorized_keys"
    done
    printf 'PasswordAuthentication no\nPermitRootLogin prohibit-password\n' \
        > /etc/ssh/sshd_config.d/photobooth.conf
    ssh-keygen -A >/dev/null
    systemctl enable --now --no-block ssh.service && rm -f "$key"
    echo "SSH is open for the key in ssh-key.pub"
}

grow
forget_pin
let_in
sync
