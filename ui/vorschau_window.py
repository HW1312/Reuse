"""Vorschau eines einzelnen Eintrags in einem kleinen eigenen Fenster.

Gebaut für den Sammelkorb. Der hat keine Vorschaufläche wie die Medienseite
und soll auch keine bekommen: er ist schmal und steht neben dem Browser. Wer
beim Sichten wissen will, was hinter `stream_mp4_720.mp4` steckt, braucht das
Bild trotzdem — und zwar, ohne die Seite zu verlassen, auf der er sammelt.

Es gibt nur *ein* solches Fenster. Wer zehn Einträge nacheinander ansieht,
will keine zehn Fenster wegklicken, sondern eines, das den Inhalt wechselt und
dort stehen bleibt, wo er es hingeschoben hat.

Die Bausteine sind dieselben wie auf der Medienseite: `ImageView` für Bilder
und GIFs, `VideoView` für Videos. Den Notweg bei Hotlink-Schutz — Datei mit
`Referer` holen und lokal abspielen — hängt die Medienseite an, sie hat ihn
schon (siehe `MediaPage.vorschau_zeigen`).
"""

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, Signal
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import QStackedWidget, QWidget

from .imageview import ImageView
from .korb_window import TYP_NAMEN
from .rahmen import Griffleiste, RahmenlosMixin
from .tasks import PreviewFetchTask, video_cache_path
from .theme import SP_2, SP_3
from .videoview import VideoView
from .widgets import IconButton, Label, hbox, vbox


def _groesse(anzahl):
    kb = anzahl / 1024
    return f"{kb:.0f} KB" if kb < 1024 else f"{kb / 1024:.1f} MB"


class VorschauWindow(RahmenlosMixin, QWidget):
    """Zeigt einen Korb-Eintrag: Bild und GIF im Betrachter, Video im Player."""

    closed = Signal()

    def __init__(self, colors, parent=None):
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint)
        self.setObjectName("vorschauWindow")
        self.setWindowTitle("Vorschau — Reuse")
        self.resize(560, 420)
        self.setMinimumSize(320, 240)

        self._eintrag = {}
        # QMovie liest während der Wiedergabe aus diesem Puffer — er muss so
        # lange leben wie die Animation, nicht nur bis zum Ende der Methode.
        self._gif_bytes = None
        self._gif_buffer = None

        root = vbox(self, margins=(SP_3, SP_3, SP_3, SP_3), spacing=SP_2)
        root.addWidget(self._build_head())
        self.lbl_url = Label("", role="hint", elide=True)
        root.addWidget(self.lbl_url)

        self.image_view = ImageView()
        self.video_view = VideoView()
        self.stapel = QStackedWidget()
        self.stapel.addWidget(self.image_view)      # 0
        self.stapel.addWidget(self.video_view)      # 1
        root.addWidget(self.stapel, 1)

        self.laden_task = PreviewFetchTask(self)
        self.laden_task.loaded.connect(self._bild_geladen)
        self.laden_task.error.connect(self._bild_fehler)

        self.apply_palette(colors)
        self.rahmen_einrichten()

    def _build_head(self):
        kopf = Griffleiste("vorschauHeader", vollbild=False, parent=self)
        head = hbox(kopf, spacing=SP_2)
        self.lbl_name = Label("Vorschau", role="cardTitle", elide=True)
        head.addWidget(self.lbl_name, 1)
        self.lbl_info = Label("", role="hint")
        head.addWidget(self.lbl_info)

        self.btn_top = IconButton("pin", "Immer im Vordergrund", size=15)
        self.btn_top.setCheckable(True)
        self.btn_top.toggled.connect(self._top_umschalten)
        head.addWidget(self.btn_top)
        self.btn_zu = IconButton("x", "Schliessen  (Esc)", size=15, on_click=self.close)
        head.addWidget(self.btn_zu)
        return kopf

    # -- Inhalt ---------------------------------------------------------

    def seite(self):
        """Die Seite, von der der gezeigte Eintrag stammt — der Referer."""
        return self._eintrag.get("page") or None

    def zeigen(self, eintrag):
        """Einen Eintrag anzeigen; der vorige wird dabei abgelöst."""
        self._eintrag = dict(eintrag)
        url = eintrag["url"]
        name = eintrag.get("filename") or url
        self.setWindowTitle(f"{name} — Vorschau")
        self.lbl_name.setText(name)
        self.lbl_name.setToolTip(name)
        self.lbl_url.setText(url)
        self.lbl_url.setToolTip(url)
        self.lbl_info.setText(self._typ())

        if eintrag.get("type") == "video":
            self._video_zeigen(url)
        else:
            self._bild_zeigen(url)

    def _typ(self):
        art = self._eintrag.get("type")
        return TYP_NAMEN.get(art, art or "?")

    def _video_zeigen(self, url, lokal=None):
        # Ein laufendes GIF bliebe sonst unsichtbar im Hintergrund am Rechnen.
        self.image_view.clear("")
        self.stapel.setCurrentIndex(1)
        self.video_view.set_source(url, autoplay=True, local_path=lokal)

    def _bild_zeigen(self, url):
        # Stoppt auch den Ton eines Videos, das vorher hier lief.
        self.video_view.clear("")
        self.stapel.setCurrentIndex(0)
        self.image_view.clear("Vorschau wird geladen …")
        self.laden_task.start(url, referer=self.seite())

    def _bild_geladen(self, url, data, content_type):
        # Wer schnell weiterklickt, bekommt die Antwort des vorigen Eintrags
        # noch nachgereicht — die gehört nicht mehr hierher.
        if url != self._eintrag.get("url"):
            return

        # Hinter einer Bild- oder GIF-Adresse steckt oft ein kurzes Video.
        if content_type.lower().startswith("video/"):
            self._als_video(url, data)
            return

        self._gif_bytes = QByteArray(data)
        self._gif_buffer = QBuffer(self._gif_bytes)
        self._gif_buffer.open(QIODevice.ReadOnly)

        # Am Inhalt entschieden, nicht an der Endung: animiert sind auch WebPs.
        leser = QImageReader(self._gif_buffer)
        animiert = leser.supportsAnimation() and leser.imageCount() != 1
        masse = leser.size()
        self._gif_buffer.seek(0)

        if animiert and self.image_view.set_movie(self._gif_buffer):
            self._info_setzen(len(data), masse.width(), masse.height())
            return

        pixmap = QPixmap()
        if pixmap.loadFromData(data):
            self.image_view.set_pixmap(pixmap)
            self._info_setzen(len(data), pixmap.width(), pixmap.height())
            return

        # Weder Standbild noch Animation — dann vermutlich doch ein Video.
        self._als_video(url, data)

    def _als_video(self, url, data):
        """Schon geladene Bytes abspielen, statt sie ein zweites Mal zu holen."""
        try:
            pfad = video_cache_path(url)
            pfad.write_bytes(data)
        except OSError as e:
            self.image_view.clear(f"Format kann nicht angezeigt werden\n{e}")
            return
        self._video_zeigen(url, lokal=str(pfad))

    def _bild_fehler(self, url, meldung):
        if url == self._eintrag.get("url"):
            self.image_view.clear(f"Vorschau nicht ladbar\n{meldung[:80]}")

    def _info_setzen(self, anzahl, breite=0, hoehe=0):
        teile = [self._typ()]
        if breite > 0 and hoehe > 0:
            teile.append(f"{breite}×{hoehe}")
        teile.append(_groesse(anzahl))
        self.lbl_info.setText(" · ".join(teile))

    # -- Fenster --------------------------------------------------------

    def _top_umschalten(self, an):
        # Ein geänderter Fensterhinweis meldet das Fenster neu an; ohne die
        # festgehaltene Lage spränge es dabei an eine andere Stelle.
        lage = self.geometry()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, bool(an))
        self.setGeometry(lage)
        self.show()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def apply_palette(self, c):
        # Die Flächenfarbe kommt aus dem globalen Stylesheet (#vorschauWindow).
        self.rahmen_flaeche_faerben(c["bg"])
        self.image_view.apply_palette(c)
        self.video_view.apply_palette(c)
        for knopf in (self.btn_top, self.btn_zu):
            knopf.apply_palette(c)

    def closeEvent(self, event):
        self.video_view.shutdown()
        self.rahmen_abbauen()
        self.closed.emit()
        super().closeEvent(event)
