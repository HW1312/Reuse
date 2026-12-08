"""Die Sperrmuster verwalten — und nachsehen können, warum etwas fehlt.

Bisher war die Blacklist ein einziges Textfeld: ein Muster je Zeile, mehr
nicht. Bei zwanzig Einträgen geht das. Bei zweihundert ist es eine Wand, in der
sich nichts wiederfinden lässt — und genau daran ist ein Abend draufgegangen:
ein früher gesetztes `*thumb.cdn.beispiel.com*` blendete jede Vorschau einer
ganzen Seite aus, und nichts wies darauf hin.

Drei Dinge beheben das:

  * **Suchen.** Ein Feld über der Liste, das mitfiltert. Wer wissen will, ob
    eine Domäne gesperrt ist, tippt sie ein.
  * **Einzeln wegnehmen.** Mehrfachauswahl und Entfernen-Taste, statt in einem
    Textblock die richtige Zeile zu treffen.
  * **Prüfen.** Ein Feld, in das eine Adresse kommt, und darunter steht, ob sie
    durchkommt — und wenn nicht, welches Muster sie aufhält.

Die Muster bleiben im Format, das sie immer hatten: eine schlichte Liste von
Zeichenketten unter `blacklisted_patterns`. Alles, was sonst damit arbeitet —
der Scanner, der Zwischenspeicher, die Prüfung — bleibt unangetastet. Wann ein
Muster dazukam, steht daneben in `blacklist_meta` und ist rein zusätzlich: ein
Muster ohne Eintrag dort ist kein Fehler, es ist nur älter als diese Ansicht.
"""

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from .theme import SP_2, SP_3
from .widgets import Button, Label, hbox, vbox

META_SCHLUESSEL = "blacklist_meta"


def _alter(zeit):
    """„vor 3 Tagen" — oder ehrlich „unbekannt", wo nichts vermerkt ist."""
    if not zeit:
        return "—"
    sekunden = max(0, int(time.time() - float(zeit)))
    if sekunden < 3600:
        return "gerade eben"
    for grenze, teiler, name in ((86400, 3600, "Stunde"), (30 * 86400, 86400, "Tag")):
        if sekunden < grenze:
            wert = sekunden // teiler
            return f"vor {wert} {name}{'n' if wert != 1 else ''}"
    monate = sekunden // (30 * 86400)
    return f"vor {monate} Monat{'en' if monate != 1 else ''}"


class FilterWerkstatt(QWidget):
    """Liste der Sperrmuster, mit Suche, Mehrfachauswahl und Prüffeld.

    Arbeitet auf einer eigenen Kopie: `laden` nimmt den Stand entgegen,
    `muster` und `meta` geben ihn zurück. Gespeichert wird erst, wenn die
    Einstellungsseite es tut — wie bei jedem anderen Feld dort auch.
    """

    def __init__(self, pruefer_bauen, parent=None):
        """`pruefer_bauen` liefert auf Abruf die Prüfung zum *aktuellen* Stand.

        Als Rückruf, nicht als fertiges Objekt: das Prüffeld soll den Stand
        bewerten, den man gerade zusammenstellt, nicht den zuletzt
        gespeicherten. Wer ein Muster hinzufügt und sofort testet, erwartet,
        dass es zählt.
        """
        super().__init__(parent)
        self._pruefer_bauen = pruefer_bauen
        self._muster = []          # dauerhaft, gilt überall
        self._seiten = {}          # wirt -> Muster, die nur dort gelten
        self._meta = {}
        # Je Tabellenzeile: (muster, wirt oder None). Nötig, weil dasselbe
        # Muster einmal dauerhaft und einmal für eine Seite stehen kann.
        self._zeilen = []
        self._build()

    # -- Aufbau ---------------------------------------------------------

    def _build(self):
        wurzel = vbox(self, spacing=SP_3)

        such_zeile = hbox(spacing=SP_2)
        self.txt_suche = QLineEdit()
        self.txt_suche.setPlaceholderText("Muster durchsuchen … (z. B. cdn)")
        self.txt_suche.setClearButtonEnabled(True)
        self.txt_suche.textChanged.connect(self._filtern)
        such_zeile.addWidget(self.txt_suche, 1)
        self.lbl_anzahl = Label("0 Muster", role="hint")
        such_zeile.addWidget(self.lbl_anzahl)
        wurzel.addLayout(such_zeile)

        self.tabelle = QTableWidget(0, 3)
        self.tabelle.setHorizontalHeaderLabels(["Muster", "Gilt für", "Hinzugefügt"])
        self.tabelle.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabelle.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabelle.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tabelle.setAlternatingRowColors(True)
        self.tabelle.setShowGrid(False)
        self.tabelle.setWordWrap(False)
        self.tabelle.verticalHeader().setVisible(False)
        self.tabelle.verticalHeader().setDefaultSectionSize(30)
        kopf = self.tabelle.horizontalHeader()
        kopf.setSectionResizeMode(0, QHeaderView.Stretch)
        kopf.setSectionResizeMode(1, QHeaderView.Fixed)
        kopf.setSectionResizeMode(2, QHeaderView.Fixed)
        self.tabelle.setColumnWidth(1, 170)
        self.tabelle.setColumnWidth(2, 130)
        self.tabelle.setMinimumHeight(200)
        self.tabelle.itemSelectionChanged.connect(self._auswahl_geaendert)
        wurzel.addWidget(self.tabelle, 1)

        knopf_zeile = hbox(spacing=SP_2)
        self.txt_neu = QLineEdit()
        self.txt_neu.setPlaceholderText("Neues Muster, z. B. *werbung.example*")
        self.txt_neu.returnPressed.connect(self._hinzufuegen)
        knopf_zeile.addWidget(self.txt_neu, 1)
        knopf_zeile.addWidget(Button("Hinzufügen", "plus", on_click=self._hinzufuegen))
        self.btn_weg = Button("Ausgewählte entfernen", "trash", variant="danger",
                              on_click=self._entfernen)
        self.btn_weg.setEnabled(False)
        knopf_zeile.addWidget(self.btn_weg)
        wurzel.addLayout(knopf_zeile)

        # -- Prüffeld ---------------------------------------------------
        wurzel.addWidget(Label("Adresse prüfen", role="metaKey"))
        pruef_zeile = hbox(spacing=SP_2)
        self.txt_pruef = QLineEdit()
        self.txt_pruef.setPlaceholderText(
            "Adresse einfügen — kommt sie durch die Filter?")
        self.txt_pruef.setClearButtonEnabled(True)
        self.txt_pruef.textChanged.connect(self._pruefen)
        pruef_zeile.addWidget(self.txt_pruef, 1)
        wurzel.addLayout(pruef_zeile)
        self.lbl_urteil = Label("", role="hint", wrap=True)
        wurzel.addWidget(self.lbl_urteil)

    # -- Stand laden und abgeben ----------------------------------------

    def laden(self, muster, seiten, meta):
        self._muster = [m for m in (muster or []) if m]
        self._seiten = {w: [m for m in (liste or []) if m]
                        for w, liste in (seiten or {}).items() if w}
        self._meta = dict(meta or {})
        self._fuellen()
        self._pruefen()

    def muster(self):
        return list(self._muster)

    def seiten(self):
        """Seiten-Muster — leere Einträge fallen weg, statt als Rest zu bleiben."""
        return {w: list(liste) for w, liste in self._seiten.items() if liste}

    def meta(self):
        """Nur zu Mustern, die es noch gibt — sonst wächst die Ablage ewig."""
        bekannt = set(self._muster)
        return {k: v for k, v in self._meta.items() if k in bekannt}

    # -- Liste ----------------------------------------------------------

    def _fuellen(self):
        # Erst die dauerhaften, dann die seitenbezogenen: so steht oben, was
        # überall greift, und darunter das Engere.
        self._zeilen = [(m, None) for m in self._muster]
        for wirt in sorted(self._seiten):
            self._zeilen += [(m, wirt) for m in self._seiten[wirt]]

        self.tabelle.setUpdatesEnabled(False)
        try:
            # Einmal auf die volle Zeilenzahl statt `insertRow` je Muster: jedes
            # Einfügen meldet dem Modell eine Strukturänderung, und bei über
            # 8 000 Mustern stand die Oberfläche beim Start dafür eine Sekunde.
            self.tabelle.setRowCount(0)
            self.tabelle.setRowCount(len(self._zeilen))
            for zeile, (m, wirt) in enumerate(self._zeilen):
                self.tabelle.setItem(zeile, 0, QTableWidgetItem(m))

                gilt = QTableWidgetItem("überall" if wirt is None else wirt)
                if wirt is not None:
                    gilt.setToolTip(f"Gilt nur auf {wirt} und darunter — "
                                    "andere Seiten sind nicht betroffen.")
                self.tabelle.setItem(zeile, 1, gilt)

                eintrag = self._meta.get(m) or {}
                zelle = QTableWidgetItem(_alter(eintrag.get("zeit")))
                herkunft = eintrag.get("seite")
                if herkunft:
                    zelle.setToolTip(f"Gesetzt auf: {herkunft}")
                self.tabelle.setItem(zeile, 2, zelle)
        finally:
            self.tabelle.setUpdatesEnabled(True)
        self._filtern()

    def _filtern(self):
        suche = self.txt_suche.text().strip().lower()
        sichtbar = 0
        self.tabelle.setUpdatesEnabled(False)
        try:
            for zeile in range(self.tabelle.rowCount()):
                zelle = self.tabelle.item(zeile, 0)
                zeigen = not suche or (zelle is not None and suche in zelle.text().lower())
                self.tabelle.setRowHidden(zeile, not zeigen)
                sichtbar += zeigen
        finally:
            self.tabelle.setUpdatesEnabled(True)
        gesamt = len(self._zeilen)
        nur_seiten = sum(1 for _m, w in self._zeilen if w is not None)
        text = (f"{gesamt} Muster" if sichtbar == gesamt
                else f"{sichtbar} von {gesamt} Mustern")
        if nur_seiten:
            text += f" · {nur_seiten} nur für einzelne Seiten"
        self.lbl_anzahl.setText(text)

    def _auswahl_geaendert(self):
        self.btn_weg.setEnabled(bool(self.tabelle.selectionModel().selectedRows()))

    def _hinzufuegen(self):
        neu = self.txt_neu.text().strip()
        if not neu:
            return
        if neu in self._muster:
            self.txt_suche.setText(neu)
            self.txt_neu.clear()
            return
        self._muster.append(neu)
        self._meta[neu] = {"zeit": time.time()}
        self.txt_neu.clear()
        self._fuellen()
        self._pruefen()

    def _entfernen(self):
        # Über die Zeilennummer, nicht über den Text: dasselbe Muster kann
        # einmal überall und einmal nur für eine Seite gelten, und dann darf
        # das Entfernen des einen das andere nicht mitnehmen.
        weg = set()
        for index in self.tabelle.selectionModel().selectedRows():
            if 0 <= index.row() < len(self._zeilen):
                weg.add(self._zeilen[index.row()])
        if not weg:
            return

        dauerhaft_weg = {m for m, w in weg if w is None}
        self._muster = [m for m in self._muster if m not in dauerhaft_weg]
        for m, wirt in weg:
            if wirt is not None and wirt in self._seiten:
                self._seiten[wirt] = [x for x in self._seiten[wirt] if x != m]
        self._seiten = {w: liste for w, liste in self._seiten.items() if liste}
        self._fuellen()
        self._pruefen()

    # -- Prüfen ---------------------------------------------------------

    def _pruefen(self):
        adresse = self.txt_pruef.text().strip()
        if not adresse:
            self.lbl_urteil.setText("")
            return
        try:
            blockiert, grund = self._pruefer_bauen()(adresse)
        except Exception as e:
            self.lbl_urteil.setText(f"Prüfung nicht möglich: {e}")
            return
        if blockiert:
            self.lbl_urteil.setText(
                f"Wird ausgeblendet — {grund or 'ein Filter greift'}")
        else:
            self.lbl_urteil.setText("Kommt durch: kein Filter greift bei dieser Adresse.")
