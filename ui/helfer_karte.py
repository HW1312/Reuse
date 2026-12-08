"""Die externen Helfer verwalten — Zustand, Holen, Entfernen.

Eine eigene Karte statt einer Zeile in den Einstellungen: hier passiert etwas,
das Zeit braucht und schiefgehen kann. Ein Download über hundert Megabyte will
einen Fortschritt zeigen und abbrechbar sein, und wenn er scheitert, will man
lesen können, woran.

**Alles Langsame läuft nebenher.** Schon das blosse Nachsehen ruft die beiden
Programme auf, um ihre Version zu erfahren — zwei Prozessstarts, die im
Zeichen-Thread als Ruckler zu sehen wären. Der Download erst recht.
"""

import threading

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QProgressBar, QWidget

from core import helfer, save_settings
from core.paths import im_ordner_zeigen

from .theme import SP_2, SP_3, SP_4
from .widgets import Button, Card, Label, MetaRow, frage_ja_nein, hbox, vbox


class HelferKarte(Card):
    """Zeigt yt-dlp und ffmpeg mit Zustand und den passenden Knöpfen."""

    zustand_da = Signal(object)          # Ergebnis von helfer.bestand()
    fortschritt_da = Signal(str, int, int)
    fertig = Signal(str, bool, str)      # schluessel, erfolg, meldung

    def __init__(self, ctx, parent=None):
        super().__init__("Externe Helfer", parent=parent, padding=SP_4, spacing=SP_3)
        self.ctx = ctx
        self._laeuft = None              # welcher Helfer gerade geladen wird
        self._abbrechen = False
        self._zeilen = {}

        self.add(Label(
            "Für Bilder und GIFs braucht es keines der beiden. Erst wenn ein "
            "Video als Stream ausgeliefert wird — in Bruchstücken statt als "
            "Datei —, kommt yt-dlp ins Spiel, und ffmpeg setzt Bild und Ton "
            "wieder zusammen. Beide sind freiwillig und lassen sich jederzeit "
            "wieder entfernen.", role="hint", wrap=True))

        for schluessel in ("yt-dlp", "ffmpeg"):
            self.add(self._zeile_bauen(schluessel))

        self.balken = QProgressBar()
        self.balken.setTextVisible(True)
        self.balken.hide()
        self.add(self.balken)

        self.lbl_meldung = Label("", role="hint", wrap=True)
        self.add(self.lbl_meldung)

        # Wer die Nachfrage einmal abgestellt hat, muss sie hier wiederfinden —
        # sonst ist „nicht mehr nachfragen" eine Einbahnstrasse.
        self.chk_fragen = QCheckBox("Beim Herunterladen von Streams nachfragen, "
                                    "wenn ein Helfer fehlt")
        self.chk_fragen.toggled.connect(self._fragen_umschalten)
        self.add(self.chk_fragen)

        self.zustand_da.connect(self._zustand_zeigen)
        self.fortschritt_da.connect(self._fortschritt_zeigen)
        self.fertig.connect(self._fertig)

    def _zeile_bauen(self, schluessel):
        spec = helfer.QUELLEN[schluessel]
        halter = QWidget()
        lay = vbox(halter, spacing=SP_2)

        # Statt des Kopier-Knopfes einer, der den Ordner öffnet. „2026.07.04 ·
        # eigener Ordner" ist keine Angabe, die man weitergibt — sie sagt, dass
        # da etwas liegt, und die naheliegende Frage ist: wo?
        zeile = MetaRow("package", spec["name"],
                        aktion=("folder", "Ordner öffnen",
                                lambda s=schluessel: self._ordner_zeigen(s)))
        zeile.set_value("wird geprüft …")
        zeile.knopf_aktiv(False)
        lay.addWidget(zeile)

        knoepfe = hbox(spacing=SP_2)
        knoepfe.addWidget(Label(spec["zweck"], role="hint", wrap=True), 1)
        btn_holen = Button(f"Installieren ({spec['etwa_mb']} MB)", "download",
                           on_click=lambda _=False, s=schluessel: self._holen(s))
        btn_weg = Button("Entfernen", "trash",
                         on_click=lambda _=False, s=schluessel: self._entfernen(s))
        knoepfe.addWidget(btn_holen)
        knoepfe.addWidget(btn_weg)
        lay.addLayout(knoepfe)

        self._zeilen[schluessel] = {"zeile": zeile, "holen": btn_holen, "weg": btn_weg}
        return halter

    # -- Zustand --------------------------------------------------------

    def auffrischen(self):
        """Nachsehen, was da ist — im Hintergrund, samt Versionsabfrage."""
        def arbeit():
            try:
                stand = helfer.bestand()
                for schluessel in stand:
                    stand[schluessel]["version"] = helfer.version(schluessel)
            except Exception:
                stand = None
            self.zustand_da.emit(stand)

        threading.Thread(target=arbeit, name="helfer-pruefen", daemon=True).start()

    def _zustand_zeigen(self, stand):
        if not stand:
            return
        self.chk_fragen.blockSignals(True)
        self.chk_fragen.setChecked(
            not self.ctx.settings.get("helfer_nicht_fragen", False))
        self.chk_fragen.blockSignals(False)
        for schluessel, info in stand.items():
            teile = self._zeilen.get(schluessel)
            if not teile:
                continue
            if info["da"]:
                woher = "eigener Ordner" if info["eigen"] else "im System gefunden"
                if info.get("veraltet"):
                    woher = "ältere Fassung, startet langsam"
                fassung = info.get("version") or "Version unbekannt"
                teile["zeile"].set_value(f"{fassung}  ·  {woher}")
                # Der Pfad steht im Tooltip, nicht in der Zeile: er ist lang,
                # und wer ihn wirklich braucht, öffnet ohnehin den Ordner.
                teile["zeile"].knopf_aktiv(True, f"Ordner öffnen\n{info['pfad']}")
            else:
                teile["zeile"].set_value("nicht installiert")
                teile["zeile"].knopf_aktiv(False, "Noch nicht installiert")

            laeuft = self._laeuft is not None
            # Die alte Einzeldatei funktioniert, braucht aber bei jedem Aufruf
            # zwei Sekunden zum Starten — ersetzen lohnt sich also.
            veraltet = info.get("veraltet", False)
            teile["holen"].setText(
                f"{'Aktualisieren' if veraltet else 'Installieren'} "
                f"({helfer.QUELLEN[schluessel]['etwa_mb']} MB)")
            teile["holen"].setEnabled((not info["da"] or veraltet) and not laeuft)
            # Entfernt wird nur, was diese App selbst geholt hat. Ein ffmpeg,
            # das schon vorher im System lag, gehört uns nicht.
            teile["weg"].setEnabled(info["eigen"] and not laeuft)
            teile["weg"].setToolTip(
                "" if info["eigen"] else
                "Liegt ausserhalb dieser App und wird deshalb nicht angetastet.")

    def _ordner_zeigen(self, schluessel):
        """Den Ordner öffnen, in dem dieser Helfer liegt — die Datei markiert.

        Frisch nachgesehen statt aus dem letzten Zustand gelesen: zwischen dem
        Aufbau der Karte und diesem Klick kann er entfernt worden sein, und ein
        Explorer, der auf eine Datei zeigt, die es nicht mehr gibt, öffnet
        wortlos irgendetwas.
        """
        spec = helfer.QUELLEN[schluessel]
        pfad = helfer.finden(schluessel)
        if pfad is None:
            self.ctx.toast(f"{spec['name']} ist nicht installiert.", "info")
            self.auffrischen()
            return
        if not im_ordner_zeigen(pfad):
            self.ctx.toast("Der Ordner liess sich nicht öffnen.", "warning")

    # -- Holen und Entfernen --------------------------------------------

    def _holen(self, schluessel):
        if self._laeuft:
            return
        spec = helfer.QUELLEN[schluessel]
        if not frage_ja_nein(
                self, f"{spec['name']} installieren",
                f"{spec['name']} jetzt herunterladen?",
                detail=f"Rund {spec['etwa_mb']} MB werden geladen und im "
                       f"Datenordner abgelegt.\n\n{spec['zweck']}.",
                ja_text="Herunterladen", nein_text="Abbrechen"):
            return

        self._laeuft = schluessel
        self._abbrechen = False
        self.balken.setRange(0, 100)
        self.balken.setValue(0)
        self.balken.setFormat(f"{spec['name']} wird geladen … %p %")
        self.balken.show()
        self.lbl_meldung.setText("")
        self._knoepfe_sperren(True)

        def arbeit():
            ok, meldung = helfer.holen(
                schluessel,
                fortschritt=lambda g, ges: self.fortschritt_da.emit(schluessel, g, ges),
                abbruch=lambda: self._abbrechen)
            self.fertig.emit(schluessel, ok, meldung)

        threading.Thread(target=arbeit, name="helfer-holen", daemon=True).start()

    def _fortschritt_zeigen(self, _schluessel, geladen, gesamt):
        if gesamt:
            self.balken.setValue(int(geladen * 100 / gesamt))
        else:
            # Ohne Content-Length bleibt nur ein laufender Balken — eine Zahl
            # zu zeigen, die niemand kennt, wäre schlimmer als keine.
            self.balken.setRange(0, 0)

    def _fertig(self, schluessel, ok, meldung):
        self._laeuft = None
        self.balken.hide()
        self._knoepfe_sperren(False)
        self.lbl_meldung.setText(meldung)
        if ok:
            self.ctx.toast(meldung, "success")
            self.ctx.log(f"Helfer installiert: {meldung}", "success")
        else:
            self.ctx.toast(f"{schluessel}: {meldung}", "warning")
        self.auffrischen()

    def _entfernen(self, schluessel):
        spec = helfer.QUELLEN[schluessel]
        if not frage_ja_nein(
                self, f"{spec['name']} entfernen",
                f"{spec['name']} aus dem Datenordner löschen?",
                detail="Funktionen, die darauf angewiesen sind, stehen danach "
                       "nicht mehr zur Verfügung. Neu holen lässt es sich "
                       "jederzeit hier.",
                ja_text="Entfernen", nein_text="Abbrechen"):
            return
        ok, meldung = helfer.entfernen(schluessel)
        self.lbl_meldung.setText(meldung)
        self.ctx.toast(meldung, "success" if ok else "warning")
        self.auffrischen()

    def _fragen_umschalten(self, an):
        self.ctx.settings["helfer_nicht_fragen"] = not an
        save_settings(self.ctx.settings)

    def _knoepfe_sperren(self, an):
        for teile in self._zeilen.values():
            teile["holen"].setEnabled(not an)
            teile["weg"].setEnabled(not an)
