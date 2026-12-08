"""Rückfrage vor dem Download — mit der Wahl des Tempos.

Bewusst kein `QMessageBox`: das brächte den Systemrahmen zurück, den das
Programm sonst überall weglässt, und es könnte die vier Stufen nicht so
zeigen, dass man sie versteht. Hier steht neben jeder Stufe, was sie in
Megabyte je Sekunde bedeutet — abgeleitet aus der gemessenen Bandbreite, denn
„langsam" allein ist kein Wert, sondern ein Gefühl.

Und weil man genau hier sieht, ob die Zahl noch stimmt, sitzt hier auch der
Knopf, sie neu zu messen: die Stufen aktualisieren sich dann im offenen
Fenster, ohne dass man den Download abbrechen und in die Einstellungen wechseln
müsste.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QWidget

from core import save_settings, tempo

from .rahmen import Griffleiste, RahmenlosMixin, ecken_abrunden
from .theme import SP_2, SP_3
from .widgets import Button, IconButton, Label, divider, hbox, vbox


def _alter_text(zeit):
    """Grobe Altersangabe — genauer muss es für „vor 3 Tagen" nicht sein."""
    import time
    if not zeit:
        return ""
    sekunden = max(0, int(time.time() - zeit))
    if sekunden < 90:
        return "gerade eben"
    for grenze, teiler, name in ((3600, 60, "Minute"), (86400, 3600, "Stunde"),
                                 (30 * 86400, 86400, "Tag")):
        if sekunden < grenze:
            wert = sekunden // teiler
            return f"vor {wert} {name}{'n' if wert != 1 else ''}"
    return f"vor {sekunden // 86400} Tagen"


class TempoWahl(QWidget):
    """Eine Stufe als anklickbare Zeile: Name, Erklärung, erwartetes Tempo."""

    ERKLAERUNG = {
        "langsam": "nebenher — Videoanrufe und Streaming bleiben flüssig",
        "mittel": "spürbar, aber die Leitung bleibt benutzbar",
        "schnell": "der Grossteil der Leitung, etwas bleibt übrig",
        "voll": "alles, was durchgeht — kann anderes im Netz ausbremsen",
    }

    def __init__(self, stufe, bandbreite, parent=None):
        super().__init__(parent)
        self.stufe = stufe
        self.setObjectName("tempoWahl")

        self.knopf = Button(tempo.STUFEN_NAMEN[stufe], variant="chip")
        self.knopf.setCheckable(True)
        self.knopf.setMinimumWidth(104)
        self.lbl_tempo = Label("", role="metaKey")

        reihe = hbox(self, spacing=SP_3)
        reihe.addWidget(self.knopf)
        reihe.addWidget(Label(self.ERKLAERUNG[stufe], role="hint"), 1)
        reihe.addWidget(self.lbl_tempo)
        self.aktualisieren(bandbreite)

    def aktualisieren(self, bandbreite):
        grenze = tempo.tempo_fuer(self.stufe, bandbreite)
        self.lbl_tempo.setText(tempo.lesbar(grenze) if grenze else "ohne Grenze")


class DownloadDialog(RahmenlosMixin, QDialog):
    """Wie viele Dateien, wohin, und mit welchem Tempo?

    Rückgabe über `exec()`: `QDialog.Accepted` heisst laden, und `self.stufe`
    trägt dann die gewählte Stufe.
    """

    def __init__(self, ctx, anzahl, ziel, parent=None):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.ctx = ctx
        self.setObjectName("downloadDialog")
        self.setWindowTitle("Herunterladen")
        self.setModal(True)

        stufe = ctx.settings.get("download_tempo", "voll")
        self.stufe = stufe if stufe in tempo.STUFEN else "voll"
        self._bandbreite = float(ctx.settings.get("bandbreite", 0) or 0)

        wurzel = vbox(self, margins=(SP_3, SP_3, SP_3, SP_3), spacing=SP_3)
        wurzel.addWidget(self._kopf())

        wurzel.addWidget(Label(
            f"{anzahl} Datei{'en' if anzahl != 1 else ''} herunterladen",
            role="cardTitle"))
        wurzel.addWidget(Label(f"Zielordner: {ziel}", role="hint", wrap=True))
        wurzel.addWidget(divider())

        wurzel.addWidget(Label("Tempo", role="metaKey"))
        self._wahlen = []
        for name in tempo.STUFEN_REIHE:
            zeile = TempoWahl(name, self._bandbreite, self)
            zeile.knopf.clicked.connect(lambda _=False, s=name: self._waehlen(s))
            self._wahlen.append(zeile)
            wurzel.addWidget(zeile)

        grundlage = hbox(spacing=SP_2)
        self.lbl_grundlage = Label("", role="hint", wrap=True)
        grundlage.addWidget(self.lbl_grundlage, 1)
        self.btn_messen = Button("Neu messen", "activity", variant="ghost",
                                 on_click=self._messen)
        grundlage.addWidget(self.btn_messen, 0, Qt.AlignTop)
        wurzel.addLayout(grundlage)
        wurzel.addStretch(1)

        fuss = hbox(spacing=SP_2)
        fuss.addStretch(1)
        fuss.addWidget(Button("Abbrechen", on_click=self.reject))
        self.btn_start = Button("Herunterladen", "download", variant="primary",
                                on_click=self.accept)
        fuss.addWidget(self.btn_start)
        wurzel.addLayout(fuss)

        # An die Aufgabe des Hauptfensters hängen, keine eigene aufmachen: die
        # lebt länger als dieses Fenster, und ein Ergebnis, das nach dem
        # Schliessen eintrifft, liefe sonst in ein abgeräumtes Objekt.
        self.ctx.bandbreite_task.fertig.connect(self._gemessen)

        self._waehlen(self.stufe)
        self._grundlage_zeigen()
        self.setMinimumWidth(580)
        self.adjustSize()
        self.rahmen_einrichten()
        ecken_abrunden(self)
        self.apply_palette(ctx.colors)

    def _kopf(self):
        kopf = Griffleiste("downloadHeader", vollbild=False, parent=self)
        reihe = hbox(kopf, spacing=SP_2)
        reihe.addWidget(Label("Herunterladen", role="cardTitle"))
        reihe.addStretch(1)
        reihe.addWidget(IconButton("x", "Abbrechen", on_click=self.reject))
        return kopf

    # -- Bandbreite ----------------------------------------------------

    def _grundlage_zeigen(self):
        if not self._bandbreite:
            self.lbl_grundlage.setText(
                "Die Bandbreite ist noch nicht gemessen — die Stufen greifen "
                "solange auf feste Werte zurück.")
            return
        alter = _alter_text(self.ctx.settings.get("bandbreite_zeit", 0))
        self.lbl_grundlage.setText(
            f"Grundlage: gemessene {tempo.lesbar_beide(self._bandbreite)}"
            + (f" ({alter})" if alter else "")
            + ". Die Stufen sind Anteile davon.")

    def _messen(self):
        if not self.ctx.bandbreite_messen():
            return
        self.btn_messen.setEnabled(False)
        self.lbl_grundlage.setText("Wird gemessen — ein paar Sekunden, und der "
                                   "Test zieht dabei selbst Bandbreite.")

    def _gemessen(self, wert):
        self.btn_messen.setEnabled(True)
        if not wert:
            self.lbl_grundlage.setText(
                "Die Messung kam nicht zustande. Solange gelten die festen Werte.")
            return
        self._bandbreite = float(wert)
        for zeile in self._wahlen:
            zeile.aktualisieren(self._bandbreite)
        self._grundlage_zeigen()

    # -- Auswahl -------------------------------------------------------

    def _waehlen(self, stufe):
        self.stufe = stufe
        for zeile in self._wahlen:
            zeile.knopf.setChecked(zeile.stufe == stufe)
            zeile.knopf._refresh_icon()

    def accept(self):
        self.ctx.settings["download_tempo"] = self.stufe
        save_settings(self.ctx.settings)
        super().accept()

    def apply_palette(self, c):
        if not c:
            return
        self.rahmen_flaeche_faerben(c["bg"])
        for knopf in self.findChildren(Button):
            knopf.apply_palette(c)

    def _abraeumen(self):
        # Die Verbindung muss weg, bevor das Fenster verschwindet: die Aufgabe
        # im Hauptfenster läuft weiter und meldete sonst an ein totes Objekt.
        try:
            self.ctx.bandbreite_task.fertig.disconnect(self._gemessen)
        except (RuntimeError, TypeError):
            pass
        self.rahmen_abbauen()

    def done(self, ergebnis):
        # `accept()` und `reject()` verstecken das Fenster nur — `closeEvent`
        # kommt dabei nie, und der App-weite Ereignisfilter aus
        # `rahmen_einrichten` liefe fortan bei jeder Mausbewegung mit.
        self._abraeumen()
        super().done(ergebnis)

    def closeEvent(self, event):
        self._abraeumen()
        super().closeEvent(event)
