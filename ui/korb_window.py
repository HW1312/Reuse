"""Der Sammelkorb in einem eigenen Fenster.

Bewusst kein Platz im Hauptfenster: gesammelt wird *während* man im Browser
stöbert, und dabei soll die Seite sichtbar bleiben. Ein Bereich im
Seiten-Stack hiesse, für jeden Blick in den Korb die Seite zu verlassen, auf
der man gerade sammelt — und dorthin zurückzufinden ist genau die Arbeit, die
der Korb einem abnehmen soll.

Deshalb dieselbe Bauart wie das Protokollfenster: eigenständig, rahmenlos,
auf Wunsch im Vordergrund. Man legt etwas hinein, ohne den Blick abzuwenden.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QMenu,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from . import icons
from .rahmen import Griffleiste, RahmenlosMixin
from .theme import SP_2, SP_3
from .widgets import (
    Button,
    IconButton,
    Label,
    divider,
    frage_ja_nein,
    hbox,
    vbox,
)

TYP_NAMEN = {"image": "Bild", "gif": "GIF", "video": "Video"}


class KorbWindow(RahmenlosMixin, QWidget):
    """Zeigt den Korb, lädt ihn herunter oder gibt ihn an die Trefferliste."""

    closed = Signal()
    laden_angefragt = Signal(list)          # Einträge in den Zielordner
    uebernehmen_angefragt = Signal(list)    # Adressen in die Trefferliste
    vorschau_angefragt = Signal(dict)       # ein Eintrag, im Vorschaufenster
    geaendert = Signal()                    # Anzahl hat sich geändert

    def __init__(self, korb, colors, parent=None):
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint)
        self.setObjectName("korbWindow")
        self.setWindowTitle("Sammelkorb — Reuse")
        self.korb = korb
        self.resize(760, 480)
        self.setMinimumSize(460, 280)

        root = vbox(self, margins=(SP_3, SP_3, SP_3, SP_3), spacing=SP_2)
        root.addWidget(self._build_head())
        root.addWidget(self._build_table(), 1)
        root.addWidget(self._build_foot())

        self.apply_palette(colors)
        self.rahmen_einrichten()
        self.auffrischen()

    # -- Aufbau ---------------------------------------------------------

    def _build_head(self):
        kopf = Griffleiste("korbHeader", parent=self)
        head = hbox(kopf, spacing=SP_2)
        head.addWidget(Label("Sammelkorb", role="cardTitle"))
        self.lbl_anzahl = Label("leer", role="hint")
        head.addWidget(self.lbl_anzahl)
        head.addStretch(1)

        self.btn_top = IconButton("pin", "Immer im Vordergrund", size=15)
        self.btn_top.setCheckable(True)
        self.btn_top.clicked.connect(self._top_umschalten)
        head.addWidget(self.btn_top)
        head.addWidget(IconButton("minus", "Schliessen", size=15,
                                  on_click=self.close))
        return kopf

    def _build_table(self):
        self.tabelle = QTableWidget(0, 3)
        self.tabelle.setHorizontalHeaderLabels(["Typ", "Datei", "Von welcher Seite"])
        self.tabelle.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabelle.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabelle.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tabelle.setAlternatingRowColors(True)
        self.tabelle.setShowGrid(False)
        self.tabelle.setWordWrap(False)
        self.tabelle.verticalHeader().setVisible(False)
        self.tabelle.verticalHeader().setDefaultSectionSize(30)
        kopf = self.tabelle.horizontalHeader()
        kopf.setSectionResizeMode(0, QHeaderView.Fixed)
        kopf.setSectionResizeMode(1, QHeaderView.Stretch)
        kopf.setSectionResizeMode(2, QHeaderView.Fixed)
        self.tabelle.setColumnWidth(0, 70)
        self.tabelle.setColumnWidth(2, 230)
        self.tabelle.itemSelectionChanged.connect(self._auswahl_geaendert)
        self.tabelle.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tabelle.customContextMenuRequested.connect(self._kontextmenue)
        self.tabelle.itemDoubleClicked.connect(lambda zelle: self._vorschau(zelle.row()))
        return self.tabelle

    def _build_foot(self):
        fuss = QWidget()
        lay = hbox(fuss, spacing=SP_2)
        self.btn_weg = Button("Auswahl herausnehmen", "trash", on_click=self._entfernen)
        self.btn_weg.setEnabled(False)
        lay.addWidget(self.btn_weg)
        lay.addWidget(Button("Korb leeren", "trash", variant="danger",
                             on_click=self._leeren))
        lay.addStretch(1)
        self.btn_liste = Button("In die Trefferliste", "list",
                                on_click=self._uebernehmen)
        lay.addWidget(self.btn_liste)
        self.btn_laden = Button("Alles herunterladen", "download", variant="primary",
                                on_click=self._laden)
        lay.addWidget(self.btn_laden)
        return fuss

    # -- Inhalt ---------------------------------------------------------

    def auffrischen(self):
        eintraege = self.korb.inhalt()
        self.tabelle.setUpdatesEnabled(False)
        try:
            self.tabelle.setRowCount(0)
            for e in eintraege:
                zeile = self.tabelle.rowCount()
                self.tabelle.insertRow(zeile)
                typ = QTableWidgetItem(TYP_NAMEN.get(e.get("type"), e.get("type") or "?"))
                typ.setData(Qt.UserRole, e["url"])
                self.tabelle.setItem(zeile, 0, typ)
                name = QTableWidgetItem(e.get("filename") or e["url"])
                name.setToolTip(e["url"])
                self.tabelle.setItem(zeile, 1, name)
                self.tabelle.setItem(zeile, 2, QTableWidgetItem(e.get("page") or "—"))
        finally:
            self.tabelle.setUpdatesEnabled(True)

        anzahl = len(eintraege)
        self.lbl_anzahl.setText("leer" if not anzahl else
                                f"{anzahl} Stück" if anzahl != 1 else "1 Stück")
        for knopf in (self.btn_laden, self.btn_liste):
            knopf.setEnabled(bool(anzahl))
        self._auswahl_geaendert()

    def _auswahl_geaendert(self):
        self.btn_weg.setEnabled(bool(self.tabelle.selectionModel().selectedRows()))

    def _gewaehlte_urls(self):
        urls = []
        for index in self.tabelle.selectionModel().selectedRows():
            zelle = self.tabelle.item(index.row(), 0)
            if zelle is not None:
                urls.append(zelle.data(Qt.UserRole))
        return urls

    def _eintrag_in_zeile(self, zeile):
        """Der ganze Eintrag hinter einer Zeile — die Tabelle kennt nur die Adresse."""
        zelle = self.tabelle.item(zeile, 0)
        if zelle is None:
            return None
        url = zelle.data(Qt.UserRole)
        return next((e for e in self.korb.inhalt() if e["url"] == url), None)

    # -- Handlungen -----------------------------------------------------

    def _kontextmenue(self, pos):
        zelle = self.tabelle.itemAt(pos)
        eintrag = self._eintrag_in_zeile(zelle.row()) if zelle is not None else None
        if eintrag is None:
            return
        farbe = (self._colors or {}).get("text_muted", "#8b99ad")
        menu = QMenu(self)
        menu.addAction(icons.icon("eye", farbe, 15), "Vorschau",
                       lambda: self.vorschau_angefragt.emit(eintrag))
        menu.addAction(icons.icon("copy", farbe, 15), "URL kopieren",
                       lambda: QGuiApplication.clipboard().setText(eintrag["url"]))
        menu.addSeparator()
        # Der Rechtsklick hat die Zeile schon mit ausgewählt — herausgenommen
        # wird die Auswahl, wie beim Knopf unten.
        anzahl = len(self.tabelle.selectionModel().selectedRows())
        menu.addAction(icons.icon("trash", farbe, 15),
                       f"{anzahl} herausnehmen" if anzahl > 1 else "Herausnehmen",
                       self._entfernen)
        menu.exec(self.tabelle.viewport().mapToGlobal(pos))

    def _vorschau(self, zeile):
        eintrag = self._eintrag_in_zeile(zeile)
        if eintrag is not None:
            self.vorschau_angefragt.emit(eintrag)

    def _entfernen(self):
        if self.korb.entfernen(self._gewaehlte_urls()):
            self.auffrischen()
            self.geaendert.emit()

    def _leeren(self):
        anzahl = len(self.korb)
        if not anzahl:
            return
        if not frage_ja_nein(self, "Korb leeren",
                             f"Alle {anzahl} Einträge herausnehmen?",
                             detail="Die Dateien selbst sind davon nicht betroffen — "
                                    "der Korb merkt sich nur Adressen.",
                             ja_text="Leeren", nein_text="Abbrechen"):
            return
        self.korb.leeren()
        self.auffrischen()
        self.geaendert.emit()

    def _laden(self):
        eintraege = self.korb.inhalt()
        if eintraege:
            self.laden_angefragt.emit(eintraege)

    def _uebernehmen(self):
        eintraege = self.korb.inhalt()
        if eintraege:
            self.uebernehmen_angefragt.emit([e["url"] for e in eintraege])

    def _top_umschalten(self):
        an = self.btn_top.isChecked()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, an)
        self.show()        # Flag-Wechsel braucht ein erneutes Zeigen

    # -- Fenster --------------------------------------------------------

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)

    def apply_palette(self, c):
        # Wie beim Protokollfenster: die Flächenfarbe kommt aus dem globalen
        # Stylesheet (#korbWindow), ein eigenes setStyleSheet würde alle
        # Kinder mit übermalen.
        self._colors = c
        self.rahmen_flaeche_faerben(c["bg"])
        for child in self.findChildren(Button):
            child.apply_palette(c)
