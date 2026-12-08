"""Video-Wiedergabe über Qt Multimedia.

Warum nicht einfach ein `<video>` im eingebauten Browser: das PySide6-Wheel
liefert Chromium **ohne** proprietäre Codecs — H.264/AAC fehlt, und genau das
steckt in fast jedem MP4. Qt Multimedia bringt dagegen ein eigenes FFmpeg-
Backend mit, das H.264, H.265, AAC und MP3 abspielt. Videos laufen deshalb
hier im Qt-Player statt in der HTML-Vorschau.

Der Player streamt direkt von der URL. Wehrt sich der Server (Hotlink-Schutz,
Cookies, exotisches Streaming), meldet sich `fallback_requested` — die Medien-
Seite lädt die Datei dann herunter und spielt sie lokal ab.

Damit in diesem Fall nicht bloss eine Fehlermeldung dasteht, fragt der Player
über `poster_requested` den Anfang der Datei an und zieht daraus ein Standbild
(Sekunde 3). Man sieht also, *was* das Video ist, bevor man es ganz lädt.
"""

import os

from PySide6.QtCore import QObject, QPointF, QRect, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPixmap, QPolygonF
from PySide6.QtMultimedia import QAudio, QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QSizePolicy, QSlider, QStackedWidget, QWidget

from .theme import SP_2, SP_3, SP_4
from .widgets import Button, IconButton, Label, hbox, vbox

POSTER_MS = 3000            # Standbild aus Sekunde 3 — der Vorspann ist da vorbei
POSTER_TIMEOUT_MS = 9000

DEFAULT_VOLUME = 50         # Startwert, solange nichts gespeichert ist


class _VolumeStore(QObject):
    """Eine Lautstärke für alle Videoflächen — Vorschau, Popout, Vollbild.

    Der Wert gehört nicht einzelnen Ansichten, sonst fängt jedes neue Video
    wieder bei einem Vorgabewert an. Wer ihn irgendwo verstellt, verstellt ihn
    überall und dauerhaft.

    Geschrieben wird in das Einstellungs-Wörterbuch des Programms, nicht direkt
    in die Datei: sonst überschreibt der nächste `save_settings` aus einer
    anderen Ecke den Wert wieder mit seinem eigenen, älteren Stand.
    """

    changed = Signal(int)

    def __init__(self):
        super().__init__()
        self._settings = None
        self._value = DEFAULT_VOLUME
        # Beim Ziehen am Regler feuert valueChanged pro Pixel — die Datei
        # soll deswegen nicht hundertmal geschrieben werden.
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self._write)

    def bind(self, settings):
        """Einmal beim Start mit den Programmeinstellungen verbinden."""
        self._settings = settings
        self.set_value(settings.get("video_volume", DEFAULT_VOLUME), save=False)

    def value(self):
        return self._value

    def set_value(self, value, save=True):
        value = max(0, min(100, int(value or 0)))
        if value == self._value:
            return
        self._value = value
        if self._settings is not None:
            self._settings["video_volume"] = value
            if save:
                self._save_timer.start()
        self.changed.emit(value)

    def _write(self):
        if self._settings is None:
            return
        from core import save_settings
        save_settings(self._settings)


volume_store = _VolumeStore()


def _mmss(ms):
    """Millisekunden als 3:07 bzw. 1:02:44."""
    if ms is None or ms <= 0:
        return "0:00"
    total = int(ms // 1000)
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class PosterGrabber(QObject):
    """Zieht ein einzelnes Standbild aus einer Videodatei.

    Läuft über einen zweiten, unsichtbaren QMediaPlayer ohne Tonausgang: Datei
    laden, an die gewünschte Stelle springen, das erste brauchbare Bild
    mitnehmen, aufhören. Bei angeschnittenen Dateien (nur der Anfang geladen)
    reicht das oft trotzdem — sonst meldet sich `failed`.
    """

    ready = Signal(object)          # QImage
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._player = QMediaPlayer(self)
        self._sink = QVideoSink(self)
        # setVideoSink, nicht setVideoOutput: nur so landen die Einzelbilder
        # wirklich in unserer Senke.
        self._player.setVideoSink(self._sink)
        self._sink.videoFrameChanged.connect(self._on_frame)
        self._player.mediaStatusChanged.connect(self._on_status)
        self._player.errorOccurred.connect(lambda _e, t: self._give_up(t or "Kein Standbild"))

        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(POSTER_TIMEOUT_MS)
        self._timeout.timeout.connect(lambda: self._give_up("Zeitüberschreitung"))

        self._target_ms = POSTER_MS
        self._letztes = None
        self._fertig = True
        self._gestartet = False

    def grab(self, path, at_ms=POSTER_MS):
        self._fertig = False
        self._gestartet = False
        self._letztes = None
        self._target_ms = at_ms
        self._player.setSource(QUrl.fromLocalFile(os.path.abspath(path)))
        self._timeout.start()

    def cancel(self):
        self._fertig = True
        self._timeout.stop()
        self._player.stop()
        self._player.setSource(QUrl())

    def _on_status(self, status):
        if self._fertig:
            return
        if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            # Nur beim ersten Mal: jeder Sprung löst wieder ein „geladen" aus,
            # und aus zwei Sprüngen würde sonst eine Endlosschleife.
            if self._gestartet:
                return
            self._gestartet = True
            dauer = self._player.duration()
            if dauer and dauer < self._target_ms:
                self._target_ms = dauer // 2      # kurzer Clip: Mitte statt Sekunde 3
            self._player.play()                   # ohne QAudioOutput bleibt es stumm
            self._player.setPosition(self._target_ms)
        elif status == QMediaPlayer.InvalidMedia:
            self._give_up("Datei liefert kein Bild")

    def _on_frame(self, frame):
        if self._fertig or not frame.isValid():
            return
        bild = frame.toImage()
        if bild.isNull():
            return
        self._letztes = bild
        if self._player.position() + 40 >= self._target_ms:
            self._finish(bild)

    def _finish(self, bild):
        self._fertig = True
        self._timeout.stop()
        self._player.stop()
        self._player.setSource(QUrl())
        self.ready.emit(bild)

    def _give_up(self, grund):
        if self._fertig:
            return
        if self._letztes is not None:
            self._finish(self._letztes)           # lieber ein frühes Bild als keines
            return
        self._fertig = True
        self._timeout.stop()
        self._player.setSource(QUrl())
        self.failed.emit(grund)


class _Poster(QWidget):
    """Die Fläche, solange kein Video läuft: Hinweistext, optional ein Standbild.

    Mit Standbild wird sie anklickbar und zeigt einen Abspielknopf — der Klick
    löst dasselbe aus wie der Knopf darunter (Datei holen und abspielen).
    """

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._pixmap = QPixmap()
        self._scaled = QPixmap()
        self._text = ""
        self._colors = None
        self._clickable = False

    def set_image(self, image):
        self._pixmap = QPixmap.fromImage(image) if image is not None else QPixmap()
        self._scaled = QPixmap()
        self.update()

    def has_image(self):
        return not self._pixmap.isNull()

    def set_text(self, text):
        self._text = text or ""
        self.update()

    def set_clickable(self, on):
        self._clickable = bool(on)
        self.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)
        self.update()

    def apply_palette(self, c):
        self._colors = c
        self.update()

    def mousePressEvent(self, event):
        if self._clickable and event.button() == Qt.LeftButton:
            self.clicked.emit()
        else:
            super().mousePressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._scaled = QPixmap()

    def paintEvent(self, _event):
        c = self._colors or {}
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.fillRect(self.rect(), QColor(c.get("bg_sunken", "#080b11")))

        rand = 14
        bild = QRect()
        if not self._pixmap.isNull():
            if self._scaled.isNull():
                self._scaled = self._pixmap.scaled(self.size(), Qt.KeepAspectRatio,
                                                   Qt.SmoothTransformation)
            bild = QRect((self.width() - self._scaled.width()) // 2,
                         (self.height() - self._scaled.height()) // 2,
                         self._scaled.width(), self._scaled.height())
            painter.drawPixmap(bild.topLeft(), self._scaled)
            # Leichter Schleier: das Standbild ist Vorschau, nicht Wiedergabe.
            painter.fillRect(bild, QColor(0, 0, 0, 80))
            if self._clickable:
                self._draw_play(painter, c, bild.center())

        if not self._text:
            return

        if bild.isNull():
            painter.setPen(QColor(c.get("text_dim", "#5d6b80")))
            painter.drawText(self.rect().adjusted(rand, rand, -rand, -rand),
                             Qt.AlignCenter | Qt.TextWordWrap, self._text)
            return

        # Mit Standbild: Text in ein Band am unteren Rand, sonst wird er unlesbar.
        breite = self.width() - 2 * rand
        hoehe = painter.fontMetrics().boundingRect(
            QRect(0, 0, breite, 1000), Qt.TextWordWrap | Qt.AlignHCenter, self._text).height()
        band = QRect(0, max(0, self.height() - hoehe - 2 * rand), self.width(), hoehe + 2 * rand)
        painter.fillRect(band, QColor(0, 0, 0, 150))
        painter.setPen(QColor(c.get("text", "#e7edf6")))
        painter.drawText(band.adjusted(rand, rand, -rand, -rand),
                         Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, self._text)

    def _draw_play(self, painter, c, mittelpunkt):
        r = 30
        mitte = QPointF(mittelpunkt)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(c.get("accent", "#4c8dff")))
        painter.drawEllipse(mitte, r, r)
        dreieck = QPolygonF([
            QPointF(mitte.x() - 9, mitte.y() - 15),
            QPointF(mitte.x() + 17, mitte.y()),
            QPointF(mitte.x() - 9, mitte.y() + 15),
        ])
        painter.setBrush(QColor(c.get("accent_fg", "#ffffff")))
        painter.drawPolygon(dreieck)


class _Stage(QVideoWidget):
    """Die Bildfläche.

    Sie schaltet **nicht** selbst ins Vollbild: `QVideoWidget.setFullScreen`
    macht die Fläche kurzerhand zum eigenen Fenster, was je nach Grafiktreiber
    in einem winzigen Fenster in der Ecke endet und sich schlecht wieder
    einfangen lässt. Stattdessen meldet sie den Wunsch, und `VideoView`
    verschiebt sie in ein richtiges Vollbildfenster.
    """

    toggled = Signal()               # Leertaste: abspielen/pause
    fullscreen_toggled = Signal()    # Doppelklick oder F
    escaped = Signal()               # Esc

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def mouseDoubleClickEvent(self, event):
        self.fullscreen_toggled.emit()
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_Escape:
            self.escaped.emit()
        elif key == Qt.Key_Space:
            self.toggled.emit()
        elif key in (Qt.Key_F, Qt.Key_F11):
            self.fullscreen_toggled.emit()
        else:
            super().keyPressEvent(event)


class _FullscreenWindow(QWidget):
    """Eigenes Vollbildfenster mit einer eigenen Bildfläche.

    Zwei Sackgassen liegen hinter dieser Lösung. `QVideoWidget.setFullScreen`
    verwandelt die Fläche selbst in ein Fenster — je nach Grafiktreiber ein
    Kästchen in der Ecke, aus dem man kaum zurückfindet. Die eingebettete
    Fläche hierher umzuhängen ging auch nicht: die Einzelbilder kamen zwar
    weiter an, gezeichnet wurde aber nichts mehr, weil die Zeichenfläche am
    alten Fenster hing. Also bekommt das Vollbild eine frische Fläche, und der
    Player schaltet seine Ausgabe darauf um.
    """

    beenden = Signal()
    abspielen_umschalten = Signal()

    def __init__(self, stage, controls=None):
        super().__init__(None)
        self.setWindowTitle("Video — Vollbild")
        self.setStyleSheet("background:#000;")
        aufbau = vbox(self, margins=(0, 0, 0, 0), spacing=0)
        aufbau.addWidget(stage, 1)
        # Dieselbe Leiste wie im kleinen Fenster — umgehängt, nicht
        # nachgebaut: zwei Sätze Regler müssten sonst dauernd abgeglichen
        # werden, und einer liefe garantiert irgendwann hinterher.
        if controls is not None:
            aufbau.addWidget(controls)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Escape, Qt.Key_F, Qt.Key_F11):
            self.beenden.emit()
        elif key == Qt.Key_Space:
            self.abspielen_umschalten.emit()
        else:
            super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.beenden.emit()
        event.accept()


class VideoView(QWidget):
    """Videoflächen-Widget mit Steuerleiste — Ersatz für das HTML-`<video>`."""

    message_changed = Signal(str)
    fallback_requested = Signal(str)      # url — bitte herunterladen und lokal abspielen
    poster_requested = Signal(str)        # url — bitte den Anfang holen, für ein Standbild

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(180)

        self._colors = None
        self._source_url = ""
        self._wanted_url = ""
        self._local_path = None
        self._seeking = False
        self._message = "Wähle links eine Datei aus"
        self._grabber = None
        self._poster_pending = False
        self._pending_seek = 0
        self._fs_window = None
        self._fehlgeschlagen = False    # Wiedergabe abgelehnt -> Hotlink-Verdacht

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)

        self._build()
        # Gemeinsamer Stand statt eigener Vorgabe — und Änderungen aus anderen
        # Ansichten kommen hier an, ohne dass ein Video neu geladen werden muss.
        self._apply_volume(volume_store.value())
        volume_store.changed.connect(self._on_store_volume)
        self.player.setVideoOutput(self.stage)

        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.mediaStatusChanged.connect(self._on_status)
        self.player.errorOccurred.connect(self._on_error)

    # -- Aufbau ------------------------------------------------------------

    def _build(self):
        root = vbox(self, spacing=SP_2)

        self.stage = _Stage()
        self.stage.toggled.connect(self.toggle_play)
        self.stage.fullscreen_toggled.connect(self._toggle_fullscreen)
        self.stage.escaped.connect(self._end_fullscreen)

        self.placeholder = _Poster()
        self.placeholder.set_text(self._message)
        self.placeholder.clicked.connect(self._request_fallback)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.placeholder)      # 0
        self.stack.addWidget(self.stage)            # 1
        root.addWidget(self.stack, 1)

        self._root = root
        self.controls = QWidget()
        controls = hbox(self.controls, spacing=SP_2)

        self.btn_play = IconButton("play", "Abspielen / Pause  (Leertaste)", on_click=self.toggle_play)
        controls.addWidget(self.btn_play)

        self.lbl_time = Label("0:00", role="hint")
        self.lbl_time.setMinimumWidth(42)
        self.lbl_time.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        controls.addWidget(self.lbl_time)

        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 0)
        self.seek.setEnabled(False)
        self.seek.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.seek.sliderReleased.connect(self._on_seek_released)
        self.seek.sliderMoved.connect(lambda v: self.lbl_time.setText(_mmss(v)))
        controls.addWidget(self.seek, 1)

        self.lbl_total = Label("0:00", role="hint")
        self.lbl_total.setMinimumWidth(42)
        controls.addWidget(self.lbl_total)

        self.btn_mute = IconButton("volume", "Ton aus", on_click=self._toggle_mute)
        controls.addWidget(self.btn_mute)

        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(volume_store.value())
        self.volume.setFixedWidth(76)
        self.volume.setToolTip("Lautstärke")
        self.volume.valueChanged.connect(self._on_volume)
        controls.addWidget(self.volume)

        self.btn_full = IconButton("maximize", "Vollbild  (Doppelklick, Esc beendet)",
                                   on_click=self._toggle_fullscreen)
        controls.addWidget(self.btn_full)

        root.addWidget(self.controls)

        self.btn_fallback = Button("Herunterladen und lokal abspielen", "download",
                                   variant="ghost", on_click=self._request_fallback)
        self.btn_fallback.hide()
        root.addWidget(self.btn_fallback)

        self._set_controls_enabled(False)

    def _set_controls_enabled(self, on):
        for w in (self.btn_play, self.seek, self.btn_mute, self.volume, self.btn_full):
            w.setEnabled(on)

    # -- Inhalt ------------------------------------------------------------

    def set_source(self, url, autoplay=True, local_path=None, start_ms=0):
        """Spielt `url` ab.

        `local_path` ist die bereits geladene Datei, falls vorhanden, und
        `start_ms` die Stelle, an der es weitergehen soll — damit ein Video,
        das aus der Vorschau ins eigene Fenster wandert, nicht von vorn
        beginnt.
        """
        self.player.stop()
        self._source_url = url
        self._wanted_url = url
        self._local_path = local_path
        self._pending_seek = max(0, int(start_ms))
        self._poster_pending = False
        self._fehlgeschlagen = False
        self.btn_fallback.hide()
        self.placeholder.set_clickable(False)

        target = local_path or url
        if local_path or os.path.exists(target):
            qurl = QUrl.fromLocalFile(os.path.abspath(target))
        else:
            qurl = QUrl(target)

        self._show_message("Video wird geladen …")
        self.player.setSource(qurl)
        self._set_controls_enabled(True)
        if autoplay:
            self.player.play()

    def clear(self, message="Wähle links eine Datei aus"):
        self._end_fullscreen()          # ohne Video kein Vollbild
        self.player.stop()
        self.player.setSource(QUrl())
        if self._grabber is not None:
            self._grabber.cancel()
        self._source_url = ""
        self._wanted_url = ""
        self._local_path = None
        self._poster_pending = False
        self._fehlgeschlagen = False
        self.seek.setRange(0, 0)
        self.seek.setValue(0)
        self.lbl_time.setText("0:00")
        self.lbl_total.setText("0:00")
        self.btn_fallback.hide()
        self.placeholder.set_image(None)
        self.placeholder.set_clickable(False)
        self._set_controls_enabled(False)
        self._show_message(message)

    def show_status(self, text):
        """Nur den Hinweistext wechseln — Wiedergabe und Standbild bleiben stehen."""
        self._show_message(text)

    def begin_fetch(self, url):
        """Die Datei wird jetzt geholt: Player leeren, Standbild aber behalten."""
        self.player.stop()
        self.player.setSource(QUrl())
        self._source_url = ""
        self._wanted_url = url
        self._local_path = None
        self._fehlgeschlagen = False
        self.btn_fallback.hide()
        self.placeholder.set_clickable(False)
        self._set_controls_enabled(False)
        self._show_message("Video wird geladen …")

    def wants(self, url):
        """Gilt eine Antwort auf `url` noch, oder ist längst etwas anderes dran?"""
        return bool(url) and url == self._wanted_url

    def confirm_hotlink(self):
        """Der Abruf mit `Referer` hat geliefert, das Streamen nicht.

        Damit ist der Hotlink-Schutz keine Vermutung mehr, sondern belegt:
        derselbe Server gibt die Datei heraus, sobald die Herkunftsseite
        mitgeschickt wird. Qt Multimedia kann diesen Kopf beim Streamen nicht
        setzen — deshalb bleibt nur der Umweg über die lokale Kopie.
        """
        if self._local_path is not None or not self._fehlgeschlagen:
            return
        self._show_message(
            "Der Server gibt dieses Video nur an seine eigene Seite heraus "
            "(Hotlink-Schutz).\nMit „Herunterladen und lokal abspielen“ "
            "läuft es — dabei geht die Herkunftsseite als Referer mit.")

    def load_poster(self, path):
        """Zieht aus `path` ein Standbild und zeigt es als Vorschau."""
        if self._grabber is None:
            self._grabber = PosterGrabber(self)
            self._grabber.ready.connect(self.set_poster)
        self._grabber.grab(path)

    def set_poster(self, image):
        self.placeholder.set_image(image)
        self.placeholder.set_clickable(True)
        self.stack.setCurrentIndex(0)

    def stop(self):
        self.player.stop()

    def pause(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()

    def shutdown(self):
        """Vor dem Schliessen: Wiedergabe beenden, sonst hängt das Backend im Abbau."""
        try:
            self._end_fullscreen()
            self.player.stop()
            self.player.setSource(QUrl())
            if self._grabber is not None:
                self._grabber.cancel()
        except RuntimeError:
            pass

    # -- Steuerung ---------------------------------------------------------

    def toggle_play(self):
        if not self._source_url:
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()
            self._show_video()      # z. B. nach „läuft im eigenen Fenster"

    def current_position(self):
        return self.player.position()

    def local_path(self):
        return self._local_path

    def _on_seek_released(self):
        self._seeking = False
        self.player.setPosition(self.seek.value())

    def _toggle_mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.btn_mute.set_icon_name("volume-x" if self.audio.isMuted() else "volume")
        self.btn_mute.setToolTip("Ton an" if self.audio.isMuted() else "Ton aus")

    def _on_volume(self, value):
        """Regler bewegt — Wert gilt ab jetzt für alle Ansichten."""
        self._apply_volume(value)
        volume_store.set_value(value)

    def _on_store_volume(self, value):
        """Anderswo verstellt — Regler nachziehen, ohne zurückzumelden."""
        if self.volume.value() == value:
            return
        blockiert = self.volume.blockSignals(True)
        self.volume.setValue(value)
        self.volume.blockSignals(blockiert)
        self._apply_volume(value)

    def _apply_volume(self, value):
        # Der Regler soll sich linear anfühlen; das Ohr hört logarithmisch.
        self.audio.setVolume(QAudio.convertVolume(value / 100, QAudio.LogarithmicVolumeScale,
                                                  QAudio.LinearVolumeScale))
        if self.audio.isMuted() and value > 0:
            self._toggle_mute()

    def is_fullscreen(self):
        return self._fs_window is not None

    def _toggle_fullscreen(self):
        if self._fs_window is not None:
            self._end_fullscreen()
            return
        if not self._source_url:
            return

        flaeche = _Stage()                       # frische Fläche fürs Vollbild
        flaeche.toggled.connect(self.toggle_play)
        flaeche.fullscreen_toggled.connect(self._end_fullscreen)
        flaeche.escaped.connect(self._end_fullscreen)

        fenster = _FullscreenWindow(flaeche, self.controls)
        if self._colors:
            # Über dem Video braucht die Leiste einen eigenen Grund, sonst
            # steht sie ohne Kontrast auf dem Bild.
            self.controls.setStyleSheet(
                f"background:{self._colors['bg']};")
            self.controls.setContentsMargins(SP_4, SP_2, SP_4, SP_2)
        fenster.beenden.connect(self._end_fullscreen)
        fenster.abspielen_umschalten.connect(self.toggle_play)
        self._fs_window = fenster

        # Auf dem Bildschirm bleiben, auf dem das Fenster gerade steht —
        # sonst springt das Vollbild auf den Hauptmonitor.
        bildschirm = self.screen() or QGuiApplication.primaryScreen()
        if bildschirm is not None:
            fenster.setGeometry(bildschirm.geometry())
        fenster.showFullScreen()
        # Erst zeigen, dann umschalten: die Fläche braucht ihr Fenster, bevor
        # sie etwas darstellen kann.
        self.player.setVideoOutput(flaeche)
        flaeche.setFocus()

        self.btn_full.setToolTip("Vollbild beenden  (Esc)")
        # Im kleinen Fenster bleibt sonst die letzte Meldung stehen.
        self.placeholder.set_text("Video läuft im Vollbild — Esc beendet")
        self.placeholder.set_clickable(False)
        self.stack.setCurrentIndex(0)

    def _end_fullscreen(self):
        fenster, self._fs_window = self._fs_window, None
        if fenster is None:
            return
        self.player.setVideoOutput(self.stage)   # zurück auf die eingebettete Fläche
        # Leiste zurück ins kleine Fenster, direkt unter die Videofläche.
        self.controls.setStyleSheet("")
        self.controls.setContentsMargins(0, 0, 0, 0)
        self._root.insertWidget(1, self.controls)
        self.placeholder.set_text(self._message)
        self.stack.setCurrentIndex(1 if self._source_url else 0)
        fenster.close()
        fenster.deleteLater()
        self.btn_full.setToolTip("Vollbild  (Doppelklick, Esc beendet)")

    def _request_fallback(self):
        ziel = self._source_url or self._wanted_url
        if ziel and self._local_path is None:
            self.fallback_requested.emit(ziel)

    # -- Rückmeldungen des Players -----------------------------------------

    def _on_position(self, ms):
        if not self._seeking:
            self.seek.setValue(ms)
            self.lbl_time.setText(_mmss(ms))

    def _on_duration(self, ms):
        self.seek.setRange(0, ms)
        self.lbl_total.setText(_mmss(ms))

    def _on_state(self, state):
        playing = state == QMediaPlayer.PlayingState
        self.btn_play.set_icon_name("pause" if playing else "play")

    def _on_status(self, status):
        if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia,
                      QMediaPlayer.BufferingMedia):
            if self._pending_seek:
                ziel, self._pending_seek = self._pending_seek, 0
                self.player.setPosition(ziel)
            self._show_video()
        elif status == QMediaPlayer.InvalidMedia:
            self._fail("Dieses Format kann nicht abgespielt werden.")
        elif status == QMediaPlayer.EndOfMedia:
            self.player.setPosition(0)

    def _on_error(self, error, text):
        if error == QMediaPlayer.NoError:
            return
        self._fail(text or "Wiedergabe fehlgeschlagen.")

    def _fail(self, text):
        self._fehlgeschlagen = True
        hinweis = ""
        if self._local_path is None and self._source_url:
            hinweis = "  Manche Server liefern Videos nur an ihre eigene Seite aus — " \
                      "ein Klick aufs Bild holt die Datei her."
            self.btn_fallback.show()
            # Wenigstens ein Standbild zeigen, statt nur die Meldung. Ein
            # Fehlschlag meldet sich zweimal (Signal *und* Status), einmal reicht.
            if not self._poster_pending:
                self._poster_pending = True
                self.poster_requested.emit(self._source_url)
        self._show_message(f"{text}{hinweis}")
        self.message_changed.emit(text)

    # -- Darstellung -------------------------------------------------------

    def _show_video(self):
        # Im Vollbild ist die Fläche gar nicht im Stapel — dann gibt es hier
        # nichts umzuschalten.
        if self._fs_window is None:
            self.stack.setCurrentIndex(1)

    def _show_message(self, text):
        self._message = text
        self.placeholder.set_text(text)
        if self._fs_window is None:
            self.stack.setCurrentIndex(0)

    def apply_palette(self, c):
        self._colors = c
        # Die eigenen Knöpfe selbst versorgen: im Player-Fenster gibt es keinen
        # rekursiven Durchlauf des Hauptfensters, der das sonst erledigt.
        for knopf in (self.btn_play, self.btn_mute, self.btn_full, self.btn_fallback):
            knopf.apply_palette(c)
        self.stage.setStyleSheet(f"background:{c['bg_sunken']};")
        self.stack.setStyleSheet(
            f"QStackedWidget {{ background:{c['bg_sunken']}; "
            f"border:1px solid {c['border']}; border-radius:8px; }}")
        self.placeholder.apply_palette(c)

        # `add-page` ist der Teil rechts vom Regler — beim Abspielbalken also
        # das, was noch kommt. Ohne eigene Regel malt Qt dort seinen hellen
        # Standardbalken, und der stach aus der dunklen Leiste heraus.
        rille = f"""
            QSlider {{ height:18px; background:transparent; }}
            QSlider::groove:horizontal,
            QSlider::add-page:horizontal {{
                height:4px; border-radius:2px; background:{c['border_strong']};
            }}
            QSlider::sub-page:horizontal {{
                height:4px; border-radius:2px; background:{c['accent']};
            }}
            QSlider::handle:horizontal {{
                width:12px; height:12px; margin:-5px 0; border-radius:7px;
                background:{c['text']}; border:1px solid {c['bg_sunken']};
            }}
            QSlider::handle:horizontal:hover   {{ background:{c['accent_hover']}; }}
            QSlider::handle:horizontal:pressed {{ background:{c['accent']}; }}
            QSlider::groove:horizontal:disabled,
            QSlider::add-page:horizontal:disabled {{ background:{c['border']}; }}
            QSlider::sub-page:horizontal:disabled {{ background:{c['border_strong']}; }}
            QSlider::handle:horizontal:disabled {{
                background:{c['text_dim']}; border:none;
            }}
        """
        self.seek.setStyleSheet(rille)
        self.volume.setStyleSheet(rille)


class VideoWindow(QWidget):
    """Eigenes Fenster für ein Video — der Ersatz für „im Browser ansehen“.

    Ein Browser-Tab bringt hier nichts: Chromium fehlt der Codec. Das Fenster
    zeigt dasselbe Video gross, mit URL-Zeile im Kopf.
    """

    def __init__(self, filename, url, colors=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(filename or "Video")
        self.resize(960, 620)

        root = vbox(self, margins=(SP_4, SP_4, SP_4, SP_4), spacing=SP_3)

        self.lbl_name = Label(filename or "Video", role="leadName", wrap=True)
        root.addWidget(self.lbl_name)
        self.lbl_url = Label(url, role="hint", elide=True)
        root.addWidget(self.lbl_url)

        self.view = VideoView()
        root.addWidget(self.view, 1)

        if colors:
            self.apply_palette(colors)

    def apply_palette(self, c):
        self.setStyleSheet(f"background:{c['bg']}; color:{c['text']};")
        self.view.apply_palette(c)

    def play(self, url, local_path=None, start_ms=0):
        self.view.set_source(url, autoplay=True, local_path=local_path, start_ms=start_ms)

    def closeEvent(self, event):
        self.view.shutdown()
        super().closeEvent(event)
