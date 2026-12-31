#!/usr/bin/env bash
# Sets the booth up so that it comes up on its own at power-on: the booth and
# nothing else on screen - no desktop, no task bar.
#
#   bash setup.sh           install
#   bash setup.sh --remove  put everything back, desktop as before
#
# Needs sudo.
set -euo pipefail

ORDNER="$(cd "$(dirname "$0")/.." && pwd)"
BENUTZER="$(id -un)"
UNITS=/etc/systemd/system

#: Everything that starts by itself: the start screen, the care for the memory
#: card, the touch bridge, the booth, the watchdog and the two halves of the
#: shutdown screen.
SERVICES=(photobooth-splash photobooth-card photobooth-touch photobooth
          photobooth-watchdog photobooth-shutdown photobooth-shutdown-late)

# A fresh clone has no config.json: the file carries the PIN and the API key
# and is therefore not in the repository. Everything below reads from it, and
# so does the booth itself, so it is made here, once, from the example.
if [ ! -f "$ORDNER/config.json" ] && [ -f "$ORDNER/config.example.json" ]; then
    install -m 600 "$ORDNER/config.example.json" "$ORDNER/config.json"
    echo "Konfiguration angelegt: config.json aus config.example.json"
fi

#: Services and files from earlier versions, when the interface was still a
#: web page in a browser. They are cleared away during setup, so that two
#: programs do not fight over the screen.
ALTE_DIENSTE=(photobooth-kiosk.service)
ALTE_DATEIEN=(/etc/chromium/policies/managed/photobooth.json /etc/sudoers.d/photobooth)

alte_weg() {
    sudo systemctl disable --now "${ALTE_DIENSTE[@]}" 2>/dev/null || true
    for dienst in "${ALTE_DIENSTE[@]}"; do
        sudo rm -f "$UNITS/$dienst"
    done
    sudo rm -f "${ALTE_DATEIEN[@]}"
}

entfernen() {
    echo "== Rückbau =="
    bash "$ORDNER/autostart/optimize-boot.sh" --undo | sed 's/^/   /' || true
    # The shutdown screen is only switched off, not stopped: stopping it is
    # what draws "you may pull the plug in a moment".
    sudo systemctl stop photobooth-watchdog photobooth photobooth-touch 2>/dev/null || true
    for name in "${SERVICES[@]}"; do
        sudo systemctl disable "$name.service" 2>/dev/null || true
        sudo rm -f "$UNITS/$name.service"
    done
    alte_weg
    sudo rm -f /etc/udev/rules.d/99-photobooth-usb.rules
    sudo rm -f /etc/systemd/journald.conf.d/50-photobooth-journal.conf
    sudo rm -f "$UNITS/cups.service.d/photobooth.conf"
    sudo sed -i '/^PreserveJobFiles No$/d' /etc/cups/cupsd.conf 2>/dev/null || true
    sudo udevadm control --reload-rules 2>/dev/null || true
    sudo systemctl daemon-reload
    sudo systemctl set-default graphical.target
    sudo systemctl enable lightdm.service 2>/dev/null || true
    echo "   Dienste entfernt, Desktop wieder eingeschaltet."
    echo "   Wirksam nach:  sudo reboot"
    exit 0
}

[ "${1:-}" = "--remove" ] && entfernen

echo "== Pakete =="
# cage shows a single program full screen; python3-evdev is needed by the
# touch bridge.
sudo apt-get install -y --no-install-recommends \
  cage python3-evdev fonts-nunito-sans >/dev/null
echo "   cage, python3-evdev"

echo
echo "== Hardware-PWM für das Licht =="
# Without this overlay lgpio generates the PWM in software. That is fine while
# idle; under load the edges slip and the lamp flickers every few seconds. The
# chip's PWM block does not have that problem.
# Note: GPIO 18 shares the block with the analogue audio output. The box makes
# no sound at all, so that does not matter here.
FW=/boot/firmware
[ -f "$FW/config.txt" ] || FW=/boot
LICHT_PIN=$(sed -n 's/.*"light_pin"[^0-9]*\([0-9]*\).*/\1/p' \
    "$ORDNER/config.json" 2>/dev/null | head -1 || true)
LICHT_PIN=${LICHT_PIN:-18}
if grep -q "^dtoverlay=pwm,pin=$LICHT_PIN," "$FW/config.txt"; then
    echo "   war schon eingetragen (GPIO $LICHT_PIN)"
elif [ "$LICHT_PIN" = "12" ] || [ "$LICHT_PIN" = "13" ] || \
     [ "$LICHT_PIN" = "18" ] || [ "$LICHT_PIN" = "19" ]; then
    echo "dtoverlay=pwm,pin=$LICHT_PIN,func=2" | sudo tee -a "$FW/config.txt" >/dev/null
    echo "   eingetragen für GPIO $LICHT_PIN, wirksam nach dem nächsten Neustart"
else
    echo "   GPIO $LICHT_PIN kann keine Hardware-PWM, es bleibt bei der Software-PWM"
fi

echo
echo "== Speicher für die Kamera =="
# The camera streams at full resolution the whole time, and those frames live
# in contiguous memory (CMA). Pi OS hands out 256 MB of it by default, and on
# a 1 GB Pi 4 that was down to 0 to 23 MB free while the booth ran: the next
# allocation fails, the sensor stops delivering and the picture stands still.
# Measured with 384 MB: 13 to 107 MB free, and captures no longer allocate at
# all. A fresh installation without this line has a camera that will not come
# up at full resolution.
if grep -q "^dtoverlay=vc4-kms-v3d.*cma-" "$FW/config.txt"; then
    echo "   war schon eingetragen ($(sed -n 's/^dtoverlay=vc4-kms-v3d,\(cma-[0-9]*\).*/\1/p' \
        "$FW/config.txt" | head -1))"
elif grep -q "^dtoverlay=vc4-kms-v3d" "$FW/config.txt"; then
    sudo sed -i "s/^dtoverlay=vc4-kms-v3d\(.*\)/dtoverlay=vc4-kms-v3d,cma-384\1/" "$FW/config.txt"
    echo "   auf 384 MB gestellt, wirksam nach dem nächsten Neustart"
else
    echo "dtoverlay=vc4-kms-v3d,cma-384" | sudo tee -a "$FW/config.txt" >/dev/null
    echo "   eingetragen mit 384 MB, wirksam nach dem nächsten Neustart"
fi

echo
echo "== Herunterfahren vom Bildschirm aus =="
# The box does not run as root, and logind otherwise asks a confirmation for
# powering off that nobody can answer on a touchscreen. So: one narrowly
# scoped permission, exactly one command and nothing else, with and without
# the message to everybody who is logged in.
QUIET="/usr/sbin/shutdown -h --no-wall now"
printf '%s ALL=(root) NOPASSWD: /usr/sbin/shutdown -h now, %s\n' "$BENUTZER" "$QUIET" \
    | sudo tee /etc/sudoers.d/photobooth-poweroff >/dev/null
sudo chmod 440 /etc/sudoers.d/photobooth-poweroff
if sudo visudo -c -f /etc/sudoers.d/photobooth-poweroff >/dev/null 2>&1; then
    echo "   $BENUTZER darf die Box herunterfahren"
else
    sudo rm -f /etc/sudoers.d/photobooth-poweroff
    echo "   Regel war fehlerhaft und wurde wieder entfernt"
fi

# Same idea for the printer. A Selphy that stops mid-job needs a USB reset and
# a CUPS restart; both want root. The script lives at a fixed path so the rule
# can name it exactly, and nothing else.
sudo install -m 755 "$ORDNER/autostart/printer-reset.sh" /usr/local/sbin/photobooth-printer-reset
printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/photobooth-printer-reset *\n' "$BENUTZER" \
    | sudo tee /etc/sudoers.d/photobooth-printer >/dev/null
sudo chmod 440 /etc/sudoers.d/photobooth-printer
if sudo visudo -c -f /etc/sudoers.d/photobooth-printer >/dev/null 2>&1; then
    echo "   $BENUTZER darf den Drucker aufwecken"
else
    sudo rm -f /etc/sudoers.d/photobooth-printer
    echo "   Druckerregel war fehlerhaft und wurde wieder entfernt"
fi

# The pictures of a party belong to its guests. CUPS keeps a copy of each that
# was printed, on the card and for a day, unless it is told not to.
if sudo test -f /etc/cups/cupsd.conf; then
    sudo sed -i -e '1i PreserveJobFiles No' -e '/^PreserveJobFiles /d' /etc/cups/cupsd.conf
    sudo install -D -m 644 "$ORDNER/autostart/50-photobooth-cups.conf" \
         "$UNITS/cups.service.d/photobooth.conf"
    sudo systemctl daemon-reload
    sudo systemctl try-restart cups 2>/dev/null || true
    echo "   gedruckte Bilder bleiben nicht auf der Speicherkarte"
fi

echo
echo "== Ältere Version =="
alte_weg
echo "   Browser-Kiosk entfernt, falls vorhanden"

echo
echo "== USB-Sticks =="
# With no desktop, nobody mounts a stick. The udev rule does it instead -
# otherwise the stick sits there and the box says "nicht angesteckt".
# Owned by root on purpose: a folder under /media owned by the user looks like
# a stick to the stick search itself - the box then reported the SD card's free
# space as space on the stick.
sudo install -d -m 755 -o root -g root "/media/$BENUTZER"
sed -e "s|@DIR@|$ORDNER|g" -e "s|@USER@|$BENUTZER|g" "$ORDNER/autostart/99-photobooth-usb.rules" \
    | sudo tee /etc/udev/rules.d/99-photobooth-usb.rules >/dev/null
sudo udevadm control --reload-rules
echo "   /etc/udev/rules.d/99-photobooth-usb.rules"

echo
echo "== Protokoll =="
# Pi OS forgets the system journal on every reboot. After a crash that would
# lose exactly what explains it.
sudo install -D -m 644 "$ORDNER/autostart/50-photobooth-journal.conf" \
     /etc/systemd/journald.conf.d/50-photobooth-journal.conf
sudo systemctl restart systemd-journald
echo "   dauerhaft, höchstens 50 MB"

echo
echo "== Dienste =="
for name in "${SERVICES[@]}"; do
    sed -e "s|@DIR@|$ORDNER|g" -e "s|@USER@|$BENUTZER|g" \
        "$ORDNER/autostart/$name.service" | sudo tee "$UNITS/$name.service" >/dev/null
    echo "   $name"
done
sudo systemctl daemon-reload
sudo systemctl enable "${SERVICES[@]/%/.service}" >/dev/null 2>&1
echo "   alle eingeschaltet"

echo
echo "== Startbildschirm =="
# Drawn now rather than in the middle of the first start, where it takes
# fourteen seconds on a Pi 4.
python3 "$ORDNER/autostart/boot-splash.py" --render | sed 's/^/   /' \
    || echo "   ging nicht, der erste Start zeichnet ihn selbst"

echo
echo "== Start beschleunigen =="
bash "$ORDNER/autostart/optimize-boot.sh" | sed 's/^/   /'

echo
echo "== Desktop abschalten =="
# Without this the display manager and the booth fight over the same screen -
# and the task bar would be back.
sudo systemctl disable lightdm.service >/dev/null 2>&1 || true
sudo systemctl set-default multi-user.target >/dev/null
echo "   lightdm aus, Startziel multi-user"

echo
echo "== PIN für die Einstellungen =="
# A new booth asks for it on its own screen. Only one that has been in use
# since before there was such a question still has to be asked here: none
# should go into service with the 1234 that appears in every set of
# instructions.
if python3 -c "import json,sys; sys.exit(not json.load(open(sys.argv[1]))['app'].get('first_start'))" \
        "$ORDNER/config.json" 2>/dev/null; then
    echo "   danach fragt die Box beim ersten Start am Bildschirm"
else
    bash "$ORDNER/set-pin.sh" --if-default
fi

echo
echo "Fertig. Nach dem nächsten Einschalten startet die Box von selbst."
echo
echo "   Jetzt neu starten:  sudo reboot"
echo "   Nachsehen:          systemctl status photobooth"
echo "   Protokoll:          journalctl -t photobooth -f"
echo "   PIN vergessen:      bash set-pin.sh"
echo "   Alles zurück:       bash autostart/setup.sh --remove"
