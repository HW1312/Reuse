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
        "name": "Read and render pages",
        "level": LEVEL_READ,
        "description":
            "The client can open URLs and gets the page back — after "
            "JavaScript has run, because a real Chromium renders it here. "
            "That is exactly what a language model cannot do on its own.",
        "risk":
            "Requests go through your internet connection and, if enabled, "
            "through your proxies. Rendered pages see the logins from your "
            "browser profile — so a fetched page can show content that only "
            "you are allowed to see.",
    },
    {
        "id": "leads",
        "name": "Lead research",
        "level": LEVEL_READ,
        "description":
            "Search for businesses with phone, email, address, contact person, "
            "real rating and an assessment of their website — the same "
            "research as on the Leads page.",
        "risk":
            "Sends queries to directories such as local.ch, gelbeseiten.de or "
            "herold.at and then opens the websites of the businesses found. "
            "Requests are spaced by a minimum interval; even so, too many "
            "searches in a row can get your IP temporarily blocked.",
    },
    {
        "id": "media",
        "name": "Find media",
        "level": LEVEL_READ,
        "description":
            "Scan a page for images, GIFs and videos, measure resolution, "
            "duration and size, and find the playable URL behind a video page. "
            "Can also start the scan on the app's Media page and read its "
            "results list. Nothing is saved.",
        "risk":
            "A deep scan sends many requests to the target site. Whether you "
            "may download its content is decided by the law, not by this tool.",
    },
    {
        "id": "download",
        "name": "Save files",
        "level": LEVEL_WRITE,
        "description":
            "Download found media into the Media page's target folder — with "
            "random names and skipping files whose content already exists — "
            "and save leads as CSV or JSON.",
        "risk":
            "Writes files to your disk. A client can use this to store many "
            "large files and fill up your storage. Files are written only to "
            "the target folder set on the Media page.",
    },
    {
        "id": "browser",
        "name": "Control the browser",
        "level": LEVEL_ACT,
        "description":
            "Open tabs, wait for loading, click, type, scroll and run custom "
            "JavaScript in the page — also in embedded frames. Clicks arrive "
            "as real mouse clicks, as if made by a human.",
        "risk":
            "This is the most far-reaching permission. The browser carries your "
            "logins: whatever is clicked there happens in your name — orders, "
            "messages, account changes. Only enable it while you are watching.",
    },
    {
        "id": "proxies",
        "name": "Proxies",
        "level": LEVEL_READ,
        "description":
            "Query the state of the proxy pool and switch to the next proxy.",
        "risk":
            "Reveals the address and port of your proxies, plus usernames. "
            "Passwords are never disclosed.",
    },
    {
        "id": "app",
        "name": "Read the log",
        "level": LEVEL_READ,
        "description":
            "Read the app's run log — what was scanned, downloaded or discarded "
            "and why something failed. This lets a client trace errors on its own.",
        "risk":
            "The log shows everything the app does, including lead search and "
            "browser. URLs and file names appear only shortened, credentials never.",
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
    return _int("Seconds to wait for the result. If it takes longer, a job_id "
                "is returned — then poll with job_status.",
                default=WARTEN_STANDARD, minimum=0, maximum=WARTEN_MAX)


def _rahmen():
    return _str("Only for content inside an embedded <iframe>: part of that "
                "frame's URL, e.g. \"youtube.com/embed\". Empty = main page.")


TOOLS = [
    # ---- Seiten lesen ------------------------------------------------
    {
        "group": "read_web",
        "name": "render_page",
        "description":
            "Open a URL in the built-in Chromium, wait for JavaScript to run "
            "and return the page's visible text. For pages that stay empty "
            "without JavaScript.",
        "schema": _s(
            url=_str("Full URL, e.g. https://example.com/pricing", req=True),
            wait_ms=_int("Additional wait time after loading, in milliseconds",
                         default=800, minimum=0, maximum=15000),
        ),
    },
    {
        "group": "read_web",
        "name": "render_html",
        "description":
            "Like render_page, but return the final HTML after JavaScript has "
            "run instead of just the text.",
        "schema": _s(
            url=_str("Full URL", req=True),
            wait_ms=_int("Additional wait time in milliseconds",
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
            "Search for businesses and return name, phone, email, address, "
            "website and — if documented on the source page — the real rating "
            "with count and source. Undocumented ratings stay empty instead of "
            "being guessed. Can take several minutes.",
        "schema": _s(
            query=_str("What to search for, e.g. \"Zahnarzt\" (dentist) or \"Schreinerei\" (carpentry)", req=True),
            location=_str("City or region, e.g. \"Zürich\"", req=True),
            country=_str("Country code: CH, DE or AT", default="CH"),
            limit=_int("Maximum number of results", default=20, minimum=1, maximum=100),
            wait_seconds=_warten(),
        ),
    },
    # ---- Medien -------------------------------------------------------
    {
        "group": "media",
        "name": "scan_media",
        "description":
            "Scan a page for images, GIFs and videos. Return URL, type and "
            "origin for each result and — with measure — width, height, "
            "duration and file size. Results with needs_resolve=true are video "
            "pages (e.g. embedded players): they serve HTML; resolve_video "
            "returns the file, and download_urls can download them directly. "
            "URLs that turn out to be a web page instead of a file when "
            "measured (login walls) are removed. Downloads nothing.",
        "schema": _s(
            url=_str("URL of the page", req=True),
            depth=_int("1 = this page only, 2 = also linked subpages",
                       default=1, minimum=1, maximum=TIEFE_MAX),
            kind=_str("Restrict to one type: image, gif, video or all",
                      default="all"),
            render_js=_bool("Render the page in the browser (slower, but finds "
                            "media created by JavaScript)", False),
            measure=_bool("Measure resolution, duration and size "
                          "(at most 150 results)", True),
            wait_seconds=_warten(),
        ),
    },
    {
        "group": "media",
        "name": "resolve_video",
        "description":
            "Find the playable URL (file or HLS/DASH manifest) behind a video "
            "page — via yt-dlp, otherwise by opening the page in the browser "
            "and capturing its traffic. The URL is often valid for only a few "
            "hours.",
        "schema": _s(
            url=_str("URL of the video page, e.g. a needs_resolve result", req=True),
            referer=_str("Page the video was embedded in (field page from scan_media)"),
            wait_seconds=_warten(),
        ),
    },
    {
        "group": "media",
        "name": "media_page_scan",
        "description":
            "Start the scan on the app's Media page — the same as the Scan "
            "button, with the options set there (depth, JS rendering, "
            "filters). Wait until scan and measurement are finished, then "
            "return the same as media_page_items.",
        "schema": _s(
            url=_str("URL of the page", req=True),
            wait_seconds=_warten(),
        ),
    },
    {
        "group": "media",
        "name": "media_page_items",
        "description":
            "Return the Media page's results list as the app currently holds "
            "it — with measurements, checkmarks and whether a scan or "
            "measurement is still running.",
        "schema": _s(
            kind=_str("image, gif, video or all", default="all"),
            offset=_int("Start at this result", default=0, minimum=0),
            limit=_int("Maximum number", default=200, minimum=1, maximum=1000),
        ),
    },
    # ---- Herunterladen ------------------------------------------------
    {
        "group": "download",
        "name": "download_media",
        "description":
            "Scan a page and download its media into the Media page's target "
            "folder. Each file gets a random name; content that was already "
            "downloaded is skipped. For a specific selection, use download_urls.",
        "schema": _s(
            url=_str("URL of the page", req=True),
            kind=_str("image, gif, video or all", default="all"),
            depth=_int("1 = this page only, 2 = also linked subpages",
                       default=1, minimum=1, maximum=TIEFE_MAX),
            limit=_int("Maximum number of files", default=25, minimum=1, maximum=200),
            wait_seconds=_warten(),
        ),
    },
    {
        "group": "download",
        "name": "download_urls",
        "description":
            "Download exactly the given results into the Media page's target "
            "folder — ideally pass the entries from scan_media unchanged. "
            "Video pages (needs_resolve) and manifests go through yt-dlp. "
            "Random file names; duplicate content is skipped.",
        "schema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 500,
                    "description": "The results. Only url is required.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string", "description": "URL"},
                            "type": {"type": "string",
                                     "description": "image, gif or video"},
                            "page": {"type": "string",
                                     "description": "Source page, sent as Referer"},
                            "needs_resolve": {"type": "boolean",
                                              "description": "Video page instead of a file"},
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
            "Write the most recently found leads as CSV or JSON to the Media "
            "page's target folder.",
        "schema": _s(
            format=_str("csv or json", default="csv"),
            filename=_str("File name without path; leave empty for an automatic name"),
        ),
    },
    # ---- Browser steuern ----------------------------------------------
    {
        "group": "browser",
        "name": "browser_open",
        "description":
            "Open a URL in the built-in browser and wait until it has loaded.",
        "schema": _s(
            url=_str("URL", req=True),
            new_tab=_bool("Open in a new tab instead of the current one", True),
            wait=_bool("Wait until loading has finished (at most 30 s)", True),
        ),
    },
    {
        "group": "browser",
        "name": "browser_state",
        "description":
            "Return the open tabs, plus URL, title and loading state of the "
            "active tab, its embedded frames and the blocker counts.",
        "schema": _s(),
    },
    {
        "group": "browser",
        "name": "browser_wait",
        "description":
            "Wait until the active page has finished loading and — if given — "
            "an element matches the selector.",
        "schema": _s(
            selector=_str("CSS selector to wait for"),
            frame=_rahmen(),
            timeout_ms=_int("Maximum time to wait", default=15000,
                            minimum=100, maximum=100000),
        ),
    },
    {
        "group": "browser",
        "name": "browser_click",
        "description":
            "Click the first element matching the CSS selector — as a real "
            "mouse click at its screen position, also in embedded frames. "
            "The app's Browser tab is brought to the front for this.",
        "schema": _s(
            selector=_str("CSS selector, e.g. button.accept or #login", req=True),
            frame=_rahmen(),
            trusted=_bool("Real mouse click. Off: only element.click() via "
                          "JavaScript — some sites ignore that", True),
        ),
    },
    {
        "group": "browser",
        "name": "browser_type",
        "description":
            "Type text into an input field (also in React and Vue forms and "
            "in contenteditable) and optionally submit the form.",
        "schema": _s(
            selector=_str("CSS selector of the input field", req=True),
            text=_str("The text to enter", req=True),
            submit=_bool("Submit afterwards", False),
            frame=_rahmen(),
        ),
    },
    {
        "group": "browser",
        "name": "browser_scroll",
        "description":
            "Scroll the page: to an element, to the top, to the bottom or by a "
            "number of pixels. Useful for pages that load more content on scroll.",
        "schema": _s(
            selector=_str("Scroll to this element"),
            to=_str("top or bottom"),
            pixels=_int("Scroll by this many pixels (negative = up)"),
            frame=_rahmen(),
        ),
    },
    {
        "group": "browser",
        "name": "browser_eval",
        "description":
            "Run JavaScript in the context of the current page (or a frame) "
            "and return the result. Powerful and correspondingly sensitive.",
        "schema": _s(
            script=_str("JavaScript expression; its return value is returned", req=True),
            frame=_rahmen(),
        ),
    },
    # ---- Proxys -------------------------------------------------------
    {
        "group": "proxies",
        "name": "proxy_status",
        "description":
            "Return the state of the proxy pool: count, mode, active proxy, error counters.",
        "schema": _s(),
    },
    {
        "group": "proxies",
        "name": "proxy_rotate",
        "description": "Switch to the next proxy in the pool.",
        "schema": _s(),
    },
    # ---- Protokoll ----------------------------------------------------
    {
        "group": "app",
        "name": "read_log",
        "description":
            "Return the last lines of the app's run log. URLs appear shortened "
            "as [URL …].",
        "schema": _s(
            lines=_int("Number of lines from the end", default=200, minimum=1, maximum=2000),
            contains=_str("Only lines containing this text"),
            level=_str("Only this level: INFO, SUCCESS, WARNING or ERROR"),
        ),
    },
    # ---- Aufträge -----------------------------------------------------
    {
        "group": JEDE_GRUPPE,
        "name": "job_status",
        "description":
            "Return the status of a job that returned a job_id because it took "
            "too long. Optionally wait until it is finished.",
        "schema": _s(
            job_id=_str("The job_id", req=True),
            wait_seconds=_int("Seconds to wait for completion", default=0,
                              minimum=0, maximum=WARTEN_MAX),
        ),
    },
    {
        "group": JEDE_GRUPPE,
        "name": "job_cancel",
        "description": "Cancel a running job.",
        "schema": _s(job_id=_str("The job_id", req=True)),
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
