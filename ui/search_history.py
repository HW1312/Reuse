"""Suchverlauf in der Seitenleiste.

Zeigt die zuletzt abgeschlossenen Lead-Recherchen mit Zeitpunkt, Branche und
Ort. Ein Klick lädt das gespeicherte Ergebnis zurück in die Tabelle, ohne
erneut zu scrapen — das ist der eigentliche Zweck: dieselbe Suche nicht zweimal
laufen lassen.

Eingeklappte Seitenleiste: die Liste verschwindet ganz. Auf 62 Pixeln liesse
sich weder Branche noch Zeit lesbar unterbringen, und ein Symbol je Suche wäre
nicht unterscheidbar.
"""

import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QMenu, QScrollArea, QSizePolicy, QWidget

from core import lead_history

from .widgets import IconButton, Label, hbox, section_label, vbox

SP_1, SP_2 = 4, 8
MAX_SICHTBAR = 12         # mehr wird nicht angezeigt, der Rest bleibt gespeichert
ZEILE_HOCH = 40           # Höhe einer Zeile inkl. Abstand
SICHTFENSTER = 7          # so viele Zeilen ohne Rollen
KOPF_HOCH = 28            # Überschriftzeile „Letzte Suchen" samt Abstand


def zeitform(zeitstempel):
    """"14:32", "gestern 09:15" oder "3. Juli" — je nach Abstand zu heute."""
    try:
        wann = time.localtime(zeitstempel)
    except (TypeError, ValueError, OSError):
        return ""
    heute = time.localtime()
    tag = time.strftime("%Y%m%d", wann)
    if tag == time.strftime("%Y%m%d", heute):
        return time.strftime("%H:%M", wann)
    gestern = time.localtime(time.time() - 86400)
    if tag == time.strftime("%Y%m%d", gestern):
        return "gestern " + time.strftime("%H:%M", wann)
    if wann.tm_year == heute.tm_year:
        return time.strftime("%d.%m.", wann) + " " + time.strftime("%H:%M", wann)
    return time.strftime("%d.%m.%Y", wann)


class SearchRow(QFrame):
    """Eine gespeicherte Suche: Branche · Ort, darunter Zeit und Trefferzahl."""

    geklickt = Signal(str)
    entfernen = Signal(str)

    def __init__(self, kopf, parent=None):
        super().__init__(parent)
        self.kopf = kopf
        self.eintrag_id = kopf.get("id", "")
        self.setObjectName("searchRow")
        self.setMinimumHeight(ZEILE_HOCH - 4)
        self.setCursor(Qt.PointingHandCursor)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

        lay = vbox(self, margins=(SP_2, 5, SP_2, 5), spacing=0)
        titel = f"{kopf.get('query', '?')} · {kopf.get('location', '')}".strip(" ·")
        self._titel_voll = titel
        self.lbl_titel = Label(titel)
        self.lbl_titel.setObjectName("searchRowTitle")
        self.lbl_titel.setWordWrap(False)
        self.lbl_titel.setMinimumWidth(10)      # sonst diktiert der Text die Breite
        lay.addWidget(self.lbl_titel)

        teile = [zeitform(kopf.get("zeit")), f"{kopf.get('anzahl', 0)} Firmen"]
        self.lbl_meta = Label(" · ".join(x for x in teile if x))
        self.lbl_meta.setObjectName("searchRowMeta")
        lay.addWidget(self.lbl_meta)

        self.setToolTip(
            f"{titel}\n{zeitform(kopf.get('zeit'))} · {kopf.get('anzahl', 0)} Firmen\n"
            f"{kopf.get('mit_telefon', 0)} mit Telefon · {kopf.get('mit_email', 0)} mit E-Mail · "
            f"{kopf.get('mit_bewertung', 0)} mit Bewertung\n\n"
            "Klicken lädt dieses Ergebnis · Rechtsklick zum Löschen")

    def resizeEvent(self, event):
        # Qt kürzt von sich aus nicht, sondern schneidet hart ab. „Zahnarzt ·
        # Zürick" sähe aus wie ein Tippfehler — mit Auslassungspunkten nicht.
        super().resizeEvent(event)
        breite = max(20, self.lbl_titel.width())
        self.lbl_titel.setText(
            self.lbl_titel.fontMetrics().elidedText(self._titel_voll, Qt.ElideRight, breite))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.geklickt.emit(self.eintrag_id)
        super().mouseReleaseEvent(event)

    def _menu(self, pos):
        menu = QMenu(self)
        menu.addAction("Ergebnis laden", lambda: self.geklickt.emit(self.eintrag_id))
        menu.addSeparator()
        menu.addAction("Aus dem Verlauf löschen", lambda: self.entfernen.emit(self.eintrag_id))
        menu.exec(self.mapToGlobal(pos))

    def apply_palette(self, colors):
        pass


class SearchHistoryList(QWidget):
    """Abschnitt „Letzte Suchen" samt Kopfzeile und Leerhinweis."""

    laden_gewuenscht = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        # Dehnbar mit Obergrenze: bei viel Platz zeigt die Liste alle Zeilen,
        # bei wenig schrumpft sie und rollt — statt die Navigation zu verdrängen.
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self._rows = []
        self._lay = vbox(self, margins=(0, 0, 0, 0), spacing=SP_1)

        kopf = hbox(spacing=SP_2)
        self.lbl_section = section_label("Letzte Suchen")
        kopf.addWidget(self.lbl_section)
        kopf.addStretch(1)
        self.btn_clear = IconButton("trash", "Ganzen Suchverlauf löschen", size=14,
                                    on_click=self._alles_loeschen)
        self.btn_clear.setObjectName("sidebarToggle")
        kopf.addWidget(self.btn_clear)
        self._lay.addLayout(kopf)

        self.lbl_leer = Label("Noch keine Suche gespeichert.", role="hint")
        self.lbl_leer.setWordWrap(True)
        self._lay.addWidget(self.lbl_leer)

        # Ohne Rollbereich quetscht Qt bei knapper Fensterhöhe genau diesen
        # Block zusammen — dann bleibt von der Liste nur die Überschrift übrig.
        self._inhalt = QWidget()
        self._liste = vbox(self._inhalt, spacing=1)
        # Fester Abstandhalter am Ende: sonst verteilt das Layout wenige Zeilen
        # über die ganze Höhe des Rollbereichs, statt sie oben zu stapeln.
        self._liste.addStretch(1)
        self._roll = QScrollArea()
        self._roll.setObjectName("searchScroll")
        self._roll.setWidget(self._inhalt)
        self._roll.setWidgetResizable(True)
        self._roll.setFrameShape(QFrame.NoFrame)
        self._roll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._roll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._roll.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self._roll.setMinimumHeight(2 * ZEILE_HOCH)
        # Kein Abstandhalter darunter: die Obergrenze des ganzen Blocks (siehe
        # refresh) verhindert schon, dass mehr Höhe ankommt als der
        # Rollbereich annehmen darf.
        self._lay.addWidget(self._roll, 10)

    def refresh(self):
        for row in self._rows:
            self._liste.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        self._rows = []

        eintraege = lead_history.liste()[:MAX_SICHTBAR]
        for kopf in eintraege:
            row = SearchRow(kopf, self._inhalt)
            row.geklickt.connect(self.laden_gewuenscht)
            row.entfernen.connect(self._einen_loeschen)
            self._liste.insertWidget(self._liste.count() - 1, row)   # vor dem Abstandhalter
            self._rows.append(row)
            row.show()

        self.lbl_leer.setVisible(not eintraege)
        self.btn_clear.setVisible(bool(eintraege))
        self._roll.setVisible(bool(eintraege))

        sichtbar = min(len(eintraege), SICHTFENSTER)
        self._roll.setMaximumHeight(sichtbar * ZEILE_HOCH)
        # Auch der ganze Block wird gedeckelt. Sonst weist ihm die Seitenleiste
        # mehr Höhe zu, als der Rollbereich annehmen darf — der Überschuss
        # bliebe als Lücke unter der Überschrift stehen.
        self.setMaximumHeight(KOPF_HOCH + sichtbar * ZEILE_HOCH if eintraege else KOPF_HOCH + 40)

    def _einen_loeschen(self, eintrag_id):
        lead_history.loeschen(eintrag_id)
        self.refresh()

    def _alles_loeschen(self):
        lead_history.alles_loeschen()
        self.refresh()

    def apply_palette(self, colors):
        for row in self._rows:
            row.apply_palette(colors)
