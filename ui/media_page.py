"""Seite „Medien" — Webseite scannen, Treffer prüfen, herunterladen."""

import csv
import io
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QFrame,
    QHeaderView,
    QLineEdit,
    QMenu,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from core import save_settings
from core import helfer, medientypen
from core.media_verlauf import MedienVerlauf
from core.media_scraper import (
    download_reihenfolge,
    PROFIL_SCHLUESSEL,
    SEITEN_SCHLUESSEL,
    scan_profil,
    seiten_schluessel,
    wirksame_settings,
    ARTEN_NAMEN,
    BEKANNTE_KANTEN,
    beste_varianten,
    blacklist_pruefer,
    gesuchte_arten,
    groesse_aus_name,
    teilen_fassungen,
    tiefe_text,
    webp_als_gif,
)

from . import icons, webpages
from .download_dialog import DownloadDialog
from .download_window import DownloadWindow
from .filter_werkstatt import META_SCHLUESSEL
from .imageview import ImageView
from .kacheln import KachelAnsicht
from .tasks import (
    AdresseAufloesenTask,
    DimensionScanTask,
    MediaDownloadTask,
    MediaScanTask,
    PreviewFetchTask,
    VideoFetchTask,
    VideoVorhalteTask,
    video_cache_path,
    video_cache_treffer,
)
from .theme import SP_2, SP_3, SP_4
from .videoview import VideoView, VideoWindow
from .vorschau_window import VorschauWindow
from .widgets import (
    Badge,
    Button,
    Card,
    Chip,
    EmptyState,
    IconButton,
    Label,
    divider,
    frage_mit_merken,
    hbox,
    vbox,
)

# Klassische Stufen der Qualitätsleiter — „480p", „1080p". Sie sind Höhen.
# Gebraucht nur als letzte Vermutung, wenn kein gemessener Treffer derselben
# Seite verrät, welche Achse eine nackte Zahl im Dateinamen meint.
LEITER_HOEHEN = frozenset({144, 180, 240, 270, 360, 480, 540, 576, 720,
                           1080, 1440, 2160, 4320})

TYPE_ICONS = {"image": "image", "gif": "film", "video": "play"}
TYPE_LABELS = {"image": "Bild", "gif": "GIF", "video": "Video"}

# So viel vom Videoanfang reicht für ein Standbild — der Rest bleibt liegen.
POSTER_BYTES = 6 * 1024 * 1024

UNBEKANNT = "?"        # Schlüssel für Dateien, deren Auflösung nicht lesbar war
REST = "*"             # Sammeleintrag für alles, was nicht im Menü steht
MENU_MAX = 14          # mehr Einträge sind keine Auswahl mehr, sondern eine Wand

# Bekannte Standardgrössen. Sie stehen im Menü, sobald sie vorkommen — nach
# ihnen sucht man, und sie sind sofort wiederzuerkennen.
GAENGIGE_AUFLOESUNGEN = {
    # 16:9
    "3840×2160", "2560×1440", "1920×1080", "1600×900", "1366×768", "1280×720",
    "854×480", "640×360", "426×240",
    # 4:3 und 3:2
    "1600×1200", "1280×960", "1024×768", "800×600", "640×480", "320×240",
    "1440×960", "1200×800", "600×400",
    # Quadrate und typische Vorschaubilder
    "1080×1080", "600×600", "512×512", "400×400", "300×300", "256×256",
    "200×200", "150×150", "128×128", "100×100", "64×64", "32×32", "16×16",
    # Hochkant (Handy, Poster)
    "1080×1920", "720×1280", "1080×1350", "800×1200",
}


def _alter_text(zeit):
    """„vor 3 Minuten", „vor 2 Tagen" — wie alt ist der gemerkte Stand?"""
    if not zeit:
        return "unbekanntes Alter"
    sekunden = max(0, int(time.time() - zeit))
    if sekunden < 90:
        return "gerade eben"
    for grenze, teiler, name in ((3600, 60, "Minute"), (86400, 3600, "Stunde"),
                                 (30 * 86400, 86400, "Tag")):
        if sekunden < grenze:
            wert = sekunden // teiler
            return f"vor {wert} {name}{'n' if wert != 1 else ''}"
    return f"vor {sekunden // 86400} Tagen"


def _ist_seite(item):
    """Steht hinter dem Treffer eine Videoseite statt einer Datei?

    Dort liegt HTML, und das mit Absicht: der Player, etwa ein eingebettetes
    `<iframe>`. Die Messung hielt das für eine Bezahlschranke und warf genau
    die Treffer hinaus, die der Scanner in den Playern gefunden hatte.
    Auflösung und Laufzeit gibt es erst, wenn yt-dlp die Seite aufgelöst hat.
    """
    return item.get("source") == "Seite"


def _size_key(item):
    """Die Auflösung eines Treffers als Schlüssel für Filter und Anzeige."""
    breite, hoehe = item.get("width"), item.get("height")
    return f"{breite}×{hoehe}" if breite and hoehe else UNBEKANNT


def _size_label(item):
    schluessel = _size_key(item)
    if schluessel != UNBEKANNT:
        return schluessel
    return _name_size_label(item)


def _name_size_label(item):
    """Auflösung laut Dateiname — und als solche kenntlich.

    Die Tilde und das Fragezeichen sind kein Schmuck: gemessen ist das nicht,
    sondern abgelesen von dem, was die Seite in den Namen geschrieben hat. Wer
    danach sortiert oder aussortiert, soll auf einen Blick sehen, worauf er
    sich gerade verlässt. Steht nur eine Achse fest, bleibt die andere offen,
    statt sie zu erfinden.
    """
    breite, hoehe = item.get("name_width") or 0, item.get("name_height") or 0
    if breite and hoehe:
        return f"~{breite}×{hoehe}"
    if hoehe:
        return f"~?×{hoehe}"
    if breite:
        return f"~{breite}×?"
    return "—"


def _flaeche(item):
    """Bildfläche zum Sortieren — notfalls aus dem Dateinamen geschätzt.

    Nur zum Ordnen, angezeigt wird davon nichts. Eine Zeile mit „~?×1080"
    gehört über eine mit „640×360" und nicht ans Ende zu allem Unbekannten.
    Für die fehlende Achse dient 16:9 als Annahme — für eine Rangfolge genügt
    das, für die Anzeige wäre es eine Behauptung zu viel.
    """
    breite, hoehe = item.get("width") or 0, item.get("height") or 0
    if breite and hoehe:
        return breite * hoehe
    breite, hoehe = item.get("name_width") or 0, item.get("name_height") or 0
    if breite and hoehe:
        return breite * hoehe
    if hoehe:
        return hoehe * hoehe * 16 // 9
    if breite:
        return breite * breite * 9 // 16
    return 0


def _ext_label(item):
    """Dateiendung als Kürzel.

    Leer heisst hier nicht „vergessen", sondern „aus der Adresse nicht
    ablesbar" — endungslose Adressen sind bei Bilddiensten der Normalfall.
    Was wirklich ankommt, entscheidet sich erst beim Herunterladen.
    """
    return (item.get("ext") or "").lstrip(".").upper() or "—"


def _dauer_label(item):
    """Laufzeit als 0:39 bzw. 1:02:44."""
    sekunden = item.get("duration") or 0
    if sekunden <= 0:
        return "—"
    gesamt = int(round(sekunden))
    stunden, rest = divmod(gesamt, 3600)
    minuten, sek = divmod(rest, 60)
    return f"{stunden}:{minuten:02d}:{sek:02d}" if stunden else f"{minuten}:{sek:02d}"


def _bytes_label(item):
    """Dateigrösse in der Einheit, die am wenigsten Nullen braucht."""
    zahl = item.get("bytes") or 0
    if zahl <= 0:
        return "—"
    for einheit, schwelle in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if zahl >= schwelle:
            wert = zahl / schwelle
            # Unter zehn eine Nachkommastelle, darüber wäre sie Rauschen.
            return f"{wert:.1f} {einheit}" if wert < 10 else f"{wert:.0f} {einheit}"
    return f"{zahl} B"


def _size_sort(schluessel):
    """Sortiert nach Fläche, Unbekanntes und den Sammeleintrag ans Ende."""
    if schluessel in (UNBEKANNT, REST):
        return (1, 0, 0)
    breite, _, hoehe = schluessel.partition("×")
    return (0, -(int(breite) * int(hoehe)), -int(breite))


class _StayMenu(QMenu):
    """Menü, das beim Anhaken offen bleibt — sonst wäre Mehrfachauswahl eine Qual.

    Rechtsklick auf einen Eintrag bietet an, ihn ganz aus der Liste zu nehmen;
    gemeldet wird das über `entfernen_angefragt`.
    """

    entfernen_angefragt = Signal(str)

    def mouseReleaseEvent(self, event):
        eintrag = self.activeAction()
        if (event.button() == Qt.LeftButton and eintrag is not None
                and eintrag.isCheckable() and eintrag.isEnabled()):
            eintrag.trigger()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        eintrag = self.actionAt(event.pos())
        schluessel = eintrag.data() if eintrag is not None else None
        if not schluessel or schluessel == REST:
            return
        klein = QMenu(self)
        klein.addAction(f"{schluessel} aus der Liste nehmen",
                        lambda: self.entfernen_angefragt.emit(schluessel))
        klein.exec(event.globalPos())


class MediaPage(QWidget):
    # Meldet aus dem Putz-Faden zurück in die Oberfläche: die Menge der
    # Adressen, die unter die Sperre fallen.
    cache_geputzt = Signal(object)
    # Meldet aus dem Nachrüst-Faden zurück, dass die Helfer da sind.
    helfer_geholt = Signal(str)

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.items = []
        self.checked_ids = set()
        # Welche Adressen schon gescannt wurden und was davon geladen ist.
        self.verlauf = MedienVerlauf()
        # Die Seite, aus der die aktuelle Liste stammt — gesetzt beim Scan-Start.
        # Downloads werden ihr gutgeschrieben, auch wenn im Feld schon eine
        # neue Adresse steht.
        self._verlauf_url = ""
        self.filter = "all"
        # Adressen, die von der Fassung des Players überholt sind — berechnet
        # wird erst, wenn jemand fragt. `None` heisst „noch nicht gezählt".
        self._teilen_weg = None
        self._spieler_vorrang = bool(self.ctx.settings.get("spieler_vorrang", True))
        # Stand der Filter beim letzten Ausmisten des Zwischenspeichers.
        self._letzte_filter_signatur = None
        self._putz_laeuft = False      # sucht gerade ein Faden nach Gesperrtem?
        # Muster, die nur für den laufenden Scan gelten. Bewusst nirgends
        # abgelegt: wer „nur dieser Scan" wählt, will genau das — und findet
        # sie beim nächsten Start nicht als Altlast wieder.
        self._sitzungs_muster = []
        # Die Einstellungen, mit denen der laufende Scan arbeitet. Der Faden
        # hält genau dieses Wörterbuch und liest die Muster bei jeder Adresse
        # neu daraus — wer mitten im Lauf sperrt, wirkt damit sofort, statt
        # bis zum nächsten Scan zu warten.
        self._scan_settings = None
        # Je Kategorie: None = alles zeigen, sonst die Menge erlaubter Auflösungen.
        self.size_filter = {"image": None, "gif": None}
        self.size_extra = set()        # von Hand dazugelegte Auflösungen
        self.size_hidden = set()       # aus der Liste genommene Auflösungen
        self.sort_mode = None          # None | "desc" | "asc"
        self.sort_col = 3              # Auflösung, Dauer oder Grösse
        self._row_by_id = {}
        self._display_order = []
        self._counts_cache = {}
        self._choices_cache = {}
        self._nach_url = None          # URL -> Treffer; siehe `_item_zu_url`
        self._live_aktiv = False       # kam schon ein Live-Schwung dieses Scans?
        self._untauglich = 0           # ausgeblendet, wartet auf das Ausräumen
        # Wie viele Bilder sich während des Laufs als GIF entpuppt haben. Nur
        # dann muss die Tabelle am Ende überhaupt neu entstehen.
        self._umgetypt_gesamt = 0
        # Laufende Zählung je Kategorie. Die Chips fragten sie bisher bei jedem
        # Fund über alle Treffer neu ab — viermal die ganze Liste, und das
        # dutzendfach je Sekunde. Fortgeschrieben kostet dasselbe fast nichts.
        self._typ_zaehler = {"image": 0, "gif": 0, "video": 0}
        # Treffer, die seit dem letzten Zeichnen hereingekommen sind.
        self._scan_puffer = []
        # So viele Zeilen stehen gerade sichtbar in der Tabelle. Mitgezählt
        # statt nachgezählt: ob die Tabelle oder das Leerbild zu zeigen ist,
        # wird bei jedem Schwung neu entschieden, und dafür jedes Mal alle
        # Treffer durchzuprüfen war einer der Gründe für das Stocken.
        # Qt selbst zu fragen scheidet aus: `isVisible()` meldet auch dann
        # „nein", wenn bloss gerade eine andere Seite offen ist.
        self._sichtbar = 0
        self.selected_item = None
        self._colors = None
        self._gif_buffer = None
        self._gif_bytes = None
        self._syncing = False
        self._video_windows = []
        self._fenster_suchen = {}       # AdresseAufloesenTask -> VideoWindow, siehe `open_video_seite`
        self._vorschau = None           # das eine Vorschaufenster des Sammelkorbs
        # Das Fortschrittsfenster des laufenden Downloads, und was auf den
        # nächsten Lauf wartet: ein Wiederholen, das nicht mehr in den alten
        # Schwung passte.
        self._dl_fenster = None
        self._dl_wartend = []

        self.proxy_pool = None

        # Taktbremse für die Live-Anzeige. Der Scan meldet nach *jeder* fertigen
        # Seite — bei einem Crawl über hunderte Seiten sind das dutzende
        # Meldungen je Sekunde, und jede zog früher einen vollen Durchlauf über
        # alle Treffer nach sich. Gesammelt und viermal je Sekunde gezeichnet
        # sieht man denselben Fortschritt, ohne dass die Anzeige mehr zeichnet
        # als sie arbeitet.
        self._scan_takt = QTimer(self)
        self._scan_takt.setInterval(250)
        self._scan_takt.timeout.connect(self._scan_puffer_leeren)

        # Scan wegen Rate-Limit (429) angehalten. `_pause_info` ist, was der
        # Scan zuletzt gemeldet hat — None, solange nichts angehalten ist. Die
        # Uhr lässt die Leiste mitzählen, wie lange schon gewartet wird.
        self._pause_info = None
        self._pause_seit = None
        self._pause_uhr = QTimer(self)
        self._pause_uhr.setInterval(1000)
        self._pause_uhr.timeout.connect(self._pause_text_setzen)

        self.scan_task = MediaScanTask(self)
        self.download_task = MediaDownloadTask(self)
        self.preview_task = PreviewFetchTask(self)
        self.dimension_task = DimensionScanTask(self)
        self.aufloesen_task = AdresseAufloesenTask(self)

        self.scan_task.log.connect(self.ctx.log)
        self.dimension_task.log.connect(self.ctx.log)
        self.dimension_task.results.connect(self._on_dimensions)
        self.dimension_task.untauglich.connect(self._on_untauglich)
        self.dimension_task.progress.connect(self._on_dimension_progress)
        self.dimension_task.finished.connect(self._on_dimensions_done)
        self.download_task.log.connect(self.ctx.log)
        self.scan_task.finished.connect(self._on_scan_finished)
        self.scan_task.found.connect(self._on_scan_found)
        self.scan_task.pausiert.connect(self._on_scan_pausiert)
        self.download_task.progress.connect(self._on_download_progress)
        self.download_task.finished.connect(self._on_download_finished)
        # Einmal verbunden, nicht je Fenster: das Fenster kommt und geht, die
        # Aufgabe bleibt — und eine Verbindung zu einem geschlossenen Fenster
        # wäre genau die Art Faden, die später abreisst.
        self.download_task.stand.connect(self._on_download_stand)
        self.preview_task.loaded.connect(self._on_preview_loaded)
        self.preview_task.error.connect(self._on_preview_error)
        self.aufloesen_task.log.connect(self.ctx.log)
        self.aufloesen_task.gefunden.connect(self._on_adresse_gefunden)
        self.aufloesen_task.fehlgeschlagen.connect(self._on_adresse_fehlt)
        self.cache_geputzt.connect(self._on_cache_geputzt)
        self.helfer_geholt.connect(self._on_helfer_geholt)
        self._nach_helfer = None       # was nach dem Nachrüsten weitergeht

        self._build()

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
        split.setSizes([720, 480])
        root.addWidget(split, 1)

    def _build_controls(self):
        card = Card(padding=SP_4, spacing=SP_3)

        row1 = hbox(spacing=SP_2)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("https://beispiel.ch/galerie — Adresse der Seite, die gescannt werden soll")
        self.url_input.setClearButtonEnabled(True)
        self.url_input.returnPressed.connect(self.start_scan)
        # Beim Tippen mitziehen: das Profil soll schon zu sehen sein, bevor
        # man auf „Scannen" drückt, nicht erst im Nachhinein im Protokoll.
        self.url_input.textChanged.connect(lambda _=None: self._profil_anwenden())
        # Beim Tippen frühere Adressen vorschlagen.
        self._verlauf_vorschlag = QCompleter([], self.url_input)
        self._verlauf_vorschlag.setCaseSensitivity(Qt.CaseInsensitive)
        self._verlauf_vorschlag.setFilterMode(Qt.MatchContains)
        self.url_input.setCompleter(self._verlauf_vorschlag)
        self._verlauf_vorschlaege_auffrischen()
        row1.addWidget(self.url_input, 1)
        self.btn_verlauf = IconButton("clock", "Verlauf: zuletzt gescannte Adressen",
                                      on_click=self._verlauf_zeigen)
        row1.addWidget(self.btn_verlauf)

        # Kein „Einfügen"-Knopf: Strg+V und das Kontextmenü des Feldes können
        # das ohnehin. Der Platz gehört dem Live-Schalter.
        self.btn_live = Button("Live", "activity", variant="chip",
                               tooltip="Treffer erscheinen schon während des Scans, "
                                       "statt erst am Ende auf einen Schlag")
        self.btn_live.setCheckable(True)
        self.btn_live.setChecked(bool(self.ctx.settings.get("live_results", True)))
        self.btn_live.toggled.connect(self._on_live_toggled)
        row1.addWidget(self.btn_live)

        # Direkt neben „Live", weil beides dasselbe Bedürfnis bedient: schnell
        # umschalten, ohne durch die Einstellungen zu gehen. Der Schalter wirkt
        # sofort auf die Liste — ausgeblendet wird nur, nichts wird verworfen,
        # also ist der Weg zurück ein Klick und kein neuer Scan.
        self.btn_spieler = Button(
            "Spieler", "play", variant="chip",
            tooltip="Von zwei Fassungen derselben Aufnahme nur die zeigen, die "
                    "der Player der Seite abspielt.\nDie andere steht bloss im "
                    "og:video und im ld+json der Seite — sie ist für "
                    "Vorschaukarten gedacht,\noft kleiner und häufig mit "
                    "Wasserzeichen. Ausgeschaltet stehen beide in der Liste.")
        self.btn_spieler.setCheckable(True)
        # Vor dem Verbinden setzen: sonst liefe der Umschalter schon los,
        # bevor die Tabelle überhaupt steht.
        self.btn_spieler.setChecked(self._spieler_vorrang)
        self.btn_spieler.toggled.connect(self._on_spieler_toggled)
        row1.addWidget(self.btn_spieler)

        self.btn_preview_site = Button("Seite ansehen", "globe", tooltip="Die Seite im eingebauten Browser öffnen",
                                       on_click=self._preview_site)
        row1.addWidget(self.btn_preview_site)

        self.btn_scan = Button("Scannen", "search", variant="primary", on_click=self.start_scan)
        row1.addWidget(self.btn_scan)
        card.add_layout(row1)

        card.add_layout(self._build_art_row())

        row2 = hbox(spacing=SP_2)
        row2.addWidget(Label("Zielordner", role="metaKey"))
        # Der zuletzt gewählte Zielordner. Früher stand hier bei jedem Start
        # wieder `Downloads\ScrapedContent` — die Wahl galt nur bis zum Beenden.
        self.path_input = QLineEdit(
            str(self.ctx.settings.get("download_dir")
                or (Path.home() / "Downloads" / "ScrapedContent")))
        self.path_input.textChanged.connect(
            lambda t: self.ctx.set_download_dir(t))
        # Gespeichert wird erst, wenn die Eingabe fertig ist — nicht bei jedem
        # Tastendruck die ganze Konfiguration neu schreiben.
        self.path_input.editingFinished.connect(self._zielordner_merken)
        # Der Konstruktor oben löst `textChanged` nicht aus: Browser-Downloads
        # und MCP sollen den gemerkten Ordner aber auch gleich kennen.
        self.ctx.set_download_dir(self.path_input.text())
        row2.addWidget(self.path_input, 1)

        self.btn_browse = IconButton("folder", "Ordner wählen", on_click=self._browse_folder)
        self.btn_open_folder = IconButton("external", "Ordner im Explorer zeigen", on_click=self._open_folder)
        row2.addWidget(self.btn_browse)
        row2.addWidget(self.btn_open_folder)

        row2.addWidget(divider(vertical=True))
        self.chk_cache = QCheckBox("Smart Cache")
        self.chk_cache.setChecked(bool(self.ctx.settings.get("smart_cache", True)))
        self.chk_cache.setToolTip(
            "Merkt sich, was auf einer Seite gefunden wurde, und zeigt es beim "
            "nächsten Mal sofort an — der Scan läuft dahinter weiter und ersetzt "
            "die Liste.\nAusgeschaltet wird der Zwischenspeicher nicht mehr "
            "gelesen, aber weiterhin gefüllt.")
        self.chk_cache.toggled.connect(self._on_cache_toggled)
        row2.addWidget(self.chk_cache)

        self.btn_cache_clear = IconButton("trash", "Zwischenspeicher leeren — diese Seite oder alles", size=14,
                                          on_click=self._clear_cache)
        row2.addWidget(self.btn_cache_clear)

        self.chk_selenium = QCheckBox("JS-Rendering (Selenium)")
        self.chk_selenium.setToolTip("Langsamer, findet aber Medien, die erst per JavaScript geladen werden")
        row2.addWidget(self.chk_selenium)

        self.chk_429 = QCheckBox("429 ignorieren")
        self.chk_429.setChecked(bool(self.ctx.settings.get("ignore_429", False)))
        self.chk_429.setToolTip(
            "Aus: Antwortet der Server mit 429 (Rate-Limit, zu viele Anfragen), "
            "hält der Scan an und wartet auf „Weiter scannen“.\nDann geht es mit "
            "genau den Seiten weiter, die noch offen sind — nicht von vorn.\n"
            "An: Seiten mit 429 werden übergangen und der Scan läuft durch; "
            "ihre Medien fehlen dann.\nWirkt auch auf einen laufenden Scan.")
        self.chk_429.toggled.connect(self._on_429_toggled)
        row2.addWidget(self.chk_429)
        card.add_layout(row2)

        card.add(self._build_pause_leiste())
        return card

    def _build_pause_leiste(self):
        """Steht nur da, solange ein Scan wegen 429 angehalten ist."""
        self.pause_leiste = QFrame()
        self.pause_leiste.setObjectName("scanPause")
        lay = hbox(self.pause_leiste, margins=(SP_3, SP_2, SP_2, SP_2), spacing=SP_3)

        spalte = vbox(spacing=2)
        self.lbl_pause_titel = Label("", role="scanPauseTitel")
        spalte.addWidget(self.lbl_pause_titel)
        self.lbl_pause_text = Label("", role="scanPauseText", wrap=True)
        spalte.addWidget(self.lbl_pause_text)
        lay.addLayout(spalte, 1)

        self.btn_weiter = Button("Weiter scannen", "play", variant="primary",
                                 tooltip="Dort weitermachen, wo der erste 429 kam",
                                 on_click=self._scan_fortsetzen)
        lay.addWidget(self.btn_weiter, 0, Qt.AlignVCenter)

        self.pause_leiste.hide()
        return self.pause_leiste

    def _build_art_row(self):
        """Was der Scan überhaupt einsammeln soll.

        Bewusst hier oben bei der Adresse und nicht unten bei den Filterchips:
        das ist keine Ansichtssache, sondern wirkt auf den Scan selbst. Wer nur
        Videos sucht, lädt keine tausend Vorschaubilder mit.
        """
        row = hbox(spacing=SP_2)
        row.addWidget(Label("Suchen nach", role="metaKey"))

        gesucht = gesuchte_arten(self.ctx.settings)
        self.art_chips = []
        # Der Hinweis stand früher als langer Text in der Leiste — jetzt dort,
        # wo er gebraucht wird: am Chip selbst.
        hinweis = ("Wirkt beim nächsten Scan. Ein animiertes WebP gilt bis zur "
                   "Messung als Bild — es taucht also nur auf, wenn auch Bilder "
                   "gesucht sind.")
        for art, text in (("image", "Bilder"), ("gif", "GIFs"), ("video", "Videos")):
            chip = Chip(text)
            chip.setToolTip(hinweis)
            chip.setChecked(art in gesucht)
            chip.toggled.connect(lambda an, a=art: self._on_art_toggled(a, an))
            self.art_chips.append((chip, art))
            row.addWidget(chip)

        row.addStretch(1)

        # Der Profil-Knopf trägt seinen Zustand im Text: ein Profil, das im
        # Verborgenen wirkt, wäre genau die Sorte unsichtbarer Einstellung, die
        # schon einmal einen Abend gekostet hat.
        self.btn_profil = Button("Profil", "bookmark", variant="ghost",
                                 on_click=self._profil_menue)
        row.addWidget(self.btn_profil)
        return row

    # ------------------------------------------------------------------
    # Scan-Profile je Seite
    # ------------------------------------------------------------------

    def _profil_anwenden(self):
        """Das Profil der eingetippten Adresse auf die Bedienelemente legen.

        Sichtbar statt heimlich: die Chips und der Rendering-Haken zeigen
        danach, was beim Scan wirklich passiert. Die Tiefe hat hier kein
        Bedienelement — sie steht deshalb am Knopf.
        """
        profil = scan_profil(self.ctx.settings, self.url_input.text().strip())
        wirt = seiten_schluessel(self.url_input.text().strip())

        if not profil:
            self.btn_profil.setText("Profil")
            self.btn_profil.setToolTip(
                f"Für {wirt} ist nichts gemerkt." if wirt else
                "Zuerst eine Adresse eingeben.")
            return

        if "scan_types" in profil:
            gewaehlt = set(profil["scan_types"] or ())
            for chip, art in self.art_chips:
                # Ohne Signalsperre schriebe jeder Chip die globale Einstellung
                # um — das Profil würde beim blossen Ansehen zur neuen Vorgabe.
                chip.blockSignals(True)
                chip.setChecked(art in gewaehlt)
                chip.blockSignals(False)
                chip._refresh_icon()
        if "render" in profil:
            self.chk_selenium.setChecked(bool(profil["render"]))

        teile = []
        if "depth" in profil:
            teile.append(f"Tiefe {tiefe_text(profil['depth'])}")
        if "render" in profil:
            teile.append("JS an" if profil["render"] else "JS aus")
        self.btn_profil.setText(f"Profil: {wirt}")
        self.btn_profil.setToolTip(
            f"Gemerkt für {wirt}" + (" — " + ", ".join(teile) if teile else ""))

    def _profil_menue(self):
        wirt = seiten_schluessel(self.url_input.text().strip())
        if not wirt:
            self.ctx.toast("Zuerst eine Adresse eingeben.", "warning")
            return
        farbe = (self._colors or {}).get("text", "#e7edf6")
        menu = QMenu(self)
        menu.addAction(icons.icon("bookmark", farbe, 15),
                       f"Aktuelle Einstellungen für {wirt} merken",
                       self._profil_merken)
        if scan_profil(self.ctx.settings, self.url_input.text().strip()):
            menu.addAction(icons.icon("trash", farbe, 15),
                           f"Profil für {wirt} entfernen", self._profil_weg)
        menu.exec(self.btn_profil.mapToGlobal(self.btn_profil.rect().bottomLeft()))

    def _profil_merken(self):
        wirt = seiten_schluessel(self.url_input.text().strip())
        if not wirt:
            return
        s = self.ctx.settings
        profile = dict(s.get(PROFIL_SCHLUESSEL) or {})
        profile[wirt] = {
            "depth": int(s.get("depth", 1)),
            "scan_types": [a for chip, a in self.art_chips if chip.isChecked()],
            "render": bool(self.chk_selenium.isChecked()),
            "scroll_rounds": int(s.get("scroll_rounds", 10)),
            "page_timeout": int(s.get("page_timeout", 20)),
        }
        s[PROFIL_SCHLUESSEL] = profile
        save_settings(s)
        self._profil_anwenden()
        self.ctx.toast(f"Profil für {wirt} gemerkt", "success")
        self.ctx.log(f"Scan-Profil für {wirt}: Tiefe {tiefe_text(profile[wirt]['depth'])}, "
                     f"{'JS an' if profile[wirt]['render'] else 'JS aus'}, "
                     f"{', '.join(profile[wirt]['scan_types'])}", "info")

    def _profil_weg(self):
        wirt = seiten_schluessel(self.url_input.text().strip())
        profile = dict(self.ctx.settings.get(PROFIL_SCHLUESSEL) or {})
        if profile.pop(wirt, None) is None:
            return
        self.ctx.settings[PROFIL_SCHLUESSEL] = profile
        save_settings(self.ctx.settings)
        self._profil_anwenden()
        self.ctx.toast(f"Profil für {wirt} entfernt", "info")

    def _on_art_toggled(self, art, an):
        gewaehlt = {a for chip, a in self.art_chips if chip.isChecked()}
        if not gewaehlt:
            # Nichts zu suchen ergibt keinen Scan. Statt das erst hinterher mit
            # „0 Treffer" zu quittieren, bleibt der zuletzt abgewählte Chip an.
            for chip, a in self.art_chips:
                if a == art:
                    chip.blockSignals(True)
                    chip.setChecked(True)
                    chip.blockSignals(False)
                    chip._refresh_icon()
            self.ctx.toast("Mindestens eine Medienart muss gesucht werden.", "warning")
            return

        for chip, _a in self.art_chips:
            chip._refresh_icon()
        self.ctx.settings["scan_types"] = [a for a in ("image", "gif", "video")
                                           if a in gewaehlt]
        save_settings(self.ctx.settings)

    def _build_results(self):
        card = Card("Gefundene Medien", padding=SP_4, spacing=SP_3)

        self.btn_check_all = IconButton("check-square", "Alle anhaken", on_click=self._check_all)
        self.btn_uncheck_all = IconButton("square", "Auswahl aufheben", on_click=self._uncheck_all)
        self.btn_download = Button("Herunterladen", "download", variant="primary",
                                   on_click=self.start_download)
        self.btn_download.setEnabled(False)
        self.btn_export = IconButton("share", "Trefferliste ausgeben  (.txt, .m3u, .csv)",
                                     on_click=self._export_menue)
        self._ansicht = self.ctx.settings.get("medien_ansicht", "liste")
        self.btn_ansicht = IconButton(
            "list" if self._ansicht == "kacheln" else "grid",
            "Zur Listenansicht" if self._ansicht == "kacheln" else "Zur Kachelansicht",
            on_click=self._ansicht_wechseln)
        card.add_action(self.btn_ansicht)
        card.add_action(self.btn_check_all)
        card.add_action(self.btn_uncheck_all)
        card.add_action(self.btn_export)
        card.add_action(self.btn_download)

        chips = hbox(spacing=SP_2)
        self.chip_all = Chip("Alle", on_click=lambda: self.set_filter("all"))
        self.chip_img = Chip("Bilder", on_click=lambda: self.set_filter("image"))
        self.chip_gif = Chip("GIFs", on_click=lambda: self.set_filter("gif"))
        self.chip_vid = Chip("Videos", on_click=lambda: self.set_filter("video"))
        self.chips = [(self.chip_all, "all"), (self.chip_img, "image"),
                      (self.chip_gif, "gif"), (self.chip_vid, "video")]
        for chip, _ in self.chips:
            chips.addWidget(chip)
        self.chip_all.setChecked(True)
        chips.addStretch(1)
        self.lbl_selection = Label("0 ausgewählt", role="hint")
        chips.addWidget(self.lbl_selection)
        card.add_layout(chips)

        # Grössen-Filter: erscheint erst, wenn nach dem Scan die Auflösungen
        # bekannt sind. Vorher gäbe es nichts zum Auswählen.
        self.size_row = QWidget()
        sizes = hbox(self.size_row, spacing=SP_2)
        sizes.addWidget(Label("Auflösung", role="metaKey"))
        self.btn_sizes_image = Button("Bilder: alle", "filter", variant="ghost",
                                      on_click=lambda: self._show_size_menu("image"))
        self.btn_sizes_gif = Button("GIFs: alle", "filter", variant="ghost",
                                    on_click=lambda: self._show_size_menu("gif"))
        sizes.addWidget(self.btn_sizes_image)
        sizes.addWidget(self.btn_sizes_gif)
        sizes.addStretch(1)
        self.lbl_sizes = Label("", role="hint")
        sizes.addWidget(self.lbl_sizes)
        self.size_row.hide()
        card.add(self.size_row)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["", "Typ", "Dateiname", "Auflösung", "Dauer", "Grösse",
             "Format", "Quelle"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        self.table.itemChanged.connect(self._on_item_changed)
        # Leertaste hakt die markierten Zeilen an/ab; Shift+Klick auf ein
        # Häkchen setzt den ganzen Bereich seit dem letzten.
        self.table.installEventFilter(self)
        self._letzter_haken = None          # Kennung des zuletzt geklickten Häkchens

        header = self.table.horizontalHeader()
        for spalte in (0, 1, 3, 4, 5, 6, 7):
            header.setSectionResizeMode(spalte, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        # Sortiert wird von Hand: Qt würde die Auflösung als Text vergleichen,
        # und dann stünde 640×480 vor 1920×1080.
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(False)
        header.sectionClicked.connect(self._on_header_clicked)
        self.table.setColumnWidth(0, 36)
        self.table.setColumnWidth(1, 92)
        self.table.setColumnWidth(3, 104)
        self.table.setColumnWidth(4, 72)      # Dauer
        self.table.setColumnWidth(5, 86)      # Grösse
        self.table.setColumnWidth(6, 78)
        self.table.setColumnWidth(7, 104)
        # „Quelle" (Tag, JSON, Stream …) hilft bei der Fehlersuche, beim
        # Aussuchen nicht — und stand fast überall auf „JSON".
        self.table.setColumnHidden(7, True)

        self.table_empty = EmptyState(
            "search", "Noch nichts gescannt",
            "Adresse oben eingeben und „Scannen“ drücken. "
            "Bilder, GIFs und Videos landen dann hier.")

        self.results_stack = QWidget()
        stack_layout = vbox(self.results_stack, spacing=0)
        stack_layout.addWidget(self.table)
        self.kacheln = KachelAnsicht(lambda: self.url_input.text().strip())
        self.kacheln.itemChanged.connect(self._kachel_haken)
        self.kacheln.angeklickt.connect(self._kachel_markiert)
        self.kacheln.itemDoubleClicked.connect(self._kachel_oeffnen)
        self.kacheln.customContextMenuRequested.connect(
            lambda pos: self._show_context_menu(pos, self.kacheln))
        self.kacheln.installEventFilter(self)
        self._kacheln_veraltet = True
        stack_layout.addWidget(self.kacheln)
        stack_layout.addWidget(self.table_empty)
        self.table.hide()
        self.kacheln.hide()
        card.add(self.results_stack, 1)

        return card

    def _build_inspector(self):
        card = Card("Vorschau", padding=SP_4, spacing=SP_3)

        self.btn_open_media = IconButton("external", "Im eingebauten Browser öffnen",
                                         on_click=self._open_in_browser)
        card.add_action(self.btn_open_media)

        zoom_row = hbox(spacing=SP_2)
        self.btn_zoom_out = IconButton("zoom-out", "Verkleinern", on_click=lambda: self.image_view.zoom_by(1 / 1.25))
        self.btn_zoom_in = IconButton("zoom-in", "Vergrößern", on_click=lambda: self.image_view.zoom_by(1.25))
        self.btn_fit = Button("Einpassen", variant="ghost", on_click=lambda: self.image_view.fit_to_view())
        self.btn_actual = Button("100 %", variant="ghost", on_click=lambda: self.image_view.zoom_actual())
        self.zoom_buttons = (self.btn_zoom_out, self.btn_zoom_in, self.btn_fit, self.btn_actual)
        for w in self.zoom_buttons:
            zoom_row.addWidget(w)
        zoom_row.addStretch(1)
        self.lbl_zoom = Label("—", role="hint")
        zoom_row.addWidget(self.lbl_zoom)
        card.add_layout(zoom_row)

        # Bilder malt ImageView selbst, Videos übernimmt Qt Multimedia — dem
        # eingebauten Chromium fehlt der H.264-Codec, ein <video> bliebe schwarz.
        self.image_view = ImageView()
        self.image_view.scale_changed.connect(self._on_scale_changed)
        self.video_view = VideoView()
        self.video_task, self.poster_task = self._bind_player(self.video_view)
        # Kopie im Hintergrund, während die Vorschau streamt — siehe
        # `VideoVorhalteTask`. Dazu die Stelle, an der jedes Video verlassen
        # wurde: wer zurückschaltet, will weitersehen, nicht von vorn.
        self.vorhalte_task = VideoVorhalteTask(self)
        self.vorhalte_task.log.connect(self.ctx.log)
        self._stellen = {}              # treffer-adresse -> millisekunden
        # Streamen gescheitert: war die Adresse eine gemerkte, ist sie wohl
        # abgelaufen. Beim nächsten Mal wieder yt-dlp fragen.
        self.video_view.poster_requested.connect(self._gemerkte_verwerfen)

        self.preview_stack = QStackedWidget()
        self.preview_stack.addWidget(self.image_view)     # 0
        self.preview_stack.addWidget(self.video_view)     # 1
        card.add(self.preview_stack, 1)

        meta = vbox(spacing=SP_2)
        self.lbl_media_name = Label("Keine Datei ausgewählt", role="leadName", wrap=True)
        meta.addWidget(self.lbl_media_name)

        badges = hbox(spacing=SP_2)
        self.badge_type = Badge("—", "accent")
        self.badge_size = Badge("—", "neutral")
        # Sichtbar machen, dass hier ein Helfer im Spiel ist: hinter diesen
        # Treffern steht keine Datei, sondern eine Seite oder ein Verzeichnis
        # von Bruchstücken. Ohne den Hinweis wirkt es wie Zauberei, wenn etwas
        # abspielt — und wie ein Fehler, wenn nicht.
        self.badge_helfer = Badge("YT-DLP", "accent")
        self.badge_filter = Badge("", "warning")
        for b in (self.badge_type, self.badge_size, self.badge_helfer,
                  self.badge_filter):
            b.hide()   # erst zeigen, wenn wirklich etwas ausgewählt ist
        badges.addWidget(self.badge_type)
        badges.addWidget(self.badge_size)
        badges.addWidget(self.badge_helfer)
        badges.addWidget(self.badge_filter)
        badges.addStretch(1)
        meta.addLayout(badges)

        self.url_display = QLineEdit()
        self.url_display.setReadOnly(True)
        self.url_display.setPlaceholderText("URL erscheint hier")
        meta.addWidget(self.url_display)

        actions = hbox(spacing=SP_2)
        self.btn_copy_url = Button("URL kopieren", "copy", on_click=self._copy_url)
        self.btn_view_source = Button("Im Browser ansehen", "globe", on_click=self._open_in_browser)
        # Eigener Knopf für die nackte Adresse: bei Videos zeigt der Knopf
        # daneben den Player, und manche Fundstellen (etwa aus JSON) sind gar
        # keine abspielbare Datei, sondern eine Seite.
        self.btn_open_url = IconButton("external", "Adresse im Browser öffnen",
                                       on_click=self._open_url_in_browser)
        actions.addWidget(self.btn_copy_url)
        actions.addWidget(self.btn_view_source)
        actions.addWidget(self.btn_open_url)
        actions.addStretch(1)
        meta.addLayout(actions)

        card.add_layout(meta)
        return card

    # ------------------------------------------------------------------
    # Scan
    # ------------------------------------------------------------------

    def start_scan(self):
        if self.scan_task.is_running():
            self.scan_task.stop()
            # Ein „Weiter" neben „Wird abgebrochen" wäre ein Widerspruch.
            self._pause_ende()
            # Sofort sichtbar machen, dass der Klick angekommen ist — bis der
            # Browser tatsächlich stillsteht, vergehen ein paar Augenblicke.
            self.btn_scan.setText("Wird abgebrochen …")
            self.btn_scan.setEnabled(False)
            self.ctx.set_status("Scan wird abgebrochen …")
            self.ctx.toast("Scan wird abgebrochen …", "warning")
            return

        url = self.url_input.text().strip()
        if not url:
            self.ctx.toast("Bitte zuerst eine Adresse eingeben.", "warning")
            self.url_input.setFocus()
            return
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
            self.url_input.setText(url)

        self.items.clear()
        self.checked_ids.clear()
        self._typ_zaehler = {"image": 0, "gif": 0, "video": 0}
        self._scan_puffer = []
        self._scan_takt.stop()
        self._items_geaendert()
        self.dimension_task.cancel()
        self._untauglich = 0
        self._umgetypt_gesamt = 0
        # Muster des vorigen Laufs gelten für diesen nicht mehr — genau das
        # steht auf dem Menüeintrag, und nur dann stimmt es auch.
        if self._sitzungs_muster:
            self.ctx.log(f"{len(self._sitzungs_muster)} Muster des letzten Scans "
                         "gelten nicht mehr", "info")
            self._sitzungs_muster = []
        # Werkbank für diesen Scan eröffnen: ab jetzt nimmt sie Treffer
        # entgegen, sobald eine Seite fertig ist, statt bis zum Ende zu warten.
        self.dimension_task.beginnen(referer=url or None)
        self._verlauf_url = url
        self._live_aktiv = False
        self._reset_size_filter()
        self.size_row.hide()
        self._populate_table()
        self._update_counts()
        self._preload_from_cache(url)

        self.btn_scan.setText("Abbrechen")
        self.btn_scan.set_variant("danger")
        self.btn_scan.set_icon_name("stop")
        self.ctx.set_busy(True)
        self.ctx.set_status(f"Scanne {url} …")
        self.ctx.log(f"Scan gestartet: {url}", "accent")

        # Eine eigene Kopie für den Scan, nicht die Einstellungen selbst: in
        # sie werden später die Muster nachgetragen, die während des Laufs
        # dazukommen — siehe `_scan_muster_nachziehen`.
        self._scan_settings = dict(self._wirksame_settings())
        self.scan_task.start(url, self.path_input.text().strip(),
                             self.chk_selenium.isChecked(), self._scan_settings,
                             self.proxy_pool)

    def _scan_muster_nachziehen(self):
        """Neue Sperrmuster in den laufenden Scan durchreichen.

        Der Scan bekommt seine Einstellungen beim Start mit und liest daraus
        bei jeder gefundenen Adresse neu. Ohne diesen Nachtrag arbeitete er
        bis zum Schluss mit dem Stand von damals: man sperrt eine Domäne, die
        Liste wird sauber — und Sekunden später stehen die nächsten Treffer
        derselben Domäne wieder da, weil der Faden von der Sperre nichts weiss.

        Getauscht wird die ganze Liste, nicht angehängt: der vorbereitete
        Filter wird nach ihrem Inhalt gemerkt, ein neues Listenobjekt reicht
        also aus, und ein Austausch am Wörterbuch ist unteilbar — der Faden
        sieht entweder den alten oder den neuen Stand, nie einen halben.
        """
        if self._scan_settings is None:
            return
        self._scan_settings["blacklisted_patterns"] = list(
            self._wirksame_settings().get("blacklisted_patterns") or ())

    def _wirksame_settings(self):
        """Einstellungen samt der Muster, die gerade zusätzlich gelten.

        Eine Stelle für alle drei Reichweiten — der Scan, das Nachfiltern der
        Liste und das Ausmisten des Zwischenspeichers müssen dasselbe Urteil
        fällen, sonst verschwindet etwas an der einen Stelle und bleibt an der
        anderen stehen.
        """
        return wirksame_settings(self.ctx.settings,
                                 seiten_url=self.url_input.text().strip(),
                                 sitzung=self._sitzungs_muster)

    def _on_scan_found(self, neue):
        """Treffer einer fertigen Seite annehmen — gezeichnet wird im Takt.

        Hier wird bewusst nichts angefasst, was Zeit kostet: der Scan meldet
        nach jeder fertigen Seite, und bei einem Crawl über hunderte Seiten
        kämen dutzende Meldungen je Sekunde. Gesammelt wird sofort, gezeichnet
        viermal je Sekunde — siehe `_scan_takt`.
        """
        if not self.btn_live.isChecked() or not neue:
            return
        self._scan_puffer.extend(neue)
        if not self._scan_takt.isActive():
            self._scan_takt.start()

    def _scan_puffer_leeren(self):
        """Das Gesammelte in einem Zug einarbeiten."""
        neue, self._scan_puffer = self._scan_puffer, []
        if not neue:
            # Nichts mehr im Puffer: der Takt darf ruhen, bis wieder etwas kommt.
            self._scan_takt.stop()
            return

        # Noch einmal durch die Sperrprüfung, obwohl der Scan das schon getan
        # hat: zwischen seinem Fund und diesem Zeichnen liegt der Weg über den
        # Puffer, und wer in genau diesem Moment sperrt, sähe die Treffer sonst
        # trotzdem noch auflaufen. Der Nachtrag an den Scan (siehe
        # `_scan_muster_nachziehen`) greift erst ab der nächsten Adresse.
        erlaubt = blacklist_pruefer(self._wirksame_settings())
        neue = [x for x in neue if erlaubt(x["url"])]
        if not neue:
            return

        # Der erste Schwung ersetzt eine eventuell vorgeladene Liste aus dem
        # Zwischenspeicher — sonst stünde alles doppelt da.
        if not self._live_aktiv:
            self._live_aktiv = True
            if self.items:
                self.items = []
                self.checked_ids.clear()
                self._typ_zaehler = {"image": 0, "gif": 0, "video": 0}
                self._items_geaendert()
                self._populate_table()

        frisch = [x for x in neue if self._item_zu_url(x["url"]) is None]
        if not frisch:
            return

        if self.chk_cache.isChecked():
            for item in frisch:
                self.ctx.media_cache.masse_anwenden(item)

        self.items.extend(frisch)
        self._items_ergaenzt(frisch)
        # Nichts vorab anhaken: ausgewählt wird von Hand.
        self._typ_mitzaehlen(frisch)
        self._invalidate_sizes()
        sichtbar_neu = self._append_rows(frisch)
        # Sofort messen lassen, statt bis zum Ende des Crawls zu warten: nur so
        # steht ein animiertes WebP schon unter den GIFs, während hinten noch
        # gecrawlt wird.
        self._masse_nachfordern(frisch, waehrend_scan=True)
        # Angehängte Zeilen können nur dazukommen, nie verschwinden — der
        # Zählerstand genügt also, ein erneuter Durchlauf über alle Treffer
        # wäre verschenkt.
        self._sichtbar += sichtbar_neu
        self._set_empty_state(self._sichtbar)
        self._update_counts()
        # Während einer Pause gehört die Statuszeile ihr — die letzten Funde
        # der noch laufenden Seiten dürfen sie nicht überschreiben.
        if self._pause_info is None:
            self.ctx.set_status(f"Scan läuft … {len(self.items)} Medien")

    # -- Rate-Limit (429) --------------------------------------------------

    def _on_429_toggled(self, an):
        self.ctx.settings["ignore_429"] = bool(an)
        save_settings(self.ctx.settings)
        # Der laufende Scan liest den Schalter bei jedem 429 neu aus seiner
        # Kopie der Einstellungen — dort muss er also auch hinein.
        if self._scan_settings is not None:
            self._scan_settings["ignore_429"] = bool(an)
        text = ("429 ignorieren: an — Seiten mit Rate-Limit werden übergangen"
                if an else "429 ignorieren: aus — bei Rate-Limit hält der Scan an")
        if an and self._pause_info is not None:
            text += ". Der pausierte Scan wartet trotzdem auf „Weiter scannen“"
        self.ctx.log(text, "info")

    def _on_scan_pausiert(self, info):
        """Der Server bremst: erst „hält an", dann „wartet auf Weiter".

        Zwei Meldungen, weil zwischen beiden die Seiten fertig werden, die
        schon unterwegs waren — mit JS-Rendering sind das bis zu einer
        Seitenzeit. So lange ist „Weiter" gesperrt: es gäbe noch nichts,
        das weitergehen könnte.
        """
        # Eine Meldung, die erst nach dem Klick auf „Abbrechen" ankommt, holte
        # sonst die Leiste samt „Weiter" zurück.
        if not self.scan_task.is_running() or self.scan_task.wird_abgebrochen():
            return
        self._pause_info = info
        if self._pause_seit is None:
            self._pause_seit = time.monotonic()
        wirt = urlparse(info.get("url") or "").netloc
        bei = f" bei {wirt}" if wirt else ""
        wartet = bool(info.get("wartet"))

        if wartet:
            self.lbl_pause_titel.setText(f"Scan pausiert — Rate-Limit (HTTP 429){bei}")
            self.ctx.set_busy(False)
            self.ctx.set_status(f"Pausiert — Rate-Limit (HTTP 429) · "
                                f"{info.get('gefunden', len(self.items))} Medien bisher")
            self.ctx.toast("Scan pausiert: der Server meldet 429 (zu viele Anfragen)",
                           "warning")
        else:
            self.lbl_pause_titel.setText(f"Rate-Limit (HTTP 429){bei} — Scan hält an …")
            self.ctx.set_status("Rate-Limit (HTTP 429) — laufende Seiten werden "
                                "noch fertig …")
        self.btn_weiter.setEnabled(wartet)
        self._pause_text_setzen()
        self.pause_leiste.show()
        if not self._pause_uhr.isActive():
            self._pause_uhr.start()

    def _pause_text_setzen(self):
        info = self._pause_info
        if info is None:
            return
        vergangen = int(time.monotonic() - (self._pause_seit or time.monotonic()))
        if info.get("wartet"):
            teile = [f"{info.get('gefunden', 0)} Medien bis hierher, "
                     f"{info.get('offen', 0)} Seiten auf Ebene {info.get('ebene', '?')} "
                     "stehen noch aus. „Weiter scannen“ setzt genau dort an, "
                     "nicht von vorn."]
        else:
            teile = ["Es werden keine neuen Seiten mehr angefangen; die "
                     "laufenden werden noch fertig geladen."]
        warten = info.get("warten")
        if warten:
            rest = warten - vergangen
            teile.append(f"Der Server bittet um {warten} s Pause"
                         + (f" — noch {rest} s." if rest > 0 else " — die sind um."))
        teile.append(f"Angehalten seit {vergangen // 60}:{vergangen % 60:02d}.")
        self.lbl_pause_text.setText(" ".join(teile))

    def _scan_fortsetzen(self):
        self._pause_ende()
        if not self.scan_task.is_running():
            return
        self.ctx.set_busy(True)
        self.ctx.set_status(f"Scan läuft weiter … {len(self.items)} Medien")
        self.scan_task.fortsetzen()

    def _pause_ende(self):
        self._pause_uhr.stop()
        self._pause_info = None
        self._pause_seit = None
        self.pause_leiste.hide()

    # -- Zwischenspeicher („Smart Cache") ----------------------------------

    def _on_cache_toggled(self, an):
        self.ctx.settings["smart_cache"] = bool(an)
        save_settings(self.ctx.settings)
        self.ctx.log("Smart Cache " + ("eingeschaltet" if an else
                                       "ausgeschaltet (wird weiter gefüllt)"), "info")

    def _clear_cache(self):
        """Mülleimer neben dem Schalter — mit der Wahl, wie weit geräumt wird.

        „Alles" ist selten das, was man will: meist geht es um die eine Seite,
        die sich seit dem letzten Scan geändert hat. Den ganzen Speicher dafür
        wegzuwerfen kostet bei der nächsten Suche hunderte Abrufe.
        """
        cache = self.ctx.media_cache
        zahlen = cache.kennzahlen()
        if not (zahlen["seiten"] or zahlen["masse"]):
            self.ctx.toast("Der Zwischenspeicher ist schon leer.", "info")
            return

        menu = self._cache_menu()
        menu.exec(self.btn_cache_clear.mapToGlobal(
            self.btn_cache_clear.rect().bottomLeft()))

    def _cache_menu(self):
        """Baut das Menü — getrennt vom Anzeigen, damit es prüfbar bleibt."""
        cache = self.ctx.media_cache
        zahlen = cache.kennzahlen()
        aktuell = self.url_input.text().strip()
        menu = QMenu(self)
        farbe = (self._colors or {}).get("text", "#e7edf6")

        if aktuell and cache.kennt_seite(aktuell):
            kurz = aktuell if len(aktuell) <= 48 else aktuell[:45] + "…"
            menu.addAction(icons.icon("clock", farbe, 15),
                           f"Nur diese Seite  ({kurz})",
                           lambda: self._clear_cache_seite(aktuell))
        else:
            hinweis = menu.addAction("Zu dieser Adresse ist nichts gemerkt")
            hinweis.setEnabled(False)

        menu.addSeparator()
        menu.addAction(icons.icon("trash", farbe, 15),
                       f"Alles leeren  ({zahlen['seiten']} Seiten, "
                       f"{zahlen['masse']} Auflösungen)",
                       self._clear_cache_alles)
        return menu

    def _clear_cache_seite(self, url):
        """Nur den gemerkten Scan einer Seite verwerfen."""
        verworfen = self.ctx.media_cache.seite_vergessen(url)
        self.ctx.media_cache.speichern()
        if verworfen:
            self.ctx.toast(f"{verworfen} gemerkte Treffer dieser Seite verworfen",
                           "success")
            self.ctx.log(f"Zwischenspeicher für {url}: {verworfen} Treffer "
                         "verworfen — die Auflösungen bleiben", "info")
        else:
            self.ctx.toast("Zu dieser Adresse war nichts gemerkt", "info")

    def _clear_cache_alles(self):
        cache = self.ctx.media_cache
        zahlen = cache.kennzahlen()
        if self.ctx.settings.get("cache_clear_confirm", True):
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
                self.ctx.settings["cache_clear_confirm"] = False
                save_settings(self.ctx.settings)

        cache.leeren()
        self.ctx.toast("Zwischenspeicher geleert", "success")
        self.ctx.log(f"Zwischenspeicher geleert: {zahlen['seiten']} Seiten, "
                     f"{zahlen['masse']} Auflösungen", "info")

    def _preload_from_cache(self, url):
        """Gemerkte Treffer sofort zeigen, während der Scan noch läuft."""
        if not self.chk_cache.isChecked():
            return
        # Gemerkte Treffer durch die heutigen Filter schicken: gesperrt wird
        # sonst nur beim Scan, und ein alter Stand käme an der Sperre vorbei.
        items, zeit = self.ctx.media_cache.seite_lesen(
            url, blacklist_pruefer(self._wirksame_settings()))
        # Der Zwischenspeicher merkt sich alles, was einmal gefunden wurde —
        # auch aus einem Lauf, bei dem noch alle Medienarten gesucht waren oder
        # WebP noch unter den Bildern lief. Beides hier nachziehen, sonst zeigte
        # der gemerkte Stand etwas anderes als der Scan gleich danach.
        if webp_als_gif(self.ctx.settings):
            for x in items:
                if (x.get("ext") or "").lower() == ".webp" and x.get("type") == "image":
                    x["type"] = "gif"
        gesucht = gesuchte_arten(self.ctx.settings)
        items = [x for x in items if x.get("type") in gesucht]
        # Ebenso die Grössenreihen: gemerkt wurde vielleicht ein Stand von
        # vorher, als noch jede Fassung einzeln in der Liste stand.
        if self.ctx.settings.get("prefer_best_variant", True):
            items, _weg = beste_varianten(items)
        if not items:
            return

        self.items = items
        # Nichts vorab anhaken — auch nicht aus dem Zwischenspeicher.
        self.checked_ids = set()
        self._typ_zaehler_neu()
        self._items_geaendert()
        self._invalidate_sizes()
        self._namensmasse_ergaenzen()
        self._populate_table()
        self._update_counts()
        self._sync_size_buttons()

        alter = _alter_text(zeit)
        self.lbl_sizes.setText(f"aus dem Zwischenspeicher ({alter})")
        self.ctx.log(f"{len(items)} Treffer aus dem Zwischenspeicher ({alter}) — "
                     "der Scan ersetzt sie gleich", "info")
        self.ctx.toast(f"{len(items)} Treffer aus dem Zwischenspeicher", "info")

    # -- URL-Verlauf ------------------------------------------------------

    def _verlauf_vorschlaege_auffrischen(self):
        from PySide6.QtCore import QStringListModel
        self._verlauf_vorschlag.setModel(
            QStringListModel(self.verlauf.adressen(), self._verlauf_vorschlag))

    def _verlauf_zeigen(self):
        menu = self._verlauf_menu()
        menu.exec(self.btn_verlauf.mapToGlobal(self.btn_verlauf.rect().bottomLeft()))

    def _verlauf_menu(self):
        """Die letzten Adressen — ein Klick übernimmt sie ins Feld.

        Gescannt wird erst auf „Scannen": wer nur nachsehen will, was er dort
        schon geholt hat, soll keinen Scan auslösen. Ist die Seite im Smart
        Cache, stehen die alten Treffer beim Scannen ohnehin sofort da.
        """
        from .search_history import zeitform
        menu = QMenu(self)
        farbe = (self._colors or {}).get("text", "#e7edf6")
        eintraege = self.verlauf.liste(25)
        if not eintraege:
            leer = menu.addAction("Noch keine Adresse gescannt")
            leer.setEnabled(False)
            return menu
        for e in eintraege:
            url = e["url"]
            teile = urlparse(url)
            kurz = (teile.netloc + teile.path).removeprefix("www.")
            if len(kurz) > 60:
                kurz = kurz[:57] + "…"
            zahlen = f"{e.get('gefunden', 0)} gefunden"
            if e.get("geladen"):
                zahlen += f" · {e['geladen']} geladen"
            if e.get("scans", 0) > 1:
                zahlen += f" · {e['scans']}× gescannt"
            aktion = menu.addAction(f"{kurz}    —  {zeitform(e.get('zuletzt'))} · {zahlen}")
            aktion.setToolTip(url)
            aktion.triggered.connect(lambda _=False, u=url: self._verlauf_uebernehmen(u))
        menu.setToolTipsVisible(True)
        menu.addSeparator()
        aktuell = self.url_input.text().strip()
        if aktuell and any(e["url"] == aktuell for e in self.verlauf.liste()):
            menu.addAction(icons.icon("trash", farbe, 15), "Diese Adresse aus dem Verlauf entfernen",
                           lambda: self._verlauf_entfernen(aktuell))
        menu.addAction(icons.icon("trash", farbe, 15), "Verlauf leeren", self._verlauf_leeren)
        return menu

    def _verlauf_uebernehmen(self, url):
        self.url_input.setText(url)
        self.url_input.setFocus()
        if self.ctx.media_cache.kennt_seite(url):
            self.ctx.toast("Adresse übernommen — „Scannen\" zeigt die gemerkten "
                           "Treffer sofort", "info")

    def _verlauf_entfernen(self, url):
        self.verlauf.vergessen(url)
        self._verlauf_vorschlaege_auffrischen()

    def _verlauf_leeren(self):
        self.verlauf.leeren()
        self._verlauf_vorschlaege_auffrischen()
        self.ctx.toast("Verlauf geleert", "info")

    def _cache_scan(self, url, items):
        """Nach dem Scan schreiben — auch bei ausgeschaltetem Smart Cache."""
        if not items:
            return
        self.ctx.media_cache.seite_schreiben(url, items)

    def _on_scan_finished(self, items):
        # Der Takt der Live-Anzeige hat ausgedient: gleich steht die
        # vollständige Liste da, und was noch im Puffer liegt, ist darin
        # ohnehin enthalten.
        self._scan_takt.stop()
        self._scan_puffer = []
        self._pause_ende()

        # Ein Scan, der nichts zurückgibt, darf nicht wegräumen, was während des
        # Laufs schon live zu sehen war. Passiert beim Abbrechen: kam der
        # Browser nicht mehr dazu, seine Seite abzuliefern, wäre die gefüllte
        # Liste sonst am Ende leer.
        if not items and self._live_aktiv and self.items:
            items = self.items
            self.ctx.log(f"Abgebrochen — die {len(items)} bereits gezeigten "
                         "Treffer bleiben stehen", "info")

        # Die Schlussliste trägt alles, was der Scan über den ganzen Lauf
        # gesammelt hat — auch das, was zu Beginn noch erlaubt war und erst
        # später gesperrt wurde. Ungeprüft übernommen holte sie genau das
        # zurück, was `_refilter` beim Sperren gerade aus der Liste geworfen
        # hat: man sperrt, es verschwindet, und am Ende des Scans steht es
        # wieder da. Dieselbe Prüfung wie überall sonst, ein letztes Mal.
        erlaubt = blacklist_pruefer(self._wirksame_settings())
        vorher = len(items)
        items = [x for x in items if erlaubt(x["url"])]
        nachtraeglich = vorher - len(items)
        if nachtraeglich:
            self.ctx.log(f"{nachtraeglich} Treffer fielen unter Muster, die "
                         "während des Scans dazukamen", "info")
        # Der Scan ist vorbei — der nächste bekommt seine eigene Kopie.
        self._scan_settings = None

        # Was die Messung schon als Webseite entlarvt hat, bleibt entlarvt.
        # Gemessen wird ab dem ersten Live-Fund, und das Kennzeichen hängt an
        # den Einträgen der Live-Anzeige. Die Schlussliste kommt dagegen über
        # ein Qt-Signal aus einem anderen Thread — als Kopien. Ohne Übertrag
        # ging ein frühes Urteil verloren, und weil jede Adresse je Scan nur
        # einmal gemessen wird, blieb genau dieser Treffer stehen, während
        # alle später geprüften verschwanden.
        entlarvt = {x["url"]: x["untauglich"] for x in self.items if x.get("untauglich")}
        for item in items:
            if item["url"] in entlarvt:
                item["untauglich"] = entlarvt[item["url"]]

        # Nach dem Scan ist nichts angehakt. Was während des Laufs schon von
        # Hand angehakt wurde, bleibt es — gemerkt an der Adresse, weil die
        # Kennungen aus dem Zwischenspeicher andere sind als die des Scans.
        angehakt = {x["url"] for x in self.items if x["id"] in self.checked_ids}
        self.items = items
        self.checked_ids = {item["id"] for item in items if item["url"] in angehakt}
        self._items_geaendert()
        self.sort_mode = None
        self._kopf_beschriften()
        self._reset_size_filter()
        self._cache_scan(self.url_input.text().strip(), items)
        if self._verlauf_url:
            self.verlauf.scan_gemacht(self._verlauf_url, len(items))
            self._verlauf_vorschlaege_auffrischen()
        # Bekannte Auflösungen sofort eintragen: nur was neu ist, muss geholt
        # werden. Das ist bei ein paar tausend Treffern der eigentliche Gewinn.
        vorbelegt = 0
        if self.chk_cache.isChecked():
            for item in items:
                vorbelegt += self.ctx.media_cache.masse_anwenden(item)
        # Vor dem Aufbau der Tabelle: für Streaming-Bruchstücke bleibt der
        # Dateiname ohnehin die einzige Quelle, und so steht die Spalte nicht
        # bis zum Ende der Messung auf „—". Danach läuft es noch einmal, dann
        # mit der aus den Messungen gelernten Achse.
        self._namensmasse_ergaenzen()
        # Erst hier zählen: `masse_anwenden` macht aus einem animierten Bild
        # noch ein GIF, und die Chips sollen den Stand danach zeigen.
        self._typ_zaehler_neu()
        self._populate_table()
        self._update_counts()
        if vorbelegt:
            self.ctx.log(f"{vorbelegt} Auflösungen kamen aus dem Zwischenspeicher", "info")
        self._start_dimension_scan()

        self.btn_scan.setText("Scannen")
        self.btn_scan.set_variant("primary")
        self.btn_scan.set_icon_name("search")
        self.btn_scan.setEnabled(True)
        self.ctx.set_busy(False)
        self.ctx.set_status(f"{len(items)} Medien gefunden")
        if items:
            self.ctx.toast(f"{len(items)} Medien gefunden", "success")
        else:
            self.ctx.toast(self._leermeldung(), "warning")
        self.ctx.update_action_button()

    def _leermeldung(self):
        """Warum nichts gefunden wurde — soweit es von hier aus zu sagen ist.

        „Evtl. hilft JavaScript-Rendering" ist ein guter Rat, aber nur solange
        es aus ist. Wer es gerade benutzt hat, liest darin bloss, dass ihn
        niemand zugehört hat.
        """
        gesucht = gesuchte_arten(self.ctx.settings)
        if gesucht != {"image", "gif", "video"}:
            namen = ", ".join(ARTEN_NAMEN[a] for a in ("image", "gif", "video")
                              if a in gesucht)
            eng = f" Gesucht wurde nur nach: {namen}."
        else:
            eng = ""

        if not self.chk_selenium.isChecked():
            return "Keine Medien gefunden — evtl. hilft JavaScript-Rendering." + eng
        return ("Keine Medien gefunden, auch mit JavaScript-Rendering nicht. "
                "Das Protokoll zeigt, was der Server geantwortet hat." + eng)

    # ------------------------------------------------------------------
    # Download
    # ------------------------------------------------------------------

    def start_download(self):
        if self.download_task.is_running():
            self.download_task.stop()
            return

        selected = [x for x in self.items if x["id"] in self.checked_ids]
        if not selected:
            self.ctx.toast("Keine Dateien angehakt.", "warning")
            return

        if not self._tempo_abfragen(len(selected)):
            return

        self.ctx.set_busy(True, determinate=True)
        self.ctx.set_status(f"Lade {len(selected)} Dateien …")
        self.ctx.log(f"Download gestartet: {len(selected)} Dateien", "accent")
        fenster = self._download_fenster_oeffnen(selected)

        def los():
            self.download_task.start(selected, self.path_input.text().strip(),
                                     self.ctx.settings, self.proxy_pool,
                                     self._dublette_index())
            self.ctx.update_action_button()
            fenster.lauf_fortsetzen()

        self._helfer_bereit(selected, los)

    # ------------------------------------------------------------------
    # Fehlende Helfer nachrüsten
    # ------------------------------------------------------------------

    def _helfer_bereit(self, items, weiter):
        """Sind die nötigen Helfer da? Sonst fragen, holen und dann weitermachen.

        `weiter` wird gerufen, sobald es losgehen kann — sofort, wenn nichts
        fehlt, und nach dem Nachrüsten, wenn etwas geholt wurde.

        Gefragt wird nur, wenn die Auswahl es überhaupt verlangt: wer Bilder
        lädt, soll nie von ffmpeg hören. Und wer einmal „nicht mehr nachfragen"
        gewählt hat, wird nicht wieder gefragt — der Download läuft dann
        einfach ohne, und was daran scheitert, steht im Protokoll.
        """
        if not any(x.get("stream") for x in items):
            weiter()
            return

        fehlt = helfer.fehlende(["yt-dlp", "ffmpeg"])
        if not fehlt:
            weiter()
            return
        if self.ctx.settings.get("helfer_nicht_fragen"):
            self.ctx.log("Streams in der Auswahl, aber "
                         f"{', '.join(fehlt)} fehlt — die Nachfrage ist "
                         "abgeschaltet (Einstellungen → Helfer)", "warning")
            weiter()
            return

        namen = " und ".join(helfer.QUELLEN[s]["name"] for s in fehlt)
        mb = sum(helfer.QUELLEN[s]["etwa_mb"] for s in fehlt)
        anzahl = sum(1 for x in items if x.get("stream"))
        ja, nie_mehr = frage_mit_merken(
            self, "Helfer fehlt",
            f"{anzahl} Stream(s) in der Auswahl — dafür wird {namen} gebraucht.",
            detail=f"Rund {mb} MB werden geladen und im Datenordner abgelegt. "
                   "Ohne sie werden die Streams übersprungen, alles andere "
                   "lädt normal.\n\nSpäter jederzeit unter Einstellungen → Helfer.",
            ja_text="Jetzt holen", nein_text="Ohne fortfahren")

        if nie_mehr:
            self.ctx.settings["helfer_nicht_fragen"] = True
            save_settings(self.ctx.settings)
        if not ja:
            weiter()
            return

        self._nach_helfer = weiter
        self.ctx.set_busy(True)
        self.ctx.set_status(f"{namen} wird geholt …")
        self.ctx.log(f"{namen} wird nachgerüstet ({mb} MB) …", "info")

        def arbeit():
            meldungen = []
            for schluessel in fehlt:
                ok, meldung = helfer.holen(schluessel)
                meldungen.append(f"{schluessel}: {meldung}")
                if not ok:
                    break
            self.helfer_geholt.emit(" · ".join(meldungen))

        threading.Thread(target=arbeit, name="helfer-nachruesten",
                         daemon=True).start()

    def _on_helfer_geholt(self, meldung):
        self.ctx.set_busy(False)
        self.ctx.set_status("")
        offen = helfer.fehlende(["yt-dlp", "ffmpeg"])
        if offen:
            self.ctx.log(f"Helfer unvollständig — {meldung}", "warning")
            self.ctx.toast("Nachrüsten fehlgeschlagen — Streams werden "
                           "übersprungen", "warning")
        else:
            self.ctx.log(f"Helfer bereit — {meldung}", "success")
        weiter, self._nach_helfer = self._nach_helfer, None
        if weiter is not None:
            weiter()

    # ------------------------------------------------------------------
    # Ausgeben — für yt-dlp, JDownloader und andere Werkzeuge
    # ------------------------------------------------------------------

    def _export_menue(self):
        """Die Trefferliste hinausreichen, statt sie hier zu laden.

        Wer die Adressen an ein eigenes Werkzeug geben will, kam bisher nur
        über das Kontextmenü an sie heran — einzeln. Ausgegeben wird, was
        gerade sichtbar ist: der Filter oben ist die Auswahl, die man ohnehin
        schon getroffen hat.
        """
        sichtbar = self._visible_items()
        if not sichtbar:
            self.ctx.toast("Nichts zum Ausgeben — die Liste ist leer.", "warning")
            return
        farbe = (self._colors or {}).get("text", "#e7edf6")
        menu = QMenu(self)
        menu.addAction(icons.icon("file-text", farbe, 15),
                       f"Adressliste (.txt) — {len(sichtbar)} Zeilen",
                       lambda: self._export_schreiben(sichtbar, "txt"))
        menu.addAction(icons.icon("list", farbe, 15),
                       f"Playlist (.m3u) — {len(sichtbar)} Einträge",
                       lambda: self._export_schreiben(sichtbar, "m3u"))
        menu.addAction(icons.icon("code", farbe, 15),
                       f"Tabelle (.csv) — mit Auflösung und Grösse",
                       lambda: self._export_schreiben(sichtbar, "csv"))
        menu.exec(self.btn_export.mapToGlobal(self.btn_export.rect().bottomLeft()))

    def _export_schreiben(self, items, form):
        ordner = Path(self.path_input.text().strip() or ".")
        try:
            ordner.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.ctx.toast(f"Zielordner nicht beschreibbar: {e}", "error")
            return
        stempel = time.strftime("%Y%m%d-%H%M%S")
        ziel = ordner / f"treffer-{stempel}.{form}"

        try:
            if form == "txt":
                # Eine Adresse je Zeile — genau das, was `yt-dlp -a` erwartet.
                text = "\n".join(x["url"] for x in items) + "\n"
            elif form == "m3u":
                zeilen = ["#EXTM3U"]
                for x in items:
                    dauer = int(x.get("duration") or -1)
                    zeilen.append(f"#EXTINF:{dauer},{x['filename']}")
                    zeilen.append(x["url"])
                text = "\n".join(zeilen) + "\n"
            else:
                # Semikolon statt Komma: Excel im deutschsprachigen Raum
                # zerlegt sonst nichts. Maskiert wird über das csv-Modul und
                # nicht von Hand — ein Semikolon kommt in Dateinamen und
                # Adressen durchaus vor, und es einfach zu ersetzen machte aus
                # einer gültigen Adresse eine kaputte. Die Spalten blieben
                # dabei zwar heil, der Inhalt aber nicht.
                puffer = io.StringIO()
                schreiber = csv.writer(puffer, delimiter=";",
                                       quoting=csv.QUOTE_MINIMAL,
                                       lineterminator="\n")
                schreiber.writerow(["typ", "dateiname", "breite", "hoehe",
                                    "bytes", "quelle", "seite", "url"])
                for x in items:
                    schreiber.writerow([
                        x.get("type", ""), x.get("filename", ""),
                        x.get("width") or "", x.get("height") or "",
                        x.get("bytes") or "", x.get("source", ""),
                        x.get("page", ""), x["url"]])
                text = puffer.getvalue()
            # `newline=""` gehört zum csv-Modul: sonst entstünden unter Windows
            # doppelte Zeilenenden.
            with open(ziel, "w", encoding="utf-8", newline="") as f:
                f.write(text)
        except OSError as e:
            self.ctx.toast(f"Schreiben fehlgeschlagen: {e}", "error")
            return

        self.ctx.log(f"{len(items)} Treffer ausgegeben: {ziel}", "success")
        self.ctx.toast(f"{len(items)} Treffer in {ziel.name}", "success")

    def _abschnitt_setzen(self, items, sekunden):
        """Nur die ersten Sekunden holen — für lange Videos.

        Bewusst am Treffer vermerkt und nicht sofort geladen: so lässt sich
        mehreres kennzeichnen und dann in einem Zug herunterladen. Das Zeitmass
        versteht yt-dlp direkt; gebraucht wird dafür ffmpeg.
        """
        marke = f"*0-{int(sekunden)}"
        betroffen = 0
        for item in items:
            if item.get("type") != "video":
                continue
            item["abschnitt"] = marke
            # Auch eine gewöhnliche Videodatei lässt sich so beschneiden — dann
            # aber über yt-dlp statt per HTTP, sonst käme die ganze Datei.
            item["stream"] = True
            betroffen += 1
        if not betroffen:
            self.ctx.toast("Teilstücke gibt es nur bei Videos.", "warning")
            return
        self.ctx.log(f"{betroffen} Video(s) auf die ersten {sekunden} s "
                     "begrenzt — gilt beim nächsten Herunterladen", "info")
        self.ctx.toast(f"{betroffen} auf {sekunden} s begrenzt", "success")

    def _dublette_index(self):
        """Der Prüfsummen-Index — oder `None`, wenn die Prüfung aus ist.

        Die Einstellung wird genau hier ausgewertet und nirgends sonst: der
        Scraper bekommt entweder einen Index oder keinen, und muss von der
        Einstellung selbst nichts wissen.
        """
        if not self.ctx.settings.get("dedup_downloads", True):
            return None
        return self.ctx.dubletten

    def _tempo_abfragen(self, anzahl):
        """Rückfrage vor dem Download. False heisst: abgebrochen.

        Die Wahl wird gemerkt — wer immer mit voller Geschwindigkeit lädt,
        soll den Dialog nicht jedes Mal wegklicken müssen, und wer gedrosselt
        hat, will das beim nächsten Mal nicht neu einstellen.
        """
        if not self.ctx.settings.get("download_tempo_fragen", True):
            return True

        # Als Attribut, nicht als lokale Variable: das Fenster hängt an der
        # Mess-Aufgabe des Hauptfensters, und ein Ergebnis, das kurz nach dem
        # Schliessen eintrifft, träfe sonst auf ein schon eingesammeltes Objekt.
        self._download_dialog = DownloadDialog(
            self.ctx, anzahl, self.path_input.text().strip(), parent=self.window())
        angenommen = self._download_dialog.exec() == QDialog.Accepted
        self._download_dialog = None
        return angenommen

    # ------------------------------------------------------------------
    # Das Fortschrittsfenster
    # ------------------------------------------------------------------

    def _download_fenster_oeffnen(self, items):
        """Ein frisches Fenster für diesen Schwung.

        Bewusst jedes Mal ein neues statt eines versteckten alten: das
        rahmenlose Fenster meldet beim Schliessen seinen Ereignisfilter ab
        (siehe `rahmen.py`), und ein wiederbelebtes hätte danach Kanten, an
        denen sich nichts mehr ziehen lässt.
        """
        if self._dl_fenster is not None:
            self._dl_fenster.close()
        ziel = self.path_input.text().strip()
        fenster = DownloadWindow(self._colors or self.ctx.colors, ziel)
        fenster.setAttribute(Qt.WA_DeleteOnClose)
        fenster.destroyed.connect(
            lambda _=None, f=fenster: self._dl_fenster_vergessen(f))
        fenster.wiederholen_angefragt.connect(self._download_wiederholen)
        fenster.abbruch_angefragt.connect(self.download_task.stop)
        fenster.einzel_abbruch_angefragt.connect(self.download_task.abbrechen_einzeln)
        self._dl_fenster = fenster
        self._dl_wartend = []
        # In der Reihenfolge, in der der Scraper lädt — sonst liefe oben eine
        # Zeile, während die laufenden weiter unten verstreut stehen.
        if self.ctx.settings.get("download_kleine_zuerst", True):
            items = download_reihenfolge(items)
        fenster.lauf_beginnen(items, ziel)
        fenster.show()
        return fenster

    def _dl_fenster_vergessen(self, fenster):
        # Vergleich über `is`: das C++-Objekt ist zu diesem Zeitpunkt schon weg,
        # und ein neues Fenster kann längst an seiner Stelle stehen.
        if self._dl_fenster is fenster:
            self._dl_fenster = None

    def _on_download_stand(self, kennung, meldung):
        if self._dl_fenster is not None:
            self._dl_fenster.stand(kennung, meldung)
        if meldung.get("status") in ("fertig", "doppelt"):
            self._geladen_nachtragen(kennung, meldung.get("pfad"))

    def _download_wiederholen(self, items):
        """Gescheiterte Dateien noch einmal — am liebsten sofort.

        Drei Wege, in dieser Reihenfolge: in den laufenden Schwung einreihen
        (dann geht es ohne Verzögerung los), auf dessen Ende warten (ein
        zweiter Lauf daneben käme sich mit ihm ins Gehege), oder gleich einen
        neuen starten.
        """
        items = [x for x in (items or []) if x.get("url")]
        if not items:
            return
        if self.download_task.nachreichen(items):
            self.ctx.log(f"{len(items)} Datei(en) werden erneut versucht", "info")
            return
        if self.download_task.is_running():
            self._dl_wartend.extend(items)
            self.ctx.log(f"{len(items)} Datei(en) werden erneut versucht, sobald "
                         "der Lauf durch ist", "info")
            return
        self._download_neu_starten(items)

    def _download_neu_starten(self, items):
        if self._dl_fenster is not None:
            self._dl_fenster.zuruecksetzen(items)
        self.ctx.set_busy(True, determinate=True)
        self.ctx.set_status(f"Lade {len(items)} Datei(en) …")

        def los():
            self.download_task.start(items, self.path_input.text().strip(),
                                     self.ctx.settings, self.proxy_pool,
                                     self._dublette_index())
            self.ctx.update_action_button()
            if self._dl_fenster is not None:
                self._dl_fenster.lauf_fortsetzen()

        self._helfer_bereit(items, los)

    def _on_download_progress(self, current, total):
        self.ctx.set_progress(int(current / total * 100) if total else 0)
        self.ctx.set_status(f"Lade herunter … {current}/{total}")

    def _on_download_finished(self, count):
        if self._verlauf_url and count:
            self.verlauf.geladen(self._verlauf_url, count)
        self.ctx.set_busy(False)
        self.ctx.set_status(f"{count} Dateien gespeichert")
        self.ctx.toast(f"{count} Dateien gespeichert", "success")
        self.ctx.log(f"Download beendet: {count} Dateien", "success")
        self.ctx.update_action_button()
        if self._dl_fenster is not None:
            self._dl_fenster.lauf_beendet()
        # Was während des Auslaufens auf einen neuen Versuch wartete, geht
        # jetzt los — der alte Faden ist durch, der Weg ist frei.
        wartend, self._dl_wartend = self._dl_wartend, []
        if wartend:
            self._download_neu_starten(wartend)

    def set_proxy_pool(self, pool):
        self.proxy_pool = pool

    def sync_download_button(self):
        if self.download_task.is_running():
            self.btn_download.setText("Abbrechen")
            self.btn_download.set_variant("danger")
            self.btn_download.set_icon_name("stop")
            self.btn_download.setEnabled(True)
        else:
            count = len(self.checked_ids)
            summe = getattr(self, "_auswahl_bytes", 0) if count else 0
            menge = f" · {_bytes_label({'bytes': summe})}" if summe else ""
            self.btn_download.setText(f"Herunterladen  ({count}{menge})")
            self.btn_download.set_variant("primary")
            self.btn_download.set_icon_name("download")
            self.btn_download.setEnabled(count > 0)

    # ------------------------------------------------------------------
    # Tabelle
    # ------------------------------------------------------------------

    def set_filter(self, filter_type):
        self.filter = filter_type
        for chip, name in self.chips:
            chip.setChecked(name == filter_type)
            chip._refresh_icon()
        self._apply_row_filter()

    # -- Sortierung nach Auflösung ------------------------------------------

    # Spalte -> woraus sich der Sortierwert ergibt. Alles andere im Kopf
    # bleibt unsortierbar: nach „Format" zu ordnen hilft niemandem.
    SORTIERBAR = {
        3: _flaeche,
        4: lambda item: item.get("duration") or 0,
        5: lambda item: item.get("bytes") or 0,
    }

    def _on_header_clicked(self, spalte):
        """Klick auf den Kopf: absteigend → aufsteigend → wieder Fundreihenfolge."""
        if spalte not in self.SORTIERBAR:
            return
        if spalte != self.sort_col:
            # Neue Spalte fängt bei „grösste zuerst" an, statt den Takt der
            # vorherigen fortzusetzen.
            self.sort_col, self.sort_mode = spalte, "desc"
        else:
            self.sort_mode = {None: "desc", "desc": "asc", "asc": None}[self.sort_mode]

        self._kopf_beschriften()
        self._populate_table()

    SPALTEN = ["", "Typ", "Dateiname", "Auflösung", "Dauer", "Grösse", "Format", "Quelle"]

    def _kopf_beschriften(self):
        """Die Sortierrichtung als Pfeil *in* der Spaltenüberschrift.

        Qt malt seinen eigenen Sortierpfeil mit diesem Stil über den Text,
        losgelöst von der Spalte — er schwebte zwischen den Überschriften.
        """
        kopf = self.table.horizontalHeader()
        kopf.setSortIndicatorShown(False)
        for spalte, text in enumerate(self.SPALTEN):
            if self.sort_mode is not None and spalte == self.sort_col:
                text += "  ▼" if self.sort_mode == "desc" else "  ▲"
            zelle = self.table.horizontalHeaderItem(spalte)
            if zelle is not None:
                zelle.setText(text)

    def _ordered_items(self):
        """Die Treffer in Anzeigereihenfolge — sortiert oder wie gefunden."""
        if self.sort_mode is None:
            return list(self.items)
        # Unbekanntes ganz nach hinten, in beiden Richtungen: ein fehlender
        # Wert ist weder gross noch klein.
        wert_von = self.SORTIERBAR[self.sort_col]

        def schluessel(item):
            wert = wert_von(item)
            return (0 if wert else 1, -wert if self.sort_mode == "desc" else wert)
        return sorted(self.items, key=schluessel)

    def _item_visible(self, item):
        if item.get("untauglich"):
            return False
        if self._spieler_vorrang and item["url"] in self._teilen_ueberholt():
            return False
        if self.filter != "all" and item["type"] != self.filter:
            return False
        return self._size_allowed(item)

    def _visible_items(self):
        return [x for x in self.items if self._item_visible(x)]

    def _teilen_ueberholt(self):
        """Adressen, die eine Fassung des Players neben sich haben — gemerkt.

        Gefragt wird je Zeile beim Filtern, gerechnet aber nur einmal je
        Bestand: bei ein paar tausend Treffern wäre der Durchlauf sonst der
        teuerste Teil eines Filterklicks.
        """
        if self._teilen_weg is None:
            self._teilen_weg = teilen_fassungen(self.items)
        return self._teilen_weg

    def _auswahl_bereinigen(self):
        """Ausgeblendete Teilen-Fassungen auch abwählen.

        Der Haken bleibt sonst gesetzt, und heruntergeladen wird nach Haken,
        nicht nach Sichtbarkeit — die Datei läge nachher im Ordner, obwohl sie
        in der Liste gar nicht mehr steht.
        """
        if not self._spieler_vorrang:
            return
        weg = self._teilen_ueberholt()
        if weg:
            self.checked_ids -= {x["id"] for x in self.items
                                 if x["url"] in weg}

    def _apply_row_filter(self):
        """Zeilen ein- und ausblenden, statt die Tabelle neu zu bauen.

        Ein Neuaufbau kostet bei ein paar tausend Treffern ein paar hundert
        Millisekunden — beim Umschalten eines Filters ist das als Ruckler
        deutlich zu spüren. Zeilen zu verstecken ist um Grössenordnungen
        billiger, und die Zeilen stehen ohnehin schon alle da.
        """
        # Eine Stelle für alle Wege: hierher kommt jeder frische Bestand, jeder
        # Filterklick und der Schalter selbst. Was ausgeblendet wird, verliert
        # damit zuverlässig auch seinen Haken.
        self._auswahl_bereinigen()

        sichtbar = 0
        self._sichtbare_ids = set()
        self.table.setUpdatesEnabled(False)
        try:
            for zeile, item in enumerate(self._display_order):
                zeigen = self._item_visible(item)
                self.table.setRowHidden(zeile, not zeigen)
                sichtbar += zeigen
                if zeigen:
                    self._sichtbare_ids.add(item["id"])
        finally:
            self.table.setUpdatesEnabled(True)
        if self._ansicht == "kacheln" and not self._kacheln_veraltet:
            self.kacheln.ausblenden(self._kachel_sichtbar)

        self._sichtbar = sichtbar
        self._set_empty_state(sichtbar)
        self._update_selection_label()
        return sichtbar

    # ------------------------------------------------------------------
    # Grössen-Filter
    # ------------------------------------------------------------------

    def _size_allowed(self, item):
        """Videos bleiben aussen vor — bei ihnen sagt der Kopf nichts über Pixel."""
        return self._size_key_allowed(item["type"], _size_key(item))

    def _size_key_allowed(self, media_type, schluessel):
        """Dieselbe Prüfung, aber allein über den Auflösungs-Schlüssel.

        So lässt sie sich auch auf die gezählten Auflösungen anwenden, statt
        auf jeden einzelnen Treffer — davon gibt es ein paar Dutzend statt ein
        paar tausend.
        """
        erlaubt = self.size_filter.get(media_type)
        if erlaubt is None:
            return True
        if schluessel in erlaubt:
            return True
        # „Übrige": alles, was gar nicht erst im Menü steht.
        return REST in erlaubt and schluessel not in self._size_choices(media_type)

    def _size_counts(self, media_type):
        """Welche Auflösungen kommen in dieser Kategorie wie oft vor?"""
        zwischen = self._counts_cache.get(media_type)
        if zwischen is not None:
            return zwischen
        zaehler = {}
        for item in self.items:
            if item["type"] != media_type:
                continue
            schluessel = _size_key(item)
            zaehler[schluessel] = zaehler.get(schluessel, 0) + 1
        self._counts_cache[media_type] = zaehler
        return zaehler

    def _size_choices(self, media_type):
        """Die Auflösungen, die im Menü landen — nicht alle, sonst wird es unbrauchbar.

        Bei ein paar tausend Treffern kommen schnell über hundert verschiedene
        Auflösungen zusammen; die alle aufzulisten hilft niemandem. Gezeigt
        werden deshalb nur bekannte Standardgrössen, die häufigsten Vorkommen
        und was von Hand dazugelegt wurde (Rechtsklick auf eine Zeile).

        Das Ergebnis wird gemerkt: `_size_allowed` fragt bei jeder Zeile danach,
        und bei ein paar tausend Zeilen wäre das sonst quadratisch.
        """
        zwischen = self._choices_cache.get(media_type)
        if zwischen is not None:
            return zwischen

        zaehler = self._size_counts(media_type)
        gewaehlt = {}

        for schluessel, anzahl in zaehler.items():
            if schluessel == UNBEKANNT or schluessel in self.size_hidden:
                continue
            if schluessel in GAENGIGE_AUFLOESUNGEN or schluessel in self.size_extra:
                gewaehlt[schluessel] = anzahl

        # Mit den häufigsten auffüllen: was oft vorkommt, will man filtern können.
        rest = sorted(((k, v) for k, v in zaehler.items()
                       if k != UNBEKANNT and k not in gewaehlt
                       and k not in self.size_hidden),
                      key=lambda kv: (-kv[1], _size_sort(kv[0])))
        for schluessel, anzahl in rest[:max(0, MENU_MAX - len(gewaehlt))]:
            gewaehlt[schluessel] = anzahl

        if UNBEKANNT in zaehler and UNBEKANNT not in self.size_hidden:
            gewaehlt[UNBEKANNT] = zaehler[UNBEKANNT]

        fertig = dict(sorted(gewaehlt.items(), key=lambda kv: _size_sort(kv[0])))
        self._choices_cache[media_type] = fertig
        return fertig

    def _invalidate_sizes(self):
        """Gemerkte Auflösungslisten wegwerfen — Daten oder Auswahl haben sich geändert."""
        self._counts_cache = {}
        self._choices_cache = {}

    # ------------------------------------------------------------------
    # Zuordnung URL -> Treffer
    # ------------------------------------------------------------------
    #
    # Zwei heisse Pfade schlagen Treffer über ihre Adresse nach: die Live-
    # Anzeige während des Scans (kennen wir den schon?) und das Einarbeiten
    # der Auflösungen. Beide werden während eines Laufs dutzendfach gerufen,
    # und beide bauten sich ihre Zuordnung jedes Mal neu über alle Treffer
    # auf — bei ein paar tausend Treffern also quadratischer Aufwand.

    def _item_zu_url(self, url):
        if self._nach_url is None:
            self._nach_url = {x["url"]: x for x in self.items}
        return self._nach_url.get(url)

    def _items_geaendert(self):
        """Der Bestand hat sich geändert — Zuordnung beim nächsten Mal neu bauen.

        Bewusst getrennt von `_invalidate_sizes`: dort ändern sich oft nur die
        Auflösungen, und dann bleibt die Zuordnung gültig.
        """
        self._nach_url = None
        self._teilen_weg = None

    def _items_ergaenzt(self, neue):
        """Nur hinten angehängt — die Zuordnung wächst mit, statt neu zu entstehen."""
        if self._nach_url is not None:
            self._nach_url.update((x["url"], x) for x in neue)
        # Die Paare lassen sich nicht fortschreiben: die Fassung des Players
        # kann in einem späteren Schwung kommen als die Teilen-Fassung, und
        # dann wäre das frühere Urteil falsch.
        self._teilen_weg = None

    def _show_size_menu(self, media_type):
        auswahl = self._size_choices(media_type)
        anker = self.btn_sizes_image if media_type == "image" else self.btn_sizes_gif
        if not auswahl:
            return

        zaehler = self._size_counts(media_type)
        uebrige = {k: v for k, v in zaehler.items() if k not in auswahl}
        erlaubt = self.size_filter.get(media_type)
        menu = _StayMenu(self)
        c = self._colors or {}
        muted = c.get("text_muted", "#8b99ad")

        menu.addAction(icons.icon("check-square", muted, 15), "Alle anzeigen",
                       lambda: self._set_size_filter(media_type, None))
        menu.addAction(icons.icon("square", muted, 15), "Keine anzeigen",
                       lambda: self._set_size_filter(media_type, set()))
        menu.addSeparator()

        def eintrag_bauen(schluessel, text, anzahl):
            eintrag = menu.addAction(f"{text}   ({anzahl})")
            eintrag.setCheckable(True)
            eintrag.setChecked(erlaubt is None or schluessel in erlaubt)
            eintrag.toggled.connect(
                lambda an, s=schluessel, t=media_type: self._toggle_size(t, s, an))
            # Für das Kontextmenü im Menü: welcher Eintrag ist das eigentlich?
            eintrag.setData(schluessel)

        for schluessel, anzahl in auswahl.items():
            text = "ohne erkennbare Auflösung" if schluessel == UNBEKANNT else schluessel
            if schluessel in self.size_extra:
                text += "  ★"                   # von Hand dazugelegt
            eintrag_bauen(schluessel, text, anzahl)

        if uebrige:
            menu.addSeparator()
            eintrag_bauen(REST, f"Übrige ({len(uebrige)} weitere Auflösungen)",
                          sum(uebrige.values()))
        hinweis = menu.addAction("Rechtsklick: Eintrag aus der Liste nehmen")
        hinweis.setEnabled(False)

        menu.entfernen_angefragt.connect(
            lambda s, t=media_type: self._hide_size_choice(t, s))
        menu.exec(anker.mapToGlobal(anker.rect().bottomLeft()))

    def _hide_size_choice(self, media_type, schluessel):
        """Einen Eintrag aus der Filterliste nehmen — er wandert unter „Übrige"."""
        if schluessel in (None, REST):
            return
        self.size_hidden.add(schluessel)
        self.size_extra.discard(schluessel)
        self._invalidate_sizes()

        # Aus einer laufenden Auswahl gleich mitnehmen, sonst filterte etwas
        # weiter, das man nirgends mehr sieht.
        erlaubt = self.size_filter.get(media_type)
        if erlaubt is not None and schluessel in erlaubt:
            erlaubt = set(erlaubt) - {schluessel}
            self.size_filter[media_type] = None if erlaubt == self._all_keys(media_type) \
                else erlaubt
        self._sync_size_buttons()
        self._apply_row_filter()
        self.ctx.toast(f"{schluessel} steht nicht mehr im Filter", "info")

    def _all_keys(self, media_type):
        """Alle Schlüssel, die eine vollständige Auswahl ausmachen."""
        auswahl = set(self._size_choices(media_type))
        if set(self._size_counts(media_type)) - auswahl:
            auswahl.add(REST)
        return auswahl

    def _toggle_size(self, media_type, schluessel, an):
        erlaubt = self.size_filter.get(media_type)
        if erlaubt is None:                     # „alle" — jetzt wird's eine echte Auswahl
            erlaubt = self._all_keys(media_type)
        erlaubt = set(erlaubt)
        erlaubt.add(schluessel) if an else erlaubt.discard(schluessel)
        if erlaubt == self._all_keys(media_type):
            erlaubt = None                      # wieder vollständig = kein Filter
        self._set_size_filter(media_type, erlaubt)

    def _set_size_filter(self, media_type, erlaubt):
        self.size_filter[media_type] = erlaubt
        self._sync_size_buttons()
        self._apply_row_filter()

    def _add_size_to_filter(self, item, allein=False):
        """Auflösung einer Zeile ins Menü holen — und gleich danach filtern."""
        schluessel = _size_key(item)
        if schluessel == UNBEKANNT:
            self.ctx.toast("Für diese Datei ist keine Auflösung bekannt.", "warning")
            return
        media_type = item["type"]
        if media_type not in self.size_filter:
            self.ctx.toast("Grössen-Filter gibt es nur für Bilder und GIFs.", "warning")
            return

        self.size_extra.add(schluessel)
        self.size_hidden.discard(schluessel)    # zurückgeholt, falls entfernt
        self._invalidate_sizes()
        if allein:
            self._set_size_filter(media_type, {schluessel})
            self.ctx.toast(f"Zeigt nur noch {schluessel}", "success")
            return

        erlaubt = self.size_filter.get(media_type)
        erlaubt = self._all_keys(media_type) if erlaubt is None else set(erlaubt)
        erlaubt.add(schluessel)
        self._set_size_filter(media_type, erlaubt)
        self.ctx.toast(f"{schluessel} steht jetzt im Filter", "success")

    def _sync_size_buttons(self):
        """Knopfbeschriftung und Sichtbarkeit der ganzen Zeile nachziehen."""
        etwas_da = False
        for media_type, knopf, name in (("image", self.btn_sizes_image, "Bilder"),
                                        ("gif", self.btn_sizes_gif, "GIFs")):
            zaehler = self._size_counts(media_type)
            hat_masse = any(k != UNBEKANNT for k in zaehler)
            knopf.setVisible(bool(zaehler))
            knopf.setEnabled(hat_masse)
            etwas_da = etwas_da or hat_masse

            erlaubt = self.size_filter.get(media_type)
            if erlaubt is None:
                knopf.setText(f"{name}: alle ({len(zaehler)} Grössen)")
            else:
                # Über die gezählten Auflösungen statt über alle Treffer: das
                # Ergebnis ist dasselbe, die Schleife aber um Grössenordnungen
                # kürzer. Gerufen wird das bei jedem Klick im Filtermenü.
                sichtbar = sum(anzahl for schluessel, anzahl in zaehler.items()
                               if self._size_key_allowed(media_type, schluessel))
                knopf.setText(f"{name}: {sichtbar} von {sum(zaehler.values())}")
        self.size_row.setVisible(etwas_da)

    def _reset_size_filter(self):
        self.size_filter = {"image": None, "gif": None}
        self.size_extra = set()
        self.size_hidden = set()
        self.lbl_sizes.setText("")
        self._invalidate_sizes()
        self._sync_size_buttons()

    # -- Auflösungen im Hintergrund ermitteln -------------------------------

    @staticmethod
    def _braucht_messung(item):
        """Muss für diesen Treffer noch etwas geholt werden?

        Jede Zeile hier kostet einen eigenen Abruf, deshalb wird übersprungen,
        was schon bekannt ist. Bei Videos zählt aber nicht nur die Auflösung:
        Laufzeit und Dateigrösse kamen später dazu, und ein Eintrag aus einem
        älteren Zwischenspeicher bringt nur die Auflösung mit. Ohne diese
        Ausnahme blieben solche Zeilen für immer bei „—".

        Die Dateigrösse dient dabei als Merkmal, dass überhaupt schon nach dem
        neuen Verfahren gemessen wurde — sie kommt praktisch immer zurück.
        Eine Laufzeit, die sich nicht auslesen liess, wird so nicht bei jedem
        Scan erneut vergeblich gesucht.
        """
        typ = item.get("type")
        if typ not in ("image", "gif", "video") or _ist_seite(item):
            return False
        if not item.get("width"):
            return True
        return typ == "video" and not item.get("bytes")

    def _mess_arbeiter(self, waehrend_scan):
        """Wie viele Fäden messen dürfen.

        Während der Crawl läuft, teilen sich Messung und Scan dieselbe
        Gegenstelle — ein Drittel der Threads reicht dort, alles darüber
        provoziert nur eine Sperre. Ist der Crawl durch, werden seine Threads
        frei und die Messung darf sie haben.
        """
        threads = max(1, int(self.ctx.settings.get("threads", 12)))
        return max(2, threads // 3) if waehrend_scan else max(4, threads)

    def _masse_nachfordern(self, items, waehrend_scan):
        """Neue Treffer zur laufenden Messung anmelden."""
        ziele = [x for x in items if self._braucht_messung(x)]
        if not ziele:
            return
        self.size_row.show()
        self.dimension_task.einreihen(ziele, arbeiter=self._mess_arbeiter(waehrend_scan))

    def _start_dimension_scan(self):
        """Den Rest einreihen und die Werkbank auf volle Besetzung bringen.

        Das meiste ist zu diesem Zeitpunkt schon gemessen — eingereiht wurde
        seitenweise, während der Scan lief. Hier kommt nur nach, was die
        Live-Anzeige nicht gesehen hat, und danach steht fest, dass nichts mehr
        folgt: erst damit kann die Messung überhaupt zu einem Ende kommen.
        """
        self._masse_nachfordern(self.items, waehrend_scan=False)
        if self.items:
            self.size_row.show()
        self.dimension_task.abschliessen(arbeiter=self._mess_arbeiter(False))

    def _on_dimensions(self, treffer):
        """Häppchen einarbeiten — **ohne** die Tabelle neu zu bauen.

        Bei ein paar tausend Zeilen dauert ein Neuaufbau spürbar lange; alle
        paar Ergebnisse einen anzustossen liess die Oberfläche einfrieren.
        Deshalb werden nur die betroffenen Zellen angefasst.
        """
        umgetypt = 0

        for url, breite, hoehe, animiert, dauer, bytes_ in treffer:
            item = self._item_zu_url(url)
            if item is None:
                continue
            if breite and hoehe:
                item["width"], item["height"] = breite, hoehe
            item["animated"] = animiert
            if dauer:
                item["duration"] = dauer
            if bytes_:
                item["bytes"] = bytes_

            # Ein animiertes WebP ist der Sache nach ein GIF, auch wenn die
            # Endung etwas anderes sagt. Erst jetzt lässt sich das erkennen.
            if animiert and item["type"] == "image":
                item["type"] = "gif"
                umgetypt += 1

            zeile = self._row_by_id.get(item["id"])
            if zeile is not None:
                self._update_row(zeile, item)

        # Auflösungen wandern immer in den Zwischenspeicher, auch wenn er für
        # die Suche gerade nicht gelesen wird.
        self.ctx.media_cache.masse_schreiben(treffer)

        self._invalidate_sizes()        # neue Masse, neue Auflösungslisten
        if umgetypt:
            # Mitgezählt über den ganzen Lauf: am Ende entscheidet diese Zahl
            # darüber, ob die Tabelle überhaupt neu gebaut werden muss.
            self._umgetypt_gesamt += umgetypt
            self._typ_zaehler["image"] -= umgetypt
            self._typ_zaehler["gif"] += umgetypt
            self._update_counts()
            self.ctx.log(f"{umgetypt} animierte Bilder als GIF einsortiert", "info")

    def _namensmasse_ergaenzen(self):
        """Auflösung aus dem Dateinamen eintragen, wo nichts zu messen war.

        Streaming-Bruchstücke (`DASH_480.mp4`, `CMAF_1080.mp4`) geben keinen
        Kopf her, aus dem sich Breite und Höhe lesen liessen — ihre Zeile bliebe
        auf „—" stehen, obwohl die Auflösung im Namen steht.

        Zwei Fragen sind dabei zu klären, und beide werden an der Seite selbst
        abgelesen statt geraten.

        **Ist die Zahl überhaupt eine Auflösung?** Eine nackte Zahl im Namen
        kann auch eine laufende Nummer sein — `SKY-252.mp4` und `num_395.mp4`
        sind Folgen einer Serie, keine 252 Bildzeilen. Durchgelassen wird
        deshalb nur, was entweder eine verbreitete Auflösungskante ist oder in
        dieser Liste von einer Messung bestätigt wurde.

        **Welche Achse meint sie?** Treffer, die *beides* mitbringen — gemessene
        Masse und eine Zahl im Namen — verraten es. Wo `DASH_480.mp4` als
        852×480 gemessen wurde, schreibt die Seite die Höhe; wo
        `…_loop_1280.mp4` als 1280×720 herauskam, die Breite. Erst wenn kein
        einziger gemessener Treffer danebenliegt, entscheidet die Zahl selbst:
        480 und 1080 sind Stufen der Qualitätsleiter und damit Höhen.
        """
        stimmen = {"hoehe": 0, "breite": 0}
        bestaetigt = set()          # Zahlen, die eine Messung als Achse belegt hat
        offen = []
        for item in self.items:
            aus_name = groesse_aus_name(item.get("url", ""))
            if aus_name is None:
                continue
            breite, hoehe, zahl = aus_name
            if item.get("width") and item.get("height"):
                if zahl == item["height"]:
                    stimmen["hoehe"] += 1
                    bestaetigt.add(zahl)
                elif zahl == item["width"]:
                    stimmen["breite"] += 1
                    bestaetigt.add(zahl)
                continue
            offen.append((item, breite, hoehe, zahl))

        if not offen:
            return 0

        gelernt = None
        if stimmen["hoehe"] or stimmen["breite"]:
            gelernt = "hoehe" if stimmen["hoehe"] >= stimmen["breite"] else "breite"

        ergaenzt = 0
        for item, breite, hoehe, zahl in offen:
            if zahl:
                if zahl not in BEKANNTE_KANTEN and zahl not in bestaetigt:
                    continue        # eher eine Folgennummer als eine Auflösung
                achse = gelernt or ("hoehe" if zahl in LEITER_HOEHEN else "breite")
                if achse == "hoehe":
                    hoehe = zahl
                else:
                    breite = zahl
            if not (breite or hoehe):
                continue
            item["name_width"], item["name_height"] = breite, hoehe
            ergaenzt += 1
        return ergaenzt

    def _on_untauglich(self, urls, grund):
        """Adressen, hinter denen keine Mediendatei steht.

        Typisch für Bezahlbereiche: `…/1080p/059-som.mp4` antwortet mit HTTP 200
        und schickt zweieinhalb Kilobyte Anmeldeformular. Als Video geführt
        verspricht das eine Datei, die es nicht gibt — die Vorschau bleibt
        schwarz, der Download legt eine unbrauchbare `.mp4` ab. Das ist der
        Grund `"html"`; `"fehlt"` heisst, der Server antwortete mit 404/410.

        Sofort entfernt wird hier noch nicht: die Tabelle neu aufzubauen kostet
        bei ein paar tausend Zeilen zu viel, und das mehrmals je Sekunde wäre
        genau das Ruckeln, das es zu vermeiden gilt. Die Zeile verschwindet aus
        der Ansicht, aus dem Bestand fliegt sie am Ende in einem Zug.
        """
        for url in urls:
            item = self._item_zu_url(url)
            if item is None or item.get("untauglich"):
                continue
            item["untauglich"] = grund
            self._untauglich += 1
            zeile = self._row_by_id.get(item["id"])
            if zeile is not None:
                if not self.table.isRowHidden(zeile):
                    self._sichtbar -= 1
                self.table.setRowHidden(zeile, True)
        self._update_counts()

    def _untaugliche_ausraeumen(self):
        """Die aussortierten Zeilen endgültig aus dem Bestand nehmen.

        Rückgabe: je Grund (`"html"`, `"fehlt"`), wie viele es waren.
        """
        if not self._untauglich:
            return {}
        weg = {}
        bleiben = []
        for item in self.items:
            grund = item.get("untauglich")
            if grund:
                weg[grund] = weg.get(grund, 0) + 1
            else:
                bleiben.append(item)
        self.items = bleiben
        if weg:
            self.checked_ids &= {x["id"] for x in self.items}
            self._typ_zaehler_neu()
            self._items_geaendert()
            self._invalidate_sizes()
        self._untauglich = 0
        return weg

    def _update_row(self, zeile, item):
        """Nur die Zellen anfassen, die sich nachträglich füllen können."""
        for spalte, text in ((3, _size_label(item)), (4, _dauer_label(item)),
                             (5, _bytes_label(item))):
            zelle = self.table.item(zeile, spalte)
            if zelle is not None:
                zelle.setText(text)
        typ = self.table.item(zeile, 1)
        if typ is not None and typ.text() != TYPE_LABELS.get(item["type"], item["type"]):
            typ.setText(TYPE_LABELS.get(item["type"], item["type"]))
            c = self._colors or {}
            typ.setIcon(icons.icon(TYPE_ICONS.get(item["type"], "image"),
                                   c.get("text_muted", "#8b99ad"), 14))

    def _on_dimension_progress(self, done, total):
        self.lbl_sizes.setText(f"Auflösungen werden gelesen … {done}/{total}")

    def _on_dimensions_done(self, gefunden):
        self.ctx.media_cache.speichern()
        aussortiert = self._untaugliche_ausraeumen()
        if aussortiert.get("html"):
            self.ctx.log(f"{aussortiert['html']} Einträge entfernt: dahinter steht "
                         "keine Mediendatei, sondern eine Webseite — meist eine "
                         "Bezahl- oder Anmeldeschranke", "warning")
        if aussortiert.get("fehlt"):
            self.ctx.log(f"{aussortiert['fehlt']} Einträge entfernt: die Datei gibt "
                         "es auf dem Server nicht (mehr) — Antwort 404", "warning")
        gesamt = len([x for x in self.items
                      if x["type"] in ("image", "gif", "video") and not _ist_seite(x)])
        gefunden = len([x for x in self.items if x.get("width")])
        offen = gesamt - gefunden
        # Was sich nicht messen liess, steht vielleicht im Dateinamen. Erst
        # hier, nicht vorher: die Achse lernt sich aus den gemessenen Treffern,
        # und die stehen erst jetzt alle fest.
        aus_namen = self._namensmasse_ergaenzen()
        self.lbl_sizes.setText(f"{gefunden} Auflösungen erkannt"
                               + (f", {aus_namen} laut Dateiname" if aus_namen else "")
                               + (f", {offen - aus_namen} unklar"
                                  if offen - aus_namen > 0 else ""))
        # Neu aufbauen nur, wenn sich an der *Anordnung* etwas geändert hat —
        # also wenn Zeilen weggefallen sind, Typen gewechselt haben oder aus
        # Dateinamen Masse dazukamen. Blosse Messwerte hat `_on_dimensions`
        # längst Zelle für Zelle eingetragen.
        #
        # Der Unterschied ist am Ende eines grossen Scans deutlich: bis hierher
        # wurde die Tabelle zweimal komplett neu gebaut, einmal in
        # `_on_scan_finished` und gleich darauf noch einmal hier — und beide
        # Male liegt der Zeichen-Thread mit den auslaufenden Mess-Fäden im
        # Streit um den Interpreter. Im Protokoll standen dafür zwei
        # Blockaden von je 0,9 s.
        if aussortiert or aus_namen or self._umgetypt_gesamt:
            self._populate_table()
        else:
            self._apply_row_filter()
        self._sync_size_buttons()
        self._update_counts()
        self.ctx.log(f"Auflösungen gelesen: {gefunden} von {gesamt}", "info")
        if aus_namen:
            self.ctx.log(f"{aus_namen} weitere Auflösungen aus dem Dateinamen "
                         "übernommen (mit ~ gekennzeichnet, nicht gemessen)", "info")

    def _populate_table(self):
        self._syncing = True
        self.table.setUpdatesEnabled(False)
        # Zusätzlich die Signale abklemmen: jedes `setItem` meldet `itemChanged`,
        # und bei acht Spalten sind das über zwölftausend Python-Aufrufe für
        # eineinhalbtausend Zeilen — alle nur, um an `_syncing` sofort wieder
        # abzuprallen. Gemessen 77 ms gegen 59 ms.
        #
        # Gefahrlos, weil `_syncing` ohnehin schon dafür sorgt, dass keiner
        # dieser Rufe etwas tut. Es entfällt also nur der Weg dorthin.
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        # Wo steht welcher Treffer? Nötig, um später einzelne Zellen zu
        # aktualisieren, statt die ganze Tabelle neu aufzubauen.
        self._row_by_id = {}

        # Es kommen *alle* Treffer in die Tabelle; gefiltert wird danach über
        # versteckte Zeilen. Sonst müsste bei jedem Filterklick alles neu
        # entstehen, und genau das ruckelt bei ein paar tausend Zeilen.
        self._display_order = self._ordered_items()
        # Die Zeilen in einem Zug anlegen statt einzeln einzuschieben: jedes
        # `insertRow` verschiebt die Zeilenverwaltung, `setRowCount` legt sie
        # einmal an.
        self.table.setRowCount(len(self._display_order))
        for row, item in enumerate(self._display_order):
            self._row_by_id[item["id"]] = row
            self._fill_row(row, item)

        self._syncing = False
        self.table.blockSignals(False)
        self.table.setUpdatesEnabled(True)
        self._kacheln_veraltet = True
        if self._ansicht == "kacheln":
            self._kacheln_aufbauen()
        self._apply_row_filter()

    def _fill_row(self, row, item):
        c = self._colors or {}

        check = QTableWidgetItem()
        check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
        check.setCheckState(Qt.Checked if item["id"] in self.checked_ids else Qt.Unchecked)
        check.setData(Qt.UserRole, item["id"])
        self.table.setItem(row, 0, check)

        type_item = QTableWidgetItem(TYPE_LABELS.get(item["type"], item["type"]))
        if c:
            type_item.setIcon(icons.icon(TYPE_ICONS.get(item["type"], "image"),
                                         c.get("text_muted", "#8b99ad"), 14))
        self.table.setItem(row, 1, type_item)

        name_item = QTableWidgetItem(item["filename"])
        name_item.setToolTip(item["url"])
        self.table.setItem(row, 2, name_item)

        self.table.setItem(row, 3, QTableWidgetItem(_size_label(item)))
        self.table.setItem(row, 4, QTableWidgetItem(_dauer_label(item)))
        self.table.setItem(row, 5, QTableWidgetItem(_bytes_label(item)))
        self.table.setItem(row, 6, QTableWidgetItem(_ext_label(item)))
        self.table.setItem(row, 7, QTableWidgetItem(item["source"]))

        pfad = self._schon_geladen(item)
        if pfad is not None:
            self._als_geladen_zeigen(row, pfad)

    def _schon_geladen(self, item):
        """Wo die Datei schon liegt — oder None. Aus dem Prüfsummen-Index."""
        index = getattr(self.ctx, "dubletten", None)
        if index is None or item.get("abschnitt"):
            return None
        try:
            return index.bekannt_url(item["url"])
        except Exception:
            return None

    def _als_geladen_zeigen(self, row, pfad):
        """Die Zeile als „schon geladen" kennzeichnen: Häkchen-Symbol, gedämpft."""
        c = self._colors or {}
        gedimmt = QColor(c.get("text_dim", "#5d6b80"))
        for spalte in range(1, self.table.columnCount()):
            zelle = self.table.item(row, spalte)
            if zelle is not None:
                zelle.setForeground(gedimmt)
        name = self.table.item(row, 2)
        if name is not None:
            name.setIcon(icons.icon("check", c.get("success", "#35c88f"), 14))
            name.setToolTip(f"Schon geladen: {pfad}\n{name.toolTip()}")

    def _geladen_nachtragen(self, kennung, pfad):
        """Nach einem fertigen Download die Zeile gleich umstellen."""
        if pfad and not self._kacheln_veraltet:
            self.kacheln.als_geladen(kennung, pfad)
        zeile = getattr(self, "_row_by_id", {}).get(kennung)
        if zeile is None or not pfad:
            return
        self._syncing = True
        try:
            self._als_geladen_zeigen(zeile, pfad)
        finally:
            self._syncing = False

    def _append_rows(self, neue):
        """Zeilen hinten anhängen — für die Live-Anzeige während des Scans.

        Gibt zurück, wie viele davon sichtbar sind: der Aufrufer erfährt so
        ohne einen weiteren Durchlauf über alle Treffer, ob die Tabelle statt
        des Leerbilds gezeigt werden muss.
        """
        sichtbar = 0
        self._syncing = True
        self.table.setUpdatesEnabled(False)
        try:
            for item in neue:
                zeile = self.table.rowCount()
                self.table.insertRow(zeile)
                self._fill_row(zeile, item)
                self._row_by_id[item["id"]] = zeile
                self._display_order.append(item)
                zeigen = self._item_visible(item)
                self.table.setRowHidden(zeile, not zeigen)
                sichtbar += zeigen
        finally:
            self._syncing = False
            self.table.setUpdatesEnabled(True)
        if self._ansicht == "kacheln" and not self._kacheln_veraltet:
            self.kacheln.anhaengen(neue, self.checked_ids, self._kachel_text)
            self.kacheln.ausblenden(self._kachel_sichtbar)
        else:
            self._kacheln_veraltet = True
        return sichtbar

    def _set_empty_state(self, sichtbare_zeilen):
        kacheln = self._ansicht == "kacheln"
        self.table.setVisible(bool(sichtbare_zeilen) and not kacheln)
        self.kacheln.setVisible(bool(sichtbare_zeilen) and kacheln)
        self.table_empty.setVisible(not sichtbare_zeilen)
        if not sichtbare_zeilen and self.items:
            self.table_empty.set_text("Nichts in diesem Filter",
                                      "Kategorie oder Auflösungs-Filter blenden hier alles aus.")
        elif not self.items:
            self.table_empty.set_text(
                "Noch nichts gescannt",
                "Adresse oben eingeben und „Scannen“ drücken.")

    # -- Zählung je Kategorie ----------------------------------------------
    #
    # Die vier Chips über der Tabelle zählten früher bei jedem Aufruf viermal
    # die ganze Trefferliste durch. Das ist harmlos, solange es einmal am Ende
    # geschieht — während des Scans wurde es dutzendfach je Sekunde gerufen,
    # und dann wächst der Aufwand mit dem Quadrat der Fundzahl. Fortgeschrieben
    # kostet dieselbe Zahl nichts.

    def _typ_mitzaehlen(self, neue, richtung=1):
        for item in neue:
            typ = item.get("type")
            if typ in self._typ_zaehler:
                self._typ_zaehler[typ] += richtung

    def _typ_zaehler_neu(self):
        """Von Grund auf zählen — nach jeder Änderung am ganzen Bestand."""
        zaehler = {"image": 0, "gif": 0, "video": 0}
        for item in self.items:
            typ = item.get("type")
            if typ in zaehler:
                zaehler[typ] += 1
        self._typ_zaehler = zaehler

    def _update_counts(self):
        self.chip_all.set_count(len(self.items))
        self.chip_img.set_count(self._typ_zaehler["image"])
        self.chip_gif.set_count(self._typ_zaehler["gif"])
        self.chip_vid.set_count(self._typ_zaehler["video"])
        self._update_selection_label()

    def _auswahl_groesse(self):
        """(Bytes, Anzahl ohne bekannte Grösse) der angehakten Treffer."""
        summe = ohne = 0
        if self.checked_ids:
            for x in self.items:
                if x["id"] in self.checked_ids:
                    b = int(x.get("bytes") or 0)
                    summe += b
                    ohne += b <= 0
        return summe, ohne

    def _update_selection_label(self):
        anzahl = len(self.checked_ids)
        summe, ohne = self._auswahl_groesse()
        text = f"{anzahl} ausgewählt"
        if summe:
            text += f" · {_bytes_label({'bytes': summe})}"
            if ohne:
                text += f" (+{ohne} ohne Grösse)"
        self.lbl_selection.setText(text)
        self._auswahl_bytes = summe
        self.sync_download_button()

    def _on_item_changed(self, item):
        if self._syncing or item.column() != 0:
            return
        item_id = item.data(Qt.UserRole)
        an = item.checkState() == Qt.Checked
        vorher = self._letzter_haken
        self._letzter_haken = item_id
        if (vorher is not None and vorher != item_id
                and QGuiApplication.keyboardModifiers() & Qt.ShiftModifier):
            # Shift+Klick: alles Sichtbare zwischen dem letzten und diesem
            # Häkchen bekommt denselben Zustand.
            a, b = self._row_by_id.get(vorher), self._row_by_id.get(item_id)
            if a is not None and b is not None:
                von, bis = sorted((a, b))
                bereich = [self._display_order[z] for z in range(von, bis + 1)
                           if not self.table.isRowHidden(z)]
                self._set_checked(bereich, an)
                return
        if an:
            self.checked_ids.add(item_id)
        else:
            self.checked_ids.discard(item_id)
        self._update_selection_label()
        self.ctx.update_action_button()

    def eventFilter(self, ziel, ereignis):
        """Leertaste in der Tabelle: markierte Zeilen an- oder abhaken."""
        if (ziel in (self.table, getattr(self, "kacheln", None))
                and ereignis.type() == QEvent.KeyPress
                and ereignis.key() == Qt.Key_Space and not ereignis.isAutoRepeat()):
            markiert = self._selected_items()
            if markiert:
                # Ist auch nur eine nicht angehakt, werden alle angehakt —
                # sonst alle ab. So wie in jedem Dateimanager.
                an = any(x["id"] not in self.checked_ids for x in markiert)
                self._set_checked(markiert, an)
                return True
        return super().eventFilter(ziel, ereignis)

    # -- Kachelansicht ----------------------------------------------------

    def _ansicht_wechseln(self):
        self._ansicht = "liste" if self._ansicht == "kacheln" else "kacheln"
        self.ctx.settings["medien_ansicht"] = self._ansicht
        save_settings(self.ctx.settings)
        kacheln = self._ansicht == "kacheln"
        self.btn_ansicht.set_icon_name("list" if kacheln else "grid")
        self.btn_ansicht.setToolTip("Zur Listenansicht" if kacheln else "Zur Kachelansicht")
        if kacheln and self._kacheln_veraltet:
            self._kacheln_aufbauen()
            self.kacheln.ausblenden(self._kachel_sichtbar)
        elif kacheln:
            self.kacheln.haken_setzen(self.checked_ids)
        self._set_empty_state(getattr(self, "_sichtbar", 0))

    def _kacheln_aufbauen(self):
        self.kacheln.neu_aufbauen(self._display_order, self.checked_ids, self._kachel_text)
        self._kacheln_veraltet = False
        for item in self._display_order:
            pfad = self._schon_geladen(item)
            if pfad is not None:
                self.kacheln.als_geladen(item["id"], pfad)

    def _kachel_sichtbar(self, kennung):
        return kennung in getattr(self, "_sichtbare_ids", ())

    @staticmethod
    def _kachel_text(item):
        teile = [_size_label(item)]
        if item.get("type") == "video" and item.get("duration"):
            teile.append(_dauer_label(item))
        teile.append(_bytes_label(item))
        angaben = " · ".join(t for t in teile if t and t != "—")
        return f"{item['filename']}\n{angaben}" if angaben else item["filename"]

    def _kachel_haken(self, eintrag):
        kennung = eintrag.data(Qt.UserRole)
        if eintrag.checkState() == Qt.Checked:
            self.checked_ids.add(kennung)
        else:
            self.checked_ids.discard(kennung)
        # Die Tabelle mitziehen, sonst stimmt sie beim Zurückschalten nicht.
        zeile = getattr(self, "_row_by_id", {}).get(kennung)
        if zeile is not None and self.table.item(zeile, 0) is not None:
            self._syncing = True
            try:
                self.table.item(zeile, 0).setCheckState(eintrag.checkState())
            finally:
                self._syncing = False
        self._update_selection_label()
        self.ctx.update_action_button()

    def _kachel_markiert(self, kennung):
        item = next((x for x in self.items if x["id"] == kennung), None)
        if item is not None:
            self._item_zeigen(item)

    def _kachel_oeffnen(self, eintrag):
        kennung = eintrag.data(Qt.UserRole)
        item = next((x for x in self.items if x["id"] == kennung), None)
        if item is not None:
            self._open_item(item)

    def _check_all(self):
        self.checked_ids = {x["id"] for x in self._visible_items()}
        self._refresh_checkmarks()
        self.ctx.update_action_button()

    def _uncheck_all(self):
        visible_ids = {x["id"] for x in self._visible_items()}
        self.checked_ids -= visible_ids
        self._refresh_checkmarks()
        self.ctx.update_action_button()

    def _refresh_checkmarks(self):
        """Nur die Häkchenspalte nachziehen — kein Grund, alles neu zu bauen."""
        self._syncing = True
        self.table.setUpdatesEnabled(False)
        try:
            for zeile, item in enumerate(self._display_order):
                zelle = self.table.item(zeile, 0)
                if zelle is not None:
                    zelle.setCheckState(Qt.Checked if item["id"] in self.checked_ids
                                        else Qt.Unchecked)
        finally:
            self.table.setUpdatesEnabled(True)
            self._syncing = False
        if self._ansicht == "kacheln" and not self._kacheln_veraltet:
            self.kacheln.haken_setzen(self.checked_ids)
        self._update_selection_label()

    def selected_count(self):
        return len(self.checked_ids)

    def _selected_items(self):
        if self._ansicht == "kacheln":
            ids = self.kacheln.markierte_kennungen()
            return [x for x in self.items if x["id"] in ids]
        ids = set()
        for index in self.table.selectionModel().selectedRows():
            cell = self.table.item(index.row(), 0)
            if cell:
                ids.add(cell.data(Qt.UserRole))
        return [x for x in self.items if x["id"] in ids]

    # ------------------------------------------------------------------
    # Vorschau
    # ------------------------------------------------------------------

    def _on_row_selected(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        cell = self.table.item(rows[0].row(), 0)
        if not cell:
            return
        item = next((x for x in self.items if x["id"] == cell.data(Qt.UserRole)), None)
        if not item:
            return
        self._item_zeigen(item)

    def _item_zeigen(self, item):
        """Einen Treffer in der Vorschau zeigen — aus Tabelle oder Kacheln."""
        self._stelle_merken()
        self.selected_item = item
        self.lbl_media_name.setText(item["filename"])
        self.badge_type.setText(TYPE_LABELS.get(item["type"], item["type"]).upper())
        self.badge_size.setText(_ext_label(item))
        self.badge_type.show()
        self.badge_size.show()
        self.badge_filter.hide()
        # Nur bei Treffern, die ohne Helfer gar nicht gingen.
        streamt = bool(item.get("stream"))
        self.badge_helfer.setVisible(streamt)
        if streamt:
            self.badge_helfer.setToolTip(
                "Hinter dieser Adresse steht keine Datei, sondern eine Seite "
                "oder ein Verzeichnis von Bruchstücken. yt-dlp sucht das Video "
                "und setzt es zusammen.")
        self.url_display.setText(item["url"])
        self.url_display.setCursorPosition(0)

        if item["type"] == "video":
            self._show_video_preview(item)
            return

        self._show_image_preview()
        self.image_view.clear("Vorschau wird geladen …")
        self.preview_task.start(item["url"], referer=self.url_input.text().strip() or None)

    # -- Umschalten zwischen Bild- und Videovorschau ------------------------

    def _show_image_preview(self):
        self._cancel_video_loads()
        self.video_view.clear()
        self.preview_stack.setCurrentIndex(0)
        for w in self.zoom_buttons:
            w.setEnabled(True)
        self.btn_open_media.setToolTip("Im eingebauten Browser öffnen")
        self.btn_view_source.setText("Im Browser ansehen")
        self.btn_view_source.set_icon_name("globe")

    def _show_video_preview(self, item, local_path=None):
        self._cancel_video_loads()
        self.aufloesen_task.cancel()
        self.image_view.clear("")
        self.preview_stack.setCurrentIndex(1)
        for w in self.zoom_buttons:
            w.setEnabled(False)
        self.lbl_zoom.setText("Video")
        self.btn_open_media.setToolTip("Video in eigenem Fenster öffnen")
        self.btn_view_source.setText("Im Player öffnen")
        self.btn_view_source.set_icon_name("play")

        # Hinter einer Seiten-Adresse steckt HTML, kein Bildmaterial — der
        # Player bekäme nichts zu sehen. Erst yt-dlp fragen, wo das Video
        # wirklich liegt. Nur für solche Treffer: eine fertige `.mp4` direkt
        # abzuspielen ist schneller und braucht keinen Helfer.
        stelle = self._stellen.get(item["url"], 0)

        # Schon einmal angesehen und fertig mitgeschrieben: von der Platte,
        # ohne yt-dlp und ohne ein Byte aus dem Netz.
        if local_path is None:
            kopie = video_cache_treffer(item["url"])
            if kopie is not None:
                self.video_view.set_source(item["url"], autoplay=True,
                                           local_path=str(kopie), start_ms=stelle)
                return

        if local_path is None and item.get("stream"):
            if helfer.finden("yt-dlp") is None:
                self.video_view.clear(
                    "Dahinter steht eine Video-Seite, keine Datei. Zum Abspielen "
                    "wird yt-dlp gebraucht — Einstellungen → Helfer.")
                return
            self.video_view.clear("Videoadresse wird gesucht …")
            self.aufloesen_task.start(item["url"], referer=item.get("page"))
            return

        self.video_view.set_source(item["url"], autoplay=True, local_path=local_path,
                                   start_ms=stelle)
        if local_path is None:
            self._vorhalten(item, item["url"])

    def _on_adresse_gefunden(self, ursprung, spielbar):
        if not self.selected_item or self.selected_item["url"] != ursprung:
            return
        item = self.selected_item
        self.ctx.log(f"Videoadresse aufgelöst: {item['filename']}", "info")
        self.video_view.set_source(spielbar, autoplay=True,
                                   start_ms=self._stellen.get(ursprung, 0))
        self._vorhalten(item, spielbar)

    def _vorhalten(self, item, ladbar):
        """Das laufende Video nebenher in den Zwischenspeicher schreiben.

        Nur mit eingeschaltetem Smart Cache, und nur bei einer ganzen Datei:
        ein HLS-/DASH-Verzeichnis ist eine Liste von Bruchstücken, deren
        Kopie nichts abspielbar machte.
        """
        if not self.ctx.settings.get("smart_cache", True):
            return
        if medientypen.bestimme(ladbar, standard_art="video")[0] in (".m3u8", ".mpd"):
            return
        self.vorhalte_task.start(item["url"], ladbar,
                                 referer=item.get("page") or self.url_input.text().strip()
                                 or None)

    def _stelle_merken(self):
        """Wo das bisher gezeigte Video stand — für die Rückkehr zu ihm.

        Die ersten Sekunden zählen nicht als „angesehen", und kurz vor Schluss
        beginnt man lieber von vorn als mit dem Abspann.
        """
        alt = self.selected_item
        if not alt or alt.get("type") != "video":
            return
        stelle = self.video_view.current_position()
        dauer = self.video_view.player.duration()
        if stelle > 3000 and not (dauer and stelle > dauer - 5000):
            self._stellen[alt["url"]] = stelle
        else:
            self._stellen.pop(alt["url"], None)

    def _gemerkte_verwerfen(self, _url):
        item = self.selected_item
        if item and item.get("stream"):
            AdresseAufloesenTask.vergessen(item["url"])

    def _on_adresse_fehlt(self, ursprung):
        if not self.selected_item or self.selected_item["url"] != ursprung:
            return
        self.video_view.clear(
            "Hinter dieser Seite liess sich kein Video finden — weder yt-dlp "
            "noch der Browser wurden fündig. Möglich ist vieles: Anmeldung "
            "nötig, Regionssperre, oder der Player startet erst nach einem "
            "Klick, den die Seite verlangt.")

    def _cancel_video_loads(self):
        self.video_task.cancel()
        self.poster_task.cancel()

    # -- Video notfalls erst holen, dann abspielen --------------------------

    def page_of(self, url):
        """Auf welcher Seite stand diese Adresse? Leer bei Altbeständen."""
        if not url:
            return None
        for item in self.items:
            if item.get("url") == url:
                return item.get("page") or None
        return None

    def _bind_player(self, view, referer=None):
        """Gibt einem Player seine beiden Ladeaufgaben: ganze Datei und Standbild.

        Nötig, weil manche Server nicht direkt streamen lassen (Hotlink-Schutz).
        Dann holt `voll` die Datei über requests — mit `Referer` der Seite, von
        der das Video stammt —, und `kopf` zieht vorab nur den Anfang, damit
        wenigstens ein Standbild in der Fläche steht statt einer nackten
        Fehlermeldung. Ohne `referer` gilt die gescannte Adresse von oben.

        `referer` darf auch ein Aufruf sein — für einen Player, der nacheinander
        Videos von verschiedenen Seiten zeigt und dessen Herkunft deshalb erst
        beim Abruf feststeht.
        """
        voll = VideoFetchTask(self)
        kopf = VideoFetchTask(self)

        def referer_url(url=None):
            """Die Seite, auf der das Video stand — das prüft der Hotlink-Schutz.

            Bei Tiefe 2+ ist das nicht die eingegebene Startadresse, sondern
            die Unterseite. Deshalb zuerst die beim Treffer gemerkte Seite.
            """
            fest = referer() if callable(referer) else referer
            return (self.page_of(url) or fest
                    or self.url_input.text().strip() or None)

        def hole_ganz(url):
            view.begin_fetch(url)
            self.ctx.log(f"Video wird zwischengespeichert: {url}", "info")
            voll.start(url, referer=referer_url(url))

        def hole_kopf(url):
            kopf.start(url, referer=referer_url(url), max_bytes=POSTER_BYTES)

        def fortschritt(url, done, total):
            if not view.wants(url):
                return
            if total:
                view.show_status(f"Video wird geladen … {done / total * 100:.0f} %")
            else:
                view.show_status(f"Video wird geladen … {done / 1048576:.1f} MB")

        def fertig(url, path):
            if view.wants(url):
                view.set_source(url, autoplay=True, local_path=path)

        def schiefgegangen(url, message):
            if view.wants(url):
                view.show_status(f"Video nicht ladbar\n{message[:120]}")

        def standbild(url, path):
            if not view.wants(url):
                return
            view.load_poster(path)
            # Der Kopf der Datei kam mit `Referer` durch, gestreamt wurde sie
            # abgelehnt: damit ist der Hotlink-Schutz belegt, nicht geraten.
            view.confirm_hotlink()

        view.fallback_requested.connect(hole_ganz)
        view.poster_requested.connect(hole_kopf)
        voll.progress.connect(fortschritt)
        voll.loaded.connect(fertig)
        voll.error.connect(schiefgegangen)
        kopf.loaded.connect(standbild)
        # Klappt das Standbild nicht, bleibt es beim Hinweistext — kein Drama.
        return voll, kopf

    def _on_preview_loaded(self, url, data, content_type):
        if not self.selected_item or self.selected_item["url"] != url:
            return

        # Hinter einer .gif-Adresse steckt oft ein kurzes Video: Giphy, Imgur und
        # Reddit liefern längst MP4/WebM aus. Das gehört in den Player.
        if content_type.lower().startswith("video/"):
            self._play_data_as_video(url, data)
            return

        self._gif_bytes = QByteArray(data)
        self._gif_buffer = QBuffer(self._gif_bytes)
        self._gif_buffer.open(QIODevice.ReadOnly)

        # Nicht am Dateiende festmachen, sondern am Inhalt: animiert sind neben
        # GIF auch WebP-Dateien, und die heissen nun mal nicht .gif.
        leser = QImageReader(self._gif_buffer)
        animiert = leser.supportsAnimation() and leser.imageCount() != 1
        masse = leser.size()
        self._gif_buffer.seek(0)

        if animiert and self.image_view.set_movie(self._gif_buffer):
            if masse.isValid():
                self._update_size_badges(data, masse.width(), masse.height())
            else:
                self._update_size_badges(data)
            return

        pixmap = QPixmap()
        if pixmap.loadFromData(data):
            self.image_view.set_pixmap(pixmap)
            self._update_size_badges(data, pixmap.width(), pixmap.height())
            return

        # Weder Standbild noch Animation — dann ist es vermutlich doch ein Video.
        self._play_data_as_video(url, data)

    def _play_data_as_video(self, url, data):
        """Schon geladene Bytes im Player zeigen, statt sie zweimal zu holen."""
        item = self.selected_item
        try:
            pfad = video_cache_path(url)
            pfad.write_bytes(data)
        except OSError as e:
            self.image_view.clear(f"Format kann nicht angezeigt werden\n{e}")
            return
        self.ctx.log(f"{item['filename']}: kein Bild, sondern ein Video — Player übernimmt", "info")
        self._show_video_preview(item, local_path=str(pfad))

    def _update_size_badges(self, data, width=None, height=None):
        kb = len(data) / 1024
        size_text = f"{kb:.0f} KB" if kb < 1024 else f"{kb / 1024:.1f} MB"
        if width and height:
            self.badge_size.setText(f"{width}×{height} · {size_text}")
        else:
            self.badge_size.setText(size_text)

        item = self.selected_item
        if not item or not width:
            return
        s = self.ctx.settings
        gif = item["type"] == "gif"
        min_kb = s.get("min_gif_kb" if gif else "min_image_kb", 5)
        min_w = s.get("min_gif_width" if gif else "min_image_width", 50)
        min_h = s.get("min_gif_height" if gif else "min_image_height", 50)
        if kb < min_kb or width < min_w or height < min_h:
            self.badge_filter.setText("UNTER FILTERGRENZE")
            self.badge_filter.show()
        else:
            self.badge_filter.hide()

    def _on_preview_error(self, url, message):
        if self.selected_item and self.selected_item["url"] == url:
            self.image_view.clear(f"Vorschau nicht ladbar\n{message[:80]}")

    def _on_scale_changed(self, scale, is_fit):
        label = f"Einpassen · {scale * 100:.0f} %" if is_fit else f"{scale * 100:.0f} %"
        self.lbl_zoom.setText(label)

    # ------------------------------------------------------------------
    # Aktionen
    # ------------------------------------------------------------------

    def _on_live_toggled(self, an):
        self.ctx.settings["live_results"] = bool(an)
        save_settings(self.ctx.settings)
        self.btn_live._refresh_icon()

    def _on_spieler_toggled(self, an):
        """Teilen-Fassungen aus- oder wieder einblenden — ohne neuen Scan.

        Die Treffer bleiben stehen, es ändert sich nur, welche Zeilen sichtbar
        sind. Beim Einschalten fliegen die überholten Fassungen zugleich aus
        der Auswahl, sonst lägen sie nachher trotzdem im Ordner.
        """
        self._spieler_vorrang = bool(an)
        self.ctx.settings["spieler_vorrang"] = self._spieler_vorrang
        save_settings(self.ctx.settings)
        self.btn_spieler._refresh_icon()

        weg = self._teilen_ueberholt()
        self._apply_row_filter()
        if not weg:
            return
        self.ctx.log(
            f"{len(weg)} Teilen-Fassung(en) " +
            ("ausgeblendet — gezeigt wird die Fassung des Players"
             if an else "wieder eingeblendet"), "info")

    def _preview_site(self):
        url = self.url_input.text().strip()
        if url:
            self.ctx.open_in_browser(url, new_tab=True)

    def _open_in_browser(self):
        if not self.selected_item:
            self.ctx.toast("Zuerst eine Datei auswählen.", "warning")
            return
        self._open_item(self.selected_item)

    def _open_item(self, item):
        """Bilder in einem Browser-Tab, Videos im Qt-Player.

        Ein Browser-Tab wäre für Videos die falsche Adresse: dem eingebauten
        Chromium fehlen die proprietären Codecs, H.264/MP4 bliebe schwarz.
        """
        if item["type"] == "video":
            self._open_video_window(item)
            return
        self.ctx.render_html(webpages.media_page(item, self._colors),
                             item["filename"], new_tab=True)

    def uebernehmen(self, urls, quelle=""):
        """Adressen von aussen in die Trefferliste aufnehmen.

        Gedacht für den Browser: was dort im aufgebauten DOM steht, ist oft
        mehr als ein Scan wiederfindet — etwa auf einer Seite, die man von
        Hand durchgescrollt hat. Gefiltert wird trotzdem: was gesperrt ist
        oder nicht zu den gesuchten Arten gehört, gehört auch hier nicht rein,
        sonst hiessen dieselben Regeln an zwei Stellen Verschiedenes.
        """
        if not urls:
            return
        stand = self._wirksame_settings()
        erlaubt = blacklist_pruefer(stand)
        gesucht = gesuchte_arten(stand)

        frisch, gesperrt, falsche_art = [], 0, 0
        for url in urls:
            if not url or self._item_zu_url(url) is not None:
                continue
            if not erlaubt(url):
                gesperrt += 1
                continue
            ext, art, _q = medientypen.bestimme(url, standard_art="image")
            if webp_als_gif(stand) and ext == ".webp" and art == "image":
                art = "gif"
            if art not in gesucht:
                falsche_art += 1
                continue
            name = Path(urlparse(url).path).name or f"{art}{ext}"
            frisch.append({"url": url, "filename": name, "type": art, "ext": ext,
                           "source": "Browser", "page": quelle,
                           "id": len(self.items) + len(frisch)})

        if not frisch:
            self.ctx.toast("Nichts übernommen — alles schon da, gesperrt oder "
                           "nicht gesucht.", "warning")
            return

        self._live_aktiv = True        # sonst räumt der nächste Fund die Liste
        self.items.extend(frisch)
        self._items_ergaenzt(frisch)
        self.checked_ids.update(x["id"] for x in frisch)
        self._typ_mitzaehlen(frisch)
        self._invalidate_sizes()
        self._sichtbar += self._append_rows(frisch)
        self._set_empty_state(self._sichtbar)
        self._update_counts()
        self._masse_nachfordern(frisch, waehrend_scan=False)
        self.dimension_task.abschliessen(arbeiter=self._mess_arbeiter(False))

        meldung = f"{len(frisch)} Adressen übernommen"
        if gesperrt or falsche_art:
            meldung += f" ({gesperrt} gesperrt, {falsche_art} andere Art)"
        self.ctx.log(meldung, "info")
        self.ctx.toast(meldung, "success")

    def download_url(self, urls, quelle=""):
        """Einzelne Adressen sofort in den Zielordner laden."""
        urls = [u for u in (urls or []) if u]
        if not urls:
            return
        items = []
        for url in urls:
            ext, art, _q = medientypen.bestimme(url, standard_art="image")
            items.append({"url": url, "type": art, "ext": ext, "page": quelle,
                          "filename": Path(urlparse(url).path).name or f"{art}{ext}"})
        self.download_korb(items)

    def download_korb(self, eintraege):
        """Fertige Einträge herunterladen — aus dem Korb oder von einzeln.

        Eine Stelle für beide Wege: der Download braucht `id`, weil er darüber
        seinen Fortschritt zählt, und die zu vergeben ist Sache dessen, der den
        Auftrag erteilt — nicht dessen, der die Adressen gesammelt hat.
        """
        eintraege = [e for e in (eintraege or []) if e.get("url")]
        if not eintraege:
            return
        if self.download_task.is_running():
            self.ctx.toast("Es läuft schon ein Download.", "warning")
            return
        items = [dict(e, id=i) for i, e in enumerate(eintraege)]
        fenster = self._download_fenster_oeffnen(items)

        def los():
            self.ctx.set_busy(True)
            self.ctx.log(f"{len(items)} Datei(en) werden geladen …", "info")
            self.download_task.start(items, self.path_input.text().strip(),
                                     self.ctx.settings, self.proxy_pool,
                                     self._dublette_index())
            fenster.lauf_fortsetzen()

        self._helfer_bereit(items, los)

    def scan_url(self, url):
        """Eine Adresse von aussen in den Scanner übernehmen und loslegen.

        Gerufen aus dem Kontextmenü des eingebauten Browsers: wer beim Stöbern
        auf eine passende Seite stösst, soll sie nicht von Hand herüberkopieren
        müssen. Läuft schon ein Scan, wird er nicht unterbrochen — die Adresse
        steht dann bereit, mehr nicht.
        """
        if not url:
            return
        self.url_input.setText(url)
        if self.scan_task.is_running():
            self.ctx.toast("Adresse übernommen — es läuft noch ein Scan", "info")
            return
        self.start_scan()

    def open_video_url(self, url, page_url=""):
        """Ein Video von aussen abspielen — etwa aus dem Browser-Kontextmenü."""
        name = Path(urlparse(url).path).name or "Video"
        self._open_video_window({"url": url, "filename": name, "type": "video"},
                                referer=page_url or None)

    def open_video_seite(self, seite, referer=""):
        """Ein Video abspielen, von dem nur die Seite bekannt ist.

        Aus dem Browser, wenn der Player dort ein `blob:` abspielt: diese
        Adresse gilt ausserhalb der Seite nicht, und mitgelesen wurde auch
        nichts. Dann sucht yt-dlp — derselbe Weg wie in der Vorschau. Das
        Fenster geht sofort auf und sagt, dass gesucht wird; eine Wartezeit
        ohne Fenster sähe aus, als wäre der Klick verloren gegangen.

        Je Fenster eine eigene Suche: die Aufgabe meldet nur die jeweils
        letzte Anfrage, und ein zweites Fenster darf das erste nicht stumm
        stehen lassen.
        """
        if not seite:
            return
        name = Path(urlparse(seite).path).name or urlparse(seite).netloc or "Video"
        fenster = self._open_video_window(
            {"url": seite, "filename": name, "type": "video"},
            referer=referer or seite, abspielen=False)
        fenster.view.clear("Videoadresse wird gesucht …")
        suche = AdresseAufloesenTask(self)
        suche.log.connect(self.ctx.log)
        suche.gefunden.connect(self._on_fenster_adresse)
        suche.fehlgeschlagen.connect(self._on_fenster_adresse_fehlt)
        self._fenster_suchen[suche] = fenster
        suche.start(seite, referer=referer or None)

    def _fenster_zur_suche(self):
        """Das Fenster, für das die meldende Suche lief — sofern es noch offen ist."""
        suche = self.sender()
        fenster = self._fenster_suchen.pop(suche, None)
        suche.deleteLater()
        if fenster is None or not any(w is fenster for w in self._video_windows):
            return None
        return fenster

    def _on_fenster_adresse(self, _seite, spielbar):
        fenster = self._fenster_zur_suche()
        if fenster is not None:
            fenster.play(spielbar)

    def _on_fenster_adresse_fehlt(self, _seite):
        fenster = self._fenster_zur_suche()
        if fenster is not None:
            fenster.view.clear(
                "Auf dieser Seite liess sich kein Video finden — weder yt-dlp "
                "noch der Browser wurden fündig.")

    def _open_video_window(self, item, referer=None, abspielen=True):
        window = VideoWindow(item["filename"], item["url"], self._colors)
        # Notweg und Standbild auch im Fenster; der Referer entscheidet bei
        # Hotlink-Schutz darüber, ob der Server die Datei überhaupt herausgibt.
        self._bind_player(window.view, referer=referer)
        window.setAttribute(Qt.WA_DeleteOnClose)
        window.destroyed.connect(lambda _=None, w=window: self._forget_video_window(w))
        self._video_windows.append(window)

        if not abspielen:
            window.show()
            return window

        # Läuft dasselbe Video gerade in der Vorschau, wird es übergeben statt
        # verdoppelt: die Vorschau hält an, das Fenster macht an der Stelle
        # weiter — samt schon geholter Datei.
        stelle, lokal = 0, None
        if self._preview_shows(item):
            stelle = self.video_view.current_position()
            lokal = self.video_view.local_path()
            self.video_view.pause()
            self.ctx.toast("Wiedergabe ins eigene Fenster übernommen", "info")

        window.show()
        window.play(item["url"], local_path=lokal, start_ms=stelle)
        return window

    def vorschau_zeigen(self, eintrag):
        """Einen Korb-Eintrag im kleinen Vorschaufenster zeigen.

        Das Fenster gibt es nur einmal: ein weiterer Aufruf wechselt den Inhalt
        und holt es nach vorn, statt ein zweites danebenzustellen. Den Notweg
        für Videos hinter Hotlink-Schutz bekommt es von hier — mit der Seite
        des *gerade gezeigten* Eintrags als Referer, nicht mit der des ersten.
        """
        if not eintrag or not eintrag.get("url"):
            return
        fenster = self._vorschau
        if fenster is None:
            fenster = VorschauWindow(self._colors)
            self._bind_player(fenster.video_view, referer=fenster.seite)
            fenster.setAttribute(Qt.WA_DeleteOnClose)
            fenster.destroyed.connect(lambda _=None, w=fenster: self._vorschau_weg(w))
            # In der Liste der Videofenster bekommt es Farbwechsel und das
            # Schliessen beim Beenden mit, ohne eigene Buchführung.
            self._video_windows.append(fenster)
            self._vorschau = fenster
        if eintrag.get("type") == "video":
            self.video_view.pause()     # sonst liefe der Ton zweimal
        fenster.zeigen(eintrag)
        fenster.show()
        fenster.raise_()
        fenster.activateWindow()

    def _vorschau_weg(self, fenster):
        self._forget_video_window(fenster)
        if self._vorschau is fenster:
            self._vorschau = None

    def _preview_shows(self, item):
        """Zeigt die Vorschau gerade genau dieses Video?"""
        return bool(self.selected_item
                    and self.selected_item["url"] == item["url"]
                    and self.preview_stack.currentIndex() == 1)

    def _forget_video_window(self, window):
        # Vergleich über `is` — das C++-Objekt ist zu diesem Zeitpunkt schon weg,
        # `==` würde darauf zugreifen wollen.
        self._video_windows = [w for w in self._video_windows if w is not window]

    def _open_url_in_browser(self):
        if not self.selected_item:
            self.ctx.toast("Zuerst eine Datei auswählen.", "warning")
            return
        self.ctx.open_in_browser(self.selected_item["url"], new_tab=True)

    def _copy_url(self):
        if self.selected_item:
            QGuiApplication.clipboard().setText(self.selected_item["url"])
            self.ctx.toast("URL kopiert", "success")

    def _browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Zielordner wählen", self.path_input.text())
        if folder:
            self.path_input.setText(folder)
            self._zielordner_merken()

    def _zielordner_merken(self):
        """Den Zielordner in der Konfiguration ablegen, damit er den Neustart übersteht."""
        ordner = self.path_input.text().strip()
        if not ordner or ordner == self.ctx.settings.get("download_dir"):
            return
        self.ctx.settings["download_dir"] = ordner
        save_settings(self.ctx.settings)

    def _open_folder(self):
        path = Path(self.path_input.text().strip())
        try:
            path.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as e:
            self.ctx.toast(f"Ordner nicht erreichbar: {e}", "error")

    # ------------------------------------------------------------------
    # Kontextmenü & Blacklist
    # ------------------------------------------------------------------

    def _show_context_menu(self, pos, ansicht=None):
        ansicht = ansicht or self.table
        selected = self._selected_items()
        if not selected:
            return

        c = self._colors or {}
        muted = c.get("text_muted", "#8b99ad")
        menu = QMenu(self)

        if len(selected) == 1:
            item = selected[0]
            domain = urlparse(item["url"]).netloc
            if item["type"] == "video":
                menu.addAction(icons.icon("play", muted, 15), "Video im Player öffnen",
                               lambda: self._open_item(item))
                # Nicht jede Videoadresse lässt sich abspielen — hinter einem
                # JSON-Fund steckt oft eine Seite oder ein Stream, mit dem der
                # Player nichts anfangen kann. Dann hilft der Browser.
                menu.addAction(icons.icon("globe", muted, 15), "Adresse im Browser öffnen",
                               lambda: self.ctx.open_in_browser(item["url"], new_tab=True))
            else:
                menu.addAction(icons.icon("globe", muted, 15), "Im eingebauten Browser öffnen",
                               lambda: self._open_item(item))
            menu.addAction(icons.icon("copy", muted, 15), "URL kopieren",
                           lambda: (QGuiApplication.clipboard().setText(item["url"]),
                                    self.ctx.toast("URL kopiert", "success")))

            # Auflösung dieser Zeile in den Filter holen. So muss das Menü oben
            # nicht alle hundert gefundenen Grössen anbieten — nur die, die
            # hier wirklich jemanden interessieren.
            if item["type"] in self.size_filter and _size_key(item) != UNBEKANNT:
                masse = _size_key(item)
                menu.addSeparator()
                menu.addAction(icons.icon("filter", muted, 15),
                               f"Nur Auflösung {masse} zeigen",
                               lambda: self._add_size_to_filter(item, allein=True))
                menu.addAction(icons.icon("plus", muted, 15),
                               f"Auflösung {masse} zum Filter hinzufügen",
                               lambda: self._add_size_to_filter(item))

            if item.get("type") == "video":
                self._abschnitt_menue(menu, [item])

            menu.addSeparator()
            self._sperr_menue(menu, f"Domain sperren  ({domain})", [f"*{domain}*"])
            self._sperr_menue(menu, f"Dateiname sperren  ({item['filename']})",
                              [f"*{item['filename']}*"])
            self._sperr_menue(menu, "Genau diese URL sperren", [item["url"]])
            menu.addSeparator()
            menu.addAction(icons.icon("trash", muted, 15), "Aus Liste entfernen",
                           lambda: self._remove(selected))
        else:
            n = len(selected)
            menu.addAction(icons.icon("check-square", muted, 15), f"{n} anhaken",
                           lambda: self._set_checked(selected, True))
            menu.addAction(icons.icon("square", muted, 15), f"{n} abwählen",
                           lambda: self._set_checked(selected, False))
            videos = [x for x in selected if x.get("type") == "video"]
            if videos:
                self._abschnitt_menue(menu, videos)

            menu.addSeparator()
            self._sperr_menue(menu, f"{n} Dateinamen sperren",
                              [f"*{x['filename']}*" for x in selected])
            self._sperr_menue(menu, "Domains sperren",
                              [f"*{urlparse(x['url']).netloc}*"
                               for x in selected if urlparse(x["url"]).netloc])
            self._sperr_menue(menu, f"{n} URLs sperren", [x["url"] for x in selected])
            menu.addSeparator()
            menu.addAction(icons.icon("trash", muted, 15), f"{n} aus Liste entfernen",
                           lambda: self._remove(selected))

        menu.exec(ansicht.viewport().mapToGlobal(pos))

    def _set_checked(self, items, state):
        for item in items:
            if state:
                self.checked_ids.add(item["id"])
            else:
                self.checked_ids.discard(item["id"])
        self._refresh_checkmarks()
        self.ctx.update_action_button()

    def _remove(self, items):
        ids = {x["id"] for x in items}
        self.items = [x for x in self.items if x["id"] not in ids]
        self.checked_ids -= ids
        self._typ_zaehler_neu()
        self._items_geaendert()
        self._invalidate_sizes()
        self._populate_table()
        self._update_counts()
        self.ctx.update_action_button()

    def _abschnitt_menue(self, menu, videos):
        """„Nur den Anfang laden" — für lange Videos, die man erst sichten will."""
        muted = (self._colors or {}).get("text_muted", "#8b99ad")
        unter = menu.addMenu(icons.icon("scissors", muted, 15),
                             "Nur den Anfang laden"
                             + (f"  ({len(videos)} Videos)" if len(videos) > 1 else ""))
        for sekunden, text in ((15, "erste 15 Sekunden"),
                               (30, "erste 30 Sekunden"),
                               (60, "erste Minute")):
            unter.addAction(icons.icon("scissors", muted, 15), text,
                            lambda s=sekunden: self._abschnitt_setzen(videos, s))
        if any(v.get("abschnitt") for v in videos):
            unter.addSeparator()
            unter.addAction(icons.icon("rotate-ccw", muted, 15),
                            "Begrenzung aufheben",
                            lambda: self._abschnitt_loeschen(videos))

    def _abschnitt_loeschen(self, videos):
        weg = 0
        for item in videos:
            if item.pop("abschnitt", None) is not None:
                # `stream` bleibt gesetzt, wo es von Anfang an über yt-dlp lief —
                # nur die künstliche Markierung wird zurückgenommen. Das gilt
                # für beide Herkünfte: ein Manifest („Stream") ebenso wie eine
                # Videoseite („Seite"). Bei letzterer stünde sonst wieder ein
                # HTTP-Abruf an, der nur HTML brächte.
                if item.get("source") not in ("Stream", "Seite"):
                    item["stream"] = False
                weg += 1
        if weg:
            self.ctx.toast(f"Begrenzung bei {weg} Video(s) aufgehoben", "info")

    def _sperr_menue(self, menu, text, muster):
        """Ein Sperr-Eintrag, aufgefächert nach Reichweite.

        Als Untermenü statt als Rückfrage: ein Dialog bei jedem Sperren wäre
        lästig, und ein einzelner Knopf war das Problem — er machte jede Sperre
        stillschweigend zu einer dauerhaften. So steht die Tragweite an der
        Stelle, an der man sie wählt.
        """
        muster = [m for m in muster if m]
        if not muster:
            return
        muted = (self._colors or {}).get("text_muted", "#8b99ad")
        unter = menu.addMenu(icons.icon("slash", muted, 15), text)

        unter.addAction(icons.icon("slash", muted, 15), "… dauerhaft",
                        lambda: self._blacklist(muster, "dauerhaft"))
        wirt = seiten_schluessel(self.url_input.text().strip())
        if wirt:
            unter.addAction(icons.icon("globe", muted, 15), f"… nur auf {wirt}",
                            lambda: self._blacklist(muster, "seite"))
        unter.addAction(icons.icon("clock", muted, 15), "… nur in diesem Scan",
                        lambda: self._blacklist(muster, "scan"))

    def _blacklist(self, patterns, reichweite="dauerhaft"):
        if reichweite == "scan":
            return self._sperren_sitzung(patterns)
        if reichweite == "seite":
            return self._sperren_seite(patterns)

        current = self.ctx.settings.get("blacklisted_patterns", [])
        # Wann und wobei ein Muster entstand, steht daneben. Ohne das lässt sich
        # später nicht mehr sagen, ob ein Eintrag von gestern stammt oder vor
        # einem halben Jahr im Ärger gesetzt wurde — und genau diese Frage
        # stellt sich, wenn ein Scan plötzlich nichts mehr findet.
        meta = dict(self.ctx.settings.get(META_SCHLUESSEL) or {})
        jetzt = time.time()
        seite = self.url_input.text().strip()
        added = 0
        for p in patterns:
            if p and p not in current:
                current.append(p)
                meta[p] = {"zeit": jetzt, "seite": seite}
                added += 1
        self.ctx.settings["blacklisted_patterns"] = current
        self.ctx.settings[META_SCHLUESSEL] = meta
        save_settings(self.ctx.settings)
        self._scan_muster_nachziehen()
        self._refilter()
        # Der Zwischenspeicher wird nebenher ausgemistet und meldet sich selbst,
        # wenn er durch ist — die Liste hier steht sofort richtig da.
        self.purge_cache()
        self.ctx.toast(f"{added} Sperrmuster ergänzt", "success")

    def _sperren_sitzung(self, patterns):
        """Nur für den laufenden Scan — wird nirgends abgelegt."""
        neu = [p for p in patterns if p and p not in self._sitzungs_muster]
        if not neu:
            return
        self._sitzungs_muster.extend(neu)
        self._scan_muster_nachziehen()
        self._refilter()
        # Kein `purge_cache`: was nur diesen Lauf betrifft, darf den gemerkten
        # Stand nicht anfassen.
        self.ctx.log(f"{len(neu)} Muster gelten für diesen Scan "
                     f"({len(self._sitzungs_muster)} insgesamt) — beim nächsten "
                     "Scan sind sie wieder weg", "info")
        self.ctx.toast(f"{len(neu)} Muster nur für diesen Scan", "success")

    def _sperren_seite(self, patterns):
        """Nur auf dieser Seite — bleibt, gilt aber nirgends sonst."""
        wirt = seiten_schluessel(self.url_input.text().strip())
        if not wirt:
            self.ctx.toast("Ohne Adresse lässt sich keine Seite zuordnen.", "warning")
            return
        alle = dict(self.ctx.settings.get(SEITEN_SCHLUESSEL) or {})
        liste = list(alle.get(wirt) or [])
        neu = [p for p in patterns if p and p not in liste]
        if not neu:
            return
        alle[wirt] = liste + neu
        self.ctx.settings[SEITEN_SCHLUESSEL] = alle
        save_settings(self.ctx.settings)
        self._scan_muster_nachziehen()
        self._refilter()
        self.ctx.log(f"{len(neu)} Muster gelten nur auf {wirt} — nachzusehen "
                     "unter Einstellungen → Blacklist", "info")
        self.ctx.toast(f"{len(neu)} Muster nur für {wirt}", "success")

    # Die Einstellungen, von denen die Sperrprüfung abhängt.
    FILTER_KEYS = ("blacklisted_patterns", "filter_junk_icons",
                   "filter_custom_names", "custom_filter_names", "filter_svg")

    def _filter_signatur(self):
        werte = []
        for schluessel in self.FILTER_KEYS:
            wert = self.ctx.settings.get(schluessel)
            werte.append(tuple(wert) if isinstance(wert, list) else bool(wert))
        return tuple(werte)

    def purge_cache(self, nur_bei_aenderung=False):
        """Gesperrte Adressen auch aus dem Zwischenspeicher werfen.

        Ohne das lebt ein gesperrter Treffer dort weiter und taucht beim
        nächsten Aufruf derselben Seite wieder auf.

        `nur_bei_aenderung` überspringt den Durchgang, wenn sich an den
        Filtern nichts geändert hat — wer nur das Farbschema umstellt, soll
        nicht auf einen Durchlauf über zehntausende Adressen warten.

        **Läuft nebenher.** Das Suchen dauert bei gefülltem Speicher Sekunden,
        und im Zeichen-Thread stand das Fenster so lange still — nach einem
        Klick auf „Sperren" war das gemessene zwei Sekunden. Gesucht wird
        deshalb in einem eigenen Faden; zurück in die Oberfläche kommt nur die
        fertige Menge, und das Entfernen selbst ist dann eine Sache von
        Millisekunden. Gemeldet wird, sobald es durch ist.
        """
        signatur = self._filter_signatur()
        if nur_bei_aenderung and signatur == self._letzte_filter_signatur:
            return
        self._letzte_filter_signatur = signatur

        # Nur einer zur Zeit: zwei Durchgänge nebeneinander suchen dasselbe.
        # Der zweite käme ohnehin zu spät — der erste räumt schon nach den
        # neuen Mustern, weil er die Einstellungen erst beim Start abliest.
        if self._putz_laeuft:
            return
        self._putz_laeuft = True

        # Ausdrücklich die *Grund*einstellungen, nicht die wirksamen: was nur
        # für diesen Lauf oder diese eine Seite gesperrt ist, darf nichts
        # dauerhaft aus dem Speicher werfen. Sonst wäre „nur dieser Scan" in
        # seiner Wirkung endgültig — genau das Gegenteil dessen, was dabeisteht.
        pruefer = blacklist_pruefer(self.ctx.settings)

        def arbeit():
            try:
                gesperrt = self.ctx.media_cache.gesperrte_finden(pruefer)
            except Exception:
                gesperrt = set()
            self.cache_geputzt.emit(gesperrt)

        threading.Thread(target=arbeit, name="cache-putz", daemon=True).start()

    def _on_cache_geputzt(self, gesperrt):
        """Zurück im Zeichen-Thread: die gefundene Menge anwenden."""
        self._putz_laeuft = False
        if not gesperrt:
            return
        # Statt jede Adresse erneut gegen alle Muster zu halten, genügt jetzt
        # ein Blick in die Menge — daher ist dieser Teil im Zeichen-Thread
        # unbedenklich.
        geputzt = self.ctx.media_cache.bereinigen(lambda url: url not in gesperrt)
        if geputzt["items"] or geputzt["masse"]:
            self.ctx.media_cache.speichern()
            self.ctx.log(
                f"Zwischenspeicher bereinigt: {geputzt['items']} Treffer, "
                f"{geputzt['masse']} Auflösungen, {geputzt['seiten']} Seiten "
                "ganz entfernt", "info")

    def _refilter(self):
        # Dieselbe Prüfung wie im Scan — sonst verschwindet hier etwas anderes
        # als beim nächsten Durchlauf.
        erlaubt = blacklist_pruefer(self._wirksame_settings())
        kept = [x for x in self.items if erlaubt(x["url"])]
        removed = len(self.items) - len(kept)
        self.items = kept
        self.checked_ids &= {x["id"] for x in self.items}
        self._typ_zaehler_neu()
        self._items_geaendert()
        self._invalidate_sizes()
        self._populate_table()
        self._update_counts()
        self.ctx.update_action_button()
        if removed:
            self.ctx.log(f"{removed} Einträge durch Blacklist entfernt", "info")

    # ------------------------------------------------------------------

    def apply_palette(self, c):
        self._colors = c
        self.kacheln.apply_palette(c)
        self._populate_table()
        for window in self._video_windows:
            window.apply_palette(c)
        if self._dl_fenster is not None:
            self._dl_fenster.apply_palette(c)

    def pause_media(self):
        """Beim Verlassen der Seite läuft kein Ton weiter."""
        self.video_view.pause()

    def shutdown(self):
        """Wiedergabe beenden, bevor die App zumacht."""
        self._cancel_video_loads()
        for window in list(self._video_windows):
            window.close()
        if self._dl_fenster is not None:
            self._dl_fenster.close()
        self.kacheln.schliessen()
        self.video_view.shutdown()
