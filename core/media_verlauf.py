"""URL-Verlauf der Medien-Seite: welche Adressen gescannt wurden und was dabei herauskam.

Je Adresse ein Eintrag: wann zuletzt gescannt, wie oft, wie viele Medien der
letzte Scan fand und wie viele Dateien von dort insgesamt geladen wurden.
Damit lässt sich später sagen: „die Seite hatte ich schon, und 40 Bilder davon
liegen bereits im Ordner" — ohne sie erneut zu scannen.

Was die Seite *enthielt*, steht nicht hier, sondern im Smart Cache
(`media_cache`). Der Verlauf merkt sich nur die Adressen und Zahlen; er bleibt
dadurch klein und überlebt auch ein Leeren des Caches.

Gleiche Seiten unter leicht anderer Schreibweise (`www.`, `/` am Ende, `#anker`,
`utm_…`) landen im selben Eintrag — dieselbe Regel wie beim Crawlen.
"""

import json
import threading
import time

from .paths import data_dir

DATEI = "media_verlauf.json"
VERSION = 1
MAX = 300                   # so viele Adressen; darüber fällt die älteste heraus


def verlauf_datei():
    return data_dir() / DATEI


def _schluessel(url):
    # Spät importiert: media_scraper zieht requests & Co. nach, der Verlauf
    # soll auch ohne das ladbar bleiben.
    from .media_scraper import besuchs_schluessel
    return besuchs_schluessel(url)


class MedienVerlauf:
    def __init__(self):
        self._sperre = threading.Lock()
        self._eintraege = {}            # Schlüssel -> Eintrag
        self._laden()

    # -- Ablage ------------------------------------------------------------

    def _laden(self):
        try:
            daten = json.loads(verlauf_datei().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(daten, dict) or daten.get("version") != VERSION:
            return
        for e in daten.get("eintraege") or []:
            if isinstance(e, dict) and e.get("url"):
                self._eintraege[_schluessel(e["url"])] = e

    def _speichern(self):
        """Klein genug, um es direkt zu schreiben — ein paar Dutzend kB."""
        with self._sperre:
            daten = {"version": VERSION, "eintraege": list(self._eintraege.values())}
        try:
            pfad = verlauf_datei()
            pfad.parent.mkdir(parents=True, exist_ok=True)
            # Über eine Nebendatei: ein Absturz mitten im Schreiben darf
            # keinen halben Verlauf hinterlassen.
            teil = pfad.with_suffix(pfad.suffix + ".part")
            teil.write_text(json.dumps(daten, ensure_ascii=False, indent=1),
                            encoding="utf-8")
            teil.replace(pfad)
        except OSError:
            pass

    def _eintrag(self, url):
        """Eintrag holen oder anlegen. Nur unter der Sperre rufen."""
        k = _schluessel(url)
        e = self._eintraege.get(k)
        if e is None:
            e = {"url": url, "zuletzt": 0, "scans": 0, "gefunden": 0, "geladen": 0}
            self._eintraege[k] = e
        return e

    def _kuerzen(self):
        if len(self._eintraege) <= MAX:
            return
        alt = sorted(self._eintraege, key=lambda k: self._eintraege[k].get("zuletzt", 0))
        for k in alt[:len(self._eintraege) - MAX]:
            del self._eintraege[k]

    # -- Schreiben ---------------------------------------------------------

    def scan_gemacht(self, url, gefunden):
        if not url:
            return
        with self._sperre:
            e = self._eintrag(url)
            e["url"] = url              # die zuletzt benutzte Schreibweise zeigen
            e["zuletzt"] = time.time()
            e["scans"] = int(e.get("scans", 0)) + 1
            e["gefunden"] = int(gefunden)
            self._kuerzen()
        self._speichern()

    def geladen(self, url, anzahl):
        if not url or not anzahl:
            return
        with self._sperre:
            e = self._eintrag(url)
            e["geladen"] = int(e.get("geladen", 0)) + int(anzahl)
            e["zuletzt"] = time.time()
        self._speichern()

    def vergessen(self, url):
        with self._sperre:
            self._eintraege.pop(_schluessel(url), None)
        self._speichern()

    def leeren(self):
        with self._sperre:
            self._eintraege.clear()
        self._speichern()

    # -- Lesen -------------------------------------------------------------

    def liste(self, anzahl=None):
        """Neueste zuerst, als Kopien."""
        with self._sperre:
            alle = sorted((dict(e) for e in self._eintraege.values()),
                          key=lambda e: e.get("zuletzt", 0), reverse=True)
        return alle[:anzahl] if anzahl else alle

    def adressen(self):
        return [e["url"] for e in self.liste()]
