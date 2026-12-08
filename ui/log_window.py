"""Protokoll in einem eigenen Fenster.

Das Protokoll ist standardmässig aus und taucht im Hauptfenster nirgends auf.
Wer es einschaltet (Einstellungen oder Strg+Shift+L), bekommt dieses separate
Fenster — so bleibt der Arbeitsbereich frei.

Das Fenster trägt keinen Systemrahmen (siehe `ui/rahmen.py`). Die Kopfzeile
übernimmt dessen Aufgaben und bringt einen Knopf dazu, den es am Systemrahmen
nicht gibt — „immer im Vordergrund". Genau dafür schaut man beim Scrapen ins
Protokoll: nebenher, während vorne etwas anderes läuft.
"""

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QWidget

from core import protokoll

from . import aufnahmeschutz
from .rahmen import Griffleiste, RahmenlosMixin
from .theme import SP_2, SP_3
from .widgets import Button, IconButton, Label, LogConsole, divider, hbox, vbox


class LogWindow(RahmenlosMixin, QWidget):
    """Eigenständiges Fenster mit der Konsole."""

    closed = Signal()
    topmost_changed = Signal(bool)
    stream_proof_changed = Signal(bool)

    def __init__(self, colors, on_top=False, stream_proof=False, parent=None):
        # Ohne Parent, damit es ein echtes eigenes Fenster ist und nicht
        # zwangsweise über dem Hauptfenster klebt.
        flags = Qt.Window | Qt.FramelessWindowHint
        if on_top:
            flags |= Qt.WindowStaysOnTopHint
        super().__init__(parent, flags)
        self.setObjectName("logWindow")
        self.setWindowTitle("Protokoll — Reuse")
        self.resize(820, 440)
        self.setMinimumSize(420, 220)

        root = vbox(self, margins=(SP_3, SP_3, SP_3, SP_3), spacing=SP_2)
        root.addWidget(self._build_head(on_top, stream_proof))

        self.console = LogConsole()
        root.addWidget(self.console, 1)

        self._lines = 0
        self.apply_palette(colors)
        # Die Konsole sitzt hinter den Rändern des Layouts — die Kanten gehören
        # dem Fenster selbst, weitere Flächen sind nicht anzumelden.
        self.rahmen_einrichten()

    def _build_head(self, on_top, stream_proof):
        kopf = Griffleiste("logHeader", parent=self)
        head = hbox(kopf, spacing=SP_2)
        head.addWidget(Label("Protokoll", role="cardTitle"))
        self.lbl_count = Label("0 Zeilen", role="hint")
        head.addWidget(self.lbl_count)
        head.addStretch(1)

        head.addWidget(Button("Kopieren", "copy", variant="ghost", on_click=self._copy))
        # Das Fenster zeigt nur, was seit dem Start durchlief; die Datei hat
        # zusätzlich alles von FFmpeg, Chromium und Qt. Genau die will man
        # weiterreichen, wenn etwas klemmt.
        self.btn_datei = Button("Logdatei", "clock", variant="ghost",
                                on_click=self._open_logfile)
        self.btn_datei.setToolTip(f"Laufprotokoll dieses Starts öffnen:\n{protokoll.pfad()}")
        head.addWidget(self.btn_datei)
        head.addWidget(Button("Leeren", "trash", variant="ghost", on_click=self.clear))

        self.btn_schutz = aufnahmeschutz.SchutzKnopf(stream_proof)
        self.btn_schutz.toggled.connect(self.stream_proof_changed)
        head.addWidget(self.btn_schutz)

        # Ab hier steht, was sonst der Systemrahmen trüge.
        head.addWidget(divider(vertical=True))

        self.btn_pin = IconButton("pin")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setChecked(bool(on_top))
        self.btn_pin.toggled.connect(self._set_on_top)
        self._sync_pin_tooltip()
        head.addWidget(self.btn_pin)

        head.addWidget(IconButton("minus", "Minimieren", on_click=self.showMinimized))
        self.btn_max = IconButton("maximize", "Vollbild", on_click=self.toggle_maximized)
        head.addWidget(self.btn_max)
        head.addWidget(IconButton("x", "Schliessen", on_click=self.close))
        return kopf

    # ------------------------------------------------------------------
    # Inhalt
    # ------------------------------------------------------------------

    def append(self, timestamp, message, level="info"):
        self.console.append_line(timestamp, message, level)
        self._lines += 1
        self.lbl_count.setText(f"{self._lines} Zeile" + ("" if self._lines == 1 else "n"))

    def fill(self, entries):
        """Zeigt beim Öffnen, was vorher schon passiert ist."""
        self.console.clear()
        self._lines = 0
        for timestamp, message, level in entries:
            self.append(timestamp, message, level)

    def clear(self):
        self.console.clear()
        self._lines = 0
        self.lbl_count.setText("0 Zeilen")

    def _copy(self):
        QGuiApplication.clipboard().setText(self.console.toPlainText())

    def _open_logfile(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(protokoll.pfad())))

    def apply_palette(self, c):
        # Die Flächenfarbe kommt aus dem globalen Stylesheet (#logWindow) —
        # ein eigenes setStyleSheet hier würde alle Kinder mit übermalen.
        self.rahmen_flaeche_faerben(c["bg"])
        self.console.apply_palette(c)
        for child in self.findChildren(Button):
            child.apply_palette(c)

    # ------------------------------------------------------------------
    # Fensterknöpfe
    # ------------------------------------------------------------------

    def is_on_top(self):
        return bool(self.windowFlags() & Qt.WindowStaysOnTopHint)

    def _set_on_top(self, an):
        """„Immer im Vordergrund" umlegen.

        Ein geänderter Fensterhinweis lässt Qt das Fenster beim System neu
        anmelden; es verschwindet dabei und muss erneut gezeigt werden. Die
        Lage wird vorher festgehalten, damit es nicht wandert.
        """
        an = bool(an)
        if an == self.is_on_top():
            return
        lage = self.geometry()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, an)
        self.setGeometry(lage)
        self.show()
        self._sync_pin_tooltip()
        self.topmost_changed.emit(an)

    def _sync_pin_tooltip(self):
        self.btn_pin.setToolTip("Immer im Vordergrund — an" if self.btn_pin.isChecked()
                                else "Immer im Vordergrund")

    def _maximiert_geaendert(self, maximiert):
        self.btn_max.set_icon_name("restore" if maximiert else "maximize")
        self.btn_max.setToolTip("Verkleinern" if maximiert else "Vollbild")
        # Im Vollbild gibt es keine Ecke mehr zu runden.
        self.setProperty("maximiert", "true" if maximiert else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def closeEvent(self, event):
        self.rahmen_abbauen()
        self.closed.emit()
        super().closeEvent(event)
