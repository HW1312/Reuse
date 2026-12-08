"""Seite „Information" — Links, unterstützte Seiten, Aktualisierungen.

Drei Reiter, weil die drei Dinge nichts miteinander zu tun haben: wo das
Projekt lebt, worauf der Scraper erfahrungsgemäss läuft, und welche Fassung
gerade installiert ist.

Die Liste der Seiten kommt aus `core/supported_sites.py` — dort steht auch,
warum sie eine gepflegte Auskunft ist und keine Weiche im Code.
"""

import threading

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCursor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QFrame, QGridLayout, QLabel, QLineEdit,
                               QScrollArea, QTabWidget, QWidget)

from core.supported_sites import alphabetisch, kennzahlen, suchen
from core.version import APP_NAME, APP_VERSION, RELEASES_URL, neueste_version

from . import icons
from .theme import SP_1, SP_2, SP_3, SP_4, SP_5
from .widgets import (Badge, Button, Card, EmptyState, IconButton, Label,
                      Switch, apply_palette_recursive, hbox, vbox)

# Die Profile — der Reiter „Socials" zeigt genau das.
#
# `benutzer` ist, was der Kopier-Knopf in die Zwischenablage legt. `url` darf
# leer bleiben: Discord hat für einen Namen keine Profilseite, die sich
# verlinken liesse — ein Link auf discord.com führte irgendwohin, nur nicht zu
# mir. Ohne Adresse kopiert das Markenzeichen selbst den Namen; das ist ohnehin
# das, was man mit einem Discord-Namen tut.
SOCIALS = (
    {"symbol": "github", "name": "GitHub", "benutzer": "HW1312",
     "url": "https://github.com/HW1312",
     "zweck": "Source code, bug reports and new versions."},
    {"symbol": "discord", "name": "Discord", "benutzer": "sweaty5406",
     "url": "",
     "zweck": "Questions, ideas and help from others."},
)

# So viele Marken stehen nebeneinander. Zwei, damit sie gross sein dürfen: ein
# Markenzeichen, das man erst suchen muss, ist keines.
SOCIALS_JE_REIHE = 2

NSFW_HINWEIS = ("Sites with adult content are hidden. "
                "The switch isn't remembered — next time you open this, "
                "they are hidden again.")


class MarkenSymbol(QLabel):
    """Das Markenzeichen als Ganzes anklickbar — kein Knopf drumherum.

    Ein `QPushButton` brächte Fläche, Rand und Ecken mit; genau die sollen hier
    nicht sein. Bleibt ein Bild, das sich um den Zeiger und den Klick selbst
    kümmert. Beim Zeigen wechselt die Farbe auf den Akzent — die einzige
    Rückmeldung, die es braucht, und die einzige, die nichts hinzufügt.
    """

    GROESSE = 88

    def __init__(self, symbol, tipp, on_click, parent=None):
        super().__init__(parent)
        self._symbol = symbol
        self._on_click = on_click
        self._colors = None
        self._drueber = False
        self.setFixedSize(self.GROESSE, self.GROESSE)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip(tipp)

    def apply_palette(self, c):
        self._colors = c
        self._zeichnen()

    def _zeichnen(self):
        if not self._colors:
            return
        farbe = self._colors["accent"] if self._drueber else self._colors["text"]
        self.setPixmap(icons.pixmap(self._symbol, farbe, self.GROESSE))

    def enterEvent(self, event):
        self._drueber = True
        self._zeichnen()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._drueber = False
        self._zeichnen()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        # Erst beim Loslassen, und nur wenn der Zeiger noch drüber ist: wer
        # danebenzieht, hat es sich anders überlegt.
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self._on_click()
        super().mouseReleaseEvent(event)


class SocialKachel(QWidget):
    """Eine Marke: Zeichen, Name, Zweck, Benutzername mit Kopier-Knopf.

    Ohne Karte darum. Zwei Rahmen auf einer sonst leeren Seite trennen nichts,
    sie stehen nur im Weg — die Kachel sitzt direkt auf dem Seitenhintergrund,
    und was sie zusammenhält, ist ihr Abstand zur Nachbarin.
    """

    kopiert = Signal(str)

    def __init__(self, eintrag, parent=None):
        super().__init__(parent)
        self._benutzer = eintrag["benutzer"]
        self._colors = None

        spalte = vbox(self, margins=(0, SP_4, 0, SP_4), spacing=SP_3)
        spalte.setAlignment(Qt.AlignHCenter)

        # Mit Adresse öffnet das Zeichen sie, ohne kopiert es den Namen. Ein
        # Zeichen, das nichts tut, wäre die dritte Möglichkeit — und die
        # schlechteste: es sieht anklickbar aus, weil es anklickbar aussieht.
        if eintrag["url"]:
            tipp = f"Open {eintrag['url']}"
            tat = lambda: QDesktopServices.openUrl(QUrl(eintrag["url"]))
        else:
            tipp = (f"Copy {eintrag['benutzer']} — {eintrag['name']} has no "
                    "profile page for a name")
            tat = self._kopieren
        self.symbol = MarkenSymbol(eintrag["symbol"], tipp, tat)
        spalte.addWidget(self.symbol, 0, Qt.AlignHCenter)

        titel = Label(eintrag["name"], role="pageTitle")
        titel.setAlignment(Qt.AlignCenter)
        spalte.addWidget(titel, 0, Qt.AlignHCenter)

        # Der Satz darf nicht die ganze Spalte fassen: zwei Marken auf einer
        # breiten Seite bekommen je gut fünfhundert Punkte, und eine Zeile über
        # diese Breite läuft dem Zeichen darüber davon. Umbrochen bleibt der
        # Block unter dem Symbol, wo er hingehört.
        zweck = Label(eintrag["zweck"], role="hint", wrap=True)
        zweck.setAlignment(Qt.AlignCenter)
        zweck.setMaximumWidth(300)
        spalte.addWidget(zweck, 0, Qt.AlignHCenter)

        # Name und Kopier-Knopf als ein Block in der Mitte: die beiden Strecker
        # aussen halten ihn dort, egal wie breit der Name ist.
        zeile = hbox(spacing=SP_1)
        zeile.addStretch(1)
        self.lbl_benutzer = Label(self._benutzer, role="metaValue")
        self.lbl_benutzer.setTextInteractionFlags(Qt.TextSelectableByMouse)
        zeile.addWidget(self.lbl_benutzer)
        self.btn_kopieren = IconButton("copy", f"Copy {eintrag['name']} name",
                                       size=14, on_click=self._kopieren)
        zeile.addWidget(self.btn_kopieren)
        zeile.addStretch(1)
        spalte.addLayout(zeile)

        self._zurueck = QTimer(self)
        self._zurueck.setSingleShot(True)
        self._zurueck.setInterval(2000)
        self._zurueck.timeout.connect(lambda: self.btn_kopieren.set_icon_name("copy"))

    def _kopieren(self):
        QGuiApplication.clipboard().setText(self._benutzer)
        if self._colors:
            self.btn_kopieren.setIcon(icons.icon("check", self._colors["success"], 14))
            self._zurueck.start()
        self.kopiert.emit(self._benutzer)

    def apply_palette(self, c):
        self._colors = c


class SeitenZeile(QFrame):
    """Eine unterstützte Seite: Name, Domain, was herauskommt, Hinweis."""

    oeffnen_gewuenscht = Signal(str)     # Adresse — für den eingebauten Browser

    def __init__(self, seite, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.seite = seite

        root = hbox(self, margins=(SP_3, SP_2 + 2, SP_3, SP_2 + 2), spacing=SP_3)

        texte = vbox(spacing=2)
        kopf = hbox(spacing=SP_2)
        kopf.addWidget(Label(seite.name, role="extName"))
        if seite.nsfw:
            kopf.addWidget(Badge("NSFW", "warning"))
        kopf.addStretch(1)
        texte.addLayout(kopf)
        texte.addWidget(Label(seite.domain, role="extMeta"))
        if seite.hinweis:
            texte.addWidget(Label(seite.hinweis, role="hint", wrap=True))
        root.addLayout(texte, 1)

        root.addWidget(Badge(seite.medien, "neutral"), 0, Qt.AlignVCenter)
        self.btn_open = Button("", "external", variant="icon", icon_size=14,
                               tooltip=f"Open {seite.domain} in the built-in browser",
                               on_click=self._oeffnen)
        root.addWidget(self.btn_open, 0, Qt.AlignVCenter)

    def _oeffnen(self):
        self.oeffnen_gewuenscht.emit(f"https://{self.seite.domain}")


class InfoPage(QWidget):
    """Drei Reiter: Socials, unterstützte Seiten, Aktualisierungen."""

    # Ergebnis der Update-Prüfung aus dem Hintergrundfaden.
    update_ergebnis = Signal(object)

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._colors = None
        # Seiten mit nicht jugendfreiem Inhalt sind zunächst ausgeblendet; der
        # Schalter gilt für diese Sitzung und schreibt nichts zurück.
        self._nsfw_zeigen = False
        self._suchtext = ""

        # Kein eigener Titel: den zeigt schon die Kopfzeile des Fensters,
        # wie bei den anderen Seiten auch.
        root = vbox(self, margins=(SP_5, SP_4, SP_5, SP_4), spacing=SP_3)

        self.tabs = QTabWidget()
        # Der Name am Reiter macht die Beschriftung zu Text mit Unterstreichung,
        # der am Widget nimmt der Fläche darunter ihre eigene Farbe.
        self.tabs.setObjectName("textTabPane")
        self.tabs.tabBar().setObjectName("textTabs")
        self.tabs.addTab(self._tab_socials(), "Socials")
        self.tabs.addTab(self._tab_seiten(), "Supported sites")
        self.tabs.addTab(self._tab_updates(), "Updates")
        root.addWidget(self.tabs, 1)

        self._liste_aufbauen()

    # -- Socials -----------------------------------------------------------

    def _tab_socials(self):
        seite = QWidget()
        lay = vbox(seite, margins=(0, SP_5, 0, 0), spacing=SP_3)

        raster = QGridLayout()
        raster.setContentsMargins(0, 0, 0, 0)
        raster.setHorizontalSpacing(SP_5)
        raster.setVerticalSpacing(SP_5)
        for i, eintrag in enumerate(SOCIALS):
            kachel = SocialKachel(eintrag)
            kachel.kopiert.connect(
                lambda _t, n=eintrag["name"]: self.ctx.toast(f"{n} name copied", "success"))
            raster.addWidget(kachel, i // SOCIALS_JE_REIHE, i % SOCIALS_JE_REIHE)
        # Jede Spalte gleich breit, auch wenn die letzte Reihe halb leer ist:
        # sonst rutschte eine einzelne Kachel in die Mitte und stünde nicht
        # mehr unter der darüber.
        for spalte in range(SOCIALS_JE_REIHE):
            raster.setColumnStretch(spalte, 1)
        lay.addLayout(raster)

        lay.addStretch(1)
        return seite

    # -- Unterstützte Seiten ------------------------------------------------

    def _tab_seiten(self):
        seite = QWidget()
        lay = vbox(seite, margins=(0, SP_4, 0, 0), spacing=SP_3)

        werkzeuge = hbox(spacing=SP_2)
        self.txt_suche = QLineEdit()
        self.txt_suche.setPlaceholderText("Search sites — name or address …")
        self.txt_suche.setClearButtonEnabled(True)
        self.txt_suche.textChanged.connect(self._on_suche)
        werkzeuge.addWidget(self.txt_suche, 1)

        self.sw_nsfw = Switch(self._nsfw_zeigen,
                              tooltip="Show sites with adult content")
        self.sw_nsfw.toggled.connect(self._on_nsfw)
        werkzeuge.addWidget(self.sw_nsfw)
        werkzeuge.addWidget(Label("Show NSFW", role="hint"))

        self.badge_anzahl = Badge("0 sites", "neutral")
        werkzeuge.addWidget(self.badge_anzahl)
        lay.addLayout(werkzeuge)

        self.lbl_hinweis = Label("", role="hint", wrap=True)
        lay.addWidget(self.lbl_hinweis)

        lay.addWidget(Label(
            "The scraper has no special cases for individual sites — it reads "
            "image and video addresses from the HTML and from embedded JSON. "
            "So much outside this list works as well; "
            "listed here is what has been checked.", role="hint", wrap=True))

        rollbereich = QScrollArea()
        rollbereich.setWidgetResizable(True)
        rollbereich.setFrameShape(QFrame.NoFrame)
        rollbereich.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._liste_widget = QWidget()
        self._liste = vbox(self._liste_widget, margins=(0, 0, SP_2, 0), spacing=SP_2)
        rollbereich.setWidget(self._liste_widget)
        lay.addWidget(rollbereich, 1)
        return seite

    def _im_browser_oeffnen(self, url):
        """Unterstützte Seiten bleiben in der App — dafür ist der eingebaute
        Browser da. Nur der Projektlink führt bewusst nach draussen."""
        self.ctx.open_in_browser(url, new_tab=True)

    def _on_suche(self, text):
        self._suchtext = text
        self._liste_aufbauen()

    def _on_nsfw(self, an):
        self._nsfw_zeigen = bool(an)
        self._liste_aufbauen()

    def _liste_leeren(self):
        while self._liste.count():
            eintrag = self._liste.takeAt(0)
            widget = eintrag.widget()
            if widget is not None:
                # `takeAt` löst nur aus dem Layout — am Elternteil hinge das
                # Widget weiter und wäre bis zum `deleteLater` noch sichtbar.
                widget.setParent(None)
                widget.deleteLater()

    def _liste_aufbauen(self):
        self._liste_leeren()
        treffer = suchen(self._suchtext, self._nsfw_zeigen)

        zahlen = kennzahlen()
        self.badge_anzahl.setText(f"{len(treffer)} of {zahlen['gesamt']}")
        self.lbl_hinweis.setText("" if self._nsfw_zeigen else NSFW_HINWEIS)

        if not treffer:
            leer = EmptyState("search", "Nothing found",
                              "This site isn't on the list. It's still worth "
                              "a try — the scraper isn't tailored to individual "
                              "sites.")
            self._liste.addWidget(leer)
            self._liste.addStretch(1)
            return

        for buchstabe, seiten in alphabetisch(treffer):
            kopf = Label(buchstabe, role="sectionLabel")
            kopf.setContentsMargins(SP_1, SP_2, 0, 0)
            self._liste.addWidget(kopf)
            for seite in seiten:
                zeile = SeitenZeile(seite)
                zeile.oeffnen_gewuenscht.connect(self._im_browser_oeffnen)
                self._liste.addWidget(zeile)

        self._liste.addStretch(1)
        if self._colors:
            apply_palette_recursive(self._liste_widget, self._colors)

    # -- Aktualisierungen ---------------------------------------------------

    def _tab_updates(self):
        seite = QWidget()
        lay = vbox(seite, margins=(0, SP_4, 0, 0), spacing=SP_3)

        karte = Card("Version", padding=SP_4, spacing=SP_3)
        karte.add_action(Badge(f"v{APP_VERSION}", "accent"))
        karte.add(Label(f"{APP_NAME} {APP_VERSION}", role="cardTitle"))
        self.lbl_update = Label("Not checked for updates yet.",
                                role="hint", wrap=True)
        karte.add(self.lbl_update)

        knoepfe = hbox(spacing=SP_2)
        self.btn_update = Button("Check for updates", "refresh",
                                 variant="primary", on_click=self._update_suchen)
        knoepfe.addWidget(self.btn_update)
        # Erst sichtbar, wenn es eine neuere Fassung gibt.
        self.btn_release = Button("Open download page", "external",
                                  on_click=self._release_oeffnen)
        self.btn_release.hide()
        knoepfe.addWidget(self.btn_release)
        knoepfe.addStretch(1)
        karte.add_layout(knoepfe)
        lay.addWidget(karte)

        hinweis = Card(padding=SP_4, spacing=SP_2)
        hinweis.add(Label(
            "Checks the latest release on GitHub when you click — nothing is "
            "sent in the background. New versions are downloaded from the "
            "releases page.", role="hint", wrap=True))
        lay.addWidget(hinweis)

        self._release_url = RELEASES_URL
        self.update_ergebnis.connect(self._update_zeigen)
        lay.addStretch(1)
        return seite

    def _update_suchen(self):
        """GitHub fragen — in einem eigenen Faden, die Oberfläche bleibt frei."""
        self.btn_update.setEnabled(False)
        self.btn_release.hide()
        self.lbl_update.setText("Checking GitHub for a newer version …")

        def arbeit():
            try:
                ergebnis = neueste_version()
            except Exception as e:     # nie den Faden mit einer Ausnahme verlassen
                ergebnis = {"status": "fehler", "url": RELEASES_URL,
                            "text": f"Update check failed: {e}"}
            self.update_ergebnis.emit(ergebnis)

        threading.Thread(target=arbeit, name="update-check", daemon=True).start()

    def _update_zeigen(self, ergebnis):
        self.btn_update.setEnabled(True)
        self.lbl_update.setText(ergebnis.get("text", ""))
        self._release_url = ergebnis.get("url") or RELEASES_URL
        neu = ergebnis.get("status") == "neu"
        self.btn_release.setVisible(neu)
        ton = {"neu": "success", "aktuell": "success", "keins": "info"}.get(
            ergebnis.get("status"), "warning")
        self.ctx.toast(ergebnis.get("text", ""), ton)

    def _release_oeffnen(self):
        QDesktopServices.openUrl(QUrl(self._release_url))

    # ----------------------------------------------------------------------

    def apply_palette(self, colors):
        # Nur merken: die Kinder holt der rekursive Durchlauf des Hauptfensters
        # ohnehin ab. Ihn hier erneut zu starten liefe über diese Methode
        # wieder auf sich selbst. Gebraucht wird die Farbe für die Zeilen, die
        # erst beim Suchen entstehen — siehe `_liste_aufbauen`.
        self._colors = colors
