"""Seite „Browser · Verlauf" — Einstellungen, Verlauf, Downloads, Daten löschen.

Früher ein modaler Dialog, jetzt eine Seite im Seiten-Stack: ein Klick auf
einen Verlaufseintrag öffnet ihn direkt als Tab, statt erst ein Fenster
schliessen zu müssen.
"""

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHeaderView,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QWidget,
)

from core import save_settings
from core.browser_data import SEARCH_ENGINES, format_time, time_ranges

from .theme import SP_2, SP_3, SP_4
from .widgets import Badge, Button, Card, EmptyState, Label, hbox, vbox


class BrowserDataPage(QWidget):
    """Seite mit drei Reitern — Einstellungen, Verlauf, Downloads.

    Früher ein modaler Dialog. Als Seite lässt sich der Verlauf durchsehen,
    während nebenan noch etwas lädt, und ein Treffer öffnet direkt einen Tab,
    statt erst ein Fenster schliessen zu müssen.
    """

    applied = Signal(dict)
    data_cleared = Signal(str)     # Beschreibung für den Toast
    open_url = Signal(str)         # Verlaufseintrag im Browser öffnen

    def __init__(self, ctx, history, downloads, profile, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.settings = dict(ctx.settings)
        self._colors = ctx.colors
        self.history = history
        self.downloads = downloads
        self.profile = profile

        self._build()
        self.reload_history()
        self.reload_downloads()

    def zeige_reiter(self, index):
        self.tabs.setCurrentIndex(index)

    def reload(self):
        """Vor dem Anzeigen den aktuellen Stand holen."""
        self.settings = dict(self.ctx.settings)
        self._load_settings()
        self.reload_history()
        self.reload_downloads()

    # ------------------------------------------------------------------

    def _build(self):
        root = vbox(self, spacing=SP_3)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        # Gleiche Reiter wie in den Einstellungen: Text mit Unterstreichung.
        # Die Pillen-Optik bleibt der Tableiste des Browsers.
        self.tabs.setObjectName("textTabPane")
        self.tabs.tabBar().setObjectName("textTabs")
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setCursor(Qt.PointingHandCursor)
        self.tabs.addTab(self._tab_settings(), "Settings")
        self.tabs.addTab(self._tab_history(), "History")
        self.tabs.addTab(self._tab_downloads(), "Downloads")
        self.tabs.currentChanged.connect(self._reiter_gewechselt)
        root.addWidget(self.tabs, 1)

        buttons = hbox(spacing=SP_2)
        buttons.addStretch(1)
        self.lbl_status = Label("", role="hint")
        buttons.addWidget(self.lbl_status)
        self.btn_apply = Button("Apply", "check", variant="primary", on_click=self._apply)
        buttons.addWidget(self.btn_apply)
        root.addLayout(buttons)

    def _reiter_gewechselt(self, index):
        # „Übernehmen" gilt nur für den Einstellungs-Reiter. Verlauf und
        # Downloads wirken sofort — dort wäre der Knopf eine leere Geste.
        self.btn_apply.setVisible(index == 0)
        self.lbl_status.clear()

    # -- Reiter: Einstellungen -------------------------------------------

    def _tab_settings(self):
        page = QWidget()
        lay = vbox(page, margins=(0, SP_3, 0, 0), spacing=SP_3)

        # Allgemein
        general = Card("Startup & search", padding=SP_4, spacing=SP_3)
        row = hbox(spacing=SP_3)
        row.addWidget(Label("Search engine"), 1)
        self.cmb_search = QComboBox()
        for key, (label, _tpl) in SEARCH_ENGINES.items():
            self.cmb_search.addItem(label, key)
        idx = self.cmb_search.findData(self.settings.get("search_engine", "duckduckgo"))
        self.cmb_search.setCurrentIndex(max(0, idx))
        self.cmb_search.setFixedWidth(220)
        row.addWidget(self.cmb_search)
        general.add_layout(row)

        row2 = hbox(spacing=SP_3)
        row2.addWidget(Label("Home page"), 1)
        self.txt_home = QLineEdit(self.settings.get("browser_home", ""))
        self.txt_home.setPlaceholderText("empty = built-in home page")
        self.txt_home.setFixedWidth(360)
        row2.addWidget(self.txt_home)
        general.add_layout(row2)
        lay.addWidget(general)

        # Datenschutz
        privacy = Card("Privacy & content", padding=SP_4, spacing=SP_2)
        self.chk_history = QCheckBox("Save history")
        self.chk_history.setChecked(self.settings.get("history_enabled", True))
        self.chk_js = QCheckBox("Allow JavaScript")
        self.chk_js.setChecked(self.settings.get("js_enabled", True))
        self.chk_images = QCheckBox("Load images")
        self.chk_images.setChecked(self.settings.get("images_enabled", True))
        self.chk_dnt = QCheckBox("Send “Do Not Track”")
        self.chk_dnt.setChecked(self.settings.get("do_not_track", True))
        self.chk_thirdparty = QCheckBox("Block third-party cookies")
        self.chk_thirdparty.setChecked(self.settings.get("block_third_party_cookies", False))
        self.chk_nocookies = QCheckBox("Don't save any cookies (session ends when the app closes)")
        self.chk_nocookies.setChecked(self.settings.get("no_persistent_cookies", False))
        for w in (self.chk_history, self.chk_js, self.chk_images, self.chk_dnt,
                  self.chk_thirdparty, self.chk_nocookies):
            privacy.add(w)
        lay.addWidget(privacy)

        # Daten löschen
        clear = Card("Clear browsing data", padding=SP_4, spacing=SP_3)
        range_row = hbox(spacing=SP_3)
        range_row.addWidget(Label("Time range"), 1)
        self.cmb_range = QComboBox()
        for label, since in time_ranges():
            self.cmb_range.addItem(label, since)
        self.cmb_range.setCurrentIndex(self.cmb_range.count() - 1)
        self.cmb_range.setFixedWidth(220)
        range_row.addWidget(self.cmb_range)
        clear.add_layout(range_row)

        self.chk_clear_history = QCheckBox("History")
        self.chk_clear_history.setChecked(True)
        self.chk_clear_cookies = QCheckBox("Cookies and site data  (signs you out of most sites)")
        self.chk_clear_cookies.setChecked(True)
        self.chk_clear_cache = QCheckBox("Cached images and files")
        self.chk_clear_cache.setChecked(True)
        self.chk_clear_downloads = QCheckBox("Download list  (the files themselves are kept)")
        self.chk_clear_visited = QCheckBox("Visited links (highlighting)")
        for w in (self.chk_clear_history, self.chk_clear_cookies, self.chk_clear_cache,
                  self.chk_clear_downloads, self.chk_clear_visited):
            clear.add(w)

        action = hbox(spacing=SP_2)
        self.lbl_clear_result = Label("", role="hint")
        action.addWidget(self.lbl_clear_result)
        action.addStretch(1)
        action.addWidget(Button("Clear now", "trash", variant="danger",
                                on_click=self._clear_data))
        clear.add_layout(action)
        lay.addWidget(clear)

        lay.addStretch(1)
        return page

    # -- Reiter: Verlauf ---------------------------------------------------

    def _tab_history(self):
        page = QWidget()
        lay = vbox(page, margins=(0, SP_3, 0, 0), spacing=SP_3)

        top = hbox(spacing=SP_2)
        self.txt_history_search = QLineEdit()
        self.txt_history_search.setPlaceholderText("Search history …")
        self.txt_history_search.setClearButtonEnabled(True)
        self.txt_history_search.textChanged.connect(self.reload_history)
        top.addWidget(self.txt_history_search, 1)
        self.badge_history = Badge("0 entries", "neutral")
        top.addWidget(self.badge_history)
        top.addWidget(Button("Remove selected", "trash", on_click=self._remove_history))
        lay.addLayout(top)

        self.tbl_history = QTableWidget(0, 3)
        self.tbl_history.setHorizontalHeaderLabels(["Title", "Address", "Time"])
        self._prep_table(self.tbl_history)
        self.tbl_history.doubleClicked.connect(self._open_history_entry)
        header = self.tbl_history.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        self.tbl_history.setColumnWidth(1, 320)
        self.tbl_history.setColumnWidth(2, 150)

        self.empty_history = EmptyState("clock", "No history yet",
                                        "Pages you visit will appear here.")
        lay.addWidget(self.tbl_history, 1)
        lay.addWidget(self.empty_history, 1)
        return page

    # -- Reiter: Downloads --------------------------------------------------

    def _tab_downloads(self):
        page = QWidget()
        lay = vbox(page, margins=(0, SP_3, 0, 0), spacing=SP_3)

        top = hbox(spacing=SP_2)
        self.badge_downloads = Badge("0 Downloads", "neutral")
        top.addWidget(self.badge_downloads)
        top.addStretch(1)
        top.addWidget(Button("Open folder", "folder", on_click=self._open_download_folder))
        top.addWidget(Button("Clear list", "trash", on_click=self._clear_downloads))
        lay.addLayout(top)

        self.tbl_downloads = QTableWidget(0, 4)
        self.tbl_downloads.setHorizontalHeaderLabels(["File", "Status", "Size", "Time"])
        self._prep_table(self.tbl_downloads)
        self.tbl_downloads.doubleClicked.connect(self._open_download)
        header = self.tbl_downloads.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, width in ((1, 120), (2, 110), (3, 150)):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
            self.tbl_downloads.setColumnWidth(col, width)

        self.empty_downloads = EmptyState("download", "No downloads yet",
                                          "Files you download in the browser will appear here.")
        lay.addWidget(self.tbl_downloads, 1)
        lay.addWidget(self.empty_downloads, 1)
        return page

    @staticmethod
    def _prep_table(table):
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(30)
        table.horizontalHeader().setStretchLastSection(False)

    # ------------------------------------------------------------------

    def reload_history(self):
        entries = self.history.search(self.txt_history_search.text()) if self.history else []
        self.tbl_history.setRowCount(0)
        for entry in entries[:2000]:
            row = self.tbl_history.rowCount()
            self.tbl_history.insertRow(row)
            title = QTableWidgetItem(entry.get("title") or entry.get("url", ""))
            title.setData(Qt.UserRole, entry.get("url"))
            self.tbl_history.setItem(row, 0, title)
            self.tbl_history.setItem(row, 1, QTableWidgetItem(entry.get("url", "")))
            self.tbl_history.setItem(row, 2, QTableWidgetItem(format_time(entry.get("time", 0))))

        has = bool(entries)
        self.tbl_history.setVisible(has)
        self.empty_history.setVisible(not has)
        self.badge_history.setText(f"{len(entries)} entries")

    def reload_downloads(self):
        entries = self.downloads.entries if self.downloads else []
        self.tbl_downloads.setRowCount(0)
        for entry in entries:
            row = self.tbl_downloads.rowCount()
            self.tbl_downloads.insertRow(row)
            name = QTableWidgetItem(entry.get("name", ""))
            name.setData(Qt.UserRole, entry.get("path"))
            name.setToolTip(entry.get("url", ""))
            self.tbl_downloads.setItem(row, 0, name)
            # Gespeichert wird der Zustand auf Deutsch (ältere Einträge auch);
            # angezeigt wird er auf Englisch.
            zustand = entry.get("state", "")
            zustand = {"läuft": "downloading", "fertig": "done",
                       "abgebrochen": "cancelled"}.get(zustand, zustand)
            self.tbl_downloads.setItem(row, 1, QTableWidgetItem(zustand))
            size = entry.get("size") or 0
            size_text = f"{size / 1024:.0f} KB" if size < 1024 * 1024 else f"{size / 1048576:.1f} MB"
            self.tbl_downloads.setItem(row, 2, QTableWidgetItem(size_text if size else "—"))
            self.tbl_downloads.setItem(row, 3, QTableWidgetItem(format_time(entry.get("time", 0))))

        has = bool(entries)
        self.tbl_downloads.setVisible(has)
        self.empty_downloads.setVisible(not has)
        self.badge_downloads.setText(f"{len(entries)} Downloads")

    # ------------------------------------------------------------------

    def _open_history_entry(self, index):
        item = self.tbl_history.item(index.row(), 0)
        if item and item.data(Qt.UserRole):
            # Eigenes Signal statt des früheren „__open_url"-Schlüssels im
            # Einstellungs-Wörterbuch: das war ein Kanal für etwas, das keine
            # Einstellung ist.
            self.open_url.emit(item.data(Qt.UserRole))

    def _remove_history(self):
        urls = []
        for index in self.tbl_history.selectionModel().selectedRows():
            item = self.tbl_history.item(index.row(), 0)
            if item:
                urls.append(item.data(Qt.UserRole))
        if urls and self.history:
            self.history.remove(urls)
            self.reload_history()

    def _open_download(self, index):
        item = self.tbl_downloads.item(index.row(), 0)
        path = Path(item.data(Qt.UserRole)) if item and item.data(Qt.UserRole) else None
        if path and path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _open_download_folder(self):
        folder = Path(self.settings.get("download_dir") or (Path.home() / "Downloads"))
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(folder)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception:
            pass

    def _clear_downloads(self):
        if self.downloads:
            self.downloads.clear()
            self.reload_downloads()

    # ------------------------------------------------------------------

    def _clear_data(self):
        since = self.cmb_range.currentData()
        done = []

        if self.chk_clear_history.isChecked() and self.history:
            before = len(self.history.entries)
            self.history.clear(since)
            done.append(f"History ({before - len(self.history.entries)})")
            self.reload_history()

        if self.chk_clear_cookies.isChecked() and self.profile:
            store = self.profile.cookieStore()
            if store:
                store.deleteAllCookies()
            done.append("Cookies")

        if self.chk_clear_cache.isChecked() and self.profile:
            self.profile.clearHttpCache()
            done.append("Cache")

        if self.chk_clear_visited.isChecked() and self.profile:
            self.profile.clearAllVisitedLinks()
            done.append("visited links")

        if self.chk_clear_downloads.isChecked() and self.downloads:
            self.downloads.clear()
            done.append("download list")
            self.reload_downloads()

        text = ", ".join(done) if done else "nothing selected"
        self.lbl_clear_result.setText(f"Cleared: {text}")
        self.data_cleared.emit(text)

    # ------------------------------------------------------------------

    def _apply(self):
        s = self.settings
        s["search_engine"] = self.cmb_search.currentData()
        s["browser_home"] = self.txt_home.text().strip()
        s["history_enabled"] = self.chk_history.isChecked()
        s["js_enabled"] = self.chk_js.isChecked()
        s["images_enabled"] = self.chk_images.isChecked()
        s["do_not_track"] = self.chk_dnt.isChecked()
        s["block_third_party_cookies"] = self.chk_thirdparty.isChecked()
        s["no_persistent_cookies"] = self.chk_nocookies.isChecked()

        save_settings(s)
        self.applied.emit(s)
        self.lbl_status.setText("Applied.")

    def _load_settings(self):
        """Regler auf den gespeicherten Stand zurückstellen."""
        s = self.settings
        index = self.cmb_search.findData(s.get("search_engine", "duckduckgo"))
        self.cmb_search.setCurrentIndex(max(0, index))
        self.txt_home.setText(s.get("browser_home", ""))
        self.chk_history.setChecked(s.get("history_enabled", True))
        self.chk_js.setChecked(s.get("js_enabled", True))
        self.chk_images.setChecked(s.get("images_enabled", True))
        self.chk_dnt.setChecked(s.get("do_not_track", True))
        self.chk_thirdparty.setChecked(s.get("block_third_party_cookies", False))
        self.chk_nocookies.setChecked(s.get("no_persistent_cookies", False))
        self.lbl_status.clear()

    def apply_palette(self, colors):
        self._colors = colors
