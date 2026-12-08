"""Der MCP-Reiter: Server ein-/ausschalten und Freigaben erteilen.

Leitgedanke: der Server ist aus, und keine Gruppe ist vorausgewählt. Wer ihn
einschaltet, entscheidet Zeile für Zeile, was ein verbundener Client darf —
jeweils mit einem Satz dazu, was das Werkzeug tut, und einem zweiten dazu,
was dabei schiefgehen kann.
"""

import time

from PySide6.QtCore import Q_ARG, QMetaObject, Qt, QTimer, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFrame,
    QHeaderView,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from core import save_settings
from core.mcp_server import McpServer, new_token, port_frei
from core.mcp_tools import GROUPS, LEVEL_ACT, LEVEL_WRITE, tool_count, tools_for

from . import icons
from .theme import SP_2, SP_3, SP_4, SP_5
from .widgets import Badge, Button, Card, IconButton, Label, Switch, hbox, vbox

LOG_ZEILEN = 300


class GroupRow(QFrame):
    """Eine Berechtigungsgruppe: Schalter, Erklärung, Risikohinweis."""

    def __init__(self, gruppe, aktiv, parent=None):
        super().__init__(parent)
        self.setObjectName("permRow")
        self.gruppe = gruppe

        lay = hbox(self, margins=(SP_3, SP_3, SP_3, SP_3), spacing=SP_3)

        self.switch = Switch(aktiv)
        lay.addWidget(self.switch, 0, Qt.AlignTop)

        text = vbox(spacing=3)
        kopf = hbox(spacing=SP_2)
        kopf.addWidget(Label(gruppe["name"], role="permName"))
        anzahl = tool_count(gruppe["id"])
        kopf.addWidget(Badge(f"{anzahl} Werkzeug{'e' if anzahl != 1 else ''}", "neutral"))
        if gruppe["level"] == LEVEL_ACT:
            kopf.addWidget(Badge("handelt in deinem Namen", "warning"))
        elif gruppe["level"] == LEVEL_WRITE:
            kopf.addWidget(Badge("schreibt Dateien", "warning"))
        kopf.addStretch(1)
        text.addLayout(kopf)

        text.addWidget(Label(gruppe["description"], role="permBody", wrap=True))

        risiko = hbox(spacing=SP_2)
        self.icon_risiko = Label()
        self.icon_risiko.setFixedWidth(15)
        risiko.addWidget(self.icon_risiko, 0, Qt.AlignTop)
        risiko.addWidget(Label(gruppe["risk"], role="permRisk", wrap=True), 1)
        text.addLayout(risiko)

        lay.addLayout(text, 1)

    def apply_palette(self, c):
        farbe = c["danger"] if self.gruppe["level"] == LEVEL_ACT else c["warning"]
        self.icon_risiko.setPixmap(icons.pixmap("alert", farbe, 13))
        self.switch.apply_palette(c)


class McpPage(QWidget):
    """Seite „MCP" im Hauptfenster."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx                      # das MainWindow
        self._colors = None
        self.server = None
        self.bridge = None
        self._zeilen = 0

        self._build()
        self._load()

    # ------------------------------------------------------------------

    def _build(self):
        root = vbox(self, spacing=SP_3)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        inhalt = QWidget()
        cl = vbox(inhalt, spacing=SP_3)

        cl.addWidget(self._card_server())
        cl.addWidget(self._card_permissions())
        cl.addWidget(self._card_log(), 1)

        scroll.setWidget(inhalt)
        root.addWidget(scroll, 1)

    # -- Karte: Server ---------------------------------------------------

    def _card_server(self):
        card = Card("Server", padding=SP_4, spacing=SP_3)

        kopf = hbox(spacing=SP_3)
        self.switch_server = Switch(False, tooltip="MCP-Server ein- und ausschalten")
        self.switch_server.toggled.connect(self._toggle_server)
        kopf.addWidget(self.switch_server)
        self.lbl_status = Label("Aus", role="permName")
        kopf.addWidget(self.lbl_status)
        kopf.addStretch(1)
        self.badge_freigabe = Badge("0 Werkzeuge frei", "neutral")
        kopf.addWidget(self.badge_freigabe)
        card.add_layout(kopf)

        card.add(Label(
            "Lässt Claude Code (oder einen anderen MCP-Client) auf die laufende "
            "App zugreifen. Der Server lauscht ausschliesslich auf 127.0.0.1 und "
            "verlangt das Token unten — aus dem Netz ist er nicht erreichbar.",
            role="hint", wrap=True))

        zeile = hbox(spacing=SP_2)
        zeile.addWidget(Label("Port"))
        self.spn_port = QSpinBox()
        self.spn_port.setRange(1024, 65535)
        self.spn_port.setFixedWidth(96)
        zeile.addWidget(self.spn_port)
        zeile.addSpacing(SP_3)
        zeile.addWidget(Label("Token"))
        self.txt_token = QLineEdit()
        self.txt_token.setReadOnly(True)
        zeile.addWidget(self.txt_token, 1)
        zeile.addWidget(IconButton("refresh", "Neues Token erzeugen",
                                   on_click=self._neues_token))
        card.add_layout(zeile)

        card.add(Label("So verbindet sich Claude Code:", role="hint"))
        befehl = hbox(spacing=SP_2)
        self.txt_befehl = QLineEdit()
        self.txt_befehl.setReadOnly(True)
        self.txt_befehl.setObjectName("mcpCommand")
        befehl.addWidget(self.txt_befehl, 1)
        befehl.addWidget(Button("Kopieren", "copy", on_click=self._kopiere_befehl))
        card.add_layout(befehl)
        return card

    # -- Karte: Berechtigungen -------------------------------------------

    def _card_permissions(self):
        card = Card("Was darf ein verbundener Client?", padding=SP_4, spacing=SP_3)
        card.add(Label(
            "Nichts ist vorausgewählt. Jede Gruppe einzeln freigeben — "
            "Änderungen gelten sofort, auch bei laufendem Server.",
            role="hint", wrap=True))

        self.btn_alle = Button("Alle", on_click=lambda: self._setze_alle(True))
        self.btn_keine = Button("Keine", on_click=lambda: self._setze_alle(False))
        for b in (self.btn_alle, self.btn_keine):
            b.setProperty("variant", "ghost")
            card.add_action(b)

        self.gruppen_zeilen = {}
        for gruppe in GROUPS:
            zeile = GroupRow(gruppe, False)
            zeile.switch.toggled.connect(self._freigaben_geaendert)
            self.gruppen_zeilen[gruppe["id"]] = zeile
            card.add(zeile)
        return card

    # -- Karte: Protokoll ------------------------------------------------

    def _card_log(self):
        card = Card("Zugriffe", padding=SP_4, spacing=SP_3)
        card.add_action(Button("Leeren", "trash", on_click=self._leere_log))

        self.tbl = QTableWidget(0, 3)
        self.tbl.setHorizontalHeaderLabels(["Zeit", "", "Vorgang"])
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setShowGrid(False)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.verticalHeader().setDefaultSectionSize(28)
        kopf = self.tbl.horizontalHeader()
        kopf.setSectionResizeMode(2, QHeaderView.Stretch)
        self.tbl.setColumnWidth(0, 78)
        self.tbl.setColumnWidth(1, 26)
        card.add(self.tbl, 1)

        self.lbl_leer = Label("Noch keine Zugriffe.", role="hint")
        card.add(self.lbl_leer)
        return card

    # ------------------------------------------------------------------
    # Zustand
    # ------------------------------------------------------------------

    def _load(self):
        s = self.ctx.settings
        self.spn_port.setValue(int(s.get("mcp_port", 8765)))
        if not s.get("mcp_token"):
            s["mcp_token"] = new_token()
        self.txt_token.setText(s["mcp_token"])

        frei = set(s.get("mcp_allowed") or [])
        for gid, zeile in self.gruppen_zeilen.items():
            zeile.switch.blockSignals(True)
            zeile.switch.setChecked(gid in frei)
            zeile.switch.blockSignals(False)

        self.spn_port.valueChanged.connect(self._port_geaendert)
        self._sync()

        if s.get("mcp_enabled"):
            # Erst wenn das Hauptfenster fertig aufgebaut ist — sonst startet
            # der Server, bevor es etwas gibt, das seine Meldung anzeigen kann.
            QTimer.singleShot(0, lambda: self.switch_server.setChecked(True))

    def _freigaben(self):
        return [gid for gid, z in self.gruppen_zeilen.items() if z.switch.isChecked()]

    def _sync(self):
        frei = self._freigaben()
        anzahl = len(tools_for(frei))
        self.badge_freigabe.setText(
            f"{anzahl} Werkzeug{'e' if anzahl != 1 else ''} frei")
        self.badge_freigabe.set_tone("accent" if anzahl else "neutral")

        laeuft = self.server is not None and self.server.running
        self.lbl_status.setText(
            f"Läuft auf 127.0.0.1:{self.spn_port.value()}" if laeuft else "Aus")
        self.spn_port.setEnabled(not laeuft)

        token = self.ctx.settings.get("mcp_token", "")
        self.txt_befehl.setText(
            f'claude mcp add --transport http reuse '
            f'http://127.0.0.1:{self.spn_port.value()}/mcp '
            f'--header "Authorization: Bearer {token}"')

    # ------------------------------------------------------------------
    # Bedienung
    # ------------------------------------------------------------------

    def _toggle_server(self, an):
        if an:
            self._starte()
        else:
            self._stoppe()
        self.ctx.settings["mcp_enabled"] = self.server is not None and self.server.running
        save_settings(self.ctx.settings)
        self._sync()

    def _starte(self):
        if self.server is not None and self.server.running:
            return
        port = self.spn_port.value()
        if not port_frei(port):
            self.ctx.toast(f"Port {port} ist belegt — bitte einen anderen wählen",
                           "warning")
            self.switch_server.blockSignals(True)
            self.switch_server.setChecked(False)
            self.switch_server.blockSignals(False)
            return

        if self.bridge is None:
            from .mcp_bridge import McpBridge
            self.bridge = McpBridge(self.ctx)

        self.server = McpServer(
            dispatch=self.bridge.call,
            log_callback=self.protokolliere,
            port=port,
            token=self.ctx.settings.get("mcp_token"),
            allowed_groups=self._freigaben(),
        )
        try:
            self.server.start()
        except OSError as e:
            self.server = None
            self.ctx.toast(f"Server liess sich nicht starten: {e}", "error")
            self.switch_server.blockSignals(True)
            self.switch_server.setChecked(False)
            self.switch_server.blockSignals(False)
            return

        frei = len(self._freigaben())
        if frei == 0:
            self.ctx.toast("Server läuft — aber keine Gruppe ist freigegeben", "warning")
        else:
            self.ctx.toast(f"MCP-Server läuft auf Port {port}", "success")

    def _stoppe(self):
        if self.server is not None:
            self.server.stop()
            self.server = None

    def _freigaben_geaendert(self):
        frei = self._freigaben()
        self.ctx.settings["mcp_allowed"] = frei
        save_settings(self.ctx.settings)
        if self.server is not None:
            self.server.set_allowed(frei)
        self._sync()

    def _setze_alle(self, an):
        for zeile in self.gruppen_zeilen.values():
            zeile.switch.blockSignals(True)
            zeile.switch.setChecked(an)
            zeile.switch.blockSignals(False)
        self._freigaben_geaendert()

    def _port_geaendert(self, wert):
        self.ctx.settings["mcp_port"] = int(wert)
        save_settings(self.ctx.settings)
        self._sync()

    def _neues_token(self):
        token = new_token()
        self.ctx.settings["mcp_token"] = token
        save_settings(self.ctx.settings)
        self.txt_token.setText(token)
        if self.server is not None:
            self.server.token = token
            self.ctx.toast("Neues Token — verbundene Clients müssen neu angemeldet "
                           "werden", "warning")
        self._sync()

    def _kopiere_befehl(self):
        QGuiApplication.clipboard().setText(self.txt_befehl.text())
        self.ctx.toast("Befehl kopiert — im Terminal einfügen", "success")

    # ------------------------------------------------------------------
    # Protokoll
    # ------------------------------------------------------------------

    def protokolliere(self, text, level="info"):
        """Wird aus dem Server-Thread gerufen — Qt-Zugriff muss in die Warteschlange."""
        QMetaObject.invokeMethod(self, "_zeile_anfuegen", Qt.QueuedConnection,
                                 Q_ARG(str, text), Q_ARG(str, level))

    @Slot(str, str)
    def _zeile_anfuegen(self, text, level):
        zeile = self.tbl.rowCount()
        self.tbl.insertRow(zeile)
        self.tbl.setItem(zeile, 0, QTableWidgetItem(time.strftime("%H:%M:%S")))

        symbol = QTableWidgetItem()
        farbe = (self._colors or {}).get({
            "success": "success", "warning": "warning",
            "error": "danger", "accent": "accent"}.get(level, "text_dim"),
            "#8b99ad")
        name = {"success": "check", "warning": "alert", "error": "alert",
                "accent": "link"}.get(level, "activity")
        symbol.setIcon(icons.icon(name, farbe, 13))
        self.tbl.setItem(zeile, 1, symbol)

        self.tbl.setItem(zeile, 2, QTableWidgetItem(text))
        self.tbl.scrollToBottom()
        self.lbl_leer.hide()

        while self.tbl.rowCount() > LOG_ZEILEN:
            self.tbl.removeRow(0)

    def _leere_log(self):
        self.tbl.setRowCount(0)
        self.lbl_leer.show()

    # ------------------------------------------------------------------

    def shutdown(self):
        self._stoppe()

    def apply_palette(self, c):
        self._colors = c
        self.switch_server.apply_palette(c)
        for zeile in self.gruppen_zeilen.values():
            zeile.apply_palette(c)
