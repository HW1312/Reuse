"""Erweiterungen verwalten — Karten statt Tabelle, wie in Chrome.

Jede Erweiterung ist eine Karte: Symbol, Name, Beschreibung, Schalter, ein
⋯-Menü für Details und ein Papierkorb zum Entfernen.

Der Werbe- und Trackerblocker steht als erste Karte mit dabei, obwohl er
technisch keine Erweiterung ist: er hängt am Request-Interceptor von
QtWebEngine und fängt Anfragen ab, bevor sie überhaupt rausgehen. Als
Userscript liesse sich das nicht nachbauen — JavaScript in der Seite sieht
den Netzwerkverkehr nicht und könnte nur noch leere Flächen ausblenden.
Bedient wird er hier deshalb wie eine Erweiterung, während die Technik
darunter bleibt, was sie ist. Seine Regeln liegen hinter dem ⋯-Menü.
"""

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QScrollArea,
    QWidget,
)

from core import save_settings
from core.blocklists import BESCHREIBUNGEN, BUILTIN, CATEGORIES, DEFAULT_ACTIVE
from core.extensions import (EXTENSIONS_DIR, ensure_sample_script,
                             load_userscripts, seed_bundled_scripts)
from core.paths import im_ordner_zeigen

from . import icons
from .extensions_popup import BLOCKER_ID, scope_text
from .theme import FONT_MONO, SP_2, SP_3, SP_4, SP_5
from .widgets import (Badge, Button, Card, EmptyState, IconButton, Label,
                      Switch, apply_palette_recursive, divider, frage_ja_nein,
                      hbox, hinweis, vbox)

SUBTITLE = ("Userscripts im Greasemonkey-Format — Chromiums eigenes "
            "Erweiterungs-System und damit <code>.crx</code>-Dateien aus dem "
            "Web Store bringt QtWebEngine nicht mit.")

BLOCKER_TITLE = "Werbe- & Trackerblocker"
BLOCKER_DESC = ("Blockiert Werbung und Tracker schon beim Laden — die Anfrage "
                "geht gar nicht erst raus.")


class ExtensionCard(QFrame):
    """Eine Erweiterung als Karte."""

    toggled = Signal(bool)
    more_clicked = Signal(object)        # der ⋯-Knopf, als Anker für das Menü
    remove_clicked = Signal()

    def __init__(self, icon_name, title, description, meta, enabled,
                 badges=(), removable=True, tone="normal", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self._icon_name = icon_name
        self._tone = tone

        root = vbox(self, margins=(SP_4, SP_4, SP_4, SP_3), spacing=SP_3)

        kopf = hbox(spacing=SP_3)
        self.icon_label = Label()
        self.icon_label.setFixedSize(30, 30)
        self.icon_label.setAlignment(Qt.AlignCenter)
        kopf.addWidget(self.icon_label, 0, Qt.AlignTop)

        texte = vbox(spacing=3)
        titelzeile = hbox(spacing=SP_2)
        titelzeile.addWidget(Label(title, role="cardTitle"))
        for text, ton in badges:
            titelzeile.addWidget(Badge(text, ton))
        titelzeile.addStretch(1)
        texte.addLayout(titelzeile)

        # Labels nur anlegen, wenn es etwas zu zeigen gibt: ein `setVisible`
        # auf einem noch elternlosen Widget blitzt als eigenes Fenster auf.
        if description:
            texte.addWidget(Label(description, role="pageSubtitle", wrap=True))
        if meta:
            texte.addWidget(Label(meta, role="hint", wrap=True))
        kopf.addLayout(texte, 1)
        root.addLayout(kopf)

        root.addWidget(divider())

        fuss = hbox(spacing=SP_2)
        self.switch = Switch(enabled, tooltip="Ein- und ausschalten")
        self.switch.toggled.connect(self._on_switch)
        fuss.addWidget(self.switch)
        self.lbl_state = Label("", role="hint")
        fuss.addWidget(self.lbl_state)
        fuss.addStretch(1)

        self.btn_more = IconButton("more", "Details und Optionen", size=15)
        self.btn_more.clicked.connect(
            lambda: self.more_clicked.emit(self.btn_more))
        fuss.addWidget(self.btn_more)

        self.btn_remove = None
        if removable:
            self.btn_remove = IconButton("trash", "Erweiterung entfernen", size=15)
            self.btn_remove.setObjectName("dangerIcon")
            self.btn_remove.clicked.connect(self.remove_clicked.emit)
            fuss.addWidget(self.btn_remove)

        root.addLayout(fuss)
        self._sync_state()

    def _on_switch(self, on):
        self._sync_state()
        self.toggled.emit(on)

    def _sync_state(self):
        self.lbl_state.setText("Ein" if self.switch.isChecked() else "Aus")

    def apply_palette(self, c):
        if self._tone == "error":
            farbe = c["danger"]
        else:
            farbe = c["accent"] if self.switch.isChecked() else c["text_dim"]
        self.icon_label.setPixmap(icons.pixmap(self._icon_name, farbe, 22))


class ScriptDetailsDialog(QDialog):
    """Alles, was über ein Userscript bekannt ist — inklusive Quelltext."""

    def __init__(self, script, colors, parent=None):
        super().__init__(parent)
        self.setWindowTitle(script.name)
        self.setModal(True)
        self.resize(680, 720)

        root = vbox(self, margins=(SP_5, SP_5, SP_5, SP_4), spacing=SP_4)

        kopf = hbox(spacing=SP_3)
        symbol = Label()
        symbol.setFixedSize(34, 34)
        symbol.setAlignment(Qt.AlignCenter)
        symbol.setPixmap(icons.pixmap(icons.resolve(script.icon_name),
                                      colors["accent"], 26))
        kopf.addWidget(symbol, 0, Qt.AlignTop)
        titel = vbox(spacing=2)
        titel.addWidget(Label(script.name, role="pageTitle"))
        if script.description:
            titel.addWidget(Label(script.description, role="pageSubtitle", wrap=True))
        kopf.addLayout(titel, 1)
        root.addLayout(kopf)

        try:
            groesse = f"{script.path.stat().st_size / 1024:.1f} KB"
        except OSError:
            groesse = "—"

        zeilen = [
            ("Version", script.version or "—"),
            ("Autor", script.author or "—"),
            ("Gilt für", scope_text(script)),
            ("Ausnahmen", ", ".join(script.exclude) or "keine"),
            ("Zeitpunkt", script.run_at),
            ("Symbol", script.icon or f"{script.icon_name} (geraten)"),
            ("Datei", script.filename),
            ("Grösse", groesse),
            ("Ordner", str(script.path.parent)),
        ]
        if script.error:
            zeilen.append(("Fehler", script.error))

        fakten = Card(padding=SP_4, spacing=SP_2)
        for beschriftung, wert in zeilen:
            zeile = hbox(spacing=SP_3)
            schluessel = Label(beschriftung, role="hint")
            schluessel.setFixedWidth(96)
            zeile.addWidget(schluessel, 0, Qt.AlignTop)
            zeile.addWidget(Label(wert, wrap=True), 1)
            fakten.add_layout(zeile)
        root.addWidget(fakten)

        root.addWidget(Label("QUELLTEXT", role="sectionLabel"))
        quelle = QPlainTextEdit(script.source)
        quelle.setReadOnly(True)
        quelle.setLineWrapMode(QPlainTextEdit.NoWrap)
        schrift = quelle.font()
        schrift.setFamily(FONT_MONO)
        quelle.setFont(schrift)
        root.addWidget(quelle, 1)

        knoepfe = hbox(spacing=SP_2)
        knoepfe.addStretch(1)
        knoepfe.addWidget(Button("Schliessen", "x", variant="primary",
                                 on_click=self.accept))
        root.addLayout(knoepfe)

        apply_palette_recursive(self, colors)


class BlockerSettingsDialog(QDialog):
    """Die Regeln des Blockers — aus dem Hauptfenster ausgelagert."""

    def __init__(self, werte, colors, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Blocker-Regeln")
        self.setModal(True)
        self.resize(620, 620)
        self.werte = dict(werte)

        root = vbox(self, margins=(SP_5, SP_5, SP_5, SP_4), spacing=SP_4)

        kopf = vbox(spacing=2)
        kopf.addWidget(Label(BLOCKER_TITLE, role="pageTitle"))
        kopf.addWidget(Label("Was blockiert wird und wo der Blocker pausiert.",
                             role="pageSubtitle"))
        root.addLayout(kopf)

        listen = Card("Listen", padding=SP_4, spacing=SP_3)
        self.badge_rules = Badge("0 Regeln", "neutral")
        self.badge_rules.setToolTip(
            "Domains der eingeschalteten Listen plus deine eigenen Regeln. "
            "Jede Regel deckt auch die Unterdomains ab.")
        listen.add_action(self.badge_rules)

        aktiv = set(self.werte.get("blocker_categories") or DEFAULT_ACTIVE)
        self.category_checks = {}
        for key, (label, _blob) in CATEGORIES.items():
            domains = BUILTIN[key]
            zeile = QWidget()
            innen = hbox(zeile, spacing=SP_2)
            schalter = Switch(key in aktiv)
            schalter.toggled.connect(lambda _on: self._update_rule_count())
            self.category_checks[key] = schalter
            innen.addWidget(schalter)
            innen.addWidget(Label(f"{label}  ({len(domains)})"))
            innen.addStretch(1)
            # Auf der ganzen Zeile, nicht nur auf dem Schalter: gezeigt wird
            # meistens auf den Namen.
            zeile.setToolTip(self._kategorie_tipp(key, label, domains, colors))
            listen.add(zeile)
        root.addWidget(listen)

        verhalten = Card("Verhalten", padding=SP_4, spacing=SP_3)
        self.sw_third_party = self._schalter_zeile(
            verhalten, "Nur Drittanbieter blockieren",
            "Empfohlen — verhindert kaputte Seiten.",
            self.werte.get("blocker_third_party_only", True),
            "Gesperrt wird nur, was von einer <b>fremden</b> Domain kommt. "
            "Lädt eine Seite ein Skript von sich selbst nach, bleibt es "
            "erlaubt — auch wenn sein Name auf einer Liste steht.<br><br>"
            "Ausschalten sperrt härter, zerlegt aber Seiten, die ihre eigene "
            "Analyse unter einer Adresse wie <code>metrics.ihre-domain.ch</code> "
            "ausliefern.")
        self.sw_cosmetic = self._schalter_zeile(
            verhalten, "Leere Werbeflächen ausblenden",
            "Kosmetischer Filter, räumt die Lücken auf.",
            self.werte.get("blocker_cosmetic", True),
            "Betrifft nur das Aussehen: Der Blocker hält die Anfrage ohnehin "
            "auf, zurück bleibt aber der leere Rahmen im Layout. Dieser "
            "Filter blendet ihn per CSS zusätzlich aus.<br><br>"
            "Ausschalten ändert nichts daran, <i>was</i> geblockt wird — nur "
            "die Löcher bleiben stehen.")
        root.addWidget(verhalten)

        eigene = Card("Eigene Regeln", padding=SP_4, spacing=SP_2)
        eigene.add(Label("Eine Domain pro Zeile. Unterdomains sind eingeschlossen, "
                         "<code>#</code> leitet einen Kommentar ein.",
                         role="hint", wrap=True))
        self.txt_rules = QPlainTextEdit()
        self.txt_rules.setPlaceholderText("beispiel-werbenetz.de\ntracker.example.com")
        self.txt_rules.setFixedHeight(84)
        self.txt_rules.setPlainText("\n".join(self.werte.get("blocker_rules") or []))
        self.txt_rules.textChanged.connect(self._update_rule_count)
        eigene.add(self.txt_rules)

        eigene.add(Label("Ausnahmen — auf diesen Seiten pausiert der Blocker "
                         "(Komma-getrennt):", role="hint", wrap=True))
        self.txt_allow = QLineEdit(", ".join(self.werte.get("blocker_allowlist") or []))
        self.txt_allow.setPlaceholderText("meine-seite.ch, intranet.local")
        eigene.add(self.txt_allow)
        root.addWidget(eigene)

        root.addStretch(1)
        knoepfe = hbox(spacing=SP_2)
        knoepfe.addStretch(1)
        knoepfe.addWidget(Button("Abbrechen", on_click=self.reject))
        knoepfe.addWidget(Button("Übernehmen", "check", variant="primary",
                                 on_click=self._uebernehmen))
        root.addLayout(knoepfe)

        self._update_rule_count()
        apply_palette_recursive(self, colors)

    @staticmethod
    def _kategorie_tipp(key, label, domains, colors):
        # Der Tipp ist Rich-Text, damit Qt ihn umbricht — „Tracker & Analyse"
        # muss deshalb durch die Maskierung.
        label = html.escape(label)
        beispiele = html.escape(", ".join(sorted(domains)[:5]))
        return (f"<b>{label}</b> — {len(domains)} Domains<br><br>"
                f"{BESCHREIBUNGEN.get(key, '')}<br><br>"
                f"<span style='color:{colors['text_muted']}'>Zum Beispiel: "
                f"{beispiele} …</span>")

    def _schalter_zeile(self, karte, titel, hinweis, an, tipp=""):
        zeile = QWidget()
        innen = hbox(zeile, spacing=SP_2)
        schalter = Switch(an)
        innen.addWidget(schalter, 0, Qt.AlignTop)
        texte = vbox(spacing=1)
        texte.addWidget(Label(titel))
        texte.addWidget(Label(hinweis, role="hint", wrap=True))
        innen.addLayout(texte, 1)
        if tipp:
            zeile.setToolTip(tipp)
        karte.add(zeile)
        return schalter

    def _update_rule_count(self):
        gesamt = sum(len(BUILTIN[k]) for k, sw in self.category_checks.items()
                     if sw.isChecked())
        eigene = len([l for l in self.txt_rules.toPlainText().splitlines()
                      if l.strip() and not l.strip().startswith("#")])
        self.badge_rules.setText(f"{gesamt + eigene} Regeln")

    def _uebernehmen(self):
        self.werte["blocker_categories"] = [k for k, sw in self.category_checks.items()
                                            if sw.isChecked()]
        self.werte["blocker_third_party_only"] = self.sw_third_party.isChecked()
        self.werte["blocker_cosmetic"] = self.sw_cosmetic.isChecked()
        self.werte["blocker_rules"] = [
            z.strip() for z in self.txt_rules.toPlainText().splitlines() if z.strip()]
        self.werte["blocker_allowlist"] = [
            h.strip() for h in self.txt_allow.text().replace(";", ",").split(",")
            if h.strip()]
        self.accept()


class ExtensionsDialog(QDialog):
    applied = Signal(dict)     # aktualisierte Einstellungen

    def __init__(self, settings, colors, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Erweiterungen")
        self.setModal(True)
        self.resize(720, 800)

        self.settings = dict(settings)
        self._colors = colors
        self.scripts = []
        self._cards = []
        self._disabled = set(self.settings.get("extensions_disabled") or [])
        self._pinned = set(self.settings.get("extensions_pinned") or [])
        self._blocker = {
            "blocker_categories": list(self.settings.get("blocker_categories")
                                       or DEFAULT_ACTIVE),
            "blocker_third_party_only": bool(self.settings.get("blocker_third_party_only", True)),
            "blocker_cosmetic": bool(self.settings.get("blocker_cosmetic", True)),
            "blocker_rules": list(self.settings.get("blocker_rules") or []),
            "blocker_allowlist": list(self.settings.get("blocker_allowlist") or []),
        }

        self._build()
        self.reload_scripts()

    # ------------------------------------------------------------------

    def _build(self):
        root = vbox(self, margins=(SP_5, SP_5, SP_5, SP_4), spacing=SP_4)

        kopf = hbox(spacing=SP_4)
        titel = vbox(spacing=2)
        titel.addWidget(Label("Erweiterungen", role="pageTitle"))
        hinweis = Label(SUBTITLE, role="pageSubtitle", wrap=True)
        hinweis.setTextFormat(Qt.RichText)
        titel.addWidget(hinweis)
        kopf.addLayout(titel, 1)

        schalter = hbox(spacing=SP_2)
        self.sw_master = Switch(self.settings.get("extensions_enabled", True),
                                tooltip="Alle Userscripts auf einmal abschalten")
        schalter.addWidget(self.sw_master)
        schalter.addWidget(Label("Userscripts aktiv", role="hint"))
        kopf.addLayout(schalter)
        root.addLayout(kopf)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._body = QWidget()
        self._list = vbox(self._body, margins=(0, 0, SP_2, 0), spacing=SP_3)
        scroll.setWidget(self._body)
        root.addWidget(scroll, 1)

        knoepfe = hbox(spacing=SP_2)
        knoepfe.addWidget(Button("Ordner öffnen", "folder", on_click=self._open_folder))
        knoepfe.addWidget(Button("Neu laden", "refresh", on_click=self.reload_scripts))
        knoepfe.addStretch(1)
        knoepfe.addWidget(Button("Abbrechen", on_click=self.reject))
        knoepfe.addWidget(Button("Übernehmen", "check", variant="primary",
                                 on_click=self._apply))
        root.addLayout(knoepfe)

    # ------------------------------------------------------------------

    def reload_scripts(self):
        seed_bundled_scripts()
        ensure_sample_script()
        self.scripts = load_userscripts(disabled=self._disabled)
        self._clear_list()

        self.card_blocker = ExtensionCard(
            "shield", BLOCKER_TITLE, BLOCKER_DESC,
            f"{self._rule_count()} Regeln · alle Seiten",
            self.settings.get("blocker_enabled", True),
            badges=[("Eingebaut", "accent")], removable=False)
        self.card_blocker.more_clicked.connect(self._blocker_menu)
        self.card_blocker.toggled.connect(
            lambda _on: self.card_blocker.apply_palette(self._colors))
        self._list.addWidget(self.card_blocker)
        self._cards.append(self.card_blocker)

        for script in self.scripts:
            self._list.addWidget(self._script_card(script))

        if not self.scripts:
            leer = EmptyState("puzzle", "Keine Userscripts",
                              "Lege eine .js-Datei im Erweiterungsordner ab und "
                              "drücke „Neu laden“.")
            self._list.addWidget(leer)

        self._list.addStretch(1)
        apply_palette_recursive(self, self._colors)

    def _script_card(self, script):
        abzeichen = []
        if script.version:
            abzeichen.append((f"v{script.version}", "neutral"))
        if script.error:
            abzeichen.append(("Fehler", "warning"))

        meta = f"{scope_text(script)} · {script.run_at} · {script.filename}"
        if script.error:
            beschreibung = f"Fehler: {script.error}"
        else:
            beschreibung = script.description or "Keine Beschreibung hinterlegt."

        karte = ExtensionCard(icons.resolve(script.icon_name), script.name,
                              beschreibung, meta, script.enabled,
                              badges=abzeichen,
                              tone="error" if script.error else "normal")
        karte.toggled.connect(lambda on, s=script, k=karte: self._on_toggle(s, k, on))
        karte.more_clicked.connect(lambda anker, s=script: self._script_menu(s, anker))
        karte.remove_clicked.connect(lambda s=script: self._remove_script(s))
        self._cards.append(karte)
        return karte

    def _clear_list(self):
        self._cards = []
        while self._list.count():
            eintrag = self._list.takeAt(0)
            widget = eintrag.widget()
            if widget is not None:
                # Nur aus dem Layout zu nehmen reicht nicht: am Elternteil
                # bliebe es bis zum `deleteLater` sichtbar hängen.
                widget.setParent(None)
                widget.deleteLater()

    def _rule_count(self):
        gesamt = sum(len(BUILTIN[k]) for k in self._blocker["blocker_categories"]
                     if k in BUILTIN)
        eigene = len([z for z in self._blocker["blocker_rules"]
                      if z.strip() and not z.strip().startswith("#")])
        return gesamt + eigene

    # ------------------------------------------------------------------

    def _on_toggle(self, script, karte, on):
        if on:
            self._disabled.discard(script.filename)
        else:
            self._disabled.add(script.filename)
        script.enabled = on
        karte.apply_palette(self._colors)

    def _script_menu(self, script, anker):
        menu = QMenu(self)
        menu.addAction(icons.icon("info", self._colors["text"]), "Details …",
                       lambda: self._show_details(script))
        menu.addAction(icons.icon("folder", self._colors["text"]), "Im Ordner zeigen",
                       lambda: self._reveal(script.path))
        menu.addSeparator()
        if script.filename in self._pinned:
            menu.addAction(icons.icon("pin", self._colors["text"]),
                           "Von der Leiste lösen",
                           lambda: self._set_pinned(script.filename, False))
        else:
            menu.addAction(icons.icon("pin", self._colors["text"]),
                           "An die Leiste anheften",
                           lambda: self._set_pinned(script.filename, True))
        menu.addSeparator()
        menu.addAction(icons.icon("trash", self._colors["danger"]), "Entfernen …",
                       lambda: self._remove_script(script))
        menu.exec(anker.mapToGlobal(anker.rect().bottomLeft()))

    def _blocker_menu(self, anker):
        menu = QMenu(self)
        menu.addAction(icons.icon("sliders", self._colors["text"]), "Regeln …",
                       self._edit_blocker)
        menu.addAction(icons.icon("info", self._colors["text"]), "Warum eingebaut?",
                       self._explain_blocker)
        menu.exec(anker.mapToGlobal(anker.rect().bottomLeft()))

    def _explain_blocker(self):
        hinweis(
            self, "Eingebaute Erweiterung",
            "Der Blocker ist kein Userscript.",
            detail="Er hängt am Request-Interceptor und stoppt Anfragen, bevor "
                   "sie rausgehen. Ein Userscript läuft erst in der fertigen "
                   "Seite und sieht den Netzwerkverkehr gar nicht — es könnte "
                   "nur noch leere Flächen ausblenden. Deshalb steckt er fest "
                   "in der App und lässt sich nicht entfernen, nur abschalten.")

    def _edit_blocker(self):
        dlg = BlockerSettingsDialog(self._blocker, self._colors, self)
        if dlg.exec() == QDialog.Accepted:
            self._blocker = dlg.werte
            self.reload_scripts()

    def _show_details(self, script):
        ScriptDetailsDialog(script, self._colors, self).exec()

    def _set_pinned(self, filename, an):
        if an:
            self._pinned.add(filename)
        else:
            self._pinned.discard(filename)

    def _remove_script(self, script):
        if not frage_ja_nein(
                self, "Erweiterung entfernen",
                f"„{script.name}“ wirklich entfernen?",
                f"Die Datei {script.filename} wird gelöscht — rückgängig "
                "machen lässt sich das nicht.",
                ja_text="Entfernen", nein_text="Behalten", standard_ja=False):
            return
        try:
            script.path.unlink()
        except OSError as fehler:
            frage_ja_nein(self, "Entfernen fehlgeschlagen",
                          f"{script.filename} liess sich nicht löschen.",
                          str(fehler), ja_text="Schliessen", nein_text="Schliessen")
            return
        self._disabled.discard(script.filename)
        self._pinned.discard(script.filename)
        self.reload_scripts()

    # ------------------------------------------------------------------

    def _open_folder(self):
        EXTENSIONS_DIR.mkdir(parents=True, exist_ok=True)
        self._reveal(None)

    def _reveal(self, path):
        """Ordner öffnen — mit der Datei markiert, wo die Plattform das kann.

        Die eigene Fassung hier gab dem Explorer `/select,` und den Pfad als
        zwei Argumente. Windows setzt daraus eine Befehlszeile mit Leerzeichen
        dazwischen, und die versteht der Explorer nicht: er öffnete wortlos
        „Dokumente". Jetzt macht es `core.paths` für alle an einer Stelle.
        """
        im_ordner_zeigen(path if path is not None else EXTENSIONS_DIR)

    def _apply(self):
        bekannt = {s.filename for s in self.scripts}
        self.settings["extensions_enabled"] = self.sw_master.isChecked()
        self.settings["extensions_disabled"] = sorted(self._disabled & bekannt)
        self.settings["extensions_pinned"] = sorted(
            p for p in self._pinned if p == BLOCKER_ID or p in bekannt)
        self.settings["blocker_enabled"] = self.card_blocker.switch.isChecked()
        self.settings.update(self._blocker)

        save_settings(self.settings)
        self.applied.emit(self.settings)
        self.accept()
