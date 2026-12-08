"""Wohin die App liest und schreibt — im Quellbetrieb wie als installiertes Programm.

Aus dem Quellordner heraus bleibt alles, wo es war: `config.json` und
`extensions/` liegen neben dem Projekt. Als installiertes Programm geht das
nicht — dort liegt die Anwendung unter „Programme" oder im Benutzerprofil, und
in den Programmordner darf man nicht schreiben. Einstellungen und eigene
Userscripts wandern deshalb nach `%LOCALAPPDATA%\\Reuse`.
"""

import os
import sys
from pathlib import Path

APP_NAME = "Reuse"

# Bis Version 1.0.0 hiess die App „Web Scraper Studio". Deren Ordner werden
# beim ersten Start einmalig übernommen, damit niemand seine Einstellungen,
# Logins und Verläufe verliert.
_ALT_APP_NAME = "WebScraperStudio"
_ALT_PROFIL = ".webscraper_studio"


def _uebernehmen(alt, neu):
    """Ordner aus der Zeit vor der Umbenennung einmalig weiterverwenden.

    Ein schlichtes Umbenennen genügt — Quelle und Ziel liegen im selben
    Baum. Schlägt es fehl (etwa weil eine alte Fassung den Ordner gerade
    offen hält), bleibt der alte stehen und die App fängt leer an, statt
    beim Start zu sterben.
    """
    try:
        if alt.is_dir() and not neu.exists():
            alt.rename(neu)
    except OSError:
        pass


def is_frozen():
    """True, wenn das Programm als gepackte .exe läuft (PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def app_dir():
    """Ordner der Anwendung — bei der .exe deren Verzeichnis."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundle_dir():
    """Ordner mit den mitgelieferten Dateien.

    PyInstaller entpackt Beilagen nach `sys._MEIPASS`; im Quellbetrieb ist das
    schlicht der Projektordner.
    """
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) if base else app_dir()


def data_dir():
    """Beschreibbarer Ordner für Einstellungen, Erweiterungen und Berichte."""
    if is_frozen():
        wurzel = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        base = wurzel / APP_NAME
        _uebernehmen(wurzel / _ALT_APP_NAME, base)
    else:
        base = app_dir()
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        # Notfalls ins Heimatverzeichnis ausweichen, statt beim Start zu sterben.
        base = Path.home() / f".{APP_NAME.lower()}"
        base.mkdir(parents=True, exist_ok=True)
    return base


def profil_dir():
    """Ordner für Browserprofil, Verlauf und Download-Liste.

    Liegt im Benutzerprofil, nicht unter `%LOCALAPPDATA%`: er existiert auch
    im Quellbetrieb (der Datenordner ist dort der Projektordner, und ein
    Chromium-Profil hat im Quelltext nichts verloren).
    """
    neu = Path.home() / ".reuse"
    _uebernehmen(Path.home() / _ALT_PROFIL, neu)
    return neu


def im_ordner_zeigen(pfad):
    """Den Dateimanager auf diesen Pfad öffnen. Gibt True zurück, wenn es ging.

    Zeigt `pfad` auf eine Datei, wird ihr Ordner geöffnet und sie darin
    ausgewählt — sonst müsste man in einem Ordner mit dreissig Einträgen erst
    suchen, was man gerade angeklickt hat. Wo die Plattform das Auswählen
    nicht kann, bleibt es beim Ordner.
    """
    import subprocess

    pfad = Path(pfad)
    ordner = pfad if pfad.is_dir() else pfad.parent
    datei = None if pfad.is_dir() else pfad
    if not ordner.exists():
        return False
    try:
        if sys.platform == "win32":
            if datei is not None:
                # Ein Argument, kein zweigeteiltes: der Explorer will
                # `/select,C:\…` in einem Stück, sonst öffnet er wortlos
                # „Dokumente" und lässt einen rätseln.
                subprocess.Popen(f'explorer /select,"{datei}"')
            else:
                os.startfile(str(ordner))
        elif sys.platform == "darwin":
            subprocess.Popen(["open"] + (["-R", str(datei)] if datei else [str(ordner)]))
        else:
            subprocess.Popen(["xdg-open", str(ordner)])
        return True
    except Exception:
        return False
