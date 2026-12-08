"""Verwaiste Renderbrowser finden und beenden.

Die Renderbrowser sind headless-Chrome-Prozesse, die Selenium startet. Sie
zuverlässig wieder loszuwerden ist schwerer, als es aussieht:

* `driver.quit()` bittet den Chromedriver höflich. Ist die Verbindung schon
  hin, schluckt Selenium den Fehler — und Chrome bleibt stehen.
* Den Chromedriver samt Baum abzuschiessen (`taskkill /T`) hilft nicht immer.
  `--headless=new` startet den eigentlichen Browser in einem Prozessbaum, der
  sich vom Driver ablöst; der Baum, den `/T` zum Zeitpunkt des Aufrufs sieht,
  enthält ihn dann nicht mehr.
* Bricht die App hart ab, kommt ohnehin niemand mehr zum Aufräumen.

Deshalb bekommt jeder Renderbrowser ein eigenes Profilverzeichnis unter einem
festen Marker-Pfad, und der steht in seiner Befehlszeile. Damit lässt sich
später zweifelsfrei sagen: *das* ist einer von uns. Ein normales Chrome des
Nutzers trägt den Marker nie und wird nie angefasst.

Im Verzeichnisnamen steht zusätzlich die Prozessnummer der App, die ihn
angelegt hat. So kann beim Start aufgeräumt werden, was frühere Läufe
liegengelassen haben, ohne einer zweiten, noch lebenden Kopie ihre laufenden
Browser wegzuschiessen.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

MARKER = "reuse-render"
_KEIN_FENSTER = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def basis():
    return Path(tempfile.gettempdir()) / MARKER


def neues_profil():
    """Ein frisches Profilverzeichnis für einen Renderbrowser."""
    pfad = basis() / f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
    pfad.mkdir(parents=True, exist_ok=True)
    return pfad


def profil_weg(pfad, versuche=6):
    """Profilverzeichnis wegräumen — es wird nie wiederverwendet.

    Mehrere Anläufe, weil `taskkill` zurückkehrt, sobald der Auftrag abgesetzt
    ist, nicht erst wenn Chrome tatsächlich weg ist. In der Zwischenzeit hält
    es noch Dateien offen, und ein einziger Löschversuch käme zu früh. Was
    trotzdem übrig bleibt, holt der Kehraus beim nächsten Start.
    """
    if not pfad:
        return False
    ziel = Path(pfad)
    for nummer in range(versuche):
        shutil.rmtree(ziel, ignore_errors=True)
        if not ziel.exists():
            return True
        time.sleep(0.25 * (nummer + 1))
    return not ziel.exists()


# ----------------------------------------------------------------------
# Prozesse aufspüren (nur Windows — dort liegt das Problem)
# ----------------------------------------------------------------------

def _powershell(skript, umgebung=None):
    """PowerShell aufrufen und die Ausgabezeilen liefern."""
    if sys.platform != "win32":
        return []
    umwelt = dict(os.environ, **(umgebung or {}))
    try:
        fertig = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", skript],
            capture_output=True, text=True, timeout=30,
            creationflags=_KEIN_FENSTER, env=umwelt)
    except Exception:
        return []
    return [z.strip() for z in fertig.stdout.splitlines() if z.strip()]


def chrome_pids(marker=None):
    """PIDs aller chrome.exe, in deren Befehlszeile `marker` vorkommt.

    Der Marker wird über die Umgebung übergeben, nicht in den Text des
    Skripts geschrieben — ein Pfad mit Anführungszeichen oder Klammern würde
    sonst das Skript zerlegen.
    """
    zeilen = _powershell(
        "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
        "Where-Object { $_.CommandLine -like ('*' + $env:REUSE_MARKER + '*') } | "
        "ForEach-Object { $_.ProcessId }",
        {"REUSE_MARKER": str(marker or MARKER)})
    return [int(z) for z in zeilen if z.isdigit()]


def lebt(pid):
    """Läuft dieser Prozess noch?"""
    if sys.platform != "win32":
        try:
            os.kill(int(pid), 0)
            return True
        except (OSError, ValueError):
            return False
    zeilen = _powershell(
        "if (Get-Process -Id $env:REUSE_PID -ErrorAction SilentlyContinue) { 'ja' } else { 'nein' }",
        {"REUSE_PID": str(pid)})
    return bool(zeilen) and zeilen[0] == "ja"


def beenden(pids):
    """Die genannten Prozesse samt Baum beenden. Gibt zurück, wie viele."""
    pids = [int(p) for p in pids]
    if not pids or sys.platform != "win32":
        for pid in pids:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        return len(pids)
    befehl = ["taskkill", "/F", "/T"]
    for pid in pids:
        befehl += ["/PID", str(pid)]
    try:
        subprocess.run(befehl, capture_output=True, timeout=30,
                       creationflags=_KEIN_FENSTER)
    except Exception:
        return 0
    return len(pids)


def aufraeumen(nur_marker=None):
    """Renderbrowser mit diesem Marker beenden. Gibt die Anzahl zurück."""
    pids = chrome_pids(nur_marker)
    return beenden(pids) if pids else 0


def verwaiste_treiber():
    """Chromedriver-Leichen: Treiber, deren Elternprozess nicht mehr lebt.

    Diese Sorte entgeht dem übrigen Aufräumen, und zwar aus einem einfachen
    Grund: der Marker steht im Profilpfad, den *Chrome* in seiner Befehlszeile
    trägt — der Treiber selbst kennt ihn nicht. Über `chrome_pids` ist er
    deshalb prinzipiell nicht zu finden. Beim Nachsehen lagen zwei solche
    Prozesse seit einunddreissig Stunden herum.

    Als Kennzeichen dient stattdessen der verwaiste Elternprozess: ein
    Chromedriver, den niemand mehr steuert, wartet auf Befehle, die nie
    kommen. Ein Treiber, den eine *andere* laufende Anwendung benutzt, hat
    dagegen einen lebenden Elternprozess und bleibt unangetastet — deshalb
    diese Prüfung und nicht schlicht „alle Chromedriver".

    Liefert `[(pid, startzeit)]`.
    """
    zeilen = _powershell(
        "$treiber = Get-CimInstance Win32_Process -Filter \"Name='chromedriver.exe'\"; "
        "foreach ($t in $treiber) { "
        "  $eltern = Get-Process -Id $t.ParentProcessId -ErrorAction SilentlyContinue; "
        "  if (-not $eltern) { "
        "    $p = Get-Process -Id $t.ProcessId -ErrorAction SilentlyContinue; "
        "    $zeit = if ($p) { $p.StartTime.ToString('dd.MM. HH:mm') } else { '?' }; "
        "    '{0}|{1}' -f $t.ProcessId, $zeit } }")
    treffer = []
    for zeile in zeilen:
        pid, _, zeit = zeile.partition("|")
        if pid.isdigit():
            treffer.append((int(pid), zeit or "?"))
    return treffer


def bestand():
    """Momentaufnahme: was gehört uns, was ist übrig geblieben?

    Reines Nachsehen, ohne etwas zu beenden — die Diagnose-Seite soll den
    Zustand zeigen dürfen, ohne ihn dabei zu verändern.
    """
    eigene = os.getpid()
    wurzel = basis()
    eigene_ordner = fremde_ordner = 0
    if wurzel.exists():
        for verzeichnis in list(wurzel.iterdir()):
            if not verzeichnis.is_dir():
                continue
            kopf = verzeichnis.name.split("-", 1)[0]
            if not kopf.isdigit():
                continue
            if int(kopf) == eigene:
                eigene_ordner += 1
            else:
                fremde_ordner += 1
    return {
        "browser": len(chrome_pids()),
        "eigene_ordner": eigene_ordner,
        "fremde_ordner": fremde_ordner,
        "treiber": verwaiste_treiber(),
    }


def treiber_beenden(pids=None):
    """Verwaiste Chromedriver beenden. Gibt zurück, wie viele."""
    if pids is None:
        pids = [pid for pid, _zeit in verwaiste_treiber()]
    return beenden(list(pids)) if pids else 0


def verwaiste_aufraeumen():
    """Was frühere Läufe liegengelassen haben.

    Übersprungen wird, was zu einer App gehört, die noch lebt: sonst würde
    eine zweite Kopie der laufenden ihre Renderbrowser unter dem Stuhl
    wegziehen. Gibt zurück, wie viele Prozesse und Verzeichnisse weg sind.
    """
    wurzel = basis()
    if not wurzel.exists():
        return {"prozesse": 0, "ordner": 0}

    eigene = os.getpid()
    lebende_pids = {}            # App-PID -> lebt sie noch?
    prozesse = ordner = 0

    for verzeichnis in list(wurzel.iterdir()):
        if not verzeichnis.is_dir():
            continue
        kopf = verzeichnis.name.split("-", 1)[0]
        if not kopf.isdigit():
            continue
        besitzer = int(kopf)
        if besitzer == eigene:
            continue
        if besitzer not in lebende_pids:
            lebende_pids[besitzer] = lebt(besitzer)
        if lebende_pids[besitzer]:
            continue                     # gehört einer laufenden Kopie
        prozesse += aufraeumen(str(verzeichnis))
        # Nur zählen, was wirklich weg ist. Chrome gibt seine Dateien erst
        # kurz nach dem Abschuss frei; klappt es diesmal nicht, bleibt der
        # Ordner liegen und der nächste Start nimmt ihn.
        if profil_weg(verzeichnis):
            ordner += 1

    return {"prozesse": prozesse, "ordner": ordner}
