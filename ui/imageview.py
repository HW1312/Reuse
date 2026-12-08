"""Bild-/GIF-Betrachter mit Zoom und Pan.

Bewusst kein QGraphicsView: ein eigenes `paintEvent` ist hier kürzer, erlaubt
animierte GIFs über QMovie und ein sauberes „Fit"-Verhalten beim Resize.
"""

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMovie, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

MIN_SCALE = 0.05
MAX_SCALE = 20.0

KARO = 10                   # Kantenlänge eines Karos in logischen Pixeln
CACHE_MAX_BYTES = 8 << 20   # bis hierhin darf ein GIF komplett im Speicher liegen


def _karo_kachel(hell, dunkel, dpr):
    """Zwei mal zwei Karos als kachelbares Pixmap.

    Das Muster wird einmal gebaut und danach nur noch gekachelt gezeichnet —
    siehe `_draw_checkerboard`, warum das der Unterschied zwischen flüssig
    und eingefroren ist.
    """
    kante = KARO * 2
    pm = QPixmap(int(kante * dpr), int(kante * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(dunkel)
    painter = QPainter(pm)
    painter.fillRect(QRectF(0, 0, KARO, KARO), hell)
    painter.fillRect(QRectF(KARO, KARO, KARO, KARO), hell)
    painter.end()
    return pm


class ImageView(QWidget):
    """Zeigt ein Bild oder GIF; Mausrad zoomt, Ziehen verschiebt."""

    scale_changed = Signal(float, bool)   # faktor, ist_fit
    message_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setMinimumHeight(180)

        self._pixmap = QPixmap()
        self._movie = None
        self._scale = 1.0
        self._fit = True
        self._offset = QPoint(0, 0)
        self._drag_from = None
        self._message = "Wähle links eine Datei aus"
        self._colors = None
        self._karo_kachel = None
        self._karo_key = None

    # -- Inhalt ----------------------------------------------------------

    def apply_palette(self, c):
        self._colors = c
        self.update()

    def clear(self, message="Wähle links eine Datei aus"):
        self._stop_movie()
        self._pixmap = QPixmap()
        self._message = message
        self._fit = True
        self._offset = QPoint(0, 0)
        self.update()
        self.message_changed.emit(message)

    def set_pixmap(self, pixmap):
        self._stop_movie()
        self._pixmap = pixmap
        self._message = ""
        self.fit_to_view()

    def set_movie(self, device):
        """Startet ein animiertes GIF. `device` ist ein offener QBuffer/QIODevice,
        den der Aufrufer am Leben halten muss."""
        self._stop_movie()
        movie = QMovie(device)
        # `CacheAll` hält jedes einzelne Bild entpackt im Speicher. Bei einem
        # kurzen GIF ist das genau richtig — es läuft dann ruckelfrei in der
        # Schleife. Bei einer langen Datei in hoher Auflösung sind es schnell
        # mehrere Gigabyte, und die Vorschau reisst die App mit sich. Ab einer
        # gewissen Grösse wird deshalb lieber je Bild neu entpackt.
        gross = False
        try:
            gross = device.size() > CACHE_MAX_BYTES
        except (AttributeError, TypeError):
            pass
        movie.setCacheMode(QMovie.CacheNone if gross else QMovie.CacheAll)
        if not movie.isValid():
            return False
        self._movie = movie
        movie.frameChanged.connect(self._on_movie_frame)
        movie.start()
        self._message = ""
        return True

    def _on_movie_frame(self, _index):
        was_empty = self._pixmap.isNull()
        self._pixmap = self._movie.currentPixmap()
        if was_empty:
            self.fit_to_view()
        else:
            self.update()

    def _stop_movie(self):
        if self._movie:
            try:
                self._movie.frameChanged.disconnect(self._on_movie_frame)
            except (RuntimeError, TypeError):
                pass
            self._movie.stop()
            self._movie = None

    def has_image(self):
        return not self._pixmap.isNull()

    # -- Zoom / Pan -------------------------------------------------------

    def fit_scale(self):
        if self._pixmap.isNull():
            return 1.0
        pw, ph = self._pixmap.width(), self._pixmap.height()
        if pw == 0 or ph == 0:
            return 1.0
        return min((self.width() - 24) / pw, (self.height() - 24) / ph, 1.0) or 1.0

    def fit_to_view(self):
        self._fit = True
        self._offset = QPoint(0, 0)
        self._scale = self.fit_scale()
        self.update()
        self.scale_changed.emit(self._scale, True)

    def set_scale(self, value, anchor=None):
        if self._pixmap.isNull():
            return
        value = max(MIN_SCALE, min(MAX_SCALE, value))
        if abs(value - self._scale) < 1e-6:
            return

        if anchor is not None:
            # Punkt unter dem Cursor bleibt beim Zoomen an Ort und Stelle.
            center = QPoint(self.width() // 2, self.height() // 2)
            rel = anchor - center - self._offset
            factor = value / self._scale
            self._offset = self._offset - QPoint(
                int(rel.x() * (factor - 1)), int(rel.y() * (factor - 1))
            )

        self._scale = value
        self._fit = False
        self.update()
        self.scale_changed.emit(self._scale, False)

    def zoom_by(self, factor, anchor=None):
        self.set_scale(self._scale * factor, anchor)

    def zoom_actual(self):
        self._offset = QPoint(0, 0)
        self.set_scale(1.0)

    # -- Ereignisse --------------------------------------------------------

    def wheelEvent(self, event):
        if self._pixmap.isNull():
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        self.zoom_by(1.15 if delta > 0 else 1 / 1.15, event.position().toPoint())
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.has_image():
            self._drag_from = event.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._drag_from is not None:
            pos = event.position().toPoint()
            self._offset += pos - self._drag_from
            self._drag_from = pos
            self._fit = False
            self.update()
        elif self.has_image():
            self.setCursor(Qt.OpenHandCursor)

    def mouseReleaseEvent(self, _event):
        self._drag_from = None
        self.setCursor(Qt.OpenHandCursor if self.has_image() else Qt.ArrowCursor)

    def mouseDoubleClickEvent(self, _event):
        if self.has_image():
            self.fit_to_view() if not self._fit else self.zoom_actual()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fit and self.has_image():
            self._scale = self.fit_scale()
            self.scale_changed.emit(self._scale, True)

    # -- Zeichnen ----------------------------------------------------------

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        c = self._colors
        bg = QColor(c["bg_sunken"]) if c else QColor("#080b11")
        painter.fillRect(self.rect(), bg)

        if self._pixmap.isNull():
            painter.setPen(QPen(QColor(c["text_dim"]) if c else QColor("#5d6b80")))
            painter.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, self._message)
            return

        w = self._pixmap.width() * self._scale
        h = self._pixmap.height() * self._scale
        x = (self.width() - w) / 2 + self._offset.x()
        y = (self.height() - h) / 2 + self._offset.y()
        target = QRectF(x, y, w, h)

        self._draw_checkerboard(painter, target)
        painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))

        painter.setPen(QPen(QColor(c["border"]) if c else QColor("#212b3a"), 1))
        painter.drawRect(target)

    def _karo(self):
        """Die Kachel — neu gebaut, wenn Theme oder Bildschirmauflösung wechseln."""
        c = self._colors
        hell = QColor(c["surface"]) if c else QColor("#121823")
        dunkel = QColor(c["bg_sunken"]) if c else QColor("#080b11")
        dpr = self.devicePixelRatioF()
        key = (hell.rgb(), dunkel.rgb(), dpr)
        if self._karo_key != key:
            self._karo_kachel = _karo_kachel(hell, dunkel, dpr)
            self._karo_key = key
        return self._karo_kachel

    def _draw_checkerboard(self, painter, rect):
        """Karomuster hinter dem Bild, damit Transparenz sichtbar wird.

        Gekachelt statt Karo für Karo: bei einem grossen Bild auf voller
        Vergrösserung wären das sonst hunderttausende Einzelaufrufe — und zwar
        bei *jedem* Neuzeichnen, also bei jeder Rastung des Mausrads, jedem
        Pixel Ziehen und jedem GIF-Bild. Genau dort fror die Ansicht ein.

        Gezeichnet wird ausserdem nur der sichtbare Ausschnitt: was neben dem
        Fenster liegt, kostete vorher trotzdem Rechenzeit.
        """
        sichtbar = rect.intersected(QRectF(self.rect())).toAlignedRect()
        if sichtbar.isEmpty():
            return
        # Das Muster hängt am Bild, nicht am Fenster — sonst wanderte es beim
        # Ziehen unter dem Bild hindurch.
        kante = KARO * 2
        versatz = QPoint(int(sichtbar.left() - rect.left()) % kante,
                         int(sichtbar.top() - rect.top()) % kante)
        painter.drawTiledPixmap(sichtbar, self._karo(), versatz)
