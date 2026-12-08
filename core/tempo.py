"""Downloadtempo — Bremse und Bandbreitenmessung.

Ohne Bremse lädt die App mit allem, was die Leitung hergibt: ein Dutzend
paralleler Verbindungen, jeder Brocken sofort weggeschrieben. Für einen Ordner
voll Bilder ist das richtig. Es ist auch das, was einen Videoanruf im selben
Haushalt abwürgt, was in einem Firmennetz auffällt und was manchen Server dazu
bringt, die Tür zuzumachen.

Deshalb hier zweierlei:

  * **`Drossel`** — eine gemeinsame Bremse für alle Download-Fäden. Sie zählt
    Bytes, nicht Verbindungen: wie viele Fäden gleichzeitig laden, ändert am
    Ergebnis nichts.
  * **`messen`** — was die Leitung überhaupt hergibt. Ohne diese Zahl wären
    „langsam" und „schnell" leere Wörter; mit ihr sind es Anteile an dem, was
    tatsächlich da ist.
"""

import threading
import time

import requests

# Stufen als Anteil der gemessenen Bandbreite. „Voll" hat bewusst keinen Wert:
# dort wird die Bremse nicht gedrosselt, sondern gar nicht erst eingelegt.
STUFEN = {
    "langsam": 0.15,
    "mittel": 0.40,
    "schnell": 0.75,
    "voll": None,
}

STUFEN_NAMEN = {
    "langsam": "Langsam",
    "mittel": "Mittel",
    "schnell": "Schnell",
    "voll": "Maximal",
}

STUFEN_REIHE = ("langsam", "mittel", "schnell", "voll")

# Solange keine Messung vorliegt, gelten diese festen Werte (Bytes/s). Lieber
# eine bescheidene Annahme als eine erfundene Bandbreite: zu langsam ist
# ärgerlich, zu schnell macht die Stufe wirkungslos.
NOTFALL = {
    "langsam": 512 * 1024,
    "mittel": 2 * 1024 * 1024,
    "schnell": 8 * 1024 * 1024,
    "voll": None,
}

# Cloudflares öffentlicher Messpunkt. Kein Schlüssel, keine Anmeldung, und er
# liefert genau so viele Bytes, wie man verlangt.
MESS_URL = "https://speed.cloudflare.com/__down?bytes={bytes}"

# Mehrere Verbindungen gleichzeitig. Ein einzelner TCP-Strom sättigt eine
# schnelle Leitung nicht: sein Fenster wächst erst mit jeder Bestätigung, und
# was bei 20 ms Laufzeit durchgeht, ist damit nach oben gedeckelt. Jeder echte
# Geschwindigkeitstest im Netz misst deshalb parallel — mit einer Verbindung
# kamen hier 6 MB/s heraus, wo 90 anlagen.
MESS_VERBINDUNGEN = 6

# Je Abruf. Nicht höher schrauben: ab 100 MB antwortet der Messpunkt mit 403,
# und eine gescheiterte Verbindung misst gar nichts. Dass eine schnelle Leitung
# diese 50 MB in unter einer Sekunde durchzieht, ist kein Problem — jede
# Verbindung holt sich danach den nächsten Brocken, siehe `_saugen`.
MESS_BYTES = 50 * 1024 * 1024

# Der Anlauf zählt nicht mit. TLS-Handschlag und Slow-Start gehören zu jedem
# Download dazu, aber gefragt ist hier die Leitung und nicht der Start.
MESS_ANLAUF = 0.8
MESS_SEKUNDEN = 3.0

# Reicht für eine belastbare Zahl — und deckelt, was der Test kostet. Eine
# 90-MB/s-Leitung ist damit nach gut einer Sekunde Messfenster fertig, statt
# volle drei Sekunden lang Daten zu ziehen, die niemand braucht.
MESS_FENSTER_BYTES = 80 * 1024 * 1024

# So lange gilt eine Messung. Eine Leitung ändert sich nicht stündlich, und bei
# jedem Programmstart 40 MB zu ziehen wäre der eigentliche Bandbreitenfresser.
MESS_ALTER = 7 * 24 * 3600


def tempo_fuer(stufe, gemessen=0.0):
    """Bytes/s für eine Stufe — `None` heisst „ohne Grenze".

    `gemessen` ist die Bandbreite in Bytes/s. Fehlt sie, greifen die festen
    Notfallwerte; sonst ist jede Stufe ein Anteil an dem, was wirklich da ist.
    """
    if stufe not in STUFEN or stufe == "voll":
        return None
    anteil = STUFEN[stufe]
    if gemessen and gemessen > 0:
        # Nie unter 64 KB/s: eine sehr schmale Leitung mal 0.15 ergäbe sonst
        # ein Tempo, bei dem ein einzelnes Bild Minuten braucht.
        return max(64 * 1024, gemessen * anteil)
    return NOTFALL[stufe]


def lesbar(bytes_pro_sekunde):
    """`3.4 MB/s` — oder ein Strich, wenn nichts bekannt ist."""
    if not bytes_pro_sekunde or bytes_pro_sekunde <= 0:
        return "—"
    if bytes_pro_sekunde >= 1024 * 1024:
        return f"{bytes_pro_sekunde / (1024 * 1024):.1f} MB/s"
    return f"{bytes_pro_sekunde / 1024:.0f} KB/s"


def lesbar_beide(bytes_pro_sekunde):
    """`12.5 MB/s (105 Mbit/s)`.

    Beide Einheiten, weil sie ständig verwechselt werden: Internetverträge
    stehen in Megabit, Downloads laufen in Megabyte, und dazwischen liegt der
    Faktor acht. Eine „90er-Leitung" bedeutet je nach Lesart 11 MB/s oder
    90 MB/s — mit beiden Zahlen nebeneinander erübrigt sich die Frage.
    """
    if not bytes_pro_sekunde or bytes_pro_sekunde <= 0:
        return "—"
    return f"{lesbar(bytes_pro_sekunde)} ({bytes_pro_sekunde * 8 / 1_000_000:.0f} Mbit/s)"


class Drossel:
    """Gemeinsame Bandbreitenbremse für beliebig viele Fäden.

    Jeder Faden meldet vor dem Schreiben, wie viele Bytes er gerade bekommen
    hat, und wartet die Zeit ab, die diese Menge beim eingestellten Tempo
    kosten darf. Der Platz in der Schlange wird unter dem Schloss reserviert,
    gewartet wird ausserhalb — so stellen sich zwölf Fäden geordnet
    hintereinander, statt alle dieselbe Wartezeit abzusitzen und danach
    gemeinsam loszurennen.

    Ohne Tempo (`0` oder `None`) kostet `nimm` nichts weiter als einen
    Vergleich. Die Bremse darf deshalb immer im Weg liegen, auch auf der
    Stufe „Maximal".
    """

    # Wie weit die Schlange hinter der Uhr zurückliegen darf. Windows weckt
    # einen wartenden Faden erst mit dem nächsten Timer-Tick, bis zu 16 ms
    # später — auch wenn er nur eine Millisekunde warten wollte. Ohne diesen
    # Puffer war die Verspätung jedes Mal verloren: acht Fäden mit 8-KB-
    # Brocken kamen so auf je einen Brocken pro Tick, zusammen 4.5 statt der
    # eingestellten 8.6 MB/s. Mit Puffer holt der nächste Brocken die
    # verschlafene Zeit nach; auf Dauer bleibt es beim eingestellten Tempo,
    # nur ein Schub von höchstens dieser Dauer kann vorauslaufen.
    NACHHOLEN = 0.1

    def __init__(self, tempo=None):
        self._tempo = float(tempo) if tempo else 0.0
        self._frei = time.monotonic()
        self._lock = threading.Lock()

    def setzen(self, tempo):
        with self._lock:
            self._tempo = float(tempo) if tempo else 0.0
            self._frei = time.monotonic()

    @property
    def tempo(self):
        return self._tempo

    def nimm(self, menge, abbruch=None):
        """Wartet, bis diese Menge erlaubt ist. True heisst: abgebrochen.

        `abbruch` ist ein `threading.Event` — gewartet wird darüber und nicht
        mit `time.sleep`, sonst wäre „Abbrechen" während einer Wartezeit taub.
        """
        if menge <= 0:
            return False
        with self._lock:
            if self._tempo <= 0:
                return False
            jetzt = time.monotonic()
            start = max(jetzt - self.NACHHOLEN, self._frei)
            self._frei = start + menge / self._tempo
        rest = start - jetzt
        if rest <= 0:
            return False
        if abbruch is not None:
            return abbruch.wait(rest)
        time.sleep(rest)
        return False


class _Zaehler:
    """Was alle Verbindungen zusammen bisher gelesen haben."""

    def __init__(self):
        self.bytes = 0
        self._lock = threading.Lock()

    def dazu(self, menge):
        with self._lock:
            self.bytes += menge

    def stand(self):
        with self._lock:
            return self.bytes


def _saugen(ziel, zaehler, stop):
    """Eine Verbindung: lesen und mitzählen, bis `stop` gesetzt ist.

    Ist ein Abruf durch, folgt sofort der nächste. Ohne dieses Nachfassen
    versiegte der Strom auf einer schnellen Leitung mitten in der Messung — 50
    MB sind bei 90 MB/s nach einer halben Sekunde durch — und das Messfenster
    bekäme eine Stille zu sehen, die nichts mit der Leitung zu tun hat.
    """
    sitzung = requests.Session()
    try:
        while not stop.is_set():
            try:
                with sitzung.get(ziel, stream=True, timeout=10) as antwort:
                    antwort.raise_for_status()
                    for brocken in antwort.iter_content(chunk_size=64 * 1024):
                        if stop.is_set():
                            return
                        zaehler.dazu(len(brocken))
            except Exception:
                return      # gescheitert — die anderen Verbindungen messen weiter
    finally:
        sitzung.close()


def messen(sekunden=MESS_SEKUNDEN, abbruch=None, protokoll=None):
    """Erreichbare Bandbreite in Bytes/s — `0.0`, wenn sie sich nicht messen liess.

    Gemessen wird über `MESS_VERBINDUNGEN` gleichzeitige Ströme und **erst nach
    einem Anlauf**. Beides ist nötig, um die Leitung und nicht den
    Verbindungsaufbau zu messen:

      * Ein einzelner TCP-Strom beginnt mit einem kleinen Sendefenster, das erst
        mit jeder Bestätigung wächst. Auf einer schnellen Leitung mit spürbarer
        Laufzeit ist er deshalb nach oben gedeckelt, lange bevor die Leitung es
        ist.
      * Handschlag und Slow-Start fallen in die erste Sekunde. Wer sie
        mitzählt, misst den Start und nicht die Fahrt.

    Das Messfenster endet vorzeitig, sobald genug Daten durch sind — auf einer
    schnellen Leitung kostet der Test damit gut hundert Megabyte statt einem
    halben Gigabyte.
    """
    ziel = MESS_URL.format(bytes=MESS_BYTES)
    zaehler = _Zaehler()
    stop = threading.Event()

    faeden = [threading.Thread(target=_saugen, args=(ziel, zaehler, stop),
                               name="bandbreite", daemon=True)
              for _ in range(MESS_VERBINDUNGEN)]
    for faden in faeden:
        faden.start()

    try:
        # Anlauf: läuft mit, zählt aber nicht.
        if abbruch is not None and abbruch.wait(MESS_ANLAUF):
            return 0.0
        if abbruch is None:
            time.sleep(MESS_ANLAUF)

        beginn = time.monotonic()
        stand_vorher = zaehler.stand()
        ende = beginn + sekunden
        while time.monotonic() < ende:
            if abbruch is not None and abbruch.wait(0.1):
                return 0.0
            if abbruch is None:
                time.sleep(0.1)
            if zaehler.stand() - stand_vorher >= MESS_FENSTER_BYTES:
                break

        dauer = time.monotonic() - beginn
        gelesen = zaehler.stand() - stand_vorher
    finally:
        stop.set()
        for faden in faeden:
            faden.join(timeout=2.0)

    # Zu kurz oder zu wenig heisst: die Verbindungen kamen gar nicht zustande.
    # Eine Zahl daraus wäre reines Rauschen.
    if dauer < 0.3 or gelesen < 256 * 1024:
        if protokoll is not None:
            protokoll("Bandbreite nicht messbar — es kamen zu wenige Daten an",
                      "warning")
        return 0.0

    if protokoll is not None:
        protokoll(f"Bandbreite gemessen über {MESS_VERBINDUNGEN} Verbindungen: "
                  f"{gelesen / (1024 * 1024):.0f} MB in {dauer:.1f} s", "info")
    return gelesen / dauer
