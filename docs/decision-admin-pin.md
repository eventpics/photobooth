# Zugang zum Einstellbereich: Stand der Überlegung

Stand: 31.12.2026 (zuerst 10.09.2026). Diese Notiz hält fest, **warum** es
zurzeit nur eine feste PIN gibt, damit die Frage nicht in einem Jahr von vorn
diskutiert wird.

## Wie es heute ist

Eine vierstellige PIN, im Klartext in `config.json`.

- **Beim ersten Einschalten** fragt der Willkommensbildschirm nach einer PIN.
  Dieser Schritt lässt sich als einziger nicht überspringen. Keine Box geht so
  versehentlich mit der `1234` in Betrieb, die in jeder Anleitung steht.
- **Vergessen?** Karte aus dem Pi nehmen, in einen Rechner stecken und auf dem
  Laufwerk, das dort erscheint, einen leeren Ordner `new-pin` anlegen. Beim
  nächsten Einschalten fragt die Box nach einer neuen PIN, alles andere bleibt.
  Darum kümmert sich `autostart/card.sh`.
- **Mit Tastatur oder SSH** geht es auch ohne Ausbau: `bash set-pin.sh` setzt
  eine neue PIN, ohne die alte zu kennen. Das Skript hält den Dienst dafür kurz
  an: Die laufende App hält die Einstellungen im Speicher und würde die neue PIN
  beim nächsten Speichern sonst mit der alten überschreiben.

**Bis 16.09.2026** gab es eine Zurücksetzung über eine Datei auf einem
USB-Stick, gültig zehn Minuten nach dem Einschalten, mit einem Hinweis dazu auf
dem Anmeldebildschirm. Beides ist entfernt: Einen Stick steckt jeder Gast an,
und die Anleitung stand vor seiner Nase. Der Ordner auf der Karte ist etwas
anderes. Wer an die Karte will, muss die Box öffnen, und wer die Karte in der
Hand hat, hat ohnehin alles.

## Warum keine Hashes, kein Recovery-Code, keine signierten Dateien

Drei Gründe, in dieser Reihenfolge.

**Die eigentliche Grenze ist das Betriebssystem, nicht die Anwendung.** Ein
signiertes Reset-Verfahren über einem offenen System wäre eine Panzertür in
einer Wand aus Pappe. Zuerst kam darum die Kiosk-Absicherung:

| | Box von Hand eingerichtet | Fertige Speicherkarte |
|---|---|---|
| Benutzer der Fotobox | der eigene, mit `sudo` | `photobooth`, ohne `sudo` und ohne Passwort |
| Desktop | aus | nicht installiert |
| Anmeldung an der Konsole | mit Passwort | es gibt kein Passwort |
| SSH | wie im Imager gewählt | aus, nur mit eigenem Schlüssel einzuschalten |

Bei der fertigen Speicherkarte (`tools/build-image.sh`) darf die Fotobox genau
zwei Dinge als `root`: den Pi ausschalten und den Drucker aufwecken. SSH geht
erst an, wenn jemand seinen öffentlichen Schlüssel als `ssh-key.pub` auf das
Laufwerk der Karte legt, und dann nur mit diesem Schlüssel, nie mit Passwort.

**Eine gehashte vierstellige PIN schützt nichts.** Vier Ziffern sind 10 000
Möglichkeiten. Nachgemessen: **2,8 Millisekunden**, um alle durchzuprobieren.
Wer die Datei lesen kann, hat die PIN, ob gehasht oder nicht. Für einen langen
zufälligen Recovery-Code gilt das nicht, dort wäre ein Hash sinnvoll.

**Die Box gehört zurzeit einer Person.** Sie wird nicht vermietet, sondern vom
Eigentümer selbst zu Veranstaltungen mitgenommen. Der Bedrohungsfall „Gast auf
der Feier greift den Einstellbereich an" ist abgedeckt: Ohne PIN und ohne
Konsole kommt er nicht hinein.

## Was tatsächlich schützenswert ist

Nicht die Kameraeinstellungen, die sind Ärgernis, kein Schaden. Der Wert ist
der **EventPics-API-Schlüssel**: Damit kann jemand in *jedes* Event des Kontos
hochladen, nicht nur in das eingestellte. Deshalb steht er im Einstellbereich
nur maskiert, und `config.json` hat die Rechte `600`. Bis 30.12.2026 gingen die
bei jedem Speichern verloren, weil die App die Datei neu anlegt.

## Wenn vermietet wird, ändert sich der Bedrohungsfall

Dann ist der Betreiber nicht der Nutzer, und der Mieter hat tagelang physischen
Zugriff. Dafür sind zwei Dinge nötig, in dieser Reihenfolge:

1. **Rücksetzen zwischen den Vermietungen.** Ein Skript, das PIN, API-Schlüssel,
   Bilder und Protokoll auf Auslieferungszustand bringt. Das löst „nach zehn
   Vermietungen kennen zehn Kunden die PIN", kein Recovery-Verfahren tut das.
   Und ohne dieses Skript bekommt der nächste Kunde die Fotos des vorigen mit.
2. **Signierte Reset-Dateien.** Deren Vorteil ist *nicht* höhere kryptografische
   Stärke: Gegenüber einem langen Zufallsgeheimnis sind sie gleich stark,
   solange die Datei nicht durch fremde Hände muss. Ihr echter Vorteil ist
   **ein privater Schlüssel für viele Boxen**: Bei zehn Geräten im Umlauf will
   niemand zehn Geheimnisse verwalten.

## Für die kostenlose DIY-Software

Ein Recovery-Code bei der Ersteinrichtung war hier lange die Idee. Er ist nicht
mehr nötig: Der Ordner `new-pin` leistet dasselbe, offline und ohne zweites
Werkzeug, und niemand kann ihn verlegen.

Signierte Dateien gehören dort **nicht** hin: Sie verlangen ein zweites
Programm auf einem Rechner, das gebaut, dokumentiert und unterstützt werden
müsste.

## Entscheidung

Es bleibt bei der einen PIN. Wieder aufzugreifen, sobald das erste Gerät
vermietet wird, dann in der Reihenfolge: Rücksetz-Skript, signierte Dateien. Zu
bedenken ist dabei auch der Ordner `new-pin`: Ein Mieter, der die Box öffnen
kann, setzt sich damit seine eigene PIN.
