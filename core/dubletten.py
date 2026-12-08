"""Doppelte Dateien erkennen — über den Inhalt, nicht über den Namen.

Dieselbe Datei liegt auf vielen Seiten unter verschiedenen Adressen: einmal
als `foto.jpg`, einmal als `IMG_2231.jpg`, einmal mit einem Zeitstempel im
Namen. Über mehrere Scans hinweg sammeln sich davon hunderte Kopien an, und
weder Adresse noch Dateiname verraten es. Der Inhalt schon.

**Gerechnet wird über die fertige Datei.** Naheliegender wäre, die Summe beim
Schreiben mitlaufen zu lassen — die Bytes sind ohnehin in der Hand. Das geht
aber nur, solange ein Download in einem Zug durchläuft. Seit ein
abgebrochener fortgesetzt werden kann, stammen die frühen Bytes aus einem
anderen Anlauf und sind nirgends mehr greifbar; eine mitlaufende Summe wäre
dann die Summe eines halben Downloads. Der zweite Lesevorgang kostet dabei
kaum etwas: die Datei ist gerade geschrieben worden und steht noch im
Zwischenspeicher des Betriebssystems.

**BLAKE2b statt SHA-256.** Beide gelten als sicher; hier geht es aber nicht um
Sicherheit, sondern darum, zwei Dateien zu unterscheiden. BLAKE2b ist dabei
deutlich schneller, und mehr als seine ersten sechzehn Bytes braucht es dafür
nicht: bei einer Milliarde Dateien läge die Wahrscheinlichkeit einer
zufälligen Verwechslung immer noch bei unter eins zu zehn Billionen.

Der Index kann veralten — Dateien werden ausserhalb der App gelöscht oder
verschoben. Deshalb wird vor jedem Urteil nachgesehen, ob das gemerkte Stück
überhaupt noch dort liegt. Eine gemeldete Dublette, deren Original gar nicht
mehr existiert, wäre schlimmer als keine Erkennung: sie verhinderte den
einzigen verbliebenen Download.
"""

import hashlib
import json
import os
import threading
import time
from pathlib import Path

from .paths import data_dir

DATEI = "dubletten.json"
VERSION = 1
MAX = 50000                 # so viele Prüfsummen; darüber fällt das Älteste heraus
LAENGE = 16                 # Bytes der Prüfsumme, die gemerkt werden
ADRESSEN_MAX = 20           # so viele Adressen je Datei


def index_datei():
    return data_dir() / DATEI


def pruefsumme():
    """Ein frisches Rechenwerk."""
    return hashlib.blake2b(digest_size=LAENGE)


def pruefsumme_datei(pfad, brocken=1024 * 1024):
    """Die Prüfsumme einer fertigen Datei, hexadezimal.

    In Brocken gelesen und nicht am Stück: ein Video kann Gigabyte gross sein,
    und es dafür ganz in den Speicher zu holen wäre der teuerste Weg zu einer
    Zahl, die sechzehn Bytes lang ist.
    """
    werk = pruefsumme()
    with open(pfad, "rb") as f:
        for stueck in iter(lambda: f.read(brocken), b""):
            werk.update(stueck)
    return werk.hexdigest()


def vergleichbar(pfad):
    """Ein Pfad in einer Form, in der zwei Schreibweisen derselben Datei gleich sind.

    Unter Windows ist `C:\\Ordner\\Bild.JPG` dieselbe Datei wie `c:/ordner/bild.jpg`.
    """
    return os.path.normcase(os.path.abspath(str(pfad)))


def _liegt_noch_da(eintrag):
    """Liegt die gemerkte Datei noch an ihrem Ort — und ist sie noch dieselbe?

    Die Grösse ist die billige Gegenprobe. Eine Datei, die unter demselben Namen
    durch eine andere ersetzt wurde, hat fast immer eine andere Grösse; ohne
    den Vergleich gälte sie weiter als Original eines Inhalts, den es dort gar
    nicht mehr gibt. Alte Einträge ohne gemerkte Grösse gelten wie bisher.
    """
    try:
        pfad = Path(eintrag["pfad"])
        if not pfad.is_file():
            return False
        return not eintrag.get("bytes") or pfad.stat().st_size == eintrag["bytes"]
    except OSError:
        return False


class Dubletten:
    """Prüfsumme -> zuletzt bekannter Ablageort."""

    def __init__(self, sofort_laden=True):
        self._index = {}
        # Adresse -> Prüfsumme. Die Summe gibt es erst mit den Bytes; wer
        # dieselbe Adresse schon einmal geladen hat, soll sie aber gar nicht
        # erst wieder über die Leitung holen müssen.
        self._nach_url = {}
        self._sperre = threading.Lock()
        self._schmutzig = False
        self._schreiber = None
        if sofort_laden:
            self.laden()

    # -- Datei ----------------------------------------------------------

    def laden(self):
        try:
            roh = json.loads(index_datei().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(roh, dict) or roh.get("version") != VERSION:
            return
        eintraege = roh.get("eintraege")
        if isinstance(eintraege, dict):
            self._index = {k: v for k, v in eintraege.items()
                           if isinstance(v, dict) and v.get("pfad")}
            self._url_index_neu()

    def _url_index_neu(self):
        """Adressen neu zuordnen. Aufrufer hält die Sperre (oder ist allein)."""
        self._nach_url = {url: summe for summe, eintrag in self._index.items()
                          for url in eintrag.get("urls") or ()}

    def speichern(self, im_hintergrund=True):
        with self._sperre:
            if not self._schmutzig:
                return
            if len(self._index) > MAX:
                nach_alter = sorted(self._index.items(),
                                    key=lambda kv: kv[1].get("zeit", 0), reverse=True)
                self._index = dict(nach_alter[:MAX])
                self._url_index_neu()
            daten = {"version": VERSION, "eintraege": dict(self._index)}
            self._schmutzig = False
        if not im_hintergrund:
            self.abwarten()
            self._schreiben(daten)
            return
        self._schreiber = threading.Thread(target=self._schreiben, args=(daten,),
                                           name="dubletten-save", daemon=True)
        self._schreiber.start()

    def _schreiben(self, daten):
        try:
            pfad = index_datei()
            pfad.parent.mkdir(parents=True, exist_ok=True)
            teil = pfad.with_suffix(pfad.suffix + ".part")
            teil.write_text(json.dumps(daten, ensure_ascii=False), encoding="utf-8")
            teil.replace(pfad)
        except OSError:
            with self._sperre:
                self._schmutzig = True

    def abwarten(self, frist=5.0):
        schreiber = self._schreiber
        if schreiber is not None and schreiber.is_alive():
            schreiber.join(frist)

    # -- Prüfen und merken ----------------------------------------------

    def bekannt(self, summe):
        """Wo liegt diese Prüfsumme schon? `Path` oder None.

        Gibt nur zurück, was auch wirklich noch existiert. Ein Eintrag, dessen
        Datei verschwunden ist, wird dabei gleich vergessen — sonst blockierte
        er den Download für immer.
        """
        with self._sperre:
            eintrag = self._index.get(summe)
        if not eintrag:
            return None
        if _liegt_noch_da(eintrag):
            return Path(eintrag["pfad"])
        with self._sperre:
            weg = self._index.pop(summe, None)
            if weg is not None:
                self._schmutzig = True
                for url in weg.get("urls") or ():
                    if self._nach_url.get(url) == summe:
                        del self._nach_url[url]
        return None

    def bekannt_url(self, url):
        """Wurde diese Adresse schon geladen, und liegt die Datei noch da?"""
        if not url:
            return None
        with self._sperre:
            summe = self._nach_url.get(url)
        return self.bekannt(summe) if summe else None

    def merken(self, summe, pfad, groesse=0, url=""):
        """Eine frisch abgelegte Datei merken.

        Ein älterer Eintrag desselben Inhalts gibt seinen Ort ab, seine
        Adressen aber nicht: die gelten für den Inhalt, egal in welchem Ordner
        er gerade liegt.
        """
        with self._sperre:
            alt = self._index.get(summe) or {}
            self._index[summe] = {"pfad": str(pfad), "bytes": int(groesse or 0),
                                  "zeit": time.time(),
                                  "urls": list(alt.get("urls") or [])}
            self._schmutzig = True
        self.adresse_merken(summe, url)

    def bestand_merken(self, summe, pfad, groesse):
        """Eine Datei merken, die schon im Zielordner lag — ohne Adresse.

        Anders als `merken` wird ein gültiger Eintrag nicht überschrieben: an
        ihm hängen die Adressen, unter denen der Inhalt schon kam, und die sind
        mehr wert als ein zweiter Ablageort desselben Inhalts. Stimmt sein Ort
        nicht mehr — verschoben, umbenannt —, übernimmt er den neuen und
        behält seine Adressen.
        """
        with self._sperre:
            alt = self._index.get(summe)
        if alt is not None and _liegt_noch_da(alt):
            return
        with self._sperre:
            alt = self._index.get(summe) or {}
            urls = list(alt.get("urls") or [])
            self._index[summe] = {"pfad": str(pfad), "bytes": int(groesse or 0),
                                  "zeit": time.time(), "urls": urls}
            for url in urls:
                self._nach_url[url] = summe
            self._schmutzig = True

    def bekannte_pfade(self):
        """Wo die gemerkten Dateien liegen: vergleichbarer Pfad -> Bytes."""
        with self._sperre:
            return {vergleichbar(e["pfad"]): int(e.get("bytes") or 0)
                    for e in self._index.values()}

    def adresse_merken(self, summe, url):
        """Noch eine Adresse, unter der derselbe Inhalt zu haben war.

        Dieselbe Datei liegt oft unter vielen Adressen. Gemerkt wird jede, unter
        der sie schon einmal ankam — sonst würde sie beim nächsten Lauf unter
        der zweiten Adresse wieder ganz geladen, nur um dann als Dublette
        verworfen zu werden. Je Datei höchstens `ADRESSEN_MAX`.
        """
        if not url:
            return
        with self._sperre:
            eintrag = self._index.get(summe)
            if eintrag is None:
                return
            urls = eintrag.setdefault("urls", [])
            if url not in urls:
                urls.append(url)
                for alt in urls[:-ADRESSEN_MAX]:
                    if self._nach_url.get(alt) == summe:
                        del self._nach_url[alt]
                del urls[:-ADRESSEN_MAX]
                self._nach_url[url] = summe
                self._schmutzig = True

    def vergessen(self, summen):
        with self._sperre:
            weg = 0
            for summe in summen or ():
                weg += bool(self._index.pop(summe, None))
            if weg:
                self._schmutzig = True
                self._url_index_neu()
        return weg

    def leeren(self):
        with self._sperre:
            anzahl = len(self._index)
            self._index = {}
            self._nach_url = {}
            self._schmutzig = True
        return anzahl

    def kennzahlen(self):
        groesse = 0
        try:
            groesse = index_datei().stat().st_size
        except OSError:
            pass
        return {"dateien": len(self._index), "bytes": groesse}

    def __len__(self):
        return len(self._index)
