"""Seite „Diagnose" — was im Hintergrund schiefläuft, wird hier sichtbar.

Drei Sorten Ärger haben eines gemeinsam: man merkt sie erst spät, weil nichts
davon von selbst auffällt.

  * **Stockende Oberfläche.** Die Taktwache (`ui/taktwache.py`) meldet
    Blockaden ins Protokoll, aber dort muss man sie suchen. Hier stehen die
    letzten mit Dauer und Fundstelle.
  * **Liegengebliebene Renderbrowser.** Jeder abgebrochene Lauf kann
    headless-Chrome-Prozesse hinterlassen. Beim Nachsehen fanden sich
    Chromedriver, die seit einunddreissig Stunden auf Befehle warteten, die
    nie kamen — sie belegen still Speicher, und niemand fragt nach ihnen.
  * **Wachsende Zwischenspeicher.** Eine `media_cache.json` von fünfzehn
    Megabyte macht sich nur durch Verzögerungen bemerkbar, nicht durch eine
    Meldung.

**Alles Nachsehen läuft in einem eigenen Faden.** Der Bestand der Prozesse
kostet zwei PowerShell-Aufrufe und damit gut zwei Sekunden; im Zeichen-Thread
wäre ausgerechnet diese Seite die Ursache für das Stocken, das sie anzeigen
soll.
"""

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHeaderView,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from core import prozesse

from .theme import SP_2, SP_3, SP_5
from .widgets import (Abschnitt, Button, Label, MetaRow, frage_ja_nein, hbox,
                      vbox)


def _mb(bytes_):
    if not bytes_:
        return "leer"
    if bytes_ >= 1024 ** 2:
        return f"{bytes_ / 1024 ** 2:.1f} MB"
    return f"{bytes_ / 1024:.0f} KB"


def _alter(sekunden):
    """„vor 3 Stunden" — grob genug, um auf einen Blick zu wirken."""
    sekunden = max(0, int(sekunden or 0))
    if sekunden < 3600:
        return f"{sekunden // 60} min"
    if sekunden < 86400:
        return f"{sekunden // 3600} h"
    return f"{sekunden // 86400} d"


class DiagnosePage(QWidget):
    """Zustand der App — Blockaden, Prozesse, Zwischenspeicher."""

    # Aus dem Nachseh-Faden zurück in die Oberfläche.
    bestand_da = Signal(object)

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._laeuft = False
        self._build()
        self.bestand_da.connect(self._bestand_zeigen)

    # -- Aufbau ---------------------------------------------------------

    def _build(self):
        wurzel = vbox(self, spacing=SP_3)

        kopf = hbox(spacing=SP_2)
        kopf.addStretch(1)
        self.lbl_stand = Label("", role="hint")
        kopf.addWidget(self.lbl_stand)
        kopf.addWidget(Button("Neu einlesen", "rotate-ccw", on_click=self.aktualisieren))
        wurzel.addLayout(kopf)

        seite = QWidget()
        # Grosszügig zwischen den Abschnitten: ohne Kästen ist der Abstand das
        # Einzige, was sie voneinander trennt — an ihm hängt die ganze Gliederung.
        lay = vbox(seite, spacing=SP_5)
        lay.addWidget(self._abschnitt_blockaden())
        lay.addWidget(self._abschnitt_prozesse())
        lay.addWidget(self._abschnitt_speicher())
        lay.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(seite)
        wurzel.addWidget(scroll, 1)

    def _tabelle(self, spalten):
        """Eine Tabelle ohne eigene Fläche — die Streifen tragen die Gliederung."""
        tabelle = QTableWidget(0, len(spalten))
        tabelle.setObjectName("flatTable")
        tabelle.setHorizontalHeaderLabels(spalten)
        tabelle.setFrameShape(QFrame.NoFrame)
        tabelle.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tabelle.setSelectionBehavior(QAbstractItemView.SelectRows)
        tabelle.setAlternatingRowColors(True)
        tabelle.setShowGrid(False)
        tabelle.verticalHeader().setVisible(False)
        tabelle.verticalHeader().setDefaultSectionSize(28)
        return tabelle

    @staticmethod
    def _hoehe_anpassen(tabelle, hoechstens=12):
        """So hoch wie ihr Inhalt — höchstens `hoechstens` Zeilen.

        Ohne Kasten drumherum fällt eine feste Höhe auf: eine Tabelle mit einer
        Zeile und Platz für sechs ist ein Loch in der Seite und kein Abschnitt.
        Mindestens eine Zeile bleibt aber stehen, damit eine leere Tabelle
        nicht auf ihre Überschrift zusammenfällt — dass gerade nichts da ist,
        soll man sehen.
        """
        zeilen = max(1, min(tabelle.rowCount(), hoechstens))
        kopf = tabelle.horizontalHeader().sizeHint().height()
        tabelle.setFixedHeight(
            kopf + zeilen * tabelle.verticalHeader().defaultSectionSize() + 2)

    def _abschnitt_blockaden(self):
        teil = Abschnitt("Stockende Oberfläche", spacing=SP_3)
        teil.add(Label(
            "Wird das Fenster länger als eine halbe Sekunde nicht bedienbar, hält "
            "die Taktwache fest, an welcher Stelle es hing. Eine leere Liste ist "
            "die gute Nachricht.", role="hint", wrap=True))

        self.tab_blockaden = self._tabelle(["Zeit", "Dauer", "Stelle"])
        k = self.tab_blockaden.horizontalHeader()
        k.setSectionResizeMode(0, QHeaderView.Fixed)
        k.setSectionResizeMode(1, QHeaderView.Fixed)
        k.setSectionResizeMode(2, QHeaderView.Stretch)
        self.tab_blockaden.setColumnWidth(0, 90)
        self.tab_blockaden.setColumnWidth(1, 80)
        self._hoehe_anpassen(self.tab_blockaden, 8)
        teil.add(self.tab_blockaden)
        return teil

    def _abschnitt_prozesse(self):
        teil = Abschnitt("Renderbrowser", spacing=SP_3)
        # Der Aufräum-Knopf gehört in die Kopfzeile des Abschnitts: unten rechts
        # unter einer randlosen Liste stünde er im Niemandsland zwischen zwei
        # Abschnitten, und man läse ihn dem falschen zu.
        self.btn_aufraeumen = Button("Reste aufräumen", "trash", variant="danger",
                                     on_click=self._aufraeumen)
        self.btn_aufraeumen.setEnabled(False)
        teil.add_action(self.btn_aufraeumen)

        teil.add(Label(
            "Für JavaScript-Rendering startet die App headless-Chrome. Bricht ein "
            "Lauf hart ab, bleiben Prozesse stehen — über Tage werden daraus "
            "Dutzende, die still Speicher belegen.", role="hint", wrap=True))

        self.row_browser = MetaRow("globe", "Eigene Renderbrowser")
        self.row_ordner = MetaRow("folder", "Profilordner früherer Läufe")
        self.row_treiber = MetaRow("alert", "Verwaiste Chromedriver")
        for r in (self.row_browser, self.row_ordner, self.row_treiber):
            teil.add(r)
        return teil

    def _abschnitt_speicher(self):
        teil = Abschnitt("Zwischenspeicher", spacing=SP_3)
        self.btn_seiten_weg = Button("Ausgewählte Seiten verwerfen", "trash",
                                     on_click=self._seiten_verwerfen)
        self.btn_seiten_weg.setEnabled(False)
        teil.add_action(self.btn_seiten_weg)

        self.row_medien = MetaRow("image", "Medien-Cache")
        self.row_leads = MetaRow("briefcase", "Lead-Cache")
        self.row_dubletten = MetaRow("copy", "Prüfsummen geladener Dateien")
        teil.add(self.row_medien)
        teil.add(self.row_leads)
        teil.add(self.row_dubletten)

        teil.add(Label(
            "Welche Seite wie viel belegt — die grösste steht oben. Eine Seite "
            "wegzuwerfen kostet beim nächsten Aufruf einen neuen Scan, die "
            "gemerkten Auflösungen bleiben davon aber unberührt: die hängen an "
            "der Mediendatei, nicht an der Seite.", role="hint", wrap=True))

        self.tab_seiten = self._tabelle(["Seite", "Treffer", "Belegung", "Alter"])
        self.tab_seiten.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tab_seiten.setWordWrap(False)
        k = self.tab_seiten.horizontalHeader()
        k.setSectionResizeMode(0, QHeaderView.Stretch)
        for spalte, breite in ((1, 80), (2, 100), (3, 90)):
            k.setSectionResizeMode(spalte, QHeaderView.Fixed)
            self.tab_seiten.setColumnWidth(spalte, breite)
        self._hoehe_anpassen(self.tab_seiten)
        self.tab_seiten.itemSelectionChanged.connect(self._seiten_auswahl)
        teil.add(self.tab_seiten)
        return teil

    def _seiten_auswahl(self):
        self.btn_seiten_weg.setEnabled(
            bool(self.tab_seiten.selectionModel().selectedRows()))

    def _seiten_verwerfen(self):
        urls = []
        for index in self.tab_seiten.selectionModel().selectedRows():
            zelle = self.tab_seiten.item(index.row(), 0)
            if zelle is not None:
                urls.append(zelle.data(Qt.UserRole))
        if not urls:
            return
        weg = sum(self.ctx.media_cache.seite_vergessen(u) for u in urls)
        self.ctx.media_cache.speichern()
        self.ctx.log(f"{len(urls)} gemerkte Seite(n) verworfen, {weg} Treffer — "
                     "die Auflösungen bleiben erhalten", "info")
        self.aktualisieren()

    # -- Nachsehen ------------------------------------------------------

    def reload(self):
        """Beim Aufrufen der Seite — wie bei den Einstellungen."""
        self.aktualisieren()

    def aktualisieren(self):
        # Das Billige sofort: es kommt aus dem Speicher und kostet nichts.
        self._blockaden_zeigen()
        self._speicher_zeigen()

        if self._laeuft:
            return
        self._laeuft = True
        self.lbl_stand.setText("Prozesse und Speicher werden gezählt …")

        # Beides im selben Faden: die Prozessabfrage kostet zwei Sekunden, die
        # Seitenübersicht rund hundert Millisekunden. Zusammen wären das im
        # Zeichen-Thread genau die Blockade, die diese Seite melden soll.
        cache = self.ctx.media_cache

        def arbeit():
            daten = {}
            try:
                daten["prozesse"] = prozesse.bestand()
            except Exception:
                daten["prozesse"] = None
            try:
                daten["seiten"] = cache.seiten_uebersicht()
                daten["masse_bytes"] = cache.masse_kennzahl()
            except Exception:
                daten["seiten"] = []
                daten["masse_bytes"] = 0
            self.bestand_da.emit(daten)

        threading.Thread(target=arbeit, name="diagnose", daemon=True).start()

    def _blockaden_zeigen(self):
        wache = getattr(self.ctx, "taktwache", None)
        vorfaelle = list(getattr(wache, "vorfaelle", ()) or ())
        self.tab_blockaden.setRowCount(0)
        for v in reversed(vorfaelle):        # neueste zuerst
            zeile = self.tab_blockaden.rowCount()
            self.tab_blockaden.insertRow(zeile)
            self.tab_blockaden.setItem(zeile, 0, QTableWidgetItem(v.get("zeit", "")))
            dauer = v.get("dauer")
            self.tab_blockaden.setItem(
                zeile, 1, QTableWidgetItem(f"{dauer:.1f} s" if dauer else "läuft"))
            stelle = QTableWidgetItem(v.get("stelle", ""))
            spur = v.get("spur") or []
            if spur:
                stelle.setToolTip("\n".join(spur))
            self.tab_blockaden.setItem(zeile, 2, stelle)
        self._hoehe_anpassen(self.tab_blockaden, 8)

    def _speicher_zeigen(self):
        """Nur die billigen Zahlen — sie stehen ohne Rechnen bereit.

        Die Aufteilung nach Seiten kommt später aus dem Hintergrund-Faden und
        überschreibt diese Zeile dann; bis dahin steht wenigstens etwas da.
        """
        z = self.ctx.media_cache.kennzahlen()
        self.row_medien.set_value(
            f"{z['seiten']} Seiten · {z['masse']} Auflösungen · {_mb(z.get('bytes'))}")
        try:
            lz = self.ctx.lead_cache.kennzahlen()
            self.row_leads.set_value(
                f"{lz.get('firmen', 0)} Firmen · {_mb(lz.get('bytes'))}")
        except Exception:
            # Der Lead-Speicher meldet seine Zahlen vielleicht anders — das ist
            # kein Grund, die ganze Seite nicht zu zeigen.
            self.row_leads.set_value("—")
        dz = self.ctx.dubletten.kennzahlen()
        self.row_dubletten.set_value(
            f"{dz['dateien']} Dateien · {_mb(dz.get('bytes'))}")

    def _bestand_zeigen(self, daten):
        self._laeuft = False
        self.lbl_stand.setText("")
        if not isinstance(daten, dict):
            self.lbl_stand.setText("Abfrage fehlgeschlagen")
            return

        self._seiten_zeigen(daten.get("seiten") or [], daten.get("masse_bytes", 0))

        p = daten.get("prozesse")
        if p is None:
            self.lbl_stand.setText("Prozesse liessen sich nicht abfragen")
            return
        self.row_browser.set_value(str(p["browser"]))
        self.row_ordner.set_value(
            f"{p['fremde_ordner']} fremde · {p['eigene_ordner']} eigene")

        treiber = p["treiber"]
        if treiber:
            aeltester = min(t[1] for t in treiber)
            self.row_treiber.set_value(f"{len(treiber)} — ältester seit {aeltester}")
        else:
            self.row_treiber.set_value("keine")
        self._reste = p
        self.btn_aufraeumen.setEnabled(bool(treiber or p["fremde_ordner"]))

    def _seiten_zeigen(self, zeilen, masse_bytes):
        self.tab_seiten.setUpdatesEnabled(False)
        try:
            self.tab_seiten.setRowCount(0)
            for z in zeilen:
                zeile = self.tab_seiten.rowCount()
                self.tab_seiten.insertRow(zeile)
                adresse = QTableWidgetItem(z["url"])
                adresse.setData(Qt.UserRole, z["url"])
                adresse.setToolTip(z["url"])
                self.tab_seiten.setItem(zeile, 0, adresse)
                self.tab_seiten.setItem(zeile, 1, QTableWidgetItem(str(z["items"])))
                self.tab_seiten.setItem(zeile, 2, QTableWidgetItem(_mb(z["bytes"])))
                self.tab_seiten.setItem(zeile, 3, QTableWidgetItem(_alter(z["alter"])))
        finally:
            self.tab_seiten.setUpdatesEnabled(True)
        self._hoehe_anpassen(self.tab_seiten)
        self._seiten_auswahl()

        # Die Aufteilung dazuschreiben: sie erklärt, warum das Wegwerfen von
        # Seiten die Datei oft kaum kleiner macht.
        seiten_bytes = sum(z["bytes"] for z in zeilen)
        z = self.ctx.media_cache.kennzahlen()
        self.row_medien.set_value(
            f"{z['seiten']} Seiten ({_mb(seiten_bytes)}) · "
            f"{z['masse']} Auflösungen ({_mb(masse_bytes)}) · "
            f"Datei {_mb(z.get('bytes'))}")

    def _aufraeumen(self):
        daten = getattr(self, "_reste", None) or {}
        treiber = daten.get("treiber") or []
        if not frage_ja_nein(
                self, "Reste aufräumen",
                "Liegengebliebene Renderbrowser und Chromedriver beenden?",
                detail=f"{len(treiber)} verwaiste Chromedriver, "
                       f"{daten.get('fremde_ordner', 0)} Profilordner früherer Läufe.\n\n"
                       "Laufende Scans dieser App bleiben unberührt — angefasst wird "
                       "nur, was zu einem beendeten Lauf gehört.",
                ja_text="Aufräumen", nein_text="Abbrechen"):
            return

        self.btn_aufraeumen.setEnabled(False)
        self.lbl_stand.setText("Wird aufgeräumt …")

        cache = self.ctx.media_cache

        def arbeit():
            daten = {}
            try:
                prozesse.treiber_beenden([p for p, _z in treiber])
                prozesse.verwaiste_aufraeumen()
                # Danach den Bestand neu erheben, statt das Ergebnis zu
                # behaupten: Chrome gibt seine Dateien erst kurz nach dem
                # Abschuss frei, und was diesmal nicht wegging, soll auch
                # stehenbleiben.
                daten["prozesse"] = prozesse.bestand()
            except Exception:
                daten["prozesse"] = None
            try:
                daten["seiten"] = cache.seiten_uebersicht()
                daten["masse_bytes"] = cache.masse_kennzahl()
            except Exception:
                daten["seiten"] = []
                daten["masse_bytes"] = 0
            self.bestand_da.emit(daten)

        threading.Thread(target=arbeit, name="diagnose-putz", daemon=True).start()
