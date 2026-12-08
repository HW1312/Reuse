"""Kachelansicht der Medien-Seite: Vorschaubilder statt Tabellenzeilen.

Die Tabelle sagt, *was* gefunden wurde — Name, Auflösung, Grösse. Ausgesucht
wird aber oft nach dem, wie etwas aussieht, und dafür taugt ein Dateiname wie
`4713199_2160p.mp4` nicht. Hier steht jeder Treffer als Bild.

**Woher die Vorschau kommt.** Ein Bild in voller Grösse für jede Kachel wären
schnell ein paar hundert Megabyte. Deshalb:

  * Bilder und GIFs: die kleinste Fassung derselben Datei, die der Scan
    gesehen hat (`item["vorschau"]`, gesetzt in `beste_varianten`) — sonst die
    Datei selbst, aber nur bis `BILD_HOECHSTENS`.
  * Videos: ein Standbild über ffmpeg. ffmpeg holt dafür nur den Anfang der
    Datei per Range-Anfrage, nicht das ganze Video.

Geladen wird nur, was gerade im Bild ist — beim Rollen kommen die nächsten
dran, und was weggerollt ist, bevor es dran war, wird gar nicht erst geholt.
"""

import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import requests
from PySide6.QtCore import (QBuffer, QByteArray, QEvent, QIODevice, QObject, QRect,
                            QRectF, QSize, Qt, QTimer, Signal)
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QListView, QListWidget, QListWidgetItem,
                               QStyle, QStyledItemDelegate)

from core import helfer

from . import icons

KACHEL_BILD = QSize(200, 140)       # Vorschaubild
KACHEL_RASTER = QSize(216, 196)     # Bild + zwei Zeilen Text + Abstand

# Was je Kachel am Eintrag hängt, ausser Text und Häkchen.
KENNUNG = Qt.UserRole
ADRESSE = Qt.UserRole + 1
ART = Qt.UserRole + 2
BILD = Qt.UserRole + 3              # QPixmap oder None
GELADEN = Qt.UserRole + 4           # Pfad, wenn die Datei schon da ist
BILD_HOECHSTENS = 12 * 1024 * 1024  # mehr wird für eine Vorschau nicht geladen
GLEICHZEITIG = 6                    # Bilder
FFMPEG_GLEICHZEITIG = 3             # Video-Standbilder — die kosten mehr
SPEICHER_MAX = 1500                 # so viele Vorschaubilder bleiben im Speicher

_KEIN_FENSTER = 0x08000000 if sys.platform == "win32" else 0   # CREATE_NO_WINDOW


def _skalieren(bild):
    """Auf die Kachel verkleinern — nie vergrössern.

    Ein Icon von 32 Pixeln auf 200 aufgeblasen ist nur noch Brei; klein und
    scharf in der Mitte zeigt es ehrlich, wie gross es ist.
    """
    if bild.isNull():
        return bild
    if bild.width() <= KACHEL_BILD.width() and bild.height() <= KACHEL_BILD.height():
        return bild
    return bild.scaled(KACHEL_BILD, Qt.KeepAspectRatio, Qt.SmoothTransformation)


class _KachelZeichner(QStyledItemDelegate):
    """Zeichnet eine Kachel selbst: Bild mittig, Häkchen oben links *auf* dem Bild.

    Qts eigene Darstellung setzt das Häkchen links neben das Bild und schiebt
    das Bild dafür aus der Kachel — rechts abgeschnitten, links ein Rest.
    """

    HAKEN = 20

    def __init__(self, ansicht):
        super().__init__(ansicht)
        self.ansicht = ansicht

    def sizeHint(self, option, index):
        return KACHEL_RASTER - QSize(8, 8)

    def _flaechen(self, rect):
        kachel = rect.adjusted(4, 4, -4, -4)
        bild = QRect(kachel.x() + (kachel.width() - KACHEL_BILD.width()) // 2,
                     kachel.y() + 4, KACHEL_BILD.width(), KACHEL_BILD.height())
        haken = QRect(bild.x() + 6, bild.y() + 6, self.HAKEN, self.HAKEN)
        text = QRect(kachel.x() + 6, bild.bottom() + 4, kachel.width() - 12,
                     kachel.bottom() - bild.bottom() - 6)
        return kachel, bild, haken, text

    def paint(self, p, option, index):
        c = self.ansicht._colors or {}
        farbe = lambda name, ersatz: QColor(c.get(name, ersatz))
        kachel, bild, haken, text = self._flaechen(option.rect)
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)

        an = index.data(Qt.CheckStateRole) in (Qt.Checked, Qt.Checked.value)
        drueber = bool(option.state & QStyle.State_MouseOver)
        if an or drueber:
            p.setPen(Qt.NoPen)
            p.setBrush(farbe("accent_faint" if an else "surface_hover", "#1a2333"))
            p.drawRoundedRect(QRectF(kachel), 8, 8)

        # Bildfläche
        pfad = QPainterPath()
        pfad.addRoundedRect(QRectF(bild), 6, 6)
        p.fillPath(pfad, farbe("bg_sunken", "#0b0f16"))
        pixmap = index.data(BILD)
        p.setClipPath(pfad)
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            p.drawPixmap(bild.x() + (bild.width() - pixmap.width()) // 2,
                         bild.y() + (bild.height() - pixmap.height()) // 2, pixmap)
        else:
            symbol = icons.pixmap({"video": "film", "gif": "film"}.get(index.data(ART), "image"),
                                  c.get("text_dim", "#5d6b80"), 34)
            p.drawPixmap(bild.x() + (bild.width() - symbol.width()) // 2,
                         bild.y() + (bild.height() - symbol.height()) // 2, symbol)
        if an:
            # Angehakt: das Bild leicht in der Akzentfarbe einfärben.
            schleier = farbe("accent", "#4c8dff")
            schleier.setAlpha(55)
            p.fillPath(pfad, schleier)
        p.setClipping(False)
        if an:
            p.setPen(QPen(farbe("accent", "#4c8dff"), 2.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(bild).adjusted(1, 1, -1, -1), 6, 6)

        # Schon geladen: grünes Abzeichen oben rechts
        if index.data(GELADEN):
            marke = QRect(bild.right() - 6 - self.HAKEN, bild.y() + 6, self.HAKEN, self.HAKEN)
            p.setPen(Qt.NoPen)
            p.setBrush(farbe("success", "#35c88f"))
            p.drawEllipse(marke)
            p.drawPixmap(marke.x() + 3, marke.y() + 3,
                         icons.pixmap("check", "#ffffff", self.HAKEN - 6))

        # Angehakt zeigt sich am Rahmen und am eingefärbten Bild — ein
        # zusätzliches Abzeichen wäre doppelt.

        # Zwei Zeilen Text
        zeilen = (index.data(Qt.DisplayRole) or "").split("\n", 1)
        schrift = p.font()
        schrift.setPointSizeF(9.0)
        p.setFont(schrift)
        p.setPen(farbe("success", "#35c88f") if index.data(GELADEN) else farbe("text", "#e7edf6"))
        oben = QRect(text.x(), text.y(), text.width(), 16)
        p.drawText(oben, Qt.AlignHCenter | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(zeilen[0], Qt.ElideMiddle, text.width()))
        if len(zeilen) > 1:
            schrift.setPointSizeF(8.0)
            p.setFont(schrift)
            p.setPen(farbe("text_dim", "#5d6b80"))
            p.drawText(QRect(text.x(), oben.bottom() + 1, text.width(), 15),
                       Qt.AlignHCenter | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(zeilen[1], Qt.ElideRight, text.width()))
        p.restore()


class VorschauLader(QObject):
    """Holt Vorschaubilder im Hintergrund. Meldet sie als `QImage`.

    `QImage` und nicht `QPixmap`: ein Pixmap darf nur im GUI-Faden entstehen.
    """

    fertig = Signal(str, QImage)        # Schlüssel (Adresse), Bild — leer, wenn nichts ging

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = ThreadPoolExecutor(max_workers=GLEICHZEITIG,
                                        thread_name_prefix="kachel")
        self._ffmpeg = threading.Semaphore(FFMPEG_GLEICHZEITIG)
        self._sperre = threading.Lock()
        self._unterwegs = set()
        self._gewollt = set()           # was gerade im Bild ist
        self._sitzung = requests.Session()
        try:
            from core.media_scraper import USER_AGENT
            self._sitzung.headers["User-Agent"] = USER_AGENT
        except Exception:
            pass

    def sichtbar_setzen(self, schluessel):
        """Was jetzt im Bild ist. Alles andere, was noch wartet, entfällt."""
        with self._sperre:
            self._gewollt = set(schluessel)

    def anfordern(self, item, referer=""):
        schluessel = item["url"]
        with self._sperre:
            if schluessel in self._unterwegs:
                return
            self._unterwegs.add(schluessel)
        self._pool.submit(self._laden, dict(item), referer)

    def _laden(self, item, referer):
        schluessel = item["url"]
        bild = QImage()
        try:
            with self._sperre:
                if schluessel not in self._gewollt:
                    return                  # weggerollt, bevor es dran war
            if item.get("type") == "video":
                bild = self._video_standbild(item, referer)
            else:
                bild = self._bild(item.get("vorschau") or item["url"], referer)
        except Exception:
            bild = QImage()
        finally:
            with self._sperre:
                self._unterwegs.discard(schluessel)
        self.fertig.emit(schluessel, bild)

    def _bild(self, url, referer):
        kopf = {"Referer": referer} if referer else {}
        with self._sitzung.get(url, headers=kopf, timeout=15, stream=True) as antwort:
            antwort.raise_for_status()
            daten = bytearray()
            for stueck in antwort.iter_content(64 * 1024):
                daten += stueck
                if len(daten) > BILD_HOECHSTENS:
                    return QImage()
        puffer = QBuffer()
        puffer.setData(QByteArray(bytes(daten)))
        puffer.open(QIODevice.ReadOnly)
        leser = QImageReader(puffer)
        # Gleich beim Dekodieren verkleinern: bei JPEG liest Qt dann nur einen
        # Bruchteil der Pixel, statt das ganze 4K-Bild aufzubauen.
        groesse = leser.size()
        if groesse.isValid() and groesse.width() > KACHEL_BILD.width() * 2:
            leser.setScaledSize(groesse.scaled(KACHEL_BILD * 2, Qt.KeepAspectRatio))
        return _skalieren(leser.read())

    def _video_standbild(self, item, referer):
        ffmpeg = helfer.finden("ffmpeg")
        if ffmpeg is None:
            return QImage()
        kopf = ""
        try:
            from core.media_scraper import USER_AGENT
            kopf = f"User-Agent: {USER_AGENT}\r\n"
        except Exception:
            pass
        if referer:
            kopf += f"Referer: {referer}\r\n"
        dauer = float(item.get("duration") or 0)
        # Nicht das allererste Bild — das ist oft schwarz oder ein Logo.
        stelle = min(max(dauer * 0.1, 1.0), 30.0) if dauer else 2.0
        befehl = [str(ffmpeg), "-v", "error", "-headers", kopf,
                  "-ss", f"{stelle:.1f}", "-i", item["url"],
                  "-frames:v", "1", "-vf", f"scale={KACHEL_BILD.width() * 2}:-2",
                  "-f", "image2pipe", "-vcodec", "mjpeg", "-"]
        with self._ffmpeg:
            try:
                lauf = subprocess.run(befehl, capture_output=True, timeout=25,
                                      creationflags=_KEIN_FENSTER)
            except (OSError, subprocess.TimeoutExpired):
                return QImage()
        if lauf.returncode != 0 or not lauf.stdout:
            return QImage()
        return _skalieren(QImage.fromData(lauf.stdout, "JPG"))

    def schliessen(self):
        with self._sperre:
            self._gewollt = set()
        self._pool.shutdown(wait=False, cancel_futures=True)


class KachelAnsicht(QListWidget):
    """Die Treffer als Kacheln. Kennt nur Darstellung — die Daten führt die Seite.

    Häkchen, Ausblenden und „schon geladen" stellt die Medien-Seite über die
    Methoden unten ein; diese Ansicht meldet zurück, wenn ein Häkchen
    geklickt wurde (`itemChanged`, wie die Tabelle).
    """

    # Ein Klick auf eine Kachel: (Kennung). Die Seite zeigt sie in der Vorschau.
    angeklickt = Signal(object)

    def __init__(self, referer_geber, parent=None):
        super().__init__(parent)
        self.letzte = None              # Kennung der zuletzt angeklickten Kachel
        # Shift + gedrückte Maustaste über Kacheln ziehen: „malen". Gemerkt
        # wird, ob an- oder abgehakt wird, wo die Maus zuletzt war und welche
        # Kacheln dieser Zug schon erwischt hat.
        self._malen = None
        self._referer = referer_geber
        self._colors = {}
        self._eintraege = {}            # Kennung -> QListWidgetItem
        self._nach_url = {}             # Adresse -> [Kennung]
        self._bilder = {}               # Adresse -> QPixmap (leer = ging nicht)

        self.setViewMode(QListView.IconMode)
        self.setItemDelegate(_KachelZeichner(self))
        self.setMouseTracking(True)
        self.setIconSize(KACHEL_BILD)
        self.setGridSize(KACHEL_RASTER)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setUniformItemSizes(True)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.ElideMiddle)
        # Keine Markierung im Qt-Sinn: die Kachel selbst ist der Schalter.
        # Klick hakt an oder ab, Shift+Klick den ganzen Bereich.
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setSpacing(4)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(24)

        self.lader = VorschauLader(self)
        self.lader.fertig.connect(self._bild_da)

        # Nachladen gebündelt: beim Rollen feuert das Signal dutzendfach.
        self._takt = QTimer(self)
        self._takt.setSingleShot(True)
        self._takt.setInterval(120)
        self._takt.timeout.connect(self._sichtbare_laden)
        self.verticalScrollBar().valueChanged.connect(lambda _=None: self._takt.start())

    # -- Aussehen -------------------------------------------------------

    def apply_palette(self, c):
        self._colors = c or {}
        self.viewport().update()

    # -- Bestand --------------------------------------------------------

    def neu_aufbauen(self, items, angehakt, text_fuer):
        self.setUpdatesEnabled(False)
        self.blockSignals(True)
        try:
            self.clear()
            self._eintraege.clear()
            self._nach_url.clear()
            self.anhaengen(items, angehakt, text_fuer)
        finally:
            self.blockSignals(False)
            self.setUpdatesEnabled(True)

    def anhaengen(self, items, angehakt, text_fuer):
        war_blockiert = self.signalsBlocked()
        self.blockSignals(True)
        try:
            for item in items:
                eintrag = QListWidgetItem(text_fuer(item))
                eintrag.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable
                                 | Qt.ItemIsUserCheckable)
                eintrag.setCheckState(Qt.Checked if item["id"] in angehakt else Qt.Unchecked)
                eintrag.setData(KENNUNG, item["id"])
                eintrag.setData(ADRESSE, item["url"])
                eintrag.setData(ART, item.get("type"))
                eintrag.setData(BILD, self._bilder.get(item["url"]))
                eintrag.setToolTip(item["url"])
                eintrag.setSizeHint(KACHEL_RASTER - QSize(8, 8))
                self.addItem(eintrag)
                self._eintraege[item["id"]] = eintrag
                self._nach_url.setdefault(item["url"], []).append(item["id"])
                self._items_merken(item)
        finally:
            self.blockSignals(war_blockiert)
        self._takt.start()

    def _items_merken(self, item):
        # Für das Nachladen: welche Daten gehören zu einer Kachel?
        if not hasattr(self, "_daten"):
            self._daten = {}
        self._daten[item["id"]] = item

    def ausblenden(self, sichtbar_fuer):
        """`sichtbar_fuer(kennung) -> bool` entscheidet je Kachel."""
        self.setUpdatesEnabled(False)
        try:
            for kennung, eintrag in self._eintraege.items():
                eintrag.setHidden(not sichtbar_fuer(kennung))
        finally:
            self.setUpdatesEnabled(True)
        self._takt.start()

    def haken_setzen(self, angehakt):
        self.blockSignals(True)
        try:
            for kennung, eintrag in self._eintraege.items():
                eintrag.setCheckState(Qt.Checked if kennung in angehakt else Qt.Unchecked)
        finally:
            self.blockSignals(False)
        self.viewport().update()

    def als_geladen(self, kennung, pfad):
        eintrag = self._eintraege.get(kennung)
        if eintrag is None:
            return
        self.blockSignals(True)
        try:
            eintrag.setData(GELADEN, str(pfad))
            eintrag.setToolTip(f"Already downloaded: {pfad}\n{eintrag.data(ADRESSE)}")
        finally:
            self.blockSignals(False)

    def markierte_kennungen(self):
        """Die Kachel, um die es gerade geht — für Kontextmenü und Leertaste."""
        return {self.letzte} if self.letzte is not None else set()

    # -- Maus -----------------------------------------------------------

    def mousePressEvent(self, ereignis):
        punkt = ereignis.position().toPoint()
        eintrag = self.itemAt(punkt)
        if ereignis.button() == Qt.RightButton and eintrag is not None:
            self.letzte = eintrag.data(KENNUNG)
        if (ereignis.button() == Qt.LeftButton and eintrag is not None
                and ereignis.modifiers() & Qt.ShiftModifier):
            # Shift gedrückt: „malen". Jede Kachel, in die die Maus hineinfährt,
            # schaltet um — die erste sofort beim Drücken. Wer wieder
            # hineinfährt, schaltet sie zurück.
            self._malen = {"punkt": punkt, "unter": eintrag}
            self._umschalten(eintrag)
        super().mousePressEvent(ereignis)

    def _umschalten(self, eintrag):
        eintrag.setCheckState(Qt.Unchecked if eintrag.checkState() == Qt.Checked
                              else Qt.Checked)
        self.letzte = eintrag.data(KENNUNG)

    def mouseMoveEvent(self, ereignis):
        malen = self._malen
        if malen is None or not (ereignis.buttons() & Qt.LeftButton):
            return super().mouseMoveEvent(ereignis)
        punkt = ereignis.position().toPoint()
        # Am Rand mitrollen, damit sich auch über das Sichtbare hinaus malen lässt.
        hoehe = self.viewport().height()
        leiste = self.verticalScrollBar()
        if punkt.y() > hoehe - 30:
            leiste.setValue(leiste.value() + 24)
        elif punkt.y() < 30:
            leiste.setValue(leiste.value() - 24)
        # Den Weg seit dem letzten Ereignis abtasten: bei schneller Bewegung
        # kämen sonst Kacheln dazwischen gar nicht dran. Umgeschaltet wird nur
        # beim *Hineinfahren* — wer in einer Kachel bleibt, schaltet nichts.
        alt = malen["punkt"]
        schritte = max(1, int(max(abs(punkt.x() - alt.x()),
                                  abs(punkt.y() - alt.y())) // 12))
        for i in range(1, schritte + 1):
            unter = self.itemAt(alt + (punkt - alt) * (i / schritte))
            if unter is not None and unter.isHidden():
                unter = None
            if unter is not malen["unter"]:
                malen["unter"] = unter
                if unter is not None:
                    self._umschalten(unter)
        malen["punkt"] = punkt

    def mouseReleaseEvent(self, ereignis):
        malen, self._malen = self._malen, None
        super().mouseReleaseEvent(ereignis)
        if ereignis.button() != Qt.LeftButton:
            return
        if malen is not None:
            # Gemalt (oder Shift+Klick) — schon umgeschaltet, kein Klick obendrauf.
            if self.letzte is not None:
                self.angeklickt.emit(self.letzte)
            return
        eintrag = self.itemAt(ereignis.position().toPoint())
        if eintrag is None:
            return
        self._umschalten(eintrag)
        self.angeklickt.emit(self.letzte)

    # -- Vorschaubilder -------------------------------------------------

    def showEvent(self, event):
        super().showEvent(event)
        self._takt.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._takt.start()

    def _sichtbare_laden(self):
        if not self.isVisible():
            return
        bereich = self.viewport().rect().adjusted(0, -KACHEL_RASTER.height(),
                                                  0, KACHEL_RASTER.height() * 2)
        daten = getattr(self, "_daten", {})
        sichtbar = []
        for kennung, eintrag in self._eintraege.items():
            if eintrag.isHidden():
                continue
            if not bereich.intersects(self.visualItemRect(eintrag)):
                continue
            item = daten.get(kennung)
            if item is not None and item["url"] not in self._bilder:
                sichtbar.append(item)
        self.lader.sichtbar_setzen(x["url"] for x in sichtbar)
        referer = self._referer() or ""
        for item in sichtbar:
            self.lader.anfordern(item, item.get("page") or referer)

    def _bild_da(self, schluessel, bild):
        if len(self._bilder) > SPEICHER_MAX:
            # Das Älteste zuerst; Python-Wörterbücher behalten die Reihenfolge.
            for alt in list(self._bilder)[:SPEICHER_MAX // 4]:
                self._bilder.pop(alt, None)
        pixmap = QPixmap.fromImage(bild) if not bild.isNull() else None
        self._bilder[schluessel] = pixmap
        if pixmap is None:
            return                      # Platzhalter bleibt stehen
        self.blockSignals(True)
        try:
            for kennung in self._nach_url.get(schluessel, []):
                eintrag = self._eintraege.get(kennung)
                if eintrag is not None:
                    eintrag.setData(BILD, pixmap)
        finally:
            self.blockSignals(False)

    def schliessen(self):
        self.lader.schliessen()
