"""MCP-Server über HTTP — damit sich Claude Code an die laufende App hängen kann.

Warum HTTP und nicht stdio: bei stdio startet der Client den Server als eigenen
Unterprozess. Hier soll aber genau die *laufende* App angesprochen werden, mit
ihrem Browserprofil, ihrem Proxy-Pool und ihren Tabs. Also lauscht die App auf
127.0.0.1, und der Client verbindet sich dorthin.

Bewusst ohne fremdes SDK: das offizielle Python-SDK zieht Starlette, Uvicorn und
Pydantic nach — für die Handvoll JSON-RPC-Nachrichten, die ein reiner
Werkzeug-Server braucht, wäre das viel Gepäck in einem ohnehin 585 MB grossen
Installationspaket.

Sicherheit:
  * gebunden ausschliesslich an 127.0.0.1, nie an eine externe Adresse
  * jede Anfrage braucht das Token aus dem MCP-Reiter
  * Anfragen mit fremdem Origin werden abgewiesen (Schutz vor DNS-Rebinding)
  * freigegeben ist nur, was im Reiter angehakt wurde
"""

import json
import secrets
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .mcp_tools import GROUP_BY_ID, TOOL_BY_NAME, group_of, gruppe_frei, tools_for

SERVER_NAME = "reuse"
SERVER_VERSION = "1.0.0"

# Protokollfassungen, mit denen wir umgehen können. Die Fassung des Clients
# wird zurückgespiegelt, sofern bekannt — sonst die neueste eigene.
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = SUPPORTED_PROTOCOLS[0]

# JSON-RPC-Fehlercodes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

# Woher eine Anfrage mit Origin-Kopf kommen darf. Verglichen wird der Wirt als
# Ganzes: ein Vergleich nur des Anfangs liess `http://localhost.boese.example`
# als lokal durchgehen — genau die Adresse, über die DNS-Rebinding arbeitet.
LOKALE_WIRTE = {"127.0.0.1", "localhost", "::1"}


def new_token():
    """Frisches Zugangstoken."""
    return secrets.token_urlsafe(24)


class ToolError(Exception):
    """Fehler, der dem Client als Werkzeug-Ergebnis gemeldet wird."""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"{SERVER_NAME}/{SERVER_VERSION}"

    # -- Grundgerüst ----------------------------------------------------

    def log_message(self, *_args):
        """Standardausgabe auf die Konsole unterdrücken — wir loggen selbst."""

    @property
    def app(self):
        return self.server.app

    def _send(self, code, payload=None, headers=None, content_type="application/json"):
        body = b""
        if payload is not None:
            body = payload if isinstance(payload, bytes) else \
                json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _reject(self, code, text):
        self._send(code, {"error": text})

    def _authorized(self):
        """Token prüfen und sicherstellen, dass die Anfrage lokal gemeint ist."""
        origin = self.headers.get("Origin")
        if origin:
            try:
                wirt = urlparse(origin).hostname
            except ValueError:
                wirt = None
            if wirt not in LOKALE_WIRTE:
                return False, "Fremder Origin abgewiesen"

        token = self.app.token
        if not token:
            return True, ""
        header = self.headers.get("Authorization", "")
        given = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not given:
            given = self.headers.get("X-Api-Key", "").strip()
        if not secrets.compare_digest(given, token):
            return False, "Token fehlt oder stimmt nicht"
        return True, ""

    # -- Einstiegspunkte ------------------------------------------------

    def do_GET(self):
        if self.path.rstrip("/") not in ("/mcp", ""):
            return self._reject(404, "Unbekannter Pfad")
        ok, why = self._authorized()
        if not ok:
            self.app.log(f"abgewiesen: {why}", "warning")
            return self._reject(401, why)
        # Ein reiner Werkzeug-Server schickt von sich aus nichts. Der Client
        # darf trotzdem einen Datenstrom öffnen wollen — dann bleibt er leer.
        self._send(405, {"error": "Kein Serverstrom nötig"},
                   headers={"Allow": "POST"})

    def do_DELETE(self):
        """Sitzungsende des Clients."""
        self.app.end_session(self.headers.get("Mcp-Session-Id"))
        self._send(204)

    def do_POST(self):
        if self.path.rstrip("/") not in ("/mcp", ""):
            return self._reject(404, "Unbekannter Pfad")

        ok, why = self._authorized()
        if not ok:
            self.app.log(f"abgewiesen: {why}", "warning")
            return self._reject(401, why)

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length else b""

        try:
            message = json.loads(raw.decode("utf-8")) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            return self._send(400, _error(None, PARSE_ERROR, f"Kein gültiges JSON: {e}"))

        if message is None:
            return self._send(400, _error(None, INVALID_REQUEST, "Leerer Rumpf"))

        # Stapelverarbeitung erlaubt das Protokoll ebenfalls
        if isinstance(message, list):
            antworten = [r for r in (self._handle(m) for m in message) if r is not None]
            if not antworten:
                return self._send(202)
            return self._respond(antworten)

        antwort = self._handle(message)
        if antwort is None:
            return self._send(202)     # Benachrichtigung, keine Antwort nötig
        self._respond(antwort)

    def _respond(self, payload):
        """JSON oder SSE, je nachdem, was der Client annimmt."""
        accept = (self.headers.get("Accept") or "").lower()
        extra = {}
        session = self.app.session_id
        if session:
            extra["Mcp-Session-Id"] = session

        if "application/json" in accept or not accept or "*/*" in accept:
            return self._send(200, payload, headers=extra)
        if "text/event-stream" in accept:
            body = ("event: message\ndata: " +
                    json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8")
            return self._send(200, body, headers=extra, content_type="text/event-stream")
        self._send(200, payload, headers=extra)

    # -- JSON-RPC -------------------------------------------------------

    def _handle(self, message):
        if not isinstance(message, dict):
            return _error(None, INVALID_REQUEST, "Nachricht ist kein Objekt")

        ident = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}
        ist_benachrichtigung = "id" not in message

        if not method:
            return None if ist_benachrichtigung else \
                _error(ident, INVALID_REQUEST, "Feld „method“ fehlt")

        try:
            if method == "initialize":
                ergebnis = self._initialize(params)
            elif method in ("notifications/initialized", "initialized"):
                self.app.log("Client verbunden", "success")
                return None
            elif method.startswith("notifications/"):
                return None
            elif method == "ping":
                ergebnis = {}
            elif method == "tools/list":
                ergebnis = {"tools": tools_for(self.app.allowed_groups)}
            elif method == "tools/call":
                ergebnis = self._call_tool(params)
            elif method in ("resources/list", "prompts/list"):
                # Nicht angeboten, aber manche Clients fragen trotzdem.
                ergebnis = {"resources": []} if method.startswith("resources") \
                    else {"prompts": []}
            else:
                return None if ist_benachrichtigung else \
                    _error(ident, METHOD_NOT_FOUND, f"Unbekannte Methode: {method}")
        except ToolError as e:
            return None if ist_benachrichtigung else \
                _error(ident, INVALID_PARAMS, str(e))
        except Exception as e:
            self.app.log(f"Fehler in {method}: {e}", "error")
            self.app.log(traceback.format_exc(), "error")
            return None if ist_benachrichtigung else \
                _error(ident, INTERNAL_ERROR, f"{type(e).__name__}: {e}")

        if ist_benachrichtigung:
            return None
        return {"jsonrpc": "2.0", "id": ident, "result": ergebnis}

    def _initialize(self, params):
        gewuenscht = params.get("protocolVersion")
        fassung = gewuenscht if gewuenscht in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL
        info = params.get("clientInfo") or {}
        name = info.get("name") or "unbekannter Client"
        self.app.new_session()
        self.app.log(f"Anmeldung von {name} (Protokoll {fassung})", "accent")
        return {
            "protocolVersion": fassung,
            # Kein `listChanged`: angekündigt war es, schicken konnte der
            # Server es nie — er hat keinen Datenstrom zum Client. Nach einer
            # Änderung der Freigaben muss der Client sich neu verbinden.
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION,
                           "title": "Reuse"},
            "instructions":
                "Werkzeuge der laufenden Reuse-App. Der Browser rendert Seiten "
                "mit ausgeführtem JavaScript. Lange Aufrufe (Scans, Downloads, "
                "Lead-Suche) geben nach wait_seconds eine job_id zurück; dann "
                "mit job_status nachfragen. Treffer aus scan_media mit "
                "needs_resolve=true sind Videoseiten: resolve_video liefert die "
                "Datei, download_urls lädt sie direkt. Downloads landen im "
                "Zielordner der Medien-Seite, mit Zufallsnamen, doppelte Inhalte "
                "werden übersprungen. Inhalte in iframes erreichen die "
                "Browser-Werkzeuge über den Parameter frame. Lead-Bewertungen "
                "stammen aus der Quellseite und fehlen, wenn sie dort nicht "
                "belegt sind.",
        }

    def _call_tool(self, params):
        name = params.get("name")
        argumente = params.get("arguments") or {}

        if name not in TOOL_BY_NAME:
            raise ToolError(f"Unbekanntes Werkzeug: {name}")

        gruppe = group_of(name)
        if not gruppe_frei(gruppe, self.app.allowed_groups):
            titel = GROUP_BY_ID.get(gruppe, {}).get("name", gruppe)
            self.app.log(f"{name} abgelehnt — „{titel}“ ist nicht freigegeben", "warning")
            return _tool_error(
                f"Nicht freigegeben. Das Werkzeug „{name}“ gehört zur Gruppe "
                f"„{titel}“; sie ist im MCP-Reiter der App nicht angehakt.")

        self.app.log(f"Aufruf {name}({_kurz(argumente)})", "info")
        try:
            ergebnis = self.app.dispatch(name, argumente)
        except ToolError as e:
            self.app.log(f"{name}: {e}", "warning")
            return _tool_error(str(e))
        except Exception as e:
            self.app.log(f"{name} fehlgeschlagen: {e}", "error")
            return _tool_error(f"{type(e).__name__}: {e}")

        return _tool_result(ergebnis)


def _kurz(daten, grenze=90):
    text = json.dumps(daten, ensure_ascii=False)
    return text if len(text) <= grenze else text[: grenze - 1] + "…"


def _error(ident, code, message):
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


def _tool_error(text):
    return {"content": [{"type": "text", "text": text}], "isError": True}


def _tool_result(ergebnis):
    """Werkzeug-Rückgabe ins MCP-Format bringen.

    Ein Werkzeug darf liefern: einen String, ein Dict/Liste (wird als JSON
    gezeigt) oder {"__image__": base64, "__mime__": "image/png"} für Bilder.
    """
    if isinstance(ergebnis, dict) and "__image__" in ergebnis:
        inhalt = [{"type": "image",
                   "data": ergebnis["__image__"],
                   "mimeType": ergebnis.get("__mime__", "image/png")}]
        if ergebnis.get("__text__"):
            inhalt.insert(0, {"type": "text", "text": ergebnis["__text__"]})
        return {"content": inhalt}

    if isinstance(ergebnis, str):
        return {"content": [{"type": "text", "text": ergebnis}]}

    text = json.dumps(ergebnis, ensure_ascii=False, indent=2, default=str)
    antwort = {"content": [{"type": "text", "text": text}]}
    # Nur ein Objekt ist dort erlaubt. Ein `null` für Listen nahmen strenge
    # Clients übel.
    if isinstance(ergebnis, dict):
        antwort["structuredContent"] = ergebnis
    return antwort


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, adresse, handler, app):
        self.app = app
        super().__init__(adresse, handler)


class McpServer:
    """Startet und stoppt den HTTP-Server; hält Token und Freigaben."""

    def __init__(self, dispatch, log_callback=None, port=8765, token=None,
                 allowed_groups=()):
        self.dispatch = dispatch
        self._log = log_callback
        self.port = int(port)
        self.token = token or new_token()
        self.allowed_groups = set(allowed_groups or ())
        self.session_id = None
        self._server = None
        self._thread = None
        self.request_count = 0

    # -- Zustand --------------------------------------------------------

    @property
    def running(self):
        return self._server is not None

    def url(self):
        return f"http://127.0.0.1:{self.port}/mcp"

    def claude_command(self, name="reuse"):
        return (f'claude mcp add --transport http {name} {self.url()} '
                f'--header "Authorization: Bearer {self.token}"')

    def log(self, text, level="info"):
        self.request_count += 1
        if self._log:
            self._log(text, level)

    def new_session(self):
        self.session_id = secrets.token_hex(16)
        return self.session_id

    def end_session(self, ident=None):
        if ident is None or ident == self.session_id:
            self.session_id = None

    def set_allowed(self, groups):
        self.allowed_groups = set(groups or ())

    # -- Betrieb --------------------------------------------------------

    def start(self):
        """Startet den Server. Wirft OSError, wenn der Port belegt ist."""
        if self.running:
            return
        self._server = _Server(("127.0.0.1", self.port), _Handler, self)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="mcp-server", daemon=True)
        self._thread.start()
        if self._log:
            self._log(f"MCP-Server lauscht auf {self.url()}", "success")

    def stop(self):
        if not self.running:
            return
        try:
            self._server.shutdown()
            self._server.server_close()
        except Exception:
            pass
        self._server = None
        self._thread = None
        self.session_id = None
        if self._log:
            self._log("MCP-Server gestoppt", "info")


def port_frei(port):
    """Prüft, ob der Port lokal noch zu haben ist."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", int(port)))
            return True
        except OSError:
            return False
