"""Der Reiter „NSFW-Galerie" — die Galerieoberfläche in der App.

Die Seite selbst ist unverändert die aus dem Projekt „Content NHUB"
(`nsfw_web/`); geliefert wird sie vom lokalen Server aus
`core/nsfw_server.py`. Hier steht nur, was dazwischen nötig ist: eine
Webansicht, ein eigenes Chromium-Profil und ein Platzhalter für den Fall,
dass der Galerieordner nicht stimmt.

Server und Ansicht entstehen erst beim ersten Öffnen des Reiters. Wer den
NSFW-Modus nur eingeschaltet, den Reiter aber nie angeklickt hat, hat auch
keinen laufenden Server und kein zweites Chromium-Profil im Speicher.
"""

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QFrame, QStackedWidget, QWidget

from core.nsfw_server import NsfwServer

from .theme import SP_2, SP_3, SP_4
from .widgets import Button, Label, PowerDial, hbox, vbox


class _WeiterleitungsSeite(QWebEnginePage):
    """Eine Seite, die nur die Adresse abfängt und sich dann verabschiedet.

    Chromium verlangt für ein `target="_blank"` eine Seite, in der es die
    Adresse öffnen kann — die Adresse selbst gibt es dabei nicht heraus.
    Also bekommt es diese hier, die beim ersten Ladeversuch abwinkt und die
    Adresse stattdessen weiterreicht.
    """

    def __init__(self, profil, eltern, weiterreichen):
        super().__init__(profil, eltern)
        self._weiterreichen = weiterreichen

    def acceptNavigationRequest(self, url, _typ, _haupt):
        self._weiterreichen(url.toString())
        self.deleteLater()
        return False


class _GalerieSeite(QWebEnginePage):
    """Die Galerie selbst — Links nach draussen gehen in den App-Browser."""

    def __init__(self, profil, eltern, weiterreichen):
        super().__init__(profil, eltern)
        self._weiterreichen = weiterreichen

    def createWindow(self, _typ):
        # Die Link-Ablage öffnet ihre Einträge mit `target="_blank"`. Ohne
        # diese Weiche täte der Knopf schlicht nichts: QtWebEngine hat kein
        # Fenster, in dem es die Seite zeigen könnte, und der eingebaute
        # Browser der App ist ohnehin der richtige Ort dafür.
        return _WeiterleitungsSeite(self.profile(), self, self._weiterreichen)

    def javaScriptConsoleMessage(self, _stufe, _text, _zeile, _quelle):
        """Die Konsole der Galerie gehört nicht ins Protokoll der App."""


class NsfwGalleryPage(QWidget):
    """Seite „NSFW-Galerie" im Hauptfenster."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx                      # das MainWindow
        self._colors = None
        self.server = None
        self.view = None
        self._profile = None
        self._geladen = False

        self._build()

    # ------------------------------------------------------------------

    def _build(self):
        root = vbox(self, spacing=SP_3)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        # Seite 0: der ausgeschaltete Zustand. Derselbe Ring wie im
        # Proxy-Fenster — dort steht er für dieselbe Art Sache: etwas, das
        # läuft oder eben nicht, und das man bewusst anschaltet.
        halter = QWidget()
        hl = vbox(halter, spacing=SP_4)
        hl.addStretch(1)

        ring = hbox()
        ring.addStretch(1)
        self.dial = PowerDial()
        self.dial.setze_symbol("power")
        self.dial.setToolTip("Galerie starten")
        # Der Ring ist selbst gezeichnet und trägt keine Beschriftung — ohne
        # diesen Namen wäre er für Screenreader ein namenloser Knopf.
        self.dial.setAccessibleName("Galerie starten")
        self.dial.clicked.connect(self._dial_gedrueckt)
        ring.addWidget(self.dial)
        ring.addStretch(1)
        hl.addLayout(ring)

        self.lbl_titel = Label("Galerie ist aus", role="emptyTitle")
        self.lbl_titel.setAlignment(Qt.AlignCenter)
        hl.addWidget(self.lbl_titel)

        self.lbl_text = Label("", role="emptyBody", wrap=True)
        self.lbl_text.setAlignment(Qt.AlignCenter)
        hl.addWidget(self.lbl_text)

        knöpfe = hbox(spacing=SP_3)
        knöpfe.addStretch(1)
        self.btn_einstellungen = Button(
            "Einstellungen öffnen", "sliders",
            on_click=lambda: self.ctx.open_settings())
        knöpfe.addWidget(self.btn_einstellungen)
        self.btn_erneut = Button("Erneut prüfen", "refresh", on_click=self.activate)
        knöpfe.addWidget(self.btn_erneut)
        knöpfe.addStretch(1)
        hl.addLayout(knöpfe)
        hl.addStretch(1)
        self.stack.addWidget(halter)

        # Seite 1: schlanke Leiste zum Abschalten, darunter die Webansicht.
        laufend = QWidget()
        ll = vbox(laufend, spacing=SP_2)

        leiste = hbox(spacing=SP_3)
        self.btn_aus = Button("Galerie stoppen", "power",
                              tooltip="Server beenden — die Galerie läuft dann "
                                      "nicht mehr im Hintergrund",
                              on_click=self.ausschalten)
        leiste.addWidget(self.btn_aus)
        self.lbl_läuft = Label("", role="hint")
        leiste.addWidget(self.lbl_läuft)
        leiste.addStretch(1)
        ll.addLayout(leiste)

        rahmen = QFrame()
        rahmen.setObjectName("card")
        self._rahmen_layout = vbox(rahmen, margins=(1, 1, 1, 1), spacing=0)
        self._rahmen = rahmen
        ll.addWidget(rahmen, 1)
        self.stack.addWidget(laufend)

    # -- Profil und Ansicht ----------------------------------------------

    def _profil(self):
        """Eigenes, dauerhaftes Chromium-Profil für die Galerie.

        Getrennt vom Profil des eingebauten Browsers: dort schalten die
        Browsereinstellungen JavaScript und Bilder ab, und eine Galerie ohne
        JavaScript ist eine leere Seite. Dauerhaft, weil der „Panic"-Schalter
        seinen Zustand im `localStorage` ablegt und ihn über einen Neustart
        retten soll.
        """
        if self._profile is None:
            from core.paths import profil_dir

            ordner = Path(profil_dir()) / "nsfw"
            ordner.mkdir(parents=True, exist_ok=True)
            self._profile = QWebEngineProfile("ReuseNsfw", self)
            self._profile.setPersistentStoragePath(str(ordner))
            self._profile.setCachePath(str(ordner / "cache"))
            self._profile.setPersistentCookiesPolicy(
                QWebEngineProfile.AllowPersistentCookies)
            s = self._profile.settings()
            s.setAttribute(QWebEngineSettings.JavascriptEnabled, True)
            s.setAttribute(QWebEngineSettings.AutoLoadImages, True)
            s.setAttribute(QWebEngineSettings.PlaybackRequiresUserGesture, False)
            s.setAttribute(QWebEngineSettings.ScrollAnimatorEnabled, True)
            s.setAttribute(QWebEngineSettings.LocalStorageEnabled, True)
        return self._profile

    def _ansicht(self):
        if self.view is None:
            self.view = QWebEngineView(self._rahmen)
            self.view.setPage(_GalerieSeite(self._profil(), self.view,
                                            self._nach_aussen_oeffnen))
            self._rahmen_layout.addWidget(self.view)
        return self.view

    def _nach_aussen_oeffnen(self, adresse):
        """Einen Link aus der Galerie im eingebauten Browser öffnen."""
        if not adresse or adresse.startswith(("about:", "chrome:")):
            return
        # Nur nach draussen: ein Sprung innerhalb der Galerie (etwa auf
        # create.html) gehört in die Galerie selbst, nicht in den Browser.
        eigen = self.server.url() if self.server else ""
        if eigen and adresse.startswith(eigen):
            if self.view is not None:
                self.view.setUrl(QUrl(adresse))
            return
        self.ctx.open_in_browser(adresse, new_tab=True)

    # -- Lebenszyklus ----------------------------------------------------

    def activate(self):
        """Beim Öffnen des Reiters: nachsehen, nicht starten.

        Der Server läuft erst, wenn er angeschaltet wird. Ein Reiter, den man
        einmal angeklickt hat, soll nicht den Rest der Sitzung im Hintergrund
        Dateien ausliefern.
        """
        pfad = (self.ctx.settings.get("nsfw_gallery_pfad") or "").strip()

        if self.server is None:
            self.server = NsfwServer(pfad, log_callback=self._log)
        else:
            self.server.set_gallery_root(pfad)

        if self.server.running:
            return self._laufend_zeigen()

        if not pfad:
            return self._aus_zeigen(
                "Galerieordner fehlt",
                "Trage in den Einstellungen unter „NSFW“ den Ordner ein, in dem "
                "die Galerie-Unterordner liegen.", bereit=False)
        if not Path(pfad).is_dir():
            return self._aus_zeigen(
                "Galerieordner nicht gefunden",
                f"„{pfad}“ gibt es nicht mehr. Prüfe den Pfad in den Einstellungen.",
                bereit=False)
        if not self.server.bereit():
            return self._aus_zeigen(
                "Oberfläche fehlt",
                "Der Ordner „nsfw_web“ mit der Galerieoberfläche wurde nicht "
                "mitgeliefert. Ohne ihn kann die Seite nicht angezeigt werden.",
                bereit=False)

        anzahl = sum(1 for e in Path(pfad).iterdir() if e.is_dir())
        self._aus_zeigen(
            "Galerie ist aus",
            f"{anzahl} Galerie{'n' if anzahl != 1 else ''} bereit. "
            "Zum Anschalten den Ring drücken — vorher läuft nichts und es wird "
            "nichts ausgeliefert.", bereit=True)

    def einschalten(self):
        """Server starten und die Galerie anzeigen."""
        if self.server is None or self.server.running:
            return
        try:
            self.server.start(self.ctx.settings.get("nsfw_port", 0))
        except OSError as e:
            return self._aus_zeigen("Server startet nicht", str(e), bereit=True)
        # Für das nächste Mal merken — beim Beenden schreibt das Hauptfenster
        # die Einstellungen ohnehin weg.
        self.ctx.settings["nsfw_port"] = self.server.port

        ansicht = self._ansicht()
        if not self._geladen:
            ansicht.setUrl(QUrl(self.server.url()))
            self._geladen = True
        self._laufend_zeigen()
        ansicht.show()

    def ausschalten(self):
        """Server beenden und die Ansicht abbauen.

        Die Ansicht wird mit abgeräumt, nicht nur versteckt: sie hielte sonst
        Bilder im Speicher und zeigte beim nächsten Anschalten eine Seite, die
        zu einem längst beendeten Server gehört.
        """
        self._ansicht_abbauen()
        if self.server is not None:
            self.server.stop()
        self.activate()

    def _dial_gedrueckt(self):
        # Der Ring ist ein Umschalter; im Aus-Zustand ist nur „an" möglich.
        if self.dial.isChecked() and self.dial.isEnabled():
            self.einschalten()
        else:
            self.dial.setChecked(False)

    def _laufend_zeigen(self):
        self.dial.setChecked(True)
        self.lbl_läuft.setText(f"Läuft auf {self.server.url().rstrip('/')} — "
                               "nur auf diesem Rechner erreichbar")
        self.stack.setCurrentIndex(1)

    def _aus_zeigen(self, titel, text, bereit):
        """Den Aus-Zustand zeigen. `bereit` heisst: der Ring ist bedienbar."""
        # Die Statuszeile mitleeren: sie stünde sonst mit der Adresse eines
        # längst beendeten Servers da, sobald man wieder anschaltet.
        self.lbl_läuft.setText("")
        self.dial.setChecked(False)
        self.dial.setEnabled(bereit)
        self.dial.setToolTip("Galerie starten" if bereit
                             else "Erst den Galerieordner in den Einstellungen setzen")
        self.lbl_titel.setText(titel)
        self.lbl_text.setText(text)
        self.btn_einstellungen.setVisible(not bereit)
        self.btn_erneut.setVisible(not bereit)
        self.stack.setCurrentIndex(0)

    def on_settings_changed(self, settings):
        """Nach dem Speichern: geänderter Pfad wirkt ohne Neustart."""
        if self.server is None:
            return
        pfad = (settings.get("nsfw_gallery_pfad") or "").strip()
        alt = str(self.server.gallery_root or "")
        if Path(pfad or ".") == Path(alt or ".."):
            return
        self.server.set_gallery_root(pfad)
        if self.server.running and self.view is not None:
            # Die Seite hält die Ordnerliste im Speicher — nach einem
            # Ordnerwechsel zeigte sie sonst weiter die alte.
            self.view.reload()
        elif self.ctx.current_page == "nsfw":
            self.activate()     # Zählung und Hinweis im Aus-Zustand nachziehen

    def shutdown(self):
        """Ansicht abbauen und Server stoppen.

        Wird auch aufgerufen, wenn der NSFW-Modus abgeschaltet wird: dann
        soll nichts mehr laufen, was Galeriedateien ausliefert.
        """
        self._ansicht_abbauen()
        if self.server is not None:
            self.server.stop()
        self.dial.setChecked(False)
        self.stack.setCurrentIndex(0)

    # -- Kleinkram --------------------------------------------------------

    def _ansicht_abbauen(self):
        if self.view is not None:
            try:
                self.view.stop()
                self.view.setPage(None)
                self.view.setParent(None)
                self.view.deleteLater()
            except RuntimeError:
                pass
            self.view = None
        self._geladen = False

    def _log(self, text, stufe="info"):
        if hasattr(self.ctx, "log"):
            self.ctx.log(text, stufe)

    def apply_palette(self, c):
        self._colors = c
