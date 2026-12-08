"""Lokaler Webserver für die NSFW-Galerie.

Portierung des Node/Express-Servers aus dem Projekt „Content NHUB". Die
Oberfläche der Galerie ist unverändert übernommen (`nsfw_web/`) und erwartet
ihre Daten unter denselben Adressen wie zuvor — deshalb steht hier ein
richtiger HTTP-Server und nicht etwa `QWebEngineUrlSchemeHandler`: die Seite
lädt Videos mit Bereichsanfragen, und die will Chromium über HTTP stellen.

Bewusst mit der Standardbibliothek statt mit Flask & Co.: es sind ein Dutzend
Endpunkte, und ein Webframework im Installationspaket wäre für die Handvoll
Routen unverhältnismässig. `core/mcp_server.py` macht es genauso.

Sicherheit:
  * gebunden ausschliesslich an 127.0.0.1, Port wählt das Betriebssystem
  * jeder Pfad aus einer Anfrage wird aufgelöst und muss unter dem
    Galerieordner liegen — das Original hat hier `path.join` blind auf die
    Anfrage angewandt und liess damit `..` durch
  * Anfragen mit fremdem Origin werden abgewiesen (DNS-Rebinding)
"""

import json
import mimetypes
import os
import random
import re
import shutil
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .paths import bundle_dir, data_dir

# Dieselbe Liste wie im Original (server.js). Was nicht darauf steht, taucht in
# der Galerie nicht auf — auch nicht in der Zählung.
MEDIA_RE = re.compile(r"\.(jpg|jpeg|png|gif|webp|webm|mp4)$", re.IGNORECASE)
VIDEO_ENDUNGEN = (".webm", ".mp4")

# Windows kann sich seine MIME-Typen aus der Registry holen, und dort steht für
# .webm gelegentlich nichts oder etwas Falsches. Ein falscher Content-Type
# heisst: kein Bild, kein Video, kein Hinweis warum.
EIGENE_TYPEN = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".gif": "image/gif", ".webp": "image/webp",
    ".webm": "video/webm", ".mp4": "video/mp4",
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
}

# Nur diese Dateien gibt der Server aus dem Oberflächenordner heraus. Eine
# Freigabe des ganzen Ordners bräuchte niemand und wäre eine Einladung.
OBERFLAECHE = {
    "/": "index.html",
    "/index.html": "index.html",
    "/create.html": "create.html",
    "/script.js": "script.js",
    "/style.css": "style.css",
    "/create-logic.js": "create-logic.js",
}

CHUNK = 1024 * 1024          # Blockgrösse beim Ausliefern von Medien
MAX_JSON = 12 * 1024 * 1024  # Avatare kommen als data:-URL, die werden gross
MAX_AVATAR = 20 * 1024 * 1024

_ANGABE_RE = re.compile(r';\s*(?P<schluessel>[\w*-]+)\s*=\s*"(?P<wert>[^"]*)"')


def standard_galerie_pfad():
    """Der Ordner des Ursprungsprojekts, sofern es ihn auf diesem Rechner gibt.

    Nur als Vorbelegung gedacht: wer die Galerie woanders hat, trägt den Pfad
    in den Einstellungen ein. Findet sich nichts, bleibt das Feld leer und die
    Seite sagt es, statt einen erfundenen Pfad zu behaupten.
    """
    kandidat = Path.home() / "Desktop" / "Projects" / "Content NHUB" / "Galleries"
    return str(kandidat) if kandidat.is_dir() else ""


def _mime(pfad):
    endung = Path(pfad).suffix.lower()
    if endung in EIGENE_TYPEN:
        return EIGENE_TYPEN[endung]
    return mimetypes.guess_type(str(pfad))[0] or "application/octet-stream"


def _sicher_unter(wurzel, *teile):
    """Pfad unterhalb von `wurzel` auflösen — oder None, wenn er ausbricht."""
    if wurzel is None:
        return None
    try:
        wurzel = Path(wurzel).resolve()
        ziel = (wurzel / Path(*teile)).resolve()
    except (OSError, ValueError):
        return None
    if ziel != wurzel and wurzel not in ziel.parents:
        return None
    return ziel


def _text_normal(wert):
    return str(wert or "").lower().strip()


def _entschluesseln(wert):
    try:
        return urllib.parse.unquote(str(wert or ""))
    except Exception:
        return str(wert or "")


def _todo_passt_zu_ordner(todo, ordner):
    """Gehört dieser Link-Eintrag zu einem Ordner, den es jetzt gibt?

    Übernommen aus server.js: nach einem Upload verschwindet der Eintrag von
    der Merkliste, weil das, was man sich vormerken wollte, nun da ist.
    """
    ordner = _text_normal(ordner)
    if not ordner:
        return False
    text = _text_normal(todo.get("text"))
    beschreibung = _text_normal(todo.get("description"))
    entschluesselt = _text_normal(_entschluesseln(todo.get("text")))
    return ordner in text or ordner in beschreibung or ordner in entschluesselt


def _kopf_deuten(kopf):
    """Feldname und Dateiname aus den Kopfzeilen eines Formularteils lesen."""
    name = dateiname = ""
    for zeile in kopf.split("\r\n"):
        if not zeile.lower().startswith("content-disposition:"):
            continue
        for treffer in _ANGABE_RE.finditer(zeile):
            schluessel = treffer.group("schluessel").lower()
            if schluessel == "name":
                name = treffer.group("wert")
            elif schluessel == "filename":
                dateiname = treffer.group("wert")
    return name, dateiname


class _MultipartLeser:
    """Liest einen `multipart/form-data`-Körper stückweise aus dem Netz.

    Nicht mit `email.parser`: der will den ganzen Körper als ein einziges
    Bytes-Objekt. Wer dreissig Videos auf einmal fallen lässt, hätte die
    dann alle gleichzeitig im Arbeitsspeicher — hier fliessen sie in Blöcken
    direkt in die Zieldatei.
    """

    BLOCK = 64 * 1024

    def __init__(self, strom, boundary, länge):
        self.strom = strom
        self.trenner = b"\r\n--" + boundary
        self.übrig = int(länge)
        # Der allererste Trenner steht am Anfang des Körpers und hat kein
        # CRLF davor. Eines voranzustellen macht ihn den übrigen gleich.
        self.puffer = b"\r\n"
        self.ende = False

    def _nachfuellen(self):
        if self.übrig <= 0:
            return False
        block = self.strom.read(min(self.BLOCK, self.übrig))
        if not block:
            self.übrig = 0
            return False
        self.übrig -= len(block)
        self.puffer += block
        return True

    def _bloecke(self):
        """Nutzdaten bis zum nächsten Trenner, blockweise."""
        while True:
            stelle = self.puffer.find(self.trenner)
            if stelle >= 0:
                yield self.puffer[:stelle]
                self.puffer = self.puffer[stelle + len(self.trenner):]
                return
            # Der Trenner kann über die Blockgrenze reichen: so viel
            # zurückbehalten, wie sein Anfang lang sein könnte.
            behalten = len(self.trenner) - 1
            if len(self.puffer) > behalten:
                yield self.puffer[:-behalten]
                self.puffer = self.puffer[-behalten:]
            if not self._nachfuellen():
                yield self.puffer
                self.puffer = b""
                self.ende = True
                return

    def teile(self):
        """(feldname, dateiname, blockfolge) je Formularteil.

        Die Blockfolge muss vollständig ausgelesen werden, bevor der nächste
        Teil geholt wird — es ist derselbe Datenstrom.
        """
        for _ in self._bloecke():
            pass  # Vorspann vor dem ersten Trenner verwerfen
        while not self.ende:
            while len(self.puffer) < 2 and self._nachfuellen():
                pass
            if self.puffer[:2] == b"--":
                return                      # Schlusstrenner
            while b"\r\n\r\n" not in self.puffer and self._nachfuellen():
                pass
            trennung = self.puffer.find(b"\r\n\r\n")
            if trennung < 0:
                return
            kopf = self.puffer[:trennung].decode("utf-8", "replace")
            self.puffer = self.puffer[trennung + 4:]
            name, dateiname = _kopf_deuten(kopf)
            yield name, dateiname, self._bloecke()


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, adresse, handler, dienst):
        self.dienst = dienst
        super().__init__(adresse, handler)

    def handle_error(self, request, client_address):
        """Abgebrochene Verbindungen sind hier der Normalfall, kein Fehler.

        Chromium öffnet Verbindungen auf Vorrat und schliesst sie ungenutzt,
        und beim Spulen in einem Video bricht es die laufende Bereichsanfrage
        mitten im Satz ab. `socketserver` würde für jeden dieser Fälle einen
        Traceback auf die Konsole schreiben — bei einem Ordner mit dreihundert
        Kacheln wäre das eine Wand aus Meldungen über nichts.
        """
        fehler = sys.exc_info()[1]
        if isinstance(fehler, (ConnectionError, TimeoutError)):
            return
        self.dienst.log(f"NSFW-Server: {fehler}", "warning")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "reuse-nsfw/1.0"

    def log_message(self, *_args):
        """Konsolenausgabe unterdrücken — jede Kachel wäre sonst eine Zeile."""

    @property
    def dienst(self):
        return self.server.dienst

    # -- Antworten ------------------------------------------------------

    def _senden(self, code, körper=b"", typ="application/json", kopf=None):
        if isinstance(körper, str):
            körper = körper.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(körper)))
        for schluessel, wert in (kopf or {}).items():
            self.send_header(schluessel, wert)
        self.end_headers()
        if körper and self.command != "HEAD":
            self.wfile.write(körper)

    def _json(self, daten, code=200):
        self._senden(code, json.dumps(daten, ensure_ascii=False).encode("utf-8"))

    def _fehler(self, code, text):
        self._senden(code, json.dumps({"error": text}).encode("utf-8"))

    # -- Anfragen entgegennehmen -----------------------------------------

    def _lokal(self):
        """Fremde Herkunft abweisen — die Seite ruft sich immer selbst auf."""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        return origin.startswith("http://127.0.0.1") or origin.startswith("http://localhost")

    def _körper(self, grenze=MAX_JSON):
        länge = int(self.headers.get("Content-Length") or 0)
        if länge <= 0:
            return b""
        if länge > grenze:
            raise ValueError("Anfrage zu gross")
        return self.rfile.read(länge)

    def _json_körper(self):
        roh = self._körper()
        if not roh:
            return {}
        try:
            daten = json.loads(roh.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ValueError("Ungültiges JSON")
        return daten if isinstance(daten, dict) else {}

    def _zerlegen(self):
        teile = urllib.parse.urlsplit(self.path)
        return teile.path, urllib.parse.parse_qs(teile.query)

    def do_GET(self):
        self._verteilen("GET")

    def do_HEAD(self):
        self._verteilen("GET")

    def do_POST(self):
        self._verteilen("POST")

    def do_PUT(self):
        self._verteilen("PUT")

    def do_DELETE(self):
        self._verteilen("DELETE")

    def _verteilen(self, methode):
        pfad, abfrage = self._zerlegen()
        if not self._lokal():
            return self._fehler(403, "Fremder Origin abgewiesen")
        try:
            self._route(methode, urllib.parse.unquote(pfad), abfrage)
        except ValueError as e:
            self._fehler(400, str(e))
        except BrokenPipeError:
            # Chromium bricht Videoanfragen beim Spulen laufend ab. Das ist
            # der Normalfall, kein Fehler.
            pass
        except ConnectionResetError:
            pass
        except OSError as e:
            if getattr(e, "winerror", None) in (10053, 10054):
                return
            self.dienst.log(f"NSFW-Server: {e}", "warning")
            try:
                self._fehler(500, str(e))
            except OSError:
                pass
        except Exception as e:  # noqa: BLE001 — der Thread darf nicht sterben
            self.dienst.log(f"NSFW-Server: {e}", "error")
            try:
                self._fehler(500, str(e))
            except OSError:
                pass

    def _route(self, methode, pfad, abfrage):
        if pfad.startswith("/Galleries/"):
            if methode != "GET":
                return self._fehler(405, "Nur GET")
            return self._medium_ausliefern(pfad[len("/Galleries/"):])

        if pfad == "/api/folders":
            if methode == "GET":
                return self._ordner_liste()
            return self._fehler(405, "Nur GET")

        if pfad == "/api/folders/rename":
            if methode == "POST":
                return self._ordner_umbenennen()
            return self._fehler(405, "Nur POST")

        if pfad.startswith("/api/folders/"):
            name = pfad[len("/api/folders/"):]
            if methode == "GET":
                return self._ordner_inhalt(name)
            if methode == "DELETE":
                return self._ordner_loeschen(name)
            return self._fehler(405, "Nicht erlaubt")

        if pfad == "/api/upload" and methode == "POST":
            return self._hochladen()

        if pfad == "/api/media" and methode == "DELETE":
            return self._medium_loeschen()

        if pfad == "/api/todos":
            if methode == "GET":
                return self._todos_lesen()
            if methode == "POST":
                return self._todo_anlegen()
            return self._fehler(405, "Nicht erlaubt")

        if pfad == "/api/todos/reorder" and methode == "POST":
            return self._todos_sortieren()

        if pfad.startswith("/api/todos/"):
            kennung = pfad[len("/api/todos/"):]
            if methode == "PUT":
                return self._todo_aendern(kennung)
            if methode == "DELETE":
                return self._todo_loeschen(kennung)
            return self._fehler(405, "Nicht erlaubt")

        if pfad == "/api/info" and methode == "GET":
            # Damit die Anlegen-Seite sagen kann, wohin der Ordner wirklich
            # geht, statt „C:\\…\\Galleries" zu raten wie im Original.
            return self._json({"galleryPath": str(self.dienst.gallery_root or "")})

        if pfad == "/api/proxy" and methode == "GET":
            return self._bild_holen(abfrage.get("url", [""])[0])

        if methode == "GET" and pfad in OBERFLAECHE:
            return self._oberflaeche(OBERFLAECHE[pfad])

        self._fehler(404, "Unbekannter Pfad")

    # -- Oberfläche und Medien -------------------------------------------

    def _oberflaeche(self, dateiname):
        datei = self.dienst.web_root / dateiname
        if not datei.is_file():
            return self._fehler(404, f"{dateiname} fehlt")
        inhalt = datei.read_bytes()
        self._senden(200, inhalt, _mime(datei), {"Cache-Control": "no-cache"})

    def _medium_ausliefern(self, rel):
        datei = _sicher_unter(self.dienst.gallery_root, rel)
        if datei is None or not datei.is_file():
            return self._fehler(404, "Datei nicht gefunden")

        gesamt = datei.stat().st_size
        typ = _mime(datei)
        kopf = {"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=3600"}

        bereich = self._bereich_lesen(self.headers.get("Range"), gesamt)
        if bereich == "ungueltig":
            self._senden(416, b"", typ, {**kopf, "Content-Range": f"bytes */{gesamt}"})
            return

        if bereich is None:
            von, bis, code = 0, gesamt - 1, 200
        else:
            von, bis = bereich
            code = 206
            kopf["Content-Range"] = f"bytes {von}-{bis}/{gesamt}"

        länge = bis - von + 1
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(länge))
        for schluessel, wert in kopf.items():
            self.send_header(schluessel, wert)
        self.end_headers()
        if self.command == "HEAD":
            return

        with open(datei, "rb") as f:
            f.seek(von)
            übrig = länge
            while übrig > 0:
                block = f.read(min(CHUNK, übrig))
                if not block:
                    break
                self.wfile.write(block)
                übrig -= len(block)

    @staticmethod
    def _bereich_lesen(kopfzeile, gesamt):
        """`Range`-Kopfzeile auswerten. None = alles, "ungueltig" = 416."""
        if not kopfzeile or not kopfzeile.startswith("bytes=") or gesamt == 0:
            return None
        spanne = kopfzeile[6:].split(",")[0].strip()
        try:
            if spanne.startswith("-"):
                länge = int(spanne[1:])
                if länge <= 0:
                    return "ungueltig"
                von = max(0, gesamt - länge)
                bis = gesamt - 1
            else:
                anfang, _, ende = spanne.partition("-")
                von = int(anfang)
                bis = int(ende) if ende else gesamt - 1
        except ValueError:
            return "ungueltig"
        bis = min(bis, gesamt - 1)
        if von > bis or von >= gesamt:
            return "ungueltig"
        return von, bis

    # -- Ordner ----------------------------------------------------------

    def _ordner_liste(self):
        wurzel = self.dienst.gallery_root
        if wurzel is None or not wurzel.is_dir():
            return self._fehler(404, "Galerieordner nicht gefunden")

        ordner = []
        with os.scandir(wurzel) as eintraege:
            for eintrag in sorted(eintraege, key=lambda e: e.name):
                if not eintrag.is_dir():
                    continue
                try:
                    medien = [d.name for d in os.scandir(eintrag.path)
                              if d.is_file() and MEDIA_RE.search(d.name)]
                except OSError:
                    medien = []
                vorschau = None
                if medien:
                    gewaehlt = random.choice(medien)
                    vorschau = (f"/Galleries/{urllib.parse.quote(eintrag.name)}"
                                f"/{urllib.parse.quote(gewaehlt)}")
                ordner.append({
                    "name": eintrag.name,
                    "count": len(medien),
                    "preview": vorschau,
                    "isPreviewVideo": bool(vorschau) and vorschau.lower().endswith(VIDEO_ENDUNGEN),
                })
        self._json(ordner)

    def _ordner_inhalt(self, name):
        ordner = _sicher_unter(self.dienst.gallery_root, name)
        if ordner is None or not ordner.is_dir():
            return self._fehler(404, "Ordner nicht gefunden")
        medien = sorted(d.name for d in os.scandir(ordner)
                        if d.is_file() and MEDIA_RE.search(d.name))
        self._json({
            "name": name,
            "images": [f"/Galleries/{urllib.parse.quote(name)}/{urllib.parse.quote(m)}"
                       for m in medien],
        })

    def _ordner_umbenennen(self):
        daten = self._json_körper()
        alt_name = str(daten.get("oldName") or "").strip()
        neu_name = str(daten.get("newName") or "").strip()
        if not alt_name or not neu_name:
            return self._fehler(400, "Alter und neuer Name nötig")

        alt = _sicher_unter(self.dienst.gallery_root, alt_name)
        neu = _sicher_unter(self.dienst.gallery_root, neu_name)
        if alt is None or neu is None:
            return self._fehler(403, "Pfad ausserhalb der Galerie")
        if not alt.is_dir():
            return self._fehler(404, "Ordner nicht gefunden")
        if neu.exists():
            return self._fehler(400, "Zielordner gibt es schon")
        alt.rename(neu)
        self._json({"success": True})

    def _ordner_loeschen(self, name):
        ordner = _sicher_unter(self.dienst.gallery_root, name)
        if ordner is None or not ordner.is_dir():
            return self._fehler(404, "Ordner nicht gefunden")
        if ordner == Path(self.dienst.gallery_root).resolve():
            return self._fehler(400, "Die Galeriewurzel bleibt stehen")
        shutil.rmtree(ordner)
        self._json({"success": True})

    def _medium_loeschen(self):
        daten = self._json_körper()
        quelle = str(daten.get("src") or "")
        if not quelle:
            return self._fehler(400, "Pfad nötig")
        rel = urllib.parse.unquote(quelle.lstrip("/"))
        if rel.lower().startswith("galleries/"):
            rel = rel[len("galleries/"):]
        datei = _sicher_unter(self.dienst.gallery_root, rel)
        if datei is None:
            return self._fehler(403, "Pfad ausserhalb der Galerie")
        if not datei.is_file():
            return self._fehler(404, "Datei nicht gefunden")
        datei.unlink()
        self._json({"success": True})

    # -- Hochladen -------------------------------------------------------

    def _hochladen(self):
        typ = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in typ.lower():
            return self._fehler(400, "multipart/form-data erwartet")
        treffer = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', typ, re.IGNORECASE)
        if not treffer:
            return self._fehler(400, "Trennzeichen fehlt")
        boundary = (treffer.group(1) or treffer.group(2)).strip().encode("utf-8")

        länge = int(self.headers.get("Content-Length") or 0)
        if länge <= 0:
            return self._fehler(400, "Leerer Upload")

        leser = _MultipartLeser(self.rfile, boundary, länge)
        # Das Feld mit dem Ordnernamen kommt vor den Dateien (so bauen beide
        # Oberflächen das Formular). Träfe es doch einmal später ein, landen
        # die Dateien in „Unorganized" — dieselbe Notlösung wie im Original.
        ordner_name = ""
        ziel = None
        anzahl = 0
        stempel = int(time.time() * 1000)

        for name, dateiname, bloecke in leser.teile():
            if name == "folderName":
                ordner_name = b"".join(bloecke).decode("utf-8", "replace").strip()
                continue
            if name != "images" or not dateiname:
                for _ in bloecke:
                    pass          # Datenstrom trotzdem leerlesen
                continue

            if ziel is None:
                ziel = _sicher_unter(self.dienst.gallery_root, ordner_name or "Unorganized")
                if ziel is None:
                    return self._fehler(403, "Pfad ausserhalb der Galerie")
                ziel.mkdir(parents=True, exist_ok=True)

            # Derselbe Namensbau wie im Original: die Millisekunden vorne sind
            # es, woran die Sortierung „Neueste zuerst" das Alter erkennt.
            sauber = os.path.basename(dateiname.replace("\\", "/")).lstrip(".") or "datei"
            with open(ziel / f"{stempel + anzahl}-{sauber}", "wb") as f:
                for block in bloecke:
                    f.write(block)
            anzahl += 1

        entfernt = self.dienst.todos_aufraeumen(ordner_name)
        self.dienst.log(f"Galerie: {anzahl} Dateien nach „{ordner_name or 'Unorganized'}"
                        f"“ gelegt", "info")
        self._json({
            "message": "Files uploaded successfully",
            "folder": ordner_name,
            "removedTodoCount": entfernt,
        })

    # -- Link-Ablage -----------------------------------------------------

    def _todos_lesen(self):
        todos = self.dienst.todos_laden()
        todos.sort(key=lambda t: t.get("rank") or 0, reverse=True)
        self._json(todos)

    def _todo_anlegen(self):
        daten = self._json_körper()
        text = str(daten.get("text") or "").strip()
        if not text:
            return self._fehler(400, "Text ist nötig")
        try:
            rang = int(daten.get("rank") or 0)
        except (TypeError, ValueError):
            rang = 0
        neu = {
            "id": int(time.time() * 1000),
            "text": text,
            "description": str(daten.get("description") or ""),
            "rank": rang,
            "completed": False,
        }
        with self.dienst.todo_sperre:
            todos = self.dienst.todos_laden()
            # Zwei Einträge in derselben Millisekunde teilten sich sonst die
            # Kennung, und das Bearbeiten träfe beide.
            vergeben = {t.get("id") for t in todos}
            while neu["id"] in vergeben:
                neu["id"] += 1
            todos.append(neu)
            self.dienst.todos_speichern(todos)
        self._json(neu)

    def _todo_aendern(self, kennung):
        try:
            kennung = int(kennung)
        except ValueError:
            return self._fehler(400, "Ungültige Kennung")
        daten = self._json_körper()
        if "text" in daten and not str(daten["text"]).strip():
            return self._fehler(400, "Text darf nicht leer sein")

        with self.dienst.todo_sperre:
            todos = self.dienst.todos_laden()
            treffer = next((t for t in todos if t.get("id") == kennung), None)
            if treffer is None:
                return self._fehler(404, "Eintrag nicht gefunden")
            if "text" in daten:
                treffer["text"] = str(daten["text"]).strip()
            if "description" in daten:
                treffer["description"] = str(daten["description"]).strip()
            if "avatar" in daten:
                bild = str(daten["avatar"] or "")
                if bild:
                    treffer["avatar"] = bild
                else:
                    treffer.pop("avatar", None)
            self.dienst.todos_speichern(todos)
        self._json(treffer)

    def _todo_loeschen(self, kennung):
        try:
            kennung = int(kennung)
        except ValueError:
            return self._fehler(400, "Ungültige Kennung")
        with self.dienst.todo_sperre:
            todos = self.dienst.todos_laden()
            self.dienst.todos_speichern([t for t in todos if t.get("id") != kennung])
        self._json({"success": True})

    def _todos_sortieren(self):
        daten = self._körper()
        try:
            nutzlast = json.loads(daten.decode("utf-8")) if daten else {}
        except (ValueError, UnicodeDecodeError):
            return self._fehler(400, "Ungültiges JSON")
        todos = nutzlast.get("todos") if isinstance(nutzlast, dict) else None
        if not isinstance(todos, list):
            return self._fehler(400, "Liste von Einträgen nötig")
        with self.dienst.todo_sperre:
            self.dienst.todos_speichern(todos)
        self._json({"success": True})

    # -- Avatarbilder ----------------------------------------------------

    def _bild_holen(self, adresse):
        """Bild über den eigenen Server holen.

        Der Avatar-Zuschneider zeichnet das Bild auf ein Canvas und liest es
        wieder aus. Käme es direkt von einem fremden Server, wäre das Canvas
        „tainted" und `toDataURL` verboten. Deshalb dieser Umweg — und nur
        dafür: alles ausser Bildern wird abgewiesen.
        """
        if not adresse:
            return self._fehler(400, "Adresse fehlt")
        ziel = urllib.parse.urlsplit(adresse)
        if ziel.scheme not in ("http", "https"):
            return self._fehler(400, "Nur http und https")

        try:
            import requests
        except ImportError:
            return self._fehler(500, "requests fehlt")

        try:
            antwort = requests.get(
                adresse, timeout=15, stream=True,
                headers={"User-Agent": "Mozilla/5.0", "Accept": "image/*,*/*;q=0.8"})
        except Exception as e:  # noqa: BLE001 — jeder Netzfehler ist derselbe Fall
            return self._fehler(502, f"Bild nicht ladbar: {e}")

        with antwort:
            typ = (antwort.headers.get("Content-Type") or "").split(";")[0].strip()
            if not typ.startswith("image/"):
                return self._fehler(400, "Das ist kein Bild")
            inhalt = b""
            for block in antwort.iter_content(64 * 1024):
                inhalt += block
                if len(inhalt) > MAX_AVATAR:
                    return self._fehler(413, "Bild zu gross")
        self._senden(200, inhalt, typ, {"Cache-Control": "no-store"})


class NsfwServer:
    """Startet und stoppt den Galerieserver und kennt die beteiligten Pfade."""

    def __init__(self, gallery_root=None, log_callback=None):
        self._log = log_callback
        self.web_root = Path(bundle_dir()) / "nsfw_web"
        self.gallery_root = None
        self.todos_file = None
        self.todo_sperre = threading.RLock()
        self._server = None
        self._thread = None
        self.set_gallery_root(gallery_root)

    # -- Zustand ---------------------------------------------------------

    @property
    def running(self):
        return self._server is not None

    @property
    def port(self):
        return self._server.server_address[1] if self._server else 0

    def url(self):
        return f"http://127.0.0.1:{self.port}/" if self.running else ""

    def log(self, text, stufe="info"):
        if self._log:
            self._log(text, stufe)

    def set_gallery_root(self, pfad):
        """Galerieordner setzen und die Link-Ablage daneben suchen.

        `todos.json` liegt im Ursprungsprojekt neben `Galleries/`. Diesen Ort
        beizubehalten heisst: die Merkliste bleibt bei ihren Inhalten, und wer
        die Originalanwendung noch startet, sieht dieselben Einträge.
        """
        self.gallery_root = Path(pfad).resolve() if pfad else None
        if self.gallery_root is None:
            self.todos_file = None
            return
        neben = self.gallery_root.parent / "todos.json"
        try:
            if not neben.exists():
                neben.write_text("[]", encoding="utf-8")
            self.todos_file = neben
        except OSError:
            # Schreibgeschützter Ordner (etwa eine Netzfreigabe): dann liegt
            # die Merkliste eben bei den übrigen Daten der App.
            self.todos_file = Path(data_dir()) / "nsfw_todos.json"
            self.log("Link-Ablage liegt neben den App-Daten — der Galerieordner "
                     "ist schreibgeschützt", "warning")

    def bereit(self):
        """Stimmen Galerieordner und mitgelieferte Oberfläche?"""
        return bool(self.gallery_root and self.gallery_root.is_dir()
                    and (self.web_root / "index.html").is_file())

    # -- Link-Ablage -----------------------------------------------------

    def todos_laden(self):
        if not self.todos_file or not self.todos_file.exists():
            return []
        try:
            daten = json.loads(self.todos_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return daten if isinstance(daten, list) else []

    def todos_speichern(self, todos):
        if not self.todos_file:
            return
        # Erst daneben schreiben, dann umlegen: ein Absturz mittendrin darf
        # nicht die halbe Merkliste hinterlassen.
        temp = self.todos_file.with_suffix(".json.tmp")
        temp.write_text(json.dumps(todos, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, self.todos_file)

    def todos_aufraeumen(self, ordner_name):
        """Vorgemerkte Links entfernen, deren Inhalt jetzt im Ordner liegt."""
        with self.todo_sperre:
            todos = self.todos_laden()
            bleiben = [t for t in todos if not _todo_passt_zu_ordner(t, ordner_name)]
            entfernt = len(todos) - len(bleiben)
            if entfernt:
                self.todos_speichern(bleiben)
        return entfernt

    # -- Betrieb ---------------------------------------------------------

    def start(self, bevorzugt=0):
        """Server starten, möglichst auf dem Port vom letzten Mal.

        Der Port bestimmt die Herkunft der Seite, und an der hängt ihr
        `localStorage` — also der „Panic"-Schalter. Ein jedes Mal anderer Port
        hiesse: bei jedem Start wieder von vorn. Ist der gemerkte Port belegt,
        sucht das Betriebssystem einen freien; dann geht der gemerkte Zustand
        einmalig verloren, was allemal besser ist als ein Reiter, der nicht
        aufgeht. Feste 3002 wie im Ursprungsprojekt wären dafür der falsche
        Weg — beide sollen gleichzeitig laufen können.
        """
        if self.running:
            return
        try:
            server = _Server(("127.0.0.1", int(bevorzugt or 0)), _Handler, self)
        except OSError:
            self.log(f"Port {bevorzugt} ist belegt — die Galerie nimmt einen anderen "
                     "und vergisst dabei den Zustand des Panic-Schalters", "warning")
            server = _Server(("127.0.0.1", 0), _Handler, self)
        # Erst zuweisen, wenn wirklich einer steht: `running` darf nie True
        # sagen, während `serve_forever` noch gar nicht läuft.
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever, name="nsfw-server", daemon=True)
        self._thread.start()
        self.log(f"Galerieserver lauscht auf {self.url()}", "success")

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
        self.log("Galerieserver gestoppt", "info")
