# Kameraeinstellungen bleiben fest — Stand der Überlegung

Stand: 11.09.2026.

## Die Entscheidung

Belichtung, Weißabgleich und Fokus werden **vor der Veranstaltung einmal
eingemessen** und bleiben dann, bis jemand sie ändert. Die Kamera regelt
nichts selbst nach.

## Warum nicht automatisch

Eine Automatik regelt auf das, was gerade im Bild ist. Bei einer Fotobox ist
das mal ein dunkler Anzug, mal ein weißes Brautkleid, mal fünf Leute dicht
gedrängt. Jedes Bild sähe anders aus als das vorige — und ein Streifen aus
vier Aufnahmen, in dem jede Aufnahme eine andere Hauttonfarbe hat, ist
unbrauchbar. Feste Werte liefern denselben Look den ganzen Abend.

Dazu kommt: Die Beleuchtung an einer Fotobox ist **gemacht**, nicht
vorgefunden. Das Aufnahmelicht schaltet sich für den Auslöser ein. Genau
darauf wird eingemessen — und genau das ändert sich während des Abends nicht.

## Was daraus folgt

**Eingemessen wird unter dem Licht, unter dem später fotografiert wird.**
Deshalb fährt die Messung das Aufnahmelicht hoch. Ein Abgleich bei Ruhelicht
ergäbe Werte, die beim ersten Blitz nicht mehr stimmen.

**Die Werte gelten nur für diesen Raum und diese Tageszeit.** Wer nachmittags
bei Tageslicht einmisst und abends im Saal fotografiert, bekommt zu dunkle
Bilder — und umgekehrt ein weißes Nichts. Das ist kein Fehler der Software,
sondern die Kehrseite fester Werte.

**Das Livebild sieht dann auch falsch aus.** Es benutzt dieselben Werte.
Steht die Box mittags am Fenster, während eingemessen wurde, als es dunkel
war, ist die Vorschau überstrahlt. Das ist die ehrliche Anzeige dessen, was
die Kamera gerade täte — und damit der Hinweis, dass neu eingemessen gehört.

## Nachtrag 20.11.2026: Das Foto war dunkler als die Vorschau

Mit gleich eingestelltem Einstell- und Aufnahmelicht kam das Foto sichtbar
dunkler heraus als das Livebild davor. Die erste Vermutung, die Aufnahme
missachte die eingemessenen Werte und regle selbst, war falsch. Gemessen am Pi:

```
Vorschau (2304x1296, gebündelt)   Mittelwert 146,4
Foto     (4608x2592, ganzer Chip) Mittelwert 100,4   also 0,686 davon
```

Die Ursache ist der Sensormodus. Das Livebild fasst vier Fotodioden zu einem
Bildpunkt zusammen, die Aufnahme liest jede einzeln. Bei gleicher Zeit und
gleicher Verstärkung sammelt ein Bildpunkt der Aufnahme also etwa die Hälfte
des Lichts. Dazu kommt die Gammakurve der Bildverarbeitung, nach der der
Ausgabewert etwa mit Licht hoch 0,63 wächst.

**Entschieden: messen statt rechnen.** Der Zusammenhang hängt an Sensor,
Treiber und Firmware, und eine Formel, die auf einem Chip stimmt, stimmt auf
dem nächsten nicht. Das Einmessen macht darum am Ende echte Aufnahmen,
vergleicht sie mit dem Livebild und legt das Ergebnis als
`capture_gain_factor` in der Konfiguration ab. Auf der Testbox sind es 1,91,
und das Foto liegt danach bei 97,7 % der Vorschau, gemessen durch die fertige
JPEG-Datei hindurch.

Unterwegs kam ein echter Fehler mit heraus: Werte, die kurz vor dem
Moduswechsel an die laufende Kamera geschickt werden, erreichen die Aufnahme
nicht. Sie müssen in der Konfiguration des Aufnahmemodus stehen, sonst
verwirft der Wechsel sie.

## Nachtrag 20.11.2026: Wie hell ein Bild sein soll, ist Geschmack

Das Einmessen hat eine Zielhelligkeit, und es behandelte sie als Messwert:
Was darunter lag, galt als zu dunkel, und die Lichtsuche drehte die Leuchte
hoch. Bei einem Aufnahmelicht von 17 % hätte sie auf etwa 98 % gestellt. Das
sind zwei Blendenstufen mehr als gewollt: An der Testbox sind 30 bis 40 %
gewünscht, und die Bilder dürfen eher dunkler sein.

Daraus zwei Felder statt einer Automatik:

- **Bildhelligkeit** (`exposure_bias_ev`), in Viertelstufen von -2 bis +1.
  Verschiebt das Ziel, nicht das Ergebnis. Minus macht die Fotos dunkler.
- **Aufnahmelicht selbst suchen** (`light_auto_search`). Aus heißt: Der
  eingestellte Wert bleibt stehen, es wird nur darunter gemessen.

Dazu neue Worte auf dem Ergebnisbildschirm. Eine lange Belichtungszeit heißt
nicht mehr „zu dunkel“, sondern „Bewegung wird verwischen“, denn das ist, was
sie wirklich kostet. Der Ratschlag zum Licht steht jetzt als Angebot da
(„Wenn du das willst: …“) und nennt den eingestellten Wert, statt eine hellere
Leuchte zu verlangen.

## Nachtrag 22.11.2026: Der Angleich ist weggefallen

Der oben beschriebene Angleich gibt es nicht mehr, und mit ihm nicht mehr den
`capture_gain_factor`. Der Grund ist nicht die Messung, die war richtig,
sondern der Moduswechsel, auf dem sie aufbaute: Er läuft auf dem Faden der
Oberfläche und hat die Box am ersten Abend viermal eingefroren, gemessen bis
zu 8,3 Sekunden Stillstand.

Die Kamera läuft jetzt dauerhaft auf 3888 x 2592 und liefert nebenher einen
kleinen Datenstrom für den Schirm. Das Foto ist ein Bild aus dem großen Strom,
also genau das, was die Gäste gesehen haben, in voller Auflösung und ohne
zweite Belichtung. Damit ist die Helligkeit von Vorschau und Foto von sich aus
dieselbe, und die drei Sekunden des Angleichs beim Einmessen sind frei
geworden. Was es kostet: Bilder je Sekunde im Livebild (12 statt 30) und
zusammenhängenden Speicher, weshalb in `/boot/firmware/config.txt`
`cma-384` steht.

## Nachtrag 27.12.2026: Drei Schritte, und die Helligkeit wirkt sofort

Die Kameraseite war eine Liste aus neun Reglern, und keiner sagte, was normal
ist. Übrig sind drei Schritte, die aufeinander aufbauen: Licht, Einmessen,
Geschmack. Was das Einmessen von selbst stellt, steht im Reiter
„Feineinstellung“, jeder Regler mit einer grünen Marke für den üblichen oder
den gemessenen Wert.

- **Helligkeit der Fotos** (früher „Bildhelligkeit“) verschiebt Belichtung und
  Verstärkung sofort, nicht erst das Ziel der nächsten Messung. Gerechnet wird
  vom gemessenen Wert aus und nicht vom letzten Schritt: In einem dunklen Raum
  stößt die Kamera an ihre Grenze, und einmal heller und wieder dunkler endete
  sonst dunkler als vorher.
- Was gemessen wurde, bleibt gespeichert (`camera.measured`). „Zurück zum
  Gemessenen“ stellt es wieder her.
- **Licht beim Foto selbst suchen** (früher „Aufnahmelicht selbst suchen“)
  schaltet sich ab, sobald jemand das Licht beim Foto von Hand verstellt. Wer
  es selbst wählt, soll es nicht beim nächsten Einmessen wieder verlieren.

## Nachtrag 29.12.2026: Die Schärfe wird im Bild gemessen

Ein Kameratest mit 766 Bildern hat gezeigt, warum die Fotos weich waren: Ein
bedrucktes Blatt hing an der Wand, die Box stand nacheinander in vier Abständen
davor (1,25 / 1,5 / 1,75 / 2 Meter), und jede Einstellung wurde einzeln
durchgefahren.

- **Die Meterzahl des Fokus stimmt nicht.** Was die Kamera „0,9 m“ nennt, ist an
  dieser Box auf zwei Meter scharf. Die Umrechnung ist für jedes Camera Module 3
  dieselbe, die Module sind es nicht. Am 26.12. hatte das Einmessen richtig
  gemessen, der Wert sah falsch aus, und eine Sperre für „unmögliche“
  Entfernungen (1,2 bis 4 m) hat danach einen schlechten Wert festgehalten. Die
  Sperre ist weg, die Meterzahl in den Einstellungen auch.
- **Geprüft wird das Bild.** Der Autofokus der Kamera meldet immer etwas, auch
  vor einer leeren Wand. Das Einmessen macht darum bei elf Stellungen der Linse
  ein Bild und sucht die Stelle, an der das Nächste in der Mitte am meisten
  Einzelheiten zeigt (`booth/hardware/focus.py`). Findet es nichts, sagt es das,
  behält den alten Wert und bittet um ein bedrucktes Blatt.
- **1/100 s statt 1/30 s.** Bei 1/30 s verwischt schon ein Kopf, der sich
  langsam dreht. Kürzer als 1/100 s geht nicht ohne Streifen: Lampen am
  Stromnetz flackern hundertmal in der Sekunde. Den Rest gleicht die Verstärkung
  aus. Vier kostet gut ein Zehntel der Einzelheiten, acht ein Fünftel.
  Geprüft am 30.12.2026 mit einer Person etwa 1,4 Meter vor der Box: Das Gesicht
  bleibt auch beim Winken scharf, die Hand verwischt um rund 22 Pixel, im Druck
  gut ein halber Millimeter. Bei 1/30 s wäre es mehr als eine Fingerbreite.
- **Die Lichtsuche verlangt weniger Leuchte.** Sie wollte 1/125 s ganz ohne
  Verstärkung, das schafft auf zwei Meter nur die volle Leuchte. Jetzt rechnet
  sie mit einer Verstärkung von vier.

Bei der Probe an der Box kamen zwei weitere Fehler heraus, beide bei der
Leuchte:

- **Jedes Foto entstand, während die Leuchte noch hochfuhr.** Die Godox braucht
  etwa eine halbe Sekunde bis zur vollen Helligkeit, an der Box waren 0,2
  Sekunden Vorlauf eingestellt. Bei zwei Testfotos kamen ein Siebtel und ein
  Fünftel des Lichts an, für das eingemessen war. Die Fotos wurden also zu
  dunkel und dazu unterschiedlich hell. Wer dagegen Belichtungszeit und
  Verstärkung von Hand hochdrehte, bezahlte es mit Verwischen und Körnung. Dazu
  passen die Werte, die zuletzt von Hand eingestellt waren: 1/30 s und
  Verstärkung 6,8 machen das Foto gut sechsmal so hell, wie es mit der vollen
  Leuchte nötig wäre. Jede Art von Leuchte sagt jetzt selbst, wie lange sie
  braucht (`rise_s`), bei der Godox sind es 0,7 Sekunden. Zwei Testfotos damit
  trafen genau den gemessenen Wert.
- **Ein Befehl an die Leuchte konnte verloren gehen.** Folgten zwei dicht
  aufeinander (runter und sofort wieder hoch), blieb der zweite bis zu zwanzig
  Sekunden liegen. Ein Einmessen in dieser Zeit maß im Dunkeln, und alle Fotos
  danach wären überstrahlt gewesen. Ist die Leuchte gar nicht verbunden, wartet
  das Einmessen jetzt kurz auf sie und sagt es, wenn es ohne sie gemessen hat.

## Für die Anleitung

Der Ablauf vor jeder Veranstaltung, in dieser Reihenfolge:

1. Box aufstellen, wo sie stehen bleibt
2. Licht einschalten, wie es am Abend sein wird
3. Jemanden mit einem bedruckten Blatt an den Platz der Gäste stellen und
   einmessen lassen
4. Ein Probebild machen und ansehen

Vier Schritte, zwei Minuten. Wer sie überspringt, merkt es am ersten
Gästefoto.
