# EventPics Photobooth

Software für eine selbst gebaute Fotobox auf dem Raspberry Pi: Livebild und
Countdown im Vollbild, Einzelbild oder Collage mit Rahmen und Namen, Druck auf
dem Canon Selphy, alle Bilder auf einem USB-Stick und auf Wunsch Upload zu
EventPics mit einem QR-Code für jedes Bild. Bedient wird sie am Touchscreen, die
Einstellungen liegen hinter einer PIN. Die Fotobox spricht Deutsch, Englisch,
Spanisch, Französisch, Italienisch und Portugiesisch.

Die Oberfläche ist ein eigenes Programm (Qt), kein Browser und kein Webserver.
Das Livebild geht direkt von der Kamera auf die Grafikkarte. Bedienen lässt sich
die Box nur an ihrem eigenen Bildschirm. Niemand im Netz kann auslösen, löschen
oder drucken. Gebaut ist die Oberfläche für 1920 × 1200 und wird auf jedem
Bildschirm als Ganzes skaliert.

*This file in English: [README.md](README.md).*
**Die ganze Bauanleitung mit Bildern, Zeichnungen und Stückliste** (Entwurf):
[docs/build-guide.de.md](docs/build-guide.de.md), im Netz unter
<https://event.pics/de/fotobox-selber-bauen.html>.

## Auf dem Raspberry Pi

### Fertige Speicherkarte

Der einfache Weg: Der Raspberry Pi Imager schreibt eine einzige Datei auf die
Karte, die Karte kommt in den Pi, und beim ersten Einschalten fragt die Fotobox
am Bildschirm nach dem Rest: Sprache, WLAN, PIN, EventPics, Leuchte, Einmessen.
Tastatur und Terminal braucht es nicht. Pi 4 und Pi 5 nehmen dieselbe Datei.

Zum Herunterladen gibt es sie noch nicht, aber sie lässt sich bauen. Dafür
reichen Docker und **Raspberry Pi OS Lite (64-bit)** als `.img.xz`:

```bash
tools/build-image.sh 2026-12-24-raspios-trixie-arm64-lite.img.xz
```

Das Ergebnis liegt danach in `dist/`. Im Imager kommt es über „Eigenes Image"
auf die Karte. Hinein kommt nur der letzte Commit, also keine Konfiguration,
kein Schlüssel und kein Foto, und das Skript prüft das am Ende auch nach.

Stand 31.12.2026: geprüft in einem simulierten Pi 4, auf einem echten Gerät noch
nicht.

Die Karte lässt sich in jeden Rechner stecken. Auf dem Laufwerk, das dort
erscheint, versteht die Fotobox zwei Dinge:

| Name | Was beim nächsten Einschalten passiert |
|---|---|
| Ordner `new-pin` | sie fragt nach einer neuen PIN, alles andere bleibt |
| Datei `ssh-key.pub` | SSH geht an, nur für diesen Schlüssel, Benutzer `photobooth` |

### Von Hand

Empfohlen ist **Raspberry Pi OS Lite (64-bit)**, geschrieben mit dem Raspberry
Pi Imager.

```bash
sudo apt update && sudo apt install -y git
git clone https://github.com/eventpics/photobooth.git
cd photobooth
bash install-pi.sh          # Pakete, SPI
bash autostart/setup.sh     # Start beim Einschalten, Touch, USB-Stick
sudo reboot
```

Nach dem Neustart steht die Fotobox auf dem Bildschirm und fragt beim ersten Mal
selbst nach dem Rest: Sprache, WLAN, PIN, EventPics, Leuchte, Einmessen. Später
erreichst du die Einstellungen über das Zahnrad und diese PIN. PIN vergessen?
`bash set-pin.sh` setzt eine neue, ohne die alte zu kennen.

Alles kommt aus den Paketquellen von Raspberry Pi OS, nichts über pip, und es
gibt keine eigene Python-Umgebung: picamera2 und die Qt-Anbindung (PySide6) sind
dort passend für den Pi gebaut.

Nützlich im Betrieb:

```bash
systemctl status photobooth
journalctl -t photobooth -f        # Meldungen der App
sudo systemctl restart photobooth
```

## Am Rechner entwickeln

Läuft auf macOS und Linux mit einer simulierten Kamera und GPIO im Speicher. Der
Mock-Modus wird automatisch erkannt (`config.json` → `app.mock: "auto"`).

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python photobooth.py --window --scale 0.5
```

`--window` öffnet ein Fenster statt des Vollbilds, `--scale` verkleinert die
Bühne passend für einen Laptop. Beenden mit Esc.

### Stresstest

`tools/stress_test.py` bedient die echte App acht Stunden lang wie Gäste auf
einer Hochzeit: alle freigegebenen Vorlagen, ruhige Phasen und Andrang, dazwischen
Wiederholen und Verwerfen und eine Dreiviertelstunde ohne Netz. Er läuft auf einer
Kopie der Konfiguration, seine Liste und seine Meldungen liegen in einem eigenen
Ordner unter `captures/long-test`, die Bilder im Ordner „Langer Test" auf dem
USB-Stick. Gedruckt wird nichts, hochgeladen wird aber wirklich, in das
eingestellte Event. Wie er auf dem Pi gestartet wird, steht oben in der Datei, und
`python3 tools/stress_test.py --report` zeigt, was dabei herauskam.

Auf dem Pi 4 mit 1 GB (September 2026): 40 hektische Serien ohne Fehler, vom
Auslösen bis zum nächsten Schritt im Median 0,27 s und höchstens 0,36 s,
290 bis 360 MB Speicher, höchstens 63 °C.

### Systemüberwachung

Der Punkt oben links auf dem Bildschirm öffnet den Zustand: Kamera, USB-Stick,
Drucker, Temperatur, Arbeitsspeicher, Prozessor und freier Platz. Damit
beantwortest du die Frage, die sich sonst erst am Eventabend stellt: Wird die
Box im geschlossenen Gehäuse zu heiß?

Der Takt beim Prozessor steht immer zusammen mit dem Höchstwert da. Liegt er
weit darunter, drosselt sich der Pi, wegen Hitze oder **Unterspannung**. Das ist
die mit Abstand häufigste Ursache dafür, dass sich ein Raspberry Pi ohne
erkennbaren Grund seltsam verhält: meist ein zu schwaches Netzteil, ein
schlechtes USB-C-Kabel oder ein Bildschirm, der über sein Touch-Kabel Strom aus
dem Pi zieht.

Der Pi drosselt ab etwa 80 °C. Bis 70 °C ist alles unauffällig.

### Wächter

Stürzt die App ab, startet systemd sie drei Sekunden später neu. Für den
schwierigeren Fall (sie läuft noch, tut aber nichts mehr, etwa weil die Kamera
nicht antwortet) schreibt sie alle fünf Sekunden aus dem Takt ihrer Oberfläche
einen Zeitstempel nach `/dev/shm/photobooth-alive`. Ist er älter als eine
Minute, startet `photobooth-watchdog.service` sie neu.

### Start- und Abschaltbildschirm

Vom Einschalten bis zur fertigen Oberfläche vergehen auf einem Pi 4 rund
dreißig Sekunden, und die Konsole ist absichtlich stumm (`quiet`,
`logo.nologo`). Ohne Zutun bleibt der Schirm die ganze Zeit schwarz, was von
außen aussieht wie eine Box, die gar nicht erst anläuft.

`photobooth-splash.service` zeichnet deshalb schon in der ersten Sekunde der
Benutzerebene direkt in den Framebuffer: weiß, schwarzes Zeichen, „EventPics
Fotobox wird gestartet", darunter ein laufender Balken. Beim Herunterfahren
übernimmt `photobooth-shutdown.service` denselben Bildschirm mit einer Bitte:
den Strom erst trennen, wenn der Bildschirm nach etwa dreißig Sekunden dunkel
ist. Die Box hat keinen sauberen
Ausschalter, und zu frühes Stromtrennen ist genau das, was ein Dateisystem
beschädigt.

Das Bild wird nicht beim Start gerechnet, sondern vorher. Die erste Fassung
baute es mit Pillow, und auf der Box stand es nach zwanzig Sekunden eines
dreiundzwanzig Sekunden langen Starts: vierzehn davon gingen allein für das
Laden von numpy und Pillow drauf, während udev und das Journal dieselbe
SD-Karte sättigten. Jetzt legt `boot-splash.py --render` fertige
Framebuffer-Abzüge unter `.splash-cache` im Projektordner ab, und `boot-splash.sh`
schiebt sie mit `dd` auf den Schirm, ohne Python. Beide Farbtiefen werden
vorgerechnet, weil der Framebuffer früh im Start mit 32 Bit meldet und kurz
darauf mit 16.

Damit der Abschaltbildschirm stehen bleibt, braucht es zwei Eingriffe, und
beide sind erst nach einer Messung am Gerät entstanden: systemd schreibt beim
Herunterfahren seine „Stopped ..."-Zeilen auf die Konsole, und die landet
dabei auf genau dem Terminal, das gerade zu sehen ist. Das Bild verschwand
unter einer Wand aus Text.

- In `cmdline.txt` steht `console=tty3` statt `console=tty1`. Im laufenden
  Betrieb sieht man dadurch nichts mehr von der Konsole, weil Terminal 1
  angezeigt wird.
- `boot-splash.sh shutdown` hängt vor dem Zeichnen den Textkonsolentreiber
  von der Bildfläche ab (`vtcon*/bind`). Danach schreibt nichts mehr darüber.
  Das gilt nur bis zum nächsten Start, und ins Protokoll kommt weiterhin
  alles.

`systemd.show_status=error` allein genügt übrigens nicht, die Statuszeilen
erscheinen beim Herunterfahren trotzdem. Geprüft wurde das, indem die Box am
Ende des Herunterfahrens ihren eigenen Bildschirminhalt gesichert hat: vorher
zu 44 % von Text verdeckt, danach zu 98,6 % weiß.

### Auf die Box übertragen

Mit `tools/deploy.sh`, nie mit einem von Hand getippten `rsync`. Auf der Box
liegen Dateien, die es nirgends sonst gibt und die alle in `.gitignore`
stehen: die Mesh-Schlüssel der Leuchte, die Konfiguration mit PIN und
API-Schlüssel, die Journaldatenbank, die Aufnahmen. Ein schlichtes
`rsync --delete` löscht sie wortlos. Genau das ist einmal passiert, und die
Leuchte musste danach neu eingerichtet werden.

Das Skript trägt die Ausschlussliste fest eingebaut, vergleicht vor und nach
der Übertragung, ob die unersetzlichen Dateien noch da sind, rechnet die
Startbilder vor und startet erst dann neu. `tools/deploy.sh --dry-run` zeigt
vorher, was passieren würde.

### WLAN

Die Box verbindet sich vom eigenen Bildschirm aus: **Einstellungen, dann WLAN**,
Netz antippen, Schlüssel auf der Bildschirmtastatur eingeben. Kein Kabel, keine
Tastatur, kein SSH. Das zählt am Veranstaltungsort, wo nie das Netz von zu
Hause steht.

Dafür braucht es keine Sonderrechte, und das sieht man ihr nicht an. Die Box
läuft über cage in einer echten lokalen Anmeldesitzung auf seat0, genau das
bewirken `PAMName=login` und `TTYPath=/dev/tty1` in `photobooth.service`, und
polkit gibt einer aktiven lokalen Sitzung `network-control` und
`settings.modify.system` von sich aus. Mit `pkcheck` gegen den laufenden Prozess
geprüft: erlaubt. Derselbe `nmcli`-Befehl über SSH wird dagegen mit „System
policy prevents control of network connections" abgewiesen. Prüfen lässt sich
das also nur an der Box selbst.

Zwei Dinge sperren die Funkeinheit auf einem frischen Raspberry Pi OS, und
beide fallen leicht durch, weil keines davon einen Fehler meldet:

```bash
sudo raspi-config nonint do_wifi_country AT     # dein Land, sonst bleibt die Funkeinheit gesperrt
sudo rfkill unblock wifi
sudo nmcli radio wifi on
```

Der Schlüssel steht nie in `argv`, wo ihn jeder lokale Prozess aus `ps` lesen
könnte: `nmcli --ask` nimmt ihn über die Standardeingabe entgegen. Ein
gescheiterter Versuch löscht das Profil, das sonst zurückbliebe, damit ein
vertippter Schlüssel die Box nicht bei jedem Start verfolgt.

### Wenig Arbeitsspeicher (1 GB)

Raspberry Pi OS reserviert auf Geräten mit 1 GB 512 MB fest für Kamera und
Grafik; übrig bleiben rund 390 MB für alles andere. Wird es eng, halbiere die
Reservierung in `/boot/firmware/config.txt`:

```
dtoverlay=vc4-kms-v3d,cma-256
```

Danach neu starten.

### Kamera

Eingestellt ist das **Raspberry Pi Camera Module 3 Standard** (Sensor IMX708,
76° diagonal). Der Sensor liefert 4608×2592 im Format 16:9; für einen
10×15-Ausdruck wird daraus auf 3:2 beschnitten, im Livebild genauso wie im
Foto, damit der Bildschirm zeigt, was gedruckt wird.

```bash
rpicam-hello --list-cameras
```

Wird keine Kamera gefunden, stimmt meist das Flachbandkabel oder dessen
Ausrichtung nicht. Am Pi 3 und Pi 4 passt das 15-Pin-Kabel, am Pi 5 das Kabel von
15 auf 22 Pin. Der Kamera liegen meist beide bei.

**Einmessen.** Stell jemanden mit einem bedruckten Blatt in der Hand auf den
echten Standabstand, dunkle den Raum ab und tippe in den Einstellungen unter
„Kamera und Licht“ auf „Automatisch einmessen“. Die Box zählt fünf Sekunden
herunter und misst dann etwa eine halbe Minute. Zuerst sucht sie sich das
**Licht beim Foto** selbst: nicht das hellste, sondern das dunkelste, das
Bewegung noch einfriert (1/100 s, den Rest gleicht eine Verstärkung bis vier
aus). Darunter werden Belichtung, Weißabgleich und Schärfe gemessen und bleiben
fest. Danach gibt es nichts anzugleichen: Das Foto ist ein Bild aus demselben
Datenstrom, den die Gäste auf dem Schirm sehen, und hat damit von sich aus die
Helligkeit der Vorschau.

Eine Hundertstelsekunde und nicht kürzer, weil Lampen am Stromnetz hundertmal in
der Sekunde flackern und der Sensor Zeile für Zeile belichtet: Alles Kürzere
gibt Streifen. Länger wird die Zeit erst, wenn eine Verstärkung von acht nicht
mehr reicht.

Weil eine Belichtung nur zu der Helligkeit passt, unter der sie gemessen wurde,
werden Licht und Belichtung zusammen übernommen. Der Ergebnisbildschirm zeigt
die gefundenen Werte und bietet „Altes Licht behalten“ an, was den alten Wert
zurücksetzt und neu misst.

Wie hell die Bilder sein sollen, ist Geschmack und kein Messwert. Dafür gibt es
die **Helligkeit der Fotos** (`exposure_bias_ev`): Minus macht sie dunkler, plus
heller, und vier Schritte sind doppelt oder halb so viel Licht. Das wirkt
sofort, ohne neu einzumessen, und im Livebild ist zu sehen, wie das Foto wird.

Die gemessenen Werte behält die Box. Unter „Feineinstellung“ zeigt eine grüne
Marke an jedem Regler, wo sie liegen, und „Zurück zum Gemessenen“ stellt sie
wieder her, wenn jemand von Hand daran gedreht hat. Dort steht auch **Licht beim
Foto selbst suchen** (`light_auto_search`). Es schaltet sich ab, sobald du das
Licht beim Foto selbst verstellst. Dann wird nur unter deinem Wert gemessen, und
das Ergebnis schlägt höchstens vor, mehr Licht zu geben.

Eingemessen ist für das Licht, das gerade da war. Darum vergleicht die Box jedes
Foto damit. Kommt nur noch halb so viel Licht an, wird es deutlich gelber oder
ist in fünf Fotos hintereinander nichts mehr scharf, steht auf der Startseite
zum Beispiel **„Fotos zu dunkel, bitte neu einmessen“**. Ein Tipp darauf führt
nach der PIN zum Einmessen. Von selbst ändert die Box nichts.

Die **Schärfe** wird im Bild gemessen. Der Autofokus der Kamera meldet immer
eine Entfernung, auch vor einer leeren Wand. Darum macht die Box bei elf
Stellungen der Linse ein Bild und nimmt die, bei der das Nächste in der Mitte am
meisten Einzelheiten zeigt. Findet sie nichts, sagt sie das und behält den alten
Wert.

`LensPosition` ist dem Namen nach in Dioptrien angegeben, also 1 geteilt durch
die Entfernung in Metern. Mit dem Maßband nachprüfen lässt sich das nicht: Die
Skala ist für jedes Camera Module 3 dieselbe und stimmt bei keinem genau. An der
ersten Box ist 1,1, dem Namen nach 0,9 m, auf zwei Meter scharf.

### Ton

Die Box ist still. Es gab einmal Töne über den HDMI-Anschluss des Bildschirms:
einen mitzählenden Countdown, ein Klacken beim Auslösen, einen Dreiklang zum
fertigen Blatt. Sie sind im Oktober 2026 wieder herausgeflogen: auf einer Feier
hört sie ohnehin niemand, und was man nicht hört, muss man auch nicht
einstellen, erklären oder reparieren.

Der Countdown steht groß auf dem Schirm, und der Blitz sagt, dass ausgelöst
wurde.

### Verkabelung

| Funktion | GPIO (BCM) | Header-Pin | Beschaltung |
|---|---|---|---|
| Auslöser-Taster | 17 | 11 | gegen GND, interner Pull-up |
| Taster-LED | 27 | 13 | über 330 Ω, bei 12-V-LED über MOSFET |
| Licht (PWM) | 18 | 12 | an das Gate des MOSFET-Moduls |
| Masse | GND | 6, 9, 14 … | gemeinsame Masse mit dem 12-V-Netzteil |

### Woran die Leuchte hängt

Die Box kennt vier Arten von Licht, eingestellt unter `light.kind` oder in den
Einstellungen unter „Kamera und Licht“, Reiter „Feineinstellung“:

| `kind` | Leuchte | Dimmen |
|---|---|---|
| `pwm` | selbstgebaute 12-V-Fläche am MOSFET-Modul | über die PWM des Pi |
| `dmx` | beliebiger Scheinwerfer am DMX-Bus | über DMX512 |
| `godox` | Leuchte von Godox | über Bluetooth, Helligkeit und Farbtemperatur |
| `none` | gekaufte Leuchte ohne Fernsteuerung | gar nicht |

Kann die Box die Helligkeit nicht ändern, verschwinden die Lichtknöpfe auf dem
Gästebildschirm, und in den Einstellungen steht statt der Regler ein Satz, der
das sagt. Kann sie die Farbtemperatur nicht ändern (alles außer `godox`),
verschwindet deren Feld.
Ein Regler, der nichts bewirkt, verwirrt mehr, als er nützt.

**Die Farbtemperatur steht hinter der PIN**, nicht auf dem Gästebildschirm. Die
Helligkeit des Einstelllichts darf jeder verstellen, sie hat auf das Foto keinen
Einfluss. Die Farbe hat einen: Der Weißabgleich ist darauf eingemessen, und wer
im Vorbeigehen daran dreht, färbt jedes Bild des Abends ein.

**Godox über Bluetooth.** Die Leuchten sind Knoten in einem Bluetooth-Mesh,
keine einfachen BLE-Geräte. Das Protokoll ist nachgebaut; `install-pi.sh` holt
die Bibliothek nach `vendor/godox-mesh` (MIT). Verbunden wird die Leuchte beim
ersten Einschalten am Bildschirm: Der Willkommensbildschirm sagt, wie man sie
zurücksetzt, und erledigt den Rest auf Knopfdruck. An der LP400Bi geht das über
MENU → Bluetooth → Reset.

Geht dabei etwas schief, zeigen dieselben Schritte auf der Kommandozeile mehr
Einzelheiten:

```bash
cd vendor/godox-mesh
export PYTHONPATH=src
python3 -m godox_mesh_bt scan --timeout 10          # Adresse suchen

# Ohne --address: der Befehl sucht selbst und verbindet sofort danach.
python3 -m godox_mesh_bt provision --output ../../godox-mesh-state.json

# Für die nächsten Befehle muss nebenher ein Suchlauf laufen, sonst scheitern
# sie mit „device not found“, siehe unten.
(timeout 30 bluetoothctl scan on >/dev/null &) ; sleep 6
python3 -m godox_mesh_bt rebind --device <Adresse> --state ../../godox-mesh-state.json
python3 -m godox_mesh_bt set --device <Adresse> --state ../../godox-mesh-state.json \
    --brightness 50 --cct 4000
```

Danach `light.kind` auf `godox` und `light.address` auf die Adresse setzen, das
macht der Willkommensbildschirm sonst selbst. Auf beiden Wegen **ersetzt das die
Kopplung mit der Godox-App**. Die App sieht die Leuchte erst wieder nach einem
Zurücksetzen.

Drei Dinge, die wir am Pi gelernt haben und die die Software erledigt:

- **Erst suchen, dann verbinden.** BlueZ löst eine Adresse nur auf, wenn es das
  Gerät kürzlich gesehen hat; ohne Suchlauf scheitert jeder Start mit
  „Device not found“.
- **Der Mesh-Zähler darf nie zurückfallen.** Jeder Befehl verbraucht eine
  laufende Nummer, und die Leuchte verwirft stillschweigend alles, was sie schon
  gesehen hat, ohne Fehlermeldung, sie tut dann einfach nichts. Beim Start wird
  der Zähler deshalb um 2000 vorgezogen und sofort gesichert.
- **Die Schlüsseldatei wird atomar geschrieben.** Sie enthält die Mesh-Schlüssel;
  geht sie verloren, muss die Leuchte neu eingerichtet werden. Ein Stromausfall
  mitten im Schreiben hatte sie am Pi schon einmal auf null Bytes gekürzt.

Bluetooth muss dafür eingeschaltet bleiben, `optimize-boot.sh` schaltet es
deshalb **nicht** mehr ab.

**DMX.** DMX512 ist der Standard der Veranstaltungstechnik, damit lässt sich
praktisch jeder Scheinwerfer ansteuern. Am Pi braucht es einen Wandler von TTL
auf RS-485: entweder einen USB-Adapter mit FTDI-Chip, dann steht die
Schnittstelle als `/dev/ttyUSB0` da und Bluetooth bleibt frei, oder einen MAX485
an `/dev/serial0`. Der zweite Weg ist billiger, aber die kleine UART des Pi hängt
am Kerntakt und trifft 250000 Baud nicht zuverlässig. Dafür müsste die große
UART an den Stecker, und die ist ab Werk für Bluetooth reserviert. Einstellungen:
`light.dmx_port`, `light.dmx_channel`, und für Scheinwerfer, die vor dem Dimmen
einen Betriebsart-Kanal gesetzt haben wollen, `light.dmx_extra` als
`{"Kanal": Wert}`. Es sendet ein Faden im Hintergrund mit 30 Paketen je Sekunde,
denn ein DMX-Empfänger fällt ohne Nachschub nach etwa einer Sekunde auf Schwarz.
Gebraucht wird `python3-serial`, das `install-pi.sh` mitinstalliert.

### Flimmern und PWM-Frequenz

Gedimmtes PWM-Licht und eine kurze Belichtung schlagen gegeneinander: Fällt in
eine Belichtung nur eine Handvoll Lichtpulse, entscheidet der Zufall, wie viele
es sind, und der zeilenweise auslesende Sensor malt daraus Streifen ins Bild.

Am Pi 4 mit einem D4184-Modul und 6,5 ms Belichtung gemessen, Streifenstärke im
Bild bei 30 % Dimmwert:

| PWM | Streifen bei 30 % | Streifen bei 3 % | Dimmkurve |
|---|---|---|---|
| 200 Hz | 19 % | 65 % | nahezu linear |
| 1 kHz | 7 % | - | leicht gestaucht |
| **2 kHz** | **2,5 %** | **8,5 %** | 3 % Dimmwert ergeben 20 % Licht |
| 5 kHz | 2,3 % | - | 30 % ergeben 68 % |
| 10 kHz | 2,9 % | - | 30 % ergeben 94 %, kaum noch dimmbar |

**2 kHz ist die Vorgabe.** Darunter sieht man Streifen, darüber kippt das
Dimmen: Das Gate des MOSFET wird über einen Widerstand entladen, und je kürzer
die Periode, desto weniger schafft er es, ganz abzuschalten. Mit einem Modul
mit echtem Gate-Treiber wären auch 10 kHz sauber und linear. Die Dimmkurve ist
dadurch gestaucht: 5 % Dimmwert ergeben rund 22 % Licht, 30 % ergeben 51 %.

### Hardware-PWM statt Software-PWM

Das Signal erzeugt die PWM-Einheit des Chips, nicht lgpio. Der Unterschied
zeigt sich erst unter Last: lgpio zählt seine Flanken in einem Thread, und wenn
die Kerne beschäftigt sind, verrutschen sie. Am Pi 4 gemessen, Licht auf 5 %,
Helligkeit des Livebildes über je 60 Sekunden:

| | im Leerlauf | mit vier Kernen unter Volllast |
|---|---|---|
| lgpio, in Software | ±1,8 % | **Sprünge bis +20 %, alle 4 Sekunden** |
| PWM-Einheit des Chips | ±0,4 % | ±0,2 % |

Das sieht man als kurzes Aufblitzen der Leuchte, mehrmals pro Minute. Dafür
braucht es eine Zeile in der `config.txt`, die `autostart/setup.sh` einträgt:

```
dtoverlay=pwm,pin=18,func=2
```

**Eine Falle dabei:** Der Overlay legt den Pin beim Hochfahren auf die
PWM-Funktion. Belegt ihn danach irgendetwas als gewöhnlichen Ausgang (etwa der
Software-Fallback, wenn der Start einmal schiefgeht), dann läuft die
PWM-Einheit zwar weiter, ihr Signal kommt aber nicht mehr am Pin an: Register
sauber gesetzt, Leuchte dunkel, kein Fehler im Log. `HardwarePwm` legt den Pin
deshalb bei jedem Start selbst zurück (`pinctrl set 18 a5`) und prüft nach.

Gibt es die PWM-Einheit nicht, läuft das Licht wie früher über gpiozero. Dann
steht eine Warnung im Log.

Die Aufnahme selbst ist davon nicht betroffen: Eine Sekunde vor dem Auslösen
geht das Licht auf volle Leistung, und bei 100 % gibt es kein PWM mehr.
Gemessen bleiben dann 2,6 % Streuung übrig, und das ist Bildrauschen.

**Niemals 12 V auf einen GPIO-Pin.** Die Leuchte wird ausschließlich über den
MOSFET geschaltet, und die Masse des 12-V-Netzteils muss mit der Pi-Masse
verbunden sein.

### Adressierbare LED-Kette (WS2812B)

Optional, für Status- und Countdown-Licht. **Nicht als Hauptlicht**: RGB-Pixel
mischen Weiß aus drei schmalen Spektrallinien, darunter sehen Hauttöne schlecht
aus, und ihr internes PWM schlägt gegen kurze Belichtungszeiten.

Angesteuert wird über SPI statt über die übliche DMA-Bibliothek: Das braucht
keine Root-Rechte, kollidiert nicht mit der Onboard-Audioausgabe und
funktioniert auch auf dem Pi 5.

| Signal | Anschluss |
|---|---|
| Daten (DIN) | GPIO 10, Pin 19 (SPI MOSI) |
| Masse | GND, gemeinsam mit dem Netzteil der Kette |
| 5 V | eigenes Netzteil, **nicht** aus dem Pi bei mehr als ein paar LEDs |

`install-pi.sh` schaltet SPI ein. **Pegelwandler:** WS2812B erwarten rund 3,5 V
auf der Datenleitung, der Pi liefert 3,3 V. Kurze Ketten laufen oft trotzdem,
längere flackern. Sauber wird es mit einem 74AHCT125 als Pegelwandler.

**Falsche Farben?** Wenn Rot als Grün erscheint, hat dein Streifen eine andere
Byte-Reihenfolge als GRB. Dann ist es kein WS2812B, sondern ein verwandter
Typ.

### Drucker einrichten

Einstecken und einschalten genügt: Die Box sucht den Drucker selbst, legt ihn in
CUPS an und stellt das Papier ein, das darin liegt. Das gilt für jeden
Fotodrucker, den Gutenprint kennt, und für den Selphy CP1500. Von Hand geht es
so:

```bash
sudo lpinfo -v | grep -i canon          # angeschlossenes Gerät samt Seriennummer
sudo lpinfo -m | grep -i selphy         # passende Treiber
sudo lpadmin -p Selphy -E \
     -v "usb://Canon/SELPHY%20CP1500?serial=<Seriennummer>" \
     -m "gutenprint.5.3://canon-cp1300/expert"
sudo lpadmin -p Selphy -o PageSize=Postcard -o StpBorderless=True -o StpImageType=Photo
sudo lpadmin -d Selphy
lpstat -p -d
```

**Der CP1500 fehlt in Gutenprint 5.3.4**. Der Treiber ist älter als der
Drucker. Nimm den **CP1300**: Dieselbe Protokollfamilie (`CMD:Raster3`), und der
CP1500 druckt damit. `StpBorderless=True` ist für Fotos Pflicht, sonst bleibt ein
weißer Rand; `StpImageType=Photo` schaltet die Rasterung um.

**Die Falle, die eine Stunde kostet:** `ipp-usb` greift sich beim Einstecken
jeden USB-Drucker und sucht IPP und einen Scanner. Beim Selphy findet es beides
nicht, setzt den Drucker zurück und lässt dabei gelegentlich eine Verbindung
offen. Danach meldet `lpinfo -v` gar kein USB-Gerät mehr, der Drucker steht
trotzdem in `lsusb`, und im Log steht nur `Failed to detach "usblp" module`,
was in die falsche Richtung zeigt, denn `usblp` ist unschuldig. `install-pi.sh`
legt deshalb `/etc/ipp-usb/quirks/photobooth.conf` an:

```
[Canon SELPHY *]
  blacklist = true
```

Danach steht beim Einstecken `Device is blacklisted` im Protokoll von ipp-usb,
und CUPS bekommt den Drucker.

Die Fotobox druckt auf den **Standarddrucker** von CUPS:

```bash
sudo lpadmin -d Selphy
```

`Postcard.Fullbleed` in `config.json` (`printer.media`) ist der übliche Wert für
10×15 cm randlos beim Selphy. Falls der Ausdruck beschnitten wird, hier zuerst
ansetzen. Zum Testen ein Foto machen und auf „Drucken" tippen.

### EventPics-Galerie

Soll die Box hochladen, braucht sie den API-Schlüssel des Events. Der ist über
dreißig zufällige Zeichen lang, die niemand gern auf einem Touchscreen tippt.
Unter Einstellungen → EventPics-Galerie scannst du ihn darum als QR-Code: Ein
eigener Bildschirm zeigt das Livebild groß, die Kamera stellt dabei selbst
scharf und belichtet selbst, und jedes Bild wird angeschaut, bis ein Code
gefunden ist. Halte ihn eine Handbreit bis einen Arm weit vor die Kamera. Dafür
muss `zbar-tools` installiert sein, `install-pi.sh` holt es mit; fehlt es, sagt
die Seite das, und es bleibt das Eintippen.

Auf dem Code darf der Schlüssel allein stehen. Erkannt werden außerdem
`apikey=…`, JSON mit `apiKey` und `eventpics://setup?apiKey=…`.
Danach holt die Box mit dem Schlüssel die Liste der Events und Alben, und du
wählst auf derselben Seite aus, wohin die Bilder gehen. Der Schlüssel landet in
`config.json`, die in `.gitignore` steht und die `tools/deploy.sh` nicht
anfasst.

Beim Event steht, wie viel Speicher noch frei ist, unter 500 MB als Warnung. Ist
er voll, geht kein Bild verloren: Sie sind auf dem USB-Stick und gehen von selbst
hoch, sobald im Event wieder Platz ist.

## Wo die Bilder sind

Auf dem USB-Stick, und nur dort. Sie gehören den Leuten auf dem Fest. Auf der
Speicherkarte bleibt keines zurück, und beim nächsten Fest taucht keines auf.

- **Vom Auslösen bis zum Stick** liegt ein Bild im Arbeitsspeicher. Die Box
  schreibt es auf den Stick, liest es dort zur Kontrolle noch einmal und löscht
  es danach aus dem Speicher.
- **Ohne Stick keine Aufnahme.** Dasselbe gilt, wenn er voll ist oder nichts
  annimmt. Der Bildschirm sagt, was los ist, und mit einem anderen Stick geht es
  sofort weiter.
- **Zu früh abgesteckt?** Fehlen noch Bilder, bittet die Box darum, den Stick noch
  einmal anzustecken. Verloren sind sie erst, wenn sie vorher ausgeschaltet wird,
  und davor warnt sie. Nach sechs Stunden ohne Stick löscht sie sie.
- **In die Galerie** gehen die Bilder vom Stick. War auf dem Fest kein Internet,
  steckst du ihn später noch einmal an, sobald die Box welches hat. Jedes Bild
  kommt in das Event, bei dem es aufgenommen wurde, auch wenn inzwischen ein
  anderes eingestellt ist.
- **Die Bildleiste am Startbildschirm** zeigt nur das laufende Fest. Nach dem
  Ausschalten ist sie leer, und Druckaufträge, die noch warten, sind verworfen.

Bis Dezember 2026 lagen die Bilder auch auf der Speicherkarte, unter `captures/`.
Was dort noch liegt, rührt die Box nicht an: Es kommt auf keinen Stick und bleibt,
bis du es selbst löschst.

## Gut zu wissen

- **PWM-Licht und kurze Belichtung schlagen gegeneinander.** Ein gedimmter
  LED-Streifen erzeugt bei kurzen Belichtungszeiten sichtbare Helligkeits-
  schwankungen von Bild zu Bild. Deshalb fährt das Licht für die Aufnahme auf
  100 % Duty, also durchgehend an statt gedimmt.
- **Kein Xenon-Blitz.** Die Pi-Sensoren haben Rolling Shutter; ein kurzer Blitz
  belichtet nur einen Teil des Bildes.
- **Aufnahmen werden im Hintergrund gespeichert.** picamera2 arbeitet eine
  Aufnahme im Takt der Oberfläche ab. Früher kodierte und schrieb es dort auch
  das JPEG; war die Speicherkarte gerade beschäftigt, stand die Oberfläche mit,
  und jede zwanzigste Aufnahme dauerte bis zu 3,5 Sekunden. Jetzt werden dort nur
  die Pixel kopiert, geschrieben wird in einem eigenen Thread, und wer die Datei
  braucht, wartet mit `wait_for_writes()` darauf.

## Autostart

`bash autostart/setup.sh` richtet alles ein, was eine Fotobox ohne Tastatur
braucht. Rückgängig mit `bash autostart/setup.sh --remove`. Dienste einer
älteren Version mit Browser-Kiosk räumt es dabei mit weg.

| Datei | Wofür |
|---|---|
| `photobooth.service` | die Fotobox im Vollbild in cage, startet bei Absturz neu |
| `photobooth-watchdog.service`, `watchdog.sh` | startet die Fotobox neu, wenn die Oberfläche hängt |
| `hide-cursor.py` | unsichtbarer Mauszeiger, für Touchscreens, die sich als Maus melden |
| `photobooth-touch.service`, `touch-bridge.py` | Touchscreens, die sich als Maus melden |
| `99-photobooth-usb.rules`, `usb-mount.sh` | USB-Stick ohne Desktop einhängen |
| `50-photobooth-journal.conf` | Systemprotokoll überlebt einen Neustart |
| `50-photobooth-cups.conf` | alte Druckaufträge kommen nach dem Einschalten nicht mehr aus dem Drucker |
| `photobooth-splash.service`, `photobooth-shutdown.service`, `boot-splash.sh` | Start- und Abschaltbildschirm |
| `photobooth-card.service`, `card.sh` | vergessene PIN und SSH-Schlüssel vom Laufwerk der Karte, füllt beim Image die ganze Karte aus |
| `printer-reset.sh` | weckt einen Selphy, der mitten im Druck stehen bleibt |
| `optimize-boot.sh` | kürzerer Start, rückgängig mit `--undo` |

## Aufbau

```
photobooth.py               Einstiegspunkt
config.example.json         alle veränderbaren Werte, Vorlage für config.json
install-pi.sh               Pakete, SPI
set-pin.sh                  PIN für die Einstellungen neu setzen
booth/
  backend.py                setzt Kamera, Ablauf, USB-Stick und Upload zusammen
  session.py                Ablauf einer Aufnahme
  layouts.py, overlays.py   Collagen, Rahmen, Schriften
  eventpics.py              Upload und QR-Code je Bild
  usb.py, journal.py        die Bilder auf dem Stick, Warteschlange
  admin.py                  PIN und die Felder der Einstellungen
  palette.py                Farben und die fertigen Farbschemen
  language.py, languages/   was die Fotobox sagt, eine Datei für jede Sprache
  hardware/                 Kamera (picamera2), GPIO (gpiozero/lgpio), LED-Kette,
                            Drucker (CUPS), WLAN (NetworkManager), Systemwerte -
                            jeweils mit Simulation
  ui/                       die Oberfläche: Willkommen, Gäste, Einstellungen,
                            Tastatur, PIN
autostart/                  Autostart, Wächter, Touch, USB, Startzeit
tests/                      Prüfungen, laufen am Rechner ohne Box
tools/build-image.sh        die fertige Speicherkarte bauen
tools/stress_test.py        Stresstest mit echter Kamera
tools/deploy.sh             auf die Box übertragen und neu starten
docs/build-guide.de.md     die Bauanleitung mit Bildern
docs/drawing-*.svg         Konstruktionszeichnungen
docs/pi-mount.stl          Halter für den Pi, zum Drucken
docs/                      Entscheidungen und ihre Gründe
captures/                   was die Box selbst zeichnet: Hintergründe, Vorschauen
```

RPi.GPIO wird bewusst nicht verwendet, es funktioniert auf dem Pi 5 nicht.
gpiozero greift dort auf lgpio zu.

## Sprache

Die Fotobox spricht Deutsch, Englisch, Spanisch, Französisch, Italienisch und
Portugiesisch. Eine neue fragt auf der ersten Seite danach, später steht die
Sprache in den Einstellungen. Ein Tippen stellt sie sofort um, auch für die
Gäste, und die Tastatur am Bildschirm gleich mit. Buchstaben anderer Sprachen
liegen hinter der Taste `áñç`. Was jemand selbst eingetippt hat, bleibt, wie es
ist.

Die Quelle ist Deutsch und steht im Code, eingefasst in `tr()`. Jede andere
Sprache ist eine Datei in `booth/languages` mit dem deutschen Text als Schlüssel.
Was dort fehlt, bleibt deutsch. Zwei Prüfungen helfen, wenn sich Texte ändern oder
eine Sprache dazukommt:

```bash
python3 tests/test_languages.py                  # gibt es jeden Text in jeder Sprache
python3 tests/test_languages.py --missing fr     # was noch zu übersetzen ist
python3 tests/test_text_fits.py --language fr    # hat alles Platz auf den Bildschirmen
```

Quelltext, Kommentare und Dateinamen sind englisch, gespeicherte Werte und
Optionsnamen auch. Nur auf Deutsch gibt es die Bauanleitung und das, was die
Skripte zum Einrichten ausgeben.

## Lizenz

GPL-3.0-or-later, siehe [LICENSE](LICENSE).

Du darfst die Software für alles verwenden, auch gewerblich. Wer sie verändert
und weitergibt, muss seinen Quelltext unter derselben Lizenz offenlegen. Genau
darum geht es: Ein Fotobox-Verleih darf darauf aufbauen, aber kein geschlossenes
Produkt daraus machen, bei dem der EventPics-Upload stillschweigend fehlt.

Die Bibliothek unter `vendor/godox-mesh` holt `install-pi.sh` und sie ist nicht
Teil dieses Repositorys. Sie hat ihre eigene MIT-Lizenz.
