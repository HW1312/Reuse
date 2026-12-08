# Setup bauen

Ziel: **eine einzelne .exe**, die ein Kollege doppelklickt — ohne vorher Python,
Qt oder sonst irgendetwas zu installieren. Python, Qt und Chromium stecken im
Paket.

## Einmalig vorbereiten

```powershell
winget install JRSoftware.InnoSetup
```

Inno Setup 6.3 oder neuer. Python (3.11–3.14) muss auf dem **Bau**-Rechner da
sein — auf dem Zielrechner nicht.

## Bauen

```powershell
.\installer\build.ps1
```

Das Skript macht der Reihe nach:

1. Python prüfen
2. `requirements.txt` und `requirements-build.txt` installieren
3. `app.ico` aus dem Marken-Symbol der App erzeugen
4. mit PyInstaller nach `dist\Reuse\` packen
5. prüfen, dass `QtWebEngineProcess.exe` dabei ist — ohne den startet der
   eingebaute Browser nicht
6. mit Inno Setup `installer\Output\Reuse-Setup-1.0.0.exe` schnüren

Rechne mit einigen Minuten und rund 1 GB Platz während des Bauens.

| Schalter | Wirkung |
| --- | --- |
| `-SkipSetup` | nur den Programmordner bauen, kein Setup |
| `-Clean` | `build\`, `dist\` und `installer\Output\` vorher leeren |

## Was herauskommt

```
dist\Reuse\                       zum Selbertesten (Reuse.exe starten)
installer\Output\...-Setup-....exe   das, was du verschickst
```

### Der Assistent

```
1  Willkommen
2  Installationsart      nur für mich  /  für alle Benutzer
3  Lizenzvereinbarung    annehmen oder ablehnen ("Weiter" bleibt sonst grau)
4  Ziel-Ordner           Vorschlag + "Durchsuchen ..."
5  Zusätzliche Aufgaben  Desktop-Symbol
6  Bereit zur Installation   Zusammenfassung
7  Installiere ...       Fortschrittsbalken mit Dateinamen
8  Fertigstellen         mit "Reuse starten"
```

Der Vorschlag für den Ziel-Ordner richtet sich nach Schritt 2:

| Installationsart | Ordner |
| --- | --- |
| nur für mich (Standard) | `%LOCALAPPDATA%\Programs\Reuse` |
| für alle Benutzer | `C:\Program Files\Reuse` |

„Nur für mich" braucht **keine** Administratorrechte und zeigt keine
Windows-Abfrage. „Für alle Benutzer" geht ohne erhöhte Rechte nicht — Windows
muss das vor dem Öffnen des Fensters wissen, nachträglich lässt es sich nicht
ändern. Das Setup startet sich in dem Fall selbst neu und fragt dabei die
Benutzerkontensteuerung. Wird die verweigert, erscheint ein Hinweis und man
kann auf „nur für mich" zurückgehen; abgebrochen wird nichts.

Installiert werden Startmenü-Eintrag, auf Wunsch ein Symbol auf dem
Schreibtisch und ein Eintrag unter „Apps & Features" zum Deinstallieren.

**Zur Grösse:** der entpackte Ordner liegt bei rund 585 MB, das komprimierte
Setup bei etwa 200–250 MB. Das ist Chromium — daran lässt sich wenig drehen.
Für den Versand heisst das: nicht per E-Mail, sondern über einen Datei-Dienst
oder eine Freigabe.

**Was das Setup nicht mitbringt:** Chrome. Die Checkbox „JavaScript-Rendering
(Selenium)" auf der Medien-Seite steuert einen echten Chrome fern; ohne
installierten Chrome fällt der Scraper still auf normale HTTP-Abfragen zurück.
Alles andere — auch der eingebaute Browser — läuft ohne Zutun.

## Wohin das Programm schreibt

Im Quellbetrieb (`python main.py`) bleibt alles wie gehabt neben dem Projekt.
Installiert geht das nicht — in den Programmordner darf man nicht schreiben.
Deshalb (siehe [core/paths.py](../core/paths.py)):

| | Quellbetrieb | installiert |
| --- | --- | --- |
| `config.json` | neben dem Projekt | `%LOCALAPPDATA%\Reuse\` |
| `extensions\` | neben dem Projekt | `%LOCALAPPDATA%\Reuse\extensions\` |
| Verlauf, Downloads, Chromium-Profil | `%USERPROFILE%\.reuse\` | dito |

Eine Deinstallation lässt Einstellungen und Browserprofil absichtlich stehen,
damit ein Update keine Logins wegwirft. Wer wirklich alles loswerden will,
löscht die beiden Ordner oben von Hand.

## Version erhöhen

`AppVersion` in [setup.iss](setup.iss) ändern — der Dateiname des Setups zieht
automatisch nach. Die `AppId` **nicht** ändern: daran erkennt Windows ein
Update der bestehenden Installation.

## Wenn etwas klemmt

**„QtWebEngineProcess.exe fehlt im Build"** — der PySide6-Hook von PyInstaller
hat nicht gegriffen. Meist hilft ein neueres PyInstaller
(`pip install -U pyinstaller`) und ein Lauf mit `-Clean`.

**Beim Kollegen startet nichts** — dafür gibt es ein Netz: schlägt der Start
fehl, zeigt das Programm eine Meldung und schreibt die Spur nach
`%LOCALAPPDATA%\Reuse\startfehler.log`. Diese Datei erklärt fast
immer schon alles. Reicht das nicht, in [reuse.spec](reuse.spec)
einmal `console=True` setzen, neu bauen und die .exe aus einer
Eingabeaufforderung starten.

**„Windows hat Ihren PC geschützt"** — das Setup ist nicht signiert, deshalb
zeigt SmartScreen beim ersten Start diesen blauen Bildschirm. Weg damit über
„Weitere Informationen" → „Trotzdem ausführen". Das verschwindet erst mit
einem gekauften Code-Signing-Zertifikat; sag dem Kollegen also vorher Bescheid,
sonst hält er es für Schadsoftware.

**Virenscanner meckert** — PyInstaller-Pakete werden regelmässig
falsch-positiv gemeldet, weil ein selbstentpackender Lader wie ein Packer
aussieht. Dagegen hilft ebenfalls nur eine Code-Signatur.

**Video spielt nicht** — auf der Medien-Seite sollte es das: dort läuft der
Player über Qt Multimedia, das H.264/MP4 beherrscht. Bleibt die Fläche leer,
fehlen im Paket die Multimedia-Anteile — dann prüfen, ob `reuse.spec`
`PySide6.QtMultimedia` und `PySide6.QtMultimediaWidgets` unter
`hiddenimports` führt (und **nicht** unter `excludes`). Videos auf fremden
Webseiten rendert weiterhin Chromium ohne H.264 — dafür gibt es im Browser den
Rechtsklick „Video im Player öffnen", der die Adresse an denselben Qt-Player
weiterreicht.
