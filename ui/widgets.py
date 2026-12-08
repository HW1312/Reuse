"""Wiederverwendbare UI-Bausteine.

Alle Widgets, die ein Icon tragen, implementieren `apply_palette()`. Das
Hauptfenster ruft das nach einem Theme-Wechsel rekursiv auf, damit die Icons
neu eingefärbt werden.
"""

from PySide6.QtCore import (QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .rahmen import Griffleiste, RahmenlosMixin, ecken_abrunden
from .theme import DARK, SP_1, SP_2, SP_3, SP_4


# ----------------------------------------------------------------------
# Layout-Helfer
# ----------------------------------------------------------------------

def vbox(parent=None, margins=(0, 0, 0, 0), spacing=SP_2):
    lay = QVBoxLayout(parent)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    return lay


def hbox(parent=None, margins=(0, 0, 0, 0), spacing=SP_2):
    lay = QHBoxLayout(parent)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    return lay


def divider(vertical=False):
    line = QFrame()
    line.setObjectName("vDivider" if vertical else "divider")
    if vertical:
        line.setFixedWidth(1)
    else:
        line.setFixedHeight(1)
    return line


# ----------------------------------------------------------------------
# Beschriftungen
# ----------------------------------------------------------------------

class Label(QLabel):
    def __init__(self, text="", role=None, parent=None, wrap=False, elide=False):
        super().__init__(text, parent)
        if role:
            self.setObjectName(role)
        if wrap:
            self.setWordWrap(True)
        self._elide = elide
        self._full_text = text
        if elide:
            self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def setText(self, text):
        self._full_text = text
        if self._elide:
            super().setText(self._elided(text))
        else:
            super().setText(text)

    def fullText(self):
        return self._full_text

    def _elided(self, text):
        metrics = self.fontMetrics()
        return metrics.elidedText(text, Qt.ElideRight, max(40, self.width() - 4))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._elide:
            super().setText(self._elided(self._full_text))


def section_label(text):
    return Label(text.upper(), role="sectionLabel")


# ----------------------------------------------------------------------
# Buttons
# ----------------------------------------------------------------------

class Button(QPushButton):
    """Button mit Variante (`primary`, `danger`, `ghost`, `chip`, `icon`) und Vektor-Icon."""

    def __init__(self, text="", icon_name=None, variant=None, parent=None,
                 icon_size=16, tooltip=None, on_click=None):
        super().__init__(text, parent)
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._variant = variant
        if variant:
            self.setProperty("variant", variant)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        if tooltip:
            self.setToolTip(tooltip)
        if on_click:
            self.clicked.connect(on_click)
        if icon_name:
            self.setIconSize(QSize(icon_size, icon_size))

    def set_icon_name(self, name):
        self._icon_name = name
        self._refresh_icon()

    def icon_name(self):
        return self._icon_name

    def set_variant(self, variant):
        self._variant = variant
        self.setProperty("variant", variant)
        self.style().unpolish(self)
        self.style().polish(self)
        self._refresh_icon()

    def apply_palette(self, c):
        self._colors = c
        self._refresh_icon()

    def _refresh_icon(self):
        if not self._icon_name:
            return
        c = getattr(self, "_colors", None)
        if not c:
            return
        if self._variant == "primary":
            color = c["accent_fg"]
        elif self._variant == "danger":
            color = "#ffffff"
        elif self._variant in ("ghost", "icon", "chip"):
            color = c["accent"] if self.isChecked() else c["text_muted"]
        else:
            color = c["text"]
        self.setIcon(icons.icon(self._icon_name, color, self._icon_size))

    def nextCheckState(self):
        super().nextCheckState()
        self._refresh_icon()

    def setChecked(self, checked):
        # `nextCheckState` greift nur beim Klick. Wird der Haken aus dem Code
        # gesetzt — beim Wiederherstellen eines gemerkten Zustands etwa —,
        # bliebe das Symbol sonst in der Farbe des alten Zustands stehen.
        super().setChecked(checked)
        self._refresh_icon()


class IconButton(Button):
    def __init__(self, icon_name, tooltip=None, parent=None, size=16, on_click=None):
        super().__init__("", icon_name, "icon", parent, size, tooltip, on_click)
        self.setFixedSize(QSize(size + 14, size + 14))


class GhostIconButton(IconButton):
    """Icon-Button ohne Fläche: die Rückmeldung kommt aus der Icon-Farbe.

    Für Leisten, in denen ein aufleuchtender Kasten um das Symbol stört
    (Browser-Werkzeugleiste, Tab-Leiste). Beim Zeigen wird das Symbol hell,
    gedrückt oder aktiv trägt es die Akzentfarbe. Der transparente
    Hintergrund kommt aus dem QSS des jeweiligen objectName.
    """

    def _refresh_icon(self):
        c = getattr(self, "_colors", None)
        if not c or not self._icon_name:
            return
        if self.property("active") == "true" or self.isChecked() or self.isDown():
            farbe = c["accent"]
        elif self.underMouse():
            farbe = c["text"]
        else:
            farbe = c["text_muted"]
        self.setIcon(icons.icon(self._icon_name, farbe, self._icon_size))

    def enterEvent(self, event):
        super().enterEvent(event)
        self._refresh_icon()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._refresh_icon()

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        self._refresh_icon()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._refresh_icon()


class DangerIconButton(IconButton):
    """Nur das Symbol, und unter dem Zeiger wird es rot.

    Der übliche Icon-Knopf meldet sich über seine Fläche zurück — ein etwas
    hellerer Kasten. Das trägt nicht, sobald er auf einer Zeile sitzt, die
    selbst schon eine Fläche hat: zwei ähnlich helle Rechtecke übereinander,
    und das obere verschwindet. Statt den Kasten kräftiger zu machen, fällt er
    hier ganz weg (siehe `gefahr` im QSS) und die Farbe trägt alles — sie sagt
    ohnehin mehr, denn sie sagt auch gleich, was der Knopf tut.
    """

    def __init__(self, icon_name, tooltip=None, parent=None, size=16, on_click=None):
        super().__init__(icon_name, tooltip, parent, size, on_click)
        self.setProperty("gefahr", "true")

    def _refresh_icon(self):
        c = getattr(self, "_colors", None)
        if not c or not self._icon_name:
            return
        if self.isDown():
            farbe = c["danger_hover"]
        elif self.underMouse():
            farbe = c["danger"]
        else:
            farbe = c["text_muted"]
        self.setIcon(icons.icon(self._icon_name, farbe, self._icon_size))

    def enterEvent(self, event):
        super().enterEvent(event)
        self._refresh_icon()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._refresh_icon()

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        self._refresh_icon()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._refresh_icon()


class Switch(QAbstractButton):
    """Ein/Aus-Schalter im Stil von Chromes Erweiterungs-Panel.

    Selbst gezeichnet statt QCheckBox, weil QSS keine Schieberegler kann.
    """

    def __init__(self, checked=False, parent=None, tooltip=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setFixedSize(QSize(34, 18))
        self._colors = None
        if tooltip:
            self.setToolTip(tooltip)

    def sizeHint(self):
        return QSize(34, 18)

    def apply_palette(self, c):
        self._colors = c
        self.update()

    def paintEvent(self, _event):
        c = self._colors or DARK
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)

        rect = self.rect().adjusted(0, 0, -1, -1)
        on = self.isChecked()
        track = QColor(c["accent"] if on else c["border_strong"])
        if not self.isEnabled():
            track.setAlpha(110)
        painter.setBrush(track)
        radius = rect.height() / 2
        painter.drawRoundedRect(rect, radius, radius)

        size = rect.height() - 4
        x = rect.right() - size - 2 if on else rect.left() + 2
        painter.setBrush(QColor(c["accent_fg"] if on else c["text_muted"]))
        painter.drawEllipse(x, rect.top() + 2, size, size)


class PowerDial(QAbstractButton):
    """Der grosse runde Schalter — an, aus, und der Zustand auf einen Blick.

    Zwei Bauarten in einem Widget:

      * **Mit Text** (`setze_text`) — das Proxy-Fenster schreibt „Rotierend /
        12 Proxys" hinein, weil dort mehr als an/aus zu sagen ist.
      * **Mit Symbol** (`setze_symbol`) — ein Ein/Aus-Knopf, wie man ihn kennt.
        Wo nur zwei Zustände möglich sind, sagt ein Wort im Kreis nichts, was
        die Farbe nicht schon sagt.

    Ein Schalter, der so gross ist, ist die Hauptsache eines solchen Fensters —
    zwei verschiedene wären zwei verschiedene Hauptsachen.
    """

    DURCHMESSER = 132

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setFixedSize(QSize(self.DURCHMESSER, self.DURCHMESSER))
        self._c = DARK
        self._titel = "Aus"
        self._unter = "Direktverbindung"
        self._symbol = None
        # Farbe des Rings, wenn er an ist. „accent" ist der Normalfall; ein
        # Zwischenzustand („verbinde …") darf sich davon abheben.
        self._ton = "accent"

    def setze_text(self, titel, unter, ton="accent"):
        self._symbol = None
        self._titel, self._unter, self._ton = titel, unter, ton
        self.update()

    def setze_symbol(self, name, ton="accent"):
        """Statt Text ein Symbol in den Kreis — für einen reinen Ein/Aus-Knopf."""
        self._symbol, self._ton = name, ton
        self.update()

    def apply_palette(self, colors):
        self._c = colors
        self.update()

    def paintEvent(self, _event):
        c = self._c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rand = 6
        kreis = QRectF(rand, rand, self.width() - 2 * rand, self.height() - 2 * rand)

        an = self.isChecked()
        farbe = QColor(c.get(self._ton, c["accent"]) if an else c["text_dim"])

        # Schwacher Hof, damit der aktive Zustand auch aus dem Augenwinkel wirkt.
        if an:
            hof = QColor(farbe)
            hof.setAlpha(38)
            p.setPen(Qt.NoPen)
            p.setBrush(hof)
            p.drawEllipse(kreis.adjusted(-rand, -rand, rand, rand))

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(farbe, 2.5))
        p.drawEllipse(kreis)

        if self._symbol is not None:
            # Das Symbol trägt die Farbe des Rings: an ihr liest man den
            # Zustand, und zwei Farben im selben Kreis wären eine zu viel.
            kante = int(kreis.width() * 0.34)
            bild = icons.pixmap(self._symbol, farbe.name(), kante, 2.2)
            p.drawPixmap(int(kreis.center().x() - kante / 2),
                         int(kreis.center().y() - kante / 2), bild)
            return

        schrift = self.font()
        schrift.setPointSizeF(16.0)
        schrift.setBold(True)
        p.setFont(schrift)
        p.setPen(QColor(c["text"] if an else c["text_muted"]))
        oben = QRectF(kreis.x(), kreis.y() + kreis.height() * 0.26, kreis.width(), 26)
        p.drawText(oben, Qt.AlignCenter, self._titel)

        schrift.setPointSizeF(8.5)
        schrift.setBold(False)
        p.setFont(schrift)
        p.setPen(QColor(farbe if an else c["text_dim"]))
        unten = QRectF(kreis.x() + 6, kreis.y() + kreis.height() * 0.52,
                       kreis.width() - 12, 22)
        # Gekürzt statt an beiden Rändern abgeschnitten: zentrierter Text, der
        # nicht passt, verliert sonst Anfang *und* Ende — aus „Niederlande ·
        # Amsterdam" wurde „ederlande · Amsterda".
        p.drawText(unten, Qt.AlignCenter,
                   p.fontMetrics().elidedText(self._unter, Qt.ElideRight,
                                              int(unten.width())))


class Chip(Button):
    """Filter-Chip mit Zähler, z. B. „Bilder · 24“."""

    def __init__(self, text, parent=None, on_click=None):
        super().__init__(text, None, "chip", parent, on_click=on_click)
        self.setCheckable(True)
        self._base_text = text

    def set_count(self, count):
        self.setText(f"{self._base_text}  {count}")


# ----------------------------------------------------------------------
# Container
# ----------------------------------------------------------------------

class Card(QFrame):
    """Panel mit optionaler Kopfzeile (Titel links, Aktionen rechts)."""

    def __init__(self, title=None, parent=None, padding=SP_4, spacing=SP_3):
        super().__init__(parent)
        self.setObjectName("card")
        self._outer = vbox(self, margins=(padding, padding, padding, padding), spacing=spacing)

        self.header = None
        self.header_actions = None
        if title is not None:
            self.header = QWidget()
            hl = hbox(self.header, spacing=SP_2)
            self.title_label = Label(title, role="cardTitle")
            hl.addWidget(self.title_label)
            hl.addStretch(1)
            self.header_actions = QWidget()
            self.actions_layout = hbox(self.header_actions, spacing=SP_1)
            hl.addWidget(self.header_actions)
            self._outer.addWidget(self.header)

        self.body = QWidget()
        self.body_layout = vbox(self.body, spacing=spacing)
        self._outer.addWidget(self.body, 1)

    def add(self, widget, stretch=0):
        self.body_layout.addWidget(widget, stretch)
        return widget

    def add_layout(self, layout):
        self.body_layout.addLayout(layout)
        return layout

    def add_action(self, widget):
        if self.actions_layout is None:
            raise RuntimeError("Card ohne Titel hat keine Kopfzeile")
        self.actions_layout.addWidget(widget)
        return widget


class Abschnitt(QWidget):
    """Ein Abschnitt ohne Kasten — Überschrift, feine Linie, Inhalt.

    Dieselbe Schnittstelle wie `Card` (`add`, `add_layout`, `add_action`), nur
    ohne Fläche und Rand. Auf einer Seite, die ohnehin aus nichts als
    Abschnitten besteht, trennt ein Kasten nichts: er legt eine hellere Fläche
    über den Seitenhintergrund und zieht eine Kante, hinter der dasselbe steht
    wie davor. Die Überschrift und der Abstand zur nächsten reichen.

    `Card` bleibt, wo ein Kasten wirklich etwas heraushebt — eine einzelne
    Karte zwischen Fliesstext etwa. Zehn davon untereinander sind keine
    Hervorhebung mehr, sondern ein Muster.
    """

    def __init__(self, titel=None, parent=None, spacing=SP_3):
        super().__init__(parent)
        self.setObjectName("abschnitt")
        self._outer = vbox(self, spacing=spacing)

        self.header = None
        self.actions_layout = None
        if titel is not None:
            self.header = QWidget()
            kopf = vbox(self.header, spacing=SP_2)
            reihe = hbox(spacing=SP_2)
            self.title_label = Label(titel, role="cardTitle")
            reihe.addWidget(self.title_label)
            reihe.addStretch(1)
            self.header_actions = QWidget()
            self.actions_layout = hbox(self.header_actions, spacing=SP_1)
            reihe.addWidget(self.header_actions)
            kopf.addLayout(reihe)
            kopf.addWidget(divider())
            self._outer.addWidget(self.header)

        self.body = QWidget()
        self.body_layout = vbox(self.body, spacing=spacing)
        self._outer.addWidget(self.body, 1)

    def add(self, widget, stretch=0):
        self.body_layout.addWidget(widget, stretch)
        return widget

    def add_layout(self, layout):
        self.body_layout.addLayout(layout)
        return layout

    def add_action(self, widget):
        if self.actions_layout is None:
            raise RuntimeError("Abschnitt ohne Titel hat keine Kopfzeile")
        self.actions_layout.addWidget(widget)
        return widget


class Badge(QLabel):
    TONES = {
        "neutral": "badgeNeutral",
        "accent": "badgeAccent",
        "success": "badgeSuccess",
        "warning": "badgeWarning",
    }

    def __init__(self, text="", tone="neutral", parent=None):
        super().__init__(text, parent)
        self.set_tone(tone)
        self.setAlignment(Qt.AlignCenter)

    def set_tone(self, tone):
        self.setObjectName(self.TONES.get(tone, "badgeNeutral"))
        self.style().unpolish(self)
        self.style().polish(self)


class EmptyState(QWidget):
    """Ruhiger Platzhalter statt einer leeren Fläche."""

    def __init__(self, icon_name, title, body="", parent=None):
        super().__init__(parent)
        self._icon_name = icon_name
        lay = vbox(self, spacing=SP_3)
        lay.addStretch(1)

        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.icon_label)

        self.title_label = Label(title, role="emptyTitle")
        self.title_label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title_label)

        self.body_label = Label(body, role="emptyBody", wrap=True)
        self.body_label.setAlignment(Qt.AlignCenter)
        # Reihenfolge zählt: `setVisible` vor dem Einhängen würde aus dem
        # elternlosen Label kurz ein eigenes Fenster machen.
        lay.addWidget(self.body_label)
        self.body_label.setVisible(bool(body))

        lay.addStretch(1)

    def set_text(self, title, body=""):
        self.title_label.setText(title)
        self.body_label.setText(body)
        self.body_label.setVisible(bool(body))

    def apply_palette(self, c):
        self.icon_label.setPixmap(icons.pixmap(self._icon_name, c["text_dim"], 34, 1.5))


class MetaRow(QWidget):
    """Zeile „Schlüssel · Wert“ mit einem Knopf rechts.

    Voreingestellt kopiert der Knopf den Wert. Das war einmal Sache des
    Aufrufers — über `copy_requested` —, und genau das ging schief:
    angeschlossen hatte es nur die Leads-Seite, auf der Helfer-Karte und in
    der Diagnose sass derselbe Knopf mit demselben Tooltip da und tat nichts.
    Etwas in die Zwischenablage zu legen braucht keine Kenntnis der Seite, auf
    der die Zeile steht; hier erledigt, kann man es nicht vergessen.

    `aktion` setzt an seine Stelle etwas Passenderes: `(symbol, tipp,
    rückruf)`. Wo der Wert kein Text ist, den man weitergibt, sondern ein
    Hinweis auf etwas — „2026.07.04 · eigener Ordner" —, hilft ein Knopf, der
    diesen Ordner öffnet, mehr als einer, der die Zeile in die Zwischenablage
    legt.

    `copy_requested` bleibt für alles, was über das Kopieren hinausgeht — die
    Leads-Seite meldet zusätzlich einen Toast.
    """

    copy_requested = Signal(str)

    LEER = "—"

    def __init__(self, icon_name, key, parent=None, link=False, aktion=None):
        super().__init__(parent)
        self._icon_name = icon_name
        self._link = link
        self._colors = None
        lay = hbox(self, spacing=SP_2)

        self.icon_label = QLabel()
        self.icon_label.setFixedWidth(18)
        lay.addWidget(self.icon_label, 0, Qt.AlignTop)

        text_col = vbox(spacing=1)
        self.key_label = Label(key.upper(), role="metaKey")
        self.value_label = Label(self.LEER, role="linkValue" if link else "metaValue",
                                 wrap=True)
        self.value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        text_col.addWidget(self.key_label)
        text_col.addWidget(self.value_label)
        lay.addLayout(text_col, 1)

        symbol, tipp, self._rueckruf = aktion or ("copy", "In Zwischenablage kopieren",
                                                  None)
        self._symbol = symbol
        self.knopf = IconButton(symbol, tipp, size=14)
        # Über einen eigenen Schlitten statt direkt: `clicked` reicht den
        # Gedrückt-Zustand mit, und der landete sonst im ersten Parameter des
        # Rückrufs — bei `lambda s=schluessel: …` genau dort, wo der Schlüssel
        # stehen sollte.
        self.knopf.clicked.connect(self._ausloesen)
        lay.addWidget(self.knopf, 0, Qt.AlignTop)

        # Kurze Rückmeldung am Knopf selbst: ein Häkchen für zwei Sekunden.
        # Ein Toast stünde nicht überall zur Verfügung — die Helfer-Karte
        # kennt kein `ctx` —, und ohne jede Antwort weiss niemand, ob der
        # Klick angekommen ist. Ein Ordner, der aufgeht, meldet sich selbst;
        # dort bleibt das Symbol, wie es ist.
        self._zurueck = QTimer(self)
        self._zurueck.setSingleShot(True)
        self._zurueck.setInterval(2000)
        self._zurueck.timeout.connect(self._symbol_zuruecksetzen)

    def _ausloesen(self):
        if self._rueckruf is not None:
            self._rueckruf()
        else:
            self._kopieren()

    def _kopieren(self):
        text = self.value_label.fullText()
        if not text or text == self.LEER:
            return
        QGuiApplication.clipboard().setText(text)
        if self._colors:
            self.knopf.setIcon(icons.icon("check", self._colors["success"], 14))
            self._zurueck.start()
        self.copy_requested.emit(text)

    def _symbol_zuruecksetzen(self):
        self.knopf.set_icon_name(self._symbol)

    def set_value(self, value):
        text = value if value and value != "-" else self.LEER
        self.value_label.setText(text)
        # Nur beim Kopieren hängt der Knopf am Wert. Eine eigene Aktion weiss
        # selbst am besten, wann sie sich lohnt — siehe `knopf_aktiv`.
        if self._rueckruf is None:
            self.knopf.setEnabled(text != self.LEER)

    def knopf_aktiv(self, an, tipp=None):
        """Den Knopf ein- oder ausschalten — für Zeilen mit eigener Aktion."""
        self.knopf.setEnabled(bool(an))
        if tipp is not None:
            self.knopf.setToolTip(tipp)

    def apply_palette(self, c):
        self._colors = c
        self.icon_label.setPixmap(icons.pixmap(self._icon_name, c["text_dim"], 15))
        self.knopf.apply_palette(c)


# ----------------------------------------------------------------------
# Log-Konsole
# ----------------------------------------------------------------------

class LogConsole(QPlainTextEdit):
    """Monospace-Konsole mit farbcodierten Level-Zeilen."""

    MAX_BLOCKS = 4000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("logConsole")
        self.setReadOnly(True)
        self.setMaximumBlockCount(self.MAX_BLOCKS)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setFrameShape(QFrame.NoFrame)
        self._colors = None

    def apply_palette(self, c):
        self._colors = c

    def _level_color(self, level):
        c = self._colors
        if not c:
            return QColor("#8b99ad")
        return QColor({
            "success": c["success"],
            "warning": c["warning"],
            "error": c["danger"],
            "accent": c["accent"],
        }.get(level, c["text_muted"]))

    def append_line(self, timestamp, message, level="info"):
        cursor = self.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)

        fmt = cursor.charFormat()
        fmt.setForeground(QColor(self._colors["text_dim"]) if self._colors else QColor("#5d6b80"))
        cursor.setCharFormat(fmt)
        cursor.insertText(f"{timestamp}  ")

        fmt = cursor.charFormat()
        fmt.setForeground(self._level_color(level))
        cursor.setCharFormat(fmt)
        cursor.insertText(message + "\n")

        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())


# ----------------------------------------------------------------------
# Toast
# ----------------------------------------------------------------------

class Toast(QFrame):
    """Kurze Rückmeldung unten mittig — ersetzt die alten Modal-Dialoge."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("cardFlat")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()

        lay = hbox(self, margins=(SP_3, SP_2, SP_3, SP_2), spacing=SP_2)
        self.icon_label = QLabel()
        self.icon_label.setFixedWidth(17)
        lay.addWidget(self.icon_label)
        self.text_label = Label("")
        lay.addWidget(self.text_label)

        self._effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._effect)
        self._anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        # Einmalig verbinden statt bei jedem Ausblenden neu — sonst muss man
        # disconnecten, und das warnt beim ersten Mal.
        self._anim.finished.connect(self._on_anim_finished)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)

        self._colors = None
        font = self.text_label.font()
        font.setWeight(QFont.Medium)
        self.text_label.setFont(font)

    def apply_palette(self, c):
        self._colors = c

    def show_message(self, text, level="info", msecs=2600):
        tone = {"success": "check", "error": "alert", "warning": "alert"}.get(level, "info")
        color = None
        if self._colors:
            color = {
                "success": self._colors["success"],
                "error": self._colors["danger"],
                "warning": self._colors["warning"],
            }.get(level, self._colors["accent"])
        self.icon_label.setPixmap(icons.pixmap(tone, color or "#4c8dff", 16))
        self.text_label.setText(text)

        self.adjustSize()
        self._reposition()
        self.show()
        self.raise_()

        self._anim.stop()
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(1.0)
        self._anim.start()
        self._timer.start(msecs)

    def _fade_out(self):
        self._anim.stop()
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _on_anim_finished(self):
        if self._effect.opacity() <= 0.01:
            self.hide()

    def _reposition(self):
        if not self.parent():
            return
        pw = self.parent().width()
        ph = self.parent().height()
        self.move((pw - self.width()) // 2, ph - self.height() - 28)


# ----------------------------------------------------------------------
# Rückfragen
# ----------------------------------------------------------------------

def aktuelle_palette(widget=None):
    """Die Farben des Fensters, in dem `widget` steckt — sonst die der App.

    Die Rückfragen unten sind freie Funktionen und bekommen kein `ctx` mit;
    sie stehen an drei Dutzend Aufrufstellen, und jede um einen Parameter zu
    erweitern wäre viel Lärm für eine Farbtabelle. Gesucht wird deshalb am
    Ort: erst die eigene Kette nach oben, dann die offenen Fenster. Wer nichts
    findet, nimmt Dunkel — die Voreinstellung der App.
    """
    kandidaten = []
    while widget is not None:
        kandidaten.append(widget)
        widget = widget.parentWidget()
    app = QApplication.instance()
    if app is not None:
        kandidaten += list(app.topLevelWidgets())
    for kandidat in kandidaten:
        farben = getattr(kandidat, "colors", None) or getattr(kandidat, "_colors", None)
        if isinstance(farben, dict) and "bg" in farben:
            return farben
    return DARK


class NachfrageDialog(RahmenlosMixin, QDialog):
    """Rückfrage im Stil der App — ohne Systemrahmen.

    Ersetzt `QMessageBox`. Die brachte den Systemrahmen zurück, den das
    Programm sonst überall weglässt: fremde Titelleiste, fremdes Symbol,
    fremde Knöpfe — mitten in einer Oberfläche, die sich alles selbst malt.

    Die Knöpfe stehen wie im `DownloadDialog` unten rechts, das Zusagende
    zuletzt. Zurück kommt der Index des gedrückten Knopfes; wer mit Escape
    oder dem Kreuz schliesst, bekommt `-1` — das ist keine der angebotenen
    Antworten und darf nicht als eine gelesen werden.
    """

    # Ton -> (Symbol, Farbschlüssel). Der Ton färbt Symbol und Kreis; die
    # Eigenschaft `ton` am Träger holt sich die passende Fläche aus dem QSS.
    TOENE = {
        "frage": ("help", "accent"),
        "info": ("info", "accent"),
        "warnung": ("alert", "warning"),
        "gefahr": ("alert", "danger"),
        "erfolg": ("check", "success"),
    }

    def __init__(self, parent, titel, text, detail="", ton="frage",
                 knoepfe=(("OK", "primary"),), standard=-1, merk_text=None):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setObjectName("nachfrageDialog")
        self.setWindowTitle(titel)
        self.setModal(True)
        self.gewaehlt = -1
        self.haken = None

        farben = aktuelle_palette(parent)
        symbol_name, farbschluessel = self.TOENE.get(ton, self.TOENE["frage"])

        wurzel = vbox(self, margins=(SP_3, SP_3, SP_3, SP_3), spacing=SP_3)
        wurzel.addWidget(self._kopf(titel))

        # Symbol und Text nebeneinander, das Symbol oben angeheftet: bei
        # mehrzeiligem Text rutschte es sonst in die Mitte des Absatzes.
        mitte = hbox(spacing=SP_3)
        self.lbl_symbol = QLabel()
        self.lbl_symbol.setObjectName("nachfrageSymbol")
        self.lbl_symbol.setProperty("ton", {"warnung": "warnung", "gefahr": "gefahr",
                                            "erfolg": "erfolg"}.get(ton, "normal"))
        self.lbl_symbol.setAlignment(Qt.AlignCenter)
        self.lbl_symbol.setPixmap(icons.pixmap(symbol_name, farben[farbschluessel], 19))
        mitte.addWidget(self.lbl_symbol, 0, Qt.AlignTop)

        spalte = vbox(spacing=SP_2)
        spalte.addWidget(Label(text, role="nachfrageText", wrap=True))
        if detail:
            spalte.addWidget(Label(detail, role="nachfrageDetail", wrap=True))
        mitte.addLayout(spalte, 1)
        wurzel.addLayout(mitte)

        if merk_text:
            self.haken = QCheckBox(merk_text)
            wurzel.addWidget(self.haken)

        wurzel.addStretch(1)
        wurzel.addWidget(divider())

        fuss = hbox(spacing=SP_2)
        fuss.addStretch(1)
        self._knoepfe = []
        for i, (beschriftung, variante) in enumerate(knoepfe):
            knopf = Button(beschriftung, variant=variante,
                           on_click=lambda _=False, n=i: self._waehlen(n))
            knopf.setAutoDefault(False)
            self._knoepfe.append(knopf)
            fuss.addWidget(knopf)
        wurzel.addLayout(fuss)

        if self._knoepfe:
            # Ohne ausdrückliche Wahl ist der zusagende Knopf der Vorschlag —
            # er steht rechts aussen und ist der, den man ohnehin sucht.
            vorschlag = self._knoepfe[standard if 0 <= standard < len(self._knoepfe) else -1]
            vorschlag.setDefault(True)
            vorschlag.setFocus()

        self.setMinimumWidth(430)
        self.setMaximumWidth(560)
        self.adjustSize()
        self.rahmen_einrichten()
        ecken_abrunden(self)
        self.apply_palette(farben)
        self._mittig_setzen(parent)

    def _kopf(self, titel):
        kopf = Griffleiste("nachfrageHeader", vollbild=False, parent=self)
        reihe = hbox(kopf, spacing=SP_2)
        reihe.addWidget(Label(titel, role="nachfrageTitel"))
        reihe.addStretch(1)
        reihe.addWidget(IconButton("x", "Schliessen", on_click=self.reject))
        return kopf

    def _mittig_setzen(self, parent):
        """Über die Mitte des aufrufenden Fensters legen.

        Ohne Systemrahmen setzt Qt ein Fenster dorthin, wo es gerade passt —
        bei mehreren Bildschirmen war das schon die falsche Ecke des falschen
        Monitors. Der Bezugspunkt ist das Fenster, aus dem die Frage kommt.
        """
        bezug = parent.window() if parent is not None else None
        flaeche = bezug.geometry() if bezug is not None else None
        if flaeche is None:
            bildschirm = QApplication.primaryScreen()
            flaeche = bildschirm.availableGeometry() if bildschirm else None
        if flaeche is None:
            return
        self.move(flaeche.center().x() - self.width() // 2,
                  flaeche.center().y() - self.height() // 2)

    def _waehlen(self, nummer):
        self.gewaehlt = nummer
        self.accept()

    def merken(self):
        return bool(self.haken is not None and self.haken.isChecked())

    def apply_palette(self, c):
        if not c:
            return
        self.rahmen_flaeche_faerben(c["bg"])
        # Ausdrücklich über die Kinder statt über `apply_palette_recursive`:
        # das nähme sich selbst mit, und weil `self` diese Methode hier ist,
        # riefe es sich endlos wieder auf.
        for kind in self.findChildren(QWidget):
            fn = getattr(kind, "apply_palette", None)
            if callable(fn):
                fn(c)

    def done(self, ergebnis):
        # Nicht `closeEvent`: `accept()` und `reject()` verstecken das Fenster
        # nur, geschlossen wird es nie — der App-weite Ereignisfilter aus
        # `rahmen_einrichten` bliebe dann für immer hängen und liefe fortan
        # bei jeder Mausbewegung irgendwo im Programm mit.
        self.rahmen_abbauen()
        super().done(ergebnis)


def hinweis(parent, titel, text, detail="", schliessen="Verstanden", aktion=None,
            ton="info"):
    """Auskunft mit einem Knopf — und auf Wunsch einem zweiten, der etwas tut.

    Getrennt von `frage_ja_nein`: dort ist die Frage der Zweck, hier die
    Antwort. Ein „Abbrechen" neben einer Auskunft wäre sinnlos, ein leer
    beschrifteter Knopf schlimmer.

    `aktion` ist `(beschriftung, rückruf)`. Gedacht für den Fall, dass die
    Auskunft eine naheliegende nächste Handlung nahelegt — wer erfährt, dass
    ein Sperrmuster im Weg steht, will meistens gleich dorthin.
    """
    knoepfe = [(schliessen, None)]
    if aktion:
        knoepfe.append((aktion[0], "primary"))
    dialog = NachfrageDialog(parent, titel, text, detail, ton=ton,
                             knoepfe=tuple(knoepfe), standard=0)
    dialog.exec()
    gewaehlt = dialog.gewaehlt
    # Der Dialog hängt als Kind am Aufrufer und bliebe sonst bis zu dessen
    # Ende liegen — bei einer Frage, die dutzendfach kommt, summiert sich das.
    dialog.deleteLater()
    if aktion and gewaehlt == 1:
        aktion[1]()


def frage_ja_nein(parent, titel, text, detail="", ja_text="Ja", nein_text="Abbrechen",
                  standard_ja=True, ton="frage"):
    """Rückfrage mit zwei Möglichkeiten. Gibt True zurück, wenn „ja" gewählt wurde.

    Die Beschriftungen sind Pflicht statt „OK/Cancel": auf einem Knopf soll
    stehen, was passiert, wenn man ihn drückt.
    """
    dialog = NachfrageDialog(parent, titel, text, detail, ton=ton,
                             knoepfe=((nein_text, None), (ja_text, "primary")),
                             standard=1 if standard_ja else 0)
    dialog.exec()
    ja = dialog.gewaehlt == 1
    dialog.deleteLater()
    return ja


def frage_mit_merken(parent, titel, text, detail="", ja_text="Ja",
                     nein_text="Abbrechen", merk_text="Nicht mehr nachfragen",
                     ton="frage"):
    """Rückfrage mit „nicht mehr nachfragen". Gibt (ja, nicht_mehr_fragen) zurück.

    Das Häkchen zählt nur zusammen mit „ja": wer abbricht, hat sich zu der
    Frage noch gar nicht entschieden — die künftig zu unterdrücken wäre eine
    Falle.
    """
    dialog = NachfrageDialog(parent, titel, text, detail, ton=ton,
                             knoepfe=((nein_text, None), (ja_text, "primary")),
                             standard=1, merk_text=merk_text)
    dialog.exec()
    ja = dialog.gewaehlt == 1
    merken = ja and dialog.merken()
    dialog.deleteLater()
    return ja, merken


# ----------------------------------------------------------------------
# Theme-Verteilung
# ----------------------------------------------------------------------

def apply_palette_recursive(widget, colors):
    """Reicht die Palette an alle Kinder weiter, die `apply_palette` haben."""
    fn = getattr(widget, "apply_palette", None)
    if callable(fn):
        fn(colors)
    for child in widget.findChildren(QWidget):
        fn = getattr(child, "apply_palette", None)
        if callable(fn):
            fn(colors)
