# Reuse

Medien-Scraper, Business-Lead-Recherche und ein **vollwertiger Browser** — alles
in einer Oberfläche. Nichts öffnet sich mehr in einem externen Browser.

```
python main.py
```

## Was sich geändert hat

Die alte Tkinter-Version liegt unverändert als `legacy_tkinter_app.py` daneben.
Die neue App ist auf **PySide6 + QtWebEngine** (eingebettetes Chromium) umgebaut:

| vorher (Tkinter) | jetzt |
| --- | --- |
| `webbrowser.open()` — sprang in Chrome/Edge raus | Tab im eingebauten Browser |
| Karte als handgemalte Canvas-Grafik | echte Leaflet-Karte mit OSM-Kacheln, direkt im Inspector |
| Karten-Popout schrieb eine temporäre HTML-Datei | HTML wird direkt in der App gerendert |
| eine Datei mit 2 650 Zeilen | Scraper-Kern und UI getrennt, siehe unten |
| Emoji als Icons, feste Farb-Konstanten | SVG-Icons + Token-basiertes Theme (dunkel **und** hell) |
| Bewertung war fix 4.9 / 4.8 / 4.7 je Quelle | echte Bewertungen aus der Quellseite, sonst „—" |
| kein Proxy-Support | Proxy-Pool mit Rotation, Statusprüfung und Auth |
| — | Userscripts und Request-Blocker im Browser |
| Protokoll klebte unten im Hauptfenster | standardmässig aus, sonst eigenes Fenster |
| feste Seitenleiste | einklappbar auf eine Symbolspalte (`Strg+B`) |
| nur per `python app.py` zu starten | Setup zum Weitergeben, ohne Python beim Empfänger |
| Suchmaschinen-Fallback lieferte „Top 5 Restaurants …" und Datumsangaben als Telefonnummer | Ranglisten und Portale werden verworfen, Nummern geprüft |
| Lead-Suche einfädig, nur erste Ergebnisseite (31 statt 120 Firmen) | seitenweise und parallel — volle Trefferzahl, 4× schneller je Firma |
| dieselbe Suche lieferte wieder dieselben Firmen | bereits gefundene werden übersprungen, nur Neues erscheint |
| Einstellungen und Verlauf als modale Fenster, die die App blockierten | eigene Seiten im Seiten-Stack, jederzeit verlassbar |
| Proxys nur über einen Dialog im Browser erreichbar | eigenes Fenster (`Strg+P`) mit Steuerung *und* Einstellungen, Statusleiste auf der Leads-Seite |
| jede Suche startete von vorn | Suchverlauf in der Seitenleiste, lädt gespeicherte Ergebnisse sofort |
| vom Download stand nur „7/42" in der Statusleiste, Fehlschläge nur im Protokoll | eigenes Fenster mit einer Zeile je Datei; Gescheitertes lässt sich ab der Bruchstelle wiederholen |

## Aufbau

```
main.py                  Einstiegspunkt
core/                    Scraper-Logik, ohne jede UI-Abhängigkeit
  paths.py               wohin gelesen und geschrieben wird (Quelle vs. Setup)
  config.py              Einstellungen laden/speichern (config.json)
  mcp_server.py          MCP über HTTP — JSON-RPC, Token, Freigaben
  mcp_tools.py           Werkzeug-Katalog samt Beschreibung und Risiko
  media_scraper.py       UniversalWebScraper — Bilder, GIFs, Videos
  media_cache.py         Smart Cache — gemerkte Scans und Auflösungen
  imagemeta.py           Bild-/Videomasse aus dem Dateikopf, ohne Pillow
  lead_scraper.py        BusinessLeadScraper — local.ch, search.ch,
                         gelbeseiten.de, DuckDuckGo + Länder-Presets
  lead_history.py        Suchverlauf: gespeicherte Recherchen samt Ergebnis
  ratings.py             echte Bewertungen (schema.org + Anbieter-Markup)
  proxies.py             Proxy-Parser, Pool, Rotation, Statusprüfung
  extensions.py          Userscripts laden und Metadaten lesen
  blocklists.py          Ad-/Tracker-Filter: Listen, Engine, Cosmetic-CSS
  browser_data.py        Verlauf, Downloads, Suchmaschinen
ui/
  theme.py               Design-Tokens + QSS-Generator (dunkel/hell)
  icons.py               SVG-Icons, zur Laufzeit eingefärbt
  widgets.py             Card, Button, Badge, MetaRow, Toast, LogConsole …
  browser.py             der eingebaute Browser (Omnibox, Menü, Downloads,
                         Proxy, Userscripts, Blocker)
  tabstrip.py            Chrome-artige Tableiste über der Werkzeugleiste
  extensions_popup.py    Erweiterungs-Panel hinter dem Puzzle-Symbol
  browser_data_page.py   Seite „Browser · Verlauf" — Einstellungen,
                         Verlauf, Downloads, Daten löschen
  log_window.py          Protokoll als eigenes Fenster
  download_window.py     laufende Downloads je Datei, mit Wiederholen
  webpages.py            HTML, das die App selbst rendert (Karte, Vorschau,
                         Startseite, Lead-Report)
  imageview.py           Bild-/GIF-Betrachter mit Zoom und Pan
  videoview.py           Videoplayer über Qt Multimedia (H.264/MP4),
                         Standbild-Vorschau, eigenes Player-Fenster
  tasks.py               Hintergrund-Threads -> Qt-Signale
  media_page.py          Seite „Medien"
  leads_page.py          Seite „Leads"
  search_history.py      Suchverlauf in der Seitenleiste
  proxy_window.py        Proxy-Fenster (Steuerung + Einstellungen) und
                         die Statusleiste der Leads-Seite
  settings_page.py       Seite „Einstellungen"
  extensions_dialog.py   Erweiterungs-Verwaltung
  mcp_page.py            Reiter „MCP" — Server, Freigaben, Zugriffsprotokoll
  mcp_bridge.py          führt die Werkzeuge im jeweils richtigen Thread aus
  main_window.py         Seitenleiste, Seiten-Stack, Fensterlogik
extensions/              eigene Userscripts (*.js)
installer/               Setup bauen (PyInstaller + Inno Setup)
```

Alles, was Farbe hat, kommt aus `ui/theme.py`. Wer das Aussehen ändern will,
ändert dort die Token-Dictionaries `DARK` / `LIGHT` — sonst nichts.

## Oberfläche

**Seitenleiste einklappen** — `Strg+B` oder der Doppelpfeil in der Zeile
„ARBEITSBEREICH". Eingeklappt bleibt eine 62 px schmale Symbolspalte; die
Beschriftungen wandern in die Tooltips. Der Zustand wird gespeichert.

**Alles ist eine Seite.** Sechs Stück: Medien, Leads, Browser und MCP im
Arbeitsbereich, dazu „Browser · Verlauf" und „Einstellungen" unten in der
Seitenleiste. Auch die beiden unteren markieren sich wie die Navigation
darüber, sodass immer sichtbar bleibt, wo man ist.

Modale Fenster gibt es dafür keine mehr: Einstellungen sind kein
Zwischenschritt, sondern ein Ort, an dem man sich aufhält — und als Dialog
blockierten sie ausgerechnet das, was man beim Einstellen ansehen möchte.
Geändert wird auf einer Arbeitskopie, erst „Speichern" schreibt nach
`config.json`; „Verwerfen" holt den gespeicherten Stand zurück.

**Protokoll** — läuft immer im Hintergrund mit, ist aber **standardmässig
unsichtbar** und belegt keinen Platz im Arbeitsbereich. Einschalten über
`Einstellungen → Erscheinungsbild` oder `Strg+Shift+L`; es öffnet sich dann als
**eigenes Fenster**, nicht als Leiste im Hauptfenster. Beim Öffnen erscheinen
auch die Zeilen, die vorher schon aufgelaufen sind (bis 4 000). Schliesst man
das Fenster über das Kreuz, gilt das als „aus" und wird so gespeichert.

Der einzeilige Status (rechts oben neben dem Seitentitel) bleibt unabhängig
davon sichtbar.

Proxys und Erweiterungen stehen bewusst **nicht** in der Seitenleiste: beides
betrifft nur den Browser und sitzt deshalb in dessen Werkzeugleiste.

## Medien-Seite

### Nachladende Seiten

Mit „JavaScript-Rendering" kommt der Scanner auch an Medien, die erst nach dem
Laden erscheinen. Drei Bauarten, eine Behandlung ([core/media_scraper.py](core/media_scraper.py)):

* **Lazy Loading** — Bilder, die erst beim Sichtbarwerden geladen werden: die
  Seite wird in Schritten durchgescrollt, damit die Beobachter am Viewport
  auslösen. (Steht die Adresse in `data-src` & Co., findet sie auch der
  HTTP-Modus ohne Browser.)
* **Endlos-Scroll** — am Seitenende wird gewartet, bis neue Blöcke da sind,
  dann geht es weiter.
* **„Mehr laden"-Knöpfe** — werden an Beschriftung (`mehr laden`, `load more`,
  `show more` …) oder Klassennamen erkannt und gedrückt.

Schluss ist, wenn zwei Runden nacheinander nichts Neues bringen, nach
`Nachlade-Runden` Durchgängen oder wenn die `Zeitgrenze je Seite` erreicht ist
— beides in `Einstellungen → Leistung & Reichweite`. Bei einem Endlos-Feed
bestimmen diese Zahlen, wo Schluss ist; ohne sie liefe der Scan ewig.

**Zeitgrenzen und Abbruch.** Der Browser lädt mit Strategie `eager`: sobald das
DOM steht, wird gelesen — auf jedes Werbeskript und Zählpixel zu warten bringt
einem Adressen-Scanner nichts. Dazu eine harte Zeitgrenze je Seite (Standard
20 s); läuft sie ab, wird `window.stop()` gerufen und mit dem gearbeitet, was
schon da ist. „Abbrechen" zieht dem Browser sofort den Stecker, statt auf die
laufende Seite zu warten — auch dann, wenn gerade noch der WebDriver startet.

### Live-Anzeige

Der Schalter **Live** neben der Adresszeile füllt die Liste **während** des
Scans: Der Scraper meldet nach jeder fertigen Seite die neuen Treffer, statt
alles am Ende auf einen Schlag abzuliefern
([core/media_scraper.py](core/media_scraper.py) → `on_found`). Bei mehreren
Ebenen sieht man so die erste Seite schon, während die Unterseiten noch laufen.

Gemessen an einer Testseite mit sechs trägen Unterseiten: mit Live stehen nach
1,5 s die ersten 10 und nach 3 s bereits 20 Zeilen; ohne Live bleibt die Liste
bis zum Schluss leer und springt dann auf 30. Das Endergebnis ist in beiden
Fällen dasselbe.

Angehängt werden nur die neuen Zeilen — die Tabelle wird dabei nicht neu
aufgebaut. Einen „Einfügen"-Knopf gibt es dafür nicht mehr: `Strg+V` und das
Kontextmenü des Adressfeldes können das ohnehin.

### Herunterladen — eigenes Fenster, Wiederholen ab der Bruchstelle

Nach der Tempo-Rückfrage öffnet sich ein **eigenes, rahmenloses Fenster**
([ui/download_window.py](ui/download_window.py)) mit **einer Zeile je Datei**:
Name, Balken, geladene Menge und Tempo. Vorher stand vom ganzen Vorgang nur
„Lade herunter … 7/42" in der Statusleiste — das sagt, dass etwas passiert,
aber nicht, *was*. Welche Datei hängt und welche gescheitert ist, stand
bestenfalls im Protokoll zwischen allem anderen.

Gescheiterte Zeilen tragen den Grund in rot (`404`, „keine Mediendatei" …) und
daneben einen **Wiederholen-Knopf**. Der setzt dort an, wo es abbrach:

* **Dateien** werden in ein Teilstück unter `<Zielordner>/.teile/` geschrieben
  und erst am Ende an ihren Platz gelegt. Beim zweiten Versuch fragt der
  Scraper per `Range: bytes=…-` nach dem Rest. Antwortet der Server nicht mit
  `206`, kann er es nicht — dann wird von vorn geladen, statt eine Datei aus
  zwei Anfängen zu bauen.
* **Streams** laufen über `yt-dlp --continue`; dessen `.part` bleibt beim
  Abbruch liegen und wird fortgesetzt. (Vorher stand dort `--no-part`: ohne
  Zwischendatei gab es nichts fortzusetzen, und ein Abbruch bei Minute 40 hiess
  wieder bei null anfangen.)

Wiederholt wird **ohne Wartezeit**: die Datei wird in den laufenden Schwung
eingereiht, während die übrigen weiterladen. Nur wenn der Lauf schon
ausläuft, wartet sie auf den nächsten.

Ein Abbruch hinterlässt damit keine halbe Datei mehr zwischen den fertigen —
sie steht als Teilstück daneben. Was länger als sieben Tage dort liegt, wird
beim nächsten Download weggeräumt.

Das Fenster ist die *Sicht* auf den Download, nicht der Download selbst:
Schliessen beendet nichts, dafür gibt es „Abbrechen". Ein Doppelklick auf eine
fertige Zeile öffnet die Datei.

### Smart Cache

Der Schalter **Smart Cache** über der Trefferliste merkt sich zwei Dinge
([core/media_cache.py](core/media_cache.py), als JSON im Datenordner):

* **Was auf einer Seite gefunden wurde.** Beim nächsten Scan derselben Adresse
  steht die Liste **sofort** da, mit Altersangabe („vor 2 Stunden"). Der Scan
  läuft dahinter weiter und ersetzt sie — der Zwischenspeicher überbrückt also
  nur die Wartezeit, er ersetzt den Scan nicht.
* **Die Auflösung je Datei.** Die ändert sich unter derselben Adresse
  praktisch nie, kostet aber je Datei einen eigenen Abruf. Das ist bei ein
  paar tausend Treffern der eigentliche Gewinn: im Test mit 40 Dateien
  **40 Abrufe beim ersten Lauf, 0 beim zweiten**.

**Ausgeschaltet wird nicht mehr gelesen, aber weiter geschrieben** — man kann
also jederzeit frisch scannen, ohne den Speicher zu verlieren. Behalten werden
150 Seiten und 60 000 Auflösungen, Einträge älter als 30 Tage fallen beim Laden
weg.

**Leeren** über den Mülleimer neben dem Schalter oder in
`Einstellungen → Zwischenspeicher der Medien-Suche` (dort steht auch, wie viel
gerade drinliegt). Beim ersten Mal fragt ein Dialog nach; wer dort „Nicht mehr
nachfragen" ankreuzt, räumt künftig mit einem Klick auf. Zurückholen lässt sich
die Rückfrage in denselben Einstellungen. Ein Abbruch merkt sich nichts — wer
nicht zugestimmt hat, soll nicht ungefragt beim nächsten Mal überrumpelt werden.

### Auflösungen und Grössen-Filter

Nach dem Scan liest ein Hintergrundlauf von jeder Datei nur den **Dateikopf**
(`Range`, 64 KB) und holt daraus Breite, Höhe und die Frage, ob sich etwas
bewegt ([core/imagemeta.py](core/imagemeta.py) — ohne Pillow, reine
Kopf-Analyse für PNG, JPEG, GIF, WebP und BMP). Die Tabelle bekommt dadurch
eine Spalte **Auflösung**, ohne dass eine einzige Datei ganz geladen wird.

Videos zählen mit: bei MP4 und MOV stehen die Masse im `tkhd`-Block. Liegt der
Index (`moov`) am Dateiende statt vorn — bei Videos ohne „faststart" der
Normalfall —, holt der Scanner zusätzlich die letzten 256 KB. Erst dann gibt
er auf.

* **Animierte WebP werden zu GIFs.** Ein `.webp` mit Animations-Kennzeichen
  ist der Sache nach ein GIF; es wandert automatisch in die GIF-Kategorie,
  damit unter „Bilder" wirklich nur Standbilder stehen. Dasselbe gilt für APNG.
* **Der Filter zeigt nicht alle Auflösungen.** Bei ein paar tausend Treffern
  kommen über 900 verschiedene zusammen — eine solche Liste ist keine Auswahl
  mehr. Im Menü stehen deshalb bekannte Standardgrössen (1920×1080, 640×480,
  150×150 …), die häufigsten Vorkommen und ein Sammeleintrag **Übrige**.
* **Was fehlt, holt man sich per Rechtsklick** auf eine Zeile: „Nur Auflösung
  … zeigen" oder „… zum Filter hinzufügen". Hinzugefügte stehen mit ★ im Menü.
* **Was stört, fliegt raus:** Rechtsklick auf einen Eintrag *im Filtermenü*
  nimmt ihn aus der Liste; die Dateien wandern unter „Übrige" und kommen erst
  zurück, wenn man die Auflösung wieder hinzufügt.
* Bilder und GIFs haben **getrennte** Filter; Videos bleiben aussen vor, bei
  ihnen sagt der Dateikopf nichts über Pixel.

**Sortieren** nach Auflösung: Klick auf die Spaltenüberschrift zeigt zuerst die
grössten (Pfeil nach unten), der zweite Klick dreht um, der dritte nimmt den
Pfeil weg und stellt die Fundreihenfolge wieder her. Sortiert wird von Hand
nach Fläche — Qt würde die Spalte als Text vergleichen und 640×480 vor
1920×1080 einsortieren.

Nichts davon blockiert die Oberfläche: die Auflösungen kommen in Häppchen und
aktualisieren nur die betroffenen Zellen, und **Filtern versteckt Zeilen,
statt die Tabelle neu zu bauen**. Bei 2 500 Treffern ist das der Unterschied
zwischen 5 ms und einem sichtbaren Ruckler.

## Der eingebaute Browser

Aufbau bewusst nah an Chrome, aber in der Formensprache der App:

```
┌─ Tableiste ───────────────────────────────────────────┐  bg_sunken
│  [Favicon Titel ×] [Favicon Titel ×]  ＋               │  aktiver Tab
├─ Werkzeugleiste ──────────────────────────────────────┤  geht optisch
│  ← → ⟳ ⌂   ( 🔒 Adresse …        🛡 3 )  ⟨pins⟩ 🧩 ⤳ ⋮ │  in die Leiste über
├───────────────────────────────────────────────────────┤
│  Seiteninhalt                                          │
```

Rechts aussen, genau wie in Chrome: erst die **angehefteten Erweiterungen**,
dann das **Puzzle-Symbol** (alle Erweiterungen), das **Umweg-Symbol** (Proxys,
getönt sobald einer aktiv ist) und das **⋮-Menü**.

* **Tableiste oben**, aktiver Tab in der Farbe der Werkzeugleiste — dafür sind
  Leiste und Inhalt getrennt (`ui/tabstrip.py`), QTabWidget kann das nicht.
  Verschiebbar, mittlere Maustaste schliesst.
* **Omnibox** als eine Pille: Sicherheitssymbol (grünes Schloss bei HTTPS,
  Warnung bei HTTP), Eingabe, Blocker-Schild mit Zähler. Eingabe ohne Punkt
  wird zur Websuche über die eingestellte Suchmaschine.
* **⋮-Menü** mit Verlauf, Downloads, Erweiterungen, Proxys, Zoom, Seitensuche
  und „Browserdaten löschen".
* `target="_blank"` und `window.open()` landen über `createWindow()` in einem
  neuen **App**-Tab statt in einem externen Browser.
* Downloads landen im eingestellten Zielordner und in der Download-Liste.
* Persistentes Profil unter `~/.reuse/browser` — Logins und Cookies
  überleben einen Neustart.

Genutzt wird er an drei Stellen: als eigene Seite, als eingebettete Karte im
Lead-Inspector und für jede Vorschau (`ctx.render_html(...)`).

### Seite „Browser · Verlauf"  (Seitenleiste unten)

Drei Reiter:

* **Einstellungen** — Suchmaschine (DuckDuckGo, Google, Bing, Startpage,
  Brave), eigene Startseite, Verlauf an/aus, JavaScript, Bilder laden,
  „Do Not Track"-Header, Drittanbieter-Cookies blockieren, Cookies gar nicht
  speichern.
* **Verlauf** — durchsuchbar, Doppelklick öffnet die Seite direkt als Tab,
  Auswahl löschbar. Liegt als `~/.reuse/history.json`.
* **Downloads** — Liste mit Status und Grösse, Doppelklick öffnet die Datei.

**Browserdaten löschen** kennt Zeiträume (letzte Stunde bis gesamte Zeit) und
räumt wahlweise Verlauf, Cookies, Cache, Download-Liste und besuchte Links.

## MCP — Claude Code an die App anbinden

`Sidebar → MCP` oder `Strg+4`. Die App bringt einen MCP-Server mit, an den sich
Claude Code und andere MCP-Clients hängen können. Der Reiter zeigt einen
fertigen Befehl zum Kopieren:

```
claude mcp add --transport http reuse http://127.0.0.1:8765/mcp \
  --header "Authorization: Bearer <Token>"
```

Der Reiz liegt nicht darin, dass ein Modell Webseiten abrufen kann — das kann
es selbst. Sondern darin, **wie**: hier rendert ein echtes Chromium mit
ausgeführtem JavaScript, durch den Proxy-Pool, mit aktivem Blocker und den
Anmeldungen aus dem Browserprofil.

### Freigaben

Der Server ist **aus**, und **keine** Gruppe ist vorausgewählt. Jede Zeile
nennt, was sie tut und was dabei schiefgehen kann:

| Gruppe | Werkzeuge | Eingriff |
| --- | --- | --- |
| Seiten lesen und rendern | `render_page`, `render_html` | liest |
| Lead-Recherche | `find_leads` | liest |
| Medien finden | `scan_media` | liest |
| Dateien speichern | `download_media`, `export_leads` | **schreibt auf die Platte** |
| Browser steuern | `browser_open`, `browser_state`, `browser_click`, `browser_type`, `browser_eval` | **handelt in deinem Namen** |
| Proxys | `proxy_status`, `proxy_rotate` | liest |

Änderungen greifen sofort, auch bei laufendem Server. Ein Werkzeug aus einer
gesperrten Gruppe erscheint gar nicht erst in der Liste; ruft ein Client es
trotzdem auf, bekommt er eine Absage mit Begründung. Jeder Zugriff steht im
Protokoll des Reiters.

### Sicherheit

Gebunden ausschliesslich an `127.0.0.1`, jede Anfrage braucht das Token aus dem
Reiter, fremde `Origin`-Angaben werden abgewiesen. Aus dem Netz ist der Server
nicht erreichbar. Das Token lässt sich jederzeit neu erzeugen — verbundene
Clients müssen dann neu angemeldet werden.

### Kein Screenshot-Werkzeug

Ein `screenshot` fehlt bewusst. QtWebEngine reicht den Seiteninhalt am
Zeichenpuffer von Qt vorbei direkt an den Compositor; `grab()` liefert deshalb
ein leeres Bild. Geprüft wurde das mit unsichtbarer Ansicht, ausserhalb des
Bildschirms, mit Deckkraft 0 und mit einem sichtbaren Tab — überall einfarbig.
Ein Werkzeug, das mal ein leeres Bild zurückgibt, wäre schlechter als keines.
`render_html` liefert dafür das fertige DOM nach dem JavaScript.

## Bewertungen

Es werden **keine** Werte geschätzt. Eine Bewertung erscheint nur, wenn sie auf
der Quellseite tatsächlich steht — sonst „—". Gesucht wird in dieser
Reihenfolge:

1. Anbieter-Markup in der Trefferkarte
   (local.ch `5 (5)`, search.ch `span.tel-rating[title]`,
   gelbeseiten.de `.mod-BewertungKompakt__*`)
2. `schema.org/aggregateRating` als JSON-LD oder Microdata auf der Detailseite
3. dasselbe auf der Firmen-Webseite

Neben dem Wert werden die **Anzahl Bewertungen** und die **Quelle** mitgeführt;
beides steht im Tooltip der Bewertungsspalte und in allen Exporten. Die Tabelle
lässt sich nach der Spalte sortieren (Einträge ohne Bewertung landen hinten).

Google-Maps-Bewertungen sind bewusst nicht dabei: dafür bräuchte es die
Places-API mit Schlüssel, und Google direkt zu scrapen ist unzuverlässig.

## Lead-Recherche — Tempo und Menge

Die Suche lief früher rein nacheinander: jede Detailseite und jede Firmen-
Webseite einzeln, eine nach der anderen. Bei 120 angeforderten Leads waren das
über 60 Abrufe hintereinander — 87 % der Laufzeit war reines Warten. Die
Einstellung **Parallele Threads** galt dabei nur für den Medien-Scraper; auf die
Lead-Suche hatte sie keinerlei Wirkung.

Ausserdem holte jeder Anbieter nur die *erste* Ergebnisseite. Wer 120 Firmen
wollte, bekam rund 30 — mehr gab eine Seite nicht her.

Beides ist behoben. Gemessen an „Baugewerbe / Handwerk" in Zürich, 120 Leads:

| | vorher | nachher |
| --- | --- | --- |
| gefundene Firmen | 31 | **120** |
| Dauer | 26,0 s | **23,5 s** |
| Zeit je Firma | 0,84 s | **0,20 s** |

Der Vergleich derselben neuen Fassung mit einem Thread gegen sechzehn zeigt den
Anteil der Parallelisierung: **75,2 s → 23,5 s** bei identischem Ergebnis.

* **Seitenweise**: local.ch wird bis zu sechs Seiten tief gelesen (rund 45
  Firmen je Seite), search.ch liefert mit `pages=N` mehrere Seiten in einem
  einzigen Abruf.
* **search.ch war stillgelegt.** Der Selektor `a.tel-name` traf seit einem Umbau
  der Seite nichts mehr — der Anbieter lief bei jeder Suche mit, kostete Zeit
  und brachte null Treffer. Die heutige Struktur hat eigene Felder je Angabe
  (`tel-address`, `tel-number`, `tel-rating`), deshalb kommen Adresse, Telefon
  und Bewertung dort jetzt ohne Regex und ohne Detailseite.
* **Threads** aus den Einstellungen gelten jetzt auch hier. Der Wert begrenzt
  die gleichzeitigen Abrufe; jeder Thread bekommt eine eigene HTTP-Sitzung,
  weil `requests.Session` nicht threadsicher ist.

### Quellen

Die Quellen sind austauschbare Klassen in `core/lead_providers/` und werden
über eine Registry gefunden — es gibt keine Stelle mehr, an der Länder oder
Portale aufgezählt werden. Eine Quelle hinzufügen heisst: ein Modul anlegen,
eine Klasse mit `@registrieren` versehen, fertig. Im Reiter **Einstellungen ›
Leads** erscheint sie dann von selbst.

| Quelle | Länder | Reihe |
| --- | --- | --- |
| local.ch, search.ch | CH | 10 · 20 |
| gelbeseiten.de, dasoertliche.de, dastelefonbuch.de, 11880.com | DE | 10 – 24 |
| herold.at | AT | 10 |
| Google Places | weltweit | 40 (aus) |
| OpenStreetMap (Overpass) | weltweit | 60 |
| DuckDuckGo | weltweit | 90 |
| Mojeek | weltweit | 95 (aus) |

Gearbeitet wird von oben nach unten; sobald genug Firmen zusammen sind, hört
die Suche auf. Die späteren Quellen kosten also nichts, solange die früheren
liefern.

**Österreich hatte vorher gar kein Verzeichnis** — `scrape_leads` verzweigte
nur auf CH und DE, alles andere fiel auf die Websuche zurück. Dasselbe galt
für „International". Beides ist behoben.

herold.at gliedert nach Bundesland und kennt nicht jede Kombination aus Stadt
und Branche als eigenen Pfad: `/graz/zahnarzt/` gibt es nicht,
`/steiermark/zahnarzt/` schon. Läuft die Stadt ins Leere, weicht der Provider
einmal auf die Region aus und sagt das im Protokoll.

**OpenStreetMap** ist die einzige Quelle, die strukturiert liefert statt
geparst: Telefon, E-Mail, Webseite und Adresse stehen dort als Felder, nichts
muss aus Fliesstext geraten werden. Dafür kennt sie keine Bewertungen, und bei
vielen Einträgen fehlen die Kontaktdaten. Deshalb darf sie höchstens 60 % des
Kontingents belegen — der Überhang wird nicht verworfen, sondern
zurückgestellt und am Ende nachgereicht, falls Platz bleibt. Die Ortsauflösung
über Nominatim wird dauerhaft zwischengespeichert (90 Tage), wie es deren
Nutzungsbedingungen verlangen. Die Daten stehen unter ODbL; Report und Export
nennen die Quelle.

### Google Places

Standardmässig **aus**, und ohne hinterlegten Schlüssel tritt die Quelle gar
nicht erst an — ein Abruf ohne Schlüssel wäre ein sicherer Fehlschlag und eine
Warnzeile bei jeder Suche.

Wer sie einschaltet, sollte drei Dinge wissen:

* **Es kostet.** Ein Abruf liefert bis zu 20 Betriebe. Die Feldauswahl
  (Website, Telefon, Bewertung) fällt in die Enterprise-Stufe von Google; die
  hat ein kleineres Freikontingent als die günstigeren Stufen. Der Provider
  zählt seine Abrufe und schreibt sie ins Protokoll — stille Kosten sind
  schlechte Kosten. Sie läuft ausserdem *hinter* den nationalen
  Verzeichnissen: was local.ch schon geliefert hat, muss man nicht bezahlen.
* **Der Zugriff ist nicht anonym.** Jeder Aufruf hängt am Schlüssel und ist
  dem Cloud-Projekt zugeordnet. Anders als bei den Verzeichnissen hilft hier
  kein Proxy — nicht die IP-Adresse weist uns aus, sondern der Schlüssel.
  Deshalb wird für diese Quelle bewusst keiner benutzt.
* **Die Nutzungsbedingungen von Google erlauben das dauerhafte Speichern
  seiner Inhalte nicht.** Ausgenommen ist allein die Place ID. Suchverlauf,
  Export und Zwischenspeicher dieser App tun genau das. Wer die Quelle
  einschaltet, entscheidet sich bewusst dagegen; das Risiko ist keine Klage,
  sondern ein gesperrter Schlüssel. OpenStreetMap ist unter ODbL für genau
  diesen Zweck lizenziert und bleibt die unbedenkliche weltweite Quelle.

### Höflichkeit und Sperren

Bis zu 32 Threads gegen dasselbe Verzeichnis sind IP-Bann-Gebiet. Deshalb:

* **Mindestabstand je Host** (`core/http_takt.py`). Der Platz in der Schlange
  wird unter dem Schloss reserviert, gewartet wird ausserhalb — so stellen
  sich N Threads geordnet an, statt gemeinsam loszurennen. Verzeichnisse 0,4 s,
  Suchmaschinen 1,5 s, Overpass 3,0 s, Nominatim 1,1 s. Firmen-Webseiten
  bekommen **keinen** Takt: dort wird jeder Host genau einmal berührt.
  Einstellbar über **Tempo** im Reiter „Leads".
* **Wiederholung** mit wachsender Wartezeit und Zufallsanteil, damit die
  Threads nicht im Gleichschritt wieder anklopfen. Der Proxy wird je Versuch
  neu gezogen — ein zweiter Anlauf über denselben abgewiesenen Ausgang wäre
  sinnlos.
* **Sperr-Erkennung**: 403, 429 und Prüfseiten (auch als HTTP 200 getarnt).
  Darauf folgt kein Nachdrücken, sondern Zurückweichen — langsamer werden,
  Ausgang wechseln, notfalls die Quelle für diesen Durchgang ruhen lassen.
  Eine Schutzmassnahme wird nie umgangen; es wird kein Captcha gelöst.
* **Abbrechen** wirkt auch mitten in einer Wartezeit: gewartet wird über ein
  Ereignis, nicht mit `sleep`.

### Firmen-Webseiten auslesen

Nach dem Verzeichnis wird die Webseite der Firma selbst geöffnet. Früher war
das die Startseite und sonst nichts — im DACH-Raum steht die E-Mail aber fast
immer auf `/kontakt` oder `/impressum`.

Jetzt werden die Kandidaten aus den **Links der Startseite** gefiltert, nicht
geraten: je Gruppe (Kontakt · Impressum · Über uns) ein Link, und zwar der mit
dem kürzesten Pfad — `/kontakt` schlägt `/de/service/kontakt-formular-2`. Nur
wenn gar nichts verlinkt ist, wird ein einziger Pfad probiert. Abgebrochen
wird, sobald E-Mail und Telefon stehen; real sind das knapp zwei Abrufe je
Firma statt der erlaubten vier.

Verschleierte Adressen werden aufgelöst, soweit die Kodierung bekannt ist:
`name (at) firma [dot] ch`, HTML-Entities, `data-cfemail` (Cloudflare),
umgekehrter Text, und aus Skript-Bruchstücken zusammengesetzte Adressen — ohne
JavaScript auszuführen, die Zeichenkettenteile werden nur aneinandergelegt.

Der wichtigste Filter ist der Domainabgleich. Im Impressum steht regelmässig
„Umsetzung: agentur.ch — info@agentur.ch". Ohne die Prüfung landet die
Agenturadresse als Firmenkontakt, und man schreibt seinen Mitbewerber an.
Ebenso werden Baukasten- und Hoster-Adressen verworfen und `info@`/`kontakt@`
vor `datenschutz@`/`webmaster@` einsortiert.

Dazu kommen Social-Media-Profile (die Negativ-Vorschauen im Ausdruck sind der
Kern — ohne sie wird jeder Teilen-Knopf zum „Firmenprofil"), der
Ansprechpartner aus dem Impressum, und die Technikangaben (HTTPS, Viewport,
CMS, Copyright-Jahr, Ladezeit, Grösse) — letztere ohne einen einzigen
zusätzlichen Abruf, allein aus der Antwort, die ohnehin geholt wurde.

Die Anreicherung läuft **während** der Suche, nicht danach. Früher war sie
eine Barriere hinter allen Quellen: die Tabelle stand still, obwohl die Firmen
längst da waren.

Was gefunden wurde, merkt sich `core/lead_cache.py` je Firmendomain —
Kontaktdaten vierzehn Tage, Technikangaben sieben. Dieselbe Firma taucht über
verschiedene Suchbegriffe immer wieder auf. Gemessen an „Elektriker Wien",
12 Firmen: **15,0 s / 49 Abrufe** beim ersten Mal, **7,7 s / 19 Abrufe** beim
zweiten — bei identischem Ergebnis.

### Bewertung der Leads

Jeder Lead bekommt einen Wert von 0 bis 100 **und eine Begründung**. Eine Zahl
ohne Herleitung wäre genau die Schätzung, die dieses Programm sonst überall
vermeidet; deshalb steht im Inspector und in jedem Export, woraus sie besteht:

```
+30  keine Website gefunden
+20  nicht mobiltauglich (kein Viewport-Meta)
+15  kein HTTPS
 +5  E-Mail vorhanden
```

Zwei Profile, umschaltbar direkt über der Tabelle:

* **Webdesign-Akquise** — keine, defekte oder veraltete Website zählt hoch.
* **Kaltakquise** — vollständige Kontaktdaten zählen hoch.

Umschalten kostet **keinen einzigen Abruf**: die Signale liegen im Lead,
gewichtet wird erst beim Anzeigen. Die Gewichte je Signal lassen sich in den
Einstellungen ändern; gespeichert werden nur die Abweichungen, damit später
hinzukommende Signale ihren eingebauten Wert behalten.

Gerechnet wird die rohe Punktsumme mit hartem Deckel bei 100, ohne Normierung
— nur so bedeutet „+20" in der Begründung dieselbe 20, die in den
Einstellungen steht. Auch die Deckelung erscheint als eigene Zeile.

Drei Regeln halten das ehrlich:

* Wurde eine Website **nicht geprüft** (etwa bei einer Suche aus dem Verlauf
  von vor diesem Umbau), wird über ihre Technik gar nichts behauptet — weder
  gut noch schlecht.
* Bei Baukästen (Wix, Jimdo, Squarespace) wird „nicht mobiltauglich"
  unterdrückt: die sind ausnahmslos responsiv, ein fehlendes Meta wäre dort
  ein Messfehler.
* Über das Copyright-Jahr wird nur geurteilt, wenn eines im Quelltext steht.
  Viele Seiten setzen es per JavaScript — dann steht dort keines, und daraus
  „veraltet" zu folgern wäre eine Erfindung.

### Adressen

Die Adressspalte zeigte Bruchstücke wie „verkleidung Geschlossen
Thurgauerstrasse 40" oder „nalberatung Geschlossen Dübendorfstrasse 4". Der
alte Ausdruck liess vor der Hausnummer bis zu 40 beliebige Buchstaben zu und
schluckte, was davor stand — mitten im Wort abgeschnitten.

Jetzt wird von hinten aufgebaut: Hausnummer, PLZ und Ort bilden den Anker, und
davor zählt nur das Wort, das der Hausnummer unmittelbar vorangeht. Ein zweites
kommt nur dazu, wenn es ein Verbinder ist („Im Grund", „Rue de Lausanne").
Öffnungszeiten und Rubriken bleiben draussen.

## Suchverlauf

Jede abgeschlossene Recherche landet in der Seitenleiste unter **Letzte
Suchen** — mit Zeitpunkt, Branche, Ort und Trefferzahl:

```
LETZTE SUCHEN                    🗑
  Zahnarzt · Bern
  14:32 · 120 Firmen
  Baugewerbe / Handwerk · Zür…
  gestern 18:53 · 120 Firmen
```

Ein Klick lädt das gespeicherte Ergebnis zurück in die Tabelle — **ohne neue
Abfrage**, also sofort und ohne die Quellen erneut zu belasten. Rechtsklick
löscht einen Eintrag, das Symbol oben rechts den ganzen Verlauf.

### Nur neue Firmen

Läuft dieselbe Suche ein zweites Mal, werden alle Firmen übersprungen, die
frühere Durchgänge schon gefunden haben. In der Tabelle steht dann
ausschliesslich, was seither dazugekommen ist — die alten Treffer liegen ja im
Verlauf und sind von dort mit einem Klick wieder da.

Wichtig dabei: **übersprungene Firmen belegen kein Kontingent.** Wer 25 will,
bekommt 25 *neue*; die Suche blättert dafür von selbst weiter. Gemessen an
„Zahnarzt & Arztpraxis" in Bern:

```
Durchgang 1:  25 Firmen
Durchgang 2:  25 NEUE Firmen — 27 bereits bekannte übersprungen
              keine einzige Überschneidung mit Durchgang 1
```

Wiedererkannt wird nicht nur am Namen — sonst wären „Müller AG", „MÜLLER AG"
und „Mueller AG" drei Firmen. Es zählen ausserdem die Telefonnummer (ohne
Landesvorwahl, damit `+41 44 …` und `044 …` gleich sind), die Domain der
Webseite und die E-Mail-Adresse. Stimmt eines davon überein, ist es dieselbe
Firma.

Der Haken **Nur neue Firmen** über der Tabelle schaltet das ab, wenn man die
Liste bewusst komplett neu aufbauen will. Als „dieselbe Suche" gilt die
Kombination aus Branche, Ort und Land, unabhängig von Gross-/Kleinschreibung
und Umlauten: „zahnarzt/BERN" trifft auf „Zahnarzt/Bern" zu, auf
„Zahnarzt/Zürich" nicht.

Gespeichert wird unter `suchen/` (im Betrieb aus dem Setup:
`%LOCALAPPDATA%\Reuse\suchen`), je Suche eine JSON-Datei mit
Kopfsatz und vollständigem Ergebnis. Die letzten 60 bleiben erhalten, in der
Leiste erscheinen die neuesten zwölf. Bei eingeklappter Seitenleiste
verschwindet die Liste — auf 62 Pixeln wäre keine Branche lesbar.

## Web-Index als Auffangnetz

Reichen local.ch, search.ch und gelbeseiten.de nicht aus, sucht die App
zusätzlich über DuckDuckGo. Eine Suchmaschine liefert allerdings *Seiten*,
keine Firmen — ganz oben stehen Ranglisten und Portale. Deshalb wird gefiltert:

* **Portale und Ranglisten fliegen raus.** Tripadvisor, Falstaff,
  Restaurant Guru, Tourismusseiten, Stellenbörsen, Wikipedia und Titel wie
  „DIE 10 BESTEN …", „Top 10 …" oder „48 Einträge für …" werden verworfen.
* **Zweiter Durchgang mit anderer Formulierung.** Bleibt zu wenig übrig, folgt
  eine Suche mit `"Kontakt" -beste -besten -top`. Das holt statt der Listen die
  Firmenseiten selbst hoch — bei „Restaurant Bern" war das der Unterschied
  zwischen einem Treffer und neun.
* **Der Name kommt aus Titel *und* Domain.** Ein Titelabschnitt zählt nur, wenn
  er zur Domain passt; sonst gilt der Domainname. Aus dem SEO-Titel
  „Zahnarzt Bern – Schmerzfrei Lächeln …" auf `lachpraxis-bern.ch` wird so nicht
  der Suchbegriff, sondern „Lachpraxis Bern". Ist die Domain eine Abkürzung,
  greifen die Initialen: `zbp.ch` → „Zahnärzte Bahnhof Plaza".
* **Eine Firma je Domain**, und keine, die schon aus einem Verzeichnis kam.

### Telefonnummern

Eine Nummer muss international (`+`/`00`) oder national (führende `0`) beginnen
— oder direkt hinter einem Stichwort wie „Tel." stehen. Danach folgt eine
Plausibilitätsprüfung: 9–15 Ziffern, kein Datumsmuster.

Der frühere Ausdruck griff jede Ziffernfolge ab und schrieb deshalb Datums-
angaben wie `2026-06-09` in die Telefonspalte. Ausgewertet wird ausserdem nur
der Beschreibungstext des Treffers, nicht der ganze Block — aus URLs wie
`Restaurants-g000000-Bern.html` entstanden sonst ebenfalls „Nummern".

### Webseiten

Verzeichnisse verlinken neben der Firmenseite auch Gütesiegel, Messenger und
eigene Portale. local.ch markiert die echte Adresse als
`data-testid="contact-link"`; ohne diesen Hinweis landete der erstbeste externe
Link im Ergebnis — mal `swissmadesoftware.org`, mal ein `wa.me`-Link, mal
„Eintrag ändern". Findet sich keine Firmenseite, bleibt die Spalte leer.

## Proxys

Proxys werden **ausschliesslich** in einem kleinen eigenen Fenster bedient.
Drei Wege dorthin, alle zum selben Fenster: `Strg+P`, das Umweg-Symbol rechts
unten auf der Leads-Seite, oder dasselbe Symbol in der Browserleiste. Es liegt
über dem Hauptfenster, damit man **während** einer laufenden Suche umstellen
kann, ohne die Seite zu verlassen.

Zwei Ansichten wechseln sich darin ab:

* **Steuerung** — grosser Schalter für an/aus, ein Klappfeld für die
  Rotationsart (inklusive „Aus", damit man auch darüber abschalten kann), die
  Zustandszahlen, „Alle prüfen" und ein Knopf, der den Browser auf den
  nächsten Proxy umstellt.
* **Einstellungen** (Zahnrad oben rechts) — Proxys einfügen und entfernen,
  Liste mit Zustand, Antwortzeit und Ausgangs-IP je Eintrag, drei Schalter für
  den Einsatz (Suche, Browser, defekte überspringen) und die Prüf-Adresse.

Zwei ältere Bedienwege sind dafür entfallen: der Proxy-Dialog und das
Klappmenü hinter dem Umweg-Symbol im Browser. Beide zeigten denselben Zustand
ein zweites Mal — mit der Gefahr, dass die Fassungen auseinanderlaufen.

Auf der Leads-Seite zeigt eine Statusleiste jederzeit, worüber gesucht wird:
`4 Proxys · rotierend · 3 geprüft`, oder eben `Proxys aus — direkte
Verbindung`. Sind Proxys hinterlegt, aber nicht für die Suche freigegeben,
sagt sie auch das.

Der Schalter behauptet nichts Falsches: ohne hinterlegten Proxy bleibt er auf
„Aus" und nennt den Grund, statt „An" zu zeigen, während in Wahrheit direkt
verbunden wird. Beim Ausschalten merkt sich die App die zuletzt benutzte
Rotationsart und stellt sie beim nächsten Einschalten wieder her.

Eingefügt wird zeilenweise, gemischte Formate sind erlaubt:

```
198.51.100.20:6754:benutzer:geheim      host:port:user:pass
198.51.100.20:6754                      host:port
benutzer:geheim@198.51.100.20:6754      user:pass@host:port
198.51.100.20:6754@benutzer:geheim      host:port@user:pass
benutzer:geheim:198.51.100.20:6754      user:pass:host:port
socks5://198.51.100.20:1080             mit Schema (http/https/socks4/socks5)
```

Statt Doppelpunkt gehen auch Semikolon oder Leerzeichen; Passwörter dürfen
selbst Doppelpunkte enthalten. Nicht erkannte Zeilen bleiben im Eingabefeld
stehen, statt still verworfen zu werden.

**Rotation:** `Aus`, `Fest` (immer der erste funktionierende), `Rotierend`
(reihum) oder `Zufällig`. Die Wahl passiert pro Anfrage — der Medien-Scanner
verteilt seine Seitenaufrufe also über den Pool.

**Status:** „Alle prüfen" testet parallel gegen `api.ipify.org` und zeigt
Erreichbarkeit, Latenz und Exit-IP. Proxys, die dreimal hintereinander
scheitern, gelten als defekt und werden übersprungen (abschaltbar).

**Browser:** optional zuschaltbar. QtWebEngine kennt nur *einen*
anwendungsweiten Proxy — Rotation greift dort deshalb erst bei der nächsten
Navigation. Das Umweg-Symbol in der Browserleiste öffnet ein Menü mit dem
aktiven Proxy, „Nächsten Proxy verwenden" und der Verwaltung; ist ein Proxy
aktiv, ist das Symbol getönt. Authentifizierung läuft über
`proxyAuthenticationRequired`.

## Erweiterungen

**Puzzle-Symbol in der Browserleiste** (oder `Strg+E`) öffnet das Panel — nach
Chrome-Vorbild:

```
┌──────────────────────────────────┐
│ Erweiterungen               ⚙︎   │
├──────────────────────────────────┤
│ 🛡 Werbe- & Trackerblocker  📌 ●─ │
│    5 Anfragen hier · 164 Regeln  │
│ USERSCRIPTS                      │
│ ‹› Lesemodus-Hinweis        📌 ●─ │
│    v1.0 · *                      │
├──────────────────────────────────┤
│ ⚙︎  Erweiterungen verwalten       │
└──────────────────────────────────┘
```

Jede Zeile hat einen **Schalter** (sofort wirksam, wird gespeichert) und eine
**Pinnadel**. Angeheftete Einträge bekommen ein eigenes Symbol links neben dem
Puzzle; ein Klick darauf öffnet ihr Menü — beim Blocker die Aufschlüsselung
nach Kategorie, bei einem Userscript Beschreibung, Ein/Aus und „Von der Leiste
lösen". Standardmässig ist nichts angeheftet, genau wie in Chrome.

Der ausführliche Dialog (Ordner öffnen, Blocker-Kategorien, eigene Regeln,
Ausnahmen) liegt hinter „Erweiterungen verwalten".

**Klarstellung vorweg:** QtWebEngine enthält Chromiums Extension-Subsystem
nicht. `.crx`-Dateien aus dem Chrome Web Store lassen sich damit **nicht**
laden — das ist eine Grenze der Engine, keine Bequemlichkeit. Umgesetzt ist
stattdessen das, was dieselben Anwendungsfälle abdeckt:

* **Userscripts** im Greasemonkey-Format. `.js`-Dateien in `extensions/`,
  Metadaten über den üblichen Kopf:

  ```js
  // ==UserScript==
  // @name         Mein Skript
  // @description  Was es tut
  // @version      1.0
  // @match        *://*.example.com/*
  // @exclude      *://example.com/admin/*
  // @run-at       document-end          // oder document-start / document-idle
  // ==/UserScript==
  ```

  Ohne `@match` läuft ein Skript überall. Einzelne Skripte lassen sich im
  Dialog an- und abschalten.

Der `@match`-Abgleich passiert bewusst in der App und nicht über Qt: Qt legt
Chrome-Match-Patterns zugrunde, unter denen ein einfaches `*` ungültig wäre.

### Ad- & Tracker-Blocker

`core/blocklists.py`. Mitgeliefert werden vier Kategorien, die sich einzeln
zuschalten lassen:

| Kategorie | Domains | Beispiele |
| --- | --- | --- |
| Werbung | 82 | doubleclick.net, googlesyndication.com, criteo.com, taboola.com |
| Tracker & Analyse | 71 | google-analytics.com, hotjar.com, clarity.ms, appsflyer.com |
| Social-Widgets | 18 | connect.facebook.net, analytics.tiktok.com, addthis.com |
| Krypto-Mining | 11 | coinhive.com, cryptoloot.pro, authedmine.com |

Der Abgleich läuft über den Host **und alle übergeordneten Domains**, damit
`a.b.doubleclick.net` genauso greift wie `doubleclick.net`.

* **Nur Drittanbieter** (Standard): Anfragen an die eigene Domain der Seite
  bleiben unangetastet. Das ist der Grund, warum Seiten nicht zerbrechen.
* **Cosmetic-Filter** blendet zurückbleibende leere Werbeflächen per CSS aus.
* **Eigene Regeln**: eine Domain pro Zeile, Unterdomains inklusive.
* **Ausnahmen** pro Seite — entweder im Dialog oder direkt über das Schild in
  der Omnibox („Auf dieser Seite pausieren").

Das Schild zeigt live, wie viele Anfragen auf der aktuellen Seite geblockt
wurden; ein Klick öffnet die Aufschlüsselung nach Kategorie.

### Tastenkürzel

| | |
| --- | --- |
| `Strg+1/2/3/4` | Medien / Leads / Browser / MCP |
| `Strg+,` | Einstellungen |
| `Strg+B` | Seitenleiste ein-/ausklappen |
| `Strg+P` | Proxy-Steuerfenster |
| `Strg+E` | Erweiterungs-Panel |
| `Strg+Shift+L` | Protokollfenster ein-/ausblenden |
| `Strg+T` / `Strg+W` | Tab öffnen / schliessen |
| `Strg+L` | Adressleiste |
| `Strg+H` / `Strg+J` | Verlauf / Downloads |
| `Strg+F` | Auf Seite suchen |
| `Strg+Shift+Entf` | Browserdaten löschen |
| `Alt+←` / `Alt+→` / `F5` | zurück / vorwärts / neu laden |
| `Strg + +/−/0` | Zoom |

## Installation

```
pip install -r requirements.txt
python main.py
```

Selenium ist optional — nur für die Checkbox „JavaScript-Rendering" auf der
Medien-Seite, die einen lokalen Chrome-WebDriver braucht. Ohne Selenium fällt
der Scraper automatisch auf normale HTTP-Requests zurück.

## Weitergeben — Setup bauen

Für alle, die kein Python installieren wollen, gibt es ein Setup:

```powershell
winget install JRSoftware.InnoSetup     # einmalig
.\installer\build.ps1
```

Heraus kommt `installer\Output\Reuse-Setup-1.0.0.exe` — eine einzige
Datei mit Python, Qt und Chromium darin. Der Empfänger doppelklickt, braucht
keine Administratorrechte und muss nichts vorinstallieren. Einzelheiten,
Schalter und Fehlersuche stehen in [installer/README.md](installer/README.md).

**Wohin geschrieben wird** hängt davon ab, wie das Programm läuft
([core/paths.py](core/paths.py)):

| | aus dem Quellordner | installiert |
| --- | --- | --- |
| `config.json`, `extensions/` | neben dem Projekt | `%LOCALAPPDATA%\Reuse\` |
| Verlauf, Downloads, Browserprofil | `%USERPROFILE%\.reuse\` | dito |

Aus dem Quellordner ändert sich damit nichts; nötig ist die Unterscheidung,
weil in den Programmordner niemand schreiben darf.

## Bekannte Grenzen

* **Video-Codecs**: PySide6 liefert Chromium ohne proprietäre Codecs — ein
  `<video>` mit H.264/MP4 bleibt im eingebauten Browser schwarz. Videos laufen
  deshalb nicht über Chromium, sondern über **Qt Multimedia**
  ([ui/videoview.py](ui/videoview.py)): eigenes FFmpeg-Backend, das H.264,
  H.265, AAC und MP3 kann.
  * Auf der Medien-Seite spielt die Vorschau direkt; „Im Player öffnen" macht
    ein eigenes Fenster auf statt eines Browser-Tabs — und **übernimmt** dabei
    die laufende Wiedergabe: die Vorschau hält an, das Fenster macht an
    derselben Stelle weiter und benutzt eine bereits geholte Datei mit.
  * Nicht jede Fundstelle ist eine abspielbare Datei. Hinter einem Treffer aus
    einer JSON-Antwort steckt oft eine Seite oder ein Stream, mit dem der
    Player nichts anfangen kann — dafür gibt es „Adresse im Browser öffnen",
    als Knopf in der Vorschau und im Rechtsklick-Menü der Liste.
  * **Vollbild** über den Knopf, Doppelklick oder `F`; `Esc` oder ein weiterer
    Doppelklick beendet es. Dahinter steckt ein eigenes Vollbildfenster mit
    **eigener Bildfläche**, auf die der Player seine Ausgabe umschaltet — auf
    dem Bildschirm, auf dem die App gerade steht. Zwei naheliegendere Wege
    funktionieren nicht: `QVideoWidget.setFullScreen` verwandelt die Fläche
    selbst in ein Fenster (je nach Grafiktreiber ein Kästchen in der Ecke, aus
    dem man kaum zurückfindet), und die eingebettete Fläche ins neue Fenster
    umzuhängen liefert ein schwarzes Bild — die Einzelbilder kommen dort zwar
    an, die Zeichenfläche hängt aber noch am alten Fenster.
  * Im Browser hängt ein **„Video im Player öffnen"** am Rechtsklick — auf
    einem `<video>`, auf einem Link zu einer Videodatei und auf einer direkt
    geöffneten Videoadresse. Die Seite, auf der man steht, geht als `Referer`
    mit; ohne den geben viele Server nichts heraus.
  * Wehrt sich ein Server gegen das direkte Streamen (Hotlink-Schutz), holt
    der Player die ersten paar MB per `requests` und zieht daraus ein
    **Standbild** aus Sekunde 3 — man sieht also, worum es geht, bevor man
    lädt. Ein Klick aufs Bild holt die ganze Datei und spielt sie lokal.
* **Karte**: die Adresse wird über Nominatim (OpenStreetMap) geokodiert. Ohne
  Treffer bleibt die Karte frei beweglich und zeigt einen Hinweis. Karte und
  Kacheln brauchen eine Internetverbindung.
* **„Ordner öffnen"** auf der Medien-Seite ruft bewusst den Explorer auf — das
  ist ein Dateimanager, kein Browser.
* **Chrome-Erweiterungen (.crx)** gehen nicht, siehe oben. Userscripts decken
  den Grossteil der Fälle ab.
* **SOCKS-Proxys** brauchen `PySocks` (steht in `requirements.txt`). Fehlt es,
  sagt die Statusspalte das direkt.
* **Bewertungsabdeckung** hängt an der Quelle. local.ch liefert viel,
  gelbeseiten.de weniger, reine Suchmaschinen-Treffer meist gar nichts — dort
  bleibt die Spalte leer.
* **Der Web-Index liefert weniger, dafür Echtes.** Er verwirft Ranglisten und
  Portale (siehe unten) — bei manchen Suchbegriffen bleiben dadurch nur ein
  paar Treffer übrig. Das Protokoll zeigt jeweils, wie viele Seiten übersprungen
  wurden. Mit aktiven Proxys greift das Rate-Limit der Verzeichnisse seltener,
  dann wird der Fallback ohnehin kaum gebraucht.
