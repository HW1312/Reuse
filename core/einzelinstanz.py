"""Nur eine Instanz der App gleichzeitig.

Zwei Kopien vertragen sich nicht: sie teilen sich das Browserprofil unter
`~/.reuse/browser`, und Chromium ist auf einen alleinigen Benutzer
ausgelegt. Die zweite Kopie bekommt dessen Plattencache nicht (in der Konsole
als „Unable to move the cache: Zugriff verweigert" zu sehen), arbeitet deshalb
ohne Cache — und schlimmer: beide schreiben in dieselben SQLite-Dateien für
Cookies, Verlauf und Favicons. Dabei können Änderungen verloren gehen.

Deshalb hier ein Riegel über einen benannten lokalen Kanal. Wer als Erster
startet, hört darauf; jeder weitere Start findet ihn besetzt, bittet die
laufende Kopie nach vorn und beendet sich wieder. Nebeneffekt: ein
Doppelklick auf das Symbol öffnet keine zweite Kopie mehr, sondern holt die
vorhandene hervor.

Unter Windows ist der Kanal eine benannte Pipe; sie verschwindet mit dem
Prozess. Ein Absturz hinterlässt also keinen Riegel, der niemandem mehr
gehört.
"""

import getpass
import sys

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtNetwork import QLocalServer, QLocalSocket

FRIST = 400             # Millisekunden für Verbinden und Senden
ANTWORT_FRIST = 2000    # so lange darf die laufende Kopie zum Antworten brauchen
GRUSS = b"zeigdich"
ANTWORT = b"dabin"


def kanalname():
    """Je Benutzer ein eigener Kanal — sonst blockierten sich zwei Konten."""
    try:
        benutzer = getpass.getuser()
    except Exception:
        benutzer = "unbekannt"
    return f"Reuse-{benutzer}"


def _vordergrund_freigeben():
    """Windows bitten, die andere Kopie nach vorn lassen zu dürfen.

    Ohne das darf ein Prozess das Fenster eines anderen nicht in den
    Vordergrund holen — die laufende Kopie würde in der Taskleiste nur blinken.
    `ASFW_ANY` (-1) gibt das Recht für diesen einen Fall frei; wir sind
    ohnehin im Begriff, uns zu beenden.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    except Exception:
        pass


def laeuft_schon(name=None):
    """True, wenn eine *ansprechbare* Instanz läuft. Die wird nach vorn gebeten.

    Es genügt nicht, dass jemand den Kanal hält: ein Prozess, dessen Fenster
    schon zu ist und der beim Beenden hängt, hält ihn auch — und würde jeden
    weiteren Start auf Dauer verhindern. Wer nicht antwortet, gilt deshalb als
    nicht mehr da, und wir starten trotzdem. Ein zweiter Browsercache ist
    lästig; eine App, die sich nicht mehr öffnen lässt, ist schlimmer.

    Setzt eine bestehende `QCoreApplication` voraus — vor dem Aufruf also
    `QApplication(...)` anlegen, aber noch kein Fenster bauen.
    """
    kanal = QLocalSocket()
    try:
        kanal.connectToServer(name or kanalname())
        if not kanal.waitForConnected(FRIST):
            return False

        _vordergrund_freigeben()
        kanal.write(GRUSS)
        if not kanal.waitForBytesWritten(FRIST):
            return False
        if not kanal.waitForReadyRead(ANTWORT_FRIST):
            return False            # hält den Kanal, verarbeitet aber nichts mehr
        return bytes(kanal.readAll().data()).startswith(ANTWORT)
    finally:
        kanal.abort()


class Riegel(QObject):
    """Hört auf den Kanal und holt das Fenster hervor, wenn jemand anklopft."""

    def __init__(self, fenster, name=None, parent=None):
        super().__init__(parent or fenster)
        self.fenster = fenster
        self.name = name or kanalname()
        self.server = QLocalServer(self)
        # Auf Systemen mit Dateisockets (nicht Windows) kann ein Absturz einen
        # verwaisten Eintrag hinterlassen, der das Horchen verhindert.
        QLocalServer.removeServer(self.name)
        self.server.newConnection.connect(self._angeklopft)
        self.server.listen(self.name)
        # Der Kanal wird beim Schliessen des Fensters freigegeben, nicht erst
        # beim Ende des Prozesses. Das Aufräumen danach kann sich hinziehen
        # (Renderbrowser, laufende Scans) — solange darf ein neuer Start nicht
        # abgewiesen werden.
        fenster.installEventFilter(self)

    def horcht(self):
        return self.server.isListening()

    def eventFilter(self, obj, event):
        if obj is self.fenster and event.type() == QEvent.Close:
            self.abbauen()
        return super().eventFilter(obj, event)

    def abbauen(self):
        """Kanal freigeben — ab jetzt darf ein neuer Start durchgehen."""
        if self.server.isListening():
            self.server.close()
        QLocalServer.removeServer(self.name)

    def _angeklopft(self):
        kanal = self.server.nextPendingConnection()
        if kanal is not None:
            kanal.disconnected.connect(kanal.deleteLater)
            # Antworten, bevor das Fenster nach vorn kommt: das Gegenüber
            # wartet darauf, und daran erkennt es, dass hier noch jemand lebt.
            kanal.write(ANTWORT)
            kanal.flush()
        self.nach_vorn()

    def nach_vorn(self):
        """Das vorhandene Fenster zeigen, entminimieren und aktivieren."""
        f = self.fenster
        if f.isMinimized():
            f.showNormal()
        elif not f.isVisible():
            f.show()
        f.setWindowState(f.windowState() & ~Qt.WindowMinimized | Qt.WindowActive)
        f.raise_()
        f.activateWindow()
        self._vordergrund_erzwingen()

    def _vordergrund_erzwingen(self):
        """Unter Windows reicht `activateWindow` nicht immer.

        Die andere Kopie hat uns das Recht dazu gerade freigegeben
        (`AllowSetForegroundWindow`) — genutzt wird es hier.
        """
        if sys.platform != "win32":
            return
        try:
            import ctypes
            import ctypes.wintypes as wt
            ctypes.windll.user32.SetForegroundWindow(wt.HWND(int(self.fenster.winId())))
        except Exception:
            pass
