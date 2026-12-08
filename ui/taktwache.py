"""Meldet, wenn die Oberfläche stehenbleibt — und sagt, woran sie hängt.

Ein hakendes Fenster ist von aussen schwer zu deuten: man sieht, *dass* nichts
geht, aber nicht, *warum*. Nachträglich ist es kaum zu klären, weil die Stelle,
die blockiert hat, längst fertig ist, wenn die Oberfläche wieder reagiert.

Deshalb zwei Teile, die zusammenarbeiten:

  * **Ein Puls im Zeichen-Thread.** Ein Zeitgeber setzt viermal je Sekunde
    einen Zeitstempel. Solange die Oberfläche läuft, ist der Stempel frisch.
  * **Ein Wächter daneben.** Ein eigener Faden schaut nach, wie alt der Stempel
    ist. Wird er zu alt, hängt der Zeichen-Thread gerade — und zwar *jetzt*.
    Genau dann holt der Wächter dessen Aufrufliste ab und schreibt sie ins
    Protokoll.

Der Wächter kann das, weil `sys._current_frames()` die Aufruflisten aller Fäden
liefert, auch die eines fremden. Er greift damit nicht ein, er liest nur mit.

Die Kosten sind vernachlässigbar: ein Zeitgeber, der eine Zahl setzt, und ein
Faden, der die meiste Zeit schläft. Er darf deshalb immer mitlaufen.

**Eine Grenze hat das Verfahren.** Der Wächter ist selbst ein Python-Faden und
braucht dafür den Interpreter. Hängt der Zeichen-Thread in einer langen
C-Funktion, die den Interpreter nicht loslässt — `json.dumps` über einen
grossen Speicher ist der Fall, der hier vorkommt —, dann steht der Wächter
genauso still und kann erst danach berichten. Die Dauer stimmt dann noch, die
Aufrufliste zeigt aber schon den Zustand *nach* der Blockade. Deshalb prüft
`_berichten` nach dem Ablesen, ob der Puls inzwischen weitergelaufen ist, und
schreibt das dazu. Für alles, was auf Python-Ebene bremst — lange Schleifen
über die Trefferliste, hunderte Qt-Aufrufe am Stück —, und das ist die
Mehrzahl, trifft der Bericht die Stelle genau.
"""

import os
import sys
import threading
import time
import traceback
from collections import deque

from PySide6.QtCore import QObject, QTimer

from core import protokoll

PULS_MS = 250               # so oft meldet sich der Zeichen-Thread
SCHWELLE = 0.6              # ab hier gilt die Oberfläche als stehengeblieben
NACHSCHAU = 0.1             # so oft sieht der Wächter nach
RUHE = 5.0                  # kein zweiter Bericht vor Ablauf dieser Frist
TIEFE = 12                  # so viele Ebenen der Aufrufliste werden gezeigt


def _eigener_code(rahmen):
    """Nur die Zeilen aus diesem Programm — Qt und die Standardbibliothek
    stehen in jeder Aufrufliste und sagen nichts über die Ursache."""
    wurzel = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    eigene = [z for z in rahmen if z.filename.startswith(wurzel)]
    return eigene or rahmen


class Taktwache(QObject):
    """Schreibt einen Bericht ins Protokoll, sobald die Oberfläche hängt."""

    def __init__(self, parent=None, schwelle=SCHWELLE):
        super().__init__(parent)
        self.schwelle = float(schwelle)
        self._puls = time.monotonic()
        self._haengt_seit = None
        self._letzter_bericht = 0.0
        self._laeuft = False
        self._faden = None
        self._haupt_id = threading.main_thread().ident
        # Die letzten Blockaden, damit die Diagnose-Seite sie zeigen kann,
        # ohne im Protokoll suchen zu müssen. Begrenzt: eine Wache, die
        # Speicher frisst, wäre selbst ein Problem.
        self.vorfaelle = deque(maxlen=50)

        self._zeitgeber = QTimer(self)
        self._zeitgeber.setInterval(PULS_MS)
        self._zeitgeber.timeout.connect(self._schlagen)

    # -- Steuerung ------------------------------------------------------

    def starten(self):
        if self._laeuft:
            return
        self._laeuft = True
        self._puls = time.monotonic()
        self._zeitgeber.start()
        self._faden = threading.Thread(target=self._wachen, name="taktwache",
                                       daemon=True)
        self._faden.start()

    def beenden(self):
        self._laeuft = False
        self._zeitgeber.stop()

    # -- Puls und Wache -------------------------------------------------

    def _schlagen(self):
        """Läuft im Zeichen-Thread — und nur, wenn der überhaupt zum Zug kommt."""
        jetzt = time.monotonic()
        # Der Puls war überfällig: die Pause ist vorbei, ihre Länge steht fest.
        if self._haengt_seit is not None:
            dauer = jetzt - self._haengt_seit
            self._haengt_seit = None
            # Die Dauer steht erst jetzt fest — beim Bericht lief sie noch.
            # Deshalb wird der letzte Vorfall hier nachträglich ergänzt.
            if self.vorfaelle:
                self.vorfaelle[-1]["dauer"] = dauer
            protokoll.schreiben(
                f"Oberfläche war {dauer:.1f} s blockiert — Bericht siehe oben",
                quelle="takt", stufe="warning")
        self._puls = jetzt

    def _wachen(self):
        while self._laeuft:
            time.sleep(NACHSCHAU)
            offen = time.monotonic() - self._puls
            if offen < self.schwelle:
                continue
            if time.monotonic() - self._letzter_bericht < RUHE:
                continue
            self._letzter_bericht = time.monotonic()
            self._haengt_seit = self._puls
            self._berichten(offen)

    def _berichten(self, offen):
        """Die Aufrufliste des Zeichen-Threads festhalten — jetzt, im Stillstand."""
        vorher = self._puls
        rahmen = sys._current_frames().get(self._haupt_id)
        if rahmen is None:
            return
        try:
            spur = _eigener_code(traceback.extract_stack(rahmen))[-TIEFE:]
        except Exception:
            return

        # Lief der Puls während des Ablesens weiter, war die Blockade schon
        # vorbei — dann zeigt die Aufrufliste irgendeine Stelle danach.
        if self._puls != vorher:
            self.vorfaelle.append({
                "zeit": time.strftime("%H:%M:%S"), "dauer": offen,
                "stelle": "nicht ablesbar (hielt den Interpreter fest)",
                "spur": [],
            })
            protokoll.schreiben(
                f"Oberfläche hing {offen:.1f} s — die Stelle liess sich nicht "
                "mehr ablesen (sie hielt den Interpreter fest; typisch für das "
                "Schreiben grosser Dateien)", quelle="takt", stufe="warning")
            self._haengt_seit = None
            return

        zeilen = [f"Oberfläche hängt seit {offen:.1f} s — sie steckt hier:"]
        knapp = []
        for z in spur:
            knapp.append(f"{os.path.basename(z.filename)}:{z.lineno} in {z.name}()")
            zeilen.append(f"    {knapp[-1]}   {(z.line or '').strip()}")
        # Die unterste eigene Zeile ist die aussagekräftigste: dort steckt die
        # Arbeit, alles darüber ist der Weg dorthin.
        self.vorfaelle.append({
            "zeit": time.strftime("%H:%M:%S"), "dauer": offen,
            "stelle": knapp[-1] if knapp else "unbekannt",
            "spur": knapp,
        })
        protokoll.schreiben("\n".join(zeilen), quelle="takt", stufe="error")
