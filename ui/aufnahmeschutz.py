"""Fenster aus Bildschirmaufnahmen heraushalten („Stream Proof").

Windows kennt dafür eine eigene Kennzeichnung: ein so markiertes Fenster wird
von der Bildschirmaufnahme übersprungen — bei OBS, Discord, Teams und jedem
Screenshot-Werkzeug, das den üblichen Weg geht. Auf dem eigenen Bildschirm ist
es ganz normal zu sehen; nur in der Aufnahme fehlt es. Passwortverwaltungen
und Bankanwendungen machen das seit Jahren genauso.

Es ist kein Sicherheitsmerkmal, sondern eine Bequemlichkeit: Wer beim Scrapen
streamt oder den Bildschirm teilt, will Adressen, Treffer und das Protokoll
nicht mitsenden. Wer die Aufnahme an der Kennzeichnung vorbei macht — Kamera
auf den Monitor, andere Aufnahmeverfahren —, sieht das Fenster weiterhin.

Dazu kommt die Tarnung des Fenstertitels. Die Kennzeichnung nimmt nur das
Fenster aus dem Bild — sein Eintrag in der Taskleiste, im Alt-Tab und in der
Fensterliste von OBS oder Discord bleibt stehen und nennt weiterhin den Namen
der App. Solange der Schutz gilt, tritt deshalb ein harmloser Titel an die
Stelle des echten; beim Abschalten kommt der echte zurück.

Ausserhalb von Windows passiert nichts. Das ist kein Fehler, sondern schlicht
das Ende dessen, was das System hergibt; die Oberfläche sagt das auch so.
"""

import sys

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QWidget

from .widgets import IconButton

WDA_NONE = 0x00
WDA_EXCLUDEFROMCAPTURE = 0x11       # ab Windows 10 (2004); davor gibt es nur Schwarzbild

TARNTITEL = "None of your business"     # der Ersatztitel, solange keiner gesetzt ist


def verfuegbar():
    """Kann dieses System Fenster aus der Aufnahme nehmen?"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return hasattr(ctypes.windll.user32, "SetWindowDisplayAffinity")
    except Exception:
        return False


def _hwnd(fenster):
    """Das Systemfenster — oder None, wenn es noch gar keines gibt.

    `winId()` würde eines erzwingen. Für ein Fenster, das nie gezeigt wurde,
    wäre das eine unangenehme Nebenwirkung einer Einstellung.
    """
    if fenster is None or fenster.windowHandle() is None:
        return None
    kennung = int(fenster.winId())
    return kennung or None


def setzen(fenster, an):
    """Ein Fenster vor der Aufnahme verbergen oder wieder freigeben."""
    kennung = _hwnd(fenster)
    if kennung is None or not verfuegbar():
        return False
    try:
        import ctypes
        import ctypes.wintypes as wt

        u32 = ctypes.windll.user32
        u32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
        u32.SetWindowDisplayAffinity.restype = wt.BOOL
        return bool(u32.SetWindowDisplayAffinity(
            wt.HWND(kennung), wt.DWORD(WDA_EXCLUDEFROMCAPTURE if an else WDA_NONE)))
    except Exception:
        return False


def lesen(fenster):
    """Ist dieses Fenster gerade aus der Aufnahme genommen?"""
    kennung = _hwnd(fenster)
    if kennung is None or not verfuegbar():
        return False
    try:
        import ctypes
        import ctypes.wintypes as wt

        u32 = ctypes.windll.user32
        u32.GetWindowDisplayAffinity.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u32.GetWindowDisplayAffinity.restype = wt.BOOL
        wert = wt.DWORD()
        if not u32.GetWindowDisplayAffinity(wt.HWND(kennung), ctypes.byref(wert)):
            return False
        return wert.value == WDA_EXCLUDEFROMCAPTURE
    except Exception:
        return False


def _titel_setzen(fenster, titel):
    """Titel setzen und dabei vermerken, dass wir es waren.

    Ohne den Vermerk hielte der Wächter die eigene Tarnung für eine Umbenennung
    durch die App und schriebe sie als echten Titel fort — der richtige wäre
    dann verloren.
    """
    fenster._tarn_eigen = True
    try:
        fenster.setWindowTitle(titel)
    finally:
        fenster._tarn_eigen = False


def tarnen(fenster, an, name=""):
    """Den Fenstertitel ersetzen — oder den echten zurückholen.

    Der echte Titel wandert für die Dauer der Tarnung an das Fenster selbst;
    von dort kommt er zurück, sobald der Schutz fällt. Ohne Namen passiert
    nichts, denn ein leerer Titel wäre in der Taskleiste auffälliger als der
    richtige.
    """
    if fenster is None:
        return
    echt = getattr(fenster, "_tarn_echt", None)
    if an and name:
        if echt is None:
            fenster._tarn_echt = fenster.windowTitle()
        if fenster.windowTitle() != name:
            _titel_setzen(fenster, name)
    elif echt is not None:
        _titel_setzen(fenster, echt)
        fenster._tarn_echt = None


class SchutzKnopf(IconButton):
    """Der Schnellschalter für die Kopfzeile eines Fensters.

    Gehört in jedes Fenster, das man einzeln verbergen können soll: gebraucht
    wird er mitten im Stream, und dann will niemand erst in die Einstellungen
    wechseln. Umgelegt meldet er sich über `toggled` — wer ihn einbaut, hängt
    sich dort ein und schreibt die Wahl weg.
    """

    def __init__(self, an=False, parent=None):
        super().__init__("eye-off", parent=parent)
        self.setCheckable(True)
        self.setEnabled(verfuegbar())
        self.setChecked(bool(an))
        self._erzwungen = False
        self.toggled.connect(lambda _an: self._tooltip_nachziehen())
        self._tooltip_nachziehen()

    def stand_setzen(self, an, erzwungen=False):
        """Von aussen nachziehen — ohne eine Rückmeldung auszulösen.

        `erzwungen` heisst: „alle Fenster" ist eingeschaltet und entscheidet
        das hier mit. Der Schalter wird dann gesperrt, statt eine Wahl
        vorzugaukeln, die sofort wieder überschrieben würde.
        """
        self._erzwungen = bool(erzwungen)
        if bool(an) != self.isChecked():
            self.blockSignals(True)
            self.setChecked(bool(an))
            self.blockSignals(False)
        self.setEnabled(verfuegbar() and not self._erzwungen)
        self._tooltip_nachziehen()

    def _tooltip_nachziehen(self):
        if not verfuegbar():
            hinweis = "Aufnahmeschutz gibt es nur unter Windows"
        elif self._erzwungen:
            hinweis = ('Geschützt über „Alle Fenster“ — zu ändern in den '
                       'Einstellungen unter Erscheinungsbild')
        elif self.isChecked():
            hinweis = "Erscheint nicht in Bildschirmaufnahmen — hier sichtbar, im Stream nicht"
        else:
            hinweis = "Aus Bildschirmaufnahmen heraushalten"
        self.setToolTip(hinweis)


class Waechter(QObject):
    """Hält den Schutz auch für Fenster aufrecht, die es noch nicht gibt.

    Zwei Fälle verlangen das. Erstens „alle Fenster": ein Dialog, der erst
    später aufgeht, müsste sonst von Hand nachgetragen werden — und würde
    genau dann vergessen, wenn jemand einen neuen Dialog einbaut. Zweitens
    verliert ein Fenster seine Kennzeichnung, sobald Qt es beim System neu
    anmeldet; das passiert etwa, wenn das Protokoll auf „immer im Vordergrund"
    umgestellt wird. In beiden Fällen kommt ein `Show`-Ereignis, und hier wird
    der Schutz neu gesetzt.
    """

    def __init__(self, richtlinie, tarnname=None, parent=None):
        super().__init__(parent)
        self._richtlinie = richtlinie       # fenster -> bool
        # () -> str: der Ersatztitel, leer heisst „nicht tarnen". Als Aufruf
        # und nicht als Wert, damit eine geänderte Einstellung sofort greift.
        self._tarnname = tarnname or (lambda: "")
        QApplication.instance().installEventFilter(self)

    def abbauen(self):
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

    def eventFilter(self, obj, event):
        if isinstance(obj, QWidget) and obj.isWindow():
            typ = event.type()
            if typ == QEvent.Show:
                self.anwenden(obj)
            elif (typ == QEvent.WindowTitleChange
                    and not getattr(obj, "_tarn_eigen", False)
                    and getattr(obj, "_tarn_echt", None) is not None):
                # Das Fenster hat sich selbst umbenannt — das Videofenster etwa
                # auf den Dateinamen. Der neue Titel ist ab jetzt der echte,
                # nach aussen bleibt die Tarnung darüber liegen.
                obj._tarn_echt = obj.windowTitle()
                tarnen(obj, True, self._tarnname())
        return super().eventFilter(obj, event)

    def anwenden(self, fenster):
        """Schutz und Tarnung eines Fensters auf den aktuellen Stand bringen."""
        an = bool(self._richtlinie(fenster))
        setzen(fenster, an)
        tarnen(fenster, an, self._tarnname())

    def alle_nachziehen(self):
        """Alle offenen Fenster auf den aktuellen Stand bringen."""
        for fenster in QApplication.topLevelWidgets():
            if fenster.isWindow() and fenster.windowHandle() is not None:
                self.anwenden(fenster)
