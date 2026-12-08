"""Taktgeber für HTTP-Abrufe — Mindestabstand je Host.

Der Lead-Scraper arbeitet mit bis zu 32 Threads. Gegen eine Firmen-Webseite ist
das harmlos: dort wird jeder Host genau einmal berührt. Gegen ein Verzeichnis
wie local.ch ist es das Gegenteil — dort laufen alle Threads auf denselben
Server, und das endet mit einer Sperre.

Die Bremse hängt deshalb nicht am Thread, sondern am Host: egal wie viele
Threads gerade arbeiten, zwei Abrufe auf dieselbe Domain liegen mindestens
`abstand` Sekunden auseinander.
"""

import threading
import time
from urllib.parse import urlparse


def host_basis(url):
    """Vergleichsform des Hosts: https://WWW.Local.ch/de/q?… → local.ch

    Ohne „www" und ohne Port, damit www.local.ch und local.ch sich denselben
    Platz in der Schlange teilen.
    """
    try:
        host = urlparse(url or "").netloc.lower().split("@")[-1].split(":")[0]
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


class HostBremse:
    """Mindestabstand zwischen zwei Abrufen desselben Hosts.

    Der Platz in der Schlange wird unter dem Schloss reserviert, gewartet wird
    ausserhalb: so stellen sich N Threads geordnet hintereinander, statt alle
    dieselbe Wartezeit abzusitzen und danach gemeinsam loszurennen.
    """

    def __init__(self, abstaende=None, standard=0.0, faktor=1.0):
        # Host → Mindestabstand in Sekunden. Was nicht drinsteht, bekommt
        # `standard` — für Firmen-Webseiten ist das bewusst 0.
        self._abstand = dict(abstaende or {})
        self._standard = max(0.0, float(standard))
        self._faktor = max(0.1, float(faktor))
        self._naechster = {}     # Host → frühester nächster Start (monotonic)
        self._strafe = {}        # Host → (Faktor, gilt bis)
        self._lock = threading.Lock()

    def setzen(self, host, abstand):
        with self._lock:
            self._abstand[host_basis("http://" + host) or host] = max(0.0, float(abstand))

    def warte(self, url, abbruch=None):
        """Reiht den Abruf ein und wartet. True heisst: abgebrochen.

        `abbruch` ist ein threading.Event — gewartet wird darüber und nicht mit
        time.sleep, sonst wäre „Abbrechen" während einer Wartezeit taub.
        """
        basis = host_basis(url)
        if not basis:
            return False

        with self._lock:
            jetzt = time.monotonic()
            abstand = self._abstand.get(basis, self._standard) * self._faktor
            strafe = self._strafe.get(basis)
            if strafe:
                faktor, bis = strafe
                if jetzt < bis:
                    abstand *= faktor
                else:
                    del self._strafe[basis]
            if abstand <= 0:
                return False
            start = max(jetzt, self._naechster.get(basis, 0.0))
            self._naechster[basis] = start + abstand

        rest = start - jetzt
        if rest <= 0:
            return False
        if abbruch is not None:
            return abbruch.wait(rest)
        time.sleep(rest)
        return False

    def strafe(self, url, faktor=4.0, dauer=120.0):
        """Nach einer erkannten Sperre für `dauer` Sekunden langsamer machen."""
        basis = host_basis(url)
        if not basis:
            return
        with self._lock:
            self._strafe[basis] = (max(1.0, float(faktor)),
                                   time.monotonic() + max(1.0, float(dauer)))

    def zuruecksetzen(self):
        with self._lock:
            self._naechster.clear()
            self._strafe.clear()
