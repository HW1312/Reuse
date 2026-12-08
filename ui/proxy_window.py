"""Proxys als eigene kleine App — Steuerung und Einstellungen in einem Fenster.

Zwei Ansichten, die sich abwechseln:

  * **Steuerung** — grosser Schalter, Zahlen, Rotationsart, Prüfen.
  * **Einstellungen** (Zahnrad) — Proxys hinzufügen und entfernen, Einsatzorte
    wählen. Bewusst *in* diesem Fenster statt in einem zweiten Dialog: es ist
    dieselbe Sache, und ein Fenster, das ein weiteres Fenster öffnet, fühlt
    sich nicht wie eine App an.

Das Fenster bleibt über dem Hauptfenster liegen, damit man während einer
laufenden Lead-Suche umschalten kann, ohne die Seite zu verlassen.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QStackedWidget,
    QWidget,
)

from core.proxies import DEFAULT_CHECK_URL, ROTATION_MODES, parse_proxy_list

from . import aufnahmeschutz
from .rahmen import Griffleiste, RahmenlosMixin
from .theme import SP_2, SP_3, SP_4
from .widgets import (Button, IconButton, Label, PowerDial, Switch,
                      apply_palette_recursive, divider, hbox, vbox)


class _Kennzahl(QWidget):
    """Grosse Zahl mit kleiner Beschriftung darunter."""

    def __init__(self, wert, beschriftung, gross=True, parent=None):
        super().__init__(parent)
        lay = vbox(self, spacing=0)
        lay.setAlignment(Qt.AlignCenter)
        self.lbl_wert = Label(wert)
        self.lbl_wert.setObjectName("proxyZahlGross" if gross else "proxyZahlKlein")
        self.lbl_wert.setAlignment(Qt.AlignCenter)
        self.lbl_text = Label(beschriftung)
        self.lbl_text.setObjectName("proxyZahlText")
        self.lbl_text.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.lbl_wert)
        lay.addWidget(self.lbl_text)

    def setze(self, wert):
        self.lbl_wert.setText(str(wert))


ZUSTAND_TEXT = {"ok": "erreichbar", "fail": "nicht erreichbar",
                "checking": "wird geprüft …", "unknown": "ungeprüft"}


class ProxyZeile(QFrame):
    """Ein Proxy in der Liste: Zustand, Adresse, Messwert, Entfernen."""

    def __init__(self, proxy, beim_entfernen, parent=None):
        super().__init__(parent)
        self.setObjectName("proxyZeile")
        self.setProperty("zustand", proxy.status)
        lay = hbox(self, margins=(SP_2, 4, 4, 4), spacing=SP_2)

        punkt = Label("●")
        punkt.setObjectName("proxyPunkt")
        punkt.setProperty("zustand", {"ok": "on", "fail": "bad",
                                      "checking": "warn"}.get(proxy.status, ""))
        lay.addWidget(punkt)

        text = vbox(spacing=0)
        adresse = Label(f"{proxy.host}:{proxy.port}")
        adresse.setObjectName("proxyZeileName")
        text.addWidget(adresse)

        teile = [proxy.scheme]
        if proxy.username:
            teile.append(proxy.username)
        teile.append(ZUSTAND_TEXT.get(proxy.status, proxy.status))
        if proxy.latency_ms is not None:
            teile.append(f"{proxy.latency_ms} ms")
        if proxy.exit_ip:
            teile.append(proxy.exit_ip)
        unten = Label(" · ".join(teile))
        unten.setObjectName("proxyZeileMeta")
        text.addWidget(unten)
        lay.addLayout(text, 1)

        if proxy.error:
            self.setToolTip(proxy.error)

        lay.addWidget(IconButton("trash", f"{proxy.host}:{proxy.port} entfernen", size=14,
                                 on_click=lambda: beim_entfernen(proxy.key)))

    def apply_palette(self, colors):
        pass


class ProxyWindow(RahmenlosMixin, QWidget):
    """Kleines Fenster mit Steuerung und Einstellungen."""

    geaendert = Signal()            # Einstellungen wurden verändert
    stream_proof_changed = Signal(bool)

    def __init__(self, ctx, stream_proof=False, parent=None):
        # Ohne Systemrahmen wie die übrigen Fenster — siehe `ui/rahmen.py`.
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint)
        self.ctx = ctx
        self._stream_proof_start = bool(stream_proof)
        self.setWindowTitle("Proxys")
        self.setObjectName("proxyWindow")
        self.setMinimumWidth(340)
        self.resize(384, 660)
        self._laden_laeuft = False
        self._colors = None

        from .tasks import ProxyCheckTask
        self.check_task = ProxyCheckTask(self)
        self.check_task.checked.connect(self._einer_geprueft)
        self.check_task.finished.connect(self._pruefung_fertig)

        self._build()
        self.aktualisieren()
        # Der Inhalt sitzt hinter den Rändern des Layouts — die Kanten gehören
        # dem Fenster selbst, weitere Flächen sind nicht anzumelden.
        self.rahmen_einrichten()

    # ------------------------------------------------------------------

    def _build(self):
        aussen = vbox(self, margins=(SP_4, SP_4, SP_4, SP_4), spacing=SP_3)

        # Zugleich die Fläche, an der das Fenster gezogen wird. Vollbild gibt
        # es hier nicht: eine 384 Pixel breite Leiste über den ganzen
        # Bildschirm gezogen sähe nach einem Versehen aus.
        leiste = Griffleiste("proxyHeader", vollbild=False, parent=self)
        kopf = hbox(leiste, spacing=SP_2)
        self.btn_zurueck = IconButton("arrow-left", "Zurück zur Steuerung",
                                      on_click=lambda: self._zeige(0))
        self.btn_zurueck.hide()
        kopf.addWidget(self.btn_zurueck)
        self.lbl_titel = Label("Proxys", role="pageTitle")
        self.lbl_titel.setObjectName("proxyKopf")
        kopf.addWidget(self.lbl_titel)
        kopf.addStretch(1)
        self.btn_verwaltung = IconButton(
            "sliders", "Proxys hinzufügen und entfernen, Einsatz festlegen",
            on_click=lambda: self._zeige(1))
        kopf.addWidget(self.btn_verwaltung)

        self.btn_schutz = aufnahmeschutz.SchutzKnopf(self._stream_proof_start)
        self.btn_schutz.toggled.connect(self.stream_proof_changed)
        kopf.addWidget(self.btn_schutz)

        # Ab hier steht, was sonst der Systemrahmen trüge.
        kopf.addWidget(divider(vertical=True))
        kopf.addWidget(IconButton("minus", "Minimieren", on_click=self.showMinimized))
        kopf.addWidget(IconButton("x", "Schliessen", on_click=self.close))
        aussen.addWidget(leiste)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._seite_steuerung())
        self.stack.addWidget(self._seite_einstellungen())
        aussen.addWidget(self.stack, 1)

    def _zeige(self, index):
        self.stack.setCurrentIndex(index)
        self.btn_zurueck.setVisible(index == 1)
        self.btn_verwaltung.setVisible(index == 0)
        self.lbl_titel.setText("Proxys" if index == 0 else "Einstellungen")
        if index == 1:
            self._liste_neu()

    def _seite_steuerung(self):
        seite = QWidget()
        lay = vbox(seite, spacing=SP_4)

        self.dial = PowerDial()
        self.dial.toggled.connect(self._schalter_umgelegt)
        rahmen = hbox()
        rahmen.addStretch(1)
        rahmen.addWidget(self.dial)
        rahmen.addStretch(1)
        lay.addLayout(rahmen)

        lay.addWidget(divider())

        gross = hbox(spacing=0)
        self.kz_gesamt = _Kennzahl("0", "Proxys")
        self.kz_aktiv = _Kennzahl("0", "erreichbar")
        gross.addWidget(self.kz_gesamt, 1)
        gross.addWidget(divider(vertical=True))
        gross.addWidget(self.kz_aktiv, 1)
        lay.addLayout(gross)

        lay.addWidget(divider())

        self.lbl_zustand = Label("Zustand", role="sectionTitle")
        self.lbl_zustand.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.lbl_zustand)

        klein = hbox(spacing=0)
        self.kz_ok = _Kennzahl("0", "OK", gross=False)
        self.kz_fehler = _Kennzahl("0", "Fehler", gross=False)
        self.kz_offen = _Kennzahl("0", "ungeprüft", gross=False)
        self.kz_nutzung = _Kennzahl("0", "Abrufe", gross=False)
        for w in (self.kz_ok, self.kz_fehler, self.kz_offen, self.kz_nutzung):
            klein.addWidget(w, 1)
        lay.addLayout(klein)

        lay.addStretch(1)
        lay.addWidget(divider())

        # Immer bedienbar, „Aus" steht mit drin: das Klappfeld allein genügt,
        # um den Betrieb umzustellen — man muss nicht erst einschalten.
        art = vbox(spacing=3)
        art.addWidget(Label("Rotation", role="metaKey"))
        self.cmb_modus = QComboBox()
        self.cmb_modus.setObjectName("proxyModus")
        for schluessel, text in ROTATION_MODES.items():
            self.cmb_modus.addItem(text, schluessel)
        self.cmb_modus.currentIndexChanged.connect(self._modus_gewechselt)
        self.cmb_modus.setToolTip("Bestimmt, welcher Proxy bei der nächsten "
                                  "Anfrage benutzt wird.")
        art.addWidget(self.cmb_modus)
        lay.addLayout(art)

        laeuft = hbox(spacing=SP_2)
        laeuft.addWidget(Label("Läuft über", role="metaKey"))
        laeuft.addStretch(1)
        self.lbl_aktuell = Label("—")
        self.lbl_aktuell.setObjectName("proxyAktuell")
        laeuft.addWidget(self.lbl_aktuell)
        # Für die Scraper rotiert der Pool bei jeder Anfrage von selbst; der
        # Browser hängt dagegen an einem anwendungsweiten Proxy und muss von
        # Hand weitergeschaltet werden.
        self.btn_weiter = IconButton(
            "refresh", "Browser auf den nächsten Proxy umstellen", size=15,
            on_click=self._naechster_proxy)
        self.btn_weiter.setObjectName("sidebarToggle")
        laeuft.addWidget(self.btn_weiter)
        lay.addLayout(laeuft)

        self.btn_pruefen = Button("Alle prüfen", "refresh", variant="secondary",
                                  on_click=self._pruefen)
        lay.addWidget(self.btn_pruefen)

        self.lbl_hinweis = Label("", role="hint")
        self.lbl_hinweis.setWordWrap(True)
        self.lbl_hinweis.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.lbl_hinweis)
        return seite

    # -- Einstellungen, in derselben Fensterhülle ----------------------

    def _seite_einstellungen(self):
        seite = QWidget()
        lay = vbox(seite, spacing=SP_3)

        lay.addWidget(Label("Hinzufügen", role="metaKey"))
        self.eingabe = QPlainTextEdit()
        self.eingabe.setObjectName("proxyEingabe")
        self.eingabe.setPlaceholderText("host:port:benutzer:passwort\nhost:port\n"
                                        "socks5://host:1080")
        self.eingabe.setFixedHeight(62)
        lay.addWidget(self.eingabe)

        knoepfe = hbox(spacing=SP_2)
        knoepfe.addWidget(Button("Einfügen", "clipboard", on_click=self._aus_zwischenablage))
        knoepfe.addStretch(1)
        knoepfe.addWidget(Button("Hinzufügen", "plus", variant="primary",
                                 on_click=self._hinzufuegen))
        lay.addLayout(knoepfe)

        lay.addWidget(divider())

        kopf = hbox(spacing=SP_2)
        kopf.addWidget(Label("Liste", role="metaKey"))
        kopf.addStretch(1)
        self.lbl_anzahl = Label("", role="hint")
        kopf.addWidget(self.lbl_anzahl)
        lay.addLayout(kopf)

        self._listen_inhalt = QWidget()
        self._listen_lay = vbox(self._listen_inhalt, spacing=2)
        self._listen_lay.addStretch(1)
        roll = QScrollArea()
        roll.setObjectName("searchScroll")
        roll.setWidget(self._listen_inhalt)
        roll.setWidgetResizable(True)
        roll.setFrameShape(QFrame.NoFrame)
        roll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lay.addWidget(roll, 1)

        lay.addWidget(divider())
        lay.addWidget(Label("Einsatz", role="metaKey"))
        self.sw_scraper = self._schalterzeile(
            lay, "Für Medien- und Lead-Suche", "proxy_for_scraper", True)
        self.sw_browser = self._schalterzeile(
            lay, "Auch für den Browser", "proxy_for_browser", False,
            hinweis="QtWebEngine kennt nur einen anwendungsweiten Proxy — die "
                    "Rotation wirkt erst bei der nächsten Navigation.")
        self.sw_skip = self._schalterzeile(
            lay, "Defekte überspringen", "proxy_skip_failed", True)

        lay.addWidget(Label("Prüf-Adresse", role="metaKey"))
        self.eing_pruefurl = QLineEdit(self.ctx.settings.get("proxy_check_url", ""))
        self.eing_pruefurl.setPlaceholderText(DEFAULT_CHECK_URL)
        self.eing_pruefurl.setToolTip(
            "Diese Adresse wird beim Prüfen über jeden Proxy abgerufen. "
            "Antwortet sie mit einer IP, gilt der Proxy als erreichbar.")
        self.eing_pruefurl.editingFinished.connect(self._pruefurl_gesetzt)
        lay.addWidget(self.eing_pruefurl)
        return seite

    def _pruefurl_gesetzt(self):
        wert = self.eing_pruefurl.text().strip() or DEFAULT_CHECK_URL
        if wert == self.ctx.settings.get("proxy_check_url"):
            return
        self.ctx.settings["proxy_check_url"] = wert
        self.eing_pruefurl.setText(wert)
        self.ctx.speichern_und_melden()

    def _schalterzeile(self, lay, text, schluessel, standard, hinweis=None):
        zeile = hbox(spacing=SP_2)
        beschriftung = Label(text)
        beschriftung.setObjectName("proxyOptionText")
        if hinweis:
            beschriftung.setToolTip(hinweis)
        zeile.addWidget(beschriftung)
        zeile.addStretch(1)
        schalter = Switch(bool(self.ctx.settings.get(schluessel, standard)), tooltip=hinweis)
        schalter.toggled.connect(lambda an, k=schluessel: self._option_gesetzt(k, an))
        zeile.addWidget(schalter)
        lay.addLayout(zeile)
        return schalter

    def _option_gesetzt(self, schluessel, an):
        if self._laden_laeuft:
            return
        self.ctx.settings[schluessel] = bool(an)
        if schluessel == "proxy_skip_failed":
            self.pool.skip_failed = bool(an)
        self.ctx.speichern_und_melden()
        self.geaendert.emit()

    def _aus_zwischenablage(self):
        text = QGuiApplication.clipboard().text()
        if text.strip():
            self.eingabe.setPlainText(text)

    def _hinzufuegen(self):
        roh = self.eingabe.toPlainText().strip()
        if not roh:
            return
        neue, schlechte = parse_proxy_list(roh)
        dazu = self.pool.add(neue)
        self.ctx.settings["proxies"] = [p.to_line() for p in self.pool.proxies]
        self.ctx.speichern_und_melden()
        self.eingabe.clear()
        teile = [f"{dazu} hinzugefügt"]
        if len(neue) - dazu:
            teile.append(f"{len(neue) - dazu} schon vorhanden")
        if schlechte:
            teile.append(f"{len(schlechte)} unlesbar")
        self.lbl_anzahl.setText(" · ".join(teile))
        self._liste_neu()
        self.aktualisieren()
        self.geaendert.emit()

    def _entfernen(self, key):
        self.pool.remove([key])
        self.ctx.settings["proxies"] = [p.to_line() for p in self.pool.proxies]
        self.ctx.speichern_und_melden()
        self._liste_neu()
        self.aktualisieren()
        self.geaendert.emit()

    def _liste_neu(self):
        while self._listen_lay.count() > 1:          # der Abstandhalter bleibt
            eintrag = self._listen_lay.takeAt(0)
            widget = eintrag.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        for proxy in self.pool.proxies:
            zeile = ProxyZeile(proxy, self._entfernen, self._listen_inhalt)
            self._listen_lay.insertWidget(self._listen_lay.count() - 1, zeile)
            zeile.show()        # mit gesetztem Eltern-Widget sonst unsichtbar
            if self._colors:
                apply_palette_recursive(zeile, self._colors)
        if not self.lbl_anzahl.text() or "hinzugefügt" not in self.lbl_anzahl.text():
            self.lbl_anzahl.setText(f"{len(self.pool.proxies)} gespeichert")

    # ------------------------------------------------------------------

    @property
    def pool(self):
        return self.ctx.proxy_pool

    def _schalter_umgelegt(self, an):
        if self._laden_laeuft:
            return
        if an and not len(self.pool):
            # Ohne Proxys hat „An" keine Wirkung — ehrlich sagen statt so tun.
            self.dial.setChecked(False)
            self.lbl_hinweis.setText("Noch kein Proxy hinterlegt — über das Zahnrad "
                                     "oben rechts hinzufügen.")
            return
        # Das Klappfeld zeigt jetzt auch „Aus". Beim Einschalten darf deshalb
        # nicht blind sein Wert übernommen werden — sonst schaltet der
        # Schalter auf „Aus" ein und tut damit gar nichts.
        modus = self.cmb_modus.currentData()
        if modus in (None, "off"):
            modus = self._letzter_aktiver_modus()
        self.ctx.settings["proxy_mode"] = modus if an else "off"
        self.pool.mode = modus if an else "off"
        self.ctx.speichern_und_melden()
        self.aktualisieren()
        self.geaendert.emit()

    def _modus_gewechselt(self, _index):
        if self._laden_laeuft:
            return
        modus = self.cmb_modus.currentData() or "off"
        if modus != "off" and not len(self.pool):
            self.lbl_hinweis.setText("Noch kein Proxy hinterlegt — über das Zahnrad "
                                     "oben rechts hinzufügen.")
        self.ctx.settings["proxy_mode"] = modus
        self.pool.mode = modus
        self.ctx.speichern_und_melden()
        self.aktualisieren()
        self.geaendert.emit()

    def _naechster_proxy(self):
        gewechselt = self.ctx.browser.rotate_proxy(announce=True)
        if gewechselt is None:
            self.lbl_hinweis.setText("Der Browser benutzt gerade keine Proxys — "
                                     "unter Einstellungen einschalten.")
        self.aktualisieren()

    def _pruefen(self):
        if self.check_task.is_running():
            self.check_task.cancel()
            return
        ziele = list(self.pool.proxies)
        if not ziele:
            self.lbl_hinweis.setText("Nichts zu prüfen.")
            return
        for p in ziele:
            p.status = "checking"
        self.btn_pruefen.setText("Prüfung abbrechen")
        self.lbl_hinweis.setText(f"Prüfe {len(ziele)} Proxys …")
        self.check_task.start(ziele, timeout=12,
                              url=self.ctx.settings.get("proxy_check_url"))
        self.aktualisieren()

    def _einer_geprueft(self, _key, _proxy):
        self.aktualisieren()
        if self.stack.currentIndex() == 1:
            self._liste_neu()

    def _pruefung_fertig(self, ok, gesamt):
        self.btn_pruefen.setText("Alle prüfen")
        self.lbl_hinweis.setText(f"{ok} von {gesamt} erreichbar.")
        self.ctx.settings["proxies"] = [p.to_line() for p in self.pool.proxies]
        self.ctx.speichern_und_melden()
        self.aktualisieren()
        if self.stack.currentIndex() == 1:
            self._liste_neu()
        self.geaendert.emit()

    # ------------------------------------------------------------------

    def aktualisieren(self):
        """Zahlen, Schalter und Beschriftungen an den Pool angleichen."""
        self._laden_laeuft = True
        try:
            zahlen = self.pool.stats()
            modus = zahlen["mode"]
            # „An" ohne einen einzigen Proxy wäre eine Lüge: geleitet wird
            # dann nichts. Also gilt der Schalter erst mit Bestand als an.
            leer = zahlen["total"] == 0
            an = modus != "off" and not leer

            self.dial.setChecked(an)
            if an:
                self.dial.setze_text("An", ROTATION_MODES.get(modus, modus).split("—")[0].strip())
            elif leer:
                self.dial.setze_text("Aus", "kein Proxy hinterlegt")
            else:
                self.dial.setze_text("Aus", "Direktverbindung")

            if leer and not self.lbl_hinweis.text():
                self.lbl_hinweis.setText("Noch kein Proxy hinterlegt — über das Zahnrad "
                                         "oben rechts hinzufügen.")
            elif not leer and "hinterlegt" in self.lbl_hinweis.text():
                self.lbl_hinweis.clear()

            # Das Klappfeld zeigt immer den echten Modus, auch „Aus", und
            # bleibt bedienbar — es ist der zweite Weg, den Betrieb umzustellen.
            index = self.cmb_modus.findData(modus)
            if index >= 0:
                self.cmb_modus.setCurrentIndex(index)

            self.kz_gesamt.setze(zahlen["total"])
            self.kz_aktiv.setze(zahlen["ok"])
            self.kz_ok.setze(zahlen["ok"])
            self.kz_fehler.setze(zahlen["fail"])
            self.kz_offen.setze(zahlen["unknown"])
            self.kz_nutzung.setze(sum(p.uses for p in self.pool.proxies))

            if not an:
                self.lbl_aktuell.setText("Direktverbindung")
            elif modus == "sticky":
                brauchbar = [p for p in self.pool.proxies if p.status != "fail"]
                self.lbl_aktuell.setText(brauchbar[0].label if brauchbar else "—")
            else:
                self.lbl_aktuell.setText(f"{zahlen['total']} im Wechsel")

            self.btn_pruefen.setEnabled(bool(zahlen["total"]))
        finally:
            self._laden_laeuft = False

    def _letzter_aktiver_modus(self):
        gemerkt = self.ctx.settings.get("proxy_last_mode", "round")
        return gemerkt if gemerkt in ROTATION_MODES and gemerkt != "off" else "round"

    def apply_palette(self, colors):
        # Merken, weil Listenzeilen erst später entstehen — ohne Palette
        # blieben ihre Icons in der Standardfarbe und wären unsichtbar.
        self._colors = colors
        self.rahmen_flaeche_faerben(colors["bg"])
        self.dial.apply_palette(colors)

    def closeEvent(self, event):
        self.rahmen_abbauen()
        if self.check_task.is_running():
            self.check_task.cancel()
        super().closeEvent(event)


class ProxyStatusBar(QFrame):
    """Kompakte Anzeige samt Knopf, der das Proxy-Fenster öffnet."""

    def __init__(self, on_open=None, parent=None):
        super().__init__(parent)
        self.setObjectName("proxyStatusBar")
        lay = hbox(self, margins=(SP_2, 3, 3, 3), spacing=SP_2)

        self.punkt = Label("●")
        self.punkt.setObjectName("proxyPunkt")
        lay.addWidget(self.punkt)

        self.lbl = Label("Proxys aus")
        self.lbl.setObjectName("proxyStatusText")
        lay.addWidget(self.lbl)

        self.btn = IconButton("route", "Proxy-Fenster öffnen  (Strg+P)", size=15,
                              on_click=on_open or (lambda: None))
        self.btn.setObjectName("sidebarToggle")
        lay.addWidget(self.btn)

    def aktualisieren(self, settings, pool):
        modus = (pool.mode if pool else settings.get("proxy_mode", "off")) or "off"
        gesamt = len(pool) if pool else 0
        an = modus != "off" and gesamt > 0
        fuer_scraper = settings.get("proxy_for_scraper", True)

        if not an:
            text, zustand = "Proxys aus — direkte Verbindung", "off"
        elif not fuer_scraper:
            text, zustand = f"{gesamt} Proxys, aber nicht für die Suche", "warn"
        else:
            ok = pool.stats()["ok"]
            kurz = ROTATION_MODES.get(modus, modus).split("—")[0].strip().lower()
            text, zustand = f"{gesamt} Proxys · {kurz} · {ok} geprüft", "on"

        self.lbl.setText(text)
        self.setToolTip(text + "\n\nKlick auf das Symbol öffnet die Proxy-Steuerung.")
        for widget in (self, self.punkt):
            widget.setProperty("zustand", zustand)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
