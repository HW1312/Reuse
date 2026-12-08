"""Laufprotokoll — eine Datei je Programmstart.

Wozu: Fehler zeigen sich beim Benutzer, nicht beim Entwickeln. Ohne Mitschrift
bleibt davon nur „es hat nicht geklappt". Diese Datei sammelt alles, was
während eines Laufs schiefgehen kann, an einer Stelle — zum Weiterreichen
genügt dann das Anhängen einer Datei.

Mitgeschrieben wird aus vier Quellen, und die vierte ist der eigentliche Grund
für den Aufwand hier:

  * **Die App selbst** — jede Zeile, die auch im Protokollfenster steht.
  * **`logging`** — was Bibliotheken über den Standardweg melden.
  * **Abstürze** — unbehandelte Ausnahmen, im Hauptfaden wie in jedem Thread.
  * **Kanal 2 des Prozesses.** FFmpeg (hinter Qt Multimedia), Chromium und
    OpenSSL schreiben ihre Meldungen nicht über Python, sondern direkt auf den
    Dateikanal. `sys.stderr` zu ersetzen sähe davon nichts — genau dort stehen
    aber die interessanten Zeilen, wenn ein Video klemmt. Deshalb wird der
    Kanal selbst umgelegt (siehe `_stderr_umleiten`).

Zwei Stufen beim Start, und das mit Absicht: `vorbereiten()` hängt sich nur
ein und sammelt im Speicher, `festschreiben()` legt die Datei an. Dazwischen
liegt die Prüfung auf eine zweite Instanz — die sich gleich wieder beendet und
dabei sonst das Protokoll der laufenden Kopie überschriebe.
"""

import atexit
import hashlib
import logging
import os
import re
import sys
import threading
import time
import traceback

from .paths import data_dir
from .version import APP_NAME, APP_VERSION

DATEI = "protokoll.log"

# So viele Zeilen werden vor `festschreiben()` gepuffert. Reicht für alles, was
# beim Start anfällt; bei einer zweiten Instanz wird der Puffer nie geschrieben
# und darf nicht unbegrenzt wachsen.
PUFFER_MAX = 2000

# Nach so vielen Bytes ohne Zeilenumbruch wird ein Bruchstück von Kanal 2 auch
# ohne Umbruch weggeschrieben. Ein Programm, das nie umbricht, soll uns nicht
# den Speicher füllen.
BRUCHSTUECK_MAX = 64 * 1024

_datei = None               # offener Handle, sobald festgeschrieben wurde
_puffer = []                # (Zeitstempel, Quelle, Stufe, Text) vor dem Öffnen
_sperre = threading.RLock()
_echt_stderr = None         # Kanal 2 von vorher — die Konsole soll nichts verlieren
_eingehaengt = False


def pfad():
    """Wo das Protokoll liegt."""
    return data_dir() / DATEI


# ----------------------------------------------------------------------
# Zensur
# ----------------------------------------------------------------------
#
# Das Protokoll ist zum Weitergeben gedacht — und dabei geht niemanden etwas an,
# welche Seiten hier durchsucht werden. Adressen und Mediendateinamen werden
# deshalb beim Schreiben ersetzt, und zwar an genau einer Stelle: in
# `schreiben()`. So greift es für jede Quelle gleichermassen, auch für die
# Zeilen aus FFmpeg und für Tracebacks, und ein neuer Protokollaufruf
# irgendwo in der App kann nichts mehr durchrutschen lassen.
#
# Ersetzt wird nicht durch ein nacktes „[zensiert]": aus einem Protokoll, in
# dem alles gleich aussieht, ist nichts mehr zu lesen. Stattdessen tritt ein
# Kürzel an die Stelle — dieselbe Seite ergibt dasselbe Kürzel, verschiedene
# Seiten verschiedene. Damit bleibt nachvollziehbar, was zusammengehört, ohne
# dass hervorginge, worum es sich handelt. Die Dateiendung bleibt stehen; sie
# verrät nichts und ist beim Suchen nach einem Fehler oft das Erste, was zählt.

MEDIEN_ENDUNGEN = (
    "mp4|m4v|mov|webm|mkv|avi|flv|wmv|ts|m3u8|mpd|"
    "jpg|jpeg|png|gif|webp|avif|bmp|tif|tiff|svg|heic|ico"
)

# Eine einzige Regex mit Alternativen, bewusst nicht mehrere Durchläufe: `sub`
# tastet den Text von links nach rechts ab und sieht das Eingesetzte nicht noch
# einmal an. Sonst würde der Dateiname im schon ersetzten Kürzel erneut treffen.
_ZENSUR = re.compile(
    r'(?P<daten>\bdata:[a-z0-9.+-]*/[^\s"\'<>]{8,})'
    r'|(?P<url>\b[a-z][a-z0-9+.-]*://[^\s"\'<>()\[\]{},]+)'
    r'|(?P<www>\bwww\.[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[^\s"\'<>()\[\]{},]*)?)'
    r'|(?P<datei>[^\s\\/:*?"<>|]+\.(?:' + MEDIEN_ENDUNGEN + r')\b)',
    re.IGNORECASE,
)

# Adresse in Bestandteile: Wirt und Weg. Beide bekommen ein eigenes Kürzel,
# damit im Protokoll noch zu sehen ist, ob zwei Zeilen denselben Server meinen.
_ADRESSE = re.compile(r'^[a-z][a-z0-9+.-]*://([^/?#]*)([^?#]*)', re.IGNORECASE)
_ENDUNG = re.compile(r'\.([a-z0-9]{2,5})$', re.IGNORECASE)

# Satzzeichen unmittelbar hinter einer Adresse gehören zum Satz, nicht zur
# Adresse: „… Seite https://…/jav: timeout" verlöre sonst seinen Doppelpunkt.
SATZZEICHEN = ".,:;!?"


def _kuerzel(text, stellen=6):
    return hashlib.md5(text.encode("utf-8", "replace")).hexdigest()[:stellen]


def _endung_von(weg):
    """Dateiendung aus dem Weg — nie aus dem Wirt.

    Sonst würde aus `https://beispiel.com` ein „.com" als Endung; die Endung
    einer Domäne sagt aber nichts über den Dateityp und wäre obendrein ein
    Stück der Adresse, das hier gerade nicht stehen bleiben soll.
    """
    treffer = _ENDUNG.search(weg.rsplit("/", 1)[-1])
    return f" .{treffer.group(1).lower()}" if treffer else ""


def _ersetzen(treffer):
    roh = treffer.group(0)
    art = treffer.lastgroup

    nachlauf = ""
    while roh and roh[-1] in SATZZEICHEN:
        nachlauf = roh[-1] + nachlauf
        roh = roh[:-1]

    if art == "daten":
        return "[DATEN-URL]" + nachlauf

    if art == "datei":
        return f"[DATEI {_kuerzel(roh)}{_endung_von(roh)}]" + nachlauf

    teile = _ADRESSE.match(roh)
    if teile is None:                       # „www.…" ohne Schema
        wirt, _, weg = roh.partition("/")
        weg = weg.split("?")[0].split("#")[0]
    else:
        wirt, weg = teile.group(1), teile.group(2)
    # Der Fragezeichen-Teil bleibt aussen vor: CDNs hängen dort ein je Abruf
    # neues Token an, und mit ihm bekäme dieselbe Datei jedes Mal ein anderes
    # Kürzel — genau das, was hier nicht passieren soll.
    return f"[URL {_kuerzel(wirt, 4)}/{_kuerzel(weg)}{_endung_von(weg)}]" + nachlauf


def zensieren(text):
    """Adressen und Mediendateinamen durch wiedererkennbare Kürzel ersetzen."""
    return _ZENSUR.sub(_ersetzen, text)


# ----------------------------------------------------------------------
# Schreiben
# ----------------------------------------------------------------------

def schreiben(text, quelle="app", stufe="info"):
    """Eine Meldung ins Protokoll. Mehrzeiliges wird Zeile für Zeile abgelegt."""
    if text is None:
        return
    text = zensieren(str(text).rstrip())
    if not text:
        return
    stempel = time.strftime("%H:%M:%S")
    with _sperre:
        if _datei is None:
            if len(_puffer) < PUFFER_MAX:
                _puffer.append((stempel, quelle, stufe, text))
            return
        _ablegen(stempel, quelle, stufe, text)


def _ablegen(stempel, quelle, stufe, text):
    """Ungeschützt schreiben — der Aufrufer hält die Sperre."""
    kopf = f"{stempel}  {str(stufe).upper():<8} [{quelle}] "
    try:
        for zeile in text.splitlines():
            _datei.write(kopf + zeile + "\n")
        _datei.flush()
    except (OSError, ValueError):
        pass        # ein klemmendes Protokoll darf die App nie aufhalten


def _konsole(text):
    """Auf den ursprünglichen Kanal 2 durchreichen, falls es einen gab."""
    if _echt_stderr is None:
        return
    try:
        os.write(_echt_stderr, (text.rstrip() + "\n").encode("utf-8", "replace"))
    except OSError:
        pass


# ----------------------------------------------------------------------
# Start in zwei Stufen
# ----------------------------------------------------------------------

def vorbereiten():
    """Einhängen, aber noch nichts schreiben.

    Vor der Prüfung auf eine zweite Instanz aufzurufen: was hier anfällt, liegt
    im Speicher und geht mit dem Prozess unter, wenn er sich als Zweitkopie
    wieder beendet.
    """
    global _eingehaengt
    if _eingehaengt:
        return
    _eingehaengt = True
    _stderr_umleiten()
    _logging_anhaengen()
    _abstuerze_fangen()


def festschreiben():
    """Die Datei anlegen — frisch, ohne den Stand des letzten Laufs.

    Erst hier aufzurufen, wenn feststeht, dass dieser Prozess auch wirklich der
    laufende ist. Der Rückgabewert ist der Pfad, auch wenn das Öffnen misslang.
    """
    global _datei
    ziel = pfad()
    with _sperre:
        if _datei is not None:
            return ziel
        try:
            # "w" leert die Datei — genau das ist gewollt: jeder Start beginnt
            # mit einem leeren Blatt, sonst wüsste beim Nachsehen niemand, was
            # von diesem Lauf stammt und was von vorletzter Woche.
            _datei = open(ziel, "w", encoding="utf-8", errors="replace")
        except OSError:
            _datei = None
            return ziel

        for zeile in _kopfzeilen():
            _ablegen(time.strftime("%H:%M:%S"), "start", "info", zeile)
        for stempel, quelle, stufe, text in _puffer:
            _ablegen(stempel, quelle, stufe, text)
        _puffer.clear()

    atexit.register(beenden)
    return ziel


def _kopfzeilen():
    from .paths import is_frozen
    return [
        f"{APP_NAME} {APP_VERSION}",
        f"Start: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Python {sys.version.split()[0]} auf {sys.platform}"
        + (" (gepackt)" if is_frozen() else " (Quellbetrieb)"),
        f"Datenordner: {data_dir()}",
        "-" * 70,
    ]


def beenden():
    """Protokoll abschliessen. Über `atexit` auch beim regulären Ende."""
    global _datei
    with _sperre:
        if _datei is None:
            return
        _ablegen(time.strftime("%H:%M:%S"), "ende", "info", "Programm beendet")
        try:
            _datei.close()
        except (OSError, ValueError):
            pass
        _datei = None


# ----------------------------------------------------------------------
# Quellen
# ----------------------------------------------------------------------

def _stderr_umleiten():
    """Kanal 2 des Prozesses mitlesen — auch das, was aus C-Code kommt.

    FFmpeg meldet beim Abbrechen eines Streams Dinge wie „[tls] Failed to send
    close message" oder „[h264] Invalid NAL unit size". Diese Zeilen entstehen
    tief in einer Bibliothek und gehen an Python vorbei. Der einzige Ort, an
    dem sie zu greifen sind, ist der Dateikanal selbst: er wird auf eine Röhre
    gelegt, ein Faden liest mit und schreibt beides weiter — ins Protokoll und
    auf den ursprünglichen Kanal, damit die Konsole im Quellbetrieb bleibt, wie
    sie war.
    """
    global _echt_stderr
    try:
        lese, schreibe = os.pipe()
    except OSError:
        return

    try:
        _echt_stderr = os.dup(2)
    except OSError:
        # Die gepackte .exe läuft ohne Konsole: Kanal 2 gibt es dort nicht.
        _echt_stderr = None

    try:
        os.dup2(schreibe, 2)
    except OSError:
        os.close(lese)
        os.close(schreibe)
        return
    os.close(schreibe)

    threading.Thread(target=_mitlesen, args=(lese,),
                     name="protokoll-stderr", daemon=True).start()


# Meldungen von FFmpeg (Videoplayer der Vorschau), die nichts bedeuten: der
# Player weicht danach selbst aus und spielt weiter. Im Protokoll sahen sie wie
# Fehler aus und verdeckten die echten.
#
#  * „Failed setup for format d3d11: hwaccel initialisation returned error"
#    — Qt bekommt die Hardware-Dekodierung für dieses Video nicht eingerichtet
#    (bei VP9 häufig) und dekodiert stattdessen auf dem Prozessor.
#  * „Failed to send close message" — die TLS-Verbindung war beim Schliessen
#    schon weg; die Daten waren da längst gelesen.
HARMLOSE_STDERR = (
    b"hwaccel initialisation returned error",
    b"Failed to send close message",
)


def _harmlos(zeile):
    return any(muster in zeile for muster in HARMLOSE_STDERR)


def _mitlesen(lese):
    rest = b""
    while True:
        try:
            brocken = os.read(lese, 8192)
        except OSError:
            break
        if not brocken:
            break
        if _echt_stderr is not None:
            try:
                os.write(_echt_stderr, brocken)
            except OSError:
                pass
        rest += brocken
        *zeilen, rest = rest.split(b"\n")
        if len(rest) > BRUCHSTUECK_MAX:
            zeilen.append(rest)
            rest = b""
        for zeile in zeilen:
            if _harmlos(zeile):
                continue
            schreiben(zeile.decode("utf-8", "replace"), quelle="stderr")


class _LoggingBruecke(logging.Handler):
    """Was Bibliotheken über `logging` melden, landet im selben Protokoll."""

    def emit(self, record):
        try:
            schreiben(self.format(record), quelle=record.name,
                      stufe=record.levelname)
        except Exception:
            pass


def _logging_anhaengen():
    wurzel = logging.getLogger()
    if wurzel.level == logging.NOTSET or wurzel.level > logging.INFO:
        wurzel.setLevel(logging.INFO)
    bruecke = _LoggingBruecke()
    bruecke.setFormatter(logging.Formatter("%(message)s"))
    wurzel.addHandler(bruecke)


def _abstuerze_fangen():
    """Unbehandelte Ausnahmen festhalten — im Hauptfaden wie in Threads.

    Die Standard-Haken werden ersetzt statt ergänzt: sie schreiben nach Kanal
    2, und den lesen wir seit `_stderr_umleiten` selbst mit — jeder Absturz
    stünde sonst zweimal im Protokoll. Auf die Konsole geht es hier direkt,
    an der Röhre vorbei. In der gepackten .exe gibt es ohnehin keine, und dort
    ist dieser Haken die einzige Spur, die ein Absturz hinterlässt.
    """
    def haken(art, wert, spur):
        text = "".join(traceback.format_exception(art, wert, spur))
        schreiben(text, quelle="absturz", stufe="fehler")
        _konsole(text)

    sys.excepthook = haken

    def faden_haken(args):
        name = args.thread.name if args.thread is not None else "?"
        text = "".join(traceback.format_exception(
            args.exc_type, args.exc_value, args.exc_traceback))
        schreiben(text, quelle=f"thread:{name}", stufe="fehler")
        _konsole(text)

    threading.excepthook = faden_haken


def qt_meldungen_fangen():
    """Qt-Warnungen ins Protokoll holen.

    Getrennt vom Rest, weil dafür Qt geladen sein muss — `vorbereiten()` soll
    schon vor dem ersten Qt-Import laufen können.
    """
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    except ImportError:
        return

    stufen = {
        QtMsgType.QtDebugMsg: "debug",
        QtMsgType.QtInfoMsg: "info",
        QtMsgType.QtWarningMsg: "warnung",
        QtMsgType.QtCriticalMsg: "fehler",
        QtMsgType.QtFatalMsg: "fatal",
    }

    def haken(art, kontext, text):
        quelle = getattr(kontext, "category", None) or "qt"
        stufe = stufen.get(art, "info")
        schreiben(text, quelle=quelle, stufe=stufe)
        # Der eigene Haken ersetzt Qts eingebauten — ohne dies bliebe die
        # Konsole stumm, wo sie vorher meldete.
        _konsole(f"[{quelle}] {text}")

    qInstallMessageHandler(haken)
