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
                                       self._card_custom_filter()]), "Filters")
        # Eigener Reiter: die Liste lebt von Höhe. Zusammen mit den anderen
        # Filterkarten lag ihr Eingabefeld unter der Kante.
        self.tabs.addTab(self._reiter([self._card_blacklist()], dehnbar=0), "Blocklist")
        self.tabs.addTab(self._reiter([self._card_lead_quellen(),
                                       self._card_lead_anreichern(),
                                       self._card_lead_score()]), "Leads")
        self.tabs.addTab(self._reiter([self._card_cache(), self._card_lead_cache()]),
                         "Cache")
        self.helfer_karte = HelferKarte(self.ctx)
        self.tabs.addTab(self._reiter([self.helfer_karte]), "Helpers")
        self.tabs.addTab(self._reiter([self._card_appearance(), self._card_stream_proof()]),
                         "Appearance")
        root.addWidget(self.tabs, 1)

        buttons = hbox(spacing=SP_2)
        self.btn_reset = Button("Restore defaults", "rotate-ccw", on_click=self._reset)
        buttons.addWidget(self.btn_reset)
        buttons.addStretch(1)
        self.lbl_status = Label("", role="hint")
        buttons.addWidget(self.lbl_status)
        buttons.addWidget(Button("Discard", "rotate-ccw", on_click=self.reload))
        buttons.addWidget(Button("Save", "save", variant="primary", on_click=self._save))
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
        card = Card("Reach & speed", padding=SP_4, spacing=SP_3)
        # Die Stufe unter 1 ist „unbegrenzt" (gespeichert als 0, gezeigt als ∞) —
        # die Obergrenze braucht das Feld nur, weil Qt eine verlangt.
        self.spn_depth = self._spin(TIEFE_UNBEGRENZT, 999)
        self.spn_depth.setSpecialValueText(tiefe_text(TIEFE_UNBEGRENZT))
        self.spn_depth.valueChanged.connect(self._tiefe_tooltip)
        self._tiefe_tooltip(self.spn_depth.value())
        self.spn_threads = self._spin(1, 32)

        self._labeled(card.body_layout, "Scan depth", self.spn_depth,
                      "1 = only the given page · 2 = plus all of its subpages · "
                      "∞ = no limit (one step below 1)")
        self._labeled(card.body_layout, "Parallel threads", self.spn_threads,
                      "Applies to downloads, reading resolutions and lead research. "
                      "More threads are faster but put more load on the target. "
                      "How many pages render at once is set below")
        return card

    def _tiefe_tooltip(self, wert):
        """Der Tooltip sagt, was die gerade eingestellte Tiefe bedeutet.

        Beim ∞ vor allem das, was man einem Zeichen nicht ansieht: dass die
        Seite nie verlassen wird, und dass es auf Seiten mit endlosen Listen
        kein natürliches Ende gibt.
        """
        if wert <= TIEFE_UNBEGRENZT:
            text = ("∞ — unlimited scan depth\n"
                    "Crawls level by level until no new subpages\n"
                    "turn up. The site itself is never left,\n"
                    "and no subpage is visited twice.\n"
                    "With endless lists (page 1, 2, 3 …) the scan does not end\n"
                    "on its own — press Stop; what was found stays in the list.")
        elif wert == 1:
            text = "1 — only the given page\nOne step lower: ∞ (unlimited)"
        else:
            text = (f"{wert} — the page and its subpages down to level {wert}\n"
                    "Below 1: ∞ (unlimited)")
        self.spn_depth.setToolTip(text)

    def _card_profile(self):
        """Übersicht der gemerkten Scan-Profile.

        Gemerkt und gelöscht wird auf der Medien-Seite, wo man scannt. Hier
        steht, was es überhaupt gibt — ein Profil, das die Tiefe einer Seite
        still verdreifacht und nirgends auftaucht, wäre dieselbe Falle wie ein
        vergessenes Sperrmuster.
        """
        card = Card("Saved scan profiles", padding=SP_4, spacing=SP_3)
        card.add(Label(
            'Depth, JS rendering and media types can differ per site. '
            'Profiles are created with the "Profile" button on the '
            'Media page; here you can review and remove them.',
            role="hint", wrap=True))

        self.tab_profile = QTableWidget(0, 2)
        self.tab_profile.setHorizontalHeaderLabels(["Site", "Overrides"])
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
        zeile.addWidget(Button("Remove selected", "trash",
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
                teile.append(f"Depth {tiefe_text(p['depth'])}")
            if "render" in p:
                teile.append("JS on" if p["render"] else "JS off")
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
        card = Card("JS rendering", padding=SP_4, spacing=SP_3)
        card.add(Label("Only applies when “JS rendering” is turned on on the Media "
                       "page — otherwise the page is simply fetched.",
                       role="hint", wrap=True))

        self.spn_scroll = self._spin(0, 100)
        self._labeled(card.body_layout, "Load-more rounds", self.spn_scroll,
                      "How often to scroll and press “Load more” before reading. "
                      "0 turns loading more off. On endless feeds this number "
                      "decides where to stop")

        self.spn_page_timeout = self._spin(5, 120, 92, " s")
        self._labeled(card.body_layout, "Time limit per page", self.spn_page_timeout,
                      "Emergency brake: the longest a page may load and load more. "
                      "After that, whatever is there gets read — "
                      "instead of waiting forever")

        card.add(divider())

        self.chk_pool = QCheckBox("Render several pages at once")
        card.add(self.chk_pool)
        self.spn_browsers = self._spin(2, 8)
        self._labeled(card.body_layout, "Number of render browsers", self.spn_browsers,
                      "They are only started when several pages are actually "
                      "waiting at once")
        card.add(Label(
            "⚠ Only takes effect from scan depth 2 — a single page is always built by one "
            "browser alone, so the setting does nothing there. Each extra browser "
            "needs 200–300 MB of RAM and its own CPU time, and the target site "
            "gets that many more requests at once. Too many for the computer, "
            "and every single page gets slower instead of faster. Stopping also "
            "takes a moment longer. If in doubt, leave it at 3.",
            role="hint", wrap=True))

        card.add(divider())

        self.chk_block_images = QCheckBox(
            "Don't load image data  (faster and leaner)")
        card.add(self.chk_block_images)
        card.add(Label("The scan only needs the addresses — they are in the page text "
                       "long before an image has loaded. A very few sites tie their "
                       "loading more to fully loaded images and then return less. "
                       "Takes effect from the next scan.", role="hint", wrap=True))

        self.chk_block_ads = QCheckBox(
            "Don't load ads and trackers  (faster page loads)")
        card.add(self.chk_block_ads)
        card.add(Label("The render browser loads nothing from known ad, tracker and "
                       "mining domains — the same lists as in the built-in browser. "
                       "Ad videos then no longer end up in the results either. "
                       "If a site suddenly finds less, try turning this "
                       "off.", role="hint", wrap=True))

        card.add(divider())
        self.chk_chrome_tarnung = QCheckBox(
            "HTTP requests with Chrome fingerprint  (fewer bot-protection blocks)")
        card.add(self.chk_chrome_tarnung)
        card.add(Label("Even without a render browser, the scanner connects the way "
                       "Chrome does. Sites behind Cloudflare & co. then reject it less "
                       "often. Needs the curl_cffi package — without it, loading works "
                       "as before.", role="hint", wrap=True))

        self.chk_pool.toggled.connect(self.spn_browsers.setEnabled)
        return card

    def _card_auto_filter(self):
        card = Card("Filter out automatically", padding=SP_4, spacing=SP_2)
        self.chk_junk = QCheckBox("Favicons, logos and UI icons")
        self.chk_svg = QCheckBox("SVG files  (vector graphics: icons, logos, illustrations)")
        card.add(self.chk_junk)
        card.add(self.chk_svg)
        card.add(Label("Detected by file name and path. Whatever is filtered here "
                       "never shows up in the results.", role="hint", wrap=True))

        card.add(divider())
        self.chk_thumbs = QCheckBox("Resolve thumbnails to full size")
        card.add(self.chk_thumbs)
        card.add(Label("photo-150x150.jpg becomes photo.jpg — the scan then takes the "
                       "original file instead of the scaled-down preview.",
                       role="hint", wrap=True))

        card.add(divider())
        self.chk_webp_gif = QCheckBox("Treat WebP files as GIFs")
        card.add(self.chk_webp_gif)
        card.add(Label("Whether a WebP is animated is only known once the file "
                       "has been measured — until then it counts as an image. On sites "
                       "that only show animated WebP, the whole list therefore starts "
                       "out under “Images”. When checked, they count as GIFs from the "
                       "start and go to the GIF folder too. Leave off "
                       "normally: most WebP files on the web are still images.",
                       role="hint", wrap=True))

        card.add(divider())
        self.chk_beste_variante = QCheckBox("List only the largest resolution per file")
        card.add(self.chk_beste_variante)
        card.add(Label("Many sites embed the same file several times: clip_1280.mp4, "
                       "clip_640.mp4, clip_480.mp4. When checked, only clip_1280.mp4 "
                       "is listed. The size is read from the end of the file name "
                       "(1280, 720p, 1920x1080, hd) — files without one always "
                       "stay.", role="hint", wrap=True))
        return card

    def _card_custom_filter(self):
        card = Card("Filter out custom file names", padding=SP_4, spacing=SP_3)
        self.chk_custom_names = QCheckBox("Skip files with these names")
        card.add(self.chk_custom_names)
        card.add(Label(
            "Separate names with commas or line breaks. A part is enough: "
            "“banner” also matches banner-2024.jpg. Wildcards are allowed, "
            "e.g. header-*.png.", role="hint", wrap=True))

        self.txt_custom_names = QPlainTextEdit()
        self.txt_custom_names.setPlaceholderText("banner, header-*.png\nteam-photo")
        self.txt_custom_names.setFixedHeight(96)
        card.add(self.txt_custom_names)

        row = hbox(spacing=SP_2)
        self.lbl_custom_count = Label("0 names", role="hint")
        row.addWidget(self.lbl_custom_count)
        row.addStretch(1)
        row.addWidget(Button("Clear list", "trash",
                             on_click=lambda: self.txt_custom_names.setPlainText("")))
        card.add_layout(row)

        self.txt_custom_names.textChanged.connect(self._update_custom_count)
        self.chk_custom_names.toggled.connect(self.txt_custom_names.setEnabled)
        return card

    def _update_custom_count(self):
        namen = parse_filter_names(self.txt_custom_names.toPlainText())
        self.lbl_custom_count.setText(f"{len(namen)} names" if len(namen) != 1 else "1 name")

    def _card_limits(self):
        card = Card("Minimum sizes", padding=SP_4, spacing=SP_3)
        card.add(Label("Smaller files count as placeholders and are marked in the preview.",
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

        row_img, self.spn_img_kb = size_row("Images")
        self.spn_img_w = self._spin(0, 10000, 100, " px")
        self.spn_img_h = self._spin(0, 10000, 100, " px")
        row_img.addWidget(Label("Width", role="hint"))
        row_img.addWidget(self.spn_img_w)
        row_img.addWidget(Label("Height", role="hint"))
        row_img.addWidget(self.spn_img_h)
        card.add_layout(row_img)

        row_gif, self.spn_gif_kb = size_row("GIFs")
        self.spn_gif_w = self._spin(0, 10000, 100, " px")
        self.spn_gif_h = self._spin(0, 10000, 100, " px")
        row_gif.addWidget(Label("Width", role="hint"))
        row_gif.addWidget(self.spn_gif_w)
        row_gif.addWidget(Label("Height", role="hint"))
        row_gif.addWidget(self.spn_gif_h)
        card.add_layout(row_gif)

        row_vid, self.spn_vid_kb = size_row("Videos")
        card.add_layout(row_vid)
        return card

    # ------------------------------------------------------------------
    # Leads
    # ------------------------------------------------------------------

    def _card_lead_quellen(self):
        card = Card("Lead search sources", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "Sources run in this order: first the country's business directories, "
            "then OpenStreetMap, finally web search as a safety net. "
            "Once enough companies are found, the search stops — so later "
            "sources cost nothing as long as earlier ones deliver.",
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
        for text, wert in (("Fast  (may trigger blocks)", 0.6),
                           ("Normal", 1.0),
                           ("Gentle", 2.0),
                           ("Very gentle", 3.0)):
            self.cmb_lead_takt.addItem(text, wert)
        self._labeled(card.body_layout, "Speed toward the portals",
                      self.cmb_lead_takt,
                      "Minimum gap between two requests to the same portal. "
                      "Too fast leads to a temporary block of your "
                      "own IP address.")

        self.spn_lead_seiten = self._spin(1, 20)
        self._labeled(card.body_layout, "Pages per directory", self.spn_lead_seiten,
                      "How far to page through a result list.")

        card.add(divider())
        self.txt_places_key = QLineEdit()
        self.txt_places_key.setEchoMode(QLineEdit.Password)
        self.txt_places_key.setPlaceholderText("AIza…")
        self.txt_places_key.setFixedWidth(260)
        self._labeled(
            card.body_layout, "Google Places key", self.txt_places_key,
            "Only needed if you check Google Places above. Requests are "
            "paid and run through your Cloud project — one request "
            "returns up to 20 businesses, and the log counts them. "
            "Without a key, the source stays silent.")
        return card

    def _card_lead_anreichern(self):
        card = Card("Read company websites", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "After the directory, the company's own website is opened and "
            "searched for its contact page and legal notice. That is where "
            "most email addresses come from — obfuscated ones too —, plus the "
            "contact person and details on the site's technical state. Cost: up "
            "to four extra requests per company; it stops as soon as email and "
            "phone are found.", role="hint", wrap=True))

        self.chk_lead_enrich = QCheckBox("Read company websites")
        card.add(self.chk_lead_enrich)

        self.spn_lead_unterseiten = self._spin(0, 5)
        self._labeled(card.body_layout, "Subpages per company", self.spn_lead_unterseiten,
                      "In addition to the home page. 0 = home page only.")
        self.spn_lead_timeout = self._spin(3, 30, 92, " s")
        self._labeled(card.body_layout, "Time limit per request", self.spn_lead_timeout)
        return card

    def _card_lead_score(self):
        card = Card("Lead rating", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "Every lead gets a score from 0 to 100 with a reason — "
            "visible in the inspector and in every export. What “good” means depends "
            "on the goal: for web design prospecting, a company without a usable "
            "website is the best hit; for cold outreach, one with complete "
            "contact details. The profile can also be switched right on the Leads "
            "page — that costs not a single request.",
            role="hint", wrap=True))

        self.cmb_score_profil = QComboBox()
        for schluessel, text in lead_score.PROFILE.items():
            self.cmb_score_profil.addItem(text, schluessel)
        self.cmb_score_profil.currentIndexChanged.connect(self._score_gewichte_zeigen)
        self._labeled(card.body_layout, "Profile", self.cmb_score_profil)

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

        card.add(Button("Reset this profile's weights", "rotate-ccw",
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
        card = Card("Lead enrichment cache", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "For each company domain, what was on its website is remembered. The same "
            "company keeps turning up across different search terms — the "
            "second time it costs no request. Contact details are kept for "
            "fourteen days, technical details for seven.", role="hint", wrap=True))

        self.chk_lead_cache = QCheckBox("Use cache when searching")
        card.add(self.chk_lead_cache)

        row = hbox(spacing=SP_2)
        self.lbl_lead_cache = Label("—", role="metaKey")
        row.addWidget(self.lbl_lead_cache, 1)
        self.btn_lead_cache_clear = Button("Clear lead cache", "trash",
                                           variant="danger",
                                           on_click=self._clear_lead_cache)
        row.addWidget(self.btn_lead_cache_clear)
        card.add_layout(row)
        return card

    def _refresh_lead_cache_label(self):
        cache = getattr(self.ctx, "lead_cache", None)
        if cache is None:
            self.lbl_lead_cache.setText("not available")
            self.btn_lead_cache_clear.setEnabled(False)
            return
        zahlen = cache.kennzahlen()
        mb = zahlen["bytes"] / 1048576
        groesse = f"{zahlen['bytes'] / 1024:.0f} KB" if mb < 1 else f"{mb:.1f} MB"
        self.lbl_lead_cache.setText(f"{zahlen['firmen']} saved companies · {groesse}")
        self.btn_lead_cache_clear.setEnabled(bool(zahlen["firmen"]))

    def _clear_lead_cache(self):
        cache = getattr(self.ctx, "lead_cache", None)
        if cache is None:
            return
        if self.settings.get("cache_clear_confirm", True):
            ja, nicht_mehr = frage_mit_merken(
                self, "Clear lead cache",
                "Discard all saved company details?",
                detail=f"Affected: {cache.kennzahlen()['firmen']} companies. The "
                       "next search reads all websites fresh again.",
                ja_text="Clear")
            if not ja:
                return
            if nicht_mehr:
                self.settings["cache_clear_confirm"] = False
                self.chk_cache_confirm.setChecked(False)
                self.ctx.settings["cache_clear_confirm"] = False
                save_settings(self.ctx.settings)
        cache.leeren()
        self._refresh_lead_cache_label()
        self.ctx.toast("Lead cache cleared.", "success")

    def _card_cache(self):
        card = Card("Media search cache", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "“Smart cache” on the Media page remembers what was found on a page "
            "and shows it instantly next time — the scan keeps running behind it. "
            "Saved resolutions save one request per file on every later run. "
            "The switch there only controls reading; the cache is always "
            "filled.", role="hint", wrap=True))

        row = hbox(spacing=SP_2)
        self.lbl_cache = Label("—", role="metaKey")
        row.addWidget(self.lbl_cache, 1)
        self.btn_cache_clear = Button("Clear cache", "trash", variant="danger",
                                      on_click=self._clear_cache)
        row.addWidget(self.btn_cache_clear)
        card.add_layout(row)

        self.chk_cache_confirm = QCheckBox(
            "Ask before clearing  (also applies to the trash can on the Media page)")
        card.add(self.chk_cache_confirm)

        card.add(divider())
        self.chk_tempo_fragen = QCheckBox("Ask for the speed before downloading")
        card.add(self.chk_tempo_fragen)
        self.chk_kleine_zuerst = QCheckBox(
            "Smallest files first  (images finish before the big video starts)")
        card.add(self.chk_kleine_zuerst)
        self.spn_abschnitte = self._spin(1, 8)
        self._labeled(card.body_layout, "Connections per large file", self.spn_abschnitte)
        card.add(Label("Files of 20 MB and up are downloaded in this many parts at "
                       "once. Many servers throttle each connection — with several, "
                       "you get the full bandwidth. 1 turns it off. More than "
                       "4 can trigger blocks on sensitive sites.",
                       role="hint", wrap=True))
        self.chk_bandbreite = QCheckBox("Measure bandwidth  (once, then weekly)")
        card.add(self.chk_bandbreite)

        self.chk_dedup = QCheckBox("Don't save duplicate files twice")
        card.add(self.chk_dedup)
        card.add(Label(
            "The content is compared, not the file name — the same file sits on "
            "many sites under different names. The checksum is computed while "
            "downloading and costs practically nothing. Applies across all "
            "scans, not just within one run. Anything directly in the target "
            "folder counts as existing — including files placed by hand. "
            "Subfolders and other folders are left out.",
            role="hint", wrap=True))

        reihe = hbox(spacing=SP_2)
        self.lbl_bandbreite = Label("—", role="hint", wrap=True)
        reihe.addWidget(self.lbl_bandbreite, 1)
        self.btn_bandbreite = Button("Measure now", "activity",
                                     on_click=self._bandbreite_messen)
        reihe.addWidget(self.btn_bandbreite, 0, Qt.AlignTop)
        card.add_layout(reihe)

        # An die Aufgabe des Hauptfensters, nicht an eine eigene: sonst mässen
        # zwei Läufe gegeneinander und keiner der beiden richtig.
        self.ctx.bandbreite_task.fertig.connect(self._on_bandbreite)
        return card

    def _bandbreite_messen(self):
        if not self.ctx.bandbreite_messen():
            self.ctx.toast("A measurement is already running.", "info")
            return
        self.btn_bandbreite.setEnabled(False)
        self.lbl_bandbreite.setText("Measuring — this takes a few seconds "
                                    "and uses some bandwidth itself.")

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
                "The measurement failed — no connection to the test server? "
                "Until then, the fixed values apply.")

    def _bandbreite_zeigen(self, s):
        """Was gemessen wurde — und was die Stufen daraus machen."""
        wert = float(s.get("bandbreite", 0) or 0)
        if not wert:
            self.lbl_bandbreite.setText(
                "Not measured yet. Until then the speed levels use fixed "
                "values (slow 0.5, medium 2, fast 8 MB/s).")
            return
        stufen = ", ".join(
            f"{tempo.STUFEN_NAMEN[n].lower()} {tempo.lesbar(tempo.tempo_fuer(n, wert))}"
            for n in tempo.STUFEN_REIHE if n != "voll")
        self.lbl_bandbreite.setText(
            f"Measured: {tempo.lesbar_beide(wert)}. This gives {stufen}.")

    def _refresh_cache_label(self):
        cache = getattr(self.ctx, "media_cache", None)
        if cache is None:
            self.lbl_cache.setText("not available")
            self.btn_cache_clear.setEnabled(False)
            return
        zahlen = cache.kennzahlen()
        mb = zahlen["bytes"] / 1048576
        groesse = f"{zahlen['bytes'] / 1024:.0f} KB" if mb < 1 else f"{mb:.1f} MB"
        self.lbl_cache.setText(
            f"{zahlen['seiten']} pages · {zahlen['masse']} resolutions · {groesse}")
        self.btn_cache_clear.setEnabled(bool(zahlen["seiten"] or zahlen["masse"]))

    def _clear_cache(self):
        cache = getattr(self.ctx, "media_cache", None)
        if cache is None:
            return
        zahlen = cache.kennzahlen()
        if self.settings.get("cache_clear_confirm", True):
            ja, nicht_mehr = frage_mit_merken(
                self, "Clear cache",
                "Discard all saved scans and resolutions?",
                detail=f"Affected: {zahlen['seiten']} pages and "
                       f"{zahlen['masse']} saved resolutions. The next search "
                       "reads everything fresh again.",
                ja_text="Clear")
            if not ja:
                return
            if nicht_mehr:
                self.settings["cache_clear_confirm"] = False
                self.chk_cache_confirm.setChecked(False)
                self.ctx.settings["cache_clear_confirm"] = False
                save_settings(self.ctx.settings)
        cache.leeren()
        self._refresh_cache_label()
        self.ctx.toast("Cache cleared", "success")
        self.ctx.log("Media search cache cleared", "info")

    def _card_appearance(self):
        card = Card("Appearance", padding=SP_4, spacing=SP_3)
        row = hbox(spacing=SP_2)
        row.addWidget(Label("Color scheme"), 1)
        self.btn_dark = Button("Dark", "moon", variant="chip", on_click=lambda: self._set_theme("dark"))
        self.btn_light = Button("Light", "sun", variant="chip", on_click=lambda: self._set_theme("light"))
        self.btn_dark.setCheckable(True)
        self.btn_light.setCheckable(True)
        row.addWidget(self.btn_dark)
        row.addWidget(self.btn_light)
        card.add_layout(row)

        self.chk_sidebar = QCheckBox("Start with sidebar collapsed  (Ctrl+B)")
        card.add(self.chk_sidebar)

        self.chk_log = QCheckBox("Show log  (Ctrl+Shift+L)")
        card.add(self.chk_log)
        card.add(Label("The log always records but is hidden by default. "
                       "When on, it opens in its own window and takes up no "
                       "space in the workspace.", role="hint", wrap=True))
        return card

    def _card_stream_proof(self):
        card = Card("Capture protection", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "Protected windows don't appear in screen captures — not in OBS, "
            "Discord, Teams or screenshots. On your monitor they stay "
            "visible as usual. Handy if you stream while scraping and want "
            "to send neither addresses nor results.", role="hint", wrap=True))

        self.chk_sp_alle = QCheckBox("Protect all app windows")
        card.add(self.chk_sp_alle)
        self.chk_sp_haupt = QCheckBox("Main window")
        self.chk_sp_log = QCheckBox("Log window")
        self.chk_sp_proxy = QCheckBox("Proxy window")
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
        self.chk_sp_tarnung = QCheckBox("Disguise window titles while protected")
        card.add(self.chk_sp_tarnung)
        self.txt_sp_tarnname = QLineEdit()
        self.txt_sp_tarnname.setPlaceholderText(aufnahmeschutz.TARNTITEL)
        self.txt_sp_tarnname.setMaxLength(80)
        self.txt_sp_tarnname.setFixedWidth(260)
        self._labeled(
            card.body_layout, "Replacement title", self.txt_sp_tarnname,
            "A protected window is out of the picture — but its name still shows in the "
            "taskbar, Alt-Tab and OBS's window list. While protection "
            "is on, this text shows there instead; afterwards the real one again.")
        self.chk_sp_tarnung.toggled.connect(self.txt_sp_tarnname.setEnabled)

        if not aufnahmeschutz.verfuegbar():
            self.chk_sp_alle.setEnabled(False)
            for _schluessel, chk in self._sp_einzeln:
                chk.setEnabled(False)
            # Ohne Schutz gibt es nichts zu tarnen — die Regel hängt an ihm.
            self.chk_sp_tarnung.setEnabled(False)
            self.txt_sp_tarnname.setEnabled(False)
            card.add(Label("This system can't exclude windows from capture — "
                           "the flag only exists on Windows.",
                           role="hint", wrap=True))
        else:
            card.add(Label("No protection against someone determined: a camera "
                           "pointed at the monitor still sees the window.",
                           role="hint", wrap=True))
        return card

    def _card_blacklist(self):
        card = Card("Blocklist", padding=SP_4, spacing=SP_3)
        card.add(Label("Wildcards allowed, e.g. *google-analytics.com* or *logo.svg*. "
                       "Entries can be added directly from the results context "
                       "menu. Below you can check whether a specific address "
                       "gets through — useful when a scan finds less "
                       "than expected.", role="hint", wrap=True))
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

        self._save_leads(s)
        # Den Zielordner nimmt die Medien-Seite auf; diese Seite hält nur eine
        # Kopie vom Aufruf. Der aktuelle Stand gewinnt, nicht die Kopie.
        if self.ctx.settings.get("download_dir"):
            s["download_dir"] = self.ctx.settings["download_dir"]
        save_settings(s)
        self.settings_saved.emit(s)
        self.lbl_status.setText("Saved.")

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
