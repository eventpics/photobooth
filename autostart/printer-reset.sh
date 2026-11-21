#!/usr/bin/env bash
# Frees a Selphy that has stopped mid-job, without pulling its power.
#
# At the first party the printer stopped after twenty prints and showed
# "processing data" while doing nothing. Its menu was locked, the queue grew,
# and the only thing that helped was unplugging it - fifty times over an
# evening. Measured afterwards on the box: a USB reset plus a CUPS restart
# clears exactly that state, and the printer is idle again within seconds.
#
# Three steps, in this order:
#   1. throw the queue away, or CUPS resumes the very job that wedged it
#   2. reset the USB device, which is what the printer's own power switch does
#   3. restart CUPS, so its backend lets go of the old file handle
#
# Runs as root, called from the booth through sudo with exactly this one
# permission (see autostart/setup.sh).
set -u

DRUCKER="${1:-}"

echo "Warteschlange leeren"
if [ -n "$DRUCKER" ]; then
    cancel -a "$DRUCKER" 2>/dev/null || true
else
    cancel -a 2>/dev/null || true
fi

echo "USB-Verbindung des Druckers zurücksetzen"
python3 - <<'PY'
import fcntl
import glob
import os

# USBDEVFS_RESET, the ioctl that re-enumerates a device
USBDEVFS_RESET = ord("U") << 8 | 20

#: Printers answer with class 7 on one of their interfaces. That is how this
#: finds the right device without knowing the make: a Selphy today, something
#: else next year.
gefunden = False
for pfad in sorted(glob.glob("/sys/bus/usb/devices/*:*/bInterfaceClass")):
    try:
        if open(pfad).read().strip() != "07":
            continue
        # An interface is called 1-1.2:1.0, its device 1-1.2. Both sit next to
        # each other in /sys/bus/usb/devices, so the name is cut, not the path.
        schnittstelle = os.path.basename(os.path.dirname(pfad))
        geraet = os.path.join("/sys/bus/usb/devices", schnittstelle.split(":")[0])
        bus = int(open(os.path.join(geraet, "busnum")).read())
        dev = int(open(os.path.join(geraet, "devnum")).read())
    except (OSError, ValueError):
        continue
    knoten = f"/dev/bus/usb/{bus:03d}/{dev:03d}"
    try:
        fd = os.open(knoten, os.O_WRONLY)
    except OSError as fehler:
        print(f"  {knoten}: {fehler}")
        continue
    try:
        fcntl.ioctl(fd, USBDEVFS_RESET, 0)
        print(f"  zurückgesetzt: {knoten}")
        gefunden = True
    except OSError as fehler:
        print(f"  {knoten}: {fehler}")
    finally:
        os.close(fd)

if not gefunden:
    print("  kein Drucker am USB gefunden")
PY

echo "CUPS neu starten"
systemctl restart cups

# The printer needs a moment to answer again after the reset. Without this
# wait the state right afterwards still says "processing".
sleep 3
if [ -n "$DRUCKER" ]; then
    cupsenable "$DRUCKER" 2>/dev/null || true
    cupsaccept "$DRUCKER" 2>/dev/null || true
    lpstat -p "$DRUCKER" 2>/dev/null | head -1
else
    lpstat -p 2>/dev/null | head -3
fi
echo "fertig"
