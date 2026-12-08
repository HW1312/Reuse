"""Seite „Einstellungen" — Scan, Filter, Zwischenspeicher, Darstellung.

Eine Seite im Seiten-Stack, kein Dialog: Einstellungen sind kein
Zwischenschritt, sondern ein Ort, an dem man sich aufhält. Als modales Fenster
blockierten sie ausserdem den Rest der App — man konnte nicht nachsehen, was
eine Einstellung eigentlich bewirkt.

Vier Reiter statt einer langen Bahn. Vorher lagen Reichweite, Grössen, Filter,
Speicher und Farben in einem Stapel, durch den man scrollen musste, um
irgendetwas zu finden — und thematisch Verwandtes stand weit auseinander (die
Favicon-Filter unter „Leistung", die Blacklist ganz unten). Jetzt gilt: was
zusammengehört, liegt auf demselben Reiter, und jeder Reiter scrollt für sich.

Geändert wird auf einer Arbeitskopie; erst „Speichern" schreibt nach
config.json. Deshalb gibt es weiterhin „Verwerfen".
"""

import copy
import re
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from core import DEFAULT_BLACKLIST, DEFAULT_SETTINGS, parse_filter_names, save_settings
from core import lead_providers, tempo, lead_score
from core.media_scraper import ist_blockiert
from core.nsfw_server import standard_galerie_pfad

from . import aufnahmeschutz
from core.media_scraper import (PROFIL_SCHLUESSEL, SEITEN_SCHLUESSEL, TIEFE_UNBEGRENZT,
                                tiefe_text)

from .filter_werkstatt import META_SCHLUESSEL, FilterWerkstatt
from .helfer_karte import HelferKarte
from .theme import SP_2, SP_3, SP_4
from .widgets import (
    Badge,
    Button,
    Card,
    Label,
    divider,
    frage_mit_merken,
    hbox,
    vbox,
)


class SettingsPage(QWidget):
    settings_saved = Signal(dict)

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.settings = copy.deepcopy(ctx.settings)
        self._colors = ctx.colors

        self._build()
        self._load(self.settings)

    def reload(self):
        """Beim Aufrufen der Seite den aktuellen Stand übernehmen.

        Nötig, weil manches auch anderswo umgestellt wird — die Seitenleiste
        per `Strg+B`, das Farbschema über den Knopf darunter.
        """
        self.settings = copy.deepcopy(self.ctx.settings)
        self._load(self.settings)
        self._refresh_cache_label()

    # ------------------------------------------------------------------

    def _build(self):
        root = vbox(self, spacing=SP_3)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        # Reiter als reiner Text mit Unterstreichung. Die beiden Namen schalten
        # die entsprechenden Regeln im Stylesheet frei — die Tableiste des
        # Browsers behält dadurch ihr eigenes Aussehen, und die Fläche darunter
        # bleibt der Seitenhintergrund statt eines helleren Kastens.
        self.tabs.setObjectName("textTabPane")
        self.tabs.tabBar().setObjectName("textTabs")
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setCursor(Qt.PointingHandCursor)
        self.tabs.addTab(self._reiter([self._card_reach(), self._card_rendering(),
                                       self._card_profile()]), "Scan")
        self.tabs.addTab(self._reiter([self._card_auto_filter(), self._card_limits(),
                                       self._card_custom_filter()]), "Filter")
        # Eigener Reiter: die Liste lebt von Höhe. Zusammen mit den anderen
        # Filterkarten lag ihr Eingabefeld unter der Kante.
        self.tabs.addTab(self._reiter([self._card_blacklist()], dehnbar=0), "Blacklist")
        self.tabs.addTab(self._reiter([self._card_lead_quellen(),
                                       self._card_lead_anreichern(),
                                       self._card_lead_score()]), "Leads")
        self.tabs.addTab(self._reiter([self._card_cache(), self._card_lead_cache()]),
                         "Zwischenspeicher")
        self.helfer_karte = HelferKarte(self.ctx)
        self.tabs.addTab(self._reiter([self.helfer_karte]), "Helfer")
        self.tabs.addTab(self._reiter([self._card_appearance(), self._card_stream_proof()]),
                         "Erscheinungsbild")
        # Eigener Reiter statt einer Karte unter „Erscheinungsbild": ein
        # Schalter, der einen ganzen Bereich der App ein- und ausblendet,
        # gehört nicht zwischen Farbschema und Fenstertitel.
        self.tabs.addTab(self._reiter([self._card_nsfw()]), "NSFW")
        root.addWidget(self.tabs, 1)

        buttons = hbox(spacing=SP_2)
        self.btn_reset = Button("Standard wiederherstellen", "rotate-ccw", on_click=self._reset)
        buttons.addWidget(self.btn_reset)
        buttons.addStretch(1)
        self.lbl_status = Label("", role="hint")
        buttons.addWidget(self.lbl_status)
        buttons.addWidget(Button("Verwerfen", "rotate-ccw", on_click=self.reload))
        buttons.addWidget(Button("Speichern", "save", variant="primary", on_click=self._save))
        root.addLayout(buttons)

    def _reiter(self, karten, dehnbar=None):
        """Ein Reiter: Karten untereinander, für sich scrollbar.

        `dehnbar` ist der Index der Karte, die den restlichen Platz bekommt —
        die Blacklist etwa, deren Eingabefeld von Höhe lebt. Ohne Angabe stehen
        die Karten oben und der Rest bleibt leer, statt sie auseinanderzuziehen.
        """
        seite = QWidget()
        lay = vbox(seite, margins=(0, SP_3, 0, 0), spacing=SP_3)
        gedehnt = karten[dehnbar] if dehnbar is not None else None
        for karte in karten:
            lay.addWidget(karte, 1 if karte is gedehnt else 0)
        if gedehnt is None:
            lay.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(seite)
        return scroll

    def _spin(self, minimum, maximum, width=88, suffix=""):
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setFixedWidth(width)
        if suffix:
            spin.setSuffix(suffix)
        return spin

    def _labeled(self, layout, text, widget, hint=None):
        row = hbox(spacing=SP_3)
        col = vbox(spacing=1)
        col.addWidget(Label(text))
        if hint:
            # Umbruch ist Pflicht: ohne ihn bestimmt der längste Hinweis die
            # Mindestbreite der ganzen Seite, und die Karten werden rechts
            # abgeschnitten, statt sich dem Fenster anzupassen.
            col.addWidget(Label(hint, role="hint", wrap=True))
        row.addLayout(col, 1)
        row.addWidget(widget, 0, Qt.AlignTop)
        layout.addLayout(row)

    # ------------------------------------------------------------------

    def _card_reach(self):
        card = Card("Reichweite & Tempo", padding=SP_4, spacing=SP_3)
        # Die Stufe unter 1 ist „unbegrenzt" (gespeichert als 0, gezeigt als ∞) —
        # die Obergrenze braucht das Feld nur, weil Qt eine verlangt.
        self.spn_depth = self._spin(TIEFE_UNBEGRENZT, 999)
        self.spn_depth.setSpecialValueText(tiefe_text(TIEFE_UNBEGRENZT))
        self.spn_depth.valueChanged.connect(self._tiefe_tooltip)
        self._tiefe_tooltip(self.spn_depth.value())
        self.spn_threads = self._spin(1, 32)

        self._labeled(card.body_layout, "Scan-Tiefe", self.spn_depth,
                      "1 = nur die angegebene Seite · 2 = zusätzlich alle Unterseiten davon · "
                      "∞ = ohne Grenze (eine Stufe unter 1)")
        self._labeled(card.body_layout, "Parallele Threads", self.spn_threads,
                      "Gilt für Downloads, das Lesen der Auflösungen und die Lead-Recherche. "
                      "Mehr Threads sind schneller, belasten aber das Ziel stärker. "
                      "Wie viele Seiten gleichzeitig gerendert werden, steht darunter")
        return card

    def _tiefe_tooltip(self, wert):
        """Der Tooltip sagt, was die gerade eingestellte Tiefe bedeutet.

        Beim ∞ vor allem das, was man einem Zeichen nicht ansieht: dass die
        Seite nie verlassen wird, und dass es auf Seiten mit endlosen Listen
        kein natürliches Ende gibt.
        """
        if wert <= TIEFE_UNBEGRENZT:
            text = ("∞ — unbegrenzte Scan-Tiefe\n"
                    "Gecrawlt wird Ebene um Ebene weiter, bis keine neuen\n"
                    "Unterseiten mehr auftauchen. Die Seite selbst wird dabei nie\n"
                    "verlassen, und keine Unterseite wird zweimal besucht.\n"
                    "Bei endlosen Listen (Seite 1, 2, 3 …) endet der Scan nicht von\n"
                    "selbst — dann Stopp drücken, Gefundenes bleibt in der Liste.")
        elif wert == 1:
            text = "1 — nur die angegebene Seite\nEine Stufe tiefer: ∞ (unbegrenzt)"
        else:
            text = (f"{wert} — die Seite und ihre Unterseiten bis Ebene {wert}\n"
                    "Unter 1: ∞ (unbegrenzt)")
        self.spn_depth.setToolTip(text)

    def _card_profile(self):
        """Übersicht der gemerkten Scan-Profile.

        Gemerkt und gelöscht wird auf der Medien-Seite, wo man scannt. Hier
        steht, was es überhaupt gibt — ein Profil, das die Tiefe einer Seite
        still verdreifacht und nirgends auftaucht, wäre dieselbe Falle wie ein
        vergessenes Sperrmuster.
        """
        card = Card("Gemerkte Scan-Profile", padding=SP_4, spacing=SP_3)
        card.add(Label(
            'Je Seite können Tiefe, JavaScript-Rendering und Medienarten '
            'abweichen. Angelegt werden Profile über den Knopf „Profil" auf der '
            'Medien-Seite; hier lassen sie sich nachsehen und entfernen.',
            role="hint", wrap=True))

        self.tab_profile = QTableWidget(0, 2)
        self.tab_profile.setHorizontalHeaderLabels(["Seite", "Weicht ab"])
        self.tab_profile.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tab_profile.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tab_profile.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tab_profile.setAlternatingRowColors(True)
        self.tab_profile.setShowGrid(False)
        self.tab_profile.verticalHeader().setVisible(False)
        self.tab_profile.verticalHeader().setDefaultSectionSize(28)
        kopf = self.tab_profile.horizontalHeader()
        kopf.setSectionResizeMode(0, QHeaderView.Fixed)
        kopf.setSectionResizeMode(1, QHeaderView.Stretch)
        self.tab_profile.setColumnWidth(0, 220)
        self.tab_profile.setMinimumHeight(130)
        card.add(self.tab_profile)

        zeile = hbox(spacing=SP_2)
        zeile.addStretch(1)
        zeile.addWidget(Button("Ausgewählte entfernen", "trash",
                               on_click=self._profil_entfernen))
        card.add_layout(zeile)
        return card

    def _profile_zeigen(self, s):
        profile = s.get(PROFIL_SCHLUESSEL) or {}
        self.tab_profile.setRowCount(0)
        for wirt in sorted(profile):
            p = profile[wirt] or {}
            teile = []
            if "depth" in p:
                teile.append(f"Tiefe {tiefe_text(p['depth'])}")
            if "render" in p:
                teile.append("JS an" if p["render"] else "JS aus")
            if p.get("scan_types"):
                teile.append(", ".join(p["scan_types"]))
            zeile = self.tab_profile.rowCount()
            self.tab_profile.insertRow(zeile)
            self.tab_profile.setItem(zeile, 0, QTableWidgetItem(wirt))
            self.tab_profile.setItem(zeile, 1,
                                     QTableWidgetItem(" · ".join(teile) or "—"))

    def _profil_entfernen(self):
        weg = set()
        for index in self.tab_profile.selectionModel().selectedRows():
            zelle = self.tab_profile.item(index.row(), 0)
            if zelle is not None:
                weg.add(zelle.text())
        if not weg:
            return
        profile = dict(self.settings.get(PROFIL_SCHLUESSEL) or {})
        for wirt in weg:
            profile.pop(wirt, None)
        self.settings[PROFIL_SCHLUESSEL] = profile
        self._profile_zeigen(self.settings)

    def _card_rendering(self):
        card = Card("JavaScript-Rendering", padding=SP_4, spacing=SP_3)
        card.add(Label("Gilt nur, wenn auf der Medien-Seite „JavaScript-Rendering“ "
                       "eingeschaltet ist — sonst wird die Seite schlicht abgerufen.",
                       role="hint", wrap=True))

        self.spn_scroll = self._spin(0, 100)
        self._labeled(card.body_layout, "Nachlade-Runden", self.spn_scroll,
                      "So oft wird gescrollt und „Mehr laden“ gedrückt, bevor gelesen "
                      "wird. 0 schaltet das Nachladen ab. Bei Endlos-Feeds bestimmt "
                      "diese Zahl, wo Schluss ist")

        self.spn_page_timeout = self._spin(5, 120, 92, " s")
        self._labeled(card.body_layout, "Zeitgrenze je Seite", self.spn_page_timeout,
                      "Notbremse: So lange darf eine Seite höchstens laden und "
                      "nachladen. Danach wird mit dem gelesen, was bis dahin da ist — "
                      "statt ewig zu warten")

        card.add(divider())

        self.chk_pool = QCheckBox("Mehrere Seiten gleichzeitig rendern")
        card.add(self.chk_pool)
        self.spn_browsers = self._spin(2, 8)
        self._labeled(card.body_layout, "Anzahl Render-Browser", self.spn_browsers,
                      "Gestartet werden sie erst, wenn wirklich mehrere Seiten "
                      "gleichzeitig anstehen")
        card.add(Label(
            "⚠ Nur ab Scan-Tiefe 2 wirksam — eine einzelne Seite baut immer ein Browser "
            "allein auf, dort bringt die Einstellung nichts. Jeder zusätzliche Browser "
            "braucht 200–300 MB Arbeitsspeicher und eigene Rechenzeit, und die Zielseite "
            "bekommt entsprechend mehr Anfragen gleichzeitig. Zu viele für den Rechner, "
            "und jede einzelne Seite wird langsamer statt schneller. Abbrechen dauert "
            "damit auch einen Moment länger. Im Zweifel bei 3 lassen.",
            role="hint", wrap=True))

        card.add(divider())

        self.chk_block_images = QCheckBox(
            "Bilddaten nicht laden  (schneller und sparsamer)")
        card.add(self.chk_block_images)
        card.add(Label("Für den Scan zählen nur die Adressen — die stehen im Seitentext, "
                       "lange bevor ein Bild geladen ist. Sehr wenige Seiten hängen ihr "
                       "Nachladen aber am fertig geladenen Bild und liefern dann weniger. "
                       "Wirkt erst beim nächsten Scan.", role="hint", wrap=True))

        self.chk_block_ads = QCheckBox(
            "Werbung und Tracker nicht laden  (schnellerer Seitenaufbau)")
        card.add(self.chk_block_ads)
        card.add(Label("Der Render-Browser lädt nichts von bekannten Werbe-, Tracker- und "
                       "Mining-Domains — dieselben Listen wie im eingebauten Browser. "
                       "Werbevideos landen dann auch nicht mehr in der Trefferliste. "
                       "Findet eine Seite plötzlich weniger, hier probehalber "
                       "ausschalten.", role="hint", wrap=True))

        card.add(divider())
        self.chk_chrome_tarnung = QCheckBox(
            "HTTP-Abrufe mit Chrome-Fingerabdruck  (weniger Sperren durch Bot-Schutz)")
        card.add(self.chk_chrome_tarnung)
        card.add(Label("Auch ohne Render-Browser baut der Scanner die Verbindung so auf "
                       "wie Chrome. Seiten mit Cloudflare & Co. lehnen ihn dann seltener "
                       "ab. Braucht das Paket curl_cffi — fehlt es, wird wie bisher "
                       "geladen.", role="hint", wrap=True))

        self.chk_pool.toggled.connect(self.spn_browsers.setEnabled)
        return card

    def _card_auto_filter(self):
        card = Card("Automatisch aussortieren", padding=SP_4, spacing=SP_2)
        self.chk_junk = QCheckBox("Favicons, Logos und UI-Icons")
        self.chk_svg = QCheckBox("SVG-Dateien  (Vektorgrafiken: Icons, Logos, Illustrationen)")
        card.add(self.chk_junk)
        card.add(self.chk_svg)
        card.add(Label("Erkannt wird am Dateinamen und am Pfad. Was hier durchfällt, "
                       "taucht in der Trefferliste gar nicht auf.", role="hint", wrap=True))

        card.add(divider())
        self.chk_thumbs = QCheckBox("Vorschaubilder in Originalgrösse auflösen")
        card.add(self.chk_thumbs)
        card.add(Label("Aus foto-150x150.jpg wird foto.jpg — der Scan nimmt dann die "
                       "Originaldatei statt der verkleinerten Vorschau.",
                       role="hint", wrap=True))

        card.add(divider())
        self.chk_webp_gif = QCheckBox("WebP-Dateien als GIFs führen")
        card.add(self.chk_webp_gif)
        card.add(Label("Ob ein WebP animiert ist, steht erst fest, wenn die Datei "
                       "gemessen wurde — bis dahin gilt es als Bild. Auf Seiten, die "
                       "ausschliesslich bewegte WebP zeigen, steht deshalb erst einmal "
                       "die ganze Liste unter „Bilder“. Angehakt zählen sie von Anfang "
                       "an zu den GIFs und landen auch dort im Zielordner. Für den "
                       "Normalfall aus lassen: die meisten WebP im Netz sind Standbilder.",
                       role="hint", wrap=True))

        card.add(divider())
        self.chk_beste_variante = QCheckBox("Nur die grösste Auflösung je Datei listen")
        card.add(self.chk_beste_variante)
        card.add(Label("Viele Seiten hängen dieselbe Datei mehrfach ein: clip_1280.mp4, "
                       "clip_640.mp4, clip_480.mp4. Angehakt steht davon nur clip_1280.mp4 "
                       "in der Liste. Erkannt wird die Grösse am Ende des Dateinamens "
                       "(1280, 720p, 1920x1080, hd) — Dateien ohne solche Angabe bleiben "
                       "immer stehen.", role="hint", wrap=True))
        return card

    def _card_custom_filter(self):
        card = Card("Eigene Dateinamen ausfiltern", padding=SP_4, spacing=SP_3)
        self.chk_custom_names = QCheckBox("Dateien mit diesen Namen überspringen")
        card.add(self.chk_custom_names)
        card.add(Label(
            "Mehrere Namen durch Komma oder Zeilenumbruch trennen. Ein Teilstück genügt: "
            "„banner“ trifft auch banner-2024.jpg. Platzhalter sind erlaubt, "
            "z. B. header-*.png.", role="hint", wrap=True))

        self.txt_custom_names = QPlainTextEdit()
        self.txt_custom_names.setPlaceholderText("banner, header-*.png\nteam-foto")
        self.txt_custom_names.setFixedHeight(96)
        card.add(self.txt_custom_names)

        row = hbox(spacing=SP_2)
        self.lbl_custom_count = Label("0 Namen", role="hint")
        row.addWidget(self.lbl_custom_count)
        row.addStretch(1)
        row.addWidget(Button("Liste leeren", "trash",
                             on_click=lambda: self.txt_custom_names.setPlainText("")))
        card.add_layout(row)

        self.txt_custom_names.textChanged.connect(self._update_custom_count)
        self.chk_custom_names.toggled.connect(self.txt_custom_names.setEnabled)
        return card

    def _update_custom_count(self):
        namen = parse_filter_names(self.txt_custom_names.toPlainText())
        self.lbl_custom_count.setText(f"{len(namen)} Namen" if len(namen) != 1 else "1 Name")

    def _card_limits(self):
        card = Card("Mindestgrössen", padding=SP_4, spacing=SP_3)
        card.add(Label("Kleinere Dateien gelten als Platzhalter und werden in der Vorschau markiert.",
                       role="hint", wrap=True))

        def size_row(title):
            row = hbox(spacing=SP_2)
            row.addWidget(Label(title), 1)
            # Breit genug für den grössten Wert samt Einheit und Knöpfen:
            # „100000 KB" darf nicht angeschnitten werden.
            kb = self._spin(0, 100000, 108, " KB")
            row.addWidget(Label("min.", role="hint"))
            row.addWidget(kb)
            return row, kb

        row_img, self.spn_img_kb = size_row("Bilder")
        self.spn_img_w = self._spin(0, 10000, 100, " px")
        self.spn_img_h = self._spin(0, 10000, 100, " px")
        row_img.addWidget(Label("Breite", role="hint"))
        row_img.addWidget(self.spn_img_w)
        row_img.addWidget(Label("Höhe", role="hint"))
        row_img.addWidget(self.spn_img_h)
        card.add_layout(row_img)

        row_gif, self.spn_gif_kb = size_row("GIFs")
        self.spn_gif_w = self._spin(0, 10000, 100, " px")
        self.spn_gif_h = self._spin(0, 10000, 100, " px")
        row_gif.addWidget(Label("Breite", role="hint"))
        row_gif.addWidget(self.spn_gif_w)
        row_gif.addWidget(Label("Höhe", role="hint"))
        row_gif.addWidget(self.spn_gif_h)
        card.add_layout(row_gif)

        row_vid, self.spn_vid_kb = size_row("Videos")
        card.add_layout(row_vid)
        return card

    # ------------------------------------------------------------------
    # Leads
    # ------------------------------------------------------------------

    def _card_lead_quellen(self):
        card = Card("Quellen der Lead-Suche", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "Die Quellen laufen in dieser Reihenfolge: erst die Branchenverzeichnisse "
            "des Landes, dann OpenStreetMap, zuletzt die Web-Suche als Auffangnetz. "
            "Sobald genug Firmen zusammen sind, hört die Suche auf — die späteren "
            "Quellen kosten also nichts, solange die früheren liefern.",
            role="hint", wrap=True))

        # Die Liste wird aus der Registry gebaut und nicht hier aufgezählt:
        # eine neue Quelle erscheint dadurch von selbst, ohne dass jemand
        # daran denken muss.
        self._quellen_checks = {}
        for klasse in lead_providers.alle():
            zeile = hbox(spacing=SP_2)
            chk = QCheckBox(klasse.name)
            chk.setMinimumWidth(150)
            zeile.addWidget(chk)
            zeile.addWidget(Badge(lead_providers.laender_text(klasse), "neutral"))
            zeile.addWidget(Label(klasse.beschreibung, role="hint", wrap=True), 1)
            card.add_layout(zeile)
            self._quellen_checks[klasse.id] = chk

        self.cmb_lead_takt = QComboBox()
        for text, wert in (("Zügig  (kann Sperren auslösen)", 0.6),
                           ("Normal", 1.0),
                           ("Schonend", 2.0),
                           ("Sehr schonend", 3.0)):
            self.cmb_lead_takt.addItem(text, wert)
        self._labeled(card.body_layout, "Tempo gegenüber den Portalen",
                      self.cmb_lead_takt,
                      "Mindestabstand zwischen zwei Abrufen desselben Portals. "
                      "Zu schnell führt dort zu einer vorübergehenden Sperre der "
                      "eigenen IP-Adresse.")

        self.spn_lead_seiten = self._spin(1, 20)
        self._labeled(card.body_layout, "Seiten je Verzeichnis", self.spn_lead_seiten,
                      "Wie tief in einer Trefferliste geblättert wird.")

        card.add(divider())
        self.txt_places_key = QLineEdit()
        self.txt_places_key.setEchoMode(QLineEdit.Password)
        self.txt_places_key.setPlaceholderText("AIza…")
        self.txt_places_key.setFixedWidth(260)
        self._labeled(
            card.body_layout, "Google-Places-Schlüssel", self.txt_places_key,
            "Nur nötig, wenn du Google Places oben anhakst. Die Abfragen sind "
            "kostenpflichtig und laufen über dein Cloud-Projekt — ein Abruf "
            "liefert bis zu 20 Betriebe, und das Protokoll zählt sie mit. "
            "Ohne Schlüssel bleibt die Quelle still.")
        return card

    def _card_lead_anreichern(self):
        card = Card("Firmen-Webseiten auslesen", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "Nach dem Verzeichnis wird die Webseite der Firma selbst geöffnet und "
            "gezielt nach Kontaktseite und Impressum gesucht. Von dort kommen die "
            "meisten E-Mail-Adressen — auch verschleierte —, der Ansprechpartner "
            "und die Angaben zum technischen Zustand der Seite. Kosten: je Firma "
            "bis zu vier zusätzliche Abrufe; abgebrochen wird, sobald E-Mail und "
            "Telefon stehen.", role="hint", wrap=True))

        self.chk_lead_enrich = QCheckBox("Firmen-Webseiten auslesen")
        card.add(self.chk_lead_enrich)

        self.spn_lead_unterseiten = self._spin(0, 5)
        self._labeled(card.body_layout, "Unterseiten je Firma", self.spn_lead_unterseiten,
                      "Zusätzlich zur Startseite. 0 = nur die Startseite.")
        self.spn_lead_timeout = self._spin(3, 30, 92, " s")
        self._labeled(card.body_layout, "Zeitgrenze je Abruf", self.spn_lead_timeout)
        return card

    def _card_lead_score(self):
        card = Card("Bewertung der Leads", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "Jeder Lead bekommt einen Wert von 0 bis 100 und eine Begründung dazu — "
            "sichtbar im Inspector und in jedem Export. Was „gut“ heisst, hängt vom "
            "Zweck ab: für die Webdesign-Akquise ist eine Firma ohne brauchbare "
            "Website der beste Treffer, für die Kaltakquise eine mit vollständigen "
            "Kontaktdaten. Das Profil lässt sich auch direkt auf der Leads-Seite "
            "umschalten — das kostet keinen einzigen Abruf.",
            role="hint", wrap=True))

        self.cmb_score_profil = QComboBox()
        for schluessel, text in lead_score.PROFILE.items():
            self.cmb_score_profil.addItem(text, schluessel)
        self.cmb_score_profil.currentIndexChanged.connect(self._score_gewichte_zeigen)
        self._labeled(card.body_layout, "Profil", self.cmb_score_profil)

        # Je Signal eine Zeile, erzeugt aus der Tabelle in core/lead_score.py.
        # Ein neu hinzugekommenes Signal erscheint dadurch von selbst.
        self._score_spins = {}
        for signal, (_, _, text) in lead_score.SIGNALE.items():
            spin = self._spin(-50, 50, 76)
            # Der Begründungstext enthält Platzhalter — für die Beschriftung
            # sind sie nur Rauschen.
            beschriftung = re.sub(r"\s*\(?\{[^}]+\}[^)]*\)?", "", text).strip()
            self._labeled(card.body_layout, beschriftung or signal, spin)
            self._score_spins[signal] = spin

        card.add(Button("Gewichte dieses Profils zurücksetzen", "rotate-ccw",
                        on_click=self._score_gewichte_zuruecksetzen))
        return card

    def _score_gewichte_zeigen(self):
        """Die Regler auf das gewählte Profil stellen."""
        profil = self.cmb_score_profil.currentData() or lead_score.STANDARD_PROFIL
        gewichte = self.settings.get("lead_score_gewichte") or {}
        for signal, spin in self._score_spins.items():
            spin.blockSignals(True)
            spin.setValue(lead_score.punkte(signal, profil, gewichte))
            spin.blockSignals(False)

    def _score_gewichte_zuruecksetzen(self):
        profil = self.cmb_score_profil.currentData() or lead_score.STANDARD_PROFIL
        gewichte = dict(self.settings.get("lead_score_gewichte") or {})
        for signal in self._score_spins:
            gewichte.pop(f"{profil}.{signal}", None)
        self.settings["lead_score_gewichte"] = gewichte
        self._score_gewichte_zeigen()

    def _card_lead_cache(self):
        card = Card("Zwischenspeicher der Lead-Anreicherung", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "Gemerkt wird je Firmendomain, was auf ihrer Webseite stand. Dieselbe "
            "Firma taucht über verschiedene Suchbegriffe immer wieder auf — beim "
            "zweiten Mal kostet sie dann keinen Abruf mehr. Kontaktdaten halten "
            "vierzehn Tage, die Technikangaben sieben.", role="hint", wrap=True))

        self.chk_lead_cache = QCheckBox("Zwischenspeicher beim Suchen verwenden")
        card.add(self.chk_lead_cache)

        row = hbox(spacing=SP_2)
        self.lbl_lead_cache = Label("—", role="metaKey")
        row.addWidget(self.lbl_lead_cache, 1)
        self.btn_lead_cache_clear = Button("Lead-Speicher leeren", "trash",
                                           variant="danger",
                                           on_click=self._clear_lead_cache)
        row.addWidget(self.btn_lead_cache_clear)
        card.add_layout(row)
        return card

    def _refresh_lead_cache_label(self):
        cache = getattr(self.ctx, "lead_cache", None)
        if cache is None:
            self.lbl_lead_cache.setText("nicht verfügbar")
            self.btn_lead_cache_clear.setEnabled(False)
            return
        zahlen = cache.kennzahlen()
        mb = zahlen["bytes"] / 1048576
        groesse = f"{zahlen['bytes'] / 1024:.0f} KB" if mb < 1 else f"{mb:.1f} MB"
        self.lbl_lead_cache.setText(f"{zahlen['firmen']} gemerkte Firmen · {groesse}")
        self.btn_lead_cache_clear.setEnabled(bool(zahlen["firmen"]))

    def _clear_lead_cache(self):
        cache = getattr(self.ctx, "lead_cache", None)
        if cache is None:
            return
        if self.settings.get("cache_clear_confirm", True):
            ja, nicht_mehr = frage_mit_merken(
                self, "Lead-Speicher leeren",
                "Alle gemerkten Firmen-Angaben verwerfen?",
                detail=f"Betroffen: {cache.kennzahlen()['firmen']} Firmen. Die "
                       "nächste Suche liest alle Webseiten wieder frisch aus.",
                ja_text="Leeren")
            if not ja:
                return
            if nicht_mehr:
                self.settings["cache_clear_confirm"] = False
                self.chk_cache_confirm.setChecked(False)
                self.ctx.settings["cache_clear_confirm"] = False
                save_settings(self.ctx.settings)
        cache.leeren()
        self._refresh_lead_cache_label()
        self.ctx.toast("Lead-Speicher geleert.", "success")

    def _card_cache(self):
        card = Card("Zwischenspeicher der Medien-Suche", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "„Smart Cache“ auf der Medien-Seite merkt sich, was auf einer Seite gefunden "
            "wurde, und zeigt es beim nächsten Aufruf sofort — der Scan läuft dahinter "
            "weiter. Gemerkte Auflösungen sparen bei jedem weiteren Lauf einen Abruf je "
            "Datei. Der Schalter dort steuert nur das Lesen; gefüllt wird der Speicher "
            "immer.", role="hint", wrap=True))

        row = hbox(spacing=SP_2)
        self.lbl_cache = Label("—", role="metaKey")
        row.addWidget(self.lbl_cache, 1)
        self.btn_cache_clear = Button("Zwischenspeicher leeren", "trash", variant="danger",
                                      on_click=self._clear_cache)
        row.addWidget(self.btn_cache_clear)
        card.add_layout(row)

        self.chk_cache_confirm = QCheckBox(
            "Vor dem Leeren nachfragen  (gilt auch für den Mülleimer auf der Medien-Seite)")
        card.add(self.chk_cache_confirm)

        card.add(divider())
        self.chk_tempo_fragen = QCheckBox("Vor dem Herunterladen nach dem Tempo fragen")
        card.add(self.chk_tempo_fragen)
        self.chk_kleine_zuerst = QCheckBox(
            "Kleinste Dateien zuerst  (Bilder sind fertig, bevor das grosse Video startet)")
        card.add(self.chk_kleine_zuerst)
        self.spn_abschnitte = self._spin(1, 8)
        self._labeled(card.body_layout, "Verbindungen je grosser Datei", self.spn_abschnitte)
        card.add(Label("Dateien ab 20 MB werden in so vielen Abschnitten gleichzeitig "
                       "geladen. Viele Server bremsen jede einzelne Verbindung — mit "
                       "mehreren kommt die volle Leitung an. 1 schaltet es ab. Mehr als "
                       "4 kann bei empfindlichen Seiten zu Sperren führen.",
                       role="hint", wrap=True))
        self.chk_bandbreite = QCheckBox("Bandbreite messen  (einmalig, dann wöchentlich)")
        card.add(self.chk_bandbreite)

        self.chk_dedup = QCheckBox("Doppelte Dateien nicht zweimal ablegen")
        card.add(self.chk_dedup)
        card.add(Label(
            "Verglichen wird der Inhalt, nicht der Dateiname — dieselbe Datei "
            "liegt auf vielen Seiten unter verschiedenen Namen. Die Prüfsumme "
            "läuft beim Herunterladen mit und kostet praktisch nichts. Gilt über "
            "alle Scans hinweg, nicht nur innerhalb eines Laufs. Als vorhanden "
            "zählt, was direkt im Zielordner liegt — auch von Hand abgelegte "
            "Dateien. Unterordner und andere Ordner bleiben aussen vor.",
            role="hint", wrap=True))

        reihe = hbox(spacing=SP_2)
        self.lbl_bandbreite = Label("—", role="hint", wrap=True)
        reihe.addWidget(self.lbl_bandbreite, 1)
        self.btn_bandbreite = Button("Jetzt messen", "activity",
                                     on_click=self._bandbreite_messen)
        reihe.addWidget(self.btn_bandbreite, 0, Qt.AlignTop)
        card.add_layout(reihe)

        # An die Aufgabe des Hauptfensters, nicht an eine eigene: sonst mässen
        # zwei Läufe gegeneinander und keiner der beiden richtig.
        self.ctx.bandbreite_task.fertig.connect(self._on_bandbreite)
        return card

    def _bandbreite_messen(self):
        if not self.ctx.bandbreite_messen():
            self.ctx.toast("Es läuft schon eine Messung.", "info")
            return
        self.btn_bandbreite.setEnabled(False)
        self.lbl_bandbreite.setText("Wird gemessen — das dauert ein paar Sekunden "
                                    "und zieht dabei selbst Bandbreite.")

    def _on_bandbreite(self, wert):
        """Ergebnis einarbeiten — auch in die Arbeitskopie dieser Seite.

        Ohne das zweite Eintragen würde ein späteres „Speichern" den frisch
        gemessenen Wert wieder mit dem Stand überschreiben, der beim Öffnen
        der Seite galt.
        """
        self.btn_bandbreite.setEnabled(True)
        if wert:
            self.settings["bandbreite"] = float(wert)
            self.settings["bandbreite_zeit"] = self.ctx.settings.get("bandbreite_zeit", 0)
        self._bandbreite_zeigen(self.settings)
        if not wert:
            self.lbl_bandbreite.setText(
                "Die Messung kam nicht zustande — keine Verbindung zum Messpunkt? "
                "Solange greifen die festen Werte.")

    def _bandbreite_zeigen(self, s):
        """Was gemessen wurde — und was die Stufen daraus machen."""
        wert = float(s.get("bandbreite", 0) or 0)
        if not wert:
            self.lbl_bandbreite.setText(
                "Noch nicht gemessen. Bis dahin greifen die Tempostufen auf feste "
                "Werte zurück (langsam 0.5, mittel 2, schnell 8 MB/s).")
            return
        stufen = ", ".join(
            f"{tempo.STUFEN_NAMEN[n].lower()} {tempo.lesbar(tempo.tempo_fuer(n, wert))}"
            for n in tempo.STUFEN_REIHE if n != "voll")
        self.lbl_bandbreite.setText(
            f"Gemessen: {tempo.lesbar_beide(wert)}. Daraus folgen {stufen}.")

    def _refresh_cache_label(self):
        cache = getattr(self.ctx, "media_cache", None)
        if cache is None:
            self.lbl_cache.setText("nicht verfügbar")
            self.btn_cache_clear.setEnabled(False)
            return
        zahlen = cache.kennzahlen()
        mb = zahlen["bytes"] / 1048576
        groesse = f"{zahlen['bytes'] / 1024:.0f} KB" if mb < 1 else f"{mb:.1f} MB"
        self.lbl_cache.setText(
            f"{zahlen['seiten']} Seiten · {zahlen['masse']} Auflösungen · {groesse}")
        self.btn_cache_clear.setEnabled(bool(zahlen["seiten"] or zahlen["masse"]))

    def _clear_cache(self):
        cache = getattr(self.ctx, "media_cache", None)
        if cache is None:
            return
        zahlen = cache.kennzahlen()
        if self.settings.get("cache_clear_confirm", True):
            ja, nicht_mehr = frage_mit_merken(
                self, "Zwischenspeicher leeren",
                "Alle gemerkten Scans und Auflösungen verwerfen?",
                detail=f"Betroffen: {zahlen['seiten']} Seiten und "
                       f"{zahlen['masse']} gemerkte Auflösungen. Die nächste Suche "
                       "liest wieder alles frisch ein.",
                ja_text="Leeren")
            if not ja:
                return
            if nicht_mehr:
                self.settings["cache_clear_confirm"] = False
                self.chk_cache_confirm.setChecked(False)
                self.ctx.settings["cache_clear_confirm"] = False
                save_settings(self.ctx.settings)
        cache.leeren()
        self._refresh_cache_label()
        self.ctx.toast("Zwischenspeicher geleert", "success")
        self.ctx.log("Zwischenspeicher der Medien-Suche geleert", "info")

    def _card_appearance(self):
        card = Card("Erscheinungsbild", padding=SP_4, spacing=SP_3)
        row = hbox(spacing=SP_2)
        row.addWidget(Label("Farbschema"), 1)
        self.btn_dark = Button("Dunkel", "moon", variant="chip", on_click=lambda: self._set_theme("dark"))
        self.btn_light = Button("Hell", "sun", variant="chip", on_click=lambda: self._set_theme("light"))
        self.btn_dark.setCheckable(True)
        self.btn_light.setCheckable(True)
        row.addWidget(self.btn_dark)
        row.addWidget(self.btn_light)
        card.add_layout(row)

        self.chk_sidebar = QCheckBox("Seitenleiste eingeklappt starten  (Strg+B)")
        card.add(self.chk_sidebar)

        self.chk_log = QCheckBox("Protokoll anzeigen  (Strg+Shift+L)")
        card.add(self.chk_log)
        card.add(Label("Das Protokoll läuft immer mit, ist aber standardmässig ausgeblendet. "
                       "Eingeschaltet öffnet es sich in einem eigenen Fenster und belegt keinen "
                       "Platz im Arbeitsbereich.", role="hint", wrap=True))
        return card

    def _card_stream_proof(self):
        card = Card("Aufnahmeschutz", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "Geschützte Fenster erscheinen nicht in Bildschirmaufnahmen — nicht in OBS, "
            "Discord, Teams und nicht auf Screenshots. Auf deinem Monitor bleiben sie "
            "ganz normal sichtbar. Praktisch, wenn du beim Scrapen streamst und weder "
            "Adressen noch Treffer mitsenden willst.", role="hint", wrap=True))

        self.chk_sp_alle = QCheckBox("Alle Fenster der App schützen")
        card.add(self.chk_sp_alle)
        self.chk_sp_haupt = QCheckBox("Hauptfenster")
        self.chk_sp_log = QCheckBox("Protokollfenster")
        self.chk_sp_proxy = QCheckBox("Proxy-Fenster")
        self._sp_einzeln = (("haupt", self.chk_sp_haupt),
                            ("protokoll", self.chk_sp_log),
                            ("proxy", self.chk_sp_proxy))
        for _schluessel, chk in self._sp_einzeln:
            card.add(chk)

        # „Alle" schliesst die Einzelauswahl ein — sie noch bedienbar zu lassen
        # würde nur die Frage aufwerfen, was denn nun gilt.
        def einzeln_nachziehen(alle):
            for _schluessel, chk in self._sp_einzeln:
                chk.setEnabled(not alle)
        self.chk_sp_alle.toggled.connect(einzeln_nachziehen)

        card.add(divider())
        self.chk_sp_tarnung = QCheckBox("Fenstertitel tarnen, solange der Schutz gilt")
        card.add(self.chk_sp_tarnung)
        self.txt_sp_tarnname = QLineEdit()
        self.txt_sp_tarnname.setPlaceholderText(aufnahmeschutz.TARNTITEL)
        self.txt_sp_tarnname.setMaxLength(80)
        self.txt_sp_tarnname.setFixedWidth(260)
        self._labeled(
            card.body_layout, "Ersatztitel", self.txt_sp_tarnname,
            "Aus dem Bild ist ein geschütztes Fenster heraus — in der Taskleiste, im "
            "Alt-Tab und in der Fensterliste von OBS steht sein Name aber weiterhin. "
            "Solange der Schutz gilt, steht dort dieser Text; danach wieder der echte.")
        self.chk_sp_tarnung.toggled.connect(self.txt_sp_tarnname.setEnabled)

        if not aufnahmeschutz.verfuegbar():
            self.chk_sp_alle.setEnabled(False)
            for _schluessel, chk in self._sp_einzeln:
                chk.setEnabled(False)
            # Ohne Schutz gibt es nichts zu tarnen — die Regel hängt an ihm.
            self.chk_sp_tarnung.setEnabled(False)
            self.txt_sp_tarnname.setEnabled(False)
            card.add(Label("Dieses System kann Fenster nicht von der Aufnahme ausnehmen — "
                           "die Kennzeichnung gibt es nur unter Windows.",
                           role="hint", wrap=True))
        else:
            card.add(Label("Kein Schutz gegen jemanden, der es darauf anlegt: eine Kamera "
                           "vor dem Monitor sieht das Fenster weiterhin.",
                           role="hint", wrap=True))
        return card

    def _card_nsfw(self):
        card = Card("NSFW-Galerie", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "Blendet den Reiter „NSFW-Galerie“ in der Seitenleiste ein: Ordner, "
            "Medien und Link-Ablage aus einer eigenen Sammlung auf dieser Platte. "
            "Alles läuft örtlich — die Galerie wird von der App selbst "
            "ausgeliefert, ausschliesslich auf 127.0.0.1, und nichts davon geht "
            "ins Netz. Ist der Schalter aus, gibt es weder den Reiter noch einen "
            "laufenden Server.", role="hint", wrap=True))

        self.chk_nsfw = QCheckBox("NSFW-Modus aktivieren")
        card.add(self.chk_nsfw)

        card.add(divider())

        pfad_zeile = hbox(spacing=SP_2)
        self.txt_nsfw_pfad = QLineEdit()
        self.txt_nsfw_pfad.setPlaceholderText(r"z. B. D:\Sammlung\Galleries")
        pfad_zeile.addWidget(self.txt_nsfw_pfad, 1)
        pfad_zeile.addWidget(Button("Durchsuchen …", "folder",
                                    on_click=self._nsfw_pfad_waehlen))
        card.add(Label("Galerieordner"))
        card.add(Label(
            "Der Ordner, in dem die einzelnen Galerien als Unterordner liegen. "
            "Die Link-Ablage (todos.json) wird direkt daneben erwartet und dort "
            "angelegt, falls sie fehlt.", role="hint", wrap=True))
        card.add_layout(pfad_zeile)

        self.lbl_nsfw_pfad = Label("", role="hint", wrap=True)
        card.add(self.lbl_nsfw_pfad)
        self.txt_nsfw_pfad.textChanged.connect(self._nsfw_pfad_pruefen)
        self.chk_nsfw.toggled.connect(self._nsfw_felder_nachziehen)
        return card

    def _nsfw_felder_nachziehen(self, an):
        self.txt_nsfw_pfad.setEnabled(an)
        self._nsfw_pfad_pruefen()

    def _nsfw_pfad_waehlen(self):
        from PySide6.QtWidgets import QFileDialog

        start = self.txt_nsfw_pfad.text().strip() or str(Path.home())
        ordner = QFileDialog.getExistingDirectory(self, "Galerieordner wählen", start)
        if ordner:
            self.txt_nsfw_pfad.setText(str(Path(ordner)))

    def _nsfw_pfad_pruefen(self):
        """Sofort sagen, ob der Pfad taugt — nicht erst beim Öffnen des Reiters."""
        pfad = self.txt_nsfw_pfad.text().strip()
        if not self.chk_nsfw.isChecked():
            self.lbl_nsfw_pfad.setText("")
            return
        if not pfad:
            self.lbl_nsfw_pfad.setText("Noch kein Ordner gewählt — der Reiter bleibt leer.")
            return
        ordner = Path(pfad)
        if not ordner.is_dir():
            self.lbl_nsfw_pfad.setText("Diesen Ordner gibt es nicht.")
            return
        anzahl = sum(1 for e in ordner.iterdir() if e.is_dir())
        self.lbl_nsfw_pfad.setText(
            f"{anzahl} Galerie{'n' if anzahl != 1 else ''} gefunden."
            if anzahl else "Ordner gefunden, aber noch ohne Galerien darin.")

    def _card_blacklist(self):
        card = Card("Blacklist", padding=SP_4, spacing=SP_3)
        card.add(Label("Platzhalter erlaubt, z. B. *google-analytics.com* oder *logo.svg*. "
                       "Über das Kontextmenü in der Trefferliste lassen sich Einträge "
                       "direkt ergänzen. Unten lässt sich prüfen, ob eine bestimmte "
                       "Adresse durchkommt — nützlich, wenn ein Scan weniger findet "
                       "als erwartet.", role="hint", wrap=True))
        self.werkstatt = FilterWerkstatt(self._pruefer_bauen)
        card.add(self.werkstatt, 1)
        return card

    def _pruefer_bauen(self):
        """Prüfung zum Stand, der gerade auf dieser Seite zusammengestellt ist.

        Bewusst nicht gegen `ctx.settings`: wer ein Muster einträgt und sofort
        testet, will wissen, ob *dieses* greift — und gespeichert ist es zu dem
        Zeitpunkt noch nicht. Die übrigen Filter (Junk, SVG, eigene Namen)
        kommen ebenfalls aus den Feldern dieser Seite, nicht von der Platte.
        """
        stand = dict(self.settings)
        # Nur die dauerhaften Muster: das Prüffeld kennt keine Seite, gegen die
        # es prüfen könnte. Ein seitenbezogenes Muster einzurechnen hiesse,
        # eine Sperre zu melden, die anderswo gar nicht greift.
        stand["blacklisted_patterns"] = self.werkstatt.muster()
        stand["filter_junk_icons"] = self.chk_junk.isChecked()
        stand["filter_svg"] = self.chk_svg.isChecked()
        stand["filter_custom_names"] = self.chk_custom_names.isChecked()
        return lambda url: ist_blockiert(url, stand)

    def _set_theme(self, name):
        self.settings["theme"] = name
        self.btn_dark.setChecked(name == "dark")
        self.btn_light.setChecked(name == "light")
        self.btn_dark._refresh_icon()
        self.btn_light._refresh_icon()

    # ------------------------------------------------------------------

    def _load(self, s):
        self.spn_depth.setValue(int(s.get("depth", 1)))
        self.spn_threads.setValue(int(s.get("threads", 8)))
        self.spn_scroll.setValue(int(s.get("scroll_rounds", 10)))
        self.spn_page_timeout.setValue(int(s.get("page_timeout", 20)))
        pool_an = bool(s.get("render_pool", False))
        self.chk_pool.setChecked(pool_an)
        self.spn_browsers.setValue(int(s.get("render_browsers", 3)))
        self.spn_browsers.setEnabled(pool_an)
        self.chk_block_images.setChecked(bool(s.get("render_block_images", False)))
        self.chk_block_ads.setChecked(bool(s.get("render_block_ads", True)))
        self.chk_chrome_tarnung.setChecked(bool(s.get("http_chrome_tarnung", True)))
        self.chk_junk.setChecked(bool(s.get("filter_junk_icons", True)))
        self.chk_svg.setChecked(bool(s.get("filter_svg", False)))
        self.chk_thumbs.setChecked(bool(s.get("resolve_thumbnails", True)))
        self.chk_beste_variante.setChecked(bool(s.get("prefer_best_variant", True)))
        self.chk_webp_gif.setChecked(bool(s.get("webp_als_gif", False)))

        custom_an = bool(s.get("filter_custom_names", False))
        self.chk_custom_names.setChecked(custom_an)
        self.txt_custom_names.setPlainText("\n".join(parse_filter_names(
            s.get("custom_filter_names", []))))
        self.txt_custom_names.setEnabled(custom_an)

        self.spn_img_kb.setValue(int(s.get("min_image_kb", 5)))
        self.spn_img_w.setValue(int(s.get("min_image_width", 50)))
        self.spn_img_h.setValue(int(s.get("min_image_height", 50)))
        self.spn_gif_kb.setValue(int(s.get("min_gif_kb", 10)))
        self.spn_gif_w.setValue(int(s.get("min_gif_width", 50)))
        self.spn_gif_h.setValue(int(s.get("min_gif_height", 50)))
        self.spn_vid_kb.setValue(int(s.get("min_video_kb", 50)))

        self.werkstatt.laden(s.get("blacklisted_patterns", []),
                             s.get(SEITEN_SCHLUESSEL, {}),
                             s.get(META_SCHLUESSEL, {}))
        self.chk_cache_confirm.setChecked(bool(s.get("cache_clear_confirm", True)))
        self.chk_tempo_fragen.setChecked(bool(s.get("download_tempo_fragen", True)))
        self.chk_kleine_zuerst.setChecked(bool(s.get("download_kleine_zuerst", True)))
        self.spn_abschnitte.setValue(int(s.get("download_abschnitte", 4) or 1))
        self.chk_bandbreite.setChecked(bool(s.get("bandbreite_messen", True)))
        self.chk_dedup.setChecked(bool(s.get("dedup_downloads", True)))
        self._bandbreite_zeigen(s)
        self.chk_sidebar.setChecked(bool(s.get("sidebar_collapsed", False)))
        self.chk_log.setChecked(bool(s.get("show_log_window", False)))

        alle = bool(s.get("stream_proof_alle", False))
        geschuetzt = set(s.get("stream_proof_fenster") or [])
        self.chk_sp_alle.setChecked(alle)
        for schluessel, chk in self._sp_einzeln:
            chk.setChecked(schluessel in geschuetzt)
            if aufnahmeschutz.verfuegbar():
                chk.setEnabled(not alle)

        tarnung = bool(s.get("stream_proof_tarnung", False))
        self.chk_sp_tarnung.setChecked(tarnung)
        self.txt_sp_tarnname.setText(s.get("stream_proof_tarnname") or "")
        # Ausdrücklich nachziehen: hat sich der Haken nicht bewegt, bliebe das
        # Feld sonst im Zustand von vorher stehen.
        self.txt_sp_tarnname.setEnabled(tarnung and aufnahmeschutz.verfuegbar())

        self._profile_zeigen(s)
        # Das Nachsehen ruft beide Programme auf und läuft deshalb in einem
        # eigenen Faden — hier wird nur angestossen.
        nsfw_an = bool(s.get("nsfw_mode", False))
        self.chk_nsfw.setChecked(nsfw_an)
        # Beim ersten Mal den Ordner des Ursprungsprojekts vorschlagen, sofern
        # es ihn gibt — sonst müsste man ihn von Hand zusammensuchen.
        self.txt_nsfw_pfad.setText(s.get("nsfw_gallery_pfad") or standard_galerie_pfad())
        self._nsfw_felder_nachziehen(nsfw_an)

        self.helfer_karte.auffrischen()
        self._load_leads(s)
        self._set_theme(s.get("theme", "dark"))
        self._update_custom_count()

    def _load_leads(self, s):
        # Leere Liste heisst „die Standardquellen" — das ist der frische
        # Zustand und darf nicht als „alle abgewählt" erscheinen.
        erlaubt = set(s.get("lead_providers") or ())
        for klasse in lead_providers.alle():
            chk = self._quellen_checks.get(klasse.id)
            if chk is not None:
                chk.setChecked(klasse.id in erlaubt if erlaubt else klasse.standard)

        self.txt_places_key.setText(s.get("google_places_key", "") or "")
        takt = float(s.get("lead_takt", 1.0) or 1.0)
        index = self.cmb_lead_takt.findData(takt)
        self.cmb_lead_takt.setCurrentIndex(index if index >= 0 else 1)
        self.spn_lead_seiten.setValue(int(s.get("lead_seiten", 4)))

        self.chk_lead_enrich.setChecked(bool(s.get("lead_enrich", True)))
        self.spn_lead_unterseiten.setValue(int(s.get("lead_enrich_seiten", 3)))
        self.spn_lead_timeout.setValue(int(s.get("lead_enrich_timeout", 6)))
        self.chk_lead_cache.setChecked(bool(s.get("lead_enrich_cache", True)))

        profil = s.get("lead_score_profil") or lead_score.STANDARD_PROFIL
        index = self.cmb_score_profil.findData(profil)
        self.cmb_score_profil.setCurrentIndex(max(0, index))
        self._score_gewichte_zeigen()
        self._refresh_lead_cache_label()

    def _reset(self):
        defaults = copy.deepcopy(DEFAULT_SETTINGS)
        defaults["blacklisted_patterns"] = DEFAULT_BLACKLIST.copy()
        defaults["theme"] = self.settings.get("theme", "dark")
        # Der Zielordner ist keine Einstellung dieser Seite, sondern die
        # letzte Wahl auf der Medien-Seite — Zurücksetzen lässt ihn stehen.
        if self.ctx.settings.get("download_dir"):
            defaults["download_dir"] = self.ctx.settings["download_dir"]
        self.settings = defaults
        self._load(defaults)

    def _save(self):
        s = self.settings
        s["depth"] = self.spn_depth.value()
        s["threads"] = self.spn_threads.value()
        s["scroll_rounds"] = self.spn_scroll.value()
        s["page_timeout"] = self.spn_page_timeout.value()
        s["render_pool"] = self.chk_pool.isChecked()
        s["render_browsers"] = self.spn_browsers.value()
        s["render_block_images"] = self.chk_block_images.isChecked()
        s["render_block_ads"] = self.chk_block_ads.isChecked()
        s["http_chrome_tarnung"] = self.chk_chrome_tarnung.isChecked()
        s["filter_junk_icons"] = self.chk_junk.isChecked()
        s["filter_svg"] = self.chk_svg.isChecked()
        s["resolve_thumbnails"] = self.chk_thumbs.isChecked()
        s["prefer_best_variant"] = self.chk_beste_variante.isChecked()
        s["webp_als_gif"] = self.chk_webp_gif.isChecked()

        s["filter_custom_names"] = self.chk_custom_names.isChecked()
        s["custom_filter_names"] = parse_filter_names(self.txt_custom_names.toPlainText())

        s["min_image_kb"] = self.spn_img_kb.value()
        s["min_image_width"] = self.spn_img_w.value()
        s["min_image_height"] = self.spn_img_h.value()
        s["min_gif_kb"] = self.spn_gif_kb.value()
        s["min_gif_width"] = self.spn_gif_w.value()
        s["min_gif_height"] = self.spn_gif_h.value()
        s["min_video_kb"] = self.spn_vid_kb.value()

        s["blacklisted_patterns"] = self.werkstatt.muster()
        s[SEITEN_SCHLUESSEL] = self.werkstatt.seiten()
        # Profile werden auf der Medien-Seite angelegt; hier kann man sie nur
        # entfernen, und dieser Stand muss mitgespeichert werden.
        s[PROFIL_SCHLUESSEL] = self.settings.get(PROFIL_SCHLUESSEL) or {}
        # Nur zu noch vorhandenen Mustern — sonst wüchse die Ablage mit jedem
        # entfernten Eintrag weiter.
        s[META_SCHLUESSEL] = self.werkstatt.meta()
        s["cache_clear_confirm"] = self.chk_cache_confirm.isChecked()
        s["download_tempo_fragen"] = self.chk_tempo_fragen.isChecked()
        s["download_kleine_zuerst"] = self.chk_kleine_zuerst.isChecked()
        s["download_abschnitte"] = self.spn_abschnitte.value()
        s["bandbreite_messen"] = self.chk_bandbreite.isChecked()
        s["dedup_downloads"] = self.chk_dedup.isChecked()
        s["sidebar_collapsed"] = self.chk_sidebar.isChecked()
        s["show_log_window"] = self.chk_log.isChecked()

        s["stream_proof_alle"] = self.chk_sp_alle.isChecked()
        s["stream_proof_fenster"] = [schluessel for schluessel, chk in self._sp_einzeln
                                     if chk.isChecked()]
        s["stream_proof_tarnung"] = self.chk_sp_tarnung.isChecked()
        s["stream_proof_tarnname"] = self.txt_sp_tarnname.text().strip()

        s["nsfw_mode"] = self.chk_nsfw.isChecked()
        s["nsfw_gallery_pfad"] = self.txt_nsfw_pfad.text().strip()

        self._save_leads(s)
        # Den Zielordner nimmt die Medien-Seite auf; diese Seite hält nur eine
        # Kopie vom Aufruf. Der aktuelle Stand gewinnt, nicht die Kopie.
        if self.ctx.settings.get("download_dir"):
            s["download_dir"] = self.ctx.settings["download_dir"]
        save_settings(s)
        self.settings_saved.emit(s)
        self.lbl_status.setText("Gespeichert.")

    def _save_leads(self, s):
        angehakt = [k for k, chk in self._quellen_checks.items() if chk.isChecked()]
        standard = [k.id for k in lead_providers.alle() if k.standard]
        # Entspricht die Auswahl genau der Voreinstellung, wird nichts
        # festgeschrieben: sonst bliebe eine später hinzukommende Quelle für
        # immer aus, nur weil der Nutzer einmal auf „Speichern" geklickt hat.
        s["lead_providers"] = [] if sorted(angehakt) == sorted(standard) else angehakt

        s["google_places_key"] = self.txt_places_key.text().strip()
        s["lead_takt"] = self.cmb_lead_takt.currentData() or 1.0
        s["lead_seiten"] = self.spn_lead_seiten.value()
        s["lead_enrich"] = self.chk_lead_enrich.isChecked()
        s["lead_enrich_seiten"] = self.spn_lead_unterseiten.value()
        s["lead_enrich_timeout"] = self.spn_lead_timeout.value()
        s["lead_enrich_cache"] = self.chk_lead_cache.isChecked()

        profil = self.cmb_score_profil.currentData() or lead_score.STANDARD_PROFIL
        s["lead_score_profil"] = profil
        # Nur die Abweichungen ablegen — siehe der Kommentar bei
        # `lead_score_gewichte` in core/config.py.
        gewichte = dict(s.get("lead_score_gewichte") or {})
        for signal, spin in self._score_spins.items():
            standardwert = lead_score.SIGNALE[signal][lead_score.INDEX[profil]]
            schluessel = f"{profil}.{signal}"
            if spin.value() == standardwert:
                gewichte.pop(schluessel, None)
            else:
                gewichte[schluessel] = spin.value()
        s["lead_score_gewichte"] = gewichte

    def apply_palette(self, colors):
        self._colors = colors
