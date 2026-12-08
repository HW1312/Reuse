"""Erweiterungs-Panel im Browser — das Pendant zu Chromes Puzzle-Symbol.

Das Panel hängt unter der Werkzeugleiste des eingebauten Browsers und zeigt
alles, was auf Seiten wirkt: den Werbe- und Trackerblocker sowie die geladenen
Userscripts. Jede Zeile lässt sich ein- und ausschalten und an die Leiste
anheften — angeheftete Einträge bekommen ein eigenes Symbol neben der Omnibox.

Zum Anzeigeweg: `Qt.Popup` und ein `QWidgetAction` in einem `QMenu` schliessen
sich hier beide unmittelbar nach dem Öffnen wieder — Qt entzieht dem Panel den
Grab, sobald das Chromium-Widget im selben Fenster steckt. Das Panel ist
deshalb ein schlichtes `Qt.Tool`-Fenster, dessen Schliessverhalten diese Klasse
selbst regelt: Klick daneben, Fensterwechsel oder Esc.
"""

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtWidgets import QApplication, QFrame, QScrollArea, QWidget

from . import icons
from .theme import SP_1, SP_2, SP_3
from .widgets import Button, IconButton, Label, Switch, divider, hbox, vbox

BLOCKER_ID = "__blocker"

POPUP_WIDTH = 356
LIST_MAX_HEIGHT = 384
ICON_COLUMN = 24        # Breite der Symbolspalte — richtet auch die Abschnittstitel aus


def repolish(widget):
    """Stylesheet neu anwenden, nachdem sich eine QSS-Eigenschaft geändert hat."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def scope_text(script):
    """Geltungsbereich in Worten — „*“ sagt einem Nutzer nichts."""
    muster = [m.strip() for m in (script.matches or []) if m.strip()]
    if not muster or any(m in ("*", "<all_urls>") for m in muster):
        return "alle Seiten"
    if len(muster) == 1:
        return muster[0]
    return f"{len(muster)} Seitenmuster"


class ExtensionRow(QFrame):
    """Eine Zeile: Symbol, Name, Kurzinfo, Pinnadel, Schalter."""

    toggled = Signal(str, bool)      # id, an/aus
    pinned = Signal(str, bool)       # id, angeheftet

    def __init__(self, ident, icon_name, title, subtitle, enabled, is_pinned,
                 tone="normal", parent=None):
        super().__init__(parent)
        self.setObjectName("extRow")
        self.ident = ident
        self._icon_name = icon_name
        self._tone = tone

        lay = hbox(self, margins=(SP_2, SP_2, SP_2 - 2, SP_2), spacing=SP_2)

        self.icon_label = Label()
        self.icon_label.setFixedSize(ICON_COLUMN, ICON_COLUMN)
        self.icon_label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.icon_label, 0, Qt.AlignVCenter)

        text = vbox(spacing=1)
        self.name_label = Label(title, role="extName", elide=True)
        text.addWidget(self.name_label)
        self.meta_label = Label(subtitle, role="extMeta", elide=True)
        text.addWidget(self.meta_label)
        if tone == "error":
            self.meta_label.setProperty("tone", "error")

        # `addWidget` an ein Layout ohne Elternwidget reicht nicht: das Label
        # bleibt elternlos, bis das Layout selbst eingehängt ist. Ein
        # `setVisible` davor macht daraus für einen Frame ein eigenes Fenster,
        # das quer über dem Bildschirm aufblitzt. Also erst einhängen.
        lay.addLayout(text, 1)
        self.meta_label.setVisible(bool(subtitle))

        self.btn_pin = IconButton("pin", size=13)
        self.btn_pin.setCheckable(True)
        self.btn_pin.setChecked(is_pinned)
        self.btn_pin.setObjectName("pinButton")
        self.btn_pin.clicked.connect(self._on_pin_clicked)
        self._sync_pin_tip()
        lay.addWidget(self.btn_pin, 0, Qt.AlignVCenter)

        self.switch = Switch(enabled, tooltip="Ein- und ausschalten")
        self.switch.toggled.connect(self._on_switch)
        lay.addWidget(self.switch, 0, Qt.AlignVCenter)

    def _on_switch(self, on):
        self._sync_off_state(on)
        self.toggled.emit(self.ident, on)

    def _sync_off_state(self, on):
        """Ausgeschaltete Zeilen treten zurück — sonst sieht man den Zustand
        nur am Schalter ganz rechts."""
        wert = "false" if on else "true"
        for lbl in (self.name_label, self.meta_label):
            lbl.setProperty("off", wert)
            repolish(lbl)

    def _on_pin_clicked(self):
        self._sync_pin_tip()
        self.pinned.emit(self.ident, self.btn_pin.isChecked())

    def _sync_pin_tip(self):
        self.btn_pin.setToolTip("Von der Leiste lösen" if self.btn_pin.isChecked()
                                else "An die Leiste anheften")

    def set_subtitle(self, text):
        self.meta_label.setText(text)
        self.meta_label.setVisible(bool(text))

    def apply_palette(self, c):
        an = self.switch.isChecked()
        if self._tone == "error":
            farbe = c["danger"]
        else:
            farbe = c["accent"] if an else c["text_dim"]
        self.icon_label.setPixmap(icons.pixmap(self._icon_name, farbe, 16))
        self._sync_off_state(an)
        self.switch.apply_palette(c)
        self.btn_pin.apply_palette(c)


class ExtensionsPopup(QFrame):
    """Aufklappendes Panel unter dem Puzzle-Symbol."""

    manage_requested = Signal()
    state_changed = Signal(dict)     # {"extensions_disabled", "extensions_pinned", "blocker_enabled"}

    def __init__(self, scripts, pinned, blocker_enabled, blocker_text, colors, parent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint)
        self.setObjectName("extPopup")
        self.setFixedWidth(POPUP_WIDTH)
        self._filtering = False
        self._anchor = None

        self._colors = colors
        self._scripts = list(scripts or [])
        self._pinned = set(pinned or [])
        self._disabled = {s.filename for s in self._scripts if not s.enabled}
        self._blocker_enabled = bool(blocker_enabled)

        root = vbox(self, margins=(0, 0, 0, 0), spacing=0)

        # ---- Kopf: Puzzlesymbol, Titel, Zähler --------------------------
        head = hbox(margins=(SP_3, SP_3, SP_3, SP_3), spacing=SP_2)
        self.lbl_head_icon = Label()
        self.lbl_head_icon.setFixedSize(ICON_COLUMN, ICON_COLUMN)
        self.lbl_head_icon.setAlignment(Qt.AlignCenter)
        head.addWidget(self.lbl_head_icon)
        head.addWidget(Label("Erweiterungen", role="extTitle"))
        head.addStretch(1)
        self.lbl_count = Label("", role="extCount")
        head.addWidget(self.lbl_count)
        root.addLayout(head)
        root.addWidget(divider())

        # ---- Liste ------------------------------------------------------
        scroll = QScrollArea()
        scroll.setObjectName("extScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("extBody")
        self._list = vbox(body, margins=(SP_1 + 2, SP_2, SP_1 + 2, SP_2), spacing=2)

        self.rows = []
        self._list.addWidget(self._section("Seitenschutz", first=True))
        self.row_blocker = self._add_row(
            BLOCKER_ID, "shield", "Werbe- & Trackerblocker", blocker_text,
            self._blocker_enabled)

        if self._scripts:
            self._list.addWidget(self._section("Userscripts"))
        for script in self._scripts:
            # Die Beschreibung sagt mehr als „v1.0 · *“; Version und
            # Geltungsbereich stehen im Tooltip.
            meta = script.description or scope_text(script)
            tone = "normal"
            if script.error:
                meta = f"Fehler: {script.error}"
                tone = "error"
            row = self._add_row(script.filename, icons.resolve(script.icon_name),
                                script.name, meta, script.enabled, tone=tone)
            hinweis = [script.name]
            if script.description:
                hinweis.append(script.description)
            teile = [f"Version {script.version}"] if script.version else []
            teile.append(f"Gilt für: {scope_text(script)}")
            teile.append(f"Start: {script.run_at}")
            hinweis.append(" · ".join(teile))
            hinweis.append(script.filename)
            row.setToolTip("\n".join(hinweis))

        if not self._scripts:
            hint = Label("Noch keine Userscripts. Über „Verwalten“ lässt sich der "
                         "Ordner öffnen und ein .js ablegen.", role="extMeta", wrap=True)
            hint.setContentsMargins(SP_2 + ICON_COLUMN, SP_1, SP_2, SP_2)
            self._list.addWidget(hint)

        self._list.addStretch(1)
        scroll.setWidget(body)
        scroll.setMaximumHeight(self._snap_height(body))
        self._scroll = scroll
        root.addWidget(scroll)

        # ---- Fuss: eine Fläche über die ganze Breite --------------------
        root.addWidget(divider())
        foot = hbox(margins=(SP_2, SP_2, SP_2, SP_2), spacing=0)
        self.btn_footer = Button("Erweiterungen verwalten …", "sliders", "ghost",
                                 icon_size=15, on_click=self._manage)
        self.btn_footer.setObjectName("extFooter")
        foot.addWidget(self.btn_footer)
        root.addLayout(foot)

        self._update_count()
        self.apply_palette(colors)

    def _snap_height(self, body):
        """Höhe der Liste — gedeckelt, aber nie mitten durch eine Zeile.

        Eine halb abgeschnittene Zeile sieht nach Darstellungsfehler aus statt
        nach „hier geht es weiter“. Passt alles hinein, wird gar nicht erst
        gedeckelt; sonst endet die Liste an der letzten ganzen Zeile.
        """
        self._list.activate()
        body.adjustSize()
        voll = body.sizeHint().height()
        if voll <= LIST_MAX_HEIGHT:
            return voll

        unten = self._list.contentsMargins().bottom()
        grenzen = [r.geometry().bottom() + 1 + unten for r in self.rows]
        passend = [g for g in grenzen if 0 < g <= LIST_MAX_HEIGHT]
        return passend[-1] if passend else LIST_MAX_HEIGHT

    def _section(self, text, first=False):
        lbl = Label(text.upper(), role="sectionLabel")
        lbl.setContentsMargins(SP_2, SP_1 if first else SP_3, SP_2, SP_1)
        return lbl

    def _update_count(self):
        gesamt = len(self._scripts)
        if not gesamt:
            self.lbl_count.setVisible(False)
            return
        aktiv = sum(1 for s in self._scripts if s.filename not in self._disabled)
        self.lbl_count.setVisible(True)
        self.lbl_count.setText(f"{aktiv}/{gesamt} aktiv")

    # ------------------------------------------------------------------

    def _add_row(self, ident, icon_name, title, subtitle, enabled, tone="normal"):
        row = ExtensionRow(ident, icon_name, title, subtitle, enabled,
                           ident in self._pinned, tone=tone)
        row.toggled.connect(self._on_toggle)
        row.pinned.connect(self._on_pin)
        self._list.addWidget(row)
        self.rows.append(row)
        return row

    def _on_toggle(self, ident, on):
        if ident == BLOCKER_ID:
            self._blocker_enabled = on
        elif on:
            self._disabled.discard(ident)
        else:
            self._disabled.add(ident)
        self._update_count()
        self.apply_palette(self._colors)
        self._emit()

    def _on_pin(self, ident, on):
        if on:
            self._pinned.add(ident)
        else:
            self._pinned.discard(ident)
        self._emit()

    def _emit(self):
        self.state_changed.emit({
            "extensions_disabled": sorted(self._disabled),
            "extensions_pinned": sorted(self._pinned),
            "blocker_enabled": self._blocker_enabled,
        })

    def _manage(self):
        self.close()
        self.manage_requested.emit()

    # ------------------------------------------------------------------
    # Anzeigen und Schliessen — bewusst von Hand statt über Qt.Popup
    # ------------------------------------------------------------------

    def show_under(self, widget):
        """Rechtsbündig unter dem auslösenden Knopf öffnen — wie in Chrome."""
        self._anchor = widget
        self.adjustSize()
        anchor = widget.mapToGlobal(QPoint(widget.width(), widget.height() + 4))
        pos = QPoint(anchor.x() - self.width(), anchor.y())

        screen = widget.screen() or self.screen()
        if screen:
            area = screen.availableGeometry()
            pos.setX(max(area.left() + 6, min(pos.x(), area.right() - self.width() - 6)))
            pos.setY(min(pos.y(), area.bottom() - self.height() - 6))
        self.move(pos)
        self.show()
        self.raise_()
        self.activateWindow()

        if not self._filtering:
            QApplication.instance().installEventFilter(self)
            self._filtering = True

    def eventFilter(self, obj, event):
        """Klick ausserhalb schliesst das Panel — das übernimmt sonst Qt.Popup.

        Entscheidend ist die Bildschirmkoordinate, nicht das Empfänger-Objekt:
        Qt stellt denselben Klick zuerst dem `QWindow` und erst danach dem
        Widget zu. Wer nur auf das Objekt schaut, hält den Fensterzustell-
        Vorgang für einen Klick von aussen und schliesst das Panel selbst dann,
        wenn der Nutzer einen Schalter darin trifft.
        """
        if not self.isVisible():
            return False

        # Verschiebt oder skaliert sich das Hauptfenster, würde das Panel
        # daneben stehenbleiben — dann lieber zu.
        if event.type() in (QEvent.Move, QEvent.Resize) and self._anchor is not None:
            try:
                if obj is self._anchor.window():
                    self.close()
            except RuntimeError:
                self._anchor = None
            return False

        if event.type() != QEvent.MouseButtonPress:
            return False

        try:
            pos = event.globalPosition().toPoint()
        except AttributeError:
            return False

        if self.frameGeometry().contains(pos):
            return False

        # Den auslösenden Knopf auslassen: dessen Klick soll umschalten,
        # sonst würde hier geschlossen und gleich darauf neu geöffnet.
        anchor = self._anchor
        if anchor is not None:
            try:
                rect = QRect(anchor.mapToGlobal(QPoint(0, 0)), anchor.size())
                if rect.contains(pos):
                    return False
            except RuntimeError:
                self._anchor = None

        self.close()
        return False

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if self._filtering:
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self._filtering = False
        super().closeEvent(event)

    def apply_palette(self, c):
        self._colors = c
        self.lbl_head_icon.setPixmap(icons.pixmap("puzzle", c["accent"], 17))
        for row in self.rows:
            row.apply_palette(c)
        self.btn_footer.apply_palette(c)
