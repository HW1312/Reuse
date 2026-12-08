"""Hauptfenster: Sidebar-Navigation, Seiten-Stack und Aktionsleiste.

Das Protokoll lebt bewusst nicht mehr hier, sondern in einem eigenen Fenster
(`ui/log_window.py`) und ist standardmässig aus. Proxys und Erweiterungen
erreicht man ausschliesslich über die Werkzeugleiste des Browsers.
"""

import threading
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QMainWindow,
    QProgressBar,
    QStackedWidget,
    QWidget,
)

from core import LeadCache, MediaCache, ProxyPool, Sammelkorb, load_settings, save_settings
from core.dubletten import Dubletten
from core import medientypen, protokoll, prozesse, tempo
from core.browser_data import SEARCH_ENGINES, DownloadStore, HistoryStore
from core.extensions import load_userscripts, seed_bundled_scripts
from core.media_scraper import pruefe_kandidat

from . import aufnahmeschutz, icons, taktwache, webpages
from .browser import BrowserPanel, shared_profile
from .browser_data_page import BrowserDataPage
from .diagnose_page import DiagnosePage
from .search_history import SearchHistoryList
from .extensions_dialog import ExtensionsDialog
from .info_page import InfoPage
from .korb_window import KorbWindow
from .leads_page import LeadsPage
from .log_window import LogWindow
from .mcp_page import McpPage
from .media_page import MediaPage
from .nsfw_gallery_page import NsfwGalleryPage
from .proxy_window import ProxyWindow
from .rahmen import Griffleiste, RahmenlosMixin
from .settings_page import SettingsPage
from .tasks import BandbreiteTask
from .theme import SP_1, SP_2, SP_3, SP_4, SP_5, build_stylesheet, palette
from .videoview import volume_store
from .widgets import (
    Button,
    IconButton,
    Label,
    Toast,
    apply_palette_recursive,
    divider,
    hbox,
    hinweis,
    section_label,
    vbox,
)

PAGES = [
    ("media", "Medien", "image", "Bilder, GIFs und Videos von einer Webseite einsammeln"),
    ("leads", "Leads", "briefcase", "Firmen mit Telefon, E-Mail und Adresse recherchieren"),
    ("browser", "Browser", "globe", "Eingebauter Browser — alles bleibt in der App"),
    ("mcp", "MCP", "plug", "Claude Code und andere MCP-Clients an diese App anbinden"),
    # Nur da, solange der NSFW-Modus in den Einstellungen an ist — der Knopf
    # wird sonst versteckt (siehe `_nsfw_knopf_nachziehen`).
    ("nsfw", "NSFW-Galerie", "eye-off",
     "Ordner, Medien und Link-Ablage aus der eigenen Sammlung"),
]

# Stehen unten in der Seitenleiste, sind aber genauso Seiten: als modale
# Dialoge blockierten sie die ganze App, obwohl man dort gerade nachsehen will,
# was eine Einstellung eigentlich bewirkt.
UNTEN_PAGES = [
    ("info", "Information", "info",
     "Projekt, unterstützte Seiten und Aktualisierungen"),
    ("settings", "Einstellungen", "sliders",
     "Gelten für alle Scans und werden in config.json gespeichert"),
]

# Eine echte Seite, aber ohne eigenen Knopf in der Leiste: Verlauf und
# Downloads gehören zum Browser und werden aus dessen Menü geöffnet
# (Strg+H, Strg+J). Unten war der Platz für „Information" nötiger.
VERSTECKTE_PAGES = [
    ("browserdata", "Browser · Verlauf", "clock",
     "Einstellungen, Verlauf und Downloads des eingebauten Browsers"),
    # Kein eigener Knopf: man sucht die Diagnose erst, wenn etwas klemmt, und
    # dann führt der Weg über „Information". Ein Dauerplatz in der Leiste
    # stünde in keinem Verhältnis dazu, wie selten sie gebraucht wird.
    ("diagnose", "Diagnose", "activity",
     "Blockaden der Oberfläche, liegengebliebene Prozesse, Zwischenspeicher"),
]

ALLE_PAGES = PAGES + UNTEN_PAGES + VERSTECKTE_PAGES
SEITEN_INDEX = {schluessel: i for i, (schluessel, *_rest) in enumerate(ALLE_PAGES)}

SIDEBAR_WIDE = 212
SIDEBAR_NARROW = 62


class MainWindow(RahmenlosMixin, QMainWindow):

    # Meldung aus dem Aufräum-Thread — Qt reiht sie in den GUI-Thread ein.
    reste_aufgeraeumt = Signal(int, int)

    def __init__(self):
        super().__init__()
        # Ohne Systemrahmen — die Kopfzeile übernimmt dessen Aufgaben, siehe
        # `ui/rahmen.py`. Die Fensterknöpfe stehen rechts in der Kopfzeile.
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setWindowTitle("Reuse")
        self.resize(1440, 920)
        self.setMinimumSize(1080, 700)

        self.settings = load_settings()
        # Muss vor dem ersten VideoView stehen — sonst startet die Vorschau
        # mit dem Vorgabewert statt mit der zuletzt gewählten Lautstärke.
        volume_store.bind(self.settings)
        self.colors = palette(self.settings.get("theme", "dark"))
        self.current_page = "media"
        self.proxy_pool = ProxyPool.from_settings(self.settings)
        self.proxy_window = None        # wird beim ersten Öffnen gebaut
        self.history = HistoryStore()
        self.history.enabled = self.settings.get("history_enabled", True)
        self.downloads = DownloadStore()
        # Gemerkte Scans („Smart Cache"). Gelesen wird erst, wenn das Fenster
        # steht — siehe `_load_media_cache`.
        self.media_cache = MediaCache(sofort_laden=False)
        # Gemerkte Firmen-Anreicherungen. Dieselbe Firma taucht über mehrere
        # Suchbegriffe immer wieder auf; ohne diesen Speicher würde ihre
        # Webseite jedes Mal neu ausgelesen.
        self.lead_cache = LeadCache(sofort_laden=False)
        # Der Sammelkorb ist klein — er darf sofort gelesen werden, und sein
        # Stand muss beim ersten Bildaufbau schon am Knopf stehen.
        self.sammelkorb = Sammelkorb()
        self.korb_window = None
        # Prüfsummen bereits geladener Dateien. Wie beim Medien-Speicher erst
        # nach dem ersten Bildaufbau eingelesen — gebraucht wird er frühestens
        # beim ersten Download.
        self.dubletten = Dubletten(sofort_laden=False)

        # Misst einmalig die Leitung; die Tempostufen beim Download sind
        # Anteile davon.
        self.bandbreite_task = BandbreiteTask(self)
        self.bandbreite_task.log.connect(self.log)
        self.bandbreite_task.fertig.connect(self._on_bandbreite)

        # Das Protokoll läuft immer mit, wird aber nur auf Wunsch angezeigt.
        self._log_buffer = deque(maxlen=4000)
        self.log_window = None

        # Meldet ins Protokoll, wenn das Fenster stehenbleibt, und schreibt
        # dazu, an welcher Stelle es hängt. Kostet einen schlafenden Faden.
        # Nicht mit Unterstrich: die Diagnose-Seite liest ihre Vorfälle ab, und
        # das ist ein regulärer Zugriff, keine Ausnahme.
        self.taktwache = taktwache.Taktwache(self)
        self.taktwache.starten()

        self.reste_aufgeraeumt.connect(self._on_reste_aufgeraeumt)

        self._build()
        self._apply_theme(self.settings.get("theme", "dark"))
        self._install_shortcuts()

        # Muss vor dem ersten Zeigen eines Fensters stehen: der Wächter setzt
        # den Schutz beim `Show`-Ereignis, und ein Fenster, das schon offen
        # ist, hätte seines verpasst.
        self._schutz_waechter = aufnahmeschutz.Waechter(
            self._schutz_fuer, self._tarnname, self)
        self._schutz_waechter.alle_nachziehen()

        self._apply_proxy_settings()
        self._apply_extension_settings()
        self._apply_browser_settings()
        self._set_sidebar_collapsed(bool(self.settings.get("sidebar_collapsed", False)))
        self._nsfw_knopf_nachziehen()
        self.refresh_search_history()
        if self.settings.get("show_log_window", False):
            self._show_log_window()

        self.browser.go_home()
        self.switch_page("media")
        self.log("Bereit. Der eingebaute Browser rendert Karten, Vorschauen und Websites direkt hier.", "accent")
        self.log(f"Laufprotokoll dieses Starts: {protokoll.pfad()}", "info")

        # Nach dem ersten Bildaufbau, nicht davor: das Einlesen kostet bei
        # gefülltem Speicher gut hundert Millisekunden, und die will niemand
        # vor einem noch leeren Bildschirm absitzen. Gebraucht wird der
        # Speicher erst beim ersten Scan — bis dahin ist er längst da.
        QTimer.singleShot(0, self._load_media_cache)
        QTimer.singleShot(0, self._render_reste_aufraeumen)
        # Erst nach ein paar Sekunden: der Messlauf zieht selbst Bandbreite,
        # und wer das Programm startet, um sofort zu scannen, soll sie haben.
        QTimer.singleShot(4000, self._bandbreite_pruefen)

    # ==================================================================
    # Aufbau
    # ==================================================================

    def _build(self):
        shell = QWidget()
        shell.setObjectName("appShell")
        self.setCentralWidget(shell)
        outer = hbox(shell, spacing=0)

        outer.addWidget(self._build_sidebar())

        right = QWidget()
        rl = vbox(right, margins=(SP_5, SP_4, SP_5, SP_4), spacing=SP_3)
        self._inhalt_layout = rl        # wird auf der Browser-Seite randlos

        self._kopfleiste = self._build_header()
        rl.addWidget(self._kopfleiste)

        # Vor den Seiten anlegen: eine Seite darf schon im Aufbau eine Meldung
        # absetzen wollen (der MCP-Reiter tut das, wenn der Server aus der
        # Konfiguration heraus anläuft).
        self.toast_widget = Toast(self)

        self.stack = QStackedWidget()
        self.browser = BrowserPanel(
            download_dir=str(Path.home() / "Downloads" / "ScrapedContent"),
            home_html_provider=lambda: webpages.start_page(
                self.colors, self.browser.home_status()),
            history=self.history,
            downloads=self.downloads,
        )
        self.browser.status_message.connect(lambda t, l: self.toast(t, l))
        self.browser.title_changed.connect(self._on_browser_title)
        self.browser.extensions_requested.connect(self.open_extensions)
        self.browser.proxies_requested.connect(self.open_proxy_window)
        self.browser.extensions_changed.connect(self._on_extension_state)
        self.browser.settings_requested.connect(lambda: self.open_browser_settings(0))
        self.browser.history_requested.connect(lambda: self.open_browser_settings(1))
        self.browser.downloads_requested.connect(lambda: self.open_browser_settings(2))
        self.browser.blocker_changed.connect(self._persist_allowlist)

        self.media_page = MediaPage(self)
        self.leads_page = LeadsPage(self, self.browser)

        # Videos aus dem Web laufen nicht im Chromium der App (kein H.264),
        # wohl aber im Qt-Player der Medien-Seite.
        self.browser.video_requested.connect(self.media_page.open_video_url)
        self.browser.seite_aufloesen.connect(self.media_page.open_video_seite)
        # Aus dem Kontextmenü des Browsers heraus scannen: erst die Adresse
        # übernehmen, dann sichtbar machen, wohin sie gegangen ist.
        self.browser.scan_requested.connect(self._scan_aus_browser)
        self.browser.pruefung_angefragt.connect(self._kandidat_pruefen)
        self.browser.medien_laden.connect(self._laden_aus_browser)
        self.browser.medien_gefunden.connect(self._uebernehmen_aus_browser)
        self.browser.sperren_angefragt.connect(self._sperren_aus_browser)
        self.browser.korb_einlegen.connect(self._korb_einlegen)
        self.browser.korb_oeffnen.connect(self.korb_zeigen)

        browser_frame = QFrame()
        browser_frame.setObjectName("card")
        bfl = vbox(browser_frame, margins=(1, 1, 1, 1), spacing=0)
        bfl.addWidget(self.browser)
        self._browser_frame = browser_frame
        self._browser_frame_layout = bfl

        self.mcp_page = McpPage(self)
        self.nsfw_page = NsfwGalleryPage(self)

        self.browser_data_page = BrowserDataPage(self, self.history, self.downloads,
                                                 shared_profile())
        self.browser_data_page.applied.connect(self._on_browser_settings_applied)
        self.browser_data_page.data_cleared.connect(
            lambda was: self.toast(f"Gelöscht: {was}", "success"))
        self.browser_data_page.open_url.connect(
            lambda url: self.open_in_browser(url, new_tab=True))

        self.info_page = InfoPage(self)
        self.diagnose_page = DiagnosePage(self)

        self.settings_page = SettingsPage(self)
        self.settings_page.settings_saved.connect(self._on_settings_saved)

        # Reihenfolge muss zu ALLE_PAGES passen (siehe SEITEN_INDEX).
        self.stack.addWidget(self.media_page)
        self.stack.addWidget(self.leads_page)
        self.stack.addWidget(browser_frame)
        self.stack.addWidget(self.mcp_page)
        self.stack.addWidget(self.nsfw_page)
        self.stack.addWidget(self.info_page)
        self.stack.addWidget(self.settings_page)
        self.stack.addWidget(self.browser_data_page)
        self.stack.addWidget(self.diagnose_page)
        rl.addWidget(self.stack, 1)

        # Dünner Ladebalken unter dem Inhalt — nur sichtbar bei Arbeit.
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(3)
        self.progress.setRange(0, 100)
        self.progress.hide()
        rl.addWidget(self.progress)

        outer.addWidget(right, 1)

        # Nur diese drei reichen bis an den Fensterrand — alles andere sitzt
        # hinter den Rändern ihrer Layouts.
        self.rahmen_einrichten((shell, self.sidebar, right))

    def _build_sidebar(self):
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(SIDEBAR_WIDE)
        self.sidebar = side
        self.sidebar_collapsed = False
        self._sidebar_texts = {}        # Button -> voller Text im ausgeklappten Zustand
        self._sidebar_labels = []       # alles, was beim Einklappen verschwindet
        lay = vbox(side, margins=(SP_3, SP_4, SP_3, SP_3), spacing=SP_3)

        brand = hbox(spacing=SP_2)
        self.brand_icon = Label()
        self.brand_icon.setFixedSize(QSize(30, 30))
        self.brand_icon.setAlignment(Qt.AlignCenter)
        brand.addWidget(self.brand_icon)

        self.brand_text = QWidget()
        brand_text = vbox(self.brand_text, spacing=0)
        brand_text.addWidget(Label("Reuse", role="brandName"))
        brand_text.addWidget(Label("Medien · Leads · Web", role="brandTag"))
        brand.addWidget(self.brand_text)
        brand.addStretch(1)
        lay.addLayout(brand)

        lay.addWidget(divider())

        # Der Einklapp-Knopf sitzt in der Abschnittszeile — im Markenbereich
        # würde er der Zeile „Medien · Leads · Web" die Breite wegnehmen.
        section_row = hbox(spacing=SP_2)
        section = section_label("Arbeitsbereich")
        self._sidebar_labels.append(section)
        section_row.addWidget(section)
        section_row.addStretch(1)
        self.btn_collapse = IconButton("chevrons-left", "Seitenleiste einklappen  (Strg+B)",
                                       size=15, on_click=self.toggle_sidebar)
        self.btn_collapse.setObjectName("sidebarToggle")
        section_row.addWidget(self.btn_collapse)
        lay.addLayout(section_row)

        self.nav_buttons = {}
        for key, title, icon_name, tip in PAGES:
            btn = Button(title, icon_name, variant="ghost", tooltip=tip,
                         on_click=lambda _=False, k=key: self.switch_page(k))
            btn.setObjectName("navButton")
            btn.setCheckable(True)
            btn.setIconSize(QSize(17, 17))
            self.nav_buttons[key] = btn
            self._sidebar_texts[btn] = title
            lay.addWidget(btn)

        # Suchverlauf: gespeicherte Lead-Recherchen zum Wiederladen.
        lay.addSpacing(SP_2)
        self.search_history = SearchHistoryList()
        self.search_history.laden_gewuenscht.connect(self._load_search)
        self._sidebar_labels.append(self.search_history)
        # Hoher Dehnfaktor: der freie Platz gehört der Liste, nicht dem
        # Abstandhalter darunter. Ohne das teilen sich beide hälftig und die
        # Liste zeigt nur zwei Zeilen. Ihre Obergrenze bremst sie ohnehin.
        lay.addWidget(self.search_history, 10)

        lay.addStretch(1)

        self.lbl_tab_count = Label("", role="hint")
        self._sidebar_labels.append(self.lbl_tab_count)
        lay.addWidget(self.lbl_tab_count)
        lay.addWidget(divider())

        # Kein „&" im Text — Qt liest das als Tastenkürzel und blendet es aus.
        # Proxys und Erweiterungen fehlen hier bewusst: die sitzen im Browser.
        # Diese beiden führen zu echten Seiten und sind deshalb — wie die
        # Navigation oben — anwählbar und zeigen an, wo man gerade ist.
        self.btn_info = Button("Information", "info", variant="ghost",
                               tooltip="Projekt, unterstützte Seiten, Aktualisierungen",
                               on_click=lambda: self.switch_page("info"))
        self.btn_info.setCheckable(True)
        self.nav_buttons["info"] = self.btn_info

        self.btn_theme = Button("Helles Design", "sun", variant="ghost",
                                tooltip="Farbschema wechseln", on_click=self._toggle_theme)

        self.btn_settings = Button("Einstellungen", "sliders", variant="ghost",
                                   tooltip="Einstellungen  (Strg+,)",
                                   on_click=lambda: self.switch_page("settings"))
        self.btn_settings.setCheckable(True)
        self.nav_buttons["settings"] = self.btn_settings
        for btn in (self.btn_info, self.btn_theme, self.btn_settings):
            btn.setObjectName("navButton")
            btn.setIconSize(QSize(17, 17))
            self._sidebar_texts[btn] = btn.text()
            lay.addWidget(btn)

        return side

    def _build_header(self):
        """Kopfzeile — zugleich die Fläche, an der das Fenster gezogen wird."""
        leiste = Griffleiste("appHeader", parent=self)
        head = hbox(leiste, spacing=SP_3)
        titles = vbox(spacing=1)
        self.lbl_page_title = Label("Medien", role="pageTitle")
        self.lbl_page_sub = Label("", role="pageSubtitle")
        titles.addWidget(self.lbl_page_title)
        titles.addWidget(self.lbl_page_sub)
        head.addLayout(titles)
        head.addStretch(1)
        # Einzeiliger Status statt Konsole — das Protokoll hat sein eigenes
        # Fenster. Leer beginnend und leer bleibend, solange nichts läuft: ein
        # „Bereit", das über allen Seiten steht, sagt nichts und stand vor
        # allem auch dort, wo nie etwas gemeldet wird.
        self._status_seite = None       # von welcher Seite die Meldung stammt
        self._status_text = ""
        self.lbl_status = Label("", role="statusText")
        head.addWidget(self.lbl_status, 0, Qt.AlignBottom)

        # Die Fensterknöpfe oben rechts, wo sie ohne Rahmen hingehören.
        knoepfe = hbox(spacing=SP_1)
        knoepfe.addWidget(IconButton("minus", "Minimieren", on_click=self.showMinimized))
        self.btn_max = IconButton("maximize", "Vollbild", on_click=self.toggle_maximized)
        knoepfe.addWidget(self.btn_max)
        knoepfe.addWidget(IconButton("x", "Schliessen  (Alt+F4)", on_click=self.close))
        head.addLayout(knoepfe)
        head.setAlignment(knoepfe, Qt.AlignTop)
        return leiste

    # ==================================================================
    # Seitenleiste ein- und ausklappen
    # ==================================================================

    def toggle_sidebar(self):
        self._set_sidebar_collapsed(not self.sidebar_collapsed)
        self.settings["sidebar_collapsed"] = self.sidebar_collapsed
        save_settings(self.settings)

    def _set_sidebar_collapsed(self, collapsed):
        """Schmale Icon-Leiste statt voller Navigation — mehr Platz für den Inhalt."""
        self.sidebar_collapsed = bool(collapsed)
        self.sidebar.setFixedWidth(SIDEBAR_NARROW if collapsed else SIDEBAR_WIDE)
        self.brand_icon.setVisible(not collapsed)
        self.brand_text.setVisible(not collapsed)
        for widget in self._sidebar_labels:
            widget.setVisible(not collapsed)

        for btn, text in self._sidebar_texts.items():
            btn.setText("" if collapsed else text)
            btn.setProperty("collapsed", "true" if collapsed else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        self.btn_collapse.set_icon_name("chevrons-right" if collapsed else "chevrons-left")
        self.btn_collapse.setToolTip(
            "Seitenleiste ausklappen  (Strg+B)" if collapsed
            else "Seitenleiste einklappen  (Strg+B)")

    def refresh_search_history(self):
        """Nach einer abgeschlossenen Suche die Liste in der Seitenleiste neu aufbauen."""
        self.search_history.refresh()

    def _load_search(self, eintrag_id):
        self.switch_page("leads")
        self.leads_page.load_from_history(eintrag_id)

    def _set_sidebar_text(self, btn, text):
        """Text merken, damit er beim Ausklappen wieder auftaucht."""
        self._sidebar_texts[btn] = text
        if not self.sidebar_collapsed:
            btn.setText(text)

    # ==================================================================
    # Navigation
    # ==================================================================

    def _scan_aus_browser(self, url):
        """Adresse aus dem Browser-Kontextmenü an den Scanner geben.

        Der Seitenwechsel gehört dazu: sonst passiert die Arbeit auf einer
        Seite, die man gerade nicht sieht, und der Klick wirkt folgenlos.
        """
        self.switch_page("media")
        self.media_page.scan_url(url)

    def _korb_einlegen(self, urls):
        """Adressen aus dem Browser in den Sammelkorb.

        Die Medienart wird hier schon bestimmt, nicht erst beim Herunterladen:
        der Korb zeigt sie an, und ein Eintrag, dem man nicht ansieht, ob er
        ein Bild oder ein Video ist, hilft beim Sichten nicht.
        """
        seite = self.browser.current_url()
        eintraege = []
        for url in urls or ():
            if not url:
                continue
            ext, art, _quelle = medientypen.bestimme(url, standard_art="image")
            eintraege.append({
                "url": url, "type": art, "ext": ext, "page": seite,
                "filename": Path(urlparse(url).path).name or f"{art}{ext}",
            })
        neu = self.sammelkorb.einlegen(eintraege)
        uebersprungen = len(eintraege) - neu
        if neu:
            text = f"{neu} in den Sammelkorb"
            if uebersprungen:
                text += f" ({uebersprungen} waren schon drin)"
            self.toast(text, "success")
        else:
            self.toast("Alles davon liegt schon im Korb.", "info")
        self._korb_stand_nachziehen()

    def _korb_stand_nachziehen(self):
        self.browser.korb_stand(len(self.sammelkorb))
        if self.korb_window is not None:
            self.korb_window.auffrischen()

    def korb_zeigen(self):
        """Das Korbfenster öffnen — oder nach vorn holen, wenn es schon steht."""
        if self.korb_window is None:
            self.korb_window = KorbWindow(self.sammelkorb, self.colors)
            self.korb_window.laden_angefragt.connect(self._korb_laden)
            self.korb_window.uebernehmen_angefragt.connect(self._uebernehmen_aus_browser)
            self.korb_window.vorschau_angefragt.connect(self.media_page.vorschau_zeigen)
            self.korb_window.geaendert.connect(self._korb_stand_nachziehen)
            self.korb_window.closed.connect(self._korb_fenster_weg)
            self._schutz_waechter.alle_nachziehen()
        self.korb_window.show()
        self.korb_window.raise_()
        self.korb_window.activateWindow()

    def _korb_fenster_weg(self):
        self.korb_window = None

    def _korb_laden(self, eintraege):
        """Den ganzen Korb in den Zielordner — über den vorhandenen Weg."""
        self.media_page.download_korb(eintraege)

    def _laden_aus_browser(self, urls):
        """Bild aus dem Browser sofort in den Zielordner.

        Ohne Seitenwechsel: der Download läuft im Hintergrund, und wer beim
        Stöbern ein Bild mitnimmt, will weiterstöbern, nicht die Seite wechseln.
        """
        self.media_page.download_url(urls, quelle=self.browser.current_url())

    def _uebernehmen_aus_browser(self, urls):
        """Bilder der offenen Seite in die Trefferliste — mit Seitenwechsel.

        Anders als beim Download: hier entsteht eine Liste, die man ansehen
        will. Sie im Verborgenen zu füllen wäre folgenlos.
        """
        self.switch_page("media")
        self.media_page.uebernehmen(urls, quelle=self.browser.current_url())

    def _sperren_aus_browser(self, url, reichweite):
        self.media_page._blacklist([url], reichweite)

    def _kandidat_pruefen(self, url):
        """„Würde der Scanner das nehmen?" — für eine einzelne Adresse.

        Als Fenster, nicht als Toast: die Antwort besteht aus mehreren Zeilen
        und will gelesen werden, statt nach drei Sekunden zu verschwinden.
        """
        nimmt, zeilen = pruefe_kandidat(url, self.settings)
        kurz = url if len(url) <= 90 else url[:87] + "…"
        # Steht ein Sperrmuster im Weg, ist der nächste Schritt absehbar —
        # dann führt der Knopf gleich dorthin, statt den Weg zu beschreiben.
        aktion = None
        if not nimmt:
            aktion = ("Blacklist öffnen", self._blacklist_oeffnen)
        hinweis(self, "Scanner-Prüfung",
                "Diese Adresse käme in die Liste." if nimmt
                else "Diese Adresse käme nicht in die Liste.",
                detail=kurz + "\n\n" + "\n".join(zeilen),
                aktion=aktion)

    def _blacklist_oeffnen(self):
        """Einstellungen zeigen und gleich den richtigen Reiter aufschlagen."""
        self.switch_page("settings")
        reiter = getattr(self.settings_page, "tabs", None)
        if reiter is not None:
            for i in range(reiter.count()):
                if reiter.tabText(i) == "Blacklist":
                    reiter.setCurrentIndex(i)
                    break

    def _nsfw_an(self):
        return bool(self.settings.get("nsfw_mode", False))

    def _nsfw_knopf_nachziehen(self):
        """Den Galerie-Knopf am NSFW-Modus ausrichten.

        Nicht bloss ausgegraut, sondern weg: wer die App jemandem zeigt, soll
        nicht erklären müssen, was der abgeblendete Reiter dort wäre.
        """
        knopf = self.nav_buttons.get("nsfw")
        if knopf is not None:
            knopf.setVisible(self._nsfw_an())

    def switch_page(self, key):
        # Über das Tastenkürzel oder einen gemerkten Zustand könnte die Seite
        # sonst auch ohne ihren Knopf erreichbar bleiben.
        if key == "nsfw" and not self._nsfw_an():
            key = "media"
        if self.current_page == "media" and key != "media":
            self.media_page.pause_media()   # kein Videoton aus einer unsichtbaren Seite
        self.current_page = key
        self.stack.setCurrentIndex(SEITEN_INDEX[key])

        for k, btn in self.nav_buttons.items():
            btn.setChecked(k == key)
            btn._refresh_icon()

        # Die beiden unteren Seiten holen sich beim Aufrufen den aktuellen
        # Stand — sie können nebenher verändert worden sein (Strg+B, Design).
        if key == "settings":
            self.settings_page.reload()
        elif key == "browserdata":
            self.browser_data_page.reload()
        elif key == "diagnose":
            self.diagnose_page.reload()
        elif key == "nsfw":
            # Server und Webansicht entstehen hier — beim ersten Öffnen.
            self.nsfw_page.activate()

        meta = next(p for p in ALLE_PAGES if p[0] == key)
        self.lbl_page_title.setText(meta[1])
        self.lbl_page_sub.setText(meta[3])
        self._status_zeigen()
        self._browser_vollflaechig(key == "browser")
        self._webansichten_nachziehen()
        self.update_action_button()

    def _webansichten_nachziehen(self):
        """Die Web-Ansichten dem Seitenwechsel nachziehen.

        QtWebEngine legt unter Windows für jede Ansicht ein echtes Kindfenster
        an. Wechselt der Seitenstapel, blendet Qt zwar das Seiten-Widget aus —
        die native Fläche bleibt aber stehen und liegt als leerer, gerahmter
        Kasten über der neuen Seite. Auf der Einstellungsseite schwebten so
        zwei Rechtecke über den Quellen, eines davon über dem Auswahlfeld.

        Auffällig war der Fehler nur auf dem Bildschirm: `QWidget.grab()`
        zeichnet den Qt-Baum und sieht native Fenster gar nicht.

        Deshalb wird hier ausdrücklich versteckt und gezeigt, statt sich auf
        das Ausblenden des Stapels zu verlassen.
        """
        aktuell = self.stack.currentWidget()
        for ansicht in self.stack.findChildren(QWebEngineView):
            # Zu welcher Hauptseite gehört diese Ansicht?
            seite = ansicht.parentWidget()
            while seite is not None and seite.parentWidget() is not self.stack:
                seite = seite.parentWidget()
            if seite is not aktuell:
                ansicht.hide()
                continue
            # Auf der aktiven Seite entscheidet weiterhin der eigene Stapel:
            # die Karte der Leads-Seite bleibt versteckt, solange dort der
            # Platzhalter steht.
            eltern = ansicht.parentWidget()
            if isinstance(eltern, QStackedWidget):
                ansicht.setVisible(eltern.currentWidget() is ansicht)
            else:
                ansicht.show()

    def _browser_vollflaechig(self, an):
        """Auf der Browser-Seite gehört die ganze Fläche dem Browser.

        Titel, Untertitel und Status sagen dort nichts, was die Tableiste und
        die Adresszeile nicht schon zeigen — und ein Browser in einem Kasten
        mit Rand sieht aus wie ein Browser in einem Kasten. Also weg damit:
        keine Kopfzeile, keine Ränder, kein Kartenrahmen.

        Mit der Kopfzeile verschwinden auch die Fensterknöpfe. Verschieben
        geht weiterhin — die freie Fläche der Tableiste zieht das Fenster,
        wie in jedem Browser (siehe `ui/tabstrip.py`).
        """
        if getattr(self, "_vollflaechig", None) == an:
            return
        self._vollflaechig = an

        self._kopfleiste.setVisible(not an)
        self._inhalt_layout.setContentsMargins(
            *((0, 0, 0, 0) if an else (SP_5, SP_4, SP_5, SP_4)))
        self._browser_frame_layout.setContentsMargins(*((0, 0, 0, 0) if an else (1, 1, 1, 1)))
        self._browser_frame.setObjectName("" if an else "card")
        self._browser_frame.style().unpolish(self._browser_frame)
        self._browser_frame.style().polish(self._browser_frame)

    def _on_browser_title(self, title):
        self.lbl_tab_count.setText(f"{self.browser.tab_count()} Tab(s) offen")
        if self.current_page == "browser" and title:
            self.lbl_page_sub.setText(title[:70])

    def update_action_button(self):
        """Hält den Download-Knopf der Medienseite und den Report-Knopf aktuell."""
        self.media_page.sync_download_button()
        self.leads_page.btn_report.setEnabled(bool(self.leads_page.leads))

    # ==================================================================
    # AppContext — von den Seiten benutzt
    # ==================================================================

    # ==================================================================
    # Bandbreite
    # ==================================================================

    def bandbreite_messen(self):
        """Messung von Hand anstossen. False, wenn schon eine läuft.

        Öffentlich, weil zwei Stellen sie brauchen: die Einstellungen und der
        Download-Dialog. Beide hängen sich an dasselbe `bandbreite_task` —
        eigene Aufgaben je Fenster würden sich gegenseitig messen.
        """
        if self.bandbreite_task.is_running():
            return False
        self.log("Bandbreite wird gemessen …", "info")
        self.bandbreite_task.start()
        return True

    def _bandbreite_pruefen(self):
        """Messen — aber nur, wenn der letzte Wert alt genug ist.

        Die Zahl macht aus „langsam" und „schnell" echte Werte statt Gefühle.
        Sie bei jedem Start neu zu holen wäre allerdings selbst der grösste
        Bandbreitenfresser des Programms, deshalb hält sie eine Woche.
        """
        if not self.settings.get("bandbreite_messen", True):
            return
        alter = time.time() - float(self.settings.get("bandbreite_zeit", 0) or 0)
        if self.settings.get("bandbreite") and alter < tempo.MESS_ALTER:
            return
        self.log("Bandbreite wird gemessen (einmalig, im Hintergrund) …", "info")
        self.bandbreite_task.start()

    def _on_bandbreite(self, bytes_pro_sekunde):
        if not bytes_pro_sekunde:
            self.log("Bandbreite liess sich nicht messen — die Tempostufen "
                     "greifen auf feste Werte zurück", "warning")
            return
        self.settings["bandbreite"] = float(bytes_pro_sekunde)
        self.settings["bandbreite_zeit"] = time.time()
        save_settings(self.settings)
        self.log(f"Bandbreite gemessen: {tempo.lesbar_beide(bytes_pro_sekunde)} — "
                 "danach richten sich die Tempostufen beim Herunterladen", "success")

    def log(self, message, level="info"):
        entry = (time.strftime("%H:%M:%S"), message, level)
        self._log_buffer.append(entry)
        if self.log_window is not None:
            self.log_window.append(*entry)
        # Der Puffer hält nur die letzten paar tausend Zeilen und stirbt mit
        # dem Programm. Die Datei behält alles bis zum nächsten Start.
        protokoll.schreiben(message, quelle="app", stufe=level)

    def toast(self, message, level="info"):
        self.toast_widget.show_message(message, level)
        self.log(message, level)

    def set_status(self, text):
        """Statuszeile setzen — sie gehört der Seite, die sie geschrieben hat.

        „Scan läuft … 412 Medien" ist eine Auskunft über die Medien-Seite. Auf
        der Info-Seite stehen zu bleiben hiesse, dort etwas zu behaupten, das
        mit ihr nichts zu tun hat. Gemerkt wird deshalb, woher die Meldung kam;
        gezeigt wird sie nur dort.
        """
        self._status_text = text or ""
        self._status_seite = self.current_page if text else None
        self._status_zeigen()

    def _status_zeigen(self):
        passt = self._status_seite == self.current_page
        self.lbl_status.setText(self._status_text if passt else "")

    def set_busy(self, busy, determinate=False):
        if busy:
            self.progress.setRange(0, 100 if determinate else 0)
            self.progress.setValue(0)
            self.progress.show()
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.progress.hide()

    def set_progress(self, value):
        self.progress.setRange(0, 100)
        self.progress.setValue(value)
        self.progress.show()

    def set_download_dir(self, path):
        # Gemerkt für den MCP-Server: der läuft in einem eigenen Thread und
        # soll das Eingabefeld der Medien-Seite nicht selbst anfassen.
        self.download_dir = path
        self.browser.set_download_dir(path)

    def open_in_browser(self, url, new_tab=True):
        self.browser.open_url(url, new_tab=new_tab)
        self.switch_page("browser")

    def render_html(self, html, title="Vorschau", base_url=None, new_tab=True):
        self.browser.open_html(html, title, base_url=base_url, new_tab=new_tab)
        self.switch_page("browser")

    # ==================================================================
    # Protokoll — eigenes Fenster, standardmässig aus
    # ==================================================================

    def _show_log_window(self):
        if self.log_window is None:
            gewaehlt = set(self.settings.get("stream_proof_fenster") or [])
            self.log_window = LogWindow(
                self.colors,
                on_top=bool(self.settings.get("log_window_on_top", False)),
                stream_proof=bool(self.settings.get("stream_proof_alle", False)
                                  or "protokoll" in gewaehlt))
            self.log_window.closed.connect(self._on_log_window_closed)
            self.log_window.topmost_changed.connect(self._on_log_topmost)
            self.log_window.stream_proof_changed.connect(
                lambda an: self._on_schutz_geschaltet("protokoll", an))
            self.log_window.fill(list(self._log_buffer))
        self.log_window.show()
        self.log_window.raise_()
        self.log_window.activateWindow()

    def _on_log_topmost(self, an):
        """Der Vordergrund-Schalter soll den nächsten Start überleben."""
        self.settings["log_window_on_top"] = bool(an)
        save_settings(self.settings)

    def _hide_log_window(self):
        if self.log_window is not None:
            window, self.log_window = self.log_window, None
            window.closed.disconnect(self._on_log_window_closed)
            window.topmost_changed.disconnect(self._on_log_topmost)
            window.stream_proof_changed.disconnect()
            window.close()
            window.deleteLater()

    def _on_log_window_closed(self):
        """Zuklappen über das Fensterkreuz ist auch ein „aus"."""
        self.log_window = None
        self.settings["show_log_window"] = False
        save_settings(self.settings)

    def set_log_visible(self, visible, persist=True):
        if visible:
            self._show_log_window()
        else:
            self._hide_log_window()
        if persist:
            self.settings["show_log_window"] = bool(visible)
            save_settings(self.settings)

    def _toggle_log(self):
        self.set_log_visible(self.log_window is None)

    # ==================================================================
    # Theme & Einstellungen
    # ==================================================================

    def _toggle_theme(self):
        self._apply_theme("light" if self.colors["name"] == "dark" else "dark")
        self.settings["theme"] = self.colors["name"]
        save_settings(self.settings)
        # Wer gerade auf der Einstellungsseite steht, sieht dort dieselbe
        # Auswahl — sie muss mitgehen, sonst zeigt sie den alten Stand.
        if self.current_page == "settings":
            self.settings_page.reload()

    def _apply_theme(self, name):
        self.colors = palette(name)
        icons.clear_cache()

        app = QApplication.instance()
        app.setStyleSheet(build_stylesheet(self.colors))

        self.rahmen_flaeche_faerben(self.colors["bg"])
        apply_palette_recursive(self, self.colors)

        self.brand_icon.setPixmap(icons.pixmap("layers", self.colors["accent"], 26, 1.7))
        self._set_sidebar_text(self.btn_theme,
                               "Helles Design" if name == "dark" else "Dunkles Design")
        self.btn_theme.set_icon_name("sun" if name == "dark" else "moon")

        for key, btn in self.nav_buttons.items():
            btn.setChecked(key == self.current_page)
            btn._refresh_icon()
        self.update_action_button()

        if self.log_window is not None:
            self.log_window.apply_palette(self.colors)
        if self.proxy_window is not None:
            apply_palette_recursive(self.proxy_window, self.colors)

        # Startseite und eingebettete Karte in den neuen Farben neu rendern
        self.browser.go_home()
        if getattr(self.leads_page, "selected_lead", None):
            self.leads_page._fill_inspector(self.leads_page.selected_lead)

    def open_settings(self):
        self.switch_page("settings")

    # ==================================================================
    # Proxys & Erweiterungen
    # ==================================================================

    def open_proxy_window(self):
        """Kleines Steuerfenster — an/aus, Rotationsart, prüfen.

        Ein eigenes Fenster, weil man Proxys typischerweise *während* einer
        laufenden Suche umstellt. Als Dialog müsste man dafür jedes Mal die
        Seite verlassen.
        """
        if self.proxy_window is None:
            gewaehlt = set(self.settings.get("stream_proof_fenster") or [])
            self.proxy_window = ProxyWindow(
                self,
                stream_proof=bool(self.settings.get("stream_proof_alle", False)
                                  or "proxy" in gewaehlt))
            self.proxy_window.geaendert.connect(self._apply_proxy_settings)
            self.proxy_window.stream_proof_changed.connect(
                lambda an: self._on_schutz_geschaltet("proxy", an))
            # Rekursiv, sonst bleiben Icons und Regler in den Standardfarben.
            apply_palette_recursive(self.proxy_window, self.colors)
            # Neben dem Hauptfenster ablegen, nicht mittig darüber.
            geo = self.geometry()
            self.proxy_window.move(geo.right() - self.proxy_window.width() - 40,
                                   geo.top() + 90)
        self.proxy_window.aktualisieren()
        self.proxy_window.show()
        self.proxy_window.raise_()
        self.proxy_window.activateWindow()

    def speichern_und_melden(self):
        """Aus dem Proxy-Fenster: Einstellungen sichern und überall anwenden."""
        modus = self.settings.get("proxy_mode", "off")
        if modus != "off":
            self.settings["proxy_last_mode"] = modus
        save_settings(self.settings)
        self._apply_proxy_settings()

    def _apply_proxy_settings(self):
        """Verteilt Pool und Schalter an Scraper-Seiten und Browser."""
        s = self.settings
        for_scraper = s.get("proxy_for_scraper", True) and s.get("proxy_mode", "off") != "off"
        pool = self.proxy_pool if for_scraper else None
        self.media_page.set_proxy_pool(pool)
        self.leads_page.set_proxy_pool(pool)

        for_browser = s.get("proxy_for_browser", False) and s.get("proxy_mode", "off") != "off"
        self.browser.set_proxy_pool(
            self.proxy_pool, enabled=for_browser,
            auto_rotate=s.get("proxy_mode") in ("round", "random"))

        self.leads_page.refresh_proxy_status()
        if self.proxy_window is not None:
            self.proxy_window.aktualisieren()

    def open_extensions(self):
        self.switch_page("browser")
        dialog = ExtensionsDialog(self.settings, self.colors, self)
        dialog.applied.connect(self._on_extensions_applied)
        dialog.exec()

    def show_extensions_popup(self):
        """Strg+E — das Chrome-artige Panel in der Browserleiste."""
        self.switch_page("browser")
        self.browser._show_extensions_popup()

    def _on_extensions_applied(self, settings):
        self.settings = settings
        active, blocked = self._apply_extension_settings()
        parts = [f"{active} Userscript(s) aktiv"]
        if blocked:
            parts.append("Blocker an")
        self.toast(" · ".join(parts), "success")

    def _on_extension_state(self, payload):
        """Schalter und Pins aus dem Browser-Panel dauerhaft sichern."""
        for key in ("extensions_disabled", "extensions_pinned", "blocker_enabled"):
            if key in payload:
                self.settings[key] = payload[key]
        save_settings(self.settings)

    def _apply_extension_settings(self):
        s = self.settings
        seed_bundled_scripts()
        # Immer alle Skripte laden — das Panel zeigt auch die abgeschalteten.
        scripts = load_userscripts(disabled=s.get("extensions_disabled") or [])
        if not s.get("extensions_enabled", True):
            for script in scripts:
                script.enabled = False
        self.browser.set_userscripts(scripts, pinned=s.get("extensions_pinned") or [])

        rules = self.browser.apply_blocker(
            enabled=s.get("blocker_enabled", True),
            active=s.get("blocker_categories") or [],
            custom_rules=s.get("blocker_rules") or [],
            allowlist=s.get("blocker_allowlist") or [],
            third_party_only=s.get("blocker_third_party_only", True),
            cosmetic=s.get("blocker_cosmetic", True),
        )
        # Nach der Blocker-Konfiguration, damit das Cosmetic-CSS mitkommt.
        active = self.browser.apply_extensions(scripts)
        return active, rules

    def _persist_allowlist(self):
        """Das Schild-Menü kann Seiten pausieren — das soll erhalten bleiben."""
        self.settings["blocker_allowlist"] = sorted(self.browser.filters.allowlist)
        save_settings(self.settings)

    # ==================================================================
    # Browser-Einstellungen, Verlauf, Downloads
    # ==================================================================

    def open_browser_settings(self, tab=0):
        self.switch_page("browserdata")
        self.browser_data_page.zeige_reiter(tab)

    def _on_browser_settings_applied(self, payload):
        self.settings = payload
        self._apply_browser_settings()
        self.toast("Browser-Einstellungen gespeichert", "success")

    def _apply_browser_settings(self):
        s = self.settings
        self.history.enabled = s.get("history_enabled", True)

        engine = SEARCH_ENGINES.get(s.get("search_engine", "duckduckgo"))
        if engine:
            self.browser.set_search_template(engine[1])

        profile = shared_profile()
        web = profile.settings()
        web.setAttribute(QWebEngineSettings.JavascriptEnabled, s.get("js_enabled", True))
        web.setAttribute(QWebEngineSettings.AutoLoadImages, s.get("images_enabled", True))

        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.NoPersistentCookies if s.get("no_persistent_cookies", False)
            else QWebEngineProfile.AllowPersistentCookies)
        profile.setHttpAcceptLanguage("de-DE,de;q=0.9,en;q=0.8")

        # QtWebEngine hat keinen DNT-Schalter — der Header kommt aus dem Interceptor.
        self.browser.set_do_not_track(s.get("do_not_track", True))
        self.browser.set_block_third_party_cookies(s.get("block_third_party_cookies", False))

    def _on_settings_saved(self, settings):
        theme_changed = settings.get("theme") != self.colors["name"]
        self.settings = settings
        if theme_changed:
            self._apply_theme(settings.get("theme", "dark"))
        wanted = bool(settings.get("show_log_window", False))
        if wanted != (self.log_window is not None):
            self.set_log_visible(wanted, persist=False)
        collapsed = bool(settings.get("sidebar_collapsed", False))
        if collapsed != self.sidebar_collapsed:
            self._set_sidebar_collapsed(collapsed)
        self.aufnahmeschutz_anwenden()

        self._nsfw_knopf_nachziehen()
        if self._nsfw_an():
            self.nsfw_page.on_settings_changed(settings)
        else:
            # Abgeschaltet heisst abgeschaltet: kein Server, der weiterhin
            # Galeriedateien ausliefert, und keine offene Seite mit Bildern.
            self.nsfw_page.shutdown()
            if self.current_page == "nsfw":
                self.switch_page("media")

        # Eine geänderte Gewichtung soll die angezeigte Liste sofort neu
        # sortieren — nachrechnen kostet keinen Abruf.
        self.leads_page.on_settings_saved(settings)

        # Neue Sperrmuster gelten auch rückwirkend: was jetzt verboten ist,
        # hat im Zwischenspeicher nichts mehr verloren.
        # Läuft nebenher und meldet sich selbst ins Protokoll, wenn es etwas zu
        # entfernen gab — das Speichern der Einstellungen soll nicht darauf
        # warten, dass zehntausende Adressen geprüft sind.
        self.media_page.purge_cache(nur_bei_aenderung=True)
        self.toast("Einstellungen gespeichert", "success")

    # ==================================================================
    # Tastenkürzel & Lebenszyklus
    # ==================================================================

    def _install_shortcuts(self):
        def sc(seq, fn):
            QShortcut(QKeySequence(seq), self).activated.connect(fn)

        sc("Ctrl+1", lambda: self.switch_page("media"))
        sc("Ctrl+2", lambda: self.switch_page("leads"))
        sc("Ctrl+3", lambda: self.switch_page("browser"))
        sc("Ctrl+4", lambda: self.switch_page("mcp"))
        # Führt bei ausgeschaltetem NSFW-Modus auf „Medien" — siehe switch_page.
        sc("Ctrl+5", lambda: self.switch_page("nsfw"))
        sc("Ctrl+,", self.open_settings)
        sc("Ctrl+B", self.toggle_sidebar)
        sc("Ctrl+P", self.open_proxy_window)
        sc("Ctrl+E", self.show_extensions_popup)
        sc("Ctrl+Shift+L", self._toggle_log)

    # ==================================================================
    # Aufnahmeschutz („Stream Proof")
    # ==================================================================

    def _schutz_fuer(self, fenster):
        """Soll dieses Fenster aus Bildschirmaufnahmen herausgehalten werden?"""
        if self.settings.get("stream_proof_alle", False):
            return True
        gewaehlt = set(self.settings.get("stream_proof_fenster") or [])
        if fenster is self:
            return "haupt" in gewaehlt
        if fenster is self.log_window:
            return "protokoll" in gewaehlt
        if fenster is self.proxy_window:
            return "proxy" in gewaehlt
        # Alles Übrige — Dialoge, Aufklapper — hängt an „alle Fenster".
        return False

    def _tarnname(self):
        """Wie ein geschütztes Fenster nach aussen heissen soll.

        Leer heisst: gar nicht tarnen. Ein selbst gesetzter Name geht vor, sonst
        steht der Standard ein — ein leeres Feld soll die Tarnung nicht
        stillschweigend aushebeln.
        """
        if not self.settings.get("stream_proof_tarnung", False):
            return ""
        return ((self.settings.get("stream_proof_tarnname") or "").strip()
                or aufnahmeschutz.TARNTITEL)

    def aufnahmeschutz_anwenden(self):
        """Nach jeder Änderung: alle offenen Fenster auf den Stand bringen."""
        self._schutz_waechter.alle_nachziehen()
        # Die Schnellschalter zeigen dieselbe Wahl wie die Einstellungsseite —
        # sie müssen mitgehen, egal von wo die Änderung kam.
        erzwungen = bool(self.settings.get("stream_proof_alle", False))
        for fenster in (self.log_window, self.proxy_window):
            if fenster is not None:
                fenster.btn_schutz.stand_setzen(self._schutz_fuer(fenster), erzwungen)

    def _on_schutz_geschaltet(self, schluessel, an):
        """Ein Schnellschalter in einer Fensterkopfzeile wurde umgelegt."""
        gewaehlt = set(self.settings.get("stream_proof_fenster") or [])
        gewaehlt.add(schluessel) if an else gewaehlt.discard(schluessel)
        self.settings["stream_proof_fenster"] = sorted(gewaehlt)
        save_settings(self.settings)
        self.aufnahmeschutz_anwenden()
        # Die Einstellungsseite zeigt dieselbe Wahl — sie muss mitgehen.
        if self.current_page == "settings":
            self.settings_page.reload()

    def _maximiert_geaendert(self, maximiert):
        self.btn_max.set_icon_name("restore" if maximiert else "maximize")
        self.btn_max.setToolTip("Verkleinern" if maximiert else "Vollbild")
        # Die Tab-Leiste des Browsers trägt dieselben Knöpfe — sie muss mitgehen.
        if hasattr(self, "browser"):
            self.browser.tabs.set_maximiert(maximiert)
        # Im Vollbild gibt es keinen Rand mehr zu zeigen — eine Linie mitten
        # am Bildschirmrand sähe nach einem Fehler aus.
        shell = self.centralWidget()
        shell.setProperty("maximiert", "true" if maximiert else "false")
        shell.style().unpolish(shell)
        shell.style().polish(shell)

    def _render_reste_aufraeumen(self):
        """Renderbrowser früherer Läufe beenden.

        Bricht ein Lauf hart ab, bleiben headless-Chrome-Prozesse stehen — über
        Tage werden daraus Dutzende, die still Gigabytes belegen. Aufgeräumt
        wird nur, was einer App gehört, die nicht mehr lebt.

        In einem eigenen Thread: das Aufspüren geht über eine Prozessabfrage
        des Systems und braucht seine Zeit. Im GUI-Thread wäre das eine Pause
        gleich nach dem Start.
        """
        def arbeit():
            try:
                ergebnis = prozesse.verwaiste_aufraeumen()
            except Exception:
                return
            if ergebnis["prozesse"] or ergebnis["ordner"]:
                # Über ein Signal zurück in den GUI-Thread — direkt zu loggen
                # wäre ein Zugriff von aussen auf die Oberfläche.
                self.reste_aufgeraeumt.emit(ergebnis["prozesse"], ergebnis["ordner"])

        threading.Thread(target=arbeit, name="render-reste", daemon=True).start()

    def _on_reste_aufgeraeumt(self, anzahl, ordner):
        self.log(f"Aufgeräumt: {anzahl} übrig gebliebene Renderbrowser aus früheren "
                 f"Läufen beendet ({ordner} Profilordner entfernt)", "info")

    def _load_media_cache(self):
        """Die Zwischenspeicher nachladen, sobald das Fenster steht."""
        self.media_cache.laden()
        zahlen = self.media_cache.kennzahlen()
        if zahlen["seiten"] or zahlen["masse"]:
            self.log(f"Zwischenspeicher bereit: {zahlen['seiten']} Seiten, "
                     f"{zahlen['masse']} gemerkte Auflösungen", "info")

        self.lead_cache.laden()
        firmen = self.lead_cache.kennzahlen()["firmen"]
        if firmen:
            self.log(f"Lead-Speicher bereit: {firmen} gemerkte Firmen", "info")

        self.dubletten.laden()
        dateien = self.dubletten.kennzahlen()["dateien"]
        if dateien:
            self.log(f"Prüfsummen bereit: {dateien} bereits geladene Dateien", "info")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.toast_widget.isVisible():
            self.toast_widget._reposition()

    def closeEvent(self, event):
        self.rahmen_abbauen()
        self._schutz_waechter.abbauen()
        for task in (self.media_page.scan_task, self.media_page.download_task, self.leads_page.task):
            try:
                task.stop()
            except Exception:
                pass
        save_settings(self.settings)
        self.history.save()
        self.downloads.save()
        # Hier ausnahmsweise abwartend: ein Hintergrund-Thread würde beim
        # Beenden mitten im Schreiben abgerissen.
        self.media_cache.speichern(im_hintergrund=False)
        self.lead_cache.speichern(im_hintergrund=False)
        if self.log_window is not None:
            self.log_window.closed.disconnect(self._on_log_window_closed)
            self.log_window.topmost_changed.disconnect(self._on_log_topmost)
            self.log_window.stream_proof_changed.disconnect()
            self.log_window.close()
            self.log_window = None
        # Reihenfolge zählt: erst die Web-Views abbauen, dann darf das
        # gemeinsame Chromium-Profil weg.
        try:
            self.media_page.shutdown()
            self.mcp_page.shutdown()
            self.nsfw_page.shutdown()
            self.leads_page.shutdown()
            self.browser.shutdown()
        except Exception:
            pass
        super().closeEvent(event)
