"""Was der MCP-Server nach aussen anbietet — und was das jeweils bedeutet.

Hier steht nur der Katalog: Gruppen, Werkzeuge, Schemata und die Texte, die im
MCP-Reiter erklären, was ein Werkzeug tut und welches Risiko damit einhergeht.
Ausgeführt wird nichts davon in dieser Datei — das macht die Brücke in der UI,
weil Browser-Aufrufe auf den GUI-Thread gehören.

Grundsatz: alles ist möglich, aber nichts ist vorausgewählt. Wer den Server
einschaltet, hakt bewusst an, was ein verbundener Client darf.
"""

# Stufen für die Darstellung: wie weit reicht der Eingriff?
LEVEL_READ = "read"        # liest nur
LEVEL_WRITE = "write"      # verändert etwas auf der Platte
LEVEL_ACT = "act"          # handelt im Namen des Benutzers

# Werkzeuge ohne eigene Gruppe: sie gehören zu jeder. `job_status` fragt nach
# einem Auftrag, den ein freigegebenes Werkzeug gestartet hat — wer den Auftrag
# starten durfte, muss auch nachsehen dürfen, wie weit er ist.
JEDE_GRUPPE = "*"

GROUPS = [
    {
        "id": "read_web",
        "name": "Seiten lesen und rendern",
        "level": LEVEL_READ,
        "description":
            "Der Client kann Adressen aufrufen und bekommt die Seite zurück — "
            "und zwar nach dem Ausführen von JavaScript, weil hier ein echtes "
            "Chromium rendert. Genau das kann ein Sprachmodell sonst nicht.",
        "risk":
            "Aufrufe laufen über deine Internetverbindung und, falls "
            "eingeschaltet, über deine Proxys. Gerenderte Seiten sehen die "
            "Anmeldungen aus deinem Browserprofil — eine abgerufene Seite kann "
            "also Inhalte zeigen, die nur du sehen darfst.",
    },
    {
        "id": "leads",
        "name": "Lead-Recherche",
        "level": LEVEL_READ,
        "description":
            "Firmen samt Telefon, E-Mail, Adresse, Ansprechpartner, echter "
            "Bewertung und bewertetem Zustand der Website suchen — dieselbe "
            "Recherche wie auf der Leads-Seite.",
        "risk":
            "Löst Abfragen bei Verzeichnissen wie local.ch, gelbeseiten.de oder "
            "herold.at aus und öffnet anschliessend die Webseiten der gefundenen "
            "Firmen. Zwischen den Abrufen liegt ein Mindestabstand; trotzdem "
            "können zu viele Suchen hintereinander zu einer vorübergehenden "
            "Sperre deiner IP führen.",
    },
    {
        "id": "media",
        "name": "Medien finden",
        "level": LEVEL_READ,
        "description":
            "Eine Seite nach Bildern, GIFs und Videos durchsuchen, Auflösung, "
            "Laufzeit und Grösse messen und die abspielbare Adresse hinter einer "
            "Videoseite ermitteln. Kann auch den Scan auf der Medien-Seite der "
            "App starten und deren Trefferliste lesen. Es wird nichts gespeichert.",
        "risk":
            "Ein Scan mit grosser Tiefe erzeugt viele Anfragen an die "
            "Zielseite. Ob du deren Inhalte herunterladen darfst, entscheidet "
            "die Rechtslage, nicht dieses Werkzeug.",
    },
    {
        "id": "download",
        "name": "Dateien speichern",
        "level": LEVEL_WRITE,
        "description":
            "Gefundene Medien in den Zielordner der Medien-Seite herunterladen — "
            "mit Zufallsnamen und ohne Dateien, die inhaltlich schon da sind — "
            "und Leads als CSV oder JSON ablegen.",
        "risk":
            "Schreibt Dateien auf deine Festplatte. Ein Client kann damit viele "
            "und grosse Dateien ablegen und deinen Speicher füllen. Geschrieben "
            "wird ausschliesslich in den Zielordner, der auf der Medien-Seite "
            "eingestellt ist.",
    },
    {
        "id": "browser",
        "name": "Browser steuern",
        "level": LEVEL_ACT,
        "description":
            "Tabs öffnen, auf das Laden warten, klicken, tippen, scrollen und "
            "eigenes JavaScript in der Seite ausführen — auch in eingebetteten "
            "Rahmen. Klicks kommen als echte Mausklicks an, wie von einem Menschen.",
        "risk":
            "Das ist der weitreichendste Punkt. Der Browser trägt deine "
            "Anmeldungen: was dort geklickt wird, geschieht in deinem Namen — "
            "Bestellungen, Nachrichten, Kontoänderungen. Nur einschalten, "
            "solange du zusiehst.",
    },
    {
        "id": "proxies",
        "name": "Proxys",
        "level": LEVEL_READ,
        "description":
            "Zustand des Proxy-Pools abfragen und zum nächsten Proxy wechseln.",
        "risk":
            "Gibt Adresse und Port deiner Proxys preis, dazu Benutzernamen. "
            "Passwörter werden nie herausgegeben.",
    },
    {
        "id": "app",
        "name": "Protokoll lesen",
        "level": LEVEL_READ,
        "description":
            "Das Laufprotokoll der App lesen — was gescannt, geladen, verworfen "
            "wurde und woran etwas gescheitert ist. Damit kann ein Client Fehler "
            "selbst nachvollziehen.",
        "risk":
            "Das Protokoll zeigt alles, was die App tut, auch aus Lead-Suche und "
            "Browser. Adressen und Dateinamen stehen darin nur gekürzt, "
            "Zugangsdaten nie.",
    },
]

GROUP_BY_ID = {g["id"]: g for g in GROUPS}


def _s(**properties):
    """Kurzform für ein JSON-Schema-Objekt."""
    required = [k for k, v in properties.items() if v.pop("_req", False)]
    return {"type": "object", "properties": properties, "required": required}


def _str(desc, req=False, default=None):
    d = {"type": "string", "description": desc, "_req": req}
    if default is not None:
        d["default"] = default
    return d


def _int(desc, req=False, default=None, minimum=None, maximum=None):
    d = {"type": "integer", "description": desc, "_req": req}
    if default is not None:
        d["default"] = default
    if minimum is not None:
        d["minimum"] = minimum
    if maximum is not None:
        d["maximum"] = maximum
    return d


def _bool(desc, default=False):
    return {"type": "boolean", "description": desc, "default": default, "_req": False}


# Wie lange ein langer Aufruf auf sein Ergebnis wartet, bevor er stattdessen
# eine Auftragsnummer zurückgibt. Clients brechen Werkzeugaufrufe nach ein bis
# zwei Minuten ab; der Auftrag liefe dann ungesehen weiter.
WARTEN_STANDARD = 45
WARTEN_MAX = 110

# So tief darf ein Agent höchstens scannen. In der App gibt es auch ∞ — ein
# Agent soll aber nicht von sich aus eine ganze Seite abgrasen.
TIEFE_MAX = 5


def _warten():
    return _int("So viele Sekunden auf das Ergebnis warten. Dauert es länger, "
                "kommt eine job_id zurück — dann mit job_status nachfragen.",
                default=WARTEN_STANDARD, minimum=0, maximum=WARTEN_MAX)


def _rahmen():
    return _str("Nur für Inhalte in einem eingebetteten <iframe>: ein Teil der "
                "Adresse dieses Rahmens, z. B. „youtube.com/embed“. Leer = Hauptseite.")


TOOLS = [
    # ---- Seiten lesen ------------------------------------------------
    {
        "group": "read_web",
        "name": "render_page",
        "description":
            "Ruft eine Adresse im eingebauten Chromium auf, wartet auf das "
            "Ausführen von JavaScript und gibt den sichtbaren Text der Seite "
            "zurück. Für Seiten, die ohne JavaScript leer bleiben.",
        "schema": _s(
            url=_str("Vollständige Adresse, z. B. https://beispiel.ch/preise", req=True),
            wait_ms=_int("Zusätzliche Wartezeit nach dem Laden in Millisekunden",
                         default=800, minimum=0, maximum=15000),
        ),
    },
    {
        "group": "read_web",
        "name": "render_html",
        "description":
            "Wie render_page, gibt aber das fertige HTML nach dem Ausführen von "
            "JavaScript zurück statt nur den Text.",
        "schema": _s(
            url=_str("Vollständige Adresse", req=True),
            wait_ms=_int("Zusätzliche Wartezeit in Millisekunden",
                         default=800, minimum=0, maximum=15000),
        ),
    },
    # Ein Screenshot-Werkzeug fehlt hier bewusst: QtWebEngine reicht den
    # Seiteninhalt am Zeichenpuffer von Qt vorbei direkt an den Compositor.
    # `grab()` liefert deshalb ein leeres Bild — geprüft mit unsichtbarer
    # Ansicht, ausserhalb des Bildschirms, mit Deckkraft 0 und mit einem
    # sichtbaren Tab. Ein Werkzeug, das mal ein leeres Bild zurückgibt,
    # wäre schlechter als keines.
    # ---- Leads --------------------------------------------------------
    {
        "group": "leads",
        "name": "find_leads",
        "description":
            "Sucht Unternehmen und liefert Name, Telefon, E-Mail, Adresse, "
            "Webseite und — sofern auf der Quellseite belegt — die echte "
            "Bewertung samt Anzahl und Quelle. Nicht belegte Bewertungen "
            "bleiben leer statt geraten zu werden. Kann mehrere Minuten dauern.",
        "schema": _s(
            query=_str("Was gesucht wird, z. B. „Zahnarzt“ oder „Schreinerei“", req=True),
            location=_str("Ort oder Region, z. B. „Zürich“", req=True),
            country=_str("Länderkürzel: CH, DE oder AT", default="CH"),
            limit=_int("Höchstzahl der Treffer", default=20, minimum=1, maximum=100),
            wait_seconds=_warten(),
        ),
    },
    # ---- Medien -------------------------------------------------------
    {
        "group": "media",
        "name": "scan_media",
        "description":
            "Durchsucht eine Seite nach Bildern, GIFs und Videos. Liefert je "
            "Treffer Adresse, Typ, Herkunft und — mit measure — Breite, Höhe, "
            "Laufzeit und Dateigrösse. Treffer mit needs_resolve=true sind "
            "Videoseiten (etwa eingebettete Player): dahinter steht HTML, die "
            "Datei liefert resolve_video, laden kann download_urls sie direkt. "
            "Adressen, hinter denen sich beim Messen eine Webseite statt einer "
            "Datei zeigt (Anmeldeschranken), werden entfernt. Lädt nichts herunter.",
        "schema": _s(
            url=_str("Adresse der Seite", req=True),
            depth=_int("1 = nur diese Seite, 2 = zusätzlich verlinkte Unterseiten",
                       default=1, minimum=1, maximum=TIEFE_MAX),
            kind=_str("Auf einen Typ einschränken: image, gif, video oder all",
                      default="all"),
            render_js=_bool("Seite im Browser rendern (langsamer, findet aber "
                            "Medien, die erst per JavaScript entstehen)", False),
            measure=_bool("Auflösung, Laufzeit und Grösse messen "
                          "(höchstens 150 Treffer)", True),
            wait_seconds=_warten(),
        ),
    },
    {
        "group": "media",
        "name": "resolve_video",
        "description":
            "Ermittelt die abspielbare Adresse (Datei oder HLS/DASH-Manifest) "
            "hinter einer Videoseite — über yt-dlp, sonst indem die Seite im "
            "Browser geöffnet und mitgelesen wird. Die Adresse gilt oft nur "
            "wenige Stunden.",
        "schema": _s(
            url=_str("Adresse der Videoseite, z. B. ein needs_resolve-Treffer", req=True),
            referer=_str("Seite, auf der das Video eingebettet war (Feld page aus scan_media)"),
            wait_seconds=_warten(),
        ),
    },
    {
        "group": "media",
        "name": "media_page_scan",
        "description":
            "Startet den Scan auf der Medien-Seite der App — derselbe Weg wie "
            "der Scannen-Knopf, mit den dort eingestellten Optionen (Tiefe, "
            "JS-Rendering, Filter). Wartet, bis Scan und Messung fertig sind, "
            "und liefert dann dasselbe wie media_page_items.",
        "schema": _s(
            url=_str("Adresse der Seite", req=True),
            wait_seconds=_warten(),
        ),
    },
    {
        "group": "media",
        "name": "media_page_items",
        "description":
            "Die Trefferliste der Medien-Seite, so wie die App sie gerade führt — "
            "samt Messwerten, Haken und ob ein Scan oder eine Messung noch läuft.",
        "schema": _s(
            kind=_str("image, gif, video oder all", default="all"),
            offset=_int("Ab diesem Treffer", default=0, minimum=0),
            limit=_int("Höchstzahl", default=200, minimum=1, maximum=1000),
        ),
    },
    # ---- Herunterladen ------------------------------------------------
    {
        "group": "download",
        "name": "download_media",
        "description":
            "Scannt eine Seite und lädt deren Medien in den Zielordner der "
            "Medien-Seite. Jede Datei bekommt einen Zufallsnamen; was inhaltlich "
            "schon geladen wurde, wird übersprungen. Für eine gezielte Auswahl "
            "download_urls nehmen.",
        "schema": _s(
            url=_str("Adresse der Seite", req=True),
            kind=_str("image, gif, video oder all", default="all"),
            depth=_int("1 = nur diese Seite, 2 = zusätzlich verlinkte Unterseiten",
                       default=1, minimum=1, maximum=TIEFE_MAX),
            limit=_int("Höchstzahl der Dateien", default=25, minimum=1, maximum=200),
            wait_seconds=_warten(),
        ),
    },
    {
        "group": "download",
        "name": "download_urls",
        "description":
            "Lädt genau die übergebenen Treffer in den Zielordner der Medien-Seite "
            "— am besten die Einträge aus scan_media unverändert übergeben. "
            "Videoseiten (needs_resolve) und Manifeste gehen über yt-dlp. "
            "Zufallsnamen, doppelte Inhalte werden übersprungen.",
        "schema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 500,
                    "description": "Die Treffer. Nur url ist Pflicht.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string", "description": "Adresse"},
                            "type": {"type": "string",
                                     "description": "image, gif oder video"},
                            "page": {"type": "string",
                                     "description": "Herkunftsseite, geht als Referer mit"},
                            "needs_resolve": {"type": "boolean",
                                              "description": "Videoseite statt Datei"},
                        },
                        "required": ["url"],
                    },
                },
                "wait_seconds": _warten(),
            },
            "required": ["items"],
        },
    },
    {
        "group": "download",
        "name": "export_leads",
        "description":
            "Schreibt die zuletzt gefundenen Leads als CSV oder JSON in den "
            "Zielordner der Medien-Seite.",
        "schema": _s(
            format=_str("csv oder json", default="csv"),
            filename=_str("Dateiname ohne Pfad; leer lässt automatisch benennen"),
        ),
    },
    # ---- Browser steuern ----------------------------------------------
    {
        "group": "browser",
        "name": "browser_open",
        "description":
            "Öffnet eine Adresse im eingebauten Browser und wartet, bis sie "
            "geladen ist.",
        "schema": _s(
            url=_str("Adresse", req=True),
            new_tab=_bool("In einem neuen Tab statt im aktuellen öffnen", True),
            wait=_bool("Auf das Ende des Ladens warten (höchstens 30 s)", True),
        ),
    },
    {
        "group": "browser",
        "name": "browser_state",
        "description":
            "Gibt die offenen Tabs zurück, dazu Adresse, Titel und Ladezustand "
            "des aktiven Tabs, seine eingebetteten Rahmen sowie die Blocker-Zahlen.",
        "schema": _s(),
    },
    {
        "group": "browser",
        "name": "browser_wait",
        "description":
            "Wartet, bis die aktive Seite fertig geladen ist und — falls "
            "angegeben — ein Element auf den Selektor passt.",
        "schema": _s(
            selector=_str("CSS-Selektor, auf dessen Erscheinen gewartet wird"),
            frame=_rahmen(),
            timeout_ms=_int("Höchstens so lange warten", default=15000,
                            minimum=100, maximum=100000),
        ),
    },
    {
        "group": "browser",
        "name": "browser_click",
        "description":
            "Klickt das erste Element, auf das der CSS-Selektor passt — als "
            "echter Mausklick an seiner Bildschirmposition, auch in eingebetteten "
            "Rahmen. Der Browser-Reiter der App wird dafür nach vorn geholt.",
        "schema": _s(
            selector=_str("CSS-Selektor, z. B. button.accept oder #login", req=True),
            frame=_rahmen(),
            trusted=_bool("Echter Mausklick. Aus: nur element.click() per "
                          "JavaScript — manche Seiten ignorieren das", True),
        ),
    },
    {
        "group": "browser",
        "name": "browser_type",
        "description":
            "Schreibt Text in ein Eingabefeld (auch in React- und Vue-Formularen "
            "und in contenteditable) und schickt das Formular auf Wunsch ab.",
        "schema": _s(
            selector=_str("CSS-Selektor des Eingabefelds", req=True),
            text=_str("Der einzutragende Text", req=True),
            submit=_bool("Danach absenden", False),
            frame=_rahmen(),
        ),
    },
    {
        "group": "browser",
        "name": "browser_scroll",
        "description":
            "Scrollt die Seite: zu einem Element, nach oben, nach unten oder um "
            "eine Anzahl Pixel. Nützlich für Seiten, die beim Scrollen nachladen.",
        "schema": _s(
            selector=_str("Zu diesem Element scrollen"),
            to=_str("top oder bottom"),
            pixels=_int("Um so viele Pixel scrollen (negativ = nach oben)"),
            frame=_rahmen(),
        ),
    },
    {
        "group": "browser",
        "name": "browser_eval",
        "description":
            "Führt JavaScript im Kontext der aktuellen Seite (oder eines Rahmens) "
            "aus und gibt das Ergebnis zurück. Mächtig und entsprechend heikel.",
        "schema": _s(
            script=_str("JavaScript-Ausdruck; der Rückgabewert wird geliefert", req=True),
            frame=_rahmen(),
        ),
    },
    # ---- Proxys -------------------------------------------------------
    {
        "group": "proxies",
        "name": "proxy_status",
        "description":
            "Zustand des Proxy-Pools: Anzahl, Modus, aktiver Proxy, Fehlerzähler.",
        "schema": _s(),
    },
    {
        "group": "proxies",
        "name": "proxy_rotate",
        "description": "Wechselt zum nächsten Proxy im Pool.",
        "schema": _s(),
    },
    # ---- Protokoll ----------------------------------------------------
    {
        "group": "app",
        "name": "read_log",
        "description":
            "Die letzten Zeilen des Laufprotokolls der App. Adressen stehen "
            "darin gekürzt als [URL …].",
        "schema": _s(
            lines=_int("So viele Zeilen vom Ende", default=200, minimum=1, maximum=2000),
            contains=_str("Nur Zeilen, die diesen Text enthalten"),
            level=_str("Nur diese Stufe: INFO, SUCCESS, WARNING oder ERROR"),
        ),
    },
    # ---- Aufträge -----------------------------------------------------
    {
        "group": JEDE_GRUPPE,
        "name": "job_status",
        "description":
            "Stand eines Auftrags, der wegen seiner Dauer eine job_id "
            "zurückgegeben hat. Wartet auf Wunsch, bis er fertig ist.",
        "schema": _s(
            job_id=_str("Die job_id", req=True),
            wait_seconds=_int("So lange auf das Ende warten", default=0,
                              minimum=0, maximum=WARTEN_MAX),
        ),
    },
    {
        "group": JEDE_GRUPPE,
        "name": "job_cancel",
        "description": "Bricht einen laufenden Auftrag ab.",
        "schema": _s(job_id=_str("Die job_id", req=True)),
    },
]

TOOL_BY_NAME = {t["name"]: t for t in TOOLS}


def gruppe_frei(gruppe, allowed_groups):
    """Darf ein Werkzeug dieser Gruppe benutzt werden?"""
    allowed = set(allowed_groups or ())
    if gruppe == JEDE_GRUPPE:
        return bool(allowed)
    return gruppe in allowed


def tools_for(allowed_groups):
    """Werkzeuge der freigegebenen Gruppen, im MCP-Format."""
    return [
        {
            "name": t["name"],
            "description": t["description"],
            "inputSchema": t["schema"],
        }
        for t in TOOLS if gruppe_frei(t["group"], allowed_groups)
    ]


def group_of(tool_name):
    tool = TOOL_BY_NAME.get(tool_name)
    return tool["group"] if tool else None


def tool_count(group_id):
    return sum(1 for t in TOOLS if t["group"] == group_id)
