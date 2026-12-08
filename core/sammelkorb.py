"""Sammelkorb — beim Stöbern zusammentragen, am Ende gemeinsam laden.

Der Scanner ist für den Fall gebaut, dass eine Adresse feststeht und alles
darunter interessiert. Der andere Fall kommt genauso oft vor: man klickt sich
durch, findet auf zehn verschiedenen Seiten je ein Bild und will am Ende diese
zehn haben — sonst nichts. Dafür war bisher nichts da; einzeln herunterladen
heisst zehnmal denselben Weg gehen, und ein Scan über zehn Seiten bringt
tausend Treffer mit, von denen neunhundertneunzig stören.

Der Korb überlebt das Programm. Ein Behälter, den der Neustart leert, wäre in
dem Moment leer, in dem er gebraucht wird — nämlich wenn man beim Sammeln
unterbrochen wurde.

Zwei Entscheidungen, die den Rest erklären:

  * **Dieselbe Form wie ein Scan-Treffer.** Ein Eintrag trägt `url`, `type`,
    `filename`, `ext` und `page` — genau die Felder, mit denen der Download
    ohnehin arbeitet. So braucht der Korb keinen eigenen Ladeweg, sondern
    reicht seinen Inhalt an den vorhandenen weiter.
  * **Die Adresse ist der Schlüssel.** Zweimal dasselbe Bild einzulegen ist
    keine Absicht, sondern ein Versehen — beim Stöbern trifft man dieselbe
    Datei über verschiedene Wege wieder. Es zweimal zu laden wäre nie das,
    was jemand meint.
"""

import json
import threading
import time

from .paths import data_dir

DATEI = "sammelkorb.json"
VERSION = 1
MAX = 5000              # so viele Einträge; darüber fällt das Älteste heraus

FELDER = ("url", "type", "filename", "ext", "page")


def korb_datei():
    return data_dir() / DATEI


class Sammelkorb:
    """Gemerkte Fundstücke. Reihenfolge bleibt die des Einlegens."""

    def __init__(self, sofort_laden=True):
        self._eintraege = []            # neueste hinten
        self._bekannt = set()           # Adressen, die schon drin sind
        self._sperre = threading.Lock()
        self._schreiber = None
        if sofort_laden:
            self.laden()

    # -- Datei ----------------------------------------------------------

    def laden(self):
        try:
            roh = json.loads(korb_datei().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(roh, dict) or roh.get("version") != VERSION:
            return
        for eintrag in roh.get("eintraege") or ():
            if isinstance(eintrag, dict) and eintrag.get("url"):
                self._aufnehmen(eintrag)

    def speichern(self, im_hintergrund=True):
        """Wegschreiben — der Korb ist klein, aber die Platte ist langsam."""
        with self._sperre:
            daten = {"version": VERSION, "eintraege": list(self._eintraege)}
        if not im_hintergrund:
            self.abwarten()
            self._schreiben(daten)
            return
        self._schreiber = threading.Thread(target=self._schreiben, args=(daten,),
                                           name="korb-save", daemon=True)
        self._schreiber.start()

    def _schreiben(self, daten):
        try:
            pfad = korb_datei()
            pfad.parent.mkdir(parents=True, exist_ok=True)
            teil = pfad.with_suffix(pfad.suffix + ".part")
            teil.write_text(json.dumps(daten, ensure_ascii=False), encoding="utf-8")
            teil.replace(pfad)
        except OSError:
            pass        # ein nicht schreibbarer Korb darf die App nie aufhalten

    def abwarten(self, frist=5.0):
        schreiber = self._schreiber
        if schreiber is not None and schreiber.is_alive():
            schreiber.join(frist)

    # -- Inhalt ---------------------------------------------------------

    def _aufnehmen(self, eintrag):
        """Ohne Sperre und ohne Speichern — für das Einlesen der Datei."""
        url = eintrag["url"]
        if url in self._bekannt:
            return False
        sauber = {feld: eintrag.get(feld, "") for feld in FELDER}
        sauber["zeit"] = float(eintrag.get("zeit") or time.time())
        self._eintraege.append(sauber)
        self._bekannt.add(url)
        return True

    def einlegen(self, eintraege):
        """Mehrere auf einmal. Gibt zurück, wie viele wirklich neu waren."""
        neu = 0
        with self._sperre:
            for eintrag in eintraege or ():
                if isinstance(eintrag, dict) and eintrag.get("url"):
                    neu += bool(self._aufnehmen(eintrag))
            # Der Deckel greift von vorn: das zuletzt Gefundene ist das, was
            # jemand gerade sucht — das Älteste hat sich offenbar erledigt.
            if len(self._eintraege) > MAX:
                weg = self._eintraege[:-MAX]
                self._eintraege = self._eintraege[-MAX:]
                self._bekannt -= {e["url"] for e in weg}
        if neu:
            self.speichern()
        return neu

    def entfernen(self, urls):
        weg = set(urls or ())
        if not weg:
            return 0
        with self._sperre:
            vorher = len(self._eintraege)
            self._eintraege = [e for e in self._eintraege if e["url"] not in weg]
            self._bekannt -= weg
            entfernt = vorher - len(self._eintraege)
        if entfernt:
            self.speichern()
        return entfernt

    def leeren(self):
        with self._sperre:
            anzahl = len(self._eintraege)
            self._eintraege = []
            self._bekannt = set()
        if anzahl:
            self.speichern()
        return anzahl

    def inhalt(self):
        """Frische Kopien — der Aufrufer darf damit machen, was er will."""
        with self._sperre:
            return [dict(e) for e in self._eintraege]

    def enthaelt(self, url):
        return url in self._bekannt

    def __len__(self):
        return len(self._eintraege)
