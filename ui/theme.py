"""Design-Tokens und Stylesheet-Generator.

Die gesamte Optik der App entsteht aus den Token-Dictionaries unten. Wer die
Farben ändern will, ändert genau eine Stelle — das Stylesheet wird daraus
generiert.
"""

import sys

FONT_UI = "Segoe UI" if sys.platform == "win32" else "Helvetica Neue"
FONT_MONO = "Cascadia Mono" if sys.platform == "win32" else "Menlo"

# Abstands-Raster (8px) — überall konsequent verwendet.
SP_1, SP_2, SP_3, SP_4, SP_5, SP_6 = 4, 8, 12, 16, 24, 32

RADIUS_WINDOW = 4       # Fensterecken — bewusst knapp, passend zum kleinen Radius von Windows 11
RADIUS_SM = 6
RADIUS_MD = 8
RADIUS_LG = 12

DARK = {
    "name": "dark",
    "bg": "#0b0f17",
    "bg_sunken": "#080b11",
    "surface": "#121823",
    "surface_hover": "#18202d",
    "surface_raised": "#1b2431",
    "input": "#0e131c",
    "border": "#212b3a",
    "border_strong": "#2d3a4d",
    "text": "#e7edf6",
    "text_muted": "#8b99ad",
    "text_dim": "#5d6b80",
    "accent": "#4c8dff",
    "accent_hover": "#6aa0ff",
    "accent_press": "#3a7aeb",
    "accent_fg": "#ffffff",
    "accent_soft": "#1a2740",
    # Für Flächen, die schon einen Akzentrahmen tragen: der Rahmen sagt bereits
    # „das hier ist gewählt", die Füllung muss es nicht wiederholen. Sie hebt
    # die Zeile nur vom Grund ab und behält gerade so viel Blau, dass sie nicht
    # nach einem grauen Kasten aussieht.
    "accent_faint": "#141a25",
    "success": "#35c88f",
    "success_soft": "#122c24",
    "warning": "#e2b04a",
    "warning_soft": "#2e2616",
    "danger": "#f0655a",
    "danger_hover": "#ff7a70",
    "danger_soft": "#301a19",
    "selection": "#20304a",
    "scroll": "#2b3646",
    "scroll_hover": "#3a485c",
    "shadow": "#05070b",
}

LIGHT = {
    "name": "light",
    "bg": "#f4f6f9",
    "bg_sunken": "#eaeef3",
    "surface": "#ffffff",
    "surface_hover": "#f4f7fb",
    "surface_raised": "#ffffff",
    "input": "#ffffff",
    "border": "#e0e5ec",
    "border_strong": "#c9d2dd",
    "text": "#111823",
    "text_muted": "#5a6879",
    "text_dim": "#8493a5",
    "accent": "#2563eb",
    "accent_hover": "#3b76f0",
    "accent_press": "#1d4ed8",
    "accent_fg": "#ffffff",
    "accent_soft": "#e6eefe",
    "accent_faint": "#f5f7fa",
    "success": "#0f9d68",
    "success_soft": "#e2f6ee",
    "warning": "#b07d0c",
    "warning_soft": "#fbf1da",
    "danger": "#dc3b2f",
    "danger_hover": "#e8564b",
    "danger_soft": "#fdeae8",
    "selection": "#dfe9fd",
    "scroll": "#cbd4e0",
    "scroll_hover": "#aebbcc",
    "shadow": "#d5dbe4",
}

THEMES = {"dark": DARK, "light": LIGHT}


def palette(name):
    return THEMES.get(name, DARK)


def build_stylesheet(c):
    """Erzeugt das komplette QSS aus einer Farb-Palette."""
    from . import icons

    _pfeil = icons.as_file("chevron-down", c["text_dim"], 12, 2.2)
    _pfeil_aus = icons.as_file("chevron-down", c["border_strong"], 12, 2.2)
    # Dieselbe Not wie beim Klappfeld: die Pfeile eines Zahlenfeldes zeichnet Qt
    # aus Rahmen-Dreiecken als Kästchen. Also echte Bilder — in zwei Farben,
    # damit der Pfeil unter dem Zeiger mitgeht.
    _auf = icons.as_file("chevron-up", c["text_muted"], 10, 2.4)
    _ab = icons.as_file("chevron-down", c["text_muted"], 10, 2.4)
    _auf_hell = icons.as_file("chevron-up", c["text"], 10, 2.4)
    _ab_hell = icons.as_file("chevron-down", c["text"], 10, 2.4)
    _auf_aus = icons.as_file("chevron-up", c["border_strong"], 10, 2.4)
    _ab_aus = icons.as_file("chevron-down", c["border_strong"], 10, 2.4)
    return f"""
/* ---------- Basis ---------- */
QWidget {{
    background: transparent;
    color: {c['text']};
    font-family: "{FONT_UI}";
    font-size: 10pt;
}}
QMainWindow, QDialog {{
    background: {c['bg']};
}}
QToolTip {{
    background: {c['surface_raised']};
    color: {c['text']};
    border: 1px solid {c['border_strong']};
    border-radius: {RADIUS_SM}px;
    padding: 6px 9px;
}}

/* ---------- Struktur ---------- */
/* Ohne Systemrahmen muss die Kante aus dem Stylesheet kommen. Der Radius geht
   mit der Rundung mit, die Windows dem Fenster gibt — sonst liefe die Linie
   an den Ecken ins Leere. Im Vollbild fällt beides weg: dort läge die Kante
   auf dem Bildschirmrand und sähe nach einem Fehler aus. */
#appShell   {{
    background: {c['bg']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_WINDOW}px;
}}
#appShell[maximiert="true"] {{ border: none; border-radius: 0; }}
#appHeader  {{ background: transparent; }}
#sidebar    {{ background: {c['bg_sunken']}; border-right: 1px solid {c['border']}; }}
#card       {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {RADIUS_LG}px; }}
#cardFlat   {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {RADIUS_LG}px; }}
#sunken     {{ background: {c['bg_sunken']}; border: 1px solid {c['border']}; border-radius: {RADIUS_MD}px; }}
#divider    {{ background: {c['border']}; max-height: 1px; min-height: 1px; border: none; }}
#vDivider   {{ background: {c['border']}; max-width: 1px; min-width: 1px; border: none; }}

/* ---------- Typografie ---------- */
#brandName    {{ font-size: 10.5pt; font-weight: 700; color: {c['text']}; letter-spacing: 0.2px; }}
#brandTag     {{ font-size: 7.5pt; color: {c['text_dim']}; letter-spacing: 1.2px; font-weight: 600; }}
#pageTitle    {{ font-size: 14pt; font-weight: 700; color: {c['text']}; }}
#pageSubtitle {{ font-size: 9pt; color: {c['text_muted']}; }}
#sectionLabel {{ font-size: 7.5pt; font-weight: 700; color: {c['text_dim']}; letter-spacing: 1.1px; }}
#cardTitle    {{ font-size: 10pt; font-weight: 600; color: {c['text']}; }}
#hint         {{ font-size: 8pt; color: {c['text_dim']}; }}
#muted        {{ color: {c['text_muted']}; }}
#leadName     {{ font-size: 13pt; font-weight: 700; color: {c['text']}; }}
#metaKey      {{ font-size: 8pt; color: {c['text_dim']}; font-weight: 600; }}
#metaValue    {{ font-size: 10pt; color: {c['text']}; }}
#linkValue    {{ font-size: 10pt; color: {c['accent']}; }}
#statusText   {{ font-size: 9pt; color: {c['text_muted']}; }}

/* ---------- Navigation ---------- */
#navButton {{
    background: transparent;
    border: none;
    border-radius: {RADIUS_MD}px;
    color: {c['text_muted']};
    padding: 9px 12px;
    text-align: left;
    font-size: 10pt;
    font-weight: 500;
}}
#navButton:hover  {{ background: {c['surface_hover']}; color: {c['text']}; }}
#navButton:checked {{ background: {c['accent_soft']}; color: {c['accent']}; font-weight: 600; }}
/* Eingeklappte Seitenleiste: nur noch Symbole, mittig */
#navButton[collapsed="true"] {{ padding: 9px 0; text-align: center; }}
#sidebarToggle {{ border-radius: {RADIUS_SM}px; }}
#sidebarToggle:hover {{ background: {c['surface_hover']}; }}

/* Suchverlauf in der Seitenleiste */
#searchRow {{
    background: transparent;
    border: none;
    border-left: 2px solid transparent;
    border-radius: {RADIUS_SM}px;
}}
#searchRow:hover {{ background: {c['surface_hover']}; border-left-color: {c['accent']}; }}
#searchRowTitle {{ font-size: 9pt; font-weight: 600; color: {c['text_muted']}; }}
#searchRow:hover #searchRowTitle {{ color: {c['text']}; }}
#searchRowMeta {{ font-size: 7.5pt; color: {c['text_dim']}; }}
#searchScroll {{ background: transparent; border: none; }}
#searchScroll > QWidget > QWidget {{ background: transparent; }}

/* ---------- Rückfragen ---------- */
/* Wie jedes Fenster hier ohne Systemrahmen. Die Kante kommt aus dem
   Stylesheet, der Rest aus denselben Token wie der Rest der App — eine
   Rückfrage soll nicht aussehen, als käme sie von woanders her. */
#nachfrageDialog {{
    background: {c['bg']};
    border: 1px solid {c['border_strong']};
    border-radius: {RADIUS_WINDOW}px;
}}
#nachfrageHeader {{ background: transparent; }}
#nachfrageTitel  {{ font-size: 9pt; font-weight: 600; color: {c['text_muted']}; }}
#nachfrageText   {{ font-size: 11.5pt; font-weight: 600; color: {c['text']}; }}
#nachfrageDetail {{ font-size: 9.5pt; color: {c['text_muted']}; }}
/* Runder Träger für das Symbol. Feste Grösse, sonst zieht ihn das Layout
   in die Länge und aus dem Kreis wird eine Kapsel. */
#nachfrageSymbol {{
    background: {c['accent_soft']};
    border-radius: 18px;
    min-width: 36px; max-width: 36px;
    min-height: 36px; max-height: 36px;
}}
#nachfrageSymbol[ton="warnung"] {{ background: {c['warning_soft']}; }}
#nachfrageSymbol[ton="gefahr"]  {{ background: {c['danger_soft']}; }}
#nachfrageSymbol[ton="erfolg"]  {{ background: {c['success_soft']}; }}

/* ---------- Proxy-Fenster ---------- */
/* Rahmenlos wie die übrigen Fenster — die Kante kommt aus dem Stylesheet. */
#proxyWindow {{
    background: {c['bg']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_WINDOW}px;
}}
#proxyHeader {{ background: transparent; }}
#proxyKopf {{ font-size: 13pt; font-weight: 600; color: {c['text']}; }}
#proxyZahlGross {{ font-size: 26pt; font-weight: 300; color: {c['text']}; }}
#proxyZahlKlein {{ font-size: 15pt; font-weight: 600; color: {c['text']}; }}
#proxyZahlText {{ font-size: 8pt; color: {c['text_dim']}; }}
#proxyAktuell {{ font-size: 9.5pt; font-weight: 600; color: {c['accent']}; }}
#proxyModus {{ font-size: 9.5pt; }}

/* Einstellungsseite im Proxy-Fenster */
#proxyEingabe {{
    background: {c['bg_sunken']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_SM}px;
    color: {c['text']};
    font-family: {FONT_MONO};
    font-size: 8.5pt;
    padding: 6px;
}}
#proxyEingabe:focus {{ border-color: {c['accent']}; }}
#proxyOptionText {{ font-size: 9pt; color: {c['text_muted']}; }}
#proxyZeile {{
    background: {c['surface']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_SM}px;
}}
#proxyZeile:hover {{ background: {c['surface_hover']}; }}
#proxyZeileName {{ font-size: 9pt; font-weight: 600; color: {c['text']}; }}
#proxyZeileMeta {{ font-size: 7.5pt; color: {c['text_dim']}; }}
#proxyPunkt[zustand="bad"] {{ color: {c['danger']}; }}

/* Statusleiste auf der Leads-Seite */
#proxyStatusBar {{
    background: {c['surface']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_MD}px;
}}
#proxyStatusText {{ font-size: 8.5pt; color: {c['text_muted']}; }}
#proxyPunkt {{ font-size: 9pt; color: {c['text_dim']}; }}
#proxyPunkt[zustand="on"] {{ color: {c['success']}; }}
#proxyPunkt[zustand="warn"] {{ color: {c['warning']}; }}
#proxyStatusBar[zustand="on"] {{ border-color: {c['success']}; }}
#proxyStatusBar[zustand="warn"] {{ border-color: {c['warning']}; }}

/* ---------- Buttons ---------- */
QPushButton {{
    background: {c['surface_raised']};
    color: {c['text']};
    border: 1px solid {c['border_strong']};
    border-radius: {RADIUS_MD}px;
    padding: 7px 14px;
    font-size: 9.5pt;
    font-weight: 600;
}}
QPushButton:hover    {{ background: {c['surface_hover']}; border-color: {c['accent']}; }}
QPushButton:pressed  {{ background: {c['bg_sunken']}; }}
QPushButton:disabled {{ color: {c['text_dim']}; border-color: {c['border']}; background: {c['surface']}; }}

QPushButton[variant="primary"] {{
    background: {c['accent']}; color: {c['accent_fg']}; border: 1px solid {c['accent']};
}}
QPushButton[variant="primary"]:hover   {{ background: {c['accent_hover']}; border-color: {c['accent_hover']}; }}
QPushButton[variant="primary"]:pressed {{ background: {c['accent_press']}; }}
QPushButton[variant="primary"]:disabled {{ background: {c['border']}; border-color: {c['border']}; color: {c['text_dim']}; }}

QPushButton[variant="danger"] {{
    background: {c['danger']}; color: #ffffff; border: 1px solid {c['danger']};
}}
QPushButton[variant="danger"]:hover {{ background: {c['danger_hover']}; border-color: {c['danger_hover']}; }}

QPushButton[variant="ghost"] {{
    background: transparent; border: 1px solid transparent; color: {c['text_muted']};
    padding: 6px 9px; font-weight: 500;
}}
QPushButton[variant="ghost"]:hover   {{ background: {c['surface_hover']}; color: {c['text']}; }}
QPushButton[variant="ghost"]:checked {{ background: {c['accent_soft']}; color: {c['accent']}; }}

QPushButton[variant="chip"] {{
    background: transparent; border: 1px solid {c['border']}; color: {c['text_muted']};
    border-radius: 999px; padding: 5px 13px; font-size: 9pt; font-weight: 600;
}}
QPushButton[variant="chip"]:hover   {{ border-color: {c['border_strong']}; color: {c['text']}; }}
QPushButton[variant="chip"]:checked {{ background: {c['accent_soft']}; border-color: {c['accent']}; color: {c['accent']}; }}

QPushButton[variant="icon"] {{
    background: transparent; border: 1px solid transparent;
    border-radius: {RADIUS_SM}px; padding: 5px; min-width: 26px;
}}
QPushButton[variant="icon"]:hover    {{ background: {c['surface_hover']}; }}
QPushButton[variant="icon"]:pressed  {{ background: {c['bg_sunken']}; }}
QPushButton[variant="icon"]:disabled {{ background: transparent; }}

/* Wegwerf-Knöpfe: gar keine Fläche, in keinem Zustand. Die Rückmeldung ist
   allein das Symbol, das rot wird — ein Kasten darum wäre ein zweites Signal
   für dieselbe Sache und sähe neben der Zeilenfläche nach einem Feld aus. Die
   Grösse bleibt trotzdem grösser als das Symbol: das ist die Trefferfläche,
   und die soll man treffen, nicht sehen. */
QPushButton[variant="icon"][gefahr="true"],
QPushButton[variant="icon"][gefahr="true"]:hover,
QPushButton[variant="icon"][gefahr="true"]:pressed {{
    background: transparent;
    border-color: transparent;
}}

/* ---------- Eingaben ---------- */
/* `QAbstractSpinBox` und nicht `QSpinBox`: **QDoubleSpinBox ist keine
   Unterklasse von QSpinBox** — beide erben nebeneinander von QAbstractSpinBox.
   Ein Stylesheet auf `QSpinBox` lässt ein Kommazahlfeld deshalb schneeweiss
   und ungestaltet stehen. Dasselbe gilt für QDateTimeEdit. */
QLineEdit, QAbstractSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {c['input']};
    color: {c['text']};
    border: 1px solid {c['border_strong']};
    border-radius: {RADIUS_MD}px;
    padding: 7px 10px;
    selection-background-color: {c['accent']};
    selection-color: {c['accent_fg']};
}}
QLineEdit:hover, QAbstractSpinBox:hover, QComboBox:hover {{ border-color: {c['text_dim']}; }}
QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {c['accent']};
}}
QLineEdit:disabled {{ color: {c['text_dim']}; }}
QLineEdit[role="address"] {{
    border-radius: 999px; padding: 7px 14px;
    font-family: "{FONT_UI}"; font-size: 9.5pt;
}}

QComboBox::drop-down {{ border: none; width: 24px; }}
/* Ohne sichtbaren Pfeil ist ein Klappfeld von einem Eingabefeld nicht zu
   unterscheiden. Rahmen-Dreiecke zeichnet Qt hier als Kästchen, deshalb ein
   echtes Bild von der Platte (siehe icons.as_file). */
QComboBox::down-arrow {{
    image: url({_pfeil});
    width: 12px;
    height: 12px;
    margin-right: 7px;
}}
QComboBox::down-arrow:disabled {{ image: url({_pfeil_aus}); }}
QComboBox QAbstractItemView {{
    background: {c['surface_raised']};
    border: 1px solid {c['border_strong']};
    border-radius: {RADIUS_MD}px;
    padding: 4px;
    outline: none;
    selection-background-color: {c['accent_soft']};
    selection-color: {c['accent']};
}}
QComboBox QAbstractItemView::item {{ padding: 6px 8px; border-radius: {RADIUS_SM}px; min-height: 22px; }}

/* Zahlenfeld: zwei flache Knöpfe am rechten Rand, halbe Höhe jeder. Ohne
   `subcontrol-origin/position` setzt Qt sie irgendwohin und macht sie so
   niedrig, dass vom Pfeil nichts übrig bleibt. */
/* Den Platz der Knöpfe zieht Qt schon selbst vom Textfeld ab. Das
   `padding-right` ist deshalb nur der Abstand zwischen Zahl und Knopf — zu
   grosszügig bemessen, und vom Wert fehlt am Ende die Einheit. */
QAbstractSpinBox {{ padding-right: 6px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
    subcontrol-origin: border;
    background: transparent;
    border: none;
    border-left: 1px solid {c['border']};
    width: 17px;
    margin: 1px 1px 1px 0;
}}
QAbstractSpinBox::up-button {{
    subcontrol-position: top right;
    border-top-right-radius: {RADIUS_MD}px;
    border-bottom: 1px solid {c['border']};
}}
QAbstractSpinBox::down-button {{
    subcontrol-position: bottom right;
    border-bottom-right-radius: {RADIUS_MD}px;
}}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {c['surface_hover']}; }}
QAbstractSpinBox::up-button:pressed, QAbstractSpinBox::down-button:pressed {{ background: {c['accent_soft']}; }}
QAbstractSpinBox::up-arrow   {{ image: url({_auf}); width: 10px; height: 10px; }}
QAbstractSpinBox::down-arrow {{ image: url({_ab}); width: 10px; height: 10px; }}
QAbstractSpinBox::up-arrow:hover   {{ image: url({_auf_hell}); }}
QAbstractSpinBox::down-arrow:hover {{ image: url({_ab_hell}); }}
QAbstractSpinBox::up-arrow:disabled   {{ image: url({_auf_aus}); }}
QAbstractSpinBox::down-arrow:disabled {{ image: url({_ab_aus}); }}
QAbstractSpinBox:disabled {{ color: {c['text_dim']}; }}

QCheckBox {{ spacing: 9px; color: {c['text']}; padding: 3px 0; }}
QCheckBox::indicator {{
    width: 17px; height: 17px; border-radius: 5px;
    border: 1px solid {c['border_strong']}; background: {c['input']};
}}
QCheckBox::indicator:hover   {{ border-color: {c['accent']}; }}
QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; }}

/* ---------- Tabellen ---------- */
QTableWidget, QTableView {{
    background: {c['surface']};
    alternate-background-color: {c['bg_sunken']};
    border: none;
    gridline-color: transparent;
    outline: none;
    selection-background-color: {c['selection']};
    selection-color: {c['text']};
}}
QTableWidget::item, QTableView::item {{
    padding: 7px 10px;
    border: none;
    border-bottom: 1px solid {c['border']};
}}
QTableWidget::item:selected, QTableView::item:selected {{
    background: {c['selection']}; color: {c['text']};
}}
QTableWidget::item:hover {{ background: {c['surface_hover']}; }}

/* Ankreuzfeld in der Trefferliste — gleiche Sprache wie QCheckBox */
QTableWidget::indicator, QTableView::indicator {{
    width: 15px; height: 15px; border-radius: 4px;
    border: 1px solid {c['border_strong']};
    background: {c['input']};
}}
QTableWidget::indicator:hover {{ border-color: {c['accent']}; }}
QTableWidget::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; }}

/* Tabelle ohne eigene Fläche — für Seiten, die ohne Kästen auskommen.
   Die Streifen bleiben: sie sind es, die eine lange Liste lesbar halten, und
   sie tun es hier allein, ohne dass ein hellerer Block um die Tabelle liegt. */
#flatTable {{
    background: transparent;
    alternate-background-color: {c['surface']};
}}
#flatTable QHeaderView::section {{ background: transparent; }}

QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background: {c['surface']};
    color: {c['text_dim']};
    border: none;
    border-bottom: 1px solid {c['border_strong']};
    padding: 9px 10px;
    font-size: 8pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.6px;
}}
QHeaderView::section:hover {{ color: {c['text']}; }}
QTableCornerButton::section {{ background: {c['surface']}; border: none; }}

/* ---------- Scrollbars ---------- */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['scroll']}; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {c['scroll_hover']}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {c['scroll']}; border-radius: 5px; min-width: 30px; }}
QScrollBar::handle:horizontal:hover {{ background: {c['scroll_hover']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; border: none; background: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

/* ---------- Browser im Chrome-Stil ---------- */
/* Tableiste ganz oben, aktiver Tab „wächst" optisch in die Werkzeugleiste. */
#tabStrip {{ background: {c['bg_sunken']}; border: none; }}
#browserToolbar {{
    background: {c['surface']};
    border-bottom: 1px solid {c['border']};
}}
QTabWidget::pane {{ border: none; background: {c['surface']}; }}
QTabBar {{ background: transparent; qproperty-drawBase: 0; }}
QTabBar::tab {{
    background: transparent;
    color: {c['text_muted']};
    border: none;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
    padding: 6px 10px 7px 12px;
    margin-right: 1px;
    min-width: 150px;
    max-width: 230px;
    font-size: 9pt;
}}
QTabBar::tab:hover    {{ background: {c['surface_hover']}; color: {c['text']}; }}
QTabBar::tab:selected {{
    background: {c['surface']};
    color: {c['text']};
    font-weight: 600;
}}
QTabBar::close-button {{ image: none; subcontrol-position: right; }}

/* Tab-Schliesser: nur das Zeichen selbst, keine Fläche und kein Kasten.
   Das Rot beim Zeigen kommt aus dem Button (TabCloseButton), nicht von hier. */
#tabClose, #tabClose:hover, #tabClose:pressed {{
    background: transparent;
    border: none;
    padding: 0;
    min-width: 0;
}}

/* Reiter als reiner Text mit Unterstreichung — für Einstellungsseiten, nicht
   für die Tableiste des Browsers. Deshalb über den Namen der Leiste und nicht
   über `QTabBar` allgemein: die Regeln oben gelten weiter für den Browser.
   `min-width: 0` ist der Kern davon — sonst wäre jeder Reiter 150 px breit und
   der Strich stünde weit über die Schrift hinaus. */
QTabBar#textTabs::tab {{
    background: transparent;
    border: none;
    border-radius: 0;
    border-bottom: 2px solid transparent;
    color: {c['text_muted']};
    min-width: 0px;
    max-width: 400px;
    padding: 7px 3px 7px 3px;
    margin: 0 26px 0 0;
    font-size: 9.5pt;
}}
QTabBar#textTabs::tab:hover {{
    color: {c['text']};
    border-bottom-color: {c['text_dim']};
}}
QTabBar#textTabs::tab:selected {{
    background: transparent;
    color: {c['accent']};
    border-bottom-color: {c['accent']};
}}
/* Die Fläche unter den Text-Reitern gehört der Seite, nicht dem Reiter.
   `QTabWidget::pane` oben setzt `surface` — richtig für den Browser, dessen
   Werkzeugleiste dieselbe Farbe hat. Auf einer Einstellungs- oder Infoseite
   legte es einen helleren Kasten über den Seitenhintergrund, dessen Kante man
   sah, ohne dass sie etwas trennte. */
QTabWidget#textTabPane::pane {{ background: transparent; border: none; }}

QTabBar QToolButton {{
    background: {c['surface_hover']};
    border: none;
    border-radius: {RADIUS_SM}px;
    margin: 4px 1px;
}}
/* Der Plus-Knopf ist nur das Symbol — Rückmeldung über die Icon-Farbe. */
#newTabButton, #newTabButton:hover, #newTabButton:pressed {{
    background: transparent; border: none;
}}

/* Omnibox — eine Pille aus Symbol, Eingabe und Blocker-Anzeige */
#omnibox {{
    background: {c['input']};
    border: 1px solid {c['border']};
    border-radius: 999px;
    min-height: 32px;
}}
#omnibox:hover {{ border-color: {c['border_strong']}; }}
#omnibox[focused="true"] {{ border-color: {c['accent']}; background: {c['bg_sunken']}; }}
#omniboxInput {{
    background: transparent;
    border: none;
    border-radius: 0;
    padding: 0;
    font-size: 9.5pt;
    color: {c['text']};
}}
#omniboxInput:focus {{ border: none; }}
#omniboxIcon, #omniboxIcon:hover, #omniboxIcon:pressed {{
    background: transparent; border: none;
}}
#blockCounter {{
    background: {c['accent']};
    color: {c['accent_fg']};
    border-radius: 999px;
    padding: 1px 7px;
    font-size: 7.5pt;
    font-weight: 700;
    margin-right: 4px;
}}
/* Leisten-Icons: keine Fläche hinter dem Symbol — beim Zeigen wird das Icon
   hell, aktiv (z. B. laufender Proxy) trägt es die Akzentfarbe. Beides macht
   der GhostIconButton; hier wird nur jede Kasten-Optik abgeräumt. */
#navIcon, #navIcon:hover, #navIcon:pressed {{
    background: transparent; border: none;
}}
#navIcon {{ min-width: 30px; min-height: 30px; }}

/* Erweiterungs-Panel unter dem Puzzle-Symbol (eigenes rahmenloses Fenster) */
#extPopup {{
    background: {c['surface_raised']};
    border: 1px solid {c['border_strong']};
    border-radius: {RADIUS_LG}px;
}}
#extTitle {{ font-size: 10.5pt; font-weight: 700; color: {c['text']}; }}
#extBody, #extScroll {{ background: transparent; }}
/* Zähler rechts im Kopf */
#extCount {{
    font-size: 8pt; font-weight: 600; color: {c['text_muted']};
    background: {c['surface']}; border: 1px solid {c['border']};
    border-radius: 9px; padding: 2px 8px;
}}
#extRow {{ background: transparent; border: none; border-radius: {RADIUS_MD}px; }}
#extRow:hover {{ background: {c['surface_hover']}; }}
#extName {{ font-size: 9.5pt; font-weight: 600; color: {c['text']}; }}
#extMeta {{ font-size: 8pt; color: {c['text_muted']}; }}
#extMeta[tone="error"] {{ color: {c['danger']}; }}
/* Ausgeschaltete Zeile tritt zurück — sonst sieht man den Zustand nur am Schalter */
#extName[off="true"] {{ color: {c['text_dim']}; font-weight: 500; }}
#extMeta[off="true"] {{ color: {c['text_dim']}; }}
/* Papierkorb auf den Erweiterungs-Karten — erst beim Zeigen rot */
#dangerIcon:hover {{ background: {c['danger_soft']}; }}
#pinButton {{ border-radius: {RADIUS_SM}px; }}
#pinButton:hover {{ background: {c['surface']}; }}
#pinButton:checked {{ background: {c['accent_soft']}; }}
/* Fusszeile als eine Fläche über die volle Breite */
#extFooter {{
    text-align: left; padding: 8px 10px; border: none;
    border-radius: {RADIUS_MD}px; font-size: 9pt; font-weight: 600;
    color: {c['text_muted']};
}}
#extFooter:hover {{ background: {c['surface_hover']}; color: {c['text']}; }}

/* ---------- Fortschritt ---------- */
QProgressBar {{
    background: {c['bg_sunken']};
    border: none;
    border-radius: 3px;
    height: 5px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 3px; }}

/* ---------- Menü ---------- */
QMenu {{
    background: {c['surface_raised']};
    border: 1px solid {c['border_strong']};
    border-radius: {RADIUS_MD}px;
    padding: 5px;
}}
QMenu::item {{ padding: 7px 14px; border-radius: {RADIUS_SM}px; color: {c['text']}; }}
QMenu::item:selected {{ background: {c['accent_soft']}; color: {c['accent']}; }}
QMenu::item:disabled {{ color: {c['text_dim']}; }}
QMenu::separator {{ height: 1px; background: {c['border']}; margin: 5px 8px; }}

/* ---------- Splitter ---------- */
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 7px; }}
QSplitter::handle:vertical   {{ height: 7px; }}
QSplitter::handle:hover      {{ background: {c['accent_soft']}; }}

/* ---------- MCP-Reiter ---------- */
#permRow {{
    background: {c['bg_sunken']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_MD}px;
}}
#permRow:hover {{ border-color: {c['border_strong']}; }}
#permName {{ font-size: 10pt; font-weight: 600; color: {c['text']}; }}
#permBody {{ font-size: 9pt; color: {c['text_muted']}; }}
#permRisk {{ font-size: 8.5pt; color: {c['text_dim']}; }}
#mcpCommand {{
    font-family: "{FONT_MONO}", monospace;
    font-size: 8.5pt;
    color: {c['accent']};
}}

/* ---------- Protokoll (eigenes Fenster) ---------- */
/* Ohne Systemrahmen muss die Kante aus dem Stylesheet kommen — sonst steht
   das Fenster randlos auf dem Hintergrund und man sieht nicht, wo es aufhört. */
#logWindow {{
    background: {c['bg']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_WINDOW}px;
}}
#logWindow[maximiert="true"] {{ border: none; border-radius: 0; }}
#logHeader {{ background: transparent; }}
#logConsole {{
    background: {c['bg_sunken']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_MD}px;
    font-family: "{FONT_MONO}", monospace;
    font-size: 8.5pt;
    padding: 8px 10px;
}}

/* ---------- Downloads (eigenes Fenster) ---------- */
/* Wie das Protokollfenster ohne Systemrahmen — die Kante kommt aus dem
   Stylesheet, sonst stünde das Fenster randlos auf dem Hintergrund. Die Zeilen
   darin malen sich selbst (siehe download_window.py); hier steht nur, worauf
   sie liegen. */
#downloadWindow {{
    background: {c['bg']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_WINDOW}px;
}}
#downloadWindow[maximiert="true"] {{ border: none; border-radius: 0; }}
#downloadWindowHeader {{ background: transparent; }}
#downloadListe {{
    background: {c['bg_sunken']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_MD}px;
}}
#downloadInhalt {{ background: transparent; }}

/* ---------- Vorschau eines Korb-Eintrags (eigenes Fenster) ---------- */
#vorschauWindow {{
    background: {c['bg']};
    border: 1px solid {c['border']};
    border-radius: {RADIUS_WINDOW}px;
}}
#vorschauHeader {{ background: transparent; }}

/* ---------- Badges ---------- */
#badge         {{ border-radius: 999px; padding: 3px 9px; font-size: 8pt; font-weight: 700; }}
#badgeNeutral  {{ background: {c['surface_raised']}; color: {c['text_muted']}; border-radius: 999px; padding: 3px 9px; font-size: 8pt; font-weight: 700; }}
#badgeAccent   {{ background: {c['accent_soft']};   color: {c['accent']};     border-radius: 999px; padding: 3px 9px; font-size: 8pt; font-weight: 700; }}
#badgeSuccess  {{ background: {c['success_soft']};  color: {c['success']};    border-radius: 999px; padding: 3px 9px; font-size: 8pt; font-weight: 700; }}
#badgeWarning  {{ background: {c['warning_soft']};  color: {c['warning']};    border-radius: 999px; padding: 3px 9px; font-size: 8pt; font-weight: 700; }}

/* ---------- Leerzustand ---------- */
#emptyTitle {{ font-size: 10.5pt; font-weight: 600; color: {c['text_muted']}; }}
#emptyBody  {{ font-size: 9pt; color: {c['text_dim']}; }}
"""
