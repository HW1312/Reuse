"""Der laufende Download in einem eigenen Fenster.

Bisher stand vom Download genau eine Zeile in der Statusleiste: „Lade herunter
… 7/42". Das sagt, dass etwas passiert, aber nicht was. Welche Datei gerade
hängt, welche gescheitert ist und warum — das stand bestenfalls im Protokoll,
zwischen allem anderen, und war nach dem nächsten Lauf nicht mehr zu finden.

Hier steht jede Datei mit ihrem eigenen Balken. Und weil ein Fehlschlag damit
sichtbar wird, gehört der Knopf dazu, der ihn behebt: ein Wiederholen setzt
dort an, wo es abbrach — das halb geladene Stück liegt noch, und der Server
liefert auf `Range` hin den Rest. Bei einem Video von 800 MB ist das der
Unterschied zwischen „nochmal von vorn" und „die letzten 30 MB".

Eigenes Fenster und nicht ein Bereich im Hauptfenster, aus demselben Grund wie
beim Sammelkorb: man sieht dem Download zu, *während* man weitersucht.
"""

import time
from pathlib import Path

from PySide6.QtCore import QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtWidgets import QScrollArea, QSizePolicy, QWidget

from . import icons
from .rahmen import Griffleiste, RahmenlosMixin
from .theme import SP_1, SP_2, SP_3
from .widgets import Button, IconButton, Label, divider, hbox, vbox

# Welches Symbol vor welcher Art steht. Ein GIF ist ein bewegtes Bild — es
# bekommt deshalb das Filmsymbol, nicht das Bildsymbol.
TYP_SYMBOL = {"image": "image", "gif": "film", "video": "film"}

# Diese Stände zählen als erledigt: fertig ist auch, was schon dalag.
FERTIG = ("fertig", "doppelt")
GESCHEITERT = ("fehler", "abbruch")


def _menge(zahl):
    """Bytes in der Einheit, die am wenigsten Nullen braucht."""
    zahl = int(zahl or 0)
    if zahl <= 0:
        return "—"
    for einheit, schwelle in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if zahl >= schwelle:
            wert = zahl / schwelle
            return f"{wert:.1f} {einheit}" if wert < 10 else f"{wert:.0f} {einheit}"
    return f"{zahl} B"


def _tempo(bytes_pro_sekunde):
    if not bytes_pro_sekunde or bytes_pro_sekunde < 1024:
        return ""
    if bytes_pro_sekunde >= 1024 * 1024:
        return f"{bytes_pro_sekunde / (1024 * 1024):.1f} MB/s"
    return f"{bytes_pro_sekunde / 1024:.0f} KB/s"


class _Zeile(QWidget):
    """Eine Datei: Name, Stand, Balken — und bei einem Fehlschlag ein Knopf.

    Selbst gezeichnet statt aus Labels und einer `QProgressBar` zusammengesetzt.
    Der Grund ist die Menge: eine Auswahl von dreihundert Dateien ergäbe sonst
    über tausend Widgets, von denen sich ein Dutzend viermal je Sekunde ändert.
    Gezeichnet wird nur, was sich bewegt — und das kostet je Zeile einen
    Durchgang statt eines halben Layouts.
    """

    wiederholen = Signal(object)        # Kennung der Datei
    abbrechen = Signal(object)          # Kennung der Datei

    HOEHE = 52

    def __init__(self, kennung, name, typ, parent=None):
        super().__init__(parent)
        self.kennung = kennung
        self.name = name or "(ohne Namen)"
        self.symbol = TYP_SYMBOL.get(typ, "image")
        self.status = "wartet"
        self.geladen = 0
        self.gesamt = 0
        self.text = ""
        self.pfad = ""
        self.tempo = 0.0
        self._vorher = (time.monotonic(), 0)
        self._colors = None
        # Gesetzt, sobald der Nutzer diese Datei abbricht. Bis der Ladefaden es
        # bemerkt, kann noch eine Fortschrittsmeldung kommen — sie darf die
        # Zeile nicht wieder auf „läuft" stellen.
        self._abgebrochen = False

        self.setFixedHeight(self.HOEHE)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_Hover, True)

        reihe = hbox(self, margins=(0, 0, SP_2, 0), spacing=SP_1)
        reihe.addStretch(1)
        self.btn_wieder = IconButton(
            "refresh", "Erneut versuchen — wenn möglich dort, wo es abbrach",
            size=14, on_click=lambda: self.wiederholen.emit(self.kennung))
        self.btn_wieder.hide()
        reihe.addWidget(self.btn_wieder)
        self.btn_ab = IconButton(
            "x", "Nur diesen Download abbrechen — die übrigen laufen weiter",
            size=14, on_click=self._abbrechen_geklickt)
        reihe.addWidget(self.btn_ab)

    # -- Zustand --------------------------------------------------------

    def _abbrechen_geklickt(self):
        # Sofort zeigen, nicht erst, wenn der Faden es bemerkt hat: wer klickt,
        # will sehen, dass es angekommen ist.
        self._abgebrochen = True
        self.uebernehmen({"status": "abbruch"})
        self.update()
        self.abbrechen.emit(self.kennung)

    def _knoepfe(self):
        self.btn_wieder.setVisible(self.status in GESCHEITERT)
        self.btn_ab.setVisible(self.status in ("wartet", "laeuft"))

    def uebernehmen(self, meldung):
        """Eine Meldung des Scrapers einarbeiten."""
        if self._abgebrochen and meldung.get("status") in ("laeuft", "wartet"):
            return
        self.status = meldung.get("status", self.status)
        if "geladen" in meldung:
            self.geladen = int(meldung["geladen"] or 0)
        # Eine gemeldete Null heisst „unbekannt" und darf eine bekannte Grösse
        # nicht überschreiben — sonst verschwände der Balken beim Wiederholen.
        if int(meldung.get("gesamt") or 0) > 0:
            self.gesamt = int(meldung["gesamt"])
        if meldung.get("pfad"):
            self.pfad = meldung["pfad"]
        if "text" in meldung:
            self.text = meldung["text"] or ""

        if self.status in FERTIG:
            self.tempo = 0.0
            if self.gesamt:
                self.geladen = self.gesamt
        elif self.status in GESCHEITERT:
            self.tempo = 0.0
        self._knoepfe()

    def zuruecksetzen(self):
        """Vor einem neuen Versuch. Das Geladene bleibt stehen — es liegt ja noch."""
        self.status = "wartet"
        self.text = ""
        self.tempo = 0.0
        self._abgebrochen = False
        self._vorher = (time.monotonic(), self.geladen)
        self._knoepfe()

    def tempo_messen(self, jetzt):
        """Wie schnell diese Datei gerade läuft — aus zwei Ständen und der Zeit."""
        zeit, menge = self._vorher
        if self.status != "laeuft":
            self._vorher = (jetzt, self.geladen)
            return
        spanne = jetzt - zeit
        if spanne < 0.4:
            return
        roh = max(0, self.geladen - menge) / spanne
        # Geglättet: eine Zahl, die viermal je Sekunde springt, liest niemand.
        self.tempo = roh if not self.tempo else self.tempo * 0.6 + roh * 0.4
        self._vorher = (jetzt, self.geladen)

    def anteil(self):
        if self.status in FERTIG:
            return 1.0
        if not self.gesamt:
            return 0.0
        return max(0.0, min(1.0, self.geladen / self.gesamt))

    # -- Aussehen -------------------------------------------------------

    def apply_palette(self, c):
        self._colors = c
        self.btn_wieder.apply_palette(c)
        self.btn_ab.apply_palette(c)
        self.update()

    def _stand_text(self):
        if self.status == "wartet":
            return "wartet"
        if self.status == "laeuft":
            teile = [f"{_menge(self.geladen)} / {_menge(self.gesamt)}"
                     if self.gesamt else _menge(self.geladen)]
            takt = _tempo(self.tempo)
            if takt:
                teile.append(takt)
            return " · ".join(teile)
        if self.status == "fertig":
            return _menge(self.gesamt or self.geladen)
        if self.status == "doppelt":
            return "war schon da"
        if self.status == "abbruch":
            return (f"angehalten · {_menge(self.geladen)} liegen bereit"
                    if self.geladen else "angehalten")
        return "fehlgeschlagen"

    def _stand_farbe(self, c):
        if self.status == "fehler":
            return c["danger"]
        if self.status == "fertig":
            return c["success"]
        if self.status == "abbruch":
            return c["warning"]
        return c["text_dim"]

    def paintEvent(self, event):
        c = self._colors
        if not c:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        if self.underMouse():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["surface_hover"]))
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)

        links = SP_3
        # Nicht über `btn_wieder.x()`: der Knopf wird gerade erst eingeblendet,
        # und das Layout hat ihn beim ersten Zeichnen danach noch nicht gesetzt.
        # Seine Breite steht dagegen fest.
        knoepfe = [b for b in (self.btn_wieder, self.btn_ab) if b.isVisible()]
        rechts = self.width() - SP_3 - sum(b.width() + SP_1 for b in knoepfe) - (
            SP_1 if knoepfe else 0)
        p.drawPixmap(links, 11, icons.pixmap(self.symbol, c["text_dim"], 15))
        text_links = links + 15 + SP_2

        schrift = p.font()

        # Der Stand steht rechts und bekommt seinen Platz zuerst — der Name
        # weicht ihm aus, nicht umgekehrt: „3,4 / 88 MB" halb abgeschnitten
        # wäre wertlos, ein gekürzter Dateiname bleibt lesbar.
        stand = self._stand_text()
        schrift.setPointSizeF(8.0)
        p.setFont(schrift)
        breite_stand = min(p.fontMetrics().horizontalAdvance(stand),
                           max(60, (rechts - text_links) // 2))
        p.setPen(QColor(self._stand_farbe(c)))
        p.drawText(QRect(rechts - breite_stand, 8, breite_stand, 16),
                   Qt.AlignRight | Qt.AlignVCenter, stand)

        schrift.setPointSizeF(9.0)
        p.setFont(schrift)
        namensbreite = max(40, rechts - breite_stand - SP_3 - text_links)
        p.setPen(QColor(c["text_muted"] if self.status == "fehler" else c["text"]))
        # In der Mitte gekürzt: bei `IMG_20240817_natur_wasserfall_1920.jpg`
        # sind Anfang und Endung die Teile, an denen man die Datei erkennt.
        p.drawText(QRect(text_links, 8, namensbreite, 16),
                   Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(self.name, Qt.ElideMiddle, namensbreite))

        unten = QRect(text_links, self.HOEHE - 20, rechts - text_links, 12)
        if self.status == "fehler" and self.text:
            # Statt eines Balkens, der nichts mehr misst, der Grund. Er ist die
            # einzige Auskunft, die jetzt noch weiterhilft.
            schrift.setPointSizeF(8.0)
            p.setFont(schrift)
            p.setPen(QColor(c["danger"]))
            p.drawText(unten, Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(self.text, Qt.ElideRight, unten.width()))
        else:
            bahn = QRect(unten.x(), unten.y() + 4, unten.width(), 4)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["bg_sunken"]))
            p.drawRoundedRect(bahn, 2, 2)
            anteil = self.anteil()
            if anteil > 0:
                voll = QRect(bahn)
                voll.setWidth(max(3, int(bahn.width() * anteil)))
                p.setBrush(QColor(c["success"] if self.status in FERTIG
                                  else c["warning"] if self.status == "abbruch"
                                  else c["accent"]))
                p.drawRoundedRect(voll, 2, 2)
            # Nennt der Server keine Grösse, bleibt die Bahn leer. Einen Balken
            # zu malen, dessen Länge nichts bedeutet, wäre eine erfundene
            # Auskunft — die wachsende Zahl daneben sagt ohnehin, dass es läuft.
        p.end()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def mouseDoubleClickEvent(self, event):
        if self.pfad and Path(self.pfad).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.pfad))


class DownloadWindow(RahmenlosMixin, QWidget):
    """Alle Dateien eines Schwungs mit ihrem eigenen Fortschritt."""

    wiederholen_angefragt = Signal(list)    # die Einträge, die neu sollen
    abbruch_angefragt = Signal()
    einzel_abbruch_angefragt = Signal(object)   # Kennung der Datei
    closed = Signal()

    # Viermal je Sekunde neu zeichnen. Die Meldungen kommen dichter, aber ein
    # Balken, der sich 30-mal je Sekunde um ein Pixel bewegt, sieht genauso aus
    # und kostet das Zehnfache.
    TAKT = 250

    def __init__(self, colors, ziel="", parent=None):
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint)
        self.setObjectName("downloadWindow")
        self.setWindowTitle("Downloads — Reuse")
        self.resize(680, 520)
        self.setMinimumSize(460, 300)

        self._colors = colors
        self._ziel = ziel
        self._zeilen = {}           # Kennung -> _Zeile
        self._items = {}            # Kennung -> Eintrag, für das Wiederholen
        self._schmutzig = set()
        self._aktiv = set()
        self._laeuft = False

        wurzel = vbox(self, margins=(SP_3, SP_3, SP_3, SP_3), spacing=SP_2)
        wurzel.addWidget(self._kopf())
        wurzel.addWidget(self._liste(), 1)
        wurzel.addWidget(divider())
        wurzel.addWidget(self._fuss())

        self._takt = QTimer(self)
        self._takt.setInterval(self.TAKT)
        self._takt.timeout.connect(self._zeichnen)

        self.apply_palette(colors)
        self.rahmen_einrichten()

    # -- Aufbau ---------------------------------------------------------

    def _kopf(self):
        kopf = Griffleiste("downloadWindowHeader", parent=self)
        reihe = hbox(kopf, spacing=SP_2)
        reihe.addWidget(Label("Downloads", role="cardTitle"))
        self.lbl_ziel = Label("", role="hint", elide=True)
        self.lbl_ziel.setText(self._ziel)
        self.lbl_ziel.setToolTip(self._ziel)
        reihe.addWidget(self.lbl_ziel, 1)

        self.btn_pin = IconButton("pin", "Immer im Vordergrund")
        self.btn_pin.setCheckable(True)
        self.btn_pin.toggled.connect(self._top_umschalten)
        reihe.addWidget(self.btn_pin)
        reihe.addWidget(IconButton("minus", "Minimieren", on_click=self.showMinimized))
        self.btn_max = IconButton("maximize", "Vollbild", on_click=self.toggle_maximized)
        reihe.addWidget(self.btn_max)
        reihe.addWidget(IconButton("x", "Schliessen", on_click=self.close))
        return kopf

    def _liste(self):
        self.flaeche = QScrollArea()
        self.flaeche.setObjectName("downloadListe")
        self.flaeche.setWidgetResizable(True)
        self.flaeche.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self.inhalt = QWidget()
        self.inhalt.setObjectName("downloadInhalt")
        self.spalte = vbox(self.inhalt, spacing=0)
        self.spalte.addStretch(1)
        self.flaeche.setWidget(self.inhalt)
        return self.flaeche

    def _fuss(self):
        fuss = QWidget()
        lay = vbox(fuss, spacing=SP_2)

        self.lbl_stand = Label("", role="statusText")
        lay.addWidget(self.lbl_stand)

        reihe = hbox(spacing=SP_2)
        self.btn_ordner = Button("Ordner öffnen", "folder", variant="ghost",
                                 on_click=self._ordner_oeffnen)
        reihe.addWidget(self.btn_ordner)
        reihe.addStretch(1)
        self.btn_alle = Button("Fehlgeschlagene wiederholen", "refresh",
                               on_click=self._alle_wiederholen)
        self.btn_alle.setEnabled(False)
        reihe.addWidget(self.btn_alle)
        self.btn_schluss = Button("Abbrechen", "stop", variant="danger",
                                  on_click=self._abbrechen_oder_zu)
        reihe.addWidget(self.btn_schluss)
        lay.addLayout(reihe)
        return fuss

    # -- Inhalt ---------------------------------------------------------

    def lauf_beginnen(self, items, ziel=None):
        """Die Liste neu aufbauen und auf Meldungen warten."""
        for zeile in self._zeilen.values():
            zeile.setParent(None)
            zeile.deleteLater()
        self._zeilen.clear()
        self._items.clear()
        self._schmutzig.clear()
        self._aktiv.clear()

        if ziel is not None:
            self._ziel = ziel
            self.lbl_ziel.setText(ziel)
            self.lbl_ziel.setToolTip(ziel)

        for item in items:
            self._zeile_anlegen(item)
        self.lauf_fortsetzen()

    def lauf_fortsetzen(self):
        """Ein Lauf hat begonnen — auch der zweite nach einem Wiederholen."""
        self._laeuft = True
        self.btn_schluss.setText("Abbrechen")
        self.btn_schluss.set_icon_name("stop")
        self.btn_schluss.set_variant("danger")
        self.btn_schluss.apply_palette(self._colors)
        if not self._takt.isActive():
            self._takt.start()
        self._zeichnen()

    def _zeile_anlegen(self, item):
        kennung = item.get("id")
        zeile = _Zeile(kennung, item.get("filename") or item.get("url", ""),
                       item.get("type", "image"), self.inhalt)
        zeile.wiederholen.connect(self._eine_wiederholen)
        zeile.abbrechen.connect(self._eine_abbrechen)
        zeile.apply_palette(self._colors)
        if item.get("bytes"):
            zeile.gesamt = int(item["bytes"])
        # Vor den Dehner am Ende, sonst sammelten sich alle Zeilen unten.
        self.spalte.insertWidget(self.spalte.count() - 1, zeile)
        self._zeilen[kennung] = zeile
        self._items[kennung] = item

    def stand(self, kennung, meldung):
        """Slot für `MediaDownloadTask.stand`."""
        zeile = self._zeilen.get(kennung)
        if zeile is None:
            return
        zeile.uebernehmen(meldung)
        self._schmutzig.add(kennung)
        if zeile.status == "laeuft":
            self._aktiv.add(kennung)
        else:
            self._aktiv.discard(kennung)

    def lauf_beendet(self):
        """Der Schwung ist durch — abgearbeitet oder abgebrochen."""
        self._laeuft = False
        # Wer beim Ende noch als „läuft" dasteht, ist im Abbruch untergegangen.
        for kennung in list(self._aktiv):
            zeile = self._zeilen.get(kennung)
            if zeile is not None:
                zeile.uebernehmen({"status": "abbruch"})
                self._schmutzig.add(kennung)
        self._aktiv.clear()
        for kennung, zeile in self._zeilen.items():
            if zeile.status == "wartet":
                zeile.uebernehmen({"status": "abbruch"})
                self._schmutzig.add(kennung)

        self.btn_schluss.setText("Schliessen")
        self.btn_schluss.set_icon_name("x")
        self.btn_schluss.set_variant(None)
        self.btn_schluss.apply_palette(self._colors)
        self._takt.stop()
        self._zeichnen()

    # -- Zeichnen -------------------------------------------------------

    def _zeichnen(self):
        jetzt = time.monotonic()
        betroffen, self._schmutzig = self._schmutzig | self._aktiv, set()
        for kennung in betroffen:
            zeile = self._zeilen.get(kennung)
            if zeile is not None:
                zeile.tempo_messen(jetzt)
                zeile.update()
        self._fuss_auffrischen()

    def _fuss_auffrischen(self):
        fertig = offen = gescheitert = 0
        tempo_gesamt = 0.0
        for zeile in self._zeilen.values():
            if zeile.status in FERTIG:
                fertig += 1
            elif zeile.status in GESCHEITERT:
                gescheitert += 1
            else:
                offen += 1
                tempo_gesamt += zeile.tempo

        gesamt = len(self._zeilen)
        teile = [f"{fertig} von {gesamt} geladen"]
        if gescheitert:
            teile.append(f"{gescheitert} fehlgeschlagen")
        takt = _tempo(tempo_gesamt)
        if takt and self._laeuft:
            teile.append(takt)
        if not self._laeuft and not offen:
            teile.append("fertig" if not gescheitert else "beendet")
        self.lbl_stand.setText(" · ".join(teile))
        self.btn_alle.setEnabled(bool(gescheitert))

    # -- Handlungen -----------------------------------------------------

    def _eine_abbrechen(self, kennung):
        self._aktiv.discard(kennung)
        self._schmutzig.add(kennung)
        self.einzel_abbruch_angefragt.emit(kennung)
        self._zeichnen()

    def _eine_wiederholen(self, kennung):
        item = self._items.get(kennung)
        if item is None:
            return
        self._wiederholen([item])

    def _alle_wiederholen(self):
        items = [self._items[k] for k, z in self._zeilen.items()
                 if z.status in GESCHEITERT and k in self._items]
        if items:
            self._wiederholen(items)

    def _wiederholen(self, items):
        self.zuruecksetzen(items)
        self.wiederholen_angefragt.emit(items)

    def zuruecksetzen(self, items):
        """Diese Zeilen warten wieder — das schon Geladene bleibt stehen."""
        for item in items:
            kennung = item.get("id")
            zeile = self._zeilen.get(kennung)
            if zeile is not None:
                zeile.zuruecksetzen()
                self._schmutzig.add(kennung)
        self._zeichnen()

    def _abbrechen_oder_zu(self):
        if self._laeuft:
            self.abbruch_angefragt.emit()
            return
        self.close()

    def _ordner_oeffnen(self):
        if self._ziel:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._ziel))

    def _top_umschalten(self, an):
        lage = self.geometry()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, bool(an))
        self.setGeometry(lage)
        self.show()

    # -- Fenster --------------------------------------------------------

    def _maximiert_geaendert(self, maximiert):
        self.btn_max.set_icon_name("restore" if maximiert else "maximize")
        self.btn_max.setToolTip("Verkleinern" if maximiert else "Vollbild")
        self.setProperty("maximiert", "true" if maximiert else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def apply_palette(self, c):
        if not c:
            return
        self._colors = c
        self.rahmen_flaeche_faerben(c["bg"])
        for knopf in self.findChildren(Button):
            knopf.apply_palette(c)
        for zeile in self._zeilen.values():
            zeile.apply_palette(c)

    def closeEvent(self, event):
        # Der Download läuft weiter — das Fenster ist die Sicht darauf, nicht
        # der Download selbst. Wer ihn beenden will, hat dafür den Knopf.
        self._takt.stop()
        self.rahmen_abbauen()
        self.closed.emit()
        super().closeEvent(event)
