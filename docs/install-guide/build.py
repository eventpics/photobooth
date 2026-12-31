"""Builds the A4 guide for the finished memory card as PDF, using headless Chrome.

    python3 docs/install-guide/build.py [folder with pictures]

Two pages: writing the card on a computer, and the first start of the booth.
The button names on the first page are those of the Raspberry Pi Imager 2.0.11
in German, the ones on the second page are quoted from booth/ui/welcome.py.

The pictures of the booth are drawn by the test that looks at every screen, so
a guide that is built again shows the screens as they are now. A folder that
test has filled already (--pictures) can be passed on.
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FONTS = ROOT / "booth" / "assets" / "fonts"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

CSS = """
@page{size:A4;margin:0}*{box-sizing:border-box;margin:0;padding:0}
body{font:400 11.7pt/1.36 Inter;color:#1b1813;-webkit-print-color-adjust:exact}
.p{width:210mm;height:297mm;padding:11mm 13mm 9mm;display:flex;flex-direction:column;gap:4.8mm;
 page-break-after:always;overflow:hidden}.p:last-child{page-break-after:auto}
header{display:flex;justify-content:space-between;align-items:baseline;border-bottom:1.2mm solid #1b1813;padding-bottom:2mm}
h1{font-size:23pt;line-height:1.1;font-weight:700}header span{font-size:10.5pt;font-weight:600}
h2{font-size:15.5pt;font-weight:700;margin-bottom:2mm}
section{position:relative}.v{padding-right:29mm}
.qr{position:absolute;right:0;top:0;width:24mm;height:24mm;border:.35mm dashed #8b857a;border-radius:2mm;
 display:flex;align-items:center;justify-content:center;text-align:center;font-size:8pt;line-height:1.25;color:#6b655b}
ol{list-style:none;counter-reset:n}ol li{counter-increment:n;position:relative;padding-left:8.5mm;margin-bottom:1.6mm}
ol li:before{content:counter(n);position:absolute;left:0;top:.1mm;width:5.8mm;height:5.8mm;border-radius:50%;
 background:#1b1813;color:#fff;font-weight:700;font-size:9pt;display:flex;align-items:center;justify-content:center}
b{font-weight:700}.box{background:#f6efdf;border-radius:2.5mm;padding:3mm 4mm}
.warn{background:#fff;border:.7mm solid #b3382f;border-radius:2.5mm;padding:2.6mm 4mm}
.two{display:grid;grid-template-columns:1fr 1fr;gap:6mm}
.side{display:grid;grid-template-columns:1fr 62mm;gap:6mm;align-items:center}
.wide{grid-template-columns:1fr 78mm}
table{width:100%;border-collapse:collapse}td{padding:1.5mm 0;border-top:.25mm solid #cfc8b9;vertical-align:top}
td:first-child{width:50mm;font-weight:700;padding-right:4mm}
ul{list-style:none}ul li{padding-left:4.5mm;position:relative}ul li:before{content:"";position:absolute;left:0;top:2.3mm;
 width:1.6mm;height:1.6mm;border-radius:50%;background:#1b1813}
figure img{width:100%;display:block;border:.35mm solid #cfc8b9;border-radius:2mm}
"""

#: Says so in the page itself when something does not fit on it.
FITS = """<script>onload=()=>document.querySelectorAll('.p').forEach((p,i)=>{
 if(p.scrollHeight>p.clientHeight+1)p.dataset.over=`page ${i+1} by ${p.scrollHeight-p.clientHeight}px`})</script>"""

#: The board from below, in millimetres: 85 x 56, the slot in the middle of the
#: short side that has no sockets.
BOARD = """<svg viewBox="-17 -5 109 70" width="62mm" fill="none" stroke="#1b1813" stroke-width=".7"
 stroke-linejoin="round" stroke-linecap="round" font-family="Inter" font-size="4.6">
<rect x="0" y="0" width="85" height="56" rx="3"/>
<g fill="#fff"><rect x="84" y="2.5" width="4.5" height="15" rx=".6"/><rect x="84" y="20.5" width="4.5" height="15" rx=".6"/>
<rect x="84" y="38" width="4.5" height="15" rx=".6"/></g>
<g stroke="#8b857a"><circle cx="3.5" cy="3.5" r="1.4"/><circle cx="61.5" cy="3.5" r="1.4"/><circle cx="3.5" cy="52.5" r="1.4"/>
<circle cx="61.5" cy="52.5" r="1.4"/></g>
<rect x="1.2" y="21" width="13" height="14" rx=".8" fill="#e5dfd1"/>
<path d="M-12 22.6h17v10.8h-17z" fill="#c97716" stroke="#1b1813"/>
<path d="M-14 16.5h10m-3.4-3.2 3.4 3.2-3.4 3.2" stroke="#c97716" stroke-width="1.4"/>
<text x="19" y="26.8" fill="#1b1813" stroke="none" font-weight="700">Die Schrift der Karte</text>
<text x="19" y="32.6" fill="#1b1813" stroke="none" font-weight="700">zeigt zu dir</text>
<text x="42.5" y="63" fill="#6b655b" stroke="none" text-anchor="middle">Raspberry Pi von unten</text></svg>"""

CARD = """<div class="p"><header><h1>In drei Schritten zur Fotobox</h1><span>EventPics Fotobox</span></header>
<section class="box"><h2>Das brauchst du</h2><div class="two"><ul>
<li>Raspberry Pi 4 oder 5 mit seinem Netzteil</li>
<li>microSD-Karte, am besten <b>64 GB</b> mit dem Zeichen <b>A2</b></li>
<li>Computer mit einem Kartenleser</li></ul><ul>
<li>Das Passwort von deinem WLAN</li>
<li>Dein Handy mit der EventPics-App</li>
<li>Ein Blatt Papier mit Text darauf</li></ul></div></section>
<section class="v"><div class="qr">QR-Code<br>zum Herunter-<br>laden</div><h2>Schritt 1: Karte beschreiben, am Computer</h2><ol>
<li>Lade den <b>Raspberry Pi Imager</b> von raspberrypi.com/software herunter und installiere ihn.</li>
<li>Lade die <b>Fotobox-Software</b> herunter. Lass die Datei, wie sie ist, <b>nicht entpacken</b>.</li>
<li>Steck die Karte in den Computer und öffne den Imager.</li>
<li><b>Modell:</b> Wähl deinen Raspberry Pi aus, dann <b>Weiter</b>.</li>
<li><b>Betriebssystem:</b> Geh ganz nach unten zu <b>Eigenes Image</b> und wähl die Datei der Fotobox aus, dann <b>Weiter</b>.</li>
<li><b>Speicher:</b> Wähl deine Karte aus, dann <b>Weiter</b>. An der Größe erkennst du, ob es die richtige ist.</li>
<li>Klick auf <b>Schreiben</b> und danach auf <b>Ich verstehe. Lösche und schreibe</b>. Fragt der Computer nach
Erlaubnis oder deinem Passwort, stimm zu.</li>
<li>Wart, bis <b>Schreibvorgang beendet!</b> dasteht, und nimm die Karte heraus.</li></ol></section>
<section class="warn"><b>Alles, was auf der Karte war, wird dabei gelöscht.</b> Meldet der Computer danach, dass er die Karte nicht
lesen kann oder formatieren will: <b>abbrechen</b>. Das ist normal, die Karte ist richtig so.</section>
<section class="side"><div><h2>Schritt 2: Karte einstecken</h2><ol>
<li>Der Raspberry Pi hat dabei <b>keinen Strom</b>.</li>
<li>Schieb die Karte ganz in den Schlitz an seiner Unterseite, mit der Schrift zu dir.</li>
<li>Bildschirm und Kamera sind angeschlossen? Dann schalte den Strom ein. <b>Die Fotobox startet von selbst</b>, beim
ersten Mal dauert es länger.</li></ol></div>%(board)s</section>
<section class="side"><div><h2>So begrüßt sie dich</h2>Steht das auf dem Bildschirm, hat alles geklappt. Oben kannst du die
Sprache umstellen. Weiter geht es mit <b>Schritt&nbsp;3</b> auf der Rückseite.</div><figure><img src="%(first)s"></figure></section></div>"""

BOOTH = """<div class="p"><header><h1>Schritt 3: Am Bildschirm einrichten</h1><span>EventPics Fotobox</span></header>
<section class="v"><div class="qr">QR-Code<br>zum Video</div><h2>Tippe auf „Los geht’s“, dann kommen fünf Schritte</h2><ol>
<li><b>WLAN:</b> Tippe auf dein Netz und gib das Passwort ein. Mit <b>Mit QR-Code</b> hältst du den Code vom Handy oder Router
vor die Kamera.</li>
<li><b>PIN:</b> Denk dir vier Ziffern aus. Nur damit kommst du später in die Einstellungen.</li>
<li><b>EventPics:</b> Tippe in den Einstellungen der App auf <b>API-Schlüssel-Verwaltung</b>. Halte den QR-Code, der dort
steht, vor die Kamera der Fotobox und wähl deine Feier aus.</li>
<li><b>Leuchte:</b> Wähl aus, welche Leuchte dranhängt. Bei einer Godox zeigt dir der Bildschirm, wie sie sich verbindet.</li>
<li><b>Einmessen:</b> Stell dich mit dem Blatt Papier dorthin, wo später die Gäste stehen, und bleib stehen, bis die
Fotobox fertig ist.</li></ol>
Bis auf die PIN kannst du alles überspringen und später in den Einstellungen nachholen.</section>
<section class="side wide"><div><h2>Geschafft</h2><ol>
<li>Steck den Drucker und den USB-Stick an und schalte den Drucker ein. Die Fotobox erkennt beide selbst. Alle Fotos
kommen <b>nur auf den Stick</b>, ohne ihn macht sie keine.</li>
<li>Die Liste zeigt dir, ob noch etwas fehlt.</li>
<li>Tippe auf <b>Fotobox starten</b>, dann auf <b>START</b>, und mach ein Probefoto.</li></ol></div>
<figure><img src="%(last)s"></figure></section>
<section><h2>Wenn etwas nicht klappt</h2><table>
<tr><td>Der Bildschirm bleibt schwarz</td><td>Prüf, ob der Bildschirm Strom hat und sein Kabel fest sitzt. Hilft das nicht, beschreib die Karte noch einmal.</td></tr>
<tr><td>Keine Kamera gefunden</td><td>Ausschalten, Strom trennen und prüfen, ob das Kabel der Kamera an beiden Enden gerade und fest sitzt.</td></tr>
<tr><td>PIN vergessen</td><td>Ausschalten, Strom trennen, die Karte in den Computer stecken und auf dem Laufwerk <b>bootfs</b> einen leeren Ordner
<b>new-pin</b> anlegen. Karte zurück in die Fotobox: Sie fragt nach einer neuen PIN, alles andere bleibt.</td></tr></table></section>
<section class="warn"><b>Ausschalten: nie einfach den Stecker ziehen.</b> Zahnrad, PIN, <b>Box herunterfahren</b>. Beim Einrichten geht es
unten links mit <b>Ausschalten</b>. Den Strom erst trennen, wenn der Bildschirm dunkel ist.</section></div>"""


def main() -> None:
    faces = "".join(f"@font-face{{font-family:Inter;font-weight:{w};src:url('{(FONTS / f'Inter_18pt-{n}.ttf').as_uri()}')}}"
                    for w, n in ((400, "Regular"), (600, "SemiBold"), (700, "Bold")))
    with tempfile.TemporaryDirectory() as tmp:
        if len(sys.argv) > 1:
            pictures = Path(sys.argv[1]).resolve()
        else:
            pictures = Path(tmp) / "pictures"
            pictures.mkdir()
            subprocess.run([ROOT / ".venv/bin/python", ROOT / "tests/test_text_fits.py", "--pictures", pictures],
                           check=True, capture_output=True, timeout=300)

        def picture(name: str) -> str:
            """They are numbered in the order in which they were drawn."""
            found = [path for path in pictures.glob("*.png") if path.stem.split("-", 1)[1] == name]
            assert len(found) == 1, (name, found)
            return found[0].as_uri()

        html = (f"<!DOCTYPE html><html lang='de'><meta charset='utf-8'><title>EventPics Fotobox: Installation</title>"
                f"<style>{faces}{CSS}</style>" + FITS + CARD % {"board": BOARD, "first": picture("willkommen")}
                + BOOTH % {"last": picture("willkommen-fertig-1")})
        page = Path(tmp) / "page.html"
        page.write_text(html, encoding="utf-8")
        chrome = [CHROME, "--headless", "--disable-gpu", f"--user-data-dir={tmp}/profile", "--allow-file-access-from-files"]
        dom = subprocess.run([*chrome, "--dump-dom", page.as_uri()], check=True, capture_output=True, text=True,
                             timeout=90).stdout
        too_much = re.findall(r'data-over="([^"]+)"', dom)
        assert dom.count('class="p"') == 2 and not too_much, f"cut off: {too_much}"
        subprocess.run([*chrome, "--no-pdf-header-footer", f"--print-to-pdf={HERE / 'install-guide.pdf'}", page.as_uri()],
                       check=True, capture_output=True, timeout=90)


if __name__ == "__main__":
    main()
