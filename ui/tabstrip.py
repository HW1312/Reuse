"""Chrome-artige Tableiste.

QTabWidget legt die Leiste zwangsläufig direkt über den Inhalt. Chrome hat die
Tabs aber ganz oben und die Werkzeugleiste darunter. Deshalb sind Leiste und
Inhalts-Stapel hier getrennt — die Klasse bietet nach aussen trotzdem die
gewohnten QTabWidget-Methoden, damit der Browser-Code schlank bleibt.
"""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QStackedWidget, QTabBar, QWidget

from . import icons
from .rahmen import Griffleiste
from .theme import SP_1, SP_2
from .widgets import GhostIconButton, IconButton, hbox, vbox


class TabCloseButton(IconButton):
    """Nur das × selbst — ohne sichtbare Fläche dahinter.

    Beim Zeigen färbt sich das Zeichen rot statt einen Kasten zu bekommen;
    die Icon-Button-Optik räumt das QSS unter `#tabClose` ab.
    """

    def __init__(self, parent=None):
        super().__init__("x", "Tab schliessen", parent=parent, size=13)
        self.setObjectName("tabClose")
        self.setFixedSize(QSize(20, 20))
        self._refresh_icon()

    def _refresh_icon(self):
        c = getattr(self, "_colors", None) or {}
        farbe = (c.get("danger", "#f0655a") if self.underMouse()
                 else c.get("text_muted", "#8b99ad"))
        # Etwas dickerer Strich als beim Standard-Icon: in dieser Grösse wirkt
        # das × sonst dünn und franst aus.
        self.setIcon(icons.icon("x", farbe, self._icon_size, 2.4))

    def enterEvent(self, event):
        super().enterEvent(event)
        self._refresh_icon()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._refresh_icon()


class WindowCloseButton(GhostIconButton):
    """Fenster-Schliessen: beim Zeigen rot — wie man es vom Systemrahmen kennt."""

    def _refresh_icon(self):
        c = getattr(self, "_colors", None)
        if not c or not self._icon_name:
            return
        farbe = (c["danger"] if (self.underMouse() or self.isDown())
                 else c["text_muted"])
        self.setIcon(icons.icon(self._icon_name, farbe, self._icon_size))


class ChromeTabBar(QTabBar):
    """Tableiste mit Chrome-Verhalten: mittlere Maustaste schliesst einen Tab."""

    close_requested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setMovable(True)
        self.setElideMode(Qt.ElideRight)
        self.setUsesScrollButtons(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setIconSize(QSize(15, 15))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MiddleButton:
            index = self.tabAt(event.position().toPoint())
            if index >= 0:
                self.close_requested.emit(index)
                return
        super().mouseReleaseEvent(event)

    def tabSizeHint(self, index):
        size = super().tabSizeHint(index)
        # Chrome hält Tabs gleich breit, bis es eng wird.
        return QSize(max(size.width(), 150), 34)


class ChromeTabs(QWidget):
    """Tableiste oben, Inhalt unten — dazwischen passt die Werkzeugleiste."""

    currentChanged = Signal(int)
    tabCloseRequested = Signal(int)
    newTabRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        # Die freie Fläche rechts neben den Tabs zieht das Fenster — genau wie
        # in Chrome. Nötig wird das auf der Browser-Seite: dort ist die
        # Kopfzeile der App ausgeblendet, und ohne diese Fläche liesse sich
        # das rahmenlose Fenster gar nicht mehr verschieben. Tabs und Knöpfe
        # sind Kinder und bekommen ihre Klicks wie gehabt zuerst.
        self._strip = Griffleiste("tabStrip")
        self._strip.setFixedHeight(40)

        # Oben kein Rand: die Fensterknöpfe sollen höher sitzen als die Tabs —
        # die Tableiste selbst wird unten bündig angeschlagen, damit der
        # aktive Tab weiterhin in die Werkzeugleiste „hineinwächst".
        strip_layout = hbox(self._strip, margins=(SP_2, 0, SP_2, 0), spacing=SP_1)

        self.bar = ChromeTabBar()
        self.bar.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.bar.currentChanged.connect(self.currentChanged.emit)
        self.bar.close_requested.connect(self.tabCloseRequested.emit)
        self.bar.tabMoved.connect(self._on_tab_moved)
        strip_layout.addWidget(self.bar, 0, Qt.AlignBottom)

        self.btn_new = GhostIconButton("plus", "Neuer Tab  (Strg+T)", size=14,
                                       on_click=self.newTabRequested.emit)
        self.btn_new.setObjectName("newTabButton")
        strip_layout.addWidget(self.btn_new, 0, Qt.AlignVCenter)
        strip_layout.addStretch(1)

        # Fensterknöpfe rechts: auf der Browser-Seite ist die App-Kopfzeile
        # ausgeblendet — Minimieren, Vollbild und Schliessen gehören trotzdem
        # dorthin, wo sie ohne Systemrahmen immer sitzen. Sie hängen oben an,
        # nicht in der Mitte: die Leiste ist knapp, und Fensterknöpfe sitzen
        # unter Windows nun mal in der obersten Ecke.
        self.btn_min = GhostIconButton("minus", "Minimieren", size=14,
                                       on_click=lambda: self._fenster().showMinimized())
        self.btn_max = GhostIconButton("maximize", "Vollbild", size=14,
                                       on_click=self._vollbild_umschalten)
        self.btn_close = WindowCloseButton("x", "Schliessen  (Alt+F4)", size=14,
                                           on_click=lambda: self._fenster().close())
        knoepfe = QWidget()
        kl = hbox(knoepfe, margins=(0, 2, 0, 0), spacing=SP_1)
        for knopf in (self.btn_min, self.btn_max, self.btn_close):
            knopf.setObjectName("navIcon")
            kl.addWidget(knopf)
        strip_layout.addWidget(knoepfe, 0, Qt.AlignTop)

        self.stack = QStackedWidget()
        self.bar.currentChanged.connect(self.stack.setCurrentIndex)

    # -- Aufbau ----------------------------------------------------------

    def strip(self):
        """Die Leiste selbst — wird vom Browser ganz oben eingehängt."""
        return self._strip

    def content(self):
        return self.stack

    def _fenster(self):
        """Das App-Fenster — über die Leiste aufgelöst, nicht über `self`.

        ChromeTabs selbst hängt nirgends im Fensterbaum (nur Leiste und
        Inhalts-Stapel werden eingehängt); `self.window()` wäre darum dieses
        elternlose Objekt selbst, und Minimieren/Vollbild/Schliessen liefen
        ins Leere.
        """
        return self._strip.window()

    def _vollbild_umschalten(self):
        umschalten = getattr(self._fenster(), "toggle_maximized", None)
        if umschalten:
            umschalten()

    def set_maximiert(self, maximiert):
        """Symbol des Vollbild-Knopfs dem Fensterzustand nachziehen —
        auch Win+Pfeil und Andocken am Rand maximieren das Fenster."""
        self.btn_max.set_icon_name("restore" if maximiert else "maximize")
        self.btn_max.setToolTip("Verkleinern" if maximiert else "Vollbild")

    # -- QTabWidget-kompatible API ---------------------------------------

    def addTab(self, widget, label):
        index = self.bar.addTab(label)
        self.stack.insertWidget(index, widget)
        return index

    def removeTab(self, index):
        if 0 <= index < self.bar.count():
            widget = self.stack.widget(index)
            self.bar.removeTab(index)
            if widget is not None:
                self.stack.removeWidget(widget)

    def _on_tab_moved(self, from_index, to_index):
        widget = self.stack.widget(from_index)
        if widget is not None:
            self.stack.removeWidget(widget)
            self.stack.insertWidget(to_index, widget)
            self.stack.setCurrentIndex(self.bar.currentIndex())

    def count(self):
        return self.bar.count()

    def widget(self, index):
        return self.stack.widget(index)

    def indexOf(self, widget):
        return self.stack.indexOf(widget)

    def currentIndex(self):
        return self.bar.currentIndex()

    def setCurrentIndex(self, index):
        self.bar.setCurrentIndex(index)
        self.stack.setCurrentIndex(index)

    def currentWidget(self):
        return self.stack.currentWidget()

    def setTabText(self, index, text):
        if 0 <= index < self.bar.count():
            self.bar.setTabText(index, text)

    def setTabIcon(self, index, icon):
        if 0 <= index < self.bar.count():
            self.bar.setTabIcon(index, icon)

    def setTabToolTip(self, index, text):
        if 0 <= index < self.bar.count():
            self.bar.setTabToolTip(index, text)

    def tabBar(self):
        return self.bar
