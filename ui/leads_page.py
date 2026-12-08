"""Seite „Leads" — Firmen suchen, prüfen, exportieren.

Der Inspector rechts enthält eine echte, interaktive Karte: ein
QWebEngineView, das die Leaflet-Seite aus `webpages.map_page` rendert.
Klicks auf Links darin öffnen einen Tab im eingebauten Browser.
"""

import csv
import json
import time
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHeaderView,
    QMenu,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from core import COUNTRY_PRESETS, format_rating, lead_history, lead_score

from . import icons, webpages
from .browser import BrowserView
from .tasks import LeadScanTask
from .theme import SP_2, SP_3, SP_4
from .widgets import (
    Badge,
    Button,
    Card,
    EmptyState,
    IconButton,
    Label,
    MetaRow,
    hbox,
    vbox,
)
from .proxy_window import ProxyStatusBar
from .search_history import zeitform

COUNTRY_ORDER = ["CH", "DE", "AT", "GLOBAL"]
# Anzeigenamen der Laender. `COUNTRY_PRESETS[...]["label"]` bleibt deutsch,
# weil es als Suchwert in die Abfragen der Verzeichnisse eingeht.
COUNTRY_DISPLAY = {"CH": "Switzerland", "DE": "Germany", "AT": "Austria",
                   "GLOBAL": "International"}

# Anzeigenamen der Branchen-Vorgaben. Gesucht wird weiter mit dem deutschen
# Begriff aus COUNTRY_PRESETS — die Verzeichnisse (local.ch, gelbeseiten.de,
# herold.at) kennen nur ihn. Was jemand selbst eintippt, geht unverändert raus.
QUERY_DISPLAY = {
    "Baugewerbe / Handwerk": "Construction & trades",
    "Döner & Kebab Imbiss": "Kebab & takeaway",
    "Gastronomie & Restaurant": "Restaurants & hospitality",
    "Elektriker & Installation": "Electricians & installation",
    "Zahnarzt & Arztpraxis": "Dentists & medical practices",
    "Immobilien & Treuhand": "Real estate & fiduciary",
    "IT & Softwareentwicklung": "IT & software development",
    "Autowerkstatt & Garage": "Car repair & garages",
    "Elektriker & Elektronik": "Electricians & electronics",
    "Zahnarzt & Facharzt": "Dentists & specialists",
    "Immobilienmakler": "Real estate agents",
    "IT Services & Cloud": "IT services & cloud",
    "Autowerkstatt & Kfz": "Car repair & vehicles",
    "Baugewerbe / Bauunternehmung": "Construction companies",
    "Döner & Imbiss Stand": "Kebab & snack stands",
    "Gastronomie & Wirtshaus": "Restaurants & inns",
    "Elektrotechnik": "Electrical engineering",
    "Zahnarzt": "Dentists",
    "Immobilien": "Real estate",
    "IT Consulting": "IT consulting",
    "Autowerkstatt": "Car repair",
}
QUERY_TERM = {englisch: deutsch for deutsch, englisch in QUERY_DISPLAY.items()}


def suchbegriff(angezeigt):
    """Was an die Verzeichnisse geht: die deutsche Vorgabe hinter einer Anzeige."""
    text = (angezeigt or "").strip()
    return QUERY_TERM.get(text, text)

# Bewusst schlank. „Branche" und „Ort" sind für jede Zeile identisch (= die
# Suchparameter) und stehen als Badge über der Tabelle; die oft sehr lange
# Webseiten-URL steht im Inspector. So passen alle Spalten ohne horizontales
# Scrollen ins Bild — der Firmenname bleibt immer sichtbar.
#
# Der Score steht vorn, weil man danach sortiert.
COLUMNS = ["Score", "Company", "Rating", "Phone", "Email",
           "Tech", "Social", "Address"]
(COL_SCORE, COL_NAME, COL_RATING, COL_PHONE, COL_EMAIL,
 COL_TECH, COL_SOCIAL, COL_ADDRESS) = range(8)

EXPORT_FIELDS = [
    ("score", "Score"),
    ("name", "Company"),
    ("category", "Industry"),
    ("phone", "Phone number"),
    ("email", "Email address"),
    ("email2", "Additional email"),
    ("contact_person", "Contact person"),
    ("contact_role", "Role"),
    ("address", "Address / street"),
    ("website", "Website"),
    ("location", "City / region"),
    ("rating", "Rating"),
    ("rating_count", "Number of ratings"),
    ("rating_source", "Rating source"),
    ("social", "Social Media"),
    ("web_cms", "Website system"),
    ("web_https", "HTTPS"),
    ("web_mobil", "Mobile-friendly"),
    ("web_jahr", "Copyright year"),
    ("source", "Source"),
    ("maps_url", "Google Maps link"),
]


# Die Namensnennung für OpenStreetMap ist keine Höflichkeit, sondern eine
# Auflage der ODbL — daraus abgeleitete Listen müssen die Quelle nennen. Der
# zweite Satz ist kein Kleingedrucktes, sondern der ehrliche Hinweis darauf,
# dass Werbeanrufe und -mails eigenen Regeln unterliegen (CH: Art. 3 lit. u
# UWG, DE: § 7 UWG).
QUELLENHINWEIS = (
    "Sources: public business directories and company websites. "
    "Partly © OpenStreetMap contributors (ODbL, openstreetmap.org/copyright). "
    "The user is responsible for how the data is used — in particular for "
    "marketing calls and marketing emails."
)
QUELLENHINWEIS_CSV = f"\n# {QUELLENHINWEIS}\n"


def _technik_text(lead):
    """Kurzfassung des Website-Zustands für die Tabellenzelle.

    „—" heisst hier ausdrücklich *nicht geprüft* und ist von „defekt" zu
    unterscheiden: über eine ungeprüfte Seite wird nichts behauptet.
    """
    status = lead.get("web_status") or "-"
    if status == "fehler":
        return "broken"
    if status != "ok":
        return "—"
    teile = []
    cms = lead.get("web_cms") or "-"
    if cms != "-":
        teile.append(cms.split(" ")[0][:12])
    if lead.get("web_https") is False:
        teile.append("no HTTPS")
    if lead.get("web_mobil") is False:
        teile.append("not mobile")
    return " · ".join(teile) if teile else "ok"


def _technik_tooltip(lead):
    if (lead.get("web_status") or "-") != "ok":
        return "Website was not checked"
    zeilen = [
        f"System: {lead.get('web_cms') or 'unknown'}",
        f"HTTPS: {'yes' if lead.get('web_https') else 'no'}",
        f"Mobile-friendly: {'yes' if lead.get('web_mobil') else 'no'}",
    ]
    if lead.get("web_jahr"):
        zeilen.append(f"Copyright: {lead['web_jahr']}")
    if lead.get("web_ms"):
        zeilen.append(f"Load time: {lead['web_ms']} ms · {lead.get('web_kb') or 0} KB")
    return "\n".join(zeilen)


def export_wert(lead, feld):
    """Ein Feld exportfertig — „ja"/„nein" statt True/False, „—" statt None.

    In einer CSV hat ein englisches `True` nichts verloren: die Datei landet
    in Excel und wird von Menschen gelesen.
    """
    wert = lead.get(feld)
    if wert is None or wert == "":
        return "-"
    if isinstance(wert, bool):
        return "yes" if wert else "no"
    return wert


class LeadsPage(QWidget):
    def __init__(self, ctx, browser_panel, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.browser_panel = browser_panel
        self.leads = []
        # Während einer Suche trifft laufend ein Lead nach dem anderen ein, und
        # jeder davon muss erst einmal wiedergefunden werden — in der Liste wie
        # in der Tabelle. Über zwei Verzeichnisse statt über eine Suche durch
        # alles: sonst wächst der Aufwand mit dem Quadrat der Trefferzahl.
        self._lead_pos = {}             # lead-id -> Platz in self.leads
        self._row_by_lead = {}          # lead-id -> Tabellenzeile
        self.selected_lead = None
        self._colors = None
        self.proxy_pool = None
        # Angaben der laufenden Suche — werden am Ende in den Verlauf gelegt.
        self._such_query = self._such_ort = self._such_land = ""
        self._such_start = None
        self._letzte_warnung = None     # vor derselben Doppelsuche nur einmal warnen

        self.task = LeadScanTask(self)
        self.task.log.connect(self.ctx.log)
        self.task.lead_found.connect(self._on_lead_found)
        self.task.finished.connect(self._on_finished)

        self._build()
        self._on_country_changed(0)

    # ------------------------------------------------------------------
    # Aufbau
    # ------------------------------------------------------------------

    def _build(self):
        root = vbox(self, spacing=SP_3)
        root.addWidget(self._build_controls())

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self._build_results())
        split.addWidget(self._build_inspector())
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([790, 470])
        root.addWidget(split, 1)

    def _build_controls(self):
        card = Card(padding=SP_4, spacing=SP_3)
        row = hbox(spacing=SP_3)

        def field(label_text, widget, stretch=0):
            col = vbox(spacing=3)
            col.addWidget(Label(label_text.upper(), role="metaKey"))
            col.addWidget(widget)
            row.addLayout(col, stretch)
            return widget

        self.cmb_country = QComboBox()
        for code in COUNTRY_ORDER:
            self.cmb_country.addItem(COUNTRY_DISPLAY.get(code, COUNTRY_PRESETS[code]["label"]), code)
        self.cmb_country.currentIndexChanged.connect(self._on_country_changed)
        field("Country", self.cmb_country)

        self.cmb_query = QComboBox()
        self.cmb_query.setEditable(True)
        self.cmb_query.setInsertPolicy(QComboBox.NoInsert)
        self.cmb_query.lineEdit().setPlaceholderText("Pick a preset or type a term in the directory's language")
        self.cmb_query.lineEdit().returnPressed.connect(self.start_search)
        field("Industry / search term", self.cmb_query, 3)

        self.cmb_city = QComboBox()
        self.cmb_city.setEditable(True)
        self.cmb_city.setInsertPolicy(QComboBox.NoInsert)
        self.cmb_city.lineEdit().returnPressed.connect(self.start_search)
        field("City / region", self.cmb_city, 2)

        self.spn_limit = QSpinBox()
        self.spn_limit.setRange(5, 200)
        self.spn_limit.setValue(30)
        self.spn_limit.setFixedWidth(84)
        field("Max.", self.spn_limit)

        btn_col = vbox(spacing=3)
        btn_col.addWidget(Label(" ", role="metaKey"))
        self.btn_search = Button("Search leads", "search", variant="primary", on_click=self.start_search)
        btn_col.addWidget(self.btn_search)
        row.addLayout(btn_col)

        card.add_layout(row)

        # Zweite Zeile: was die Suche überspringt und worüber sie läuft.
        unten = hbox(spacing=SP_3)
        self.chk_nur_neue = QCheckBox("Only new companies")
        self.chk_nur_neue.setChecked(True)
        self.chk_nur_neue.setToolTip(
            "Skip companies that the same search has already found.\n"
            "The old results remain available in the history on the left.\n"
            "Turn off to rebuild the list from scratch.")
        unten.addWidget(self.chk_nur_neue)

        # Filter wirken nur auf die Anzeige, nie auf `self.leads`. Sonst würde
        # ein Filter den Verlaufseintrag und den Report beschneiden — und der
        # Nutzer verlöre Treffer, die er nur gerade nicht sehen wollte.
        unten.addSpacing(SP_3)
        self.spn_min_score = QSpinBox()
        self.spn_min_score.setRange(0, 100)
        self.spn_min_score.setPrefix("Min. score ")
        self.spn_min_score.setFixedWidth(130)
        self.spn_min_score.setToolTip("Hides results below this score.\n"
                                      "The list itself stays complete.")
        self.spn_min_score.valueChanged.connect(self._filter_anwenden)
        unten.addWidget(self.spn_min_score)

        self.chk_ohne_web = QCheckBox("Only without website")
        self.chk_ohne_web.setToolTip("For web design leads: only companies without "
                                     "their own website or with a broken one.")
        self.chk_ohne_web.stateChanged.connect(self._filter_anwenden)
        unten.addWidget(self.chk_ohne_web)

        self.chk_mit_mail = QCheckBox("Only with email")
        self.chk_mit_mail.stateChanged.connect(self._filter_anwenden)
        unten.addWidget(self.chk_mit_mail)

        unten.addSpacing(SP_3)
        unten.addWidget(Label("SCORE BY", role="metaKey"))
        self.cmb_profil = QComboBox()
        for schluessel, text in lead_score.PROFILE.items():
            self.cmb_profil.addItem(text, schluessel)
        self.cmb_profil.setToolTip(
            "What the score is based on. Switching costs no extra request —\n"
            "the raw data is stored in the lead, only the weighting changes.")
        self.cmb_profil.currentIndexChanged.connect(self._neu_bewerten)
        unten.addWidget(self.cmb_profil)

        unten.addStretch(1)
        self.badge_sichtbar = Badge("", "neutral")
        self.badge_sichtbar.hide()
        unten.addWidget(self.badge_sichtbar)
        self.proxy_bar = ProxyStatusBar(on_open=self._open_proxy_window)
        unten.addWidget(self.proxy_bar)
        card.add_layout(unten)
        return card

    # ------------------------------------------------------------------
    # Filter und Bewertung
    # ------------------------------------------------------------------

    def _passt(self, lead):
        if int(lead.get("score") or 0) < self.spn_min_score.value():
            return False
        if self.chk_mit_mail.isChecked() and (lead.get("email") or "-") == "-":
            return False
        if self.chk_ohne_web.isChecked():
            # „Ohne Website" schliesst die defekten mit ein — für die Akquise
            # ist eine tote Seite dasselbe Gespräch wie gar keine.
            if (lead.get("website") or "-") != "-" and lead.get("web_status") != "fehler":
                return False
        return True

    def _filter_anwenden(self):
        sichtbar = 0
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, COL_SCORE)
            lead = self._lead_von_id(cell.data(Qt.UserRole)) if cell else None
            passt = self._passt(lead) if lead else True
            self.table.setRowHidden(row, not passt)
            sichtbar += 1 if passt else 0

        if self.leads and sichtbar < len(self.leads):
            self.badge_sichtbar.setText(f"{sichtbar} of {len(self.leads)} visible")
            self.badge_sichtbar.show()
        else:
            self.badge_sichtbar.hide()

    def _sichtbare_leads(self):
        """Was der Nutzer gerade sieht — Grundlage für Export und Report.

        Wer filtert und dann exportiert, erwartet die gefilterte Liste. Steht
        kein Filter, ist es die ganze.
        """
        return [x for x in self.leads if self._passt(x)]

    def _lead_von_id(self, lead_id):
        platz = self._lead_pos.get(lead_id)
        if platz is not None and 0 <= platz < len(self.leads):
            lead = self.leads[platz]
            if lead["id"] == lead_id:
                return lead
        return next((x for x in self.leads if x["id"] == lead_id), None)

    def _score_farbe(self, score):
        farben = self._colors or {}
        if score >= 70:
            return farben.get("success", "#35c88f")
        if score >= 40:
            return farben.get("warning", "#e2b04a")
        return farben.get("text_muted", "#8b99ad")

    def _neu_bewerten(self):
        """Alle Leads mit dem gewählten Profil neu bewerten.

        Kostet keinen Netzverkehr: die Signale liegen im Lead, nur die
        Gewichtung wechselt. Genau dafür sind Signal und Gewicht getrennt.
        """
        profil = self.cmb_profil.currentData() or lead_score.STANDARD_PROFIL
        gewichte = self.ctx.settings.get("lead_score_gewichte") or {}
        for lead in self.leads:
            lead_score.bewerten(lead, profil, gewichte)

        sortierung = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        for lead in self.leads:
            row = self._row_for_id(lead["id"])
            if row >= 0:
                self._write_row(row, lead)
        self.table.setSortingEnabled(sortierung)
        self._filter_anwenden()
        if self.selected_lead:
            self._fill_inspector(self.selected_lead, reload_map=False)

    def on_settings_saved(self, _settings=None):
        """Nach dem Speichern der Einstellungen neu gewichten."""
        profil = (self.ctx.settings.get("lead_score_profil")
                  or lead_score.STANDARD_PROFIL)
        index = self.cmb_profil.findData(profil)
        if index >= 0 and index != self.cmb_profil.currentIndex():
            self.cmb_profil.setCurrentIndex(index)     # löst _neu_bewerten aus
        else:
            self._neu_bewerten()

    def _open_proxy_window(self):
        self.ctx.open_proxy_window()

    def refresh_proxy_status(self):
        # Bewusst der Pool des Fensters, nicht `self.proxy_pool`: Letzterer ist
        # None, sobald Proxys nicht für die Suche gelten — die Leiste soll aber
        # genau diesen Unterschied benennen können.
        self.proxy_bar.aktualisieren(self.ctx.settings, self.ctx.proxy_pool)

    def _build_results(self):
        card = Card("Companies found", padding=SP_4, spacing=SP_3)

        self.btn_report = IconButton("globe", "View as HTML report in the browser", on_click=self._show_report)
        card.add_action(self.btn_report)
        card.add_action(Button("CSV", "file-text", on_click=self._export_csv))
        card.add_action(Button("Excel", "grid", on_click=self._export_excel))
        card.add_action(Button("JSON", "code", on_click=self._export_json))
        card.add_action(Button("TXT", "file-text", on_click=self._export_txt))

        info = hbox(spacing=SP_2)
        self.badge_query = Badge("—", "accent")
        self.badge_count = Badge("0 results", "neutral")
        self.badge_email = Badge("0 with email", "success")
        self.badge_rated = Badge("0 with rating", "warning")
        self.badge_rated.setToolTip("Only verified ratings from the source page — "
                                    "no values are estimated.")
        self.badge_score_schnitt = Badge("Avg. score 0", "accent")
        self.badge_score_schnitt.setToolTip(
            "Average across all results, based on the selected profile.")
        self.badge_ohne_web = Badge("0 without website", "neutral")
        self.badge_ohne_web.setToolTip(
            "Companies without their own website or with a broken one — "
            "the most interesting group for web design leads.")
        for b in (self.badge_query, self.badge_count, self.badge_email,
                  self.badge_rated, self.badge_score_schnitt, self.badge_ohne_web):
            info.addWidget(b)
        info.addStretch(1)
        card.add_layout(info)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.itemSelectionChanged.connect(self._on_row_selected)

        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(70)
        header.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)  # Name bekommt den Rest
        for col in (COL_SCORE, COL_RATING, COL_PHONE, COL_EMAIL,
                    COL_TECH, COL_SOCIAL, COL_ADDRESS):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
        header.setMinimumSectionSize(58)
        for col, width in ((COL_SCORE, 62), (COL_RATING, 92), (COL_PHONE, 116),
                           (COL_EMAIL, 150), (COL_TECH, 128), (COL_SOCIAL, 84),
                           (COL_ADDRESS, 158)):
            self.table.setColumnWidth(col, width)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setSortingEnabled(False)   # erst nach dem Scan, sonst springen Zeilen

        self.table_empty = EmptyState(
            "briefcase", "No search started yet",
            "Choose an industry and a location, then click “Search leads”. "
            "Each result appears live in this list.")

        wrapper = QWidget()
        wl = vbox(wrapper, spacing=0)
        wl.addWidget(self.table)
        wl.addWidget(self.table_empty)
        self.table.hide()
        card.add(wrapper, 1)
        return card

    def _build_inspector(self):
        card = Card("Lead inspector", padding=SP_4, spacing=SP_3)

        self.btn_map_tab = IconButton("maximize", "Open map in a large tab",
                                      on_click=self._open_map_tab)
        card.add_action(self.btn_map_tab)

        self.lbl_name = Label("No company selected", role="leadName", wrap=True)
        card.add(self.lbl_name)

        sub = hbox(spacing=SP_2)
        self.badge_score = Badge("—", "neutral")
        self.badge_cat = Badge("—", "neutral")
        self.badge_rating = Badge("—", "warning")
        sub.addWidget(self.badge_score)
        sub.addWidget(self.badge_cat)
        sub.addWidget(self.badge_rating)
        sub.addStretch(1)
        card.add_layout(sub)

        self.row_phone = MetaRow("phone", "Phone")
        self.row_email = MetaRow("mail", "Email")
        self.row_person = MetaRow("user", "Contact person")
        self.row_address = MetaRow("map-pin", "Address")
        self.row_website = MetaRow("link", "Website", link=True)
        self.row_social = MetaRow("share", "Social Media")
        self.row_tech = MetaRow("monitor", "Website tech")
        for row in (self.row_phone, self.row_email, self.row_person,
                    self.row_address, self.row_website, self.row_social,
                    self.row_tech):
            row.copy_requested.connect(self._copy)
            card.add(row)

        # Die Begründung ist der eigentliche Wert des Scores: eine Zahl ohne
        # Herleitung wäre genau die Schätzung, die dieses Programm vermeidet.
        self.lbl_gruende = Label("", role="hint", wrap=True)
        card.add(self.lbl_gruende)

        actions = hbox(spacing=SP_2)
        self.btn_open_site = Button("Open website", "globe", on_click=self._open_website)
        self.btn_open_maps = Button("Google Maps", "map-pin", on_click=self._open_maps)
        actions.addWidget(self.btn_open_site)
        actions.addWidget(self.btn_open_maps)
        actions.addStretch(1)
        card.add_layout(actions)

        # Eingebettete, echte Karte
        self.map_stack = QStackedWidget()
        self.map_empty = EmptyState("map-pin", "Location preview",
                                    "Select a company on the left — the map then loads here.")
        self.map_view = BrowserView(self.browser_panel)
        self.map_view.setMinimumHeight(260)
        self.map_stack.addWidget(self.map_empty)
        self.map_stack.addWidget(self.map_view)
        card.add(self.map_stack, 1)

        return card

    # ------------------------------------------------------------------
    # Suche
    # ------------------------------------------------------------------

    def _on_country_changed(self, _index):
        code = self.cmb_country.currentData() or "CH"
        preset = COUNTRY_PRESETS.get(code, COUNTRY_PRESETS["GLOBAL"])

        anzeige = [QUERY_DISPLAY.get(q, q) for q in preset["queries"]]
        for combo, values in ((self.cmb_query, anzeige), (self.cmb_city, preset["cities"])):
            current = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(values)
            combo.setCurrentText(current if current else values[0])
            combo.blockSignals(False)

        if not self.cmb_query.currentText():
            self.cmb_query.setCurrentText(anzeige[0])
        if not self.cmb_city.currentText():
            self.cmb_city.setCurrentText(preset["cities"][0])

    def start_search(self):
        if self.task.is_running():
            self.task.stop()
            return

        query = suchbegriff(self.cmb_query.currentText())
        location = self.cmb_city.currentText().strip()
        code = self.cmb_country.currentData() or "CH"

        if not query:
            self.ctx.toast("Please enter a search term.", "warning")
            self.cmb_query.setFocus()
            return

        # Dieselbe Suche noch einmal? Dann interessiert nur, was seither
        # dazugekommen ist. Die schon bekannten Firmen stehen im Verlauf und
        # sind von dort aus mit einem Klick wieder da.
        bekannt = None
        if self.chk_nur_neue.isChecked():
            bekannt = lead_history.bekannte_firmen(query, location, code)
            if bekannt:
                frueher = lead_history.frueher_gesucht(query, location, code)
                self.ctx.log(
                    f"“{query}” in {location} last ran {zeitform(frueher.get('zeit'))} — "
                    f"companies already found will be skipped.", "info")

        self._such_query, self._such_ort, self._such_land = query, location, code
        self._such_start = time.time()

        self.leads.clear()
        self._lead_pos.clear()
        self.selected_lead = None
        self.table.setSortingEnabled(False)
        self._leeren()
        self._sync_badges(query)
        self._clear_inspector()

        self.btn_search.setText("Cancel")
        self.btn_search.set_variant("danger")
        self.btn_search.set_icon_name("stop")
        self.ctx.set_busy(True)
        self.ctx.set_status(f"Searching “{query}” in {location} …")
        self.ctx.log(f"Lead search: {query} · {location} · {code}", "accent")

        self.task.start(query, location, code, self.spn_limit.value(), self.proxy_pool,
                        threads=int(self.ctx.settings.get("threads", 8)),
                        bekannte_firmen=bekannt,
                        einstellungen=self.ctx.settings,
                        lead_cache=getattr(self.ctx, "lead_cache", None))
        self.ctx.update_action_button()

    def _on_lead_found(self, lead):
        existing = self._lead_pos.get(lead["id"])
        if existing is None:
            self.leads.append(lead)
            self._lead_pos[lead["id"]] = len(self.leads) - 1
            self._append_row(lead)
        else:
            self.leads[existing] = lead
            row = self._row_for_id(lead["id"])
            if row >= 0:
                self._write_row(row, lead)
            if self.selected_lead and self.selected_lead["id"] == lead["id"]:
                self._fill_inspector(lead, reload_map=False)

        self.table.show()
        self.table_empty.hide()
        self._sync_badges()
        self.ctx.set_status(f"{len(self.leads)} companies found …")

    def _on_finished(self, total):
        self.btn_search.setText("Search leads")
        self.btn_search.set_variant("primary")
        self.btn_search.set_icon_name("search")
        self.ctx.set_busy(False)

        rated = sum(1 for x in self.leads if x.get("rating") is not None)
        alt = getattr(self.task, "uebersprungen", 0)
        self.ctx.set_status(f"{total} companies · {rated} with rating"
                            + (f" · {alt} already known" if alt else ""))
        if total:
            self.ctx.toast(
                (f"{total} new companies — {alt} were already known from earlier searches"
                 if alt else f"{total} companies found, {rated} with a verified rating"),
                "success")
            self._in_verlauf_sichern()
        elif alt:
            # Kein Treffer, aber es wurde etwas übersprungen: nichts Neues da.
            self.ctx.toast(f"Nothing new — all {alt} companies found are already "
                           f"in the history. Available there with one click.", "info")
        else:
            self.ctx.toast("No results — try a different term or location.", "warning")

        # Jetzt darf sortiert werden (z. B. nach Bewertung absteigend).
        self.table.setSortingEnabled(True)
        self._sync_badges()
        self.ctx.update_action_button()

    # ------------------------------------------------------------------
    # Suchverlauf
    # ------------------------------------------------------------------

    def _in_verlauf_sichern(self):
        dauer = time.time() - self._such_start if self._such_start else None
        kopf = lead_history.speichern(self._such_query, self._such_ort,
                                      self._such_land, self.leads, dauer)
        if kopf:
            self.ctx.refresh_search_history()

    def load_from_history(self, eintrag_id):
        """Ein gespeichertes Ergebnis zurück in die Tabelle holen."""
        if self.task.is_running():
            self.ctx.toast("Finish the running search first.", "warning")
            return
        leads = lead_history.laden(eintrag_id)
        if not leads:
            self.ctx.toast("This search can no longer be loaded.", "error")
            self.ctx.refresh_search_history()
            return

        kopf = next((x for x in lead_history.liste() if x.get("id") == eintrag_id), {})
        query = kopf.get("query", "")
        ort = kopf.get("location", "")
        if query:
            self.cmb_query.setCurrentText(QUERY_DISPLAY.get(query, query))
        if ort:
            self.cmb_city.setCurrentText(ort)
        land = kopf.get("country")
        if land:
            index = self.cmb_country.findData(land)
            if index >= 0:
                self.cmb_country.setCurrentIndex(index)

        self.leads = [dict(x) for x in leads]
        # Der Score wird beim Laden neu gerechnet und nicht mitgespeichert: er
        # hängt am Profil und den Gewichten des Nutzers, nicht an der Firma.
        # Suchen von vor dem Umbau haben `web_status = "-"` und bekommen
        # dadurch nur Punkte für ihre Kontaktdaten — über ungeprüfte Technik
        # wird nichts behauptet.
        profil = self.cmb_profil.currentData() or lead_score.STANDARD_PROFIL
        gewichte = self.ctx.settings.get("lead_score_gewichte") or {}
        for lead in self.leads:
            lead_score.bewerten(lead, profil, gewichte)

        self._neu_indizieren()
        self.selected_lead = None
        self.table.setSortingEnabled(False)
        self._leeren()
        for lead in self.leads:
            self._append_row(lead)
        self.table.setSortingEnabled(True)
        # Ohne das bleibt die Tabelle verborgen und die Leermeldung stehen —
        # der Verlauf lud dann sichtbar ins Nichts, obwohl die Zeilen da waren.
        self.table.setVisible(bool(self.leads))
        self.table_empty.setVisible(not self.leads)
        self._filter_anwenden()
        self._clear_inspector()
        self._sync_badges(query)
        self.ctx.update_action_button()

        rated = sum(1 for x in self.leads if x.get("rating") is not None)
        self.ctx.set_status(f"{len(self.leads)} companies · {rated} with rating "
                            f"(from history)")
        self.ctx.toast(f"“{query}” loaded from history — {len(self.leads)} companies, "
                       f"no new request.", "success")
        self.ctx.log(f"History loaded: {query} · {ort} · {len(self.leads)} companies", "accent")

    # ------------------------------------------------------------------
    # Tabelle
    # ------------------------------------------------------------------

    @staticmethod
    def _cells(lead):
        def show(value):
            return value if value and value != "-" else "—"

        return [
            str(int(lead.get("score") or 0)),
            lead.get("name", ""),
            format_rating(lead.get("rating"), lead.get("rating_count")),
            show(lead.get("phone")),
            show(lead.get("email")),
            _technik_text(lead),
            show(lead.get("social")),
            show(lead.get("address")),
        ]

    def _row_for_id(self, lead_id):
        """Zeile über die Lead-ID finden.

        Zuerst im Verzeichnis. Beim Sortieren wandern die Zeilen, ohne dass
        das Verzeichnis etwas davon mitbekommt — deshalb wird der Fund noch
        gegengeprüft und notfalls doch gesucht.
        """
        zeile = self._row_by_lead.get(lead_id, -1)
        if 0 <= zeile < self.table.rowCount():
            cell = self.table.item(zeile, COL_SCORE)
            if cell and cell.data(Qt.UserRole) == lead_id:
                return zeile

        for row in range(self.table.rowCount()):
            cell = self.table.item(row, COL_SCORE)
            if cell and cell.data(Qt.UserRole) == lead_id:
                self._row_by_lead[lead_id] = row
                return row
        return -1

    def _leeren(self):
        """Tabelle und Verzeichnisse gemeinsam zurücksetzen."""
        self.table.setRowCount(0)
        self._row_by_lead.clear()

    def _neu_indizieren(self):
        """Plätze in `self.leads` neu durchnummerieren."""
        self._lead_pos = {x["id"]: i for i, x in enumerate(self.leads)}

    def _append_row(self, lead):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._row_by_lead[lead["id"]] = row
        self._write_row(row, lead)
        if not self._passt(lead):
            self.table.setRowHidden(row, True)

    def _write_row(self, row, lead):
        values = self._cells(lead)
        website = lead.get("website", "-")
        for col, value in enumerate(values):
            item = QTableWidgetItem(value)
            if col == COL_SCORE:
                # Die Lead-Id hängt an der ersten Spalte — dort sucht sie
                # `_row_for_id`, und dort findet sie auch die Auswahl.
                item.setData(Qt.UserRole, lead["id"])
                score = int(lead.get("score") or 0)
                item.setData(Qt.EditRole, score)      # numerisch sortieren
                item.setData(Qt.DisplayRole, str(score))
                item.setTextAlignment(Qt.AlignCenter)
                item.setForeground(QBrush(QColor(self._score_farbe(score))))
                item.setToolTip(lead_score.zusammenfassen(lead.get("score_gruende")))
            elif col == COL_NAME:
                tip = lead.get("name", "")
                if website != "-":
                    tip += f"\n{website}"
                item.setToolTip(tip)
            elif col == COL_SOCIAL:
                links = lead.get("social_links") or {}
                item.setData(Qt.EditRole, len(links))
                item.setData(Qt.DisplayRole, value)
                item.setToolTip("\n".join(f"{k}: {v}" for k, v in links.items())
                                or "no profiles found")
            elif col == COL_TECH:
                item.setToolTip(_technik_tooltip(lead))
            elif col == COL_RATING:
                # Numerisch sortieren statt alphabetisch; ohne Bewertung nach hinten.
                rating = lead.get("rating")
                item.setData(Qt.EditRole, float(rating) if rating is not None else -1.0)
                item.setData(Qt.DisplayRole, value)
                item.setTextAlignment(Qt.AlignCenter)
                source = lead.get("rating_source") or ""
                item.setToolTip(f"Source: {source}" if source
                                else "No verified rating for this entry")
            self.table.setItem(row, col, item)

    def _sync_badges(self, query=None):
        if query is not None:
            self.badge_query.setText(query.upper())
        elif self.leads:
            self.badge_query.setText(self.leads[0].get("category", "—").upper())
        self.badge_count.setText(f"{len(self.leads)} results")
        with_email = sum(1 for x in self.leads if x.get("email", "-") != "-")
        self.badge_email.setText(f"{with_email} with email")
        rated = sum(1 for x in self.leads if x.get("rating") is not None)
        self.badge_rated.setText(f"{rated} with rating")
        schnitt = (round(sum(int(x.get("score") or 0) for x in self.leads) / len(self.leads))
                   if self.leads else 0)
        self.badge_score_schnitt.setText(f"Avg. score {schnitt}")
        ohne_web = sum(1 for x in self.leads
                       if (x.get("website") or "-") == "-"
                       or x.get("web_status") == "fehler")
        self.badge_ohne_web.setText(f"{ohne_web} without website")

    def _on_row_selected(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        cell = self.table.item(rows[0].row(), 0)
        if not cell:
            return
        lead = next((x for x in self.leads if x["id"] == cell.data(Qt.UserRole)), None)
        if lead:
            self.selected_lead = lead
            self._fill_inspector(lead)
            # Qt scrollt beim Auswählen zur aktuellen Zelle — der Name soll sichtbar bleiben.
            self.table.horizontalScrollBar().setValue(0)

    # ------------------------------------------------------------------
    # Inspector
    # ------------------------------------------------------------------

    def _clear_inspector(self):
        self.lbl_name.setText("No company selected")
        self.badge_cat.setText("—")
        self.badge_rating.setText("—")
        self.badge_score.setText("—")
        self.lbl_gruende.setText("")
        for row in (self.row_phone, self.row_email, self.row_person,
                    self.row_address, self.row_website, self.row_social,
                    self.row_tech):
            row.set_value("-")
        self.map_stack.setCurrentWidget(self.map_empty)

    def _fill_inspector(self, lead, reload_map=True):
        self.lbl_name.setText(lead.get("name", ""))
        self.badge_cat.setText(lead.get("location", "—") or "—")

        score = int(lead.get("score") or 0)
        self.badge_score.setText(f"Score {score}")
        self.badge_score.set_tone("success" if score >= 70
                                  else "warning" if score >= 40 else "neutral")
        self.badge_score.setToolTip(lead_score.PROFILE.get(
            lead.get("score_profil"), "not scored yet"))
        self.lbl_gruende.setText(lead_score.zusammenfassen(
            lead.get("score_gruende"), hoechstens=8))

        rating, count = lead.get("rating"), lead.get("rating_count")
        source = lead.get("rating_source") or ""
        if rating is None:
            self.badge_rating.setText("no rating")
            self.badge_rating.set_tone("neutral")
            self.badge_rating.setToolTip("The source page has no rating "
                                         "for this entry.")
        else:
            self.badge_rating.setText(f"★ {format_rating(rating, count)}")
            self.badge_rating.set_tone("warning")
            self.badge_rating.setToolTip(f"Source: {source}" if source else "")
        self.row_phone.set_value(lead.get("phone"))
        mail = lead.get("email") or "-"
        zweite = lead.get("email2") or "-"
        self.row_email.set_value(f"{mail}  ·  {zweite}" if zweite != "-" else mail)
        person = lead.get("contact_person") or "-"
        rolle = lead.get("contact_role") or "-"
        self.row_person.set_value(f"{person} ({rolle})" if person != "-" and rolle != "-"
                                  else person)
        self.row_address.set_value(lead.get("address"))
        self.row_website.set_value(lead.get("website"))
        links = lead.get("social_links") or {}
        self.row_social.set_value(" · ".join(links.values()) if links else "-")
        self.row_tech.set_value(_technik_tooltip(lead).replace("\n", "  ·  ")
                                if (lead.get("web_status") or "-") == "ok" else "-")

        has_site = lead.get("website", "-") != "-"
        self.btn_open_site.setEnabled(has_site)

        if reload_map and self._colors and self.map_view is not None:
            self.map_view.setHtml(webpages.map_page(lead, self._colors, compact=True),
                                  QUrl(webpages.MAP_BASE_URL))
            self.map_stack.setCurrentWidget(self.map_view)

    def _open_map_tab(self):
        if not self.selected_lead:
            self.ctx.toast("Select a company first.", "warning")
            return
        self.ctx.render_html(
            webpages.map_page(self.selected_lead, self._colors),
            f"Map — {self.selected_lead['name']}",
            base_url=webpages.MAP_BASE_URL, new_tab=True)

    def _open_website(self):
        if self.selected_lead and self.selected_lead.get("website", "-") != "-":
            self.ctx.open_in_browser(self.selected_lead["website"], new_tab=True)
        else:
            self.ctx.toast("No website is stored for this lead.", "warning")

    def _open_maps(self):
        if self.selected_lead:
            self.ctx.open_in_browser(webpages.maps_search_url(self.selected_lead), new_tab=True)

    def _copy(self, text):
        # In der Zwischenablage liegt der Text schon — `MetaRow` erledigt das
        # selbst. Hier bleibt nur die Meldung, die es nur auf dieser Seite gibt.
        if text and text != "—":
            self.ctx.toast("Copied", "success")

    def _show_report(self):
        if not self.leads:
            self.ctx.toast("No leads yet.", "warning")
            return
        self.ctx.render_html(
            webpages.leads_report(self.leads, self.cmb_query.currentText(),
                                  self.cmb_city.currentText(), self._colors),
            "Lead report", new_tab=True)

    # ------------------------------------------------------------------
    # Kontextmenü
    # ------------------------------------------------------------------

    def _show_context_menu(self, pos):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        cell = self.table.item(rows[0].row(), 0)
        lead = next((x for x in self.leads if x["id"] == cell.data(Qt.UserRole)), None)
        if not lead:
            return

        muted = (self._colors or {}).get("text_muted", "#8b99ad")
        menu = QMenu(self)
        if lead.get("website", "-") != "-":
            menu.addAction(icons.icon("globe", muted, 15), "Open website in browser",
                           lambda: self.ctx.open_in_browser(lead["website"], new_tab=True))
        menu.addAction(icons.icon("map-pin", muted, 15), "Open map",
                       lambda: self.ctx.render_html(webpages.map_page(lead, self._colors),
                                                    f"Map — {lead['name']}",
                                                    base_url=webpages.MAP_BASE_URL, new_tab=True))
        menu.addSeparator()
        for key, icon_name, label in (("phone", "phone", "Phone"),
                                      ("email", "mail", "Email"),
                                      ("address", "map-pin", "Address")):
            value = lead.get(key, "-")
            if value and value != "-":
                menu.addAction(icons.icon(icon_name, muted, 15), f"Copy {label.lower()}",
                               lambda v=value: self._copy(v))
        menu.addSeparator()
        menu.addAction(icons.icon("trash", muted, 15), "Remove from list",
                       lambda: self._remove_lead(lead))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _remove_lead(self, lead):
        self.leads = [x for x in self.leads if x["id"] != lead["id"]]
        self._neu_indizieren()
        if self.selected_lead and self.selected_lead["id"] == lead["id"]:
            self.selected_lead = None
            self._clear_inspector()

        was_sorted = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self._leeren()
        for x in self.leads:
            self._append_row(x)
        self.table.setSortingEnabled(was_sorted)
        self._sync_badges()
        if not self.leads:
            self.table.hide()
            self.table_empty.show()

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def _ask_path(self, title, default_ext, filter_text):
        if not self._sichtbare_leads():
            self.ctx.toast("No leads to export.", "warning")
            return None
        suggested = f"leads_{time.strftime('%Y-%m-%d_%H%M')}{default_ext}"
        path, _ = QFileDialog.getSaveFileName(
            self, title, str(Path.home() / "Downloads" / suggested), filter_text)
        return path or None

    def _report_export(self, path):
        self.ctx.toast(f"Exported: {Path(path).name}", "success")
        self.ctx.log(f"Export saved: {path}", "success")

    def _export_csv(self):
        path = self._ask_path("Save as CSV", ".csv", "CSV file (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                f.write("sep=;\n")
                writer = csv.DictWriter(f, fieldnames=[k for k, _ in EXPORT_FIELDS],
                                        delimiter=";", extrasaction="ignore")
                writer.writerow({k: label for k, label in EXPORT_FIELDS})
                for lead in self._sichtbare_leads():
                    writer.writerow({k: export_wert(lead, k) for k, _ in EXPORT_FIELDS})
                f.write(QUELLENHINWEIS_CSV)
            self._report_export(path)
        except OSError as e:
            self.ctx.toast(f"Saving failed: {e}", "error")

    def _export_json(self):
        path = self._ask_path("Save as JSON", ".json", "JSON file (*.json)")
        if not path:
            return
        try:
            # JSON bleibt roh — dort sind auch social_links und score_gruende
            # drin, und ein Programm liest True lieber als „ja".
            daten = {"hinweis": QUELLENHINWEIS, "leads": self._sichtbare_leads()}
            with open(path, "w", encoding="utf-8") as f:
                json.dump(daten, f, indent=2, ensure_ascii=False)
            self._report_export(path)
        except OSError as e:
            self.ctx.toast(f"Saving failed: {e}", "error")

    def _export_txt(self):
        path = self._ask_path("Save as text", ".txt", "Text file (*.txt)")
        if not path:
            return
        leads = self._sichtbare_leads()
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("=" * 76 + "\n")
                f.write(f"BUSINESS LEADS · {time.strftime('%d.%m.%Y %H:%M')}\n")
                f.write(f"{len(leads)} companies\n")
                f.write("=" * 76 + "\n\n")
                for i, lead in enumerate(leads, 1):
                    f.write(f"{i}. {lead['name']}\n")
                    for key, label in EXPORT_FIELDS:
                        if key == "name":
                            continue
                        f.write(f"   {label:<22}{export_wert(lead, key)}\n")
                    gruende = lead.get("score_gruende") or []
                    if gruende:
                        f.write("   Score breakdown:\n")
                        for g in gruende:
                            f.write(f"     {g['punkte']:+4d}  {g['text']}\n")
                    f.write("-" * 76 + "\n\n")
                f.write(QUELLENHINWEIS + "\n")
            self._report_export(path)
        except OSError as e:
            self.ctx.toast(f"Saving failed: {e}", "error")

    def _export_excel(self):
        path = self._ask_path("Save as Excel", ".xls", "Excel spreadsheet (*.xls)")
        if not path:
            return

        def esc(v):
            return (str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

        head = """<?xml version="1.0" encoding="UTF-8"?>
<?mso-application progid="Excel.Sheet"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"
 xmlns:o="urn:schemas-microsoft-com:office:office"
 xmlns:x="urn:schemas-microsoft-com:office:excel"
 xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">
 <Styles>
  <Style ss:ID="Header">
   <Font ss:FontName="Segoe UI" ss:Size="11" ss:Color="#FFFFFF" ss:Bold="1"/>
   <Interior ss:Color="#1E3A8A" ss:Pattern="Solid"/>
   <Alignment ss:Horizontal="Left" ss:Vertical="Center"/>
  </Style>
  <Style ss:ID="RowEven">
   <Font ss:FontName="Segoe UI" ss:Size="10" ss:Color="#0F172A"/>
   <Interior ss:Color="#FFFFFF" ss:Pattern="Solid"/>
  </Style>
  <Style ss:ID="RowOdd">
   <Font ss:FontName="Segoe UI" ss:Size="10" ss:Color="#0F172A"/>
   <Interior ss:Color="#F3F6FA" ss:Pattern="Solid"/>
  </Style>
 </Styles>
 <Worksheet ss:Name="Business Leads">
  <Table>
"""
        # Eine Breite je Feld — die Liste wird aus EXPORT_FIELDS abgeleitet und
        # kann deshalb nicht mehr dahinter zurückfallen. Vorher standen hier
        # neun feste Werte für elf Spalten.
        BREITEN = {"name": 220, "category": 150, "phone": 130, "email": 190,
                   "email2": 170, "address": 240, "website": 210,
                   "contact_person": 150, "maps_url": 260, "score": 55,
                   "web_cms": 120, "social": 110, "source": 110}
        head += "".join(f'   <Column ss:Width="{BREITEN.get(k, 100)}"/>\n'
                        for k, _ in EXPORT_FIELDS)
        head += '   <Row ss:Height="26">\n'
        head += "".join(f'    <Cell ss:StyleID="Header"><Data ss:Type="String">{label}</Data></Cell>\n'
                        for _, label in EXPORT_FIELDS)
        head += "   </Row>\n"

        rows = ""
        for idx, lead in enumerate(self._sichtbare_leads()):
            style = "RowEven" if idx % 2 == 0 else "RowOdd"
            rows += '   <Row ss:Height="20">\n'
            rows += "".join(
                f'    <Cell ss:StyleID="{style}"><Data ss:Type="String">'
                f'{esc(export_wert(lead, k))}</Data></Cell>\n'
                for k, _ in EXPORT_FIELDS)
            rows += "   </Row>\n"
        rows += ('   <Row ss:Height="18">\n    <Cell ss:StyleID="RowEven">'
                 f'<Data ss:Type="String">{esc(QUELLENHINWEIS)}</Data></Cell>\n   </Row>\n')

        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(head + rows + "  </Table>\n </Worksheet>\n</Workbook>")
            self._report_export(path)
        except OSError as e:
            self.ctx.toast(f"Saving failed: {e}", "error")

    # ------------------------------------------------------------------

    def set_proxy_pool(self, pool):
        self.proxy_pool = pool

    def shutdown(self):
        """Eingebettete Karte abbauen, bevor das Chromium-Profil freigegeben wird."""
        if self.map_view is not None:
            self.map_view.stop()
            self.map_view.setPage(None)
            self.map_view.deleteLater()
            self.map_view = None

    def apply_palette(self, c):
        self._colors = c
        if self.selected_lead:
            self._fill_inspector(self.selected_lead)
