"""Fenster ohne Systemrahmen.

Wer den Rahmen weglässt, erbt dessen Pflichten: Ziehen, Grösse ändern,
Vollbild per Doppelklick, die Knöpfe oben rechts. Das steht hier einmal und
wird vom Hauptfenster wie vom Protokollfenster benutzt.

Gearbeitet wird durchweg über das Fenstersystem (`startSystemMove`,
`startSystemResize`) statt über selbst gerechnete Koordinaten. Das ist nicht
nur kürzer, es ist auch das einzige, was Andocken am Bildschirmrand, den
Wechsel zwischen Monitoren mit verschiedener Skalierung und ein flüssiges
Ziehen so hinbekommt, wie man es vom System gewohnt ist.
"""

import sys

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QCursor, QPalette
from PySide6.QtWidgets import QApplication, QWidget

RAND = 6            # so nah am Rand wird die Grösse geändert statt geschoben

# Windows 11 rundet Fensterecken auf Wunsch selbst ab.
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWCP_ROUNDSMALL = 3          # der kleine Radius, nicht der volle


def ecken_abrunden(fenster):
    """Ecken leicht abrunden — durch den Fenstermanager, nicht selbst gemalt.

    Windows 11 macht das auf Zuruf, und zwar besser, als wir es könnten: die
    Rundung ist sauber geglättet, sie kostet keine Durchsichtigkeit (die sich
    mit dem eingebauten Chromium ohnehin beisst), und der Schatten, den ein
    rahmenloses Fenster sonst verliert, kommt damit zurück.

    Auf allem anderen passiert schlicht nichts. Runde Ecken sind Zierrat — ein
    Fenster mit eckigen Ecken ist kein Grund, irgendetwas abzubrechen.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        import ctypes.wintypes as wt

        wert = ctypes.c_int(_DWMWCP_ROUNDSMALL)
        ergebnis = ctypes.windll.dwmapi.DwmSetWindowAttribute(
            wt.HWND(int(fenster.winId())),
            ctypes.c_uint(_DWMWA_WINDOW_CORNER_PREFERENCE),
            ctypes.byref(wert), ctypes.sizeof(wert))
        return ergebnis == 0
    except Exception:
        return False

# Welcher Zeiger zu welcher Kante gehört.
_ZEIGER = {
    Qt.LeftEdge: Qt.SizeHorCursor,
    Qt.RightEdge: Qt.SizeHorCursor,
    Qt.TopEdge: Qt.SizeVerCursor,
    Qt.BottomEdge: Qt.SizeVerCursor,
    Qt.LeftEdge | Qt.TopEdge: Qt.SizeFDiagCursor,
    Qt.RightEdge | Qt.BottomEdge: Qt.SizeFDiagCursor,
    Qt.RightEdge | Qt.TopEdge: Qt.SizeBDiagCursor,
    Qt.LeftEdge | Qt.BottomEdge: Qt.SizeBDiagCursor,
}


class Griffleiste(QWidget):
    """Zieh- und Doppelklickfläche — sie vertritt die fehlende Titelleiste.

    Knöpfe darin bekommen ihre Klicks wie gewohnt: Kinder sind beim Verteilen
    der Mausereignisse zuerst dran, hier landet nur, was daneben trifft.
    """

    def __init__(self, objektname="titleBar", vollbild=True, parent=None):
        """`vollbild=False` für Fenster, die im Vollbild keinen Sinn ergeben —
        eine schmale Werkzeugleiste über den ganzen Bildschirm gezogen sieht
        nach einem Versehen aus, nicht nach einer Absicht.

        Das Fenster wird erst beim Ziehen bestimmt, nicht hier: die Leiste
        kann tief in einem Aufbau stecken, der sein Fenster zur Bauzeit noch
        gar nicht kennt — die Tableiste des Browsers etwa.
        """
        super().__init__(parent)
        self.setObjectName(objektname)
        self._vollbild = vollbild

    def mousePressEvent(self, event):
        fenster = self.window()
        if event.button() != Qt.LeftButton or fenster.isMaximized() or fenster.isFullScreen():
            return super().mousePressEvent(event)
        griff = fenster.windowHandle()
        if griff is not None:
            griff.startSystemMove()

    def mouseDoubleClickEvent(self, event):
        umschalten = getattr(self.window(), "toggle_maximized", None)
        if event.button() == Qt.LeftButton and self._vollbild and umschalten:
            umschalten()


class RahmenlosMixin:
    """Ergänzt ein Fenster um alles, was ohne Systemrahmen fehlt.

    Wird vor `QWidget`/`QMainWindow` in die Basisklassen geschrieben, damit
    `eventFilter` von hier greift.
    """

    def rahmen_einrichten(self, kantenflaechen=()):
        """Nach dem Aufbau des Fensters aufrufen.

        `kantenflaechen` sind die Widgets, die bis an den Fensterrand reichen.
        Sie brauchen Mausverfolgung, sonst meldet Qt Bewegungen über ihnen erst
        bei gedrückter Taste — und der Zeiger würde sich an der Kante nicht
        ändern. Nur diese wenigen statt aller Kinder: sonst liefe jede
        Mausbewegung irgendwo in der App durch den Filter hier.
        """
        self._zeiger_aktiv = None
        self.setMouseTracking(True)
        for widget in kantenflaechen:
            widget.setMouseTracking(True)
        QApplication.instance().installEventFilter(self)

    def showEvent(self, event):
        super().showEvent(event)
        # Bei jedem Zeigen neu: ein geänderter Fensterhinweis („immer im
        # Vordergrund") lässt Qt das Fenster beim System neu anmelden, und
        # damit wäre die Rundung wieder weg.
        ecken_abrunden(self)

    def rahmen_flaeche_faerben(self, farbe):
        """Die Ecken in der Fensterfarbe hinterlegen.

        Ein Stylesheet mit `border-radius` lässt die Ecken unbemalt; darunter
        käme sonst das Systemgrau durch. Sichtbar wäre davon höchstens ein
        Zipfel — der Fenstermanager schneidet die Ecken ohnehin weg —, aber
        ein heller Zipfel fiele genau dort auf, wo man hinschaut.
        """
        pal = self.palette()
        pal.setColor(QPalette.Window, QColor(farbe))
        self.setPalette(pal)

    def rahmen_abbauen(self):
        """Beim Schliessen: Filter abmelden und den Zeiger zurückgeben."""
        self._zeiger_setzen(None)
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

    # -- Kanten ---------------------------------------------------------

    def _kanten_bei(self, pos):
        """Welche Kanten liegen unter dem Zeiger? `Qt.Edge(0)`, wenn keine."""
        kanten = Qt.Edge(0)
        if pos.x() <= RAND:
            kanten |= Qt.LeftEdge
        elif pos.x() >= self.width() - RAND:
            kanten |= Qt.RightEdge
        if pos.y() <= RAND:
            kanten |= Qt.TopEdge
        elif pos.y() >= self.height() - RAND:
            kanten |= Qt.BottomEdge
        return kanten

    def _zeiger_setzen(self, kanten):
        """Zeigerform als Aufsatz für die ganze App — sonst gewinnt das Kind.

        Über einem Kind zählt dessen eigene Zeigerform; ein `setCursor` am
        Fenster käme dort nie an. Aufgesetzt wird höchstens einer, und er wird
        zurückgenommen, sobald die Kante verlassen ist — sonst bliebe der
        Pfeil irgendwo in der App als Doppelpfeil stehen.
        """
        zeiger = _ZEIGER.get(kanten) if kanten else None
        if zeiger == self._zeiger_aktiv:
            return
        if self._zeiger_aktiv is not None:
            QApplication.restoreOverrideCursor()
        if zeiger is not None:
            QApplication.setOverrideCursor(QCursor(zeiger))
        self._zeiger_aktiv = zeiger

    def eventFilter(self, obj, event):
        typ = event.type()
        if typ not in (QEvent.MouseMove, QEvent.MouseButtonPress):
            return super().eventFilter(obj, event)

        # Nur Ereignisse aus diesem Fenster gehen uns etwas an. Wandert der
        # Zeiger woandershin, muss ein aufgesetzter Doppelpfeil trotzdem weg.
        gehoert_dazu = (isinstance(obj, QWidget) and obj.window() is self
                        and not self.ist_gross() and self.isVisible())
        if not gehoert_dazu:
            if typ == QEvent.MouseMove:
                self._zeiger_setzen(None)
            return super().eventFilter(obj, event)

        kanten = self._kanten_bei(self.mapFromGlobal(event.globalPosition().toPoint()))
        if typ == QEvent.MouseMove:
            self._zeiger_setzen(kanten)
            return super().eventFilter(obj, event)   # nie verschlucken

        if kanten and event.button() == Qt.LeftButton:
            griff = self.windowHandle()
            if griff is not None:
                griff.startSystemResize(kanten)
                return True
        return super().eventFilter(obj, event)

    def leaveEvent(self, event):
        self._zeiger_setzen(None)
        super().leaveEvent(event)

    # -- Vollbild -------------------------------------------------------

    def ist_gross(self):
        """Maximiert — oder das, was Windows daraus macht.

        Ein Fenster ohne Systemrahmen, das den ganzen Bildschirm bedeckt,
        meldet Windows an Qt als *Vollbild*, nicht als maximiert. Nur nach
        `isMaximized()` zu fragen hiess deshalb: der Knopf hielt das Fenster
        für klein, maximierte beim nächsten Klick ein zweites Mal, und erst
        der dritte Klick holte es zurück.
        """
        return self.isMaximized() or self.isFullScreen()

    def toggle_maximized(self):
        if self.ist_gross():
            self.showNormal()
        else:
            self.showMaximized()

    def changeEvent(self, event):
        """Auch das System maximiert — über Win+Pfeil oder Andocken am Rand.

        Am eigenen Knopf allein zu hängen hiesse: nach einem Andocken zeigte
        das Symbol noch „Vollbild" und der Rahmen läge auf dem Bildschirmrand.
        """
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange and hasattr(self, "_zeiger_aktiv"):
            self._maximiert_geaendert(self.ist_gross())

    def _maximiert_geaendert(self, maximiert):
        """Haken für Unterklassen — Symbol und Rahmen nachziehen."""
