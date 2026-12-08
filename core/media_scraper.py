"""Universeller Medien-Scraper (Bilder, GIFs, Videos)."""

import base64
import binascii
import fnmatch
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qsl, urljoin, urlparse, urlunparse

import requests

# Optional: HTTP-Abrufe mit dem Verbindungs-Fingerabdruck eines echten Chrome
# (TLS-Handshake, HTTP/2, Header-Reihenfolge). Fehlt das Paket, läuft alles
# wie bisher über requests.
try:
    from curl_cffi import requests as chrome_http
    from curl_cffi.requests import exceptions as _chrome_fehler
except Exception:                       # nicht installiert oder kaputt
    chrome_http = None
    _ZEIT_FEHLER = (requests.Timeout,)
    _VERBINDUNGS_FEHLER = (requests.ConnectionError,)
else:
    _ZEIT_FEHLER = (requests.Timeout, _chrome_fehler.Timeout)
    _VERBINDUNGS_FEHLER = (requests.ConnectionError, _chrome_fehler.ConnectionError)

from . import (blocklists, dubletten, helfer, keksglas, medientypen, prozesse,
               proxy_relay, suppe, tempo)
from .paths import profil_dir
# Die Endungstabellen stehen jetzt in `medientypen` — dort, wo auch die
# Kopfzeilen und die Signaturen ausgewertet werden.
from .medientypen import IMAGE_EXTS, SVG_EXTS, VIDEO_EXTS  # noqa: F401  (öffentliche Namen)

# So viele Seiten werden gleichzeitig *ausgewertet* — unabhängig davon, wie
# viele gleichzeitig geladen werden.
#
# Der Unterschied liegt darin, was ein Thread dabei mit dem Interpreter macht.
# Eine Seite zu laden heisst warten auf das Netz: dabei gibt der Thread den
# Interpreter frei, und der Zeichen-Thread kommt dazwischen. Eine Seite
# auszuwerten ist dagegen Rechenarbeit — der Baum entsteht Knoten für Knoten —
# und dabei hält der Thread den Interpreter fest. Genug solcher Threads, und
# der Zeichen-Thread findet keine Lücke mehr.
#
# Wie schwer das wiegt, hängt am Parser: siehe `suppe.py`. Mit `lxml` liegt der
# grösste Teil dieser Arbeit in C und gibt den Interpreter frei, mit dem
# Rückfallparser `html.parser` nicht. Die Schleuse hier bleibt trotzdem — sie
# ist der Deckel für den Fall, dass `lxml` fehlt.
#
# Wie gross das Problem ist, hängt vollständig an der Grösse der Seiten.
# Gemessen wurde beides:
#
#   * **Übliche Seiten** (rund 60 KB, 14 ms Auswertung). Hier ist das Netz der
#     Engpass, nicht die Rechnung. Ein echter Scan über zwei Ebenen wartete mit
#     zwölf Threads nie länger als 25 ms auf seinen Zug — die Schleuse ändert
#     daran nichts und kostet auch nichts (2091 gegen 2158 Treffer in zehn
#     Sekunden, also gleich schnell).
#   * **Schwere Seiten** (mehrere hundert KB, 35 ms und mehr). Dort kippt es:
#     mit zwölf gleichzeitigen Auswertungen wartete der Zeichen-Thread bis zu
#     einer Sekunde, mit zweien noch 166 ms.
#
# Die Schleuse ist deshalb keine Antwort auf einen gemessenen Alltagsfall,
# sondern ein Deckel auf den schlechtesten: sie kostet nichts, wo das Netz
# ohnehin bremst, und verhindert das Einfrieren dort, wo es die Rechnung tut.
# Zwei reicht rechnerisch für rund 70 Seiten je Sekunde und bremst das Laden
# damit nicht. Gedrosselt wird nur der Teil, der wirklich rechnet.
AUSWERTUNGEN_GLEICHZEITIG = 2

# Verbindungs-Pool der HTTP-Sitzung: so viele Wirte (Seite, CDNs, Player-
# Domains) behält sie im Griff, und je Wirt so viele offene Verbindungen.
# Muss über der höchsten Thread-Zahl liegen, sonst werden Verbindungen nach
# jedem Abruf verworfen und neu aufgebaut.
VERBINDUNGEN_WIRTE = 32
VERBINDUNGEN_JE_WIRT = 64

IMG_DATA_ATTRS = [
    "src", "srcset", "data-src", "data-lazy-src", "data-original", "data-lazy",
    "data-srcset", "data-img", "data-full-url", "data-highres",
    "data-zoom-image", "data-actualsrc", "poster",
]

VIDEO_DATA_ATTRS = [
    "src", "data-src", "data-video", "data-video-src", "data-mp4",
    "data-webm", "data-file", "data-url", "data-video-url", "data-source",
]

# --- Eingebettete Player -----------------------------------------------------
#
# Viele Seiten tragen ihr Video nicht selbst, sondern binden den Player eines
# anderen Servers per `<iframe>` ein. Im Quelltext steht dann kein einziges
# Video, nur der Rahmen — und was der Browser darin aufbaut, liefern weder
# `page_source` noch ein HTTP-Abruf mit. Auf einer getesteten Seite waren das zehn
# Rahmen und null Treffer. Der Rahmen selbst ist aber eine Videoseite: als
# „Seite" geführt, löst yt-dlp ihn beim Ansehen oder Laden auf (siehe
# `adresse_aufloesen`).
#
# Nicht jeder Rahmen ist ein Player — Werbung, Karten, Kommentare und Knöpfe
# zum Teilen kommen ebenso als `<iframe>`. Genommen wird, was sich als Player
# ausweist: durch die Erlaubnis zum Vollbild, die ein Player braucht und ein
# Werbebanner nicht, oder durch einen Pfad wie `/embed/…`, `/player/…`, `/e/…`.
RAHMEN_ATTRS = ("src", "data-src", "data-lazy-src")
_PLAYER_PFAD = re.compile(
    r"/(?:embed\w*|player\w*|video|videos|watch|e|v)(?:[/._-]|$)", re.IGNORECASE)
_KEIN_PLAYER = re.compile(
    r"recaptcha|disqus|doubleclick|googlesyndication|googletagmanager|"
    r"google\.[a-z.]+/maps|platform\.twitter|instagram\.com|"
    r"facebook\.com/plugins/(?!video)|spotify\.com|soundcloud\.com",
    re.IGNORECASE)


def ist_player_rahmen(rahmen, adresse):
    """Ist dieses `<iframe>` ein eingebetteter Videoplayer?"""
    if _KEIN_PLAYER.search(adresse):
        return False
    vollbild = (any(rahmen.has_attr(a) for a in
                    ("allowfullscreen", "webkitallowfullscreen", "mozallowfullscreen"))
                or "fullscreen" in str(rahmen.get("allow") or "").lower())
    return vollbild or bool(_PLAYER_PFAD.search(urlparse(adresse).path))


# --- Videokarten in Verzeichnissen -------------------------------------------
#
# Verzeichnisseiten (Video-Aggregatoren) haben gar keinen eigenen Player. Jede
# Kachel ist ein Vorschaubild samt Laufzeit, verlinkt über eine Weiterleitung
# `/out/?l=…` auf das Portal, das das Video wirklich trägt. Im Quelltext steht
# damit kein `<video>`, kein Rahmen, kein JSON — der Scan fand nur die
# Vorschaubilder, und mit Tiefe 2 landete er an der Weiterleitung, die ein
# Skript ohne Browser nicht besteht.
#
# Die Kachel verrät sich aber: ein Link, der ein Bild *und* eine Laufzeit wie
# `14:16` enthält, führt auf ein Video. Steckt im Link die eigentliche Adresse
# (als Parameter, gern base64-verpackt), wird direkt die genommen — die
# Weiterleitung selbst braucht dann niemand mehr aufzurufen. Das Ziel ist eine
# Videoseite und wird als „Seite" geführt; yt-dlp löst sie auf.
#
# Nur Ziele auf *fremden* Domains: eine Kachel, die auf der eigenen Seite
# bleibt, wird ab Tiefe 2 ohnehin besucht, und ihr `<video>` dort ist der
# bessere Treffer als die Seite davor.
_LAUFZEIT = re.compile(r"(?<![\d:])(?:\d{1,2}:)?\d{1,2}:\d{2}(?![\d:])")
_ADRESSE_ROH = re.compile(rb"https?://[\x21-\x7e]+")


def _adresse_aus_bytes(daten):
    """Die erste Adresse in entpackten Bytes — oder None.

    Die Verpackung ist oft MessagePack: vor der Zeichenkette steht ihre
    Länge, dahinter geht es ohne Trennzeichen weiter. Wo die Länge lesbar ist,
    gilt sie; sonst endet die Adresse am ersten nicht druckbaren Zeichen.
    """
    stelle = daten.find(b"http")
    if stelle < 0:
        return None
    laenge = None
    if stelle >= 2 and daten[stelle - 2] == 0xD9:
        laenge = daten[stelle - 1]
    elif stelle >= 3 and daten[stelle - 3] == 0xDA:
        laenge = int.from_bytes(daten[stelle - 2:stelle], "big")
    elif stelle >= 1 and 0xA0 <= daten[stelle - 1] <= 0xBF:
        laenge = daten[stelle - 1] & 0x1F
    if laenge:
        roh = daten[stelle:stelle + laenge]
    else:
        treffer = _ADRESSE_ROH.match(daten, stelle)
        roh = treffer.group(0) if treffer else b""
    try:
        adresse = roh.decode("ascii")
    except UnicodeDecodeError:
        return None
    teile = urlparse(adresse)
    return adresse if teile.scheme in ("http", "https") and "." in teile.netloc else None


def weiterleitungs_ziel(adresse):
    """Die Adresse, die in einem Weiterleitungslink steckt — oder None.

    Offen (`?url=https://…`) oder base64-verpackt (`?l=3AASCc4…`).
    """
    for _name, wert in parse_qsl(urlparse(adresse).query):
        wert = wert.strip()
        if wert.startswith(("http://", "https://")):
            return wert
        if len(wert) < 16:
            continue
        for dekoder in (base64.urlsafe_b64decode, base64.b64decode):
            try:
                daten = dekoder(wert + "=" * (-len(wert) % 4))
            except (ValueError, binascii.Error):
                continue
            ziel = _adresse_aus_bytes(daten)
            if ziel:
                return ziel
    return None


def ist_videokarte(link):
    """Ist dieser `<a>` die Kachel eines Videos: Vorschaubild und Laufzeit?"""
    if link.find("img") is None:
        return False
    return bool(_LAUFZEIT.search(link.get_text(" ", strip=True)))


# --- Adressen aus dem JavaScript einer Seite ---------------------------------
#
# Zwei Sorten von Schlüsseln, und sie sind unterschiedlich viel wert:
#
#   * **Benannt.** `videoUrl`, `imageUrl`, `mp4` — der Schlüssel sagt selbst,
#     was dahintersteht. Eine Adresse ohne Endung darf hier durch: Bilddienste
#     liefern unter `/i/a8f3c2` aus, und das ist trotzdem ein Bild.
#   * **Vage.** `url`, `src`, `file`, `source` — die stehen in jedem zweiten
#     JSON-Schnipsel einer Seite, meist an einer Programmschnittstelle:
#     `{"url": "/api/ads_batch"}`, `{"src": "/player/hls"}`. Als Video geführt
#     ergab das Zeilen namens `ads_batch` und `hls`, die weder eine Vorschau
#     zeigen noch sich abspielen lassen — es sind schlicht keine Mediendateien.
#     Von diesen Schlüsseln wird deshalb nur übernommen, was seine Art auch
#     belegen kann, also eine bekannte Medien-Endung trägt.
#
# Benannte Schlüssel gelten auch ohne Anführungszeichen. Ein Player wird selten
# mit JSON gefüttert, sondern mit einem Objekt im Skript — `video_url: '…'`.
# So steht es bei jedem KVS-Player (kt_player), und auf einer getesteten Seite war das
# die einzige Stelle, an der das Video überhaupt stand: der Scan fand die
# Werbeclips der Seite, das eigentliche Video nicht. Davor darf kein Teil eines
# längeren Namens stehen, sonst wäre `preview_url` ein `url`. Die vagen
# Schlüssel bleiben bei Anführungszeichen — `src:` und `url:` stehen ohne sie
# in fast jedem Skript.

def _json_regex(schluessel, ohne_anfuehrung=False):
    namen = r'["\'](?:' + schluessel + r')["\']'
    if ohne_anfuehrung:
        namen = r'(?:' + namen + r'|(?<![\w$.])(?:' + schluessel + r'))'
    return re.compile(
        namen + r'\s*:\s*["\']([^"\'\s]{4,600})["\']',
        re.IGNORECASE,
    )


VIDEO_JSON_KEYS = _json_regex(
    r"mp4|webm|videoUrl|video_url|video_alt_url\d*|videoSrc|video_src|"
    r"contentUrl|trailerUrl|trailer_url", ohne_anfuehrung=True)
VIDEO_JSON_VAGE = _json_regex(
    "fileUrl|file_url|embedUrl|src|source|url|file")

IMG_JSON_KEYS = _json_regex(
    "imageUrl|image_url|imgUrl|img_url|originalUrl|original_url|"
    "thumbUrl|thumb_url|highresUrl", ohne_anfuehrung=True)
IMG_JSON_VAGE = _json_regex("src|img|image|url|file")

# KVS verwürfelt die Adresse auf manchen Seiten: `function/0/https://…`, der
# Prüfwert darin ist nach dem Lizenzschlüssel der Seite umgestellt. So wie sie
# dasteht, führt sie ins Leere — und als relative Adresse gelesen hinge sie
# sogar an der Seitenadresse. Solche Werte werden übergangen: ein Treffer, der
# nie lädt, ist schlechter als keiner.
_VERWUERFELT = re.compile(r"^function/\d+/")

# Ein Seitennetz mit dem Player „playerlib.alltubes" (Dateien bei einem
# eigenen CDN) legt die Adresse nicht in ein Player-Objekt, sondern in eine
# Zuweisung — und verschleiert sie doppelt:
#
#   var video_url = "aHR0cHМ6Ly9iZWlzcGllbC…";
#   video_url += "||/get_file/1/954e…ff6/||203.0.113.7||1790274851";
#
# Der erste Teil ist Base64, aber mit kyrillischem А В С Е М statt der
# lateinischen Buchstaben und `.` `,` `~` statt `+` `/` `=`. Entpackt ergibt das
# eine KVS-Adresse mit einem 32-stelligen Prüfwert, und die liefert 404. Erst
# mit dem längeren Prüfwert aus dem zweiten Teil und IP samt Zeitstempel als
# `lip`/`lt` leitet der Server auf die Datei weiter. Gemessen an
# einem Video dieses Netzes: ohne Anhang 403, mit dem kurzen Prüfwert 404,
# zusammengesetzt 302 aufs CDN. Die Adresse gilt nur für die IP, die die Seite
# abgerufen hat.
#
# yt-dlp kennt die Videoseite nicht. Die Einbettung `/embed/6089` kennt es zwar,
# dort steht aber nur die kurze Adresse ohne Anhang — yt-dlp meldet sie als
# Treffer, und die Vorschau zeigte „404 Not Found".
_VIDEO_ZUWEISUNG = re.compile(r"""\bvideo_url\s*(\+?=)\s*(["'])(.*?)\2""")
_BASE64_DOPPELGAENGER = str.maketrans("АВСЕМ.,~", "ABCEM+/=")
_GET_FILE_PRUEFWERT = re.compile(r"/get_file/\d+/[0-9a-z]+/", re.IGNORECASE)

# Die Einbettung eines KVS-Portals trägt die verschleierte Adresse nicht, die
# Videoseite schon. Deren Titelteil muss nicht stimmen: `/videos/6473/x/` leitet
# auf `/videos/6473/tap0956/` weiter.
_KVS_EINBETTUNG = re.compile(r"^/embed/(\d+)/?$")


def ist_kvs_einbettung(url):
    return bool(_KVS_EINBETTUNG.match(urlparse(url or "").path))


def verschleierte_videoadresse(html):
    """Die Adresse aus `video_url = "…"; video_url += "…"` — oder None."""
    teile = []
    for treffer in _VIDEO_ZUWEISUNG.finditer(html or ""):
        if treffer.group(1) == "=":
            if teile:
                break
            teile.append(treffer.group(3))
        elif teile:
            teile.append(treffer.group(3))
    stuecke = "".join(teile).split("||")
    kern = stuecke[0].translate(_BASE64_DOPPELGAENGER)
    try:
        adresse = base64.b64decode(kern + "=" * (-len(kern) % 4)).decode("ascii")
    except (binascii.Error, ValueError):
        return None
    if not adresse.startswith(("http://", "https://")):
        return None
    if len(stuecke) >= 4 and _GET_FILE_PRUEFWERT.fullmatch(stuecke[1]):
        adresse = _GET_FILE_PRUEFWERT.sub(lambda _: stuecke[1], adresse, count=1)
        adresse += ("&" if "?" in adresse else "?") + f"lip={stuecke[2]}&lt={stuecke[3]}"
    return adresse

# In JSON stehen Schrägstriche fast immer maskiert: als `\/`, in streng nach
# ASCII kodiertem JSON auch als Unicode-Fluchtfolge. Unbehandelt wäre das keine
# gültige Adresse und der Treffer fiele weg, obwohl er richtig war.
_JSON_FLUCHT = re.compile(r'\\u00([0-9a-fA-F]{2})')


def json_adresse_saeubern(roh):
    """Maskierungen aus einem JSON-Wert herausnehmen.

    Betroffen sind nur die Satzzeichen einer Adresse — Schrägstrich,
    Kaufmanns-Und, Fragezeichen, Gleichheitszeichen. Alles ausserhalb des
    druckbaren Bereichs bleibt stehen, wie es steht: in einer Adresse hat es
    ohnehin nichts verloren, und stillschweigend Steuerzeichen einzusetzen
    würde einen kaputten Wert nur schwerer erkennbar machen.
    """
    def entmaskieren(treffer):
        zeichen = int(treffer.group(1), 16)
        return chr(zeichen) if 0x20 <= zeichen <= 0x7e else treffer.group(0)

    return _JSON_FLUCHT.sub(entmaskieren, roh.replace(r"\/", "/")).replace("&amp;", "&")


# Nuxt 3 legt die Daten einer Seite nicht als gewöhnliches JSON in den
# Quelltext, sondern flachgeklopft (Format „devalue"): eine lange Liste, in der
# jeder Wert genau einmal steht und Objekte nur noch auf Stellen darin
# verweisen — `{"trailerUrl": 51}`, die Adresse selbst liegt allein an Stelle
# 51. Die Muster oben suchen Schlüssel und Wert nebeneinander und finden dort
# nichts, obwohl jedes Video der Seite drinsteht. Auf einer getesteten Seite waren das
# null Treffer, während der Player im Browser das Video abspielte.
#
# Deshalb werden die Paare vorher wieder zusammengesetzt — zu Text in genau der
# Form, die die Muster ohnehin lesen. Was als Treffer gilt, entscheiden damit
# weiterhin allein sie.

def ist_flacher_datenblock(skript):
    """Ist dieses `<script>` der flachgeklopfte Datenblock von Nuxt?"""
    return skript.get("id") == "__NUXT_DATA__" or skript.has_attr("data-nuxt-data")


def flache_daten_paare(roh):
    """Die Schlüssel und Werte eines flachgeklopften Datenblocks, als JSON-Zeilen.

    Aufgelöst wird eine Ebene: ein Schlüssel, der auf eine Zeichenkette zeigt,
    oder auf eine Liste von Zeichenketten (`thumbUrls`). Tiefer muss es nicht
    gehen — jedes verschachtelte Objekt steht selbst als Eintrag in der Liste
    und kommt ohnehin an die Reihe.

    Leer, wenn `roh` kein solcher Block ist.
    """
    try:
        daten = json.loads(roh)
    except ValueError:
        return ""
    if not isinstance(daten, list):
        return ""

    def text_an(stelle):
        # `bool` ist in Python ein `int` — `True` als Stelle 1 wäre ein Irrtum.
        if isinstance(stelle, int) and not isinstance(stelle, bool) \
                and 0 <= stelle < len(daten) and isinstance(daten[stelle], str):
            return daten[stelle]
        return None

    zeilen = []
    for eintrag in daten:
        if not isinstance(eintrag, dict):
            continue
        for schluessel, stelle in eintrag.items():
            wert = text_an(stelle)
            if wert is not None:
                werte = (wert,)
            elif (isinstance(stelle, int) and not isinstance(stelle, bool)
                    and 0 <= stelle < len(daten) and isinstance(daten[stelle], list)):
                werte = [w for w in map(text_an, daten[stelle]) if w is not None]
            else:
                continue
            zeilen.extend(json.dumps({schluessel: w}) for w in werte)
    return "\n".join(zeilen)


# Endungen, an denen in einer API-Antwort eine Videodatei zu erkennen ist.
API_VIDEO_ENDUNGEN = (".mp4", ".m3u8", ".mpd", ".webm", ".m4v", ".mov")
# Wo ein Eintrag seinen lesbaren Namen trägt — in dieser Reihenfolge gesucht.
API_TITEL_SCHLUESSEL = ("title", "name")


def api_videoadressen(daten):
    """Videoadressen samt Titel aus einer geparsten JSON-Antwort.

    Seiten, die ihre Liste per `fetch` nachladen, schreiben die Adressen unter
    Schlüssel, die kein Muster vorhersieht. Auf Seiten eines grossen Studionetzes
    (Algolia-Suche) steht der Trailer unter `"trailers": {"480p": …, "1080p": …}` —
    der Schlüssel ist eine Auflösung. Entscheidend ist deshalb der Wert: eine
    http-Adresse mit Videoendung. Der Schlüssel spielt keine Rolle.

    Den Titel erbt ein Wert vom nächsten Eintrag darüber, der einen hat: der
    Trailer steht in `trailers`, der Titel eine Ebene höher im Szenen-Eintrag.

    Ein Eintrag bringt sein Video oft in allen Grössen mit — dort `_lw`, `_sm`,
    `_med`, `_big`, `_hd`, `_720p`, `_1080p` und `_4k` im selben Ordner. Davon
    bleibt nur die grösste, siehe `_api_groesste`.

    Zurück kommt eine Liste von (Adresse, Titel), jede Adresse einmal.
    """
    treffer, gesehen = [], set()
    # Eintrag = das nächste Objekt mit Titel darüber. Fassungen werden nur
    # innerhalb eines Eintrags zusammengefasst, nie über zwei Szenen hinweg.
    stapel = [(daten, "", 0)]
    while stapel:
        knoten, titel, eintrag = stapel.pop()
        if isinstance(knoten, dict):
            eigener = next((knoten[k].strip() for k in API_TITEL_SCHLUESSEL
                            if isinstance(knoten.get(k), str) and knoten[k].strip()), "")
            if eigener:
                titel, eintrag = eigener, id(knoten)
            werte = knoten.values()
        elif isinstance(knoten, list):
            werte = knoten
        else:
            continue
        for wert in werte:
            if isinstance(wert, (dict, list)):
                stapel.append((wert, titel, eintrag))
            elif (isinstance(wert, str) and wert.startswith(("http://", "https://"))
                    and medientypen.ext_aus_url(wert) in API_VIDEO_ENDUNGEN
                    and wert not in gesehen):
                gesehen.add(wert)
                treffer.append((wert, titel, eintrag))
    return _api_groesste(treffer)


# Wortstufen in Bildpunkten. Allgemein sind „hd" und „720" nicht vergleichbar
# (siehe `_groessen_stufe`) — hier aber schon: nebeneinander im selben Eintrag
# einer API-Antwort und im selben Ordner ist es sicher dasselbe Video, und
# `_4k` muss dort `_hd` schlagen.
_WORT_BILDPUNKTE = {
    0: 0, 1: 426 * 240, 2: 640 * 360, 3: 854 * 480, 4: 960 * 540,
    5: 1280 * 720, 6: 1920 * 1080, 7: 2560 * 1440, 8: 3840 * 2160,
    9: 10 ** 9,
}


def _api_groesste(treffer):
    """Aus (Adresse, Titel, Eintrag) je Video nur die grösste Fassung behalten.

    Zusammengehörig ist, was im selben Eintrag steht und ohne Grössenangabe
    dieselbe Adresse ergibt. Adressen ohne erkennbare Grösse bleiben alle.
    """
    beste = {}                              # Gruppe -> (Rang, Stelle)
    bleibt = []
    for stelle, (adresse, titel, eintrag) in enumerate(treffer):
        variante = groessen_variante(adresse)
        if variante is None:
            bleibt.append(stelle)
            continue
        (gruppe, art), rang, _sicher = variante
        if art == "wort":
            rang = _WORT_BILDPUNKTE.get(rang, 0)
        schluessel = (eintrag, gruppe)
        if schluessel not in beste or rang > beste[schluessel][0]:
            beste[schluessel] = (rang, stelle)
    bleibt.extend(stelle for _rang, stelle in beste.values())
    return [treffer[s][:2] for s in sorted(bleibt)]

THUMB_REGEX = re.compile(r'([-_]\d{2,4}x\d{2,4})(\.[a-zA-Z0-9]{3,4})$', re.IGNORECASE)

# Woran sich in yt-dlps Ausgabe der Zielpfad erkennen lässt. Drei Fälle, jeder
# mit eigenem Muster und genau einer Fanggruppe — ein gemeinsames Muster hätte
# je nach Fall eine andere Gruppe gefüllt, und dann liest man die falsche aus.
#
# Die Reihenfolge ist wichtig: gewinnt am Ende der Zusammenfügen-Fall, ist das
# der endgültige Name. Bild- und Tonspur werden getrennt geladen und erst
# danach vereinigt — der zuerst gemeldete Name ist dann nur eine Zwischenstufe.
_YT_ZIELE = (
    re.compile(r'^\[download\]\s+Destination:\s*(.+?)\s*$'),
    re.compile(r'^\[download\]\s+(.+?)\s+has already been downloaded\s*$'),
    re.compile(r'^\[Merger\]\s+Merging formats into\s+"(.+?)"\s*$'),
)


def _yt_zielpfad(zeile):
    """Der Dateipfad aus einer Ausgabezeile — oder None."""
    for muster in _YT_ZIELE:
        treffer = muster.match(zeile)
        if treffer:
            return treffer.group(1).strip()
    return None


# Die Fortschrittszeile von yt-dlp. Mit `--newline` kommt sie einzeln statt mit
# Wagenrücklauf überschrieben:
#
#   [download]  12.3% of ~ 100.00MiB at    1.23MiB/s ETA 00:30
#
# Die Tilde heisst „geschätzt" und ändert an der Auswertung nichts — für einen
# Balken ist eine Schätzung besser als gar keine Zahl.
_YT_FORTSCHRITT = re.compile(
    r'^\[download\]\s+(\d+(?:\.\d+)?)%\s+of\s+~?\s*([\d.]+)\s*([KMGT]?i?B)\b',
    re.IGNORECASE)

_EINHEITEN = {
    "b": 1,
    "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3, "tib": 1024 ** 4,
    # yt-dlp schreibt die binären Einheiten aus; die dezimalen stehen hier für
    # den Fall, dass eine andere Fassung sie doch benutzt.
    "kb": 1000, "mb": 1000 ** 2, "gb": 1000 ** 3, "tb": 1000 ** 4,
}


def _yt_stand(zeile):
    """`(geladen, gesamt)` in Bytes aus einer Fortschrittszeile — oder None."""
    treffer = _YT_FORTSCHRITT.match(zeile)
    if not treffer:
        return None
    faktor = _EINHEITEN.get(treffer.group(3).lower())
    if not faktor:
        return None
    try:
        anteil = float(treffer.group(1)) / 100.0
        gesamt = float(treffer.group(2)) * faktor
    except ValueError:
        return None
    return int(gesamt * anteil), int(gesamt)


_KEIN_FENSTER = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Halb geladene Dateien liegen hier, bis sie fertig sind — im Profil der App,
# nicht im Zielordner. Der gehört dem Nutzer: hinein kommen fertige Dateien und
# sonst nichts. Ein eigener Ordner bleibt es trotzdem, damit ein zweiter Versuch
# das Angefangene wiederfindet. Dasselbe gilt für die Keksdateien an yt-dlp.
TEILE_ORDNER = "teile"

# So lange wird ein liegengebliebenes Teilstück aufgehoben. Danach ist die
# Wahrscheinlichkeit gross, dass niemand mehr fortsetzen will — und dass der
# Server die Datei inzwischen ohnehin geändert hat.
TEIL_ALTER = 7 * 24 * 3600

# Abschnitts-Download: grosse Dateien über mehrere Verbindungen zugleich.
# Viele Server bremsen *je Verbindung* (gemessen: ~3,7 MB/s), mit vier
# Verbindungen kommt die volle Leitung an. Unter dieser Grösse lohnt es
# nicht — der Aufbau der zusätzlichen Verbindungen kostet mehr, als er bringt.
ABSCHNITT_AB = 20 * 1024 * 1024
ABSCHNITT_VERSUCHE = 3          # je Abschnitt, bei abgebrochener Verbindung
ABSCHNITT_SICHERN = 1024 * 1024  # so oft wird geflusht und der Stand gemerkt

# Was der `melder` aus `download_items` über eine einzelne Datei meldet.
# „doppelt" ist kein Fehlschlag: die Datei ist da, sie lag nur schon vor.
ZUSTAENDE = ("laeuft", "fertig", "doppelt", "fehler", "abbruch")


def _zufallsname(ordner, ext):
    """Einen freien Zufallsnamen im Ordner belegen und zurückgeben.

    Zufall statt des Namens aus der Adresse: Seiten liefern hunderte Dateien
    unter demselben Namen aus (`video.mp4`, `image.jpg`), und früher überschrieb
    jede die vorige — zweihundert Downloads, eine Datei. Sechzehn Hexzeichen
    sind 64 Bit; eine Kollision ist praktisch ausgeschlossen, wird aber trotzdem
    abgefangen.

    Belegt wird, indem die Datei exklusiv angelegt wird. Ein blosser Blick, ob
    der Name frei ist, liesse zwischen Blick und Schreiben einem zweiten Faden
    Zeit, denselben Namen zu nehmen.
    """
    ordner.mkdir(parents=True, exist_ok=True)
    while True:
        ziel = ordner / f"{secrets.token_hex(8)}{ext}"
        try:
            with open(ziel, "xb"):
                return ziel
        except FileExistsError:
            continue


def _verschieben(quelle, ziel):
    """`quelle` an die Stelle von `ziel` legen — auch über Laufwerksgrenzen.

    Das Zwischenlager liegt im Profil, der Zielordner vielleicht auf D:. Dort
    scheitert das Umbenennen, und es bleibt nur Kopieren und Löschen.
    """
    try:
        os.replace(quelle, ziel)
    except OSError:
        shutil.copyfile(quelle, ziel)
        Path(quelle).unlink(missing_ok=True)

# --- Dieselbe Datei in mehreren Auflösungen -----------------------------------
#
# Viele Seiten hängen jede Datei gleich in mehreren Grössen in den Quelltext:
#
#   …_della_cate_loop_1280.mp4
#   …_della_cate_loop_640.mp4
#
# In der Trefferliste sind das zwei Zeilen für ein Video. Erkannt wird die
# Grössenangabe nur ganz am Ende des Dateinamens, hinter einem Trenner.

# Verbreitete Auflösungskanten. Wer hier drinsteht, gilt ohne Weiteres als
# Grösse — das ist aber nur die sichere Bank, nicht die ganze Wahrheit: Seiten
# schneiden ihre Vorschauen auch auf krumme Masse wie 378 zu. Was hier fehlt,
# kommt über die Plausibilitätsprüfung in `_ist_groessenreihe` doch noch durch.
BEKANNTE_KANTEN = {
    144, 180, 240, 270, 320, 360, 384, 400, 426, 480, 540, 576, 640, 720,
    750, 768, 800, 854, 900, 960, 1024, 1080, 1136, 1152, 1280, 1366, 1440,
    1600, 1620, 1920, 2048, 2160, 2560, 3840, 4096,
}

# So viele Fassungen hat keine Grössenreihe mehr. Wer mit unbekannten Zahlen
# darüber hinauskommt, ist eine durchnummerierte Serie — foto_101 … foto_140.
REIHE_MAX = 8

# So weit müssen unbekannte Zahlen einer Reihe mindestens auseinanderliegen
# (in Bildpunkten, also quadratisch). Zwischen zwei Auflösungen liegt immer ein
# ordentlicher Sprung; eine laufende Nummer zählt um eins weiter.
REIHE_SPREIZUNG = 1.3

# In so vielen verschiedenen Dateien muss eine unbekannte Zahl vorkommen, damit
# sie als Grösse durchgeht. Eine Grösse teilen sich alle Dateien einer Seite —
# 378 steht bei jedem Loop. Eine Folgennummer gehört immer nur zu ihrer Reihe.
REIHE_VERBREITUNG = 2

# Grössen, die als Wort dastehen. Der Wert ist nur eine Rangfolge.
NAMENS_STUFEN = {
    "thumb": 0, "thumbnail": 0, "preview": 0,
    "tiny": 1, "small": 1, "sm": 1, "low": 1, "lo": 1, "lw": 1, "lq": 1, "mobile": 1,
    "sd": 2,
    "mid": 3, "med": 3, "medium": 3,
    "large": 4, "big": 4, "high": 4, "hq": 4,
    "hd": 5,
    "fhd": 6, "fullhd": 6,
    "qhd": 7,
    "uhd": 8, "4k": 8,
    "full": 9, "orig": 9, "original": 9, "max": 9,
}

QUALITAET_REGEX = re.compile(
    r'^(?P<rest>.+?)[._-](?P<gr>\d{2,4}x\d{2,4}|\d{3,4}p|\d{3,4}|'
    + "|".join(sorted(NAMENS_STUFEN, key=len, reverse=True)) + r')$',
    re.IGNORECASE,
)


def _groessen_stufe(roh):
    """Eine Grössenangabe als `(Art, Rang, sicher)` — oder `(None, 0, False)`.

    Die Art trennt Zahlen von Wörtern: „hd" und „720" sind beides Grössen,
    aber ihre Ränge sind nicht miteinander vergleichbar. Sie dürfen deshalb
    nie in derselben Gruppe landen.

    `sicher` sagt, ob die Angabe für sich allein als Grösse durchgeht.
    „1920x1080", „720p" und „hd" können gar nichts anderes sein. Eine blosse
    Zahl schon: „_378" ist eine Auflösung, „_101" die Folgennummer. Nur wenn
    sie in den bekannten Kanten steht, gilt sie ohne Rückfrage — sonst
    entscheidet später die ganze Gruppe.
    """
    gr = roh.lower()
    # Eine führende Null ist keine Auflösung, sondern eine laufende Nummer:
    # DSC_0480.jpg und DSC_0640.jpg sind zwei Fotos, keine zwei Grössen.
    if gr[:1] == "0":
        return None, 0, False

    m = re.fullmatch(r'(\d{2,4})x(\d{2,4})', gr)
    if m:
        breite, hoehe = int(m.group(1)), int(m.group(2))
        if 16 <= breite <= 8192 and 16 <= hoehe <= 8192:
            return "px", breite * hoehe, True
        return None, 0, False

    # „720p" ist die Höhe, „1280" die Breite. Beides auf Bildpunkte umgerechnet,
    # damit _720p und _1280 als das erkannt werden, was sie sind: dasselbe.
    m = re.fullmatch(r'(\d{3,4})p', gr)
    if m:
        hoehe = int(m.group(1))
        if 100 <= hoehe <= 4320:
            return "px", hoehe * hoehe * 16 // 9, True
        return None, 0, False

    if gr.isdigit():
        breite = int(gr)
        if not 100 <= breite <= 8192:
            return None, 0, False
        return "px", breite * breite * 9 // 16, breite in BEKANNTE_KANTEN

    if gr in NAMENS_STUFEN:
        return "wort", NAMENS_STUFEN[gr], True
    return None, 0, False


# KVS legt jede Fassung unter einem eigenen Prüfwert ab:
#
#   /get_file/3/ea87adf0…/24000/24565/24565_480p.mp4/
#   /get_file/3/38f813f8…/24000/24565/24565_1080p.mp4/
#
# Welche Datei gemeint ist, sagen Ordner und Name dahinter; der Prüfwert ist
# nur die Unterschrift. Bliebe er im Schlüssel, fände keine Fassung je ihre
# Geschwister — auf einer getesteten Seite stand jedes Video dreimal in der Liste.
_KVS_PRUEFWERT = re.compile(r"(/get_file/\d+/)[0-9a-f]{32}/", re.IGNORECASE)


def _dateipfad(url):
    """Der Pfad einer Adresse, soweit er die Datei benennt.

    Ohne den Schrägstrich am Ende (KVS: `…/24565_480p.mp4/`) — sonst hätte
    die Datei keinen Namen — und ohne den Prüfwert von KVS.
    """
    return _KVS_PRUEFWERT.sub(r"\1", urlparse(url or "").path.rstrip("/"))


def groessen_variante(url):
    """`(Gruppe, Rang, sicher)` — oder `None`, wenn keine Grösse dransteht.

    Die Gruppe ist die Adresse ohne die Grössenangabe: zwei Adressen mit
    derselben Gruppe sind dieselbe Datei in zwei Auflösungen. Je höher der
    Rang, desto besser die Auflösung.
    """
    if not url:
        return None
    teile = urlparse(url)
    pfad = _dateipfad(url)
    dateiname = os.path.basename(pfad)
    stamm, endung = os.path.splitext(dateiname)
    if not endung:
        return None

    ordner = pfad[:len(pfad) - len(dateiname)]

    m = QUALITAET_REGEX.match(stamm)
    if m:
        art, rang, sicher = _groessen_stufe(m.group("gr"))
        if art is not None:
            return _gruppe(teile, ordner + m.group("rest") + endung, art), rang, sicher

    # Nichts im Namen? Dann steht die Grösse vielleicht im letzten Ordner:
    #   …/059-som/480p/059-som.mp4
    #   …/059-som/1080p/059-som.mp4
    # Für den Dateinamen sind das zwei identische Einträge, für die Adresse zwei
    # verschiedene — ohne diesen zweiten Blick steht jede Fassung als eigene
    # Zeile in der Liste.
    segmente = ordner.rstrip("/").split("/")
    if len(segmente) >= 2 and segmente[-1]:
        art, rang, sicher = _groessen_stufe(segmente[-1])
        if art is not None:
            return (_gruppe(teile, "/".join(segmente[:-1]) + "/" + dateiname, art),
                    rang, sicher)
    return None


def _gruppe(teile, weg, art):
    """Adresse ohne Grössenangabe — der Schlüssel, unter dem Fassungen zusammenfinden.

    Der Query-Teil zählt bewusst nicht mit. CDNs hängen dort ein je Datei
    eigenes Ablauf-Token an:

        …_loop_1280.mp4?st=jVDnvSYwgjGEWstllsPtXw&e=1785445200
        …_loop_640.mp4?st=s8xoFpkau8qGfQpMgacP2A&e=1785445200

    Nähme man ihn mit, hätte jede Fassung ihre eigene Gruppe und es gäbe nie
    etwas zusammenzufassen. Beim behaltenen Eintrag bleibt die volle Adresse
    samt Token natürlich stehen — sonst liefe der Download in ein 403.
    """
    return urlunparse(teile._replace(path=weg, query="", fragment="")).lower(), art


def groesse_aus_name(url):
    """Was der Dateiname über die Auflösung sagt: `(breite, höhe, zahl)`.

    Seiten schreiben ihre Auflösung oft in den Namen — `DASH_480.mp4`,
    `clip_720p.mp4`, `bild_1920x1080.jpg`. Das ist keine Messung, sondern ein
    Etikett, aber wo sich nichts messen lässt (Streaming-Bruchstücke liefern
    keinen brauchbaren Kopf), ist es das Einzige, was es gibt.

    Drei Fälle, drei Genauigkeiten:

      * `1920x1080` → `(1920, 1080, 0)` — beides steht da.
      * `720p` → `(0, 720, 0)` — das „p" meint immer die Höhe.
      * `480` → `(0, 0, 480)` — eine nackte Zahl. Ob sie Breite oder Höhe
        meint, entscheidet die Seite: bei `DASH_480.mp4` sind es 852×480, bei
        `…_loop_480.mp4` sind es 480×270. Von aussen ist das nicht zu sehen —
        deshalb bleibt die Achse hier offen und wird erst dort bestimmt, wo
        gemessene Geschwister derselben Seite danebenliegen.

    `None`, wenn im Namen keine Auflösung steht.
    """
    if not url:
        return None
    pfad = _dateipfad(url)
    dateiname = os.path.basename(pfad)
    stamm, endung = os.path.splitext(dateiname)
    if not endung:
        return None

    m = QUALITAET_REGEX.match(stamm)
    if m:
        gr = m.group("gr")
    else:
        # Wie bei der Duplikat-Erkennung: die Grösse kann auch im letzten
        # Ordner stehen — …/480p/059-som.mp4.
        segmente = pfad[:len(pfad) - len(dateiname)].rstrip("/").split("/")
        gr = segmente[-1] if len(segmente) >= 2 and segmente[-1] else ""
        if not gr:
            return None

    gr = gr.lower()
    if gr[:1] == "0":                       # laufende Nummer, keine Auflösung
        return None

    beide = re.fullmatch(r'(\d{2,4})x(\d{2,4})', gr)
    if beide:
        breite, hoehe = int(beide.group(1)), int(beide.group(2))
        return (breite, hoehe, 0) if 16 <= breite <= 8192 and 16 <= hoehe <= 8192 else None

    hoch = re.fullmatch(r'(\d{3,4})p', gr)
    if hoch:
        hoehe = int(hoch.group(1))
        return (0, hoehe, 0) if 100 <= hoehe <= 4320 else None

    if gr.isdigit():
        zahl = int(gr)
        return (0, 0, zahl) if 100 <= zahl <= 8192 else None
    return None


def _ist_groessenreihe(mitglieder, verbreitung):
    """Ist diese Gruppe wirklich dieselbe Datei in mehreren Grössen?

    `mitglieder`: Liste von `(Platz, Rang, sicher)`.
    `verbreitung`: Rang -> Gruppen, in denen diese unbekannte Zahl vorkommt.

    Zu klären ist das nur, wenn eine blosse Zahl dabei ist, die keine bekannte
    Auflösungskante ist. Dann könnte es auch eine laufende Nummer sein — und
    eine Serie versehentlich einzukochen wäre weit schlimmer als eine Dublette
    stehen zu lassen. Drei Dinge müssen dann zusammenkommen:

      * **Kürze.** So viele Fassungen wie eine Serie Folgen hat, hat keine
        Grössenreihe.
      * **Abstand.** Zwischen zwei Auflösungen liegt ein grosser Sprung, eine
        laufende Nummer zählt um eins weiter.
      * **Ein Anker oder Verbreitung.** Entweder ist eine Fassung der Gruppe
        zweifelsfrei eine Grösse (1280 neben dem krummen 378), oder die krumme
        Zahl taucht bei anderen Dateien derselben Seite wieder auf — dann ist
        sie das Zuschneidemass der Seite und keine Nummer. Genau daran scheitert
        SKY-145 … SKY-323: keine gängige Auflösung dabei, und die 145 kommt in
        keiner anderen Datei vor.
    """
    sicherheiten = [sicher for _platz, _rang, sicher in mitglieder]
    if all(sicherheiten):
        return True
    if len(mitglieder) > REIHE_MAX:
        return False

    raenge = [rang for _platz, rang, _sicher in mitglieder]
    if min(raenge) <= 0 or max(raenge) / min(raenge) < REIHE_SPREIZUNG:
        return False

    if any(sicherheiten):
        return True
    return all(len(verbreitung.get(rang, ())) >= REIHE_VERBREITUNG
               for _platz, rang, sicher in mitglieder if not sicher)


def _pfad_schluessel(url):
    """Adresse ohne Query — aber nur, wenn der Pfad wirklich eine Datei benennt.

        …/7377291a.mp4?validfrom=1785393574&validto=…
        …/7377291a.mp4?validfrom=1785393586&validto=…

    Das ist zweimal dieselbe Datei; die Seite hat sie nur zu zwei Zeitpunkten
    signiert. `…/bild.php?id=1` und `…/bild.php?id=2` sind dagegen zwei
    verschiedene Bilder — dort trägt die Query den Inhalt und der Pfad allein
    sagt nichts. Deshalb zählt nur, was auf eine bekannte Medien-Endung endet.

    `None`, wenn sich daraus kein verlässlicher Schlüssel bilden lässt.
    """
    teile = urlparse(url or "")
    pfad = _dateipfad(url)
    ext = os.path.splitext(os.path.basename(pfad))[1].lower()
    if ext not in medientypen.ART_VON_EXT:
        return None
    return urlunparse(teile._replace(path=pfad, query="", fragment="")).lower()


def beste_varianten(items):
    """Dieselbe Datei nur einmal listen — in der grössten verfügbaren Fassung.

    Zwei Dinge werden zusammengefasst, und sie sind verschieden gelagert:

      * **Dieselbe Datei, zweimal signiert.** Gleicher Pfad, andere Query. Das
        ist keine Frage der Auflösung, sondern schlicht eine Dublette.
      * **Dieselbe Datei in mehreren Grössen.** Erkannt am Dateinamen
        (`…_1280.mp4`) oder am Ordner (`…/1080p/…`); es bleibt die grösste.

    Alles andere bleibt unangetastet — Reihenfolge wie gehabt, Einträge ohne
    erkennbaren Bezug fallen nie weg. Zurück kommt
    `(gefilterte Liste, Zahl der verworfenen Einträge)`.
    """
    weg = set()
    gesehen = {}
    for platz, item in enumerate(items):
        schluessel = _pfad_schluessel(item.get("url", ""))
        if schluessel is None:
            continue
        if schluessel in gesehen:
            weg.add(platz)          # der erste Fund bleibt stehen
        else:
            gesehen[schluessel] = platz

    gruppen = {}
    for platz, item in enumerate(items):
        if platz in weg:
            continue
        treffer = groessen_variante(item.get("url", ""))
        if treffer is None:
            continue
        gruppe, rang, sicher = treffer
        gruppen.setdefault(gruppe, []).append((platz, rang, sicher))

    # Wie viele verschiedene Dateien benutzen dieselbe krumme Zahl? Siehe
    # `_ist_groessenreihe` — das ist dort der Ausweg, wenn kein Anker dasteht.
    verbreitung = {}
    for gruppe, mitglieder in gruppen.items():
        for _platz, rang, sicher in mitglieder:
            if not sicher:
                verbreitung.setdefault(rang, set()).add(gruppe)

    for mitglieder in gruppen.values():
        if len(mitglieder) < 2 or not _ist_groessenreihe(mitglieder, verbreitung):
            continue
        # Bei gleichem Rang bleibt der erste stehen — er stand auch zuerst da.
        bester, _rang, _sicher = max(mitglieder, key=lambda m: (m[1], -m[0]))
        weg.update(platz for platz, _r, _s in mitglieder if platz != bester)
        # Die kleinste Fassung als Vorschau merken: die Kachelansicht braucht
        # ein Bild von 200 Pixeln, nicht die 4K-Datei.
        kleinster = min(mitglieder, key=lambda m: (m[1], m[0]))[0]
        if kleinster != bester:
            items[bester]["vorschau"] = items[kleinster].get("url")

    ergebnis = [item for platz, item in enumerate(items) if platz not in weg]
    return ergebnis, len(weg)


# Woran eine Fassung hängt, die der Player wirklich bespielt. `<video>` ist das
# Element selbst; „Stream" und „Seite" kommen aus dem Netzwerkmitschnitt und
# sind damit beobachtet statt aus dem Quelltext gelesen.
SPIELER_QUELLEN = ("<video>", "Stream", "Seite")

# Und woran die Teilen-Fassung hängt. `og:video`, `twitter:player:stream` und
# das `contentUrl` aus dem ld+json einer Seite stehen alle im Quelltext und
# laufen hier unter „JSON".
TEILEN_QUELLEN = ("JSON",)


def _stamm_verwandt(a, b):
    """Zwei Fassungen desselben Namens? `full` und `full-d` ja, `a` und `b` nein.

    Verlangt wird, dass der kürzere Name vollständig am Anfang des längeren
    steht *und* dort an einer Fuge endet. Ohne die Fuge wären `clip` und
    `clipboard` verwandt, und dann verschwände ein fremdes Video.
    """
    kurz, lang = sorted((a, b), key=len)
    if not kurz or kurz == lang:
        return False
    return lang.startswith(kurz) and lang[len(kurz)] in "-_."


def teilen_fassungen(items):
    """Adressen, die von der Fassung des Players überholt sind.

    Videoportale legen dieselbe Aufnahme zweimal ab. Die eine Fassung steht in
    den Metatags und im ld+json — sie ist für Vorschaukarten in Chatprogrammen
    gedacht und trägt oft ein Wasserzeichen. Die andere hängt im `<video>` des
    Players und ist die, die der Besucher zu sehen bekommt. Auf einer getesteten Seite waren
    das `full.mp4` mit 129 MB gegen `full-d.mp4` mit 266 MB, gleich lang und
    gleich gross im Bild.

    Ohne JavaScript ist nur die erste zu finden — und wer sie herunterlädt,
    hält etwas anderes in der Hand als das, was er im Browser gesehen hat.

    Zusammengeführt wird streng: gleicher Wirt, gleicher Ordner, und die Namen
    müssen über eine Fuge verwandt sein. Ein flacher Ordner mit `a.mp4` und
    `b.mp4` bleibt damit unangetastet — dort sind es zwei Videos, nicht zwei
    Fassungen.

    Zurück kommt eine Menge von Adressen. **Entfernt wird nichts**: ob sie
    ausgeblendet werden, entscheidet die Oberfläche, und dort lässt es sich
    ohne neuen Scan wieder umstellen.
    """
    spieler = {}                       # (Wirt, Ordner) -> [Stamm]
    teilen = []                        # (Schlüssel, Stamm, Adresse)
    for item in items:
        if item.get("type") != "video":
            continue
        quelle = item.get("source") or ""
        if quelle not in SPIELER_QUELLEN and quelle not in TEILEN_QUELLEN:
            continue
        teile = urlparse(item.get("url") or "")
        dateiname = os.path.basename(teile.path)
        stamm = os.path.splitext(dateiname)[0]
        if not stamm:
            continue
        schluessel = (teile.netloc,
                      teile.path[:len(teile.path) - len(dateiname)])
        if quelle in SPIELER_QUELLEN:
            spieler.setdefault(schluessel, []).append(stamm)
        else:
            teilen.append((schluessel, stamm, item["url"]))

    weg = set()
    for schluessel, stamm, url in teilen:
        if any(_stamm_verwandt(stamm, anderer)
               for anderer in spieler.get(schluessel, ())):
            weg.add(url)
    return weg


JUNK_PATTERNS = [
    'favicon', 'logo', 'icon', '1px', 'pixel', 'spacer', 'transparent', 'cleardot',
    'sprite', 'avatar', 'badge', 'button', 'arrow', 'placeholder', 'loader.gif',
    'cky-placeholder', 'close.svg', 'playbtn', 'ms-icon',
]

def _kennstring_bauen(hauptversion):
    """Der Kennstring eines Desktop-Chrome dieser Hauptversion.

    Chrome selbst meldet seit der „User-Agent Reduction" nur noch die
    Hauptversion, der Rest steht fest auf `.0.0.0` — genau so sieht es hier aus.
    """
    return ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{hauptversion}.0.0.0 Safari/537.36")


def _installierte_chrome_version():
    """Die volle Version des installierten Chrome, z. B. `158.0.8127.108` — oder "".

    Früher stand hier ein fester Kennstring (Chrome 124), während der echte
    Browser längst weiter war. Bot-Schutz vergleicht den Kennstring mit den
    Client-Hints (`sec-ch-ua`) und dem, was das JavaScript der Seite sieht —
    eine Version, die es seit Jahren nicht mehr gibt, fällt sofort auf.
    """
    if sys.platform != "win32":
        return ""
    try:
        import winreg
    except ImportError:
        return ""
    for wurzel, pfad in (
            (winreg.HKEY_CURRENT_USER, r"Software\Google\Chrome\BLBeacon"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Google\Chrome\BLBeacon"),
            (winreg.HKEY_LOCAL_MACHINE,
             r"SOFTWARE\WOW6432Node\Google\Chrome\BLBeacon")):
        try:
            with winreg.OpenKey(wurzel, pfad) as schluessel:
                wert = str(winreg.QueryValueEx(schluessel, "version")[0])
        except OSError:
            continue
        if re.match(r"^\d+\.", wert):
            return wert
    return ""


# Ohne gefundenen Chrome: eine Version, die nicht Jahre alt ist. Läuft der
# Render-Browser, übernimmt der Scraper ohnehin dessen echte Version, siehe
# `_kennung_angleichen`.
CHROME_VERSION_ERSATZ = "142"
CHROME_VERSION = _installierte_chrome_version()
USER_AGENT = _kennstring_bauen(
    (CHROME_VERSION or CHROME_VERSION_ERSATZ).split(".")[0])


def kennungs_metadaten(volle_version):
    """Client-Hints passend zum Kennstring, für `Emulation.setUserAgentOverride`.

    Ohne sie schickt Headless-Chrome in `sec-ch-ua` die Marke
    „HeadlessChrome" mit — der Kennstring sagt „Chrome", die Hints verraten
    das Gegenteil. Genau dieser Widerspruch ist, woran Cloudflare & Co.
    einen Scanner erkennen.
    """
    haupt = volle_version.split(".")[0]
    marken = [("Google Chrome", haupt), ("Chromium", haupt), ("Not_A Brand", "24")]
    return {
        "brands": [{"brand": b, "version": v} for b, v in marken],
        "fullVersionList": [
            {"brand": b, "version": volle_version if v == haupt else f"{v}.0.0.0"}
            for b, v in marken],
        "fullVersion": volle_version,
        "platform": "Windows",
        "platformVersion": "10.0.0",
        "architecture": "x86",
        "bitness": "64",
        "model": "",
        "mobile": False,
        "wow64": False,
    }


# Parameter, die nur Herkunft oder Kampagne vermerken. Dieselbe Seite mit
# und ohne sie ist dieselbe Seite — ohne sie wegzulassen, würde sie mehrfach
# geladen.
_VERFOLGUNGS_PARAMETER = re.compile(
    r"^(utm_[a-z]+|fbclid|gclid|dclid|msclkid|yclid|mc_cid|mc_eid|_ga|_gl|"
    r"igshid|ref_src|spm)$", re.IGNORECASE)


def besuchs_schluessel(url):
    """Woran der Crawl erkennt, dass er eine Seite schon hatte.

    Geladen wird weiterhin die Adresse, wie sie gefunden wurde — der Schlüssel
    dient nur dem Abgleich. Gleich gelten: Gross-/Kleinschreibung im Wirt,
    `www.` oder nicht, Standard-Port, `#Anker`, ein abschliessender `/` und
    reine Verfolgungs-Parameter wie `utm_source`. Die Reihenfolge der
    übrigen Parameter bleibt — manche Seiten werten sie aus.
    """
    try:
        teile = urlparse(url)
    except ValueError:
        return url
    wirt = (teile.hostname or "").lower()
    if wirt.startswith("www."):
        wirt = wirt[4:]
    schema = (teile.scheme or "").lower()
    try:
        port = teile.port
    except ValueError:
        port = None
    if port and not ((schema == "http" and port == 80)
                     or (schema == "https" and port == 443)):
        wirt = f"{wirt}:{port}"
    weg = teile.path.rstrip("/") or "/"
    anfrage = "&".join(
        f"{k}={v}" if v else k
        for k, v in parse_qsl(teile.query, keep_blank_values=True)
        if not _VERFOLGUNGS_PARAMETER.match(k))
    # http und https zusammenlegen: eine Seite, die auf beiden antwortet, ist
    # dieselbe, und die meisten leiten ohnehin um.
    return f"{wirt}{weg}" + (f"?{anfrage}" if anfrage else "")


STANDARD_SPRACHEN = "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7"


def seiten_kopf(sprachen=STANDARD_SPRACHEN):
    """Die Kopfzeilen, mit denen Chrome eine Seite aufruft.

    Nur für Seitenabrufe, nicht für Downloads: ein `Accept` mit
    `image/avif,image/webp` liesse manche CDNs beim Bild-Download eine andere
    Fassung ausliefern als die, deren Adresse gefunden wurde.

    Vorher ging requests mit `Accept: */*` und ohne `Accept-Language` los —
    beides schickt kein Browser, und manche Seiten liefern darauf eine
    abgespeckte Fassung oder gleich eine Absage. Die Client-Hints passen zur
    Version im Kennstring, sonst wäre gerade der Widerspruch das Merkmal.
    """
    treffer = re.search(r"Chrome/(\d+)", USER_AGENT)
    haupt = treffer.group(1) if treffer else CHROME_VERSION_ERSATZ
    return {
        "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                   "image/avif,image/webp,image/apng,*/*;q=0.8"),
        "Accept-Language": sprachen,
        "Upgrade-Insecure-Requests": "1",
        "sec-ch-ua": (f'"Google Chrome";v="{haupt}", "Chromium";v="{haupt}", '
                      '"Not_A Brand";v="24"'),
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
    }


# So oft wird eine Seite insgesamt versucht, wenn die Verbindung abbricht oder
# der Server kurz ausfällt (502/503/504). Zeitüberschreitungen werden nicht
# wiederholt: zwölf Sekunden Warten noch einmal zu warten kostet mehr, als die
# Seite meist bringt — und hinter einem toten Proxy wären es 36 s je Seite.
SEITEN_VERSUCHE = 3
WIEDERHOLEN_BEI = (502, 503, 504)

# So lange darf eine Bot-Prüfung im Render-Browser sich selbst auflösen.
# Die üblichen JavaScript-Prüfungen von Cloudflare brauchen 2–8 s.
SCHUTZ_WARTEN = 15

# Bot-Schutz-Seiten: (Name, Merkmal im HTML). Bewusst nur Merkmale, die *auf
# der Prüfseite selbst* stehen, nicht solche, die der Anbieter in normale
# Seiten einbaut — Cloudflare etwa hängt `/cdn-cgi/challenge-platform/` an
# viele ganz gewöhnliche Seiten, darauf allein darf nichts anspringen.
_SCHUTZ_MERKMALE = (
    ("Cloudflare", "<title>just a moment"),
    ("Cloudflare", "window._cf_chl_opt"),
    ("Cloudflare", "<title>attention required! | cloudflare"),
    ("DDoS-Guard", "<title>ddos-guard"),
    ("Imperva", "request unsuccessful. incapsula incident"),
    ("DataDome", "geo.captcha-delivery.com/captcha"),
    ("PerimeterX", 'id="px-captcha"'),
    ("Sucuri", "sucuri_cloudproxy_js"),
    ("Akamai", "errors.edgesuite.net"),
)
# Prüfseiten sind klein. Grosse Seiten werden gar nicht erst durchsucht — so
# kann ein Artikel, der zufällig „Just a moment" im Titel trägt, nicht
# fälschlich als Sperre gelten, wenn er auch sonst Inhalt hat.
_SCHUTZ_HOECHSTENS = 150_000


def bot_schutz(html, status=0, kopf=None):
    """Name des Bot-Schutzes, wenn das eine Prüf- oder Sperrseite ist — sonst "".

    Eine solche Seite war früher ein ganz normales Ergebnis: ausgewertet,
    0 Medien gefunden, kein Wort darüber. Wer dann eine leere Liste sah,
    konnte nicht wissen, dass der Scanner nie auf der eigentlichen Seite war.
    """
    if kopf is not None:
        try:
            if str(kopf.get("cf-mitigated", "")).lower() == "challenge":
                return "Cloudflare"
        except Exception:
            pass
    if not html or len(html) > _SCHUTZ_HOECHSTENS:
        return ""
    text = html[:_SCHUTZ_HOECHSTENS].lower()
    for name, merkmal in _SCHUTZ_MERKMALE:
        if merkmal in text:
            return name
    return ""


def werbe_muster(seiten_wirt=""):
    """URL-Muster für `Network.setBlockedURLs`: Werbung, Tracker, Mining.

    Dieselben mitgelieferten Listen wie im eingebauten Browser
    (`blocklists.DEFAULT_ACTIVE`) — bewusst ohne „Social": eingebettete
    Beiträge können selbst Medien tragen. Die Domain der gescannten Seite
    bleibt immer frei: eine Seite darf sich nicht selbst zerlegen.
    """
    eigen = blocklists.registrable(seiten_wirt.lower()) if seiten_wirt else ""
    muster = []
    for kategorie in blocklists.DEFAULT_ACTIVE:
        for domain in sorted(blocklists.BUILTIN.get(kategorie, ())):
            if eigen and (domain == eigen or domain.endswith("." + eigen)
                          or eigen.endswith("." + domain)):
                continue
            # Mit und ohne Port: `*://domain/*` passt nicht auf `domain:8080/…`.
            muster += [f"*://{domain}/*", f"*://*.{domain}/*",
                       f"*://{domain}:*", f"*://*.{domain}:*"]
    return muster


# Wie viele Bruchstücke eines Streams (HLS/DASH) yt-dlp gleichzeitig lädt.
# Vorher eines nach dem anderen — ein Stream lief damit nie schneller als die
# Antwortzeit des Servers je Bruchstück zuliess, oft nur 1–3 MB/s.
STREAM_BRUCHSTUECKE = 6

# Geschätzte Grösse, solange die echte nicht bekannt ist — nur für die
# Reihenfolge beim Herunterladen, nirgends angezeigt.
_GROESSE_GESCHAETZT = {"image": 500_000, "gif": 3_000_000, "video": 200_000_000}
_GROESSE_STREAM = 1_000_000_000


def download_reihenfolge(items):
    """Kleinste Dateien zuerst — die Reihenfolge, in der geladen wird.

    Die Gesamtzeit bleibt gleich, die Leitung ist so oder so voll. Aber neun
    Bilder sind nach zwei Sekunden fertig statt irgendwann neben dem grossen
    Video, und wer abbricht, hat mehr in der Hand. Unbekannte Grössen werden
    nach der Art geschätzt; Streams stehen hinten, ihre Grösse kennt erst
    yt-dlp. Bei gleicher Schätzung bleibt die bisherige Reihenfolge.
    """
    def groesse(item):
        bekannt = int(item.get("bytes") or 0)
        if bekannt > 0:
            return bekannt
        if item.get("stream"):
            return _GROESSE_STREAM
        return _GROESSE_GESCHAETZT.get(item.get("type"), 1_000_000)
    return sorted(items, key=groesse)


def _brauchbar(html):
    """Steht in dem HTML überhaupt etwas Verwertbares?

    Ein Browser, der an einer Ressource hängengeblieben ist, gibt oft nur ein
    leeres Gerippe zurück. Das ist schlechter als der schlichte HTTP-Abruf.
    """
    if not html or len(html) < 200:
        return False
    text = html.lower()
    return any(marke in text for marke in ("<img", "<video", "<source", "<a ", "<picture"))


def is_junk_icon(url):
    url_lower = url.lower()
    path = urlparse(url_lower).path
    filename = os.path.basename(path)
    for kw in JUNK_PATTERNS:
        if kw in filename or f"/{kw}" in path:
            return True
    return False


def is_svg(url):
    """Vektorgrafik? Endung am Pfad — der Query-String zählt nicht mit."""
    path = urlparse(url.lower()).path
    return os.path.splitext(path)[1] in SVG_EXTS


def parse_filter_names(raw):
    """Freitext in eine Liste von Namen.

    Der Nutzer soll nicht auf eine Schreibweise festgelegt sein: Komma,
    Semikolon und Zeilenumbruch trennen gleichermassen. Nimmt sowohl den
    rohen Text aus dem Eingabefeld als auch die gespeicherte Liste.
    """
    if isinstance(raw, str):
        teile = re.split(r"[,;\n]+", raw)
    else:
        teile = []
        for eintrag in raw or []:
            teile.extend(re.split(r"[,;\n]+", str(eintrag)))
    return [t.strip().lower() for t in teile if t.strip()]


def match_custom_name(url_lower, filename, names):
    """Passt einer der eigenen Namen? Gibt den Treffer zurück, sonst None.

    Ohne Platzhalter genügt ein Teilstück des Dateinamens — „banner" trifft
    also auch `banner-2024.jpg`. Mit `*` oder `?` wird das Muster gegen
    Dateiname und ganze Adresse geprüft, wie in der Blacklist.
    """
    for name in names:
        if any(zeichen in name for zeichen in "*?["):
            if fnmatch.fnmatch(filename, name) or fnmatch.fnmatch(url_lower, name):
                return name
        elif name in filename:
            return name
    return None


def _oder_regex(muster):
    """Viele fnmatch-Muster zu einem einzigen Regex verschmelzen.

    `fnmatch.translate` liefert je Muster ein am Ende verankertes Pattern;
    aneinandergereiht verhält sich `.match()` darauf genau wie ein
    `fnmatch` gegen jedes einzelne — nur in einem Durchgang statt in n.
    """
    teile = [fnmatch.translate(m) for m in muster if m]
    if not teile:
        return None
    return re.compile("|".join(f"(?:{t})" for t in teile))


def _praefix_regex(woerter):
    """Viele feste Teilstücke als ein Regex über ihren Präfixbaum.

    `re.search` darauf findet, ob *irgendeines* der Wörter in einem Text
    steckt — in einem Durchgang über den Text, statt ihn für jedes Wort neu
    zu durchsuchen. Bei den 7 871 Seitenmustern von einer einzigen Seite
    waren das 250 µs je Adresse als Schleife und 5 µs so. Weil der Baum an
    jeder Stelle nach dem nächsten Zeichen verzweigt, wächst die Zeit kaum
    mit der Zahl der Wörter.

    Der Treffer (`group(0)`) ist immer eines der Wörter: jeder Weg durch den
    Regex endet an einem Wortende.
    """
    baum = {}
    for wort in woerter:
        knoten = baum
        for zeichen in wort:
            knoten = knoten.setdefault(zeichen, {})
        knoten[""] = True

    def bauen(knoten):
        zweige, einzeln = [], []
        for zeichen in sorted(z for z in knoten if z):
            rest = bauen(knoten[zeichen])
            if rest:
                zweige.append(re.escape(zeichen) + rest)
            else:
                einzeln.append(re.escape(zeichen))
        if einzeln:
            zweige.append(einzeln[0] if len(einzeln) == 1
                          else "[" + "".join(einzeln) + "]")
        if not zweige:
            return ""
        teil = zweige[0] if len(zweige) == 1 else "(?:" + "|".join(zweige) + ")"
        return f"(?:{teil})?" if "" in knoten else teil

    muster = bauen(baum)
    return re.compile(muster) if muster else None


# Ab so vielen Teilstück-Mustern lohnt der Präfixbaum. Darunter ist die
# schlichte Schleife genauso schnell und der Grund im Protokoll bleibt das
# erste passende Muster der Liste, wie bisher.
PRAEFIX_AB = 32


class MedienFilter:
    """Vorbereitete Sperrprüfung für viele Adressen.

    Die naive Fassung prüfte je Adresse jedes Muster einzeln. Bei gut
    hundert eigenen Mustern sind das über 300 `fnmatch`-Aufrufe pro Adresse
    — beim Durchsehen eines gefüllten Zwischenspeichers also Millionen, und
    das dauert zwanzig Sekunden, in denen das Fenster steht. Hier werden die
    Muster einmal zu je einem Regex verschmolzen und die Adresse einmal
    zerlegt statt dreimal.

    `pruefen()` liefert Urteil und Begründung in einem Zug — siehe dort, warum
    das Nachschlagen des Grundes getrennt vom Urteil ein teurer Fehler war.
    """

    # Zeichen, die ein Muster erst zu einem Muster machen.
    JOKER = "*?["

    def __init__(self, settings):
        self.muster = [p.strip().lower()
                       for p in settings.get("blacklisted_patterns", []) or []
                       if p and p.strip()]

        # Der Grossteil der Muster ist gar keiner, sondern eine schlichte
        # Teilstück-Suche — entweder ohne Joker (`werbenetz.de`) oder in der
        # Form `*werbenetz.de*`. Beide laufen darauf hinaus, ob der Text
        # irgendwo in der Adresse steht:
        #   fnmatch(url, "x")    ist Gleichheit  -> von „enthält" abgedeckt
        #   fnmatch(url, "*x*")  ist „enthält"
        #   der Dateiname-Test trifft nur, wo die Adresse ohnehin trifft
        # Python sucht Teilstücke in C; ein Regex mit hundert `.*`-Zweigen
        # braucht dafür das Vierzehnfache.
        self._enthaelt = []
        # Kern -> ursprüngliches Muster. Gemeldet wird, was der Nutzer
        # eingetragen hat (`*werbenetz.de*`), nicht das, was davon übrig
        # bleibt (`werbenetz.de`) — sonst findet er es in seiner Liste nicht.
        self._kern_muster = {}
        rest = []
        for m in self.muster:
            kern = None
            if not any(z in m for z in self.JOKER):
                kern = m
            elif (m.startswith("*") and m.endswith("*")
                    and not any(z in m[1:-1] for z in self.JOKER)):
                kern = m[1:-1]
            if kern:
                self._enthaelt.append(kern)
                self._kern_muster.setdefault(kern, m)
            else:
                rest.append(m)      # echte Muster — und `**`, das alles trifft
        self._enthaelt_re = (_praefix_regex(self._enthaelt)
                             if len(self._enthaelt) >= PRAEFIX_AB else None)

        # Ein Muster darf die ganze Adresse treffen oder irgendwo in ihr stecken.
        self._url_re = _oder_regex(rest + [f"*{m}*" for m in rest])
        self._name_re = _oder_regex(rest)
        # Dieselben Muster noch einmal einzeln, aber vorkompiliert. Befragt wird
        # diese Liste nur, wenn der verschmolzene Regex oben bereits zugeschlagen
        # hat — die Frage „welches denn?" kostet damit nur dort etwas, wo sie
        # tatsächlich anfällt, und läuft über fertige Regexe statt über
        # `fnmatch`, das jede Adresse erst durch `normcase` schickt.
        self._rest_muster = [(m, _oder_regex([m, f"*{m}*"]), _oder_regex([m]))
                             for m in rest]

        self.junk_an = bool(settings.get("filter_junk_icons", True))
        # Paare (Stichwort, "/Stichwort") — sonst baut jede Adresse die
        # Schrägstrich-Fassung neu, achtzehnmal.
        self._junk = [(k, f"/{k}") for k in JUNK_PATTERNS]
        self.svg_an = bool(settings.get("filter_svg", False))

        self.namen_an = bool(settings.get("filter_custom_names", False))
        self.namen = parse_filter_names(settings.get("custom_filter_names", []))
        # Namen ohne Platzhalter genügt ein Teilstück, mit Platzhalter gilt
        # fnmatch — die beiden Fälle werden getrennt vorbereitet.
        mit_joker = [n for n in self.namen if any(z in n for z in "*?[")]
        self._namen_teil = [n for n in self.namen if n not in mit_joker]
        self._namen_re = _oder_regex(mit_joker)

    def _zerlegen(self, url):
        url_lower = url.lower()
        pfad = urlparse(url_lower).path
        return url_lower, pfad, pfad.rpartition("/")[2]

    def pruefen(self, url):
        """`(blockiert, grund)` in einem Durchgang. `grund` ist `None`, wenn nicht.

        Der Grund fällt bei der Prüfung ohnehin an: wer aussortiert, weiss in
        diesem Augenblick auch, woran es lag. Ihn danach ein zweites Mal zu
        suchen — so lief es über das frühere `grund()` — hiess, sämtliche
        Muster einzeln durch `fnmatch` zu schicken: gemessen 977 µs gegen
        9,7 µs für die Prüfung selbst, also das Hundertfache.

        Aufgerufen wird das für **jeden** Kandidaten einer Seite, und gesperrt
        werden davon die allermeisten — ein Scan über ein paar hundert Seiten
        kommt auf fünf- bis zwanzigtausend gesperrte Adressen. Daraus wurden
        Sekunden reiner Rechenzeit in den Scan-Fäden, und weil die dabei den
        Interpreter halten, stand genau so lange die Oberfläche. Im Protokoll
        sah das aus wie ein Fehler der Oberfläche; in Wahrheit hat sie nur auf
        den Interpreter gewartet.

        Was der Grund kostet, fällt jetzt nur noch für Adressen an, die
        wirklich gesperrt sind, und auch dort nur eine Zeichenkette.
        """
        if not url:
            return True, "Keine Adresse"
        url_lower, pfad, dateiname = self._zerlegen(url)

        if self._enthaelt_re is not None:
            treffer = self._enthaelt_re.search(url_lower)
            if treffer:
                teil = treffer.group(0)
                return True, f"Blacklist-Muster ({self._kern_muster.get(teil, teil)})"
        else:
            for teil in self._enthaelt:
                if teil in url_lower:
                    return True, f"Blacklist-Muster ({self._kern_muster.get(teil, teil)})"
        if ((self._url_re is not None and self._url_re.match(url_lower))
                or (self._name_re is not None and self._name_re.match(dateiname))):
            m = self._welches_muster(url_lower, dateiname)
            return True, f"Blacklist-Muster ({m})" if m else "Blacklist-Muster"

        if self.junk_an:
            for kw, kw_pfad in self._junk:
                if kw in dateiname or kw_pfad in pfad:
                    return True, "Junk-Icon / Favicon / Tracking-Filter"

        if self.namen_an:
            treffer = next((n for n in self._namen_teil if n in dateiname), None)
            if treffer is None and self._namen_re is not None and (
                    self._namen_re.match(dateiname)
                    or self._namen_re.match(url_lower)):
                treffer = match_custom_name(url_lower, dateiname, self.namen)
            if treffer:
                return True, f"Eigener Namensfilter ({treffer})"

        if self.svg_an and os.path.splitext(pfad)[1] in SVG_EXTS:
            return True, "SVG-Filter (Vektorgrafik)"

        return False, None

    def _welches_muster(self, url_lower, dateiname):
        """Welches der echten Muster hat getroffen? Erst nach einem Treffer nötig."""
        for m, url_re, name_re in self._rest_muster:
            if url_re.match(url_lower) or name_re.match(dateiname):
                return m
        return None

    def blockiert(self, url):
        return self.pruefen(url)[0]

    def erlaubt(self, url):
        return not self.pruefen(url)[0]

    def grund(self, url):
        """Welches Muster hat zugeschlagen? Für den Einzelfall in der Oberfläche."""
        return self.pruefen(url)[1] or "gesperrt"


# Die Einstellungen ändern sich selten, geprüft wird dagegen ständig. Gemerkt
# wird nur der letzte Stand — mehr braucht niemand, und so wächst nichts.
_filter_cache = {}

# Abkürzung vor dem Cache oben: dieselbe Musterliste (dasselbe Objekt) wie
# beim letzten Aufruf. Der Schlüssel oben ist ein Tupel aus *allen* Mustern —
# bei 8 000 Seitenmustern kostete allein sein Bauen und Hashen 43 µs, bei
# jeder einzelnen geprüften Adresse, also mehr als die Prüfung selbst.
#
# Die Oberfläche hängt neue Muster auch direkt an die bestehende Liste an
# (`current.append`). Deshalb gilt die Abkürzung nur, solange Länge und
# letztes Element noch dieselben sind — sonst geht es über den langen Weg.
_filter_schnell = {}                # id(Liste) -> (Liste, Länge, Letztes, Schalter, Filter)


def medien_filter(settings):
    """Vorbereiteter Filter zu diesen Einstellungen (gemerkt)."""
    liste = settings.get("blacklisted_patterns") or ()
    schalter = (
        bool(settings.get("filter_junk_icons", True)),
        bool(settings.get("filter_custom_names", False)),
        tuple(settings.get("custom_filter_names") or ()),
        bool(settings.get("filter_svg", False)),
    )
    letztes = liste[-1] if liste else None
    eintrag = _filter_schnell.get(id(liste))
    if (eintrag is not None and eintrag[0] is liste and eintrag[1] == len(liste)
            and eintrag[2] == letztes and eintrag[3] == schalter):
        return eintrag[4]

    schluessel = (tuple(liste),) + schalter
    fertig = _filter_cache.get(schluessel)
    if fertig is None:
        fertig = MedienFilter(settings)
        # Ein paar Stände statt nur einem: seit es Muster gibt, die nur für
        # eine Seite oder einen Lauf gelten, sind zwei Listen gleichzeitig im
        # Umlauf — die der Oberfläche und die des laufenden Scans. Mit Platz
        # für genau einen Stand würden sie sich gegenseitig verdrängen, und
        # der Filter entstünde bei jedem einzelnen Treffer neu.
        # Wegwerfen kann danebengehen: der Scan baut aus mehreren Fäden, und
        # seit Sperren mitten im Lauf wirken, kommen laufend neue Stände dazu.
        # Ein verpasstes Aufräumen ist harmlos, ein Fehler hier wäre es nicht.
        if len(_filter_cache) >= 4:
            for alt in list(_filter_cache)[:1]:
                _filter_cache.pop(alt, None)
        _filter_cache[schluessel] = fertig
    if len(_filter_schnell) >= 8:
        for alt in list(_filter_schnell)[:4]:
            _filter_schnell.pop(alt, None)
    # Die Liste selbst steht mit drin: so lebt sie, solange der Eintrag lebt,
    # und ihre `id` kann nicht an eine neue Liste weitergegeben werden.
    _filter_schnell[id(liste)] = (liste, len(liste), letztes, schalter, fertig)
    return fertig


def ist_blockiert(url, settings):
    """Fällt `url` unter Blacklist, Junk-Filter, eigene Namen oder SVG-Filter?

    Gibt `(blockiert, grund)` zurück.
    """
    return medien_filter(settings).pruefen(url)


def blacklist_pruefer(settings):
    """Prüffunktion `url -> True, wenn erlaubt`."""
    return medien_filter(settings).erlaubt


SEITEN_SCHLUESSEL = "blacklist_seiten"


def seiten_schluessel(url):
    """Der Wirt einer Adresse als Schlüssel — ohne `www.`, kleingeschrieben.

    `www.beispiel.com` und `beispiel.com` sind dieselbe Seite; wer auf der
    einen etwas sperrt, meint die andere mit.
    """
    wirt = (urlparse(url or "").netloc or "").lower()
    wirt = wirt.split("@")[-1].split(":")[0]
    return wirt[4:] if wirt.startswith("www.") else wirt


def seiten_muster(settings, seiten_url):
    """Die Muster, die auf dieser Adresse gelten — Unterdomänen eingeschlossen.

    Ein gemerkter Schlüssel greift für sich selbst *und* für alles darunter:
    wer auf `beispiel.com` etwas sperrt, meint auch `bilder.beispiel.com` —
    es ist dieselbe Seite, nur ein anderer Bereich. Umgekehrt gilt es nicht:
    ein auf `bilder.beispiel.com` gesetztes Muster bleibt dort und färbt
    nicht auf die ganze Domäne ab. Die engere Wahl bleibt also die engere.

    Ohne diese Regel liefe die Sperre ins Leere, sobald die Adresse eine
    Unterdomäne trägt — und das fiele erst auf, wenn nichts gefiltert wird.
    """
    wirt = seiten_schluessel(seiten_url)
    if not wirt:
        return []
    treffer = []
    for schluessel, muster in (settings.get(SEITEN_SCHLUESSEL) or {}).items():
        schluessel = (schluessel or "").lower()
        if schluessel and (wirt == schluessel or wirt.endswith("." + schluessel)):
            treffer += list(muster or ())
    return treffer


PROFIL_SCHLUESSEL = "scan_profile"

# Scan-Tiefe 0 heisst: keine Grenze. Gecrawlt wird dann Ebene um Ebene weiter,
# bis auf der Seite keine neue Unterseite mehr auftaucht — verlassen wird der
# Wirt dabei nie, und keine Seite wird zweimal besucht.
TIEFE_UNBEGRENZT = 0


def tiefe_text(tiefe):
    """Die Tiefe zum Anzeigen: eine Zahl oder ∞."""
    tiefe = int(tiefe)
    return "∞" if tiefe <= TIEFE_UNBEGRENZT else str(tiefe)

# Was ein Profil überschreiben darf. Bewusst kurz gehalten: es geht um das,
# was sich *je Seite* wirklich unterscheidet. Threads oder Bandbreite hängen
# am eigenen Rechner und an der Leitung, nicht an der besuchten Seite — die
# gehören in die Einstellungen und nirgendwo sonst.
PROFIL_FELDER = ("depth", "scan_types", "render", "scroll_rounds", "page_timeout")


def scan_profil(settings, url):
    """Das gemerkte Profil für diese Adresse — oder `{}`.

    Wie bei den seitenbezogenen Sperrmustern greift ein Schlüssel für sich und
    alles darunter. Anders als dort gewinnt hier aber das **engste** Profil
    allein, statt sich mit den weiteren zu vermischen: Sperrmuster addieren
    sich sinnvoll, eine Scan-Tiefe nicht — zwei gleichzeitig gültige Tiefen
    wären schlicht ein Widerspruch.
    """
    wirt = seiten_schluessel(url)
    if not wirt:
        return {}
    bester, beste_laenge = {}, -1
    for schluessel, profil in (settings.get(PROFIL_SCHLUESSEL) or {}).items():
        schluessel = (schluessel or "").lower()
        if not schluessel or not isinstance(profil, dict):
            continue
        if wirt == schluessel or wirt.endswith("." + schluessel):
            if len(schluessel) > beste_laenge:
                bester, beste_laenge = profil, len(schluessel)
    return bester


def wirksame_settings(settings, seiten_url="", sitzung=()):
    """Einstellungen mit allen Mustern, die für *diesen* Scan gelten.

    Drei Reichweiten laufen hier zusammen, und keine davon braucht eine
    Änderung an der Prüfung selbst:

      * **dauerhaft** — steht wie immer in `blacklisted_patterns`,
      * **nur diese Seite** — aus `blacklist_seiten`, sofern der Wirt passt,
      * **nur dieser Scan** — `sitzung`, die nirgends abgelegt wird.

    Der Trick ist, dass der Scanner seine Muster ohnehin aus den Einstellungen
    liest, die er übergeben bekommt. Eine Kopie mit ergänzter Liste genügt
    also — `MedienFilter` bleibt unangetastet und weiss von Reichweiten nichts.

    Gibt die Einstellungen unverändert zurück, wenn nichts zu ergänzen ist:
    dann greift auch der gemerkte Filter weiter, statt neu gebaut zu werden.
    """
    dazu = list(sitzung or ())
    profil = {}
    if seiten_url:
        dazu += seiten_muster(settings, seiten_url)
        profil = scan_profil(settings, seiten_url)
    if not dazu and not profil:
        return settings

    kopie = dict(settings)
    if dazu:
        vorhanden = list(settings.get("blacklisted_patterns") or ())
        bekannt = set(vorhanden)
        kopie["blacklisted_patterns"] = vorhanden + [m for m in dazu
                                                     if m and m not in bekannt]
    # Das Profil überschreibt nur, was es selbst nennt. Ein Profil, das nur
    # die Tiefe festlegt, darf die Medienarten nicht auf einen Standardwert
    # zurückwerfen — sonst müsste man jedes Feld eintragen, um eines zu ändern.
    for feld in PROFIL_FELDER:
        if feld in profil and feld != "render":
            kopie[feld] = profil[feld]
    return kopie


def pruefe_kandidat(url, settings):
    """Würde der Scanner diese Adresse aufnehmen? `(nimmt, zeilen)`.

    Gedacht für den Einzelfall: man sieht ein Bild im Browser, es taucht im
    Scan aber nicht auf, und die Frage ist schlicht „warum nicht?". Genau diese
    Frage war bisher nur durch Ausprobieren zu beantworten.

    Geprüft wird alles, was sich **an der Adresse allein** entscheiden lässt —
    Sperrmuster und Medienart. Die Grössengrenzen bleiben aussen vor: wie gross
    eine Datei ist und wie viele Bildpunkte sie hat, steht nicht in ihrer
    Adresse, sondern erst in ihren Bytes. Darauf wird hingewiesen, statt es zu
    raten; eine erfundene Auskunft wäre hier schlimmer als gar keine.
    """
    zeilen = []
    if not url:
        return False, ["Keine Adresse angegeben."]

    blockiert, grund = ist_blockiert(url, settings)
    if blockiert:
        zeilen.append(f"Wird ausgeblendet — {grund or 'ein Filter greift'}.")
        zeilen.append("Zu ändern unter Einstellungen → Blacklist.")
        return False, zeilen

    ext, art, _quelle = medientypen.bestimme(url, standard_art="image")
    gesucht = gesuchte_arten(settings)
    if webp_als_gif(settings) and ext == ".webp" and art == "image":
        art = "gif"
    name = ARTEN_NAMEN.get(art, art)

    if art not in gesucht:
        gewaehlt = ", ".join(ARTEN_NAMEN[a] for a in MEDIEN_ARTEN if a in gesucht)
        zeilen.append(f"Gilt als {name} — gesucht wird gerade nur nach: {gewaehlt}.")
        zeilen.append('Zu ändern über die Knöpfe „Suchen nach" über der Trefferliste.')
        return False, zeilen

    zeilen.append(f"Käme als {name} in die Liste.")
    if ext == ".webp" and not webp_als_gif(settings):
        zeilen.append("Hinweis: ein animiertes WebP gilt bis zur Messung als Bild — "
                      "es taucht also nur auf, wenn auch Bilder gesucht sind.")
    zeilen.append("Noch offen sind die Grössengrenzen: wie gross die Datei ist und "
                  "wie viele Bildpunkte sie hat, zeigt sich erst beim Messen.")
    return True, zeilen


MEDIEN_ARTEN = ("image", "gif", "video")

ARTEN_NAMEN = {"image": "Bilder", "gif": "GIFs", "video": "Videos"}


def webp_als_gif(settings):
    """Sollen WebP-Dateien pauschal als GIF gelten?

    Ob ein WebP animiert ist, steht in seinem Kopf — und der ist erst da, wenn
    die Datei angefasst wurde. Bis dahin gilt es als Bild, und auf einer Seite,
    die ausschliesslich bewegte WebP zeigt, steht dann die halbe Liste unter der
    falschen Kategorie. Wer eine solche Seite vor sich hat, legt diesen Schalter
    um; für den Normalfall bleibt er aus, weil die meisten WebP im Netz
    Standbilder sind.
    """
    return bool(settings.get("webp_als_gif", False))


def gesuchte_arten(settings):
    """Welche Medienarten der Scan überhaupt aufnimmt.

    Nichts (oder nur Unbekanntes) ausgewählt heisst „alles": eine leere Auswahl
    als „nimm nichts" zu lesen ergäbe einen Scan, der garantiert nichts findet.
    """
    gewaehlt = {art for art in (settings.get("scan_types") or ()) if art in MEDIEN_ARTEN}
    return gewaehlt or set(MEDIEN_ARTEN)


def resolve_thumbnail_url(url):
    m = THUMB_REGEX.search(url)
    if m:
        return url[:m.start(1)] + m.group(2)
    return url


class ZuVieleAnfragen(Exception):
    """Der Server hat mit 429 geantwortet — er bremst, die Seite selbst ist heil.

    Eigene Ausnahme statt eines leeren Ergebnisses: eine Seite, die gerade nur
    nicht ausgeliefert wird, ist etwas anderes als eine, die es nicht gibt. Der
    Scan soll sie später noch einmal versuchen, statt sie als erledigt
    abzuhaken.
    """

    def __init__(self, url, warten=None):
        super().__init__(f"HTTP 429 bei {url}")
        self.url = url
        self.warten = warten        # Sekunden laut Retry-After, sonst None


def wartezeit_aus_kopf(kopf):
    """`Retry-After` in Sekunden — als Zahl oder als HTTP-Datum. Sonst None."""
    kopf = (kopf or "").strip()
    if not kopf:
        return None
    if kopf.isdigit():
        return int(kopf)
    try:
        ziel = parsedate_to_datetime(kopf)
    except (TypeError, ValueError, IndexError):
        return None
    return max(0, int(ziel.timestamp() - time.time()))


class UniversalWebScraper:
    # Abstand zweier Messungen beim Warten auf eine ruhige Seite. Kurz genug,
    # dass eine fertige Seite nicht bremst, lang genug für einen Browserbefehl.
    RUHE_TAKT = 0.15

    # So lange darf der Render-Thread nach einem Abbruch noch seinen DOM retten.
    # Eine Nachlade-Runde bricht innerhalb von Bruchteilen einer Sekunde ab;
    # wer nach dieser Frist nicht heraus ist, hängt und wird beendet.
    ABBRUCH_FRIST = 2.5

    def __init__(self, output_dir="scraped_content", use_selenium=False, log_callback=None,
                 proxy_pool=None, block_images=False, render_browsers=1,
                 dublette_index=None):
        self.proxy_pool = proxy_pool
        # Muss vor dem Browserstart stehen: als Chrome-Flag ist es nachträglich
        # nicht mehr umzustellen.
        self.block_images = block_images
        # Der Zielordner gehört dem Nutzer. Früher legte schon das Anlegen des
        # Scrapers darin `images`, `videos` und `gifs` an — bei jedem Scan,
        # auch ohne einen einzigen Download. Jetzt entsteht er erst, wenn die
        # erste fertige Datei ankommt, und bekommt keine Unterordner.
        self.output_dir = Path(output_dir)
        self.log_callback = log_callback or (lambda msg, level="info": print(f"[{level.upper()}] {msg}"))
        self.stop_requested = False

        # Wird erst angelegt, wenn wirklich geladen wird.
        self.teile_dir = profil_dir() / TEILE_ORDNER

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        # Der Standard von requests hält je Wirt nur 10 Verbindungen offen.
        # Scan und Download laufen mit bis zu Threads × Wirt gleichzeitig — alles
        # darüber wurde nach jedem Abruf weggeworfen („Connection pool is full")
        # und die nächste Anfrage zahlte wieder einen vollen TLS-Handshake.
        # `pool_maxsize` ist eine Obergrenze, kein Vorrat: es kostet nichts,
        # solange die Verbindungen nicht gebraucht werden.
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=VERBINDUNGEN_WIRTE, pool_maxsize=VERBINDUNGEN_JE_WIRT)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)
        # Kennstring des Render-Browsers, sobald einer läuft; bis dahin der aus
        # der Registry (siehe `USER_AGENT`).
        self._kennung_sperre = threading.Lock()
        self._kennung_angeglichen = False
        # Accept-Language der HTTP-Abrufe; übernimmt die Sprachen des
        # Render-Browsers, sobald einer läuft — beide sollen gleich klingen.
        self._sprachen = STANDARD_SPRACHEN

        # Bot-Schutz. Läuft der Scan ohne Browser und eine Seite steckt hinter
        # einer Prüfung, darf ein Render-Browser *nur für solche Seiten*
        # gestartet werden — die übrigen bleiben beim schnellen HTTP-Abruf.
        self.schutz_browser = True          # aus den Einstellungen, siehe scan_media
        # Werbung und Tracker im Render-Browser gar nicht erst laden. Aus den
        # Einstellungen (`render_block_ads`), gesetzt in scan_media.
        self.werbung_blocken = False
        self._werbesperre_gescheitert = False
        self._browser_auf_abruf = False     # gerade für eine solche Seite erlaubt
        self._schutz_browser_kaputt = False  # Start scheiterte: nicht jedes Mal neu versuchen
        self._schutz_gemeldet = set()       # Wirte, zu denen schon gewarnt wurde

        # Messwerte des laufenden Scans, für die Zeile am Ende.
        self._statistik_sperre = threading.Lock()
        self._statistik = {}

        # Bandbreitenbremse für die Downloads. Ohne eingestelltes Tempo liegt
        # sie offen im Weg und tut nichts.
        self.drossel = tempo.Drossel()
        self._abbruch_ereignis = threading.Event()

        # Schleuse vor der Auswertung: hier stehen die Seiten-Threads an, damit
        # nie mehr als eine Handvoll gleichzeitig rechnet. Siehe
        # `AUSWERTUNGEN_GLEICHZEITIG`, warum das der Unterschied zwischen einer
        # bedienbaren und einer hakenden Oberfläche ist.
        self._auswert_schleuse = threading.Semaphore(AUSWERTUNGEN_GLEICHZEITIG)

        self.use_selenium = use_selenium

        # Rate-Limit. Antwortet der Server mit 429, zieht der erste Faden die
        # Bremse: keine neue Seite fängt mehr an, die laufenden werden fertig,
        # dann wartet der Scan auf `fortsetzen`. Nur wenn der Aufrufer von
        # `scan_media` jemanden hat, der „Weiter" drücken kann — sonst stünde
        # der Scan für immer.
        self._gebremst = threading.Event()
        self._weiter = threading.Event()
        self._bremse_sperre = threading.Lock()
        self._bremse_info = None            # {"url", "warten"} des ersten 429
        self._429_weg = 0                   # übergangen, weil 429 ignoriert wird

        # Zähler für übergangene Kleinfassungen. Gefüllt wird er aus den
        # Seiten-Threads, gelesen erst am Ende des Scans.
        self._varianten_weg = 0
        self._varianten_sperre = threading.Lock()

        # Wie viel die Sperrliste weggenommen hat, und woran es lag.
        #
        # Ohne diese Zählung verschwinden gesperrte Treffer lautlos: die Liste
        # bleibt leer, und nichts sagt, dass es an einem eigenen Muster liegt.
        # Genau daran wurde ein Abend lang ein Fehler im Scanner gesucht, den es
        # nicht gab — ein früher gesetztes `*thumb.cdn.beispiel.com*` blendete
        # jede Vorschau einer ganzen Seite aus.
        self._gesperrt_weg = 0
        self._gesperrt_gruende = {}

        # Doppelte Dateien erkennen. `None` schaltet die Prüfung ab — der
        # Aufrufer entscheidet, ob er einen Index mitgibt, und damit ist die
        # Einstellung an genau einer Stelle wirksam statt an dreien.
        self.dubletten = dublette_index
        self._dubletten_weg = 0
        self._dubletten_sperre = threading.Lock()
        # Prüfsummen, deren Datei gerade abgelegt wird. Zwei Fäden mit
        # demselben Inhalt fänden sonst beide nichts im Index und legten beide ab.
        self._unterwegs = {}                # Prüfsumme -> Zielpfad
        # Adressen, die eine Dublette einer solchen unterwegs befindlichen
        # Datei waren. Der Index kennt deren Eintrag noch nicht; nachgetragen
        # wird, sobald er steht.
        self._nachtragen = {}               # Prüfsumme -> [Adressen]
        # Was vor dem Lauf schon im Zielordner lag, nach Grösse — gerechnet
        # wird erst bei Bedarf, siehe `_bestand_erfassen`.
        self._bestand = {}                  # Bytes -> [Pfade]
        self._bestand_sperren = {}          # Bytes -> Lock
        self._im_ziel = {}                  # Prüfsumme -> Pfad, davon schon gerechnet

        # Nachgereichte Downloads. Wer eine gescheiterte Datei wiederholt,
        # während der Rest noch läuft, soll nicht warten müssen, bis der ganze
        # Schwung durch ist — sie wird in den laufenden Lauf eingereiht.
        self._lauf_sperre = threading.Lock()
        self._lauf_aktiv = False
        self._nachzureichen = []
        # Einzeln abgebrochene Dateien (ihre `id`). Der Faden, der eine Datei
        # lädt, kennt deren Kennung über `_faden` — so können die Ladeschleifen
        # weit unten fragen, ob *ihre* Datei noch gewollt ist, ohne dass die
        # Kennung durch jede Funktion gereicht werden muss.
        self._einzeln_ab = set()
        self._faden = threading.local()
        # Abschnitte je grosser Datei; aus den Einstellungen (`download_abschnitte`).
        # 1 heisst: wie früher, eine Verbindung je Datei.
        self.abschnitte = 4
        # Wirte, die auf eine Abschnittsanfrage nicht mit 206 antworteten —
        # dort wird für den Rest des Laufs nicht mehr geteilt.
        self._ohne_abschnitte = set()

        # Seitenabrufe über curl_cffi — siehe `_seite_abrufen`. Angelegt beim
        # ersten Abruf; abgeschaltet, wenn die Einstellung es will oder es
        # einmal nicht klappt.
        self.chrome_tarnung = True
        self._chrome_sitzung = None
        self._chrome_sperre = threading.Lock()
        self._chrome_kaputt = False

        # Browser-Pool. Ein Browser kann nur eine Seite zur Zeit aufbauen —
        # mehrere Threads dürfen ihn also nicht gleichzeitig losschicken.
        # Statt sie an einem Schloss anstehen zu lassen, bekommt jeder Thread
        # seinen eigenen Browser, bis die erlaubte Zahl erreicht ist.
        # Aufgemacht wird nur bei Bedarf: bei Scan-Tiefe 1 fragt genau ein
        # Thread nach einem, also bleibt es dort immer bei einem einzigen.
        self.render_browsers = max(1, int(render_browsers or 1))
        self._browser_cond = threading.Condition()
        self._browser_frei = []             # einsatzbereit, von niemandem belegt
        self._browser_alle = []             # alle lebenden, auch die belegten
        self._browser_max = self.render_browsers    # sinkt, wenn Starten scheitert
        self._browser_start = 0             # Startvorgänge, die gerade laufen
        self._render_aktiv = 0              # so viele Threads hängen gerade am Browser
        # Gesetzt, solange *kein* Seitenaufbau läuft. Daran erkennt der Abbruch,
        # ob noch jemand am Browser hängt — siehe `_abbruch_beenden`.
        self._render_fertig = threading.Event()
        self._render_fertig.set()
        self._abbruch_thread = None         # räumt nach einem Abbruch auf

        # Was der Render-Browser sich beim Besuch einer Seite erarbeitet hat:
        # Kekse je Domain und der Kennstring, unter dem er sie bekommen hat.
        #
        # yt-dlp ist ein eigener Prozess mit eigenem HTTP-Stapel — es weiss von
        # dem Browser nichts. Bei einer Seite hinter einer Cloudflare-Prüfung
        # heisst das: der Browser kommt durch, yt-dlp bekommt 403 und meldet, es
        # finde kein Video. Das ist irreführend, denn gesucht hat es nie — es
        # stand vor der Tür. Deshalb wird der einmal erworbene Zutritt hier
        # aufgehoben und an yt-dlp weitergereicht.
        #
        # Der Kennstring muss mitgehen: `cf_clearance` gilt nur zusammen mit
        # dem, unter dem es ausgestellt wurde. Ein Keks allein nützt nichts.
        # Die Kekse selbst liegen im `keksglas` — prozessweit, weil sie an einer
        # Stelle erworben und an einer anderen gebraucht werden. Hier steht nur,
        # was daraus schon als Datei für yt-dlp geschrieben wurde, samt dem
        # Stand, zu dem das geschah: ändert sich der Bestand, ist die Datei alt.
        self._rotation_gemeldet = False     # der Hinweis auf wechselnde Leitungen
        self._kekse_sperre = threading.Lock()
        self._keks_dateien = {}             # Domain -> (Datei, Stand)

        # Medienadressen, die der Browser beim Aufbau einer Seite tatsächlich
        # angefordert hat — abgelesen am Netzwerkprotokoll von Chrome. Das ist
        # der Weg zu Seiten, deren Aufbau yt-dlp nicht kennt: was der Player
        # abspielt, steht in keinem Tag und in keinem JSON, sondern geht erst
        # zur Laufzeit über die Leitung.
        self._netz_streams = {}             # Seitenadresse -> Liste von Adressen
        self._api_treffer = {}              # Seitenadresse -> [(Adresse, Titel)]
        self._netz_sperre = threading.Lock()

        # Nachladen per Scroll und „Mehr laden"; aus scan_media überschrieben.
        self.scroll_rounds = 10
        self.scroll_pause = 1.2
        self.page_timeout = 20      # Sekunden je Seite, für Aufbau und Nachladen

        if self.use_selenium:
            self._init_selenium()

    def log(self, message, level="info"):
        self.log_callback(message, level)

    def stop(self):
        self.stop_requested = True
        # Fäden, die gerade an der Bremse warten, sofort wecken — sonst sässe
        # ein Abbruch bei langsamem Tempo noch Sekunden in der Wartezeit fest.
        self._abbruch_ereignis.set()
        # Ein pausierter Scan wartet auf „Weiter" — auch ihn sofort wecken.
        self._weiter.set()
        self.log("Stoppen angefordert …", "warning")

        treiber = self._browser_einsammeln()
        if treiber:
            self._abbruch_thread = threading.Thread(
                target=self._abbruch_beenden, args=(treiber,), daemon=True)
            self._abbruch_thread.start()

    def abbrechen_einzeln(self, kennung):
        """Nur diese eine Datei abbrechen; der Rest lädt weiter.

        Wartet sie noch, fängt sie gar nicht erst an. Läuft sie, endet sie beim
        nächsten Datenbrocken (bzw. bei yt-dlp bei der nächsten Ausgabezeile).
        Das halb geladene Stück bleibt liegen: „Erneut versuchen" setzt dort an.
        """
        with self._lauf_sperre:
            self._einzeln_ab.add(kennung)

    def _einzeln_abgebrochen(self):
        """Wurde die Datei, die dieser Faden gerade lädt, einzeln abgebrochen?"""
        kennung = getattr(self._faden, "kennung", None)
        return kennung is not None and kennung in self._einzeln_ab

    def _abbruch_gewollt(self):
        return self.stop_requested or self._einzeln_abgebrochen()

    def fortsetzen(self):
        """Einen wegen 429 pausierten Scan weiterlaufen lassen."""
        self._weiter.set()

    def _browser_einsammeln(self):
        """Alle Browser aus der Buchführung nehmen und zurückgeben."""
        with self._browser_cond:
            treiber = list(self._browser_alle)
            self._browser_alle.clear()
            self._browser_frei.clear()
            # Wer gerade auf einen freien Browser wartet, soll sofort merken,
            # dass abgebrochen wurde, statt seine Frist abzusitzen.
            self._browser_cond.notify_all()
        return treiber

    def _abbruch_beenden(self, treiber_liste):
        """Den Render-Threads kurz Zeit lassen, dann die Browser schliessen.

        Zwei Fälle, die sich widersprechen. Hängt ein Browser mitten in einem
        Seitenaufbau, sieht er kein Flag — nur das Abschiessen des Prozesses
        bricht den wartenden Aufruf im Scan-Thread ab. Läuft er dagegen gerade
        durch die Nachlade-Runden, dann steht der DOM längst voll, und ein
        sofortiger Abschuss würfe genau das weg, was im Protokoll schon zu
        sehen war. Deshalb wird erst gewartet, ob die Threads von selbst
        herauskommen und ihren DOM abliefern — und nur wenn einer hängt, wird
        hart beendet. Gewartet wird auf alle gemeinsam: die Frist gilt für den
        Abbruch, nicht je Browser.

        Nicht der Scan-Thread selbst: der Abbruch muss auch dann durchgehen,
        wenn dort nichts mehr weiterläuft.
        """
        entkommen = self._render_fertig.wait(self.ABBRUCH_FRIST)
        self.use_selenium = False
        self._browser_auf_abruf = False
        if not entkommen:
            self.log("Browser antwortet nicht mehr — wird beendet", "warning")
        self._alle_beenden(treiber_liste, hart=not entkommen)

    @classmethod
    def _alle_beenden(cls, treiber_liste, hart=False, frist=5.0):
        """Mehrere Browser gleichzeitig schliessen.

        Jedes `quit` wartet auf seinen Prozess. Nacheinander würde sich das
        aufsummieren und den Abbruch beziehungsweise das Ende eines Scans
        merklich in die Länge ziehen.
        """
        threads = [threading.Thread(target=cls._quit_driver, args=(treiber, hart),
                                    daemon=True)
                   for treiber in treiber_liste]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(frist)

    @classmethod
    def _quit_driver(cls, treiber, hart=False):
        """Browser schliessen. `hart` schiesst vorher den Treiberprozess ab.

        Nach einem sanften `quit` wird nachgesehen, ob der Prozess wirklich
        endet. Er tut es nicht, wenn die Verbindung schon hin war — `quit`
        schluckt den Fehler, und ein headless Chrome bliebe für immer im
        Speicher stehen. Beim Abbrechen mehrerer Browser summiert sich das.

        Am Ende steht in jedem Fall der Kehraus über den Marker: erst er macht
        das Aufräumen verlässlich. Den Chromedriver samt Baum abzuschiessen
        genügt nicht, weil `--headless=new` den eigentlichen Browser in einen
        Prozessbaum stellt, der sich vom Driver ablöst — der ist dann keine
        „Unterhaltung" mehr und übersteht `taskkill /T`.
        """
        if hart:
            cls._kill_service(treiber)
        try:
            treiber.quit()
        except Exception:
            pass

        # Das Vorschaltglied gehört diesem Browser. Bleibt es offen, sammelt
        # sich je gestartetem Browser ein lauschender Socket an.
        relais = getattr(treiber, "_relais", None)
        if relais is not None:
            relais.stop()

        if not hart:
            prozess = cls._service_prozess(treiber)
            if prozess is not None:
                ende = time.monotonic() + 3.0
                while time.monotonic() < ende:
                    if prozess.poll() is not None:
                        break             # Driver sauber beendet
                    time.sleep(0.1)
                else:
                    cls._kill_service(treiber)

        cls._profil_kehraus(treiber)

    @staticmethod
    def _profil_kehraus(treiber):
        """Was unter dem Profil dieses Browsers noch läuft, kommt jetzt weg."""
        profil = getattr(treiber, "_reuse_profil", None)
        if not profil:
            return
        try:
            prozesse.aufraeumen(profil)
        except Exception:
            pass
        prozesse.profil_weg(profil)

    @staticmethod
    def _service_prozess(treiber):
        """Der Prozess des Chromedrivers — None, wenn es keinen (mehr) gibt."""
        try:
            return treiber.service.process
        except Exception:
            return None

    @staticmethod
    def _kill_service(treiber):
        """Den Chromedriver abschiessen.

        `quit()` allein genügt beim Abbrechen nicht: Selenium schickt Befehle
        über eine einzige Verbindung, und ein neuer Befehl stellt sich brav
        hinter den hängenden. Erst wenn der Prozess weg ist, bricht der
        wartende Aufruf im Scan-Thread sofort ab. Unter Windows muss der
        ganze Prozessbaum dran glauben, sonst bleibt der Chrome dahinter
        als Waise zurück.
        """
        prozess = UniversalWebScraper._service_prozess(treiber)
        if prozess is None or prozess.poll() is not None:
            return
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(prozess.pid)],
                               capture_output=True, timeout=15,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                prozess.kill()
        except Exception:
            pass

    def _pick_proxy(self):
        """Nächsten Proxy holen. Bewusst ohne die Session zu verändern —
        Scan und Download laufen in ThreadPools, deshalb wird der Proxy
        pro Request übergeben."""
        if not self.proxy_pool:
            return None
        return self.proxy_pool.next_proxy()

    def _init_selenium(self):
        """Den ersten Browser aufmachen — die weiteren erst, wenn sie gebraucht
        werden. Scheitert schon dieser, läuft der ganze Scan über HTTP."""
        self.log("Initialisiere Selenium WebDriver (Headless) …", "info")
        treiber = self._neuer_browser()
        if treiber is None:
            self.use_selenium = False
            return
        with self._browser_cond:
            self._browser_alle.append(treiber)
            self._browser_frei.append(treiber)
        self.log("Selenium WebDriver bereit.", "success")

    def _neuer_browser(self):
        """Einen headless Chrome starten. None, wenn das nicht klappt."""
        try:
            from selenium import webdriver
            from selenium.webdriver.chrome.options import Options

            proxy = self._pick_proxy()

            chrome_options = Options()
            chrome_options.add_argument("--headless=new")
            chrome_options.add_argument("--no-sandbox")
            chrome_options.add_argument("--disable-dev-shm-usage")
            chrome_options.add_argument("--disable-gpu")
            chrome_options.add_argument("--window-size=1920,1080")
            # Ballast, den ein Scanner nie braucht — jedes Stück davon kostet
            # beim Start und bei jedem Seitenaufbau Zeit.
            for flag in ("--disable-extensions", "--disable-sync", "--no-first-run",
                         "--no-default-browser-check", "--disable-default-apps",
                         "--disable-background-networking", "--disable-component-update",
                         "--metrics-recording-only", "--mute-audio",
                         "--disable-backgrounding-occluded-windows",
                         "--disable-notifications"):
                chrome_options.add_argument(flag)
            # Headless-Chrome nennt sich von sich aus „HeadlessChrome" — und
            # Seiten hinter einem Bot-Schutz liefern darauf ein leeres Gerippe
            # aus. Auf einer getesteten Seite waren das 29 kB statt 495 kB: das `<video>`
            # kam ohne `src` an, `_brauchbar` verwarf die Seite, und übrig
            # blieb der HTTP-Abruf ohne JavaScript. Der findet nur noch, was
            # schon im Quelltext steht — die Teilen-Fassung aus dem `og:video`
            # und dem ld+json der Seite, nicht die Datei des Players.
            #
            # Es ist derselbe Kennstring, den auch die HTTP-Abrufe benutzen.
            # Damit sehen beide Wege dieselbe Seite; unterschiedliche Kennungen
            # auf einer Domain sind ohnehin das, was auffällt.
            #
            # Die Version kommt aus der Registry, nicht mehr fest aus dem
            # Quelltext. Nach dem Start gleicht `_kennung_angleichen` sie
            # zusätzlich an den tatsächlich laufenden Chrome an und setzt die
            # Client-Hints, die dieser Schalter nicht erreicht.
            chrome_options.add_argument(f"--user-agent={USER_AGENT}")
            if self.block_images:
                # Die Adressen stehen im DOM, lange bevor ein Byte des Bildes da
                # ist — für den Scan sind die Bilddaten also Ballast. Nicht
                # voreingestellt: ganz wenige Seiten hängen ihr Nachladen an
                # `onload` eines Bildes und liefern dann weniger.
                chrome_options.add_argument("--blink-settings=imagesEnabled=false")
                self.log("Render-Browser lädt keine Bilddaten (nur Adressen)", "info")
            # „eager": `get` kehrt zurück, sobald das DOM steht, statt auf jedes
            # Bild, Werbeskript und Zählpixel zu warten. Für einen Scanner, der
            # ohnehin nur Adressen aus dem DOM liest, ist das Warten sinnlos —
            # und genau daran hing der Scan früher minutenlang fest.
            chrome_options.page_load_strategy = "eager"
            # Chrome soll mitschreiben, was über die Leitung geht. Ohne das
            # bleibt eine reine Streaming-Seite stumm: der Player baut seine
            # Adresse zur Laufzeit zusammen, sie steht in keinem Tag und in
            # keinem JSON, und ein Blick ins fertige DOM findet nichts. Im
            # Netzwerkprotokoll steht sie.
            #
            # Der Puffer läuft nicht voll: er wird beim Auslesen geleert, und
            # ausgelesen wird nach jeder Seite.
            chrome_options.set_capability(
                "goog:loggingPrefs", {"performance": "ALL"})
            # Ein Rahmen von fremder Domain läuft in Chrome als eigener
            # Prozess, und dessen Verkehr fehlt im Protokoll — ausgerechnet
            # der eingebettete Player. Auf einer getesteten Seite: ohne die Schalter
            # keine einzige Anfrage aus den zehn Rahmen, mit ihnen `kt_player.js`
            # und alle zehn Videodateien. `--disable-features` allein reichte
            # nicht. Die Trennung schützt Seiten voreinander im Browser eines Menschen;
            # dieser hier hat ein Wegwerfprofil und keine Anmeldungen.
            chrome_options.add_argument("--disable-site-isolation-trials")
            chrome_options.add_argument(
                "--disable-features=IsolateOrigins,site-per-process")
            # Eigenes Profilverzeichnis unter unserem Marker-Pfad. Es steht
            # damit in der Befehlszeile des Chrome-Prozesses, und daran ist er
            # später zweifelsfrei als unserer zu erkennen — auch dann, wenn
            # `quit` nicht mehr greift oder die App hart abgebrochen ist.
            profil = prozesse.neues_profil()
            chrome_options.add_argument(f"--user-data-dir={profil}")

            # Über dieselbe Leitung wie der Rest. Ohne das rendert der Browser
            # von der eigenen Adresse aus, während die Downloads über den Proxy
            # laufen — und wo eine Seite nur über den Proxy aufgeht, bekommt
            # gerade der Browser sie nicht zu sehen. Der Proxy bleibt an diesem
            # Browser hängen: die Kekse, die er sich erarbeitet, gelten nur über
            # ihn.
            relais = None
            if proxy is not None:
                if proxy.username:
                    # Zugangsdaten nimmt Chrome in dieser Angabe nicht entgegen
                    # — dafür steht das Vorschaltglied davor. Es gehört zu
                    # diesem Browser und wird mit ihm zugemacht.
                    relais = proxy_relay.ProxyRelay(proxy, self.log)
                    try:
                        ziel = relais.start()
                    except OSError as e:
                        self.log(f"Proxy-Vorschaltglied liess sich nicht "
                                 f"aufmachen ({e}) — der Render-Browser läuft "
                                 f"ohne Proxy.", "warning")
                        relais, proxy = None, None
                    else:
                        chrome_options.add_argument(f"--proxy-server={ziel}")
                else:
                    chrome_options.add_argument(
                        f"--proxy-server={proxy.scheme}://{proxy.host}:{proxy.port}")

            try:
                treiber = webdriver.Chrome(options=chrome_options)
            except Exception:
                if relais is not None:
                    relais.stop()
                raise
            treiber._reuse_profil = str(profil)
            self._kennung_angleichen(treiber)
            # Woher dieser Browser ins Netz geht. Wird zusammen mit seinen
            # Keksen aufgehoben und an yt-dlp weitergereicht — dort in der
            # vollen Schreibweise samt Zugangsdaten, denn yt-dlp kommt damit
            # zurecht und braucht kein Vorschaltglied.
            treiber._route = proxy.url() if proxy is not None else ""
            # Muss mit dem Browser zugemacht werden, sonst bleibt ein lauschender
            # Socket je gestartetem Browser zurück.
            treiber._relais = relais
            self._apply_timeouts(treiber)
            if proxy is not None:
                self.log(f"Render-Browser läuft über {proxy.label}", "info")
            return treiber
        except Exception as e:
            self.log(f"Selenium nicht verfügbar ({e}). Fallback auf HTTP-Requests.", "error")
            return None

    def _kennung_angleichen(self, treiber):
        """Kennstring und Client-Hints des Browsers auf seine echte Version setzen.

        Der Start-Schalter `--user-agent` nimmt die Version aus der Registry.
        Selenium kann aber auch einen anderen Chrome starten (etwa ein von
        Selenium Manager geholtes „Chrome for Testing"), und die Client-Hints
        (`sec-ch-ua`) nennt der Schalter gar nicht — dort stünde weiter
        „HeadlessChrome". Beides wird hier per DevTools nachgezogen, bevor die
        erste Seite geladen wird.

        Weicht die Version ab, übernehmen auch die HTTP-Abrufe den Kennstring
        des Browsers: beide Wege sollen sich auf einer Domain gleich ausweisen.
        """
        global USER_AGENT
        try:
            volle = str(treiber.capabilities.get("browserVersion") or "")
        except Exception:
            volle = ""
        if not re.match(r"^\d+\.", volle):
            return
        kennung = _kennstring_bauen(volle.split(".")[0])
        try:
            treiber.execute_cdp_cmd("Emulation.setUserAgentOverride", {
                "userAgent": kennung,
                "platform": "Win32",
                "userAgentMetadata": kennungs_metadaten(volle),
            })
        except Exception as e:
            self.log(f"Kennstring des Render-Browsers liess sich nicht setzen "
                     f"({e}) — er läuft mit dem Start-Schalter weiter.", "warning")
            return
        try:
            sprachen = [str(s) for s in
                        (treiber.execute_script("return navigator.languages;") or [])
                        if s][:5]
        except Exception:
            sprachen = []
        with self._kennung_sperre:
            if sprachen:
                self._sprachen = ",".join(
                    s if i == 0 else f"{s};q={1 - i / 10:.1f}"
                    for i, s in enumerate(sprachen))
            if kennung != self.session.headers.get("User-Agent"):
                self.session.headers["User-Agent"] = kennung
                USER_AGENT = kennung
            if not self._kennung_angeglichen:
                self._kennung_angeglichen = True
                self.log(f"Render-Browser: Chrome {volle} — Kennstring und "
                         f"Client-Hints angeglichen", "info")

    def _apply_timeouts(self, treiber=None):
        """Harte Grenzen setzen — ohne sie wartet Selenium unbegrenzt.

        Ohne Angabe für alle lebenden Browser: `scan_media` stellt die Grenzen
        aus den Einstellungen neu, und das muss auch die schon offenen treffen.
        """
        if treiber is not None:
            ziele = [treiber]
        else:
            with self._browser_cond:
                ziele = list(self._browser_alle)
        for ziel in ziele:
            try:
                ziel.set_page_load_timeout(self.page_timeout)
                # Knapp halten: hängt die Seite noch an einer Ressource, wartet
                # *jeder* Skriptaufruf diese Spanne ab. Aus zehn Aufrufen würden
                # sonst Minuten.
                ziel.set_script_timeout(min(8, self.page_timeout))
            except Exception:
                pass

    def _browser_holen(self):
        """Einen freien Browser übernehmen — notfalls einen neuen aufmachen.

        Sind schon alle erlaubten unterwegs, wird gewartet: sobald eine Seite
        fertig ist, wird einer frei. Auf HTTP zurückzufallen, nur weil gerade
        alle beschäftigt sind, würde die Seite ohne JavaScript auswerten — das
        wäre schlechter als ein paar Sekunden zu warten. Erst wenn niemand
        innerhalb der Frist frei wird, holt der Aufrufer die Seite regulär.
        """
        ende = time.monotonic() + self.page_timeout + 30
        while True:
            with self._browser_cond:
                if self.stop_requested or not self._browser_erlaubt():
                    return None
                if self._browser_frei:
                    return self._browser_frei.pop()

                if len(self._browser_alle) + self._browser_start >= self._browser_max:
                    rest = ende - time.monotonic()
                    if rest <= 0 or not self._browser_cond.wait(rest):
                        self.log("Kein Render-Browser wurde frei — hole die Seite "
                                 "regulär", "warning")
                        return None
                    continue                  # von vorn: vielleicht ist einer frei
                # Platz im Pool. Der Startvorgang belegt ihn, solange er läuft.
                self._browser_start += 1

            treiber = self._neuer_browser()    # dauert ~1 s, deshalb ohne Lock

            with self._browser_cond:
                self._browser_start -= 1
                if treiber is None:
                    # Klappt das Starten jetzt nicht, klappt es gleich auch
                    # nicht — typischerweise ist der Arbeitsspeicher voll.
                    # Also die Obergrenze auf das senken, was schon läuft, und
                    # mit diesen Browsern weiterarbeiten.
                    self._browser_max = max(1, len(self._browser_alle))
                    self._browser_cond.notify_all()
                    if not self._browser_alle:
                        # Ohne einen einzigen Browser hat Rendern keinen Sinn.
                        self.use_selenium = False
                        self._browser_auf_abruf = False
                        self._schutz_browser_kaputt = True
                        return None
                    self.log(f"Weiterer Render-Browser liess sich nicht starten — "
                             f"es bleibt bei {self._browser_max}", "warning")
                    continue
                self._browser_alle.append(treiber)
                anzahl = len(self._browser_alle)

            if anzahl > 1:
                self.log(f"{anzahl}. Render-Browser gestartet "
                         f"(erlaubt: {self._browser_max})", "info")
            return treiber

    def _browser_zurueck(self, treiber, kaputt=False):
        """Browser wieder freigeben — oder aus dem Pool nehmen, wenn er hin ist."""
        with self._browser_cond:
            if kaputt or self.stop_requested:
                if treiber in self._browser_alle:
                    self._browser_alle.remove(treiber)
            else:
                self._browser_frei.append(treiber)
            # Weckt sowohl die, die auf einen freien Browser warten, als auch
            # die, die auf einen Platz zum Starten warten.
            self._browser_cond.notify_all()
        if kaputt:
            # Nicht hier warten: `quit` auf einem toten Browser kann hängen.
            threading.Thread(target=self._quit_driver, args=(treiber, True),
                             daemon=True).start()

    def _render_beginnt(self):
        with self._browser_cond:
            self._render_aktiv += 1
            self._render_fertig.clear()

    def _render_endet(self):
        with self._browser_cond:
            self._render_aktiv = max(0, self._render_aktiv - 1)
            if not self._render_aktiv:
                self._render_fertig.set()

    def _get_page_content(self, url):
        if self.stop_requested:
            return None
        if self.use_selenium:
            treffer = self._selenium_page(url)
            # Steht nach dem Abwarten noch die Prüfseite da, bringt auch der
            # HTTP-Abruf nichts — er stünde vor derselben Tür, nur ohne
            # JavaScript. Melden statt still 0 Medien.
            schutz = bot_schutz(treffer)
            if schutz:
                self._schutz_melden(url, schutz)
                return None
            if self.stop_requested:
                # Abgebrochen — aber der Browser hatte die Seite schon (teils)
                # aufgebaut. Was da ist, wird ausgewertet; wegwerfen hiesse, dem
                # Nutzer die Treffer vorzuenthalten, die er im Protokoll
                # mitgezählt hat. Nachholen per HTTP wäre dagegen falsch: er
                # will ja gerade nicht mehr, dass etwas geladen wird.
                if _brauchbar(treffer):
                    self.log("Abgebrochen — der bereits aufgebaute Seiteninhalt "
                             "wird noch ausgewertet", "info")
                    return treffer
                return None
            if _brauchbar(treffer):
                return treffer
            if treffer is not None:
                # Der Browser blieb an einer Ressource hängen und gab ein
                # leeres Gerippe zurück. Ein schlichter HTTP-Abruf liefert dann
                # meist mehr als gar nichts.
                self.log("Browser lieferte kein brauchbares HTML — "
                         "hole die Seite regulär nach", "warning")

        proxy = self._pick_proxy()
        via = f" (über {proxy.host}:{proxy.port})" if proxy else ""
        self.log(f"Lade Seite: {url}{via}", "info")
        # Was ein Render-Browser auf dieser Domain an Zutritt erworben hat,
        # gilt auch hier, wenn Leitung und Kennstring passen.
        self._kekse_fuer_http(url, proxy)
        response, fehler = None, None
        for versuch in range(SEITEN_VERSUCHE):
            if versuch:
                if self.stop_requested:
                    return None
                self._zaehlen("wiederholt")
                time.sleep(0.6 * versuch)
            try:
                response = self._seite_abrufen(
                    url, seiten_kopf(self._sprachen),
                    proxy.requests_dict() if proxy else None)
            except _ZEIT_FEHLER as e:
                # Auch `ConnectTimeout` landet hier, obwohl es zugleich ein
                # ConnectionError ist — gewollt, siehe `SEITEN_VERSUCHE`.
                response, fehler = None, e
                break
            except _VERBINDUNGS_FEHLER as e:
                # Verbindung abgebrochen oder zurückgesetzt: kommt bei vielen
                # gleichzeitigen Abrufen vor und klappt beim zweiten Mal meist.
                response, fehler = None, e
                continue
            except Exception as e:
                response, fehler = None, e
                break
            if (response.status_code in WIEDERHOLEN_BEI
                    and not bot_schutz(response.text, response.status_code,
                                       response.headers)):
                fehler = requests.HTTPError(
                    f"{response.status_code} {getattr(response, 'reason', '') or ''}")
                continue
            fehler = None
            break

        if response is None:
            if self.proxy_pool:
                self.proxy_pool.report_failure(proxy)
            self.log(f"Fehler beim Abrufen der Seite {url}: {fehler}", "error")
            return None

        if response.status_code == 429:
            # Kein Fehler des Proxys: er hat geliefert, nur eben die
            # Absage. Ihn dafür abzuwerten nähme eine funktionierende
            # Leitung aus dem Rennen.
            raise ZuVieleAnfragen(url, wartezeit_aus_kopf(
                response.headers.get("Retry-After")))

        schutz = bot_schutz(response.text, response.status_code, response.headers)
        if schutz:
            # Auch das ist kein Fehler des Proxys.
            if self.proxy_pool:
                self.proxy_pool.report_success(proxy)
            return self._hinter_schutz(url, schutz, proxy)

        try:
            response.raise_for_status()
        except Exception as e:
            if self.proxy_pool:
                self.proxy_pool.report_failure(proxy)
            self.log(f"Fehler beim Abrufen der Seite {url}: {e}", "error")
            return None
        if self.proxy_pool:
            self.proxy_pool.report_success(proxy)
        return response.text

    def _chrome_holen(self):
        """Die curl_cffi-Sitzung — oder None, wenn requests zum Zug kommt."""
        if chrome_http is None or not self.chrome_tarnung or self._chrome_kaputt:
            return None
        with self._chrome_sperre:
            if self._chrome_sitzung is None:
                try:
                    # Eine Sitzung für alle Fäden: curl_cffi hält je Faden einen
                    # eigenen curl-Griff (`use_thread_local_curl`), die
                    # Verbindungen werden trotzdem wiederverwendet.
                    self._chrome_sitzung = chrome_http.Session(impersonate="chrome")
                except Exception as e:
                    self._chrome_aus(e)
                    return None
                self.log("HTTP-Abrufe mit Chrome-Fingerabdruck (curl_cffi)", "info")
            return self._chrome_sitzung

    def _chrome_aus(self, fehler):
        if not self._chrome_kaputt:
            self._chrome_kaputt = True
            self.log(f"Chrome-Fingerabdruck nicht nutzbar ({fehler}) — "
                     "Seiten werden wieder über requests geladen.", "warning")

    def _seite_abrufen(self, url, kopf, proxies):
        """Eine Seite per HTTP holen — wenn möglich mit Chrome-Fingerabdruck.

        `requests` verrät sich schon beim Verbindungsaufbau: TLS-Handshake und
        fehlendes HTTP/2 sehen bei jedem Python-Skript gleich aus, und
        Bot-Schutz lehnt genau diesen Fingerabdruck ab — egal, was im
        User-Agent steht. curl_cffi baut die Verbindung wie Chrome auf.

        Nur für Seiten. Downloads bleiben bei requests: sie brauchen Streaming
        und Fortsetzen, und dort ist der Fingerabdruck selten das Problem.
        Kekse fliessen in beide Richtungen, damit Downloads weiterhin haben,
        was die Seite gesetzt hat (Altersabfrage, Hotlink-Schutz).
        """
        sitzung = self._chrome_holen()
        if sitzung is None:
            return self.session.get(url, timeout=12, headers=kopf, proxies=proxies)
        try:
            antwort = sitzung.get(url, timeout=12, headers=kopf, proxies=proxies,
                                  allow_redirects=True)
        except (_ZEIT_FEHLER + _VERBINDUNGS_FEHLER):
            raise
        except Exception as e:
            # Etwas, das mit requests ginge (etwa eine Proxy-Art, die curl so
            # nicht nimmt) — einmal melden, dann wie früher.
            self._chrome_aus(e)
            return self.session.get(url, timeout=12, headers=kopf, proxies=proxies)
        try:
            for keks in antwort.cookies.jar:
                self.session.cookies.set_cookie(keks)
        except Exception:
            pass
        return antwort

    def _hinter_schutz(self, url, schutz, proxy):
        """Eine Seite, die per HTTP nur die Bot-Prüfung zeigt.

        Läuft der Scan ohne Browser, wird für genau diese Seite einer
        gestartet: der führt das JavaScript der Prüfung aus. Die übrigen
        Seiten bleiben beim schnellen HTTP-Abruf. Den erworbenen Zutritt
        bekommt danach auch die HTTP-Sitzung — vielleicht reicht er ihr schon
        für die nächsten Seiten derselben Domain.
        """
        if self.use_selenium or not self.schutz_browser or self._schutz_browser_kaputt:
            ausweg = ("" if self.use_selenium else
                      "Mit „JavaScript rendern\" kommt der Scanner oft durch.")
            self._schutz_melden(url, schutz, ausweg)
            return None
        if not self._browser_auf_abruf:
            self.log(f"{schutz}-Prüfung auf {urlparse(url).netloc} — öffne "
                     "einen Render-Browser für die geschützten Seiten", "info")
            self._browser_auf_abruf = True
        html = self._selenium_page(url)
        if bot_schutz(html) or html is None:
            self._schutz_melden(url, schutz)
            return None
        self._kekse_fuer_http(url, proxy)
        return html

    def _dom_holen(self, treiber):
        """Den aufgebauten Seitentext abholen. Leer, wenn der Browser weg ist."""
        try:
            return treiber.page_source
        except Exception:
            return ""

    def _selenium_page(self, url):
        """Eine Seite im echten Browser laden. None heisst „nimm HTTP".

        Läuft eine Seite in die Zeitgrenze, wird sie nicht verworfen: das
        halbfertige DOM enthält meist schon alle Adressen. Abgebrochen wird nur
        das Warten, nicht das Ergebnis. Für einen Abbruch durch den Nutzer gilt
        dasselbe — was im Browser steht, wird noch abgeholt und ausgewertet.
        """
        from selenium.common.exceptions import TimeoutException, WebDriverException
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        if self.stop_requested or not self._browser_erlaubt():
            return None
        treiber = self._browser_holen()
        if treiber is None:
            return None

        # Ab hier hängt dieser Thread am Browser. Der Abbruch wartet darauf,
        # dass alle hier heraus sind, bevor er die Prozesse beendet.
        kaputt = False
        self._render_beginnt()
        try:
            self.log(f"Lade Seite mit Selenium: {url}", "info")
            self._werbung_sperren(treiber, url)
            try:
                treiber.get(url)
            except TimeoutException:
                self.log(f"Seite lud länger als {self.page_timeout} s — "
                         "Rest wird abgeschnitten", "warning")
                self._stop_loading(treiber)
            except WebDriverException as e:
                # Fenster zu, Treiber abgeschossen oder Verbindung weg. Dieser
                # Browser ist erledigt; die Seite holt der Aufrufer regulär.
                kaputt = True
                if not self.stop_requested:
                    self.log(f"Render-Browser ausgefallen, hole die Seite regulär: "
                             f"{str(e).splitlines()[0][:120]}", "warning")
                return None

            try:
                WebDriverWait(treiber, min(10, self.page_timeout)).until(
                    EC.presence_of_element_located((By.TAG_NAME, "body")))
            except Exception:
                pass                      # ohne <body> gibt es gleich ohnehin nichts

            # Vor dem Nachladen: eine Absageseite durchzuscrollen kostet
            # Sekunden und findet nichts.
            if self._dokument_status(treiber) == 429:
                # Das Protokoll leeren, sonst ginge der Verkehr dieser Seite der
                # nächsten zu, die der Browser aufbaut.
                try:
                    treiber.get_log("performance")
                except Exception:
                    pass
                raise ZuVieleAnfragen(url)

            # Bot-Prüfung: die meisten lösen sich nach ein paar Sekunden
            # JavaScript von selbst und leiten auf die eigentliche Seite weiter.
            # Ohne Abwarten würde genau die Prüfseite ausgewertet — 0 Medien.
            schutz = bot_schutz(self._dom_holen(treiber),
                                self._dokument_status(treiber))
            if schutz and not self._schutz_abwarten(treiber, url, schutz):
                # Nicht durchgekommen: kein Nachladen, kein Netzprotokoll —
                # was dort steht, gehört zur Prüfseite. Der Aufrufer erkennt
                # die Seite an ihrem Inhalt und meldet sie.
                try:
                    treiber.get_log("performance")
                except Exception:
                    pass
                return self._dom_holen(treiber)

            try:
                self._warte_auf_ruhe(treiber, min(2.0, self.page_timeout / 10))
                self._load_everything(treiber)
            except WebDriverException as e:
                kaputt = True
                if not self.stop_requested:
                    self.log(f"Render-Browser ausgefallen, hole die Seite regulär: "
                             f"{str(e).splitlines()[0][:120]}", "warning")
                    return None
            # Beides muss hier stehen, solange der Browser noch uns gehört: was
            # er sich an Zutritt erarbeitet und was er an Medien angefordert
            # hat, ist mit seiner Rückgabe sonst nicht mehr abzufragen.
            self._kekse_sichern(treiber, url)
            # Einmal auslesen, zweimal auswerten: das Auslesen leert den Puffer.
            eintraege = self._netz_protokoll(treiber)
            if self.werbung_blocken:
                gesperrt = sum(1 for e in eintraege
                               if '"blockedReason":"inspector"' in e.get("message", ""))
                if gesperrt:
                    self._zaehlen("werbung", gesperrt)
            self._netz_ernten(treiber, url, eintraege)
            self._api_ernten(treiber, url, eintraege)
            return self._dom_holen(treiber)
        finally:
            self._render_endet()
            self._browser_zurueck(treiber, kaputt)

    def _werbung_sperren(self, treiber, url):
        """Werbe- und Tracker-Domains für diesen Browser sperren — oder freigeben.

        Je Seite geprüft, weil die eigene Domain der Seite frei bleiben muss und
        ein Browser nacheinander verschiedene Seiten aufbaut. Neu gesetzt wird
        nur, wenn sich etwas ändert; meist ist es dieselbe Domain wie eben.

        Gesperrte Anfragen schickt Chrome gar nicht erst ab. Auf Seiten mit
        Dutzenden Werbeskripten, Zählpixeln und VAST-Werbevideos ist das der
        grösste Teil der Ladezeit — und die Werbevideos landen auch nicht mehr
        als vermeintliche Treffer in der Liste.
        """
        wirt = blocklists.registrable(urlparse(url).hostname or "")
        ziel = (True, wirt) if self.werbung_blocken else (False, "")
        if getattr(treiber, "_werbesperre", (False, "")) == ziel:
            return
        try:
            if self.werbung_blocken:
                treiber.execute_cdp_cmd("Network.enable", {})
                treiber.execute_cdp_cmd("Network.setBlockedURLs",
                                        {"urls": werbe_muster(wirt)})
            else:
                treiber.execute_cdp_cmd("Network.setBlockedURLs", {"urls": []})
            treiber._werbesperre = ziel
        except Exception as e:
            if not self._werbesperre_gescheitert:
                self._werbesperre_gescheitert = True
                self.log(f"Werbesperre im Render-Browser nicht möglich ({e}) — "
                         "es wird ohne sie gescannt.", "warning")

    def _browser_erlaubt(self):
        """Darf gerade ein Render-Browser benutzt werden?"""
        return self.use_selenium or self._browser_auf_abruf

    def _schutz_abwarten(self, treiber, url, schutz):
        """Warten, bis die Bot-Prüfung durch ist. True: die echte Seite steht."""
        self.log(f"{schutz}-Prüfung auf {urlparse(url).netloc} — warte bis "
                 f"{SCHUTZ_WARTEN} s, ob sie sich selbst auflöst …", "info")
        ende = time.monotonic() + SCHUTZ_WARTEN
        while time.monotonic() < ende and not self.stop_requested:
            time.sleep(1.0)
            try:
                html = treiber.page_source
            except Exception:
                return False
            if not bot_schutz(html):
                self._zaehlen("schutz_frei")
                self.log(f"{schutz}-Prüfung bestanden — lese die Seite", "success")
                # Die eigentliche Seite baut sich gerade erst auf.
                try:
                    from selenium.webdriver.support.ui import WebDriverWait
                    WebDriverWait(treiber, min(10, self.page_timeout)).until(
                        lambda t: t.execute_script(
                            "return document.readyState") != "loading")
                except Exception:
                    pass
                return True
        return False

    def _zaehlen(self, was, um=1):
        with self._statistik_sperre:
            self._statistik[was] = self._statistik.get(was, 0) + um

    def _schutz_melden(self, url, schutz, ausweg=""):
        """Einmal je Wirt warnen, danach nur noch zählen."""
        self._zaehlen("schutz")
        wirt = urlparse(url).netloc.lower()
        with self._statistik_sperre:
            neu = wirt not in self._schutz_gemeldet
            self._schutz_gemeldet.add(wirt)
        if neu:
            self.log(f"{wirt} steckt hinter einer {schutz}-Prüfung — der Scanner "
                     f"kommt nicht an die eigentliche Seite, ihre Medien fehlen. "
                     f"{ausweg}".rstrip(), "warning")

    def _kekse_fuer_http(self, url, proxy):
        """Den im Browser erworbenen Zutritt auch den HTTP-Abrufen geben.

        Ein `cf_clearance` gilt nur für Kennstring *und* Leitung, unter denen er
        ausgestellt wurde. Der Kennstring ist jetzt derselbe; die Leitung nur,
        wenn beide ohne Proxy oder über denselben laufen.
        """
        kekse, kennung, route = keksglas.holen(url)
        if not kekse:
            return
        if route != (proxy.url() if proxy is not None else ""):
            return
        if kennung and kennung != self.session.headers.get("User-Agent"):
            return
        sitzung = self._chrome_sitzung
        for k in kekse:
            domain = k.get("domain") or urlparse(url).hostname
            pfad = k.get("path") or "/"
            try:
                self.session.cookies.set(k["name"], k["value"], domain=domain, path=pfad)
                if sitzung is not None:
                    sitzung.cookies.set(k["name"], k["value"], domain=domain, path=pfad)
            except Exception:
                pass

    def _stop_loading(self, treiber):
        try:
            treiber.execute_script("window.stop();")
        except Exception:
            pass

    @staticmethod
    def _dokument_status(treiber):
        """HTTP-Status der geladenen Seite, wie der Browser ihn bekam. 0: unbekannt.

        Selenium selbst kennt keine Statuscodes. Chrome legt ihn aber seit
        Version 109 im Navigation-Timing ab — ohne Netzwerkprotokoll, das hier
        ohnehin der Stream-Suche gehört und beim Lesen geleert wird.
        """
        try:
            return int(treiber.execute_script(
                "const e = performance.getEntriesByType('navigation')[0];"
                "return (e && e.responseStatus) || 0;") or 0)
        except Exception:
            return 0

    # ------------------------------------------------------------------
    # Was der Browser mitbringt: Zutritt und Netzwerkverkehr
    # ------------------------------------------------------------------
    #
    # Der Render-Browser ist nicht nur ein besserer HTML-Abrufer. Er hat zwei
    # Dinge, die dem restlichen Programm fehlen:
    #
    #   * **Zutritt.** Wo eine Prüfung vor der Seite steht, besteht er sie und
    #     hält danach Kekse in der Hand. `requests` und yt-dlp stehen ohne sie
    #     vor derselben Tür und bekommen 403.
    #   * **Den tatsächlichen Verkehr.** Was ein Player abspielt, steht bei
    #     einer Streaming-Seite nirgends im Quelltext — die Adresse entsteht
    #     erst im Skript, oft aus Bruchstücken und mit einer Signatur, die nur
    #     Stunden gilt. Angefordert wird sie trotzdem, und das steht im
    #     Netzwerkprotokoll von Chrome.
    #
    # Beides wird bei jeder gerenderten Seite eingesammelt und steht danach
    # allen offen — vor allem den yt-dlp-Aufrufen.

    def _kekse_sichern(self, treiber, url):
        """Die Kekse des Browsers für diese Domain merken."""
        try:
            kekse = treiber.get_cookies()
            kennung = treiber.execute_script("return navigator.userAgent;")
        except Exception:
            return
        if not kekse:
            return
        wirt = urlparse(url).netloc.lower()
        if not wirt:
            return
        route = getattr(treiber, "_route", "")
        keksglas.merken(wirt, kekse, kennung, route)

        warnen = (route and not self._rotation_gemeldet
                  and self.proxy_pool is not None
                  and getattr(self.proxy_pool, "mode", "off") in ("round", "random"))
        if warnen:
            self._rotation_gemeldet = True
            # Ein Zutritt gilt für die Adresse, unter der er erteilt wurde. Wer
            # bei jeder Anfrage die Leitung wechselt, steht jedes Mal wieder vor
            # der Prüfung — und merkt es nur daran, dass nie etwas durchkommt.
            self.log("Die Proxys wechseln bei jeder Anfrage. Auf Seiten mit "
                     "Zugangsprüfung verfällt der Zutritt damit sofort — dort "
                     "gehört der Modus auf „fest\".", "warning")

    def _keksdatei(self, url):
        """Die Kekse dieser Domain als Datei für yt-dlp. `None`, wenn keine da.

        yt-dlp nimmt sie nur im Netscape-Format entgegen — dasselbe, das curl
        und die Browser seit jeher schreiben. Die Datei liegt neben den
        Bruchstücken und wird je Domain einmal geschrieben.
        """
        wirt = urlparse(url).netloc.lower()
        if not wirt:
            return None
        kekse, _kennung, _route = keksglas.holen(wirt)
        if not kekse:
            return None
        stand = keksglas.stand()
        with self._kekse_sperre:
            fertig, geschrieben = self._keks_dateien.get(wirt, (None, -1))
            # Nur wiederverwenden, solange sich am Bestand nichts geändert hat —
            # sonst führte ein abgelaufener Keks endlos vor dieselbe Prüfung.
            if fertig and geschrieben == stand and Path(fertig).is_file():
                return fertig

        self.teile_dir.mkdir(parents=True, exist_ok=True)
        ziel = self.teile_dir / f"kekse_{hashlib.md5(wirt.encode()).hexdigest()[:10]}.txt"
        zeilen = ["# Netscape HTTP Cookie File", ""]
        for keks in kekse:
            domain = keks.get("domain") or wirt
            # Ein führender Punkt heisst „gilt auch für alles darunter" — genau
            # das trägt das zweite Feld.
            unter = "TRUE" if domain.startswith(".") else "FALSE"
            ablauf = int(keks.get("expiry") or 0)
            zeilen.append("\t".join((
                domain, unter, keks.get("path") or "/",
                "TRUE" if keks.get("secure") else "FALSE",
                str(ablauf), keks.get("name") or "", keks.get("value") or "")))
        try:
            ziel.write_text("\n".join(zeilen) + "\n", encoding="utf-8")
        except OSError as e:
            self.log(f"Keksdatei liess sich nicht schreiben: {e}", "warning")
            return None
        with self._kekse_sperre:
            self._keks_dateien[wirt] = (str(ziel), stand)
        return str(ziel)

    # Endungen, die im Netzwerkprotokoll ein abspielbares Ziel benennen. `.ts`
    # fehlt mit Absicht: das sind die Bruchstücke eines HLS-Streams, und davon
    # gehen hunderte über die Leitung. Gebraucht wird das Verzeichnis, nicht
    # sein Inhalt.
    _NETZ_ENDUNGEN = (".m3u8", ".mpd", ".mp4", ".webm", ".m4v", ".mov", ".mkv")
    _NETZ_MIMES = (
        "application/vnd.apple.mpegurl", "application/x-mpegurl",
        "audio/mpegurl", "audio/x-mpegurl", "application/dash+xml",
        "video/mp4", "video/webm", "video/quicktime", "video/x-matroska",
    )

    @staticmethod
    def _netz_protokoll(treiber):
        """Den Protokollpuffer von Chrome auslesen — und damit leeren.

        Ohne die Fähigkeit im Treiber gibt es kein Protokoll. Das ist kein
        Fehler — der Rest arbeitet dann wie bisher.
        """
        try:
            return treiber.get_log("performance")
        except Exception:
            return []

    def _netz_ernten(self, treiber, url, eintraege=None):
        """Medienadressen aus dem Netzwerkprotokoll des Browsers holen.

        Ausgelesen wird der Puffer von Chrome; das Auslesen leert ihn zugleich,
        weshalb es nach jeder Seite geschehen muss. Aus tausenden Einträgen
        bleibt am Ende eine Handvoll Adressen übrig. Wer den Puffer schon
        gelesen hat, reicht die `eintraege` herein.

        Manifeste stehen vorn: eine `.m3u8` gibt yt-dlp alle Qualitätsstufen an
        die Hand, eine einzelne `.mp4` nur die eine, die der Player gerade
        spielte.
        """
        if eintraege is None:
            eintraege = self._netz_protokoll(treiber)

        manifeste, dateien = [], []
        gesehen = set()
        for eintrag in eintraege:
            try:
                nachricht = json.loads(eintrag.get("message", "{}"))["message"]
            except (ValueError, KeyError, TypeError):
                continue
            art = nachricht.get("method") or ""
            p = nachricht.get("params") or {}
            if art == "Network.responseReceived":
                antwort = p.get("response") or {}
                adresse = antwort.get("url") or ""
                mime = medientypen.mime_normalisieren(antwort.get("mimeType"))
            elif art == "Network.requestWillBeSent":
                adresse = (p.get("request") or {}).get("url") or ""
                mime = ""
            else:
                continue

            if not adresse.startswith("http") or adresse in gesehen:
                continue
            ext = medientypen.ext_aus_url(adresse)
            passt_mime = mime in self._NETZ_MIMES
            if not passt_mime and ext not in self._NETZ_ENDUNGEN:
                continue
            gesehen.add(adresse)
            if ext in (".m3u8", ".mpd") or mime in self._NETZ_MIMES[:5]:
                manifeste.append(adresse)
            else:
                dateien.append(adresse)

        treffer = manifeste + dateien
        if treffer:
            with self._netz_sperre:
                self._netz_streams[url] = treffer
            self.log(f"{len(treffer)} Stream-Adresse(n) aus dem Netzwerkverkehr "
                     f"von {url[:60]} gelesen", "info")
        return treffer

    # Grenzen für das Lesen der API-Antworten je Seite. Eine Seite mit
    # Endlos-Liste feuert beim Nachladen dutzende Abfragen; jede kostet einen
    # Aufruf in den Browser. Grösser als ein paar MB ist keine Trefferliste.
    API_ANTWORTEN_MAX = 60
    API_ANTWORT_GROESSE = 8 * 1024 * 1024

    def _api_ernten(self, treiber, url, eintraege):
        """Videoadressen aus den JSON-Antworten holen, die die Seite nachlud.

        Eine Seite, die ihre Liste per `fetch` holt, hat im DOM nur Bilder und
        Links auf die Anmeldung. Die Adressen stehen im *Inhalt* der Antwort,
        und den verrät das Protokoll nicht — es nennt nur, dass es sie gab.
        Chrome hält ihn aber noch vor, solange die Seite offen ist, und gibt
        ihn über `Network.getResponseBody` heraus.

        Das Ergebnis wartet unter der Seitenadresse, bis `_api_holen` es
        abholt und die Auswertung der Seite es in die Liste übernimmt.
        """
        kennungen = []
        for eintrag in eintraege:
            try:
                nachricht = json.loads(eintrag.get("message", "{}"))["message"]
            except (ValueError, KeyError, TypeError):
                continue
            if nachricht.get("method") != "Network.responseReceived":
                continue
            p = nachricht.get("params") or {}
            if p.get("type") not in ("XHR", "Fetch"):
                continue
            mime = ((p.get("response") or {}).get("mimeType") or "").lower()
            if "json" not in mime or not p.get("requestId"):
                continue
            kennungen.append(p["requestId"])
        if not kennungen:
            return []

        treffer, gesehen = [], set()
        for kennung in kennungen[:self.API_ANTWORTEN_MAX]:
            if self.stop_requested:
                break
            try:
                antwort = treiber.execute_cdp_cmd(
                    "Network.getResponseBody", {"requestId": kennung})
            except Exception:
                # Noch nicht fertig geladen oder schon aus dem Speicher des
                # Browsers verdrängt — dann eben ohne diese eine Antwort.
                continue
            text = antwort.get("body") or ""
            if antwort.get("base64Encoded") or len(text) > self.API_ANTWORT_GROESSE:
                continue
            try:
                daten = json.loads(text)
            except ValueError:
                continue
            for adresse, titel in api_videoadressen(daten):
                if adresse not in gesehen:
                    gesehen.add(adresse)
                    treffer.append((adresse, titel))

        if treffer:
            with self._netz_sperre:
                self._api_treffer[url] = treffer
            self.log(f"{len(treffer)} Video-Adresse(n) aus nachgeladenen "
                     f"API-Antworten von {url[:60]} gelesen", "info")
        return treffer

    def _api_holen(self, url):
        """Was `_api_ernten` zu dieser Seite fand — und damit aus dem Speicher."""
        with self._netz_sperre:
            return self._api_treffer.pop(url, [])

    # So lange darf eine Seite laufen, damit ihr Player überhaupt anfängt zu
    # laden. Ein Player meldet sich nicht, wenn niemand hinsieht — die Adresse
    # geht erst über die Leitung, wenn er zu spielen beginnt.
    ANSPIELEN_FRIST = 6.0

    def _seite_anzapfen(self, url):
        """Eine Videoseite öffnen und mitlesen, was ihr Player anfordert.

        Der Weg für alles, was yt-dlp nicht kennt: statt den Aufbau der Seite
        nachzubauen, wird sie im Browser geöffnet und beobachtet. Was der
        Player anfordert, ist das, was gespielt wird — verlässlicher als jedes
        Muster im Quelltext.

        Gibt die gefundenen Adressen zurück, Manifeste zuerst. Das Ergebnis
        wird gemerkt: Vorschau und Download fragen nacheinander nach derselben
        Seite, und ein Seitenaufbau kostet Sekunden.
        """
        with self._netz_sperre:
            fertig = self._netz_streams.get(url)
        if fertig:
            return fertig
        if not self.use_selenium or self.stop_requested:
            return []

        treiber = self._browser_holen()
        if treiber is None:
            return []
        kaputt = False
        self._render_beginnt()
        try:
            from selenium.common.exceptions import TimeoutException, WebDriverException
            # Erst den Puffer leeren: darin steht noch der Verkehr der zuletzt
            # gerenderten Seite, und deren Adressen gehören nicht zu dieser.
            # Auslesen *ist* Leeren, das Ergebnis wird hier weggeworfen.
            try:
                treiber.get_log("performance")
            except Exception:
                pass
            try:
                treiber.get(url)
            except TimeoutException:
                self._stop_loading(treiber)
            except WebDriverException:
                kaputt = True
                return []
            self._anspielen(treiber)
            self._kekse_sichern(treiber, url)
            return self._netz_ernten(treiber, url)
        finally:
            self._render_endet()
            self._browser_zurueck(treiber, kaputt)

    def _anspielen(self, treiber):
        """Den Player zum Laden bewegen und ihm dabei zusehen.

        Ohne diesen Anstoss bleibt eine Videoseite oft still: das Skript legt
        den Player an, lädt aber erst auf Wunsch. Angestossen wird stumm — ein
        Browser blockt sonst das selbsttätige Abspielen mit Ton.
        """
        try:
            treiber.execute_script("""
                document.querySelectorAll('video').forEach(v => {
                    try { v.muted = true; v.play(); } catch (e) {}
                });
                // Manche Player hängen am ersten Klick statt an <video>.
                const knopf = document.querySelector(
                    '.play, .play-button, .vjs-big-play-button, [class*="play-btn"]');
                if (knopf) { try { knopf.click(); } catch (e) {} }
            """)
        except Exception:
            pass
        # Nicht auf ein Ereignis warten, sondern eine feste Spanne: welches
        # Ereignis der Player auslöst, ist bei jedem anders — dass er innerhalb
        # weniger Sekunden seine Quelle anfordert, gilt für alle.
        ende = time.monotonic() + self.ANSPIELEN_FRIST
        while time.monotonic() < ende and not self.stop_requested:
            time.sleep(0.3)

    # ------------------------------------------------------------------
    # Nachladende Seiten (Lazy Loading, Endlos-Scroll, „Mehr laden")
    # ------------------------------------------------------------------

    def _load_everything(self, treiber):
        """Scrollt die Seite durch und drückt „Mehr laden", bis nichts mehr kommt.

        Drei Bauarten stecken dahinter, und alle drei brauchen dieselbe
        Behandlung: Bilder mit `loading="lazy"` laden erst, wenn sie in Sicht
        kommen; Endlos-Scroll hängt beim Erreichen des Endes neue Blöcke an;
        und manche Galerien warten auf einen Knopf. Ohne das hier sieht der
        Scanner nur die erste Bildschirmhöhe.

        Schluss ist, wenn zweimal nacheinander weder die Seite wächst noch neue
        Bilder auftauchen — oder wenn `scroll_rounds` erreicht ist. Ohne diese
        Grenze läuft der Scanner auf einem Endlos-Feed bis in alle Ewigkeit.
        """
        if self.scroll_rounds <= 0:
            return

        letzte_hoehe = 0
        letzte_bilder = 0
        leerlauf = 0
        # Auch das Nachladen braucht eine Obergrenze: ein Endlos-Feed liefert
        # sonst ewig neue Blöcke, und der Scan käme nie zum Auswerten.
        frist = time.monotonic() + self.page_timeout

        for runde in range(1, self.scroll_rounds + 1):
            if self.stop_requested:
                break
            if time.monotonic() > frist:
                self.log(f"Nachladen nach {self.page_timeout} s beendet — "
                         f"{letzte_bilder} Medien im DOM", "info")
                break

            hoehe, bilder = self._scroll_through(treiber)
            geklickt = self._click_load_more(treiber)
            if geklickt:
                # Ein Knopf löst meist einen Nachschlag über das Netz aus. Der
                # darf länger brauchen als ein Scroll — gewartet wird aber nur,
                # solange wirklich etwas dazukommt.
                hoehe, bilder = self._warte_auf_ruhe(treiber, max(self.scroll_pause, 2.0))

            if hoehe == 0 and bilder == 0:
                # Selbst das Auslesen scheitert — die Seite hängt an einer
                # Ressource. Weitere Runden würden nur Zeitgrenzen absitzen.
                self.log("Seite antwortet nicht mehr auf Skripte — Nachladen beendet", "warning")
                break
            gewachsen = hoehe > letzte_hoehe or bilder > letzte_bilder

            if gewachsen or geklickt:
                hinweis = f" · Knopf „{geklickt}“" if geklickt else ""
                self.log(f"Nachgeladen (Runde {runde}): {bilder} Bilder im DOM{hinweis}", "info")

            if not gewachsen and not geklickt:
                leerlauf += 1
                if leerlauf >= 2:            # zweimal nichts Neues = am Ende
                    break
            else:
                leerlauf = 0

            letzte_hoehe, letzte_bilder = max(hoehe, letzte_hoehe), max(bilder, letzte_bilder)

    def _warte_auf_ruhe(self, treiber, grenze, ruhe_messungen=2):
        """Wartet, bis die Seite sich nicht mehr verändert. Gibt Höhe und Zahl zurück.

        Ersetzt die früheren festen Pausen. Feste Pausen sind immer falsch: für
        eine fertige Seite verschenkt man sie, für eine langsame reichen sie
        nicht. Gemessen wird stattdessen dasselbe wie beim Nachladen — Höhe und
        Zahl der Medien im DOM. Stehen beide zweimal hintereinander still, ist
        die Seite durch; wächst sie weiter, wird bis zur Grenze gewartet.
        """
        werte = self._page_metrics(treiber)
        if self.stop_requested:
            return werte
        ende = time.monotonic() + max(0.0, grenze)
        letzte = werte
        still = 0
        while time.monotonic() < ende:
            time.sleep(self.RUHE_TAKT)
            if self.stop_requested:
                break
            werte = self._page_metrics(treiber)
            if werte == (0, 0):
                break                         # Seite antwortet nicht — Warten zwecklos
            if werte == letzte:
                still += 1
                if still >= ruhe_messungen:
                    break
            else:
                still = 0
            letzte = werte
        return werte

    def _scroll_through(self, treiber):
        """In Schritten nach unten — so lösen auch Beobachter am Viewport aus.

        Das Scrollen selbst meldet sich zurück, sobald es unten angekommen ist,
        statt eine feste Spanne abzusitzen. Danach wird gewartet, bis die
        nachgeladenen Bilder wirklich im DOM stehen.
        """
        if self.stop_requested:
            return self._page_metrics(treiber)
        # Eigene Frist fürs Scrollen, deutlich unter dem Skript-Timeout — sonst
        # bricht Selenium das Skript ab, statt eine Antwort zu bekommen.
        frist = max(1.0, min(self.scroll_pause * 2, self.page_timeout / 3))
        try:
            treiber.execute_async_script("""
                const fertig = arguments[arguments.length - 1];
                const frist = arguments[0];
                const start = performance.now();
                const schritt = Math.max(400, window.innerHeight * 0.85);
                let y = window.scrollY;
                const timer = setInterval(() => {
                    y += schritt;
                    window.scrollTo(0, y);
                    const unten = y >= document.body.scrollHeight;
                    if (unten || performance.now() - start > frist) {
                        clearInterval(timer);
                        // Zum Schluss immer ganz nach unten: dort hängen
                        // Endlos-Feeds ihren Nachschlag an.
                        window.scrollTo(0, document.body.scrollHeight);
                        fertig(unten ? 'ende' : 'frist');
                    }
                }, 60);
            """, int(frist * 1000))
        except Exception:
            pass                              # Scrollen ist Kür, kein Muss
        return self._warte_auf_ruhe(treiber, min(self.scroll_pause * 2, 3.0))

    def _click_load_more(self, treiber):
        """Sucht einen sichtbaren „Mehr laden"-Knopf und drückt ihn.

        Gibt die Beschriftung zurück, sonst einen leeren Text. Bewusst in
        JavaScript: Selenium-Klicks scheitern gern an Overlays, und ein
        Element, das zwischen Suche und Klick neu gerendert wird, ist für
        Python schon veraltet.
        """
        try:
            return treiber.execute_script("""
                const texte = ['mehr laden','mehr anzeigen','weitere laden','weitere anzeigen',
                               'load more','show more','see more','view more','mehr ergebnisse',
                               'more results','nächste seite','weiter'];
                const muster = /load[-_ ]?more|mehr[-_ ]?laden|show[-_ ]?more|infinite[-_ ]?scroll|pagination__next/i;
                const kandidaten = document.querySelectorAll(
                    'button, a, [role=button], input[type=button], input[type=submit]');
                for (const el of kandidaten) {
                    const txt = ((el.innerText || el.value || '') + '').trim().toLowerCase();
                    const merkmal = ((el.className || '') + ' ' + (el.id || '') + ' ' +
                                     (el.getAttribute('data-testid') || '')).toString();
                    const passt = texte.some(t => txt === t || txt.startsWith(t)) ||
                                  (merkmal && muster.test(merkmal));
                    if (!passt) continue;
                    const kasten = el.getBoundingClientRect();
                    if (kasten.width < 2 || kasten.height < 2) continue;      // unsichtbar
                    if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
                    el.scrollIntoView({block: 'center'});
                    el.click();
                    return (txt || merkmal).slice(0, 40);
                }
                return '';
            """) or ""
        except Exception:
            return ""

    def _page_metrics(self, treiber):
        """Höhe der Seite und Zahl der Bilder — beides zeigt an, ob etwas dazukam."""
        try:
            werte = treiber.execute_script(
                "return [document.body.scrollHeight,"
                " document.images.length + document.querySelectorAll('video, source').length];")
            # Immer ein Tupel: die Werte werden auf Gleichheit verglichen, und
            # eine Liste aus JavaScript wäre nie gleich dem Fehlerfall unten.
            return (int(werte[0]), int(werte[1]))
        except Exception:
            return (0, 0)

    def _get_file_extension(self, url, content_type=None):
        ext, _art, _quelle = medientypen.bestimme(url, content_type)
        return ext

    def _is_valid_url(self, url, base_url):
        try:
            parsed_url = urlparse(url)
            # Auch `//host/pfad` braucht das Schema der Seite. Nur auf fehlenden
            # Host zu prüfen liess solche Adressen ohne Schema durch, und unten
            # fielen sie dann heraus — auf einer getesteten Seite jedes <video>,
            # jedes Vorschaubild, jedes <img>.
            if not parsed_url.scheme:
                url = urljoin(base_url, url)
                parsed_url = urlparse(url)

            if not parsed_url.scheme or not parsed_url.netloc:
                return False, None

            return True, url
        except Exception:
            return False, None

    def is_blacklisted(self, url, settings):
        # Die Regeln stehen als freie Funktion oben — der Zwischenspeicher
        # muss dieselbe Prüfung anwenden können, ohne einen Scraper zu bauen.
        return ist_blockiert(url, settings)

    def scan_media(self, url, settings, on_found=None, on_pause=None):
        """Medien einer Seite (und ihrer Unterseiten) einsammeln.

        `on_found` wird nach jeder fertigen Seite mit den *neuen* Treffern
        gerufen — damit die Oberfläche schon füllen kann, während der Rest noch
        läuft. Der Rückgabewert bleibt die vollständige Liste.

        `on_pause` macht aus einem 429 eine Pause statt einer verlorenen Seite:
        der Scan hält an und wartet auf `fortsetzen`, dann geht es mit genau den
        Seiten weiter, die noch offen sind. Gerufen wird es zweimal — mit
        `wartet=False`, sobald die Bremse gezogen ist, und mit `wartet=True`,
        wenn die laufenden Seiten fertig sind und wirklich gewartet wird. Ohne
        `on_pause` (oder mit `ignore_429` in den Einstellungen) werden Seiten mit
        429 übergangen, wie jede andere, die nicht zu holen war. Die Einstellung
        wird bei jedem 429 neu gelesen — umschalten wirkt also mitten im Lauf.
        """
        depth = int(settings.get("depth", 1))
        unbegrenzt = depth <= TIEFE_UNBEGRENZT
        threads = max(1, int(settings.get("threads", 8) or 8))
        self.scroll_rounds = int(settings.get("scroll_rounds", 10))
        self.scroll_pause = float(settings.get("scroll_pause", 1.2))
        self.page_timeout = max(5, int(settings.get("page_timeout", 20)))
        self._apply_timeouts()

        gesucht = gesuchte_arten(settings)
        self.log(f"Starte Medien-Analyse (URL: {url} | Tiefe: {tiefe_text(depth)} | "
                 f"Threads: {threads})", "info")
        if unbegrenzt:
            self.log("Tiefe unbegrenzt: es geht weiter, solange neue Unterseiten "
                     "auftauchen — bei Seiten mit endlosen Listen hilft nur Stopp. "
                     "Was bis dahin gefunden ist, bleibt stehen.", "info")
        if gesucht != set(MEDIEN_ARTEN):
            namen = ", ".join(ARTEN_NAMEN[a] for a in MEDIEN_ARTEN if a in gesucht)
            self.log(f"Gesucht wird nur nach: {namen}", "info")
        if self.use_selenium:
            self.log(f"JavaScript-Rendering: max. {self.page_timeout} s je Seite, "
                     f"bis zu {self.scroll_rounds} Nachlade-Runden", "info")
            if self.render_browsers > 1:
                self.log(f"Bis zu {self.render_browsers} Render-Browser parallel — "
                         "weitere werden nur gestartet, wenn mehrere Seiten "
                         "gleichzeitig anstehen", "info")

        beginn = time.monotonic()
        with self._statistik_sperre:
            self._statistik = {}
            self._schutz_gemeldet = set()
        self.schutz_browser = bool(settings.get("bot_schutz_browser", True))
        self.werbung_blocken = bool(settings.get("render_block_ads", True))
        self.chrome_tarnung = bool(settings.get("http_chrome_tarnung", True))
        # Für die Zeile am Ende: wie viele verschiedene Schreibweisen auf
        # wie viele verschiedene Seiten fielen.
        roh_gesehen, schluessel_gesehen = {url}, {besuchs_schluessel(url)}
        # Eingereiht wird nach `besuchs_schluessel`, nicht nach der rohen
        # Adresse: `/seite`, `/seite/`, `/seite#kommentare` und
        # `/seite?utm_source=x` wurden sonst als vier Seiten je einzeln geladen.
        eingereiht = {besuchs_schluessel(url)}
        all_media_map = {}
        seen_media_urls = set()
        self._varianten_weg = 0
        self._gesperrt_weg = 0
        self._gesperrt_gruende = {}
        self._gebremst.clear()
        self._bremse_info = None
        self._429_weg = 0

        def bremsen(fehler):
            """Den ersten 429 festhalten; alle weiteren hängen sich nur an."""
            with self._bremse_sperre:
                if self._gebremst.is_set():
                    return
                self._bremse_info = {"url": fehler.url, "warten": fehler.warten}
                self._gebremst.set()
            pause = f" — der Server bittet um {fehler.warten} s Pause" if fehler.warten else ""
            self.log(f"Rate-Limit (HTTP 429) bei {fehler.url}{pause}. Es werden "
                     "keine neuen Seiten mehr angefangen; der Scan hält an, "
                     "sobald die laufenden fertig sind.", "warning")
            try:
                on_pause(dict(self._bremse_info, wartet=False))
            except Exception:
                pass

        def process_single_page(target_url):
            """`(medien, unterseiten, zurueck)`. `zurueck`: nicht erledigt, später nochmal."""
            # Gebremst: nicht anfangen — die Seite geht zurück in die
            # Warteschlange und kommt nach „Weiter" dran.
            if self.stop_requested:
                return [], set(), False
            if self._gebremst.is_set():
                return [], set(), True
            try:
                html = self._get_page_content(target_url)
            except ZuVieleAnfragen as fehler:
                if on_pause is None or settings.get("ignore_429", False):
                    with self._bremse_sperre:
                        self._429_weg += 1
                    self.log(f"HTTP 429 bei {target_url} — übergangen", "warning")
                    return [], set(), False
                bremsen(fehler)
                return [], set(), True
            # Auch abholen, wenn die Seite gleich verworfen wird — sonst
            # bliebe der Eintrag bis zum Ende des Scans liegen.
            api = self._api_holen(target_url)
            if not html:
                return [], set(), False
            self._zaehlen("seiten")

            # Geladen wird mit voller Threadzahl, gerechnet nur zu zweit.
            # Wer hier ansteht, wartet auf Rechenzeit, die er ohnehin nicht
            # bekommen hätte — der Durchsatz leidet also nicht, wohl aber
            # bliebe ohne die Schleuse die Oberfläche stehen.
            with self._auswert_schleuse:
                if self.stop_requested:
                    return [], set(), False
                medien, unterseiten = self._extract_all_media_from_html(
                    html, target_url, settings, api=api)
            return medien, unterseiten, False

        def ebene_text(t):
            return f"{t}" if unbegrenzt else f"{t}/{depth}"

        # Eine durchgehende Warteschlange statt Ebene für Ebene.
        #
        # Früher musste jede Ebene ganz fertig sein, bevor die nächste anfing:
        # hing eine einzige Seite bis zur Zeitgrenze, standen alle übrigen
        # Threads so lange leer. Jetzt nimmt sich jeder frei gewordene Thread
        # sofort die nächste offene Seite, gleich aus welcher Ebene. Die Tiefe
        # reist mit jeder Seite mit; die Reihenfolge bleibt „zuerst in die
        # Breite", weil vorn genommen und hinten angehängt wird.
        warteschlange = deque([(url, 1)])
        laufend = {}                        # Future -> (Adresse, Tiefe)
        ebene_gemeldet = 0
        executor = ThreadPoolExecutor(max_workers=max(1, int(threads)))
        try:
            while True:
                # Nachschieben — nicht nach einem Abbruch, nicht während der
                # Bremse.
                while (warteschlange and len(laufend) < threads
                       and not self.stop_requested and not self._gebremst.is_set()):
                    ziel, tiefe = warteschlange.popleft()
                    if tiefe > ebene_gemeldet:
                        ebene_gemeldet = tiefe
                        anzahl = 1 + sum(1 for _u, t in warteschlange if t == tiefe)
                        self.log(f"Crawling Ebene {ebene_text(tiefe)} "
                                 f"({anzahl} Seiten)", "info")
                    laufend[executor.submit(process_single_page, ziel)] = (ziel, tiefe)

                if not laufend:
                    # Nichts läuft mehr. Ist die Bremse gezogen und noch etwas
                    # offen, wird hier auf „Weiter" gewartet; sonst ist Schluss.
                    if (self._gebremst.is_set() and warteschlange
                            and not self.stop_requested):
                        # Offen sein können Seiten mehrerer Ebenen zugleich.
                        tiefen = [t for _u, t in warteschlange]
                        ebenen = (ebene_text(min(tiefen)) if min(tiefen) == max(tiefen)
                                  else f"{ebene_text(min(tiefen))} bis "
                                       f"{ebene_text(max(tiefen))}")
                        if self._auf_weiter_warten(
                                on_pause, len(warteschlange), len(all_media_map),
                                ebenen):
                            continue
                    break

                # Auch nach einem Abbruch werden die laufenden Seiten noch
                # eingesammelt: auf ihre Threads muss ohnehin gewartet werden,
                # und was sie schon gefunden haben, wegzuwerfen hiesse, dem
                # Nutzer Treffer vorzuenthalten.
                fertig, _ = wait(list(laufend), timeout=0.5,
                                 return_when=FIRST_COMPLETED)
                for future in fertig:
                    ziel, tiefe = laufend.pop(future)
                    try:
                        p_media, sublinks, zurueck = future.result()
                    except Exception:
                        continue
                    if zurueck:
                        # Vorn wieder einreihen: sie war schon an der Reihe.
                        warteschlange.appendleft((ziel, tiefe))
                        continue
                    frische = []
                    for item in p_media:
                        m_url = item["url"]
                        if m_url not in seen_media_urls:
                            seen_media_urls.add(m_url)
                            item["id"] = len(all_media_map)
                            all_media_map[m_url] = item
                            frische.append(item)
                    if unbegrenzt or tiefe < depth:
                        for link in sublinks:
                            k = besuchs_schluessel(link)
                            roh_gesehen.add(link)
                            schluessel_gesehen.add(k)
                            if k not in eingereiht:
                                eingereiht.add(k)
                                warteschlange.append((link, tiefe + 1))
                    if frische and on_found is not None:
                        try:
                            on_found(frische)
                        except Exception:
                            pass        # die Anzeige darf den Scan nie stoppen
        finally:
            # Nach einem Abbruch stehen hier höchstens noch Seiten, die
            # `process_single_page` gleich am Anfang abweist.
            executor.shutdown(wait=True, cancel_futures=True)

        result_list = list(all_media_map.values())

        # Zweiter Durchgang über alles: dieselbe Datei kann in ihren Grössen
        # über mehrere Seiten verstreut sein — die Übersichtsseite zeigt die
        # kleine, die Detailseite die grosse. Seitenweise fällt das nicht auf.
        if settings.get("prefer_best_variant", True):
            result_list, verworfen = beste_varianten(result_list)
            verworfen += self._varianten_weg
            if verworfen:
                self.log(f"{verworfen} kleinere Fassungen derselben Dateien "
                         "übergangen — gelistet ist jeweils die grösste "
                         "Auflösung.", "info")

        self._sperren_melden(len(result_list))
        if self._429_weg:
            self.log(f"{self._429_weg} Seiten wegen Rate-Limit (HTTP 429) "
                     "übergangen — ihre Medien fehlen in der Liste.", "warning")

        if self.stop_requested:
            self.log(f"Analyse abgebrochen: {len(result_list)} Medien bis dahin "
                     "gefunden — sie bleiben in der Liste.", "warning")
        else:
            self.log(f"Analyse abgeschlossen: {len(result_list)} Medien gefunden.", "success")
        self._bilanz_melden(time.monotonic() - beginn,
                            len(roh_gesehen) - len(schluessel_gesehen))
        return result_list

    def _bilanz_melden(self, dauer, doppelt):
        """Eine Zeile zum Vergleichen: gleiche Seite, vorher und nachher."""
        with self._statistik_sperre:
            st = dict(self._statistik)
        teile = [f"Scan-Dauer {dauer:.1f} s".replace(".", ","),
                 f"{st.get('seiten', 0)} Seiten geladen"]
        if doppelt:
            teile.append(f"{doppelt} doppelte Adressen übersprungen")
        if st.get("wiederholt"):
            teile.append(f"{st['wiederholt']} Abrufe wiederholt")
        if st.get("schutz_frei"):
            teile.append(f"{st['schutz_frei']}× Bot-Prüfung bestanden")
        if st.get("schutz"):
            teile.append(f"{st['schutz']} Seiten hinter Bot-Schutz")
        if st.get("werbung"):
            teile.append(f"{st['werbung']} Werbe-/Tracker-Anfragen blockiert")
        self.log(" · ".join(teile), "info")

    def _auf_weiter_warten(self, on_pause, offen, gefunden, ebene):
        """Nach einem 429 stillhalten, bis `fortsetzen` kommt. False: abgebrochen.

        Gewartet wird im Scan-Faden selbst: so bleibt alles liegen, wie es war —
        besuchte Seiten, gefundene Treffer, die Browser samt ihren Keksen. Ein
        neuer Scan finge dagegen vorn an und liefe in dieselbe Sperre.
        """
        if self.stop_requested:
            return False
        info = dict(self._bremse_info or {}, wartet=True, offen=offen,
                    gefunden=gefunden, ebene=ebene)
        # Vor der Meldung leeren: wer gleich danach „Weiter" drückt, soll nicht
        # an einem Ereignis vom letzten Mal vorbeilaufen.
        self._weiter.clear()
        self.log(f"Scan pausiert (Rate-Limit, HTTP 429): {offen} Seiten auf "
                 f"Ebene {ebene} stehen noch aus, {gefunden} Medien bis hierher. "
                 "„Weiter scannen\" setzt genau dort an.", "warning")
        try:
            on_pause(info)
        except Exception:
            pass
        while not self.stop_requested and not self._weiter.wait(0.5):
            pass
        if self.stop_requested:
            return False
        with self._bremse_sperre:
            self._gebremst.clear()
            self._bremse_info = None
        self.log(f"Scan geht weiter mit {offen} offenen Seiten", "info")
        return True

    def _sperren_melden(self, gefunden):
        """Sagen, wie viel die eigenen Sperrmuster weggenommen haben.

        Der Grund steht dabei, und zwar der häufigste — sonst weiss man zwar,
        *dass* etwas fehlt, aber nicht, welches der zweihundert Muster es war.
        Ein einzelnes Muster wie `*thumb.cdn.beispiel.com*` kann eine ganze Seite
        unbrauchbar machen, und bis diese Meldung existierte, sah das aus wie
        ein defekter Scanner.

        Als Warnung, sobald die Sperre mehr genommen hat, als übrig blieb: dann
        ist sie nämlich nicht Feinschliff, sondern der Grund für das Ergebnis.
        """
        with self._varianten_sperre:
            weg = self._gesperrt_weg
            gruende = dict(self._gesperrt_gruende)
        if not weg:
            return

        haupt = max(gruende.items(), key=lambda kv: kv[1]) if gruende else None
        text = f"{weg} Treffer durch eigene Sperrmuster ausgeblendet"
        if haupt:
            grund, anzahl = haupt
            text += f" — häufigster Grund ({anzahl}×): {grund}"
        # Wiegt die Sperre schwerer als das Ergebnis, gehört das nicht unter
        # „nebenbei bemerkt".
        schwer = weg >= max(1, gefunden)
        if schwer:
            text += ". Nachsehen unter Einstellungen → Filter, falls hier etwas fehlt"
        self.log(text, "warning" if schwer else "info")

    def _extract_all_media_from_html(self, html_content, base_url, settings, api=()):
        soup = suppe.kochen(html_content)
        media_list = []
        sublinks = set()
        manifeste = set()
        gesucht = gesuchte_arten(settings)
        webp_gif = webp_als_gif(settings)
        # Je Seite gezählt und erst am Ende einmal übertragen: eine Sperre je
        # Kandidat zu nehmen wäre bei tausenden Adressen teurer als die Prüfung.
        gesperrt = [0]
        gruende = {}

        def add_candidate(raw_url, default_type="image", source_label="Tag",
                          belegt=True, titel=""):
            # Bewusst ohne Blick auf `stop_requested`: das Auswerten kostet keine
            # Netzzugriffe und ist in Bruchteilen einer Sekunde durch. Wer hier
            # abbräche, hätte die Seite geladen und würfe sie dann weg.
            if not raw_url:
                return
            is_valid, abs_url = self._is_valid_url(raw_url, base_url)
            if not is_valid:
                return
            stream = False
            ist_seite = False

            if settings.get("resolve_thumbnails", True):
                abs_url = resolve_thumbnail_url(abs_url)

            is_bl, grund = self.is_blacklisted(abs_url, settings)
            if is_bl:
                # Nicht nur wegwerfen, sondern mitzählen — samt Grund. Am Ende
                # des Scans steht sonst nirgends, dass überhaupt etwas
                # aussortiert wurde.
                gesperrt[0] += 1
                if grund:
                    gruende[grund] = gruende.get(grund, 0) + 1
                return

            # Beim Scan liegt nur die Adresse vor — kein Kopf, keine Bytes. Was
            # ihre Endung hergibt, gilt hier vorläufig; das letzte Wort hat der
            # Download. Wo die Endung nichts hergibt, entscheidet das Tag, in
            # dem die Adresse stand: aus `<video>` kommt kein Bild.
            ext, media_type, _quelle = medientypen.bestimme(
                abs_url, standard_art=default_type)

            # Aus einem vagen JSON-Schlüssel wird nur übernommen, was seine Art
            # auch belegen kann. Ohne Endung bliebe nur `default_type` — und der
            # ist bei `{"url": "/api/ads_batch"}` schlicht geraten. Ein <img>
            # oder <video> ist dagegen für sich Beleg genug; endungslose
            # Adressen sind bei Bilddiensten der Normalfall.
            if not belegt and not ext:
                return

            if media_type == "manifest":
                # Ein HLS- oder DASH-Verzeichnis ist kein Video, sondern eine
                # Liste von Bruchstücken — ein schlichter Download brächte nur
                # ein paar Kilobyte Text. Seit yt-dlp die Bruchstücke wieder
                # zusammensetzt, gehört es aber in die Liste: das ist auf einer
                # reinen Streaming-Seite oft das *einzige* echte Video.
                #
                # Das Kennzeichen `stream` entscheidet später über den Weg —
                # solche Treffer werden nicht per HTTP geholt, sondern an
                # yt-dlp übergeben. Sichtbar ist es an der Quelle „Stream".
                if "video" not in gesucht:
                    return
                manifeste.add(abs_url)
                media_type = "video"
                stream = True
            elif media_type == "video" and not ext:
                # Eine Videoadresse ohne Endung ist fast immer die *Seite*, auf
                # der ein Video liegt — `…/videos/titel-xyz` statt `….mp4`.
                # Abgerufen liefert sie HTML: die Vorschau bleibt schwarz, der
                # Download legt eine unbrauchbare Datei ab. Genau dafür gibt es
                # yt-dlp, also nimmt sie denselben Weg wie ein Manifest.
                #
                # Der Fall ist eng gefasst: nur Videos, nur ohne Endung, und
                # nur wenn die Herkunft die Art überhaupt belegt (`belegt`).
                # Ein endungsloses Bild bleibt ein Bild.
                stream = True
                # Aber: es ist eine Seite, kein Manifest, und das gehört
                # auseinandergehalten. Hinter einem Manifest liegen Bilddaten,
                # hinter einer Seite liegt erst einmal HTML. Grösse, Dauer und
                # Auflösung kann die Liste dort nie füllen — sie stehen frühestens
                # fest, wenn jemand nachgesehen hat, was der Player anfordert.
                # Als „Stream" ausgewiesen sah das aus wie ein Fehler in der
                # Messung; als „Seite" ist es die Wahrheit.
                ist_seite = True

            if media_type not in MEDIEN_ARTEN:
                media_type = "image"
            if webp_gif and ext == ".webp" and media_type == "image":
                media_type = "gif"

            # Was gar nicht gesucht ist, wird auch nicht mitgeschleppt. Die Art
            # steht hier nur vorläufig fest — ein animiertes WebP gilt bis zur
            # Messung als Bild und ist deshalb nur zu finden, wenn auch Bilder
            # gesucht sind. Darauf weist die Oberfläche hin.
            if media_type not in gesucht:
                return

            # Der abschliessende Schrägstrich gehört zum Pfad, nicht zum Namen.
            # Ohne ihn abzuschneiden ist der Name von `…/video/atid-506c/` leer,
            # und übrig bliebe ein `video_730bec45` — dabei steht die Kennung
            # des Videos direkt davor.
            filename = os.path.basename(urlparse(abs_url).path.rstrip("/"))
            # Eine Kachel trägt ihren Titel mit — lesbarer als die Kennung
            # `xha4Oxu`, die von einer Weiterleitungsadresse übrig bleibt.
            if titel:
                filename = " ".join(titel.split())[:50]
            if not filename or len(filename) > 50:
                url_hash = hashlib.md5(abs_url.encode()).hexdigest()[:8]
                filename = f"{media_type}_{url_hash}{ext}"

            media_list.append({
                "url": abs_url,
                "type": media_type,
                "ext": ext,
                "filename": filename,
                "source": ("Seite" if ist_seite else
                           "Stream" if stream else source_label),
                # Die Seite, auf der die Adresse stand. Server mit Hotlink-
                # Schutz liefern nur mit passendem `Referer` aus — und bei
                # Tiefe 2+ ist das nicht die eingegebene Startadresse.
                "page": base_url,
                # Muss über yt-dlp geholt werden statt per HTTP.
                "stream": stream,
            })

        for tag in soup.find_all(['img', 'picture']):
            for attr in IMG_DATA_ATTRS:
                val = (tag.get(attr) or "").strip()
                # Eingebettete Platzhalter (`data:image/gif;base64,R0lG…`)
                # sind keine Adresse. Am Komma zerlegt wurde aus ihrem
                # base64-Teil eine relative — auf einer getesteten Seite 71 Einträge je
                # Scan, die alle mit 404 als „Auflösung unklar" stehen blieben.
                if not val or val.startswith("data:"):
                    continue
                # Nur `srcset` ist eine Liste. Sonst ist ein Komma Teil der
                # Adresse, etwa bei Bilddiensten mit `w_300,h_200` im Pfad.
                if "srcset" in attr:
                    for part in val.split(','):
                        add_candidate(part.strip().split(' ')[0], "image", "<img>")
                else:
                    add_candidate(val, "image", "<img>")

        for video in soup.find_all('video'):
            # Das Vorschaubild gehört zum Video, ist aber selbst keins — und
            # oft das einzige Standbild in voller Auflösung, das die Seite
            # überhaupt hergibt.
            if video.get('poster'):
                add_candidate(video.get('poster'), "image", "<video poster>")
            for attr in VIDEO_DATA_ATTRS:
                if video.get(attr):
                    add_candidate(video.get(attr), "video", "<video>")
            for source in video.find_all('source'):
                if source.get('src'):
                    add_candidate(source.get('src'), "video", "<video>")

        # Aus den JSON-Antworten, die die Seite im Browser nachlud. Siehe
        # `_api_ernten` — dort steht, was eine reine Skript-Seite zeigt.
        for adresse, titel in api:
            add_candidate(adresse, "video", "API", titel=titel)

        # Ohne Endung wird daraus eine „Seite" — genau der Weg über yt-dlp,
        # den ein eingebetteter Player braucht. Siehe `ist_player_rahmen`.
        for rahmen in soup.find_all('iframe'):
            adresse = next((rahmen.get(a).strip() for a in RAHMEN_ATTRS
                            if rahmen.get(a)), "")
            if adresse and ist_player_rahmen(rahmen, adresse):
                add_candidate(adresse, "video", "<iframe>")

        eigene = urlparse(base_url).netloc
        for link in soup.find_all('a', href=True):
            if not ist_videokarte(link):
                continue
            is_val, ziel = self._is_valid_url(link['href'].strip(), base_url)
            if not is_val:
                continue
            ziel = weiterleitungs_ziel(ziel) or ziel
            if urlparse(ziel).netloc == eigene:
                continue
            titel = (link.get('title') or
                     next((b.get('alt') for b in link.find_all('img') if b.get('alt')), ""))
            add_candidate(ziel, "video", "Kachel", titel=titel)

        for style in soup.find_all('style'):
            if style.string:
                for css_url in re.findall(r'url\s*\(\s*["\']?(.*?)["\']?\s*\)', style.string):
                    add_candidate(css_url, "image", "CSS")

        for script in soup.find_all('script'):
            text = script.get_text()
            if not text:
                continue
            if ist_flacher_datenblock(script):
                text = flache_daten_paare(text) or text
            for regex, art, belegt in (
                    (VIDEO_JSON_KEYS, "video", True),
                    (IMG_JSON_KEYS, "image", True),
                    (VIDEO_JSON_VAGE, "video", False),
                    (IMG_JSON_VAGE, "image", False)):
                for m in regex.finditer(text):
                    wert = json_adresse_saeubern(m.group(1))
                    if _VERWUERFELT.match(wert):
                        continue
                    add_candidate(wert, art, "JSON", belegt=belegt)

        tiefe = int(settings.get("depth", 1))
        if tiefe > 1 or tiefe <= TIEFE_UNBEGRENZT:
            eigener_wirt = seiten_schluessel(base_url)
            for a in soup.find_all('a', href=True):
                href = a['href'].strip()
                if href and not href.startswith(('#', 'javascript:', 'mailto:', 'tel:')):
                    is_val, full_link = self._is_valid_url(href, base_url)
                    # `www.seite.com` und `seite.com` sind dieselbe Seite —
                    # vorher fielen Links auf die jeweils andere Schreibweise
                    # stillschweigend aus dem Crawl.
                    if is_val and seiten_schluessel(full_link) == eigener_wirt:
                        sublinks.add(full_link)

        if manifeste:
            self.log(f"{len(manifeste)} Stream(s) gefunden (HLS/DASH) — sie werden "
                     "beim Herunterladen von yt-dlp zusammengesetzt.", "info")

        # Schon hier aussortieren, nicht erst am Ende: die meisten Grössenreihen
        # stehen ohnehin beisammen auf einer Seite (mehrere <source>, ein
        # srcset, eine Liste im JSON). So ist die Liste bereits während des
        # Scans sauber, statt erst nachdem der letzte Treffer da ist.
        if settings.get("prefer_best_variant", True):
            media_list, weg = beste_varianten(media_list)
            if weg:
                with self._varianten_sperre:
                    self._varianten_weg += weg

        if gesperrt[0]:
            with self._varianten_sperre:
                self._gesperrt_weg += gesperrt[0]
                for grund, anzahl in gruende.items():
                    self._gesperrt_gruende[grund] = (
                        self._gesperrt_gruende.get(grund, 0) + anzahl)

        return media_list, sublinks

    # Nicht öfter als so oft je Sekunde meldet eine einzelne Datei ihren Stand.
    # Ein Brocken sind 8 KB — ungebremst kämen von zwölf Fäden tausende
    # Meldungen je Sekunde in der Oberfläche an, für einen Balken, der sich um
    # ein Pixel bewegt.
    MELDE_TAKT = 0.15

    def download_items(self, items, settings, progress_callback=None, melder=None):
        """Die Auswahl herunterladen. Rückgabe: die abgelegten Pfade.

        `progress_callback(erledigt, gesamt, pfad)` zählt den Schwung.
        `melder(kennung, meldung)` berichtet über *eine* Datei; `kennung` ist
        deren `id`, `meldung` ein Wörterbuch mit `status` und, je nach Stand,
        `geladen`/`gesamt`/`pfad`/`text`. Die Status stehen in `ZUSTAENDE`.
        """
        threads = max(1, int(settings.get("threads", 8) or 8))
        if settings.get("download_kleine_zuerst", True):
            items = download_reihenfolge(items)
        self.abschnitte = max(1, min(8, int(settings.get("download_abschnitte", 4) or 1)))
        downloaded = []
        total = len(items)
        completed_count = 0
        self._dubletten_weg = 0
        self.teile_aufraeumen()
        if self.dubletten is not None:
            self._bestand_erfassen()

        # Eine Bremse für alle Fäden zusammen — sie zählt Bytes, nicht
        # Verbindungen. Auf der Stufe „Maximal" steht sie auf 0 und kostet
        # nichts als einen Vergleich je Brocken.
        stufe = settings.get("download_tempo", "voll")
        grenze = tempo.tempo_fuer(stufe, float(settings.get("bandbreite", 0) or 0))
        self.drossel.setzen(grenze)
        if grenze:
            self.log(f"Downloadtempo: {tempo.STUFEN_NAMEN.get(stufe, stufe)} "
                     f"— gebremst auf {tempo.lesbar(grenze)}", "info")

        def melden(kennung, **werte):
            if melder is not None:
                melder(kennung, werte)

        def download_worker(item):
            kennung = item.get("id")
            self._faden.kennung = kennung
            try:
                return lade_eins(item, kennung)
            finally:
                self._faden.kennung = None

        def lade_eins(item, kennung):
            if self.stop_requested or kennung in self._einzeln_ab:
                melden(kennung, status="abbruch",
                       text="" if self.stop_requested else "Abgebrochen")
                return None

            # Der Takt sitzt hier und nicht im Ladevorgang: der soll Bytes
            # schreiben und nicht wissen, wie oft eine Oberfläche zeichnen mag.
            letzte = [0.0]

            def fortschritt(geladen, gesamt, endgueltig=False):
                jetzt = time.monotonic()
                if not endgueltig and jetzt - letzte[0] < self.MELDE_TAKT:
                    return
                letzte[0] = jetzt
                melden(kennung, status="laeuft", geladen=geladen, gesamt=gesamt)

            # Vor dem Laden: dieselbe Adresse wurde schon einmal geholt, und die
            # Datei liegt noch im Zielordner. Die Prüfsumme selbst gibt es erst
            # mit den Bytes — aber diese Bytes müssen dann gar nicht erst über
            # die Leitung. Ein Teilstück eines Videos ist ein anderer Inhalt und
            # wird deshalb nicht an seiner Adresse gemessen.
            if self.dubletten is not None and not item.get("abschnitt"):
                vorhanden = self.dubletten.bekannt_url(item["url"])
                if vorhanden is not None and self._im_zielordner(vorhanden):
                    with self._dubletten_sperre:
                        self._dubletten_weg += 1
                    self.log(f"Übersprungen, schon geladen als {vorhanden.name}: "
                             f"{item['url'][:80]}", "info")
                    melden(kennung, status="doppelt", pfad=str(vorhanden))
                    return vorhanden

            melden(kennung, status="laeuft", geladen=0,
                   gesamt=int(item.get("bytes") or 0))
            try:
                # Streams gehen einen anderen Weg: hinter ihrer Adresse steht
                # kein Datenstrom, sondern ein Verzeichnis von Bruchstücken.
                if item.get("stream"):
                    pfad, status, text = self._stream_laden(
                        item["url"], referer=item.get("page"),
                        abschnitt=item.get("abschnitt"), melden=fortschritt)
                else:
                    pfad, status, text = self._download_single_file(
                        item["url"], item.get("ext", ""), item.get("type", "image"),
                        melden=fortschritt, referer=item.get("page"))
            except Exception as e:
                # Ein Faden, der hier mit einer Ausnahme herausfällt, risse
                # sonst den ganzen Schwung mit — und die übrigen Dateien mit ihm.
                self.log(f"Download-Fehler ({item.get('url', '')}): {e}", "error")
                melden(kennung, status="fehler", text=str(e))
                return None

            meldung = {"status": status}
            if text:
                meldung["text"] = text
            if pfad is not None:
                meldung["pfad"] = str(pfad)
                try:
                    meldung["geladen"] = meldung["gesamt"] = pfad.stat().st_size
                except OSError:
                    pass
            melden(kennung, **meldung)
            return pfad

        with self._lauf_sperre:
            self._lauf_aktiv = True
            self._nachzureichen = []
            # Wer erneut geladen wird, ist nicht mehr abgebrochen.
            self._einzeln_ab -= {x.get("id") for x in items}

        try:
            with ThreadPoolExecutor(max_workers=min(threads, total or 1)) as executor:
                # Nicht `as_completed`: dessen Liste steht beim Aufruf fest, und
                # eine wiederholte Datei liesse sich dann nicht mehr einreihen.
                offen = {executor.submit(download_worker, item): item for item in items}
                while offen:
                    erledigt, _ = wait(list(offen), timeout=0.25,
                                       return_when=FIRST_COMPLETED)
                    for future in erledigt:
                        offen.pop(future, None)
                        fp = future.result()
                        completed_count += 1
                        if fp:
                            downloaded.append(fp)
                        if progress_callback:
                            progress_callback(completed_count, total, fp)
                    if self.stop_requested:
                        break
                    with self._lauf_sperre:
                        neu, self._nachzureichen = self._nachzureichen, []
                    for item in neu:
                        offen[executor.submit(download_worker, item)] = item
                        total += 1
        finally:
            with self._lauf_sperre:
                self._lauf_aktiv = False
                nachzuegler, self._nachzureichen = self._nachzureichen, []
            # Was zwischen dem letzten Blick und dem Ende hereinkam, ist nicht
            # mehr gelaufen — es als still verschluckt stehen zu lassen wäre die
            # schlechteste aller Meldungen.
            for item in nachzuegler:
                melden(item.get("id"), status="fehler",
                       text="Der Lauf war schon beendet")

        if self._dubletten_weg:
            self.log(f"{self._dubletten_weg} Datei(en) waren inhaltlich schon da "
                     "und wurden nicht doppelt abgelegt", "info")
        if self.dubletten is not None:
            self.dubletten.speichern()

        return downloaded

    def nachreichen(self, items):
        """Weitere Dateien in einen *laufenden* Download einreihen.

        `False` heisst: der Lauf ist vorbei (oder wurde abgebrochen) — dann muss
        der Aufrufer einen neuen starten. Ohne diese Auskunft bliebe eine
        wiederholte Datei je nach Zeitpunkt einfach liegen.
        """
        items = [x for x in (items or []) if x.get("url")]
        if not items:
            return False
        with self._lauf_sperre:
            if not self._lauf_aktiv or self.stop_requested:
                return False
            # Einzeln abgebrochen und jetzt wieder gewollt.
            self._einzeln_ab -= {x.get("id") for x in items}
            self._nachzureichen.extend(items)
            return True

    def _ablegen(self, quelle, ext, url):
        """Eine fertige Datei aus dem Zwischenlager in den Zielordner bringen.

        Rückgabe `(pfad, status)`: `"fertig"` mit dem neuen Pfad, oder
        `"doppelt"` mit dem Pfad des Originals — dann ist `quelle` gelöscht.

        Die Prüfsumme wird gerechnet, **bevor** die Datei in den Zielordner
        kommt. Früher lag sie schon dort, unter dem Namen aus der Adresse, und
        hatte eine gleichnamige Datei bereits überschrieben, als die Prüfung
        lief. Danach bekommt sie einen Zufallsnamen (siehe `_zufallsname`).
        """
        groesse = quelle.stat().st_size
        summe = None
        if self.dubletten is not None:
            summe = dubletten.pruefsumme_datei(quelle)
            self._bestand_abgleichen(groesse)
            with self._dubletten_sperre:
                vorhanden = self._unterwegs.get(summe) or self._im_ziel.get(summe)
                if vorhanden is None:
                    gemerkt = self.dubletten.bekannt(summe)
                    if gemerkt is not None and self._im_zielordner(gemerkt):
                        vorhanden = gemerkt
                if vorhanden is None:
                    ziel = _zufallsname(self._zielordner(), ext)
                    self._unterwegs[summe] = ziel
                elif summe in self._unterwegs:
                    self._nachtragen.setdefault(summe, []).append(url)
            if vorhanden is not None:
                self.dubletten.adresse_merken(summe, url)
                try:
                    quelle.unlink()
                except OSError:
                    pass
                with self._dubletten_sperre:
                    self._dubletten_weg += 1
                self.log(f"Übersprungen, liegt schon als {vorhanden.name} vor: "
                         f"{url[:80]}", "info")
                return vorhanden, "doppelt"
        else:
            ziel = _zufallsname(self._zielordner(), ext)

        try:
            _verschieben(quelle, ziel)
        except OSError:
            # Der belegte Name darf nicht als leere Datei zurückbleiben.
            ziel.unlink(missing_ok=True)
            if summe is not None:
                with self._dubletten_sperre:
                    self._unterwegs.pop(summe, None)
                    self._nachtragen.pop(summe, None)
            raise

        if summe is not None:
            # Gemerkt, solange die Summe noch als unterwegs gilt, und beides in
            # einem Zug abgeräumt — sonst fände ein zweiter Faden sie für einen
            # Augenblick an keiner der beiden Stellen.
            self.dubletten.merken(summe, ziel, groesse, url=url)
            with self._dubletten_sperre:
                self._unterwegs.pop(summe, None)
                spaeter = self._nachtragen.pop(summe, [])
            for weitere in spaeter:
                self.dubletten.adresse_merken(summe, weitere)
        return ziel, "fertig"

    def _im_zielordner(self, pfad):
        """Liegt `pfad` direkt im Zielordner — nicht in einem Unterordner, nicht anderswo?

        Nur das zählt als „schon vorhanden". Der Index kennt Dateien aus jedem
        Ordner, in den je geladen wurde; wer für eine Seite einen eigenen
        Ordner anlegt, will darin aber jede Datei haben, auch wenn eine Kopie
        in einem anderen Ordner liegt.
        """
        return (dubletten.vergleichbar(Path(pfad).parent)
                == dubletten.vergleichbar(self.output_dir))

    def _bestand_erfassen(self):
        """Den Zielordner vor dem Lauf erfassen — Grössen, noch keine Prüfsummen.

        Der Index kennt nur, was die App selbst abgelegt hat. Was von Hand in
        den Ordner kam oder älter ist als der Index, fände er nie, und es würde
        ein zweites Mal abgelegt.

        Vorab alles zu rechnen hiesse aber, vor jedem Download den ganzen
        Ordner zu lesen — bei zehn Gigabyte eine halbe Minute, bevor die erste
        Datei losgeht. Nötig ist das nicht: zwei Dateien verschiedener Grösse
        können nicht gleich sein. Erfasst werden deshalb nur die Grössen, und
        gerechnet wird erst, wenn eine geladene Datei auf eine gleich grosse
        trifft (`_bestand_abgleichen`). Meist ist das keine.

        Nur was direkt im Zielordner liegt — Unterordner bleiben aussen vor,
        siehe `_im_zielordner`. Was der Index dort schon kennt, wird ebenfalls
        übersprungen; seine Summe steht ja fest.
        """
        self._bestand, self._bestand_sperren, self._im_ziel = {}, {}, {}
        try:
            eintraege = list(os.scandir(self.output_dir))
        except OSError:
            return                      # Ordner gibt es noch nicht
        bekannt = self.dubletten.bekannte_pfade()
        anzahl = 0
        for e in eintraege:
            try:
                if not e.is_file(follow_symlinks=False):
                    continue
                # Unter Windows kommt die Grösse aus dem Verzeichnis selbst —
                # kein Zugriff auf die Datei.
                groesse = e.stat().st_size
            except OSError:
                continue
            gemerkt = bekannt.get(dubletten.vergleichbar(e.path))
            if not groesse or (gemerkt is not None and gemerkt in (0, groesse)):
                continue
            self._bestand.setdefault(groesse, []).append(Path(e.path))
            anzahl += 1

        self._bestand_sperren = {g: threading.Lock() for g in self._bestand}
        if anzahl:
            self.log(f"Zielordner: {anzahl} Datei(en), die der Prüfsummen-Index noch "
                     "nicht kennt, werden mit abgeglichen", "info")

    def _bestand_abgleichen(self, groesse):
        """Gleich grosse Dateien aus dem Zielordner nachrechnen und merken.

        Je Grösse genau einmal im Lauf. Gesperrt wird je Grösse: ein zweiter
        Faden mit derselben Grösse wartet, bis gerechnet ist — sonst fände er
        die Summe noch nicht und legte die Dublette doch ab. Fäden mit anderen
        Grössen laufen ungehindert weiter.

        Die Summe kommt zweimal unter: in den Index, damit der nächste Lauf
        nicht neu rechnet, und in `_im_ziel` für diesen Lauf. Der Index allein
        reichte nicht — liegt derselbe Inhalt schon in einem anderen Ordner,
        behält er jenen Ort und nennt diesen nicht.
        """
        sperre = self._bestand_sperren.get(groesse)
        if sperre is None:
            return
        with sperre:
            for pfad in self._bestand.pop(groesse, None) or ():
                try:
                    summe = dubletten.pruefsumme_datei(pfad)
                except OSError:
                    continue            # inzwischen gelöscht oder gesperrt
                self.dubletten.bestand_merken(summe, pfad, groesse)
                with self._dubletten_sperre:
                    self._im_ziel.setdefault(summe, pfad)

    def _zielordner(self):
        """Der Zielordner — angelegt erst, wenn wirklich etwas hineinkommt."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        return self.output_dir

    # ------------------------------------------------------------------
    # Teilstücke — was einen abgebrochenen Download fortsetzbar macht
    # ------------------------------------------------------------------

    def _teil_pfad(self, url):
        """Wohin die Bytes wandern, solange die Datei noch nicht fertig ist.

        Der Name kommt aus der Adresse und nicht aus dem Dateinamen: welchen
        Namen die Datei am Ende trägt, steht erst fest, wenn ihre ersten Bytes
        da sind — der Ort muss aber schon vorher bekannt sein, sonst fände ein
        zweiter Versuch das Angefangene nicht wieder.
        """
        self.teile_dir.mkdir(parents=True, exist_ok=True)
        marke = hashlib.md5(url.encode("utf-8", "ignore")).hexdigest()
        return self.teile_dir / f"{marke}.teil"

    def teile_aufraeumen(self, alter=TEIL_ALTER):
        """Liegengebliebene Teilstücke wegräumen, die niemand mehr fortsetzt."""
        if not self.teile_dir.is_dir():
            return
        grenze = time.time() - alter
        # `yt_*` sind die Reste abgebrochener yt-dlp-Läufe (siehe `_stream_laden`).
        for teil in [*self.teile_dir.glob("*.teil"), *self.teile_dir.glob("*.abschnitte"),
                     *self.teile_dir.glob("yt_*")]:
            try:
                if teil.stat().st_mtime < grenze:
                    teil.unlink()
            except OSError:
                pass

    @staticmethod
    def _gesamtgroesse(antwort, schon):
        """Wie gross die ganze Datei ist — 0, wenn der Server es nicht sagt.

        Bei einer Teillieferung nennt `Content-Length` nur den Rest; die volle
        Grösse steht hinter dem Schrägstrich in `Content-Range`.
        """
        bereich = antwort.headers.get("Content-Range") or ""
        if "/" in bereich:
            rest = bereich.rsplit("/", 1)[1].strip()
            if rest.isdigit():
                return int(rest)
        laenge = antwort.headers.get("Content-Length") or ""
        if laenge.strip().isdigit():
            return int(laenge) + schon
        return 0

    def _teil_holen(self, url, teil, proxy, melden=None, referer=None):
        """Bytes in das Teilstück holen, fortsetzend wo möglich.

        Rückgabe: `(ausgang, content_type)`. `ausgang` ist `"fertig"`,
        `"abbruch"` — oder ein Text, der sagt, woran es lag. Liegt schon etwas
        da, wird per `Range` ab dieser Stelle weitergefragt; antwortet der
        Server darauf nicht mit `206`, kann er es nicht, und es geht von vorn
        los. Alles andere ergäbe eine Datei, die zweimal anfängt und nirgends
        aufhört.

        `referer` ist die Seite, auf der die Adresse stand. Vorschau und
        Streams schickten sie schon immer mit, der Download nicht — und bei
        Hotlink-Schutz (KVS: `get_file/…`) gab es dann 403, obwohl dieselbe
        Datei in der Vorschau lief.
        """
        proxies = proxy.requests_dict() if proxy else None
        zustand = self._abschnitte_lesen(teil)
        if zustand is not None:
            return self._abschnitte_laden(url, teil, proxy, referer, zustand, melden)

        schon = teil.stat().st_size if teil.is_file() else 0
        kopfzeilen = {}
        if schon:
            kopfzeilen["Range"] = f"bytes={schon}-"
        if referer:
            kopfzeilen["Referer"] = referer
        antwort = self.session.get(
            url, stream=True, timeout=15, proxies=proxies,
            headers=kopfzeilen or None)
        art_kopfzeile = antwort.headers.get("Content-Type")

        # 416 heisst: ab dieser Stelle gibt es nichts mehr. Der vorige Versuch
        # endete also genau am Dateiende — das Teilstück ist vollständig.
        if schon and antwort.status_code == 416:
            antwort.close()
            return "fertig", None

        with antwort:
            antwort.raise_for_status()
            fortsetzen = bool(schon) and antwort.status_code == 206
            if schon and not fortsetzen:
                self.log(f"Der Server liefert nicht ab Byte {schon} — {url[:70]} "
                         "wird von vorn geladen.", "info")
                schon = 0

            gesamt = self._gesamtgroesse(antwort, schon)
            brocken = antwort.iter_content(chunk_size=8192)

            if not schon:
                # Bewusst mehr als die 64 Bytes, die zum Erkennen des Formats
                # genügen: ob ein PNG animiert ist, steht erst weiter hinten.
                kopf = next(brocken, b"")
                _ext, erste_art, _quelle = medientypen.bestimme(
                    url, art_kopfzeile, kopf[:medientypen.ANIM_BYTES],
                    standard_art="image")
                if erste_art == "html":
                    # HTTP 200 mit einer Anmelde- oder Fehlerseite. Früher wurde
                    # daraus eine `.jpg`, die kein Betrachter öffnen kann.
                    return "Keine Mediendatei, sondern eine Webseite", art_kopfzeile
                if erste_art == "manifest":
                    return ("Streaming-Verzeichnis statt Datei — für HLS/DASH "
                            "fehlt das Zusammensetzen"), art_kopfzeile
            else:
                kopf = b""

            if self._abschnitte_lohnen(url, antwort, schon, gesamt):
                return self._abschnitte_beginnen(
                    url, teil, proxy, referer, antwort, brocken, kopf,
                    gesamt, art_kopfzeile, melden)

            geladen = schon
            # Anhängen statt überschreiben, wenn schon etwas dasteht — das ist
            # der ganze Zweck der Übung.
            with open(teil, "ab" if schon else "wb") as f:
                if kopf:
                    f.write(kopf)
                    geladen += len(kopf)
                for chunk in brocken:
                    if self._abbruch_gewollt():
                        return "abbruch", art_kopfzeile
                    # Vor dem Schreiben bremsen, nicht danach: sonst liefe die
                    # Wartezeit erst auf, wenn die Bytes längst durch die
                    # Leitung sind, und die Bremse käme immer einen Brocken
                    # zu spät.
                    if self.drossel.nimm(len(chunk), self._abbruch_ereignis):
                        return "abbruch", art_kopfzeile
                    f.write(chunk)
                    geladen += len(chunk)
                    if melden is not None:
                        melden(geladen, gesamt)
        return "fertig", art_kopfzeile

    # -- Abschnitts-Download -------------------------------------------------

    @staticmethod
    def _zustand_pfad(teil):
        return teil.with_name(teil.name + ".abschnitte")

    def _abschnitte_lesen(self, teil):
        """Der gemerkte Stand eines geteilten Downloads — oder None.

        Passt er nicht zum Teilstück (anders gross, kaputt), gilt er nicht:
        beides wird weggeräumt, und die Datei lädt neu wie jede andere.
        """
        pfad = self._zustand_pfad(teil)
        if not pfad.is_file():
            return None
        try:
            zustand = json.loads(pfad.read_text(encoding="utf-8"))
            gesamt = int(zustand["gesamt"])
            stuecke = [[int(a), int(e), int(g)] for a, e, g in zustand["stuecke"]]
            if not teil.is_file() or teil.stat().st_size != gesamt or not stuecke:
                raise ValueError("passt nicht zum Teilstück")
            zustand["stuecke"] = stuecke
            return zustand
        except (OSError, ValueError, KeyError, TypeError):
            for weg in (pfad, teil):
                try:
                    weg.unlink(missing_ok=True)
                except OSError:
                    pass
            return None

    def _abschnitte_sichern(self, teil, zustand):
        try:
            pfad = self._zustand_pfad(teil)
            zwischen = pfad.with_name(pfad.name + ".neu")
            zwischen.write_text(json.dumps(zustand), encoding="utf-8")
            zwischen.replace(pfad)
        except OSError:
            pass

    def _abschnitte_lohnen(self, url, antwort, schon, gesamt):
        """Teilen? Nur bei einem frischen, grossen Download mit Range-Zusage."""
        if self.abschnitte <= 1 or schon or gesamt < ABSCHNITT_AB:
            return False
        if antwort.status_code != 200:
            return False
        if "bytes" not in (antwort.headers.get("Accept-Ranges") or "").lower():
            return False
        # Komprimiert ausgeliefert passt die Grösse nicht zu den Bytes, die
        # ankommen — Medien sind das praktisch nie, aber dann lieber nicht.
        if (antwort.headers.get("Content-Encoding") or "identity").lower() != "identity":
            return False
        return urlparse(url).netloc.lower() not in self._ohne_abschnitte

    def _abschnitte_beginnen(self, url, teil, proxy, referer, antwort, brocken,
                             kopf, gesamt, art_kopfzeile, melden):
        """Die Datei aufteilen. Die schon offene Antwort wird Abschnitt 0."""
        n = self.abschnitte
        groesse = -(-gesamt // n)                       # aufgerundet
        stuecke = [[i * groesse, min(gesamt, (i + 1) * groesse), 0] for i in range(n)]
        stuecke = [st for st in stuecke if st[0] < st[1]]
        # Die volle Grösse gleich anlegen: jeder Abschnitt schreibt an seine
        # Stelle, und ein Fortsetzen erkennt das Teilstück an seiner Grösse.
        with open(teil, "wb") as f:
            f.truncate(gesamt)
        zustand = {"gesamt": gesamt, "art": art_kopfzeile, "stuecke": stuecke}
        self._abschnitte_sichern(teil, zustand)
        self.log(f"Grosse Datei ({gesamt // (1024 * 1024)} MB) — lade in "
                 f"{len(stuecke)} Abschnitten gleichzeitig", "info")
        return self._abschnitte_laden(url, teil, proxy, referer, zustand, melden,
                                      erster=(kopf, brocken))

    def _abschnitte_laden(self, url, teil, proxy, referer, zustand, melden,
                          erster=None):
        """Alle offenen Abschnitte gleichzeitig laden. Rückgabe wie `_teil_holen`.

        `erster`: `(kopf, brocken)` einer schon laufenden Antwort ab Byte 0 —
        sie füllt Abschnitt 0, ohne dass dafür eine neue Verbindung aufgeht.
        """
        proxies = proxy.requests_dict() if proxy else None
        gesamt = zustand["gesamt"]
        stuecke = zustand["stuecke"]
        # Was davon schon *auf der Platte* steht. Gemerkt wird nur das: ein
        # Stand, der weiter ist als die Datei, ergäbe nach einem Absturz eine
        # Datei mit Löchern. Lieber ein Megabyte doppelt laden.
        gesichert = [g for _a, _e, g in stuecke]
        sperre = threading.Lock()
        kennung = getattr(self._faden, "kennung", None)
        fehler = []                     # (Abschnitt, Text)
        einzeln = threading.Event()     # Server teilt doch nicht: zurück zu einer Verbindung

        def gewollt():
            if self.stop_requested:
                return False
            return kennung is None or kennung not in self._einzeln_ab

        def schreiben(i, f, daten):
            """Schreiben, was in Abschnitt i noch hineingehört. False: er ist voll."""
            anfang, ende, geladen = stuecke[i]
            rest = ende - anfang - geladen
            if rest <= 0:
                return False
            daten = daten[:rest]
            if self.drossel.nimm(len(daten), self._abbruch_ereignis):
                return False
            f.write(daten)
            with sperre:
                stuecke[i][2] += len(daten)
            return stuecke[i][2] < ende - anfang

        def abschnitt(i, quelle=None):
            self._faden.kennung = kennung
            anfang, ende, _ = stuecke[i]
            versuche = 0
            try:
                with open(teil, "r+b") as f:
                    seit_sicherung = 0
                    while gewollt() and not einzeln.is_set():
                        geladen = stuecke[i][2]
                        if geladen >= ende - anfang:
                            return
                        f.seek(anfang + geladen)
                        try:
                            if quelle is not None:
                                kopf, brocken = quelle
                                quelle = None
                                daten_folge = [kopf] if kopf else []
                                antwort = None
                            else:
                                kopfzeilen = {"Range": f"bytes={anfang + geladen}-{ende - 1}"}
                                if referer:
                                    kopfzeilen["Referer"] = referer
                                antwort = self.session.get(url, stream=True, timeout=15,
                                                           proxies=proxies, headers=kopfzeilen)
                                if antwort.status_code != 206:
                                    antwort.close()
                                    einzeln.set()
                                    return
                                brocken, daten_folge = antwort.iter_content(64 * 1024), []
                            try:
                                for daten in daten_folge:
                                    schreiben(i, f, daten)
                                for daten in brocken:
                                    if not gewollt() or einzeln.is_set():
                                        return
                                    voll = not schreiben(i, f, daten)
                                    seit_sicherung += len(daten)
                                    if seit_sicherung >= ABSCHNITT_SICHERN:
                                        f.flush()
                                        gesichert[i] = stuecke[i][2]
                                        seit_sicherung = 0
                                    if voll:
                                        break
                            finally:
                                if antwort is not None:
                                    antwort.close()
                        except (requests.ConnectionError, requests.Timeout,
                                requests.exceptions.ChunkedEncodingError) as e:
                            versuche += 1
                            if versuche >= ABSCHNITT_VERSUCHE:
                                fehler.append((i, str(e)))
                                return
                            time.sleep(0.5 * versuche)
                    f.flush()
            except OSError as e:
                fehler.append((i, str(e)))

        offen = [i for i, (a, e, g) in enumerate(stuecke) if g < e - a]
        faeden = []
        for i in offen:
            quelle = erster if (erster is not None and i == 0) else None
            t = threading.Thread(target=abschnitt, args=(i, quelle),
                                 name=f"abschnitt-{i}", daemon=True)
            t.start()
            faeden.append(t)

        def stand_auf_platte():
            return dict(zustand, stuecke=[[a, e, gesichert[i]]
                                          for i, (a, e, _g) in enumerate(stuecke)])

        letzte_sicherung = time.monotonic()
        while any(t.is_alive() for t in faeden):
            time.sleep(0.15)
            if melden is not None:
                melden(sum(st[2] for st in stuecke), gesamt)
            if time.monotonic() - letzte_sicherung > 1.0:
                self._abschnitte_sichern(teil, stand_auf_platte())
                letzte_sicherung = time.monotonic()

        # Alle Fäden sind durch und haben ihre Datei geschlossen — jetzt steht
        # wirklich alles auf der Platte, was sie gezählt haben.
        self._abschnitte_sichern(teil, zustand)
        fertig = all(g >= e - a for a, e, g in stuecke)
        if fertig:
            try:
                self._zustand_pfad(teil).unlink(missing_ok=True)
            except OSError:
                pass
            if melden is not None:
                melden(gesamt, gesamt)
            return "fertig", zustand.get("art")
        if einzeln.is_set():
            # Der Server sagte „Accept-Ranges", lieferte aber doch nicht in
            # Abschnitten. Für diesen Wirt nicht mehr teilen und die Datei
            # neu über eine Verbindung holen.
            self._ohne_abschnitte.add(urlparse(url).netloc.lower())
            self.log(f"{urlparse(url).netloc} liefert keine Abschnitte — "
                     "lade über eine Verbindung", "info")
            for weg in (self._zustand_pfad(teil), teil):
                try:
                    weg.unlink(missing_ok=True)
                except OSError:
                    pass
            return self._teil_holen(url, teil, proxy, melden, referer)
        if not gewollt():
            return "abbruch", zustand.get("art")
        # Ein Abschnitt kam auch nach mehreren Versuchen nicht durch. Als
        # Ausnahme, nicht als Ausgang: dann bleibt das Teilstück samt Stand
        # liegen, und „Erneut versuchen" macht bei jedem Abschnitt weiter.
        raise IOError(f"Abschnitt {fehler[0][0] + 1} abgebrochen: {fehler[0][1]}"
                      if fehler else "Abschnitts-Download unvollständig")

    def _teil_ablegen(self, teil, url, ext, art, content_type=None):
        """Das fertige Teilstück prüfen, auf Dubletten prüfen und ablegen.

        Die Art wird aus dem Kopf der fertigen Datei bestimmt und nicht aus dem
        Datenstrom: bei einem fortgesetzten Download liegt dessen Anfang längst
        auf der Platte, und ein zweiter Weg nur für diesen Fall wäre ein
        zweiter Weg, der falsch liegen kann. Gebraucht wird sie nur noch für die
        Endung — der Name ist ein Zufallsname, einen Unterordner je Art gibt es
        nicht mehr.
        """
        with open(teil, "rb") as f:
            kopf = f.read(medientypen.ANIM_BYTES)
        echte_ext, _echte_art, quelle = medientypen.bestimme(
            url, content_type, kopf, standard_art=art)

        if echte_ext and ext and echte_ext != ext:
            self.log(f"Endung berichtigt: {ext} -> {echte_ext} (laut {quelle})", "info")
        elif not echte_ext:
            # Lieber ohne Endung ablegen als mit einer erfundenen: eine falsch
            # benannte Datei meldet einen Defekt, den sie nicht hat.
            self.log(f"Art nicht feststellbar, Datei ohne Endung abgelegt: {url}",
                     "warning")

        # Gelesen wird die fertige Datei, nicht der Datenstrom. Beim Fortsetzen
        # sind die frühen Bytes aus einem anderen Anlauf und nirgends mehr
        # greifbar — eine mitlaufende Summe wäre dann die Summe eines halben
        # Downloads.
        pfad, status = self._ablegen(teil, echte_ext, url)
        if status == "fertig":
            self.log(f"Heruntergeladen: {pfad.name}", "success")
        return pfad, status

    def _download_single_file(self, url, ext, art="image", melden=None, referer=None):
        """Eine Datei per HTTP holen. Rückgabe: `(pfad, status, text)`.

        Geschrieben wird in ein Teilstück und erst am Ende an seinen Platz
        gelegt. Das kostet ein Umbenennen und bringt zweierlei: ein Abbruch
        hinterlässt keine halbe Datei zwischen den fertigen, und ein zweiter
        Versuch macht dort weiter, wo der erste aufhörte.
        """
        proxy = self._pick_proxy()
        teil = self._teil_pfad(url)
        try:
            ausgang, content_type = self._teil_holen(url, teil, proxy, melden, referer)
        except Exception as e:
            if self.proxy_pool:
                self.proxy_pool.report_failure(proxy)
            self.log(f"Download-Fehler ({url}): {e}", "error")
            return None, "fehler", str(e)

        if ausgang == "abbruch":
            # Das Teilstück bleibt liegen: genau daran setzt der nächste
            # Versuch an.
            return None, "abbruch", ""
        if ausgang != "fertig":
            # Keine Mediendatei — was da kam, ist auch beim zweiten Mal keine.
            try:
                teil.unlink(missing_ok=True)
            except OSError:
                pass
            self.log(f"{ausgang}: {url}", "warning")
            return None, "fehler", ausgang

        # Eine Antwort ohne Inhalt gilt nicht als geladene Datei — sonst stünde
        # am Ende eine 0-Byte-Datei im Ordner und die Zählung meldete Erfolg.
        if not teil.is_file() or teil.stat().st_size == 0:
            try:
                teil.unlink(missing_ok=True)
            except OSError:
                pass
            return None, "fehler", "Der Server lieferte keine Daten"

        try:
            pfad, status = self._teil_ablegen(teil, url, ext, art, content_type)
        except OSError as e:
            self.log(f"Ablegen fehlgeschlagen ({url}): {e}", "error")
            return None, "fehler", str(e)

        if self.proxy_pool:
            self.proxy_pool.report_success(proxy)
        return pfad, status, ""

    # ------------------------------------------------------------------
    # Streams (HLS/DASH) über yt-dlp
    # ------------------------------------------------------------------

    def _yt_zugang(self, url, referer=None):
        """Die Argumente, mit denen yt-dlp dieselbe Tür benutzt wie der Browser.

        Ohne sie steht yt-dlp bei jeder geprüften Seite vor einem 403 und
        meldet, es finde kein Video — obwohl es nie hineingesehen hat. Kekse
        und Kennstring gehören dabei zusammen: ein Zutrittskeks gilt nur unter
        dem Kennstring, unter dem er ausgestellt wurde.
        """
        zusatz = []
        keksdatei = self._keksdatei(url)
        if keksdatei:
            zusatz += ["--cookies", keksdatei]
        _kekse, kennung, route = keksglas.holen(url)
        # Auch ohne Keks für gerade diese Domain ist der Kennstring des echten
        # Browsers die bessere Wahl als ein selbstgebauter.
        kennung = kennung or keksglas.kennstring()
        # Der Kennstring des Browsers, nicht unserer: sie müssen zueinander
        # passen, sonst ist der Keks wertlos.
        zusatz += ["--user-agent", kennung or USER_AGENT]
        # Dieselbe Leitung wie beim Erwerb. Ein Zutrittskeks, der über einen
        # Proxy ausgestellt wurde, gilt von der eigenen Adresse aus nicht — er
        # führt dann nicht zu einem Fehler, sondern wieder vor die Prüfung.
        if route:
            zusatz += ["--proxy", route]
        if referer:
            zusatz += ["--referer", referer]
        return zusatz

    def _spielbare_adresse(self, url, referer=None):
        """Eine Adresse, an der yt-dlp wirklich etwas findet — oder `url` selbst.

        Für Seiten, deren Aufbau yt-dlp nicht kennt. Statt sie nachzubauen wird
        die Seite im Browser geöffnet und mitgelesen, was ihr Player anfordert.
        Das Ergebnis ist eine Manifest- oder Dateiadresse, mit der yt-dlp dann
        ohne Kenntnis der Seite zurechtkommt.

        Der Referer muss danach die *Seite* bleiben, nicht das Manifest: Server
        mit Hotlink-Schutz liefern die Bruchstücke sonst nicht aus.
        """
        treffer = self._seite_anzapfen(url)
        if not treffer:
            return None
        self.log(f"Stream hinter {url[:60]} gefunden: {treffer[0][:80]}", "success")
        return treffer[0]

    def _stream_laden(self, url, referer=None, abschnitt=None, melden=None):
        """Einen HLS/DASH-Stream über yt-dlp holen. `(pfad, status, text)`.

        Hier wird bewusst nichts selbst gebaut. Eine `.m3u8` in ihre Bruchstücke
        zu zerlegen, sie einzeln zu laden, die Reihenfolge zu wahren, mit
        Verschlüsselung, Werbeeinschüben und wechselnden Qualitätsstufen
        umzugehen — das ist die Arbeit, die yt-dlp seit Jahren macht. Sie
        nachzubauen hiesse, sie schlechter zu machen.

        `abschnitt` ist ein Zeitbereich wie `*0-30` und braucht ffmpeg; ohne
        ffmpeg wird er stillschweigend ausgelassen, statt den ganzen Download
        scheitern zu lassen — ein vollständiges Video ist besser als keines.
        """
        werkzeug = helfer.finden("yt-dlp")
        if werkzeug is None:
            text = ("Für Streams wird yt-dlp gebraucht — unter Einstellungen → "
                    "Helfer nachrüstbar.")
            self.log(text, "warning")
            return None, "fehler", text

        # yt-dlp lädt ins Zwischenlager, unter einem Namen aus der Adresse: der
        # bleibt über Anläufe gleich, und nur so setzt `--continue` an der
        # angefangenen Datei an. In den Zielordner kommt sie erst fertig und
        # mit Zufallsnamen, über denselben Weg wie jede andere Datei.
        self.teile_dir.mkdir(parents=True, exist_ok=True)
        marke = hashlib.md5(f"{url}|{abschnitt or ''}".encode("utf-8", "ignore")).hexdigest()
        vorlage = str(self.teile_dir / f"yt_{marke}.%(ext)s")
        ffmpeg = helfer.finden("ffmpeg")

        # Zweimal gebraucht — einmal für die Adresse, wie sie hereinkam, und
        # einmal für die, die der Browser hinter der Seite gefunden hat.
        def bauen(ziel_url, ziel_referer):
            # `--continue` setzt an einer abgebrochenen `.part` an, statt sie
            # wegzuwerfen. Das war früher mit `--no-part` ausgeschlossen: ohne
            # Zwischendatei gibt es nichts fortzusetzen, und ein Abbruch bei
            # Minute 40 hiess, wieder bei null anzufangen. Der Preis ist eine
            # `.part` im Videoordner, solange geladen wird — sie verschwindet
            # mit dem letzten Byte.
            b = [str(werkzeug), "--no-playlist", "--newline",
                 "--continue", "--restrict-filenames",
                 "--concurrent-fragments", str(STREAM_BRUCHSTUECKE),
                 "-o", vorlage, ziel_url]
            if ffmpeg is not None:
                # yt-dlp sucht ffmpeg sonst nur im PATH — unseres liegt daneben.
                b[1:1] = ["--ffmpeg-location", str(ffmpeg.parent)]
            b[1:1] = self._yt_zugang(ziel_url, ziel_referer)
            if abschnitt:
                if ffmpeg is None:
                    self.log("Teilstück verlangt ffmpeg — es wird das ganze "
                             "Video geladen.", "warning")
                else:
                    b[1:1] = ["--download-sections", abschnitt]
            return b

        # Eine Einbettung wie in `adresse_aufloesen` vorab entpacken — yt-dlp
        # fände dort nur die Adresse, die 404 liefert.
        einbettung = ist_kvs_einbettung(url)
        ziel, ziel_referer = url, referer
        if einbettung:
            echt = self._verschleierte_adresse(url, referer)
            if echt:
                ziel, ziel_referer = echt, referer or url
        pfad, status, text = self._yt_dlp_ausfuehren(bauen(ziel, ziel_referer),
                                                     url, melden)

        # Zweiter Anlauf über den Browser. Dass yt-dlp scheitert, heisst bei
        # einer Videoseite meist nur, dass es deren Aufbau nicht kennt — das
        # Video ist da, es steht nur nicht dort, wo yt-dlp sucht. Ein Abbruch
        # durch den Nutzer ist dagegen kein Fehlschlag und wird nicht wiederholt.
        if pfad is None and status == "fehler" and not self.stop_requested:
            echt = None if einbettung else self._verschleierte_adresse(url, referer)
            echt = echt or self._spielbare_adresse(url, referer)
            if echt and echt != ziel:
                # Der Referer bleibt die Seite: das Manifest liegt oft auf einem
                # anderen Wirt, der ohne sie nicht ausliefert.
                pfad, status, text = self._yt_dlp_ausfuehren(
                    bauen(echt, referer or url), echt, melden)

        if pfad is None:
            return pfad, status, text
        self._bildspur_pruefen(pfad, ffmpeg)
        try:
            pfad, status = self._ablegen(pfad, pfad.suffix.lower(), url)
        except OSError as e:
            self.log(f"Ablegen fehlgeschlagen ({url[:80]}): {e}", "error")
            return None, "fehler", str(e)
        if status == "fertig":
            self.log(f"Stream abgelegt als {pfad.name}", "success")
        return pfad, status, text

    def _bildspur_pruefen(self, pfad, ffmpeg):
        """Steckt in der geladenen Datei überhaupt ein Bild?

        Bei getrennt ausgelieferter Bild- und Tonspur braucht yt-dlp ffmpeg,
        um beide zu vereinen. Fehlt es, kann am Ende eine Datei stehen, die nur
        Ton enthält — gemessen an einem HLS-Teststream: ohne ffmpeg kam eine
        reine ac3-Spur heraus, mit ffmpeg h264 1920×1080 plus Ton.

        Gemeldet wurde das bis hierher als „Stream geladen". Eine Datei ohne
        Bild als Erfolg auszugeben ist schlimmer als ein ehrlicher Fehlschlag:
        man merkt es erst beim Abspielen, und dann ist der Zusammenhang weg.

        Geprüft wird mit `ffprobe`, das neben ffmpeg liegt. Fehlt es, wird
        nichts behauptet — dann steht nur der Hinweis da, dass es ungeprüft ist.
        """
        if ffmpeg is None:
            self.log(f"{pfad.name}: ohne ffmpeg nicht prüfbar, ob eine Bildspur "
                     "enthalten ist — bei getrennten Spuren kann reiner Ton "
                     "herauskommen (Einstellungen → Helfer)", "warning")
            return

        probe = ffmpeg.parent / "ffprobe.exe"
        if not probe.is_file():
            return
        try:
            fertig = subprocess.run(
                [str(probe), "-v", "error", "-select_streams", "v",
                 "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(pfad)],
                capture_output=True, text=True, timeout=30,
                creationflags=_KEIN_FENSTER)
        except (OSError, subprocess.TimeoutExpired):
            return
        if fertig.returncode == 0 and "video" not in (fertig.stdout or ""):
            self.log(f"{pfad.name} enthält nur Ton, kein Bild — die Seite "
                     "liefert Bild und Ton getrennt aus, und das Vereinen ist "
                     "misslungen.", "error")

    def adresse_aufloesen(self, url, referer=None):
        """Die spielbare Adresse hinter einer Video-*Seite* — oder None.

        Aus dem JSON einer Seite kommen oft Adressen wie
        `https://beispiel.com/videos/titel-xyz`: das ist die Seite, auf der ein
        Video liegt, nicht die Datei. Ein Abruf liefert HTML, die Vorschau
        bleibt schwarz, und der Download legt eine unbrauchbare Datei ab.

        yt-dlp kennt den Aufbau hunderter Portale und nennt auf `-g` hin die
        Adresse, die wirklich Bilddaten liefert. Sie hält meist nur Stunden —
        sie taugt für die Vorschau, nicht zum Merken.

        Bevorzugt wird eine Fassung, in der Bild und Ton schon vereint sind;
        nur die lässt sich direkt abspielen. Gibt es keine — bei einem
        HLS-Manifest die Regel —, nimmt yt-dlp seine übliche Wahl.

        Kennt yt-dlp die Seite nicht, ist damit noch nichts verloren: dann wird
        sie im Browser geöffnet und mitgelesen, was ihr Player anfordert. Das
        greift auch dort, wo für die Seite nie jemand einen Extraktor
        geschrieben hat — und dort, wo eine Prüfung davorsteht, die nur ein
        echter Browser besteht.
        """
        werkzeug = helfer.finden("yt-dlp")
        if not url:
            return None

        # Bei einer Einbettung vor yt-dlp: es meldet dort sonst eine Adresse,
        # die 404 liefert (siehe `verschleierte_videoadresse`).
        einbettung = ist_kvs_einbettung(url)
        if einbettung:
            adresse = self._verschleierte_adresse(url, referer)
            if adresse:
                return adresse

        if werkzeug is not None:
            adresse = self._yt_adresse(werkzeug, url, referer)
            if adresse:
                return adresse

        # yt-dlp kam nicht weiter. Die Seite selbst befragen — erst per
        # schlichtem Abruf, dann im Browser.
        if not einbettung:
            adresse = self._verschleierte_adresse(url, referer)
            if adresse:
                return adresse
        return self._spielbare_adresse(url, referer)

    def _verschleierte_adresse(self, url, referer=None):
        """Die Adresse aus `verschleierte_videoadresse` — oder None.

        Bei einer KVS-Einbettung wird stattdessen die Videoseite dahinter
        gefragt. Ohne Proxy: die Adresse gilt nur für die IP, die die Seite
        abgerufen hat, und abgespielt wird von hier aus.
        """
        teile = urlparse(url)
        einbettung = _KVS_EINBETTUNG.match(teile.path)
        seite = (f"{teile.scheme}://{teile.netloc}/videos/{einbettung.group(1)}/x/"
                 if einbettung else url)
        try:
            with self.session.get(seite, timeout=12, stream=True,
                                  headers={"Referer": referer} if referer else None) as antwort:
                if (antwort.status_code != 200
                        or "html" not in antwort.headers.get("Content-Type", "")):
                    return None
                adresse = verschleierte_videoadresse(antwort.text)
        except requests.RequestException:
            return None
        if adresse:
            self.log(f"Verschleierte Adresse hinter {url[:60]} entpackt", "success")
        return adresse

    def _yt_adresse(self, werkzeug, url, referer):
        """`yt-dlp -g` fragen. None, wenn es nichts findet."""
        # `b` ist die vereinte Fassung, dahinter die übliche Wahl von yt-dlp.
        # Früher waren das zwei Aufrufe — `-f best`, und bei „Requested format
        # is not available" ein zweiter ohne. Jeder Aufruf zahlt aber erst den
        # Start von yt-dlp und holt die Seite neu; der Rückfall innerhalb von
        # `-f` kostet dagegen nichts, die Formate liegen dann schon vor.
        befehl = [str(werkzeug), "--no-playlist", "--no-warnings", "-g",
                  "-f", "b/bv*+ba/b"]
        befehl += self._yt_zugang(url, referer)
        try:
            fertig = subprocess.run(befehl + [url], capture_output=True,
                                    text=True, timeout=60,
                                    creationflags=_KEIN_FENSTER)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if fertig.returncode != 0:
            return None
        zeilen = [z.strip() for z in (fertig.stdout or "").splitlines()
                  if z.strip().startswith("http")]
        # Mehrere Zeilen heissen getrennte Bild- und Tonspur — die erste ist
        # das Bild. Zum Ansehen genügt sie; zusammengefügt wird erst beim
        # Herunterladen.
        return zeilen[0] if zeilen else None

    def _yt_dlp_ausfuehren(self, befehl, url, melden=None):
        """Aufruf samt Mitlesen der Ausgabe. `(pfad, status, text)`.

        Der Pfad wird aus der Ausgabe gelesen und nicht geraten: yt-dlp
        entscheidet den Dateinamen selbst — aus Titel, Kennung und dem Format,
        das es am Ende wählt — und benennt beim Zusammenfügen noch einmal um.

        Aus derselben Ausgabe kommt der Fortschritt. Selbst zu zählen ginge
        hier nicht: was durch die Leitung geht, sind Bruchstücke, und wie viele
        noch folgen, weiss nur yt-dlp.
        """
        gefunden = None
        letzter_fehler = ""
        try:
            lauf = subprocess.Popen(
                befehl, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=_KEIN_FENSTER)
        except OSError as e:
            self.log(f"yt-dlp liess sich nicht starten: {e}", "error")
            return None, "fehler", str(e)

        try:
            for zeile in lauf.stdout:
                zeile = zeile.rstrip()
                if not zeile:
                    continue
                if self._abbruch_gewollt():
                    lauf.terminate()
                    self.log("Stream-Download abgebrochen", "warning")
                    return None, "abbruch", ""
                pfad = _yt_zielpfad(zeile)
                if pfad:
                    gefunden = Path(pfad)
                    continue
                if zeile.startswith("ERROR"):
                    letzter_fehler = zeile[:160]
                    self.log(f"yt-dlp: {letzter_fehler}", "error")
                    continue
                if melden is not None:
                    stand = _yt_stand(zeile)
                    if stand:
                        melden(*stand)
        finally:
            lauf.wait()

        if lauf.returncode != 0:
            self.log(f"yt-dlp scheiterte an {url[:80]} (Code {lauf.returncode})",
                     "error")
            return None, "fehler", letzter_fehler or f"yt-dlp: Code {lauf.returncode}"
        if gefunden is not None and gefunden.is_file():
            self.log(f"Stream geladen: {gefunden.name}", "success")
            return gefunden, "fertig", ""
        text = "yt-dlp meldete Erfolg, die Datei ist aber nicht auffindbar"
        self.log(f"{text}: {url[:80]}", "warning")
        return None, "fehler", text

    def close(self):
        sitzung, self._chrome_sitzung = self._chrome_sitzung, None
        if sitzung is not None:
            try:
                sitzung.close()
            except Exception:
                pass
        # Ein laufender Abbruch hält die Browser noch fest, um ihren DOM zu
        # retten — er ist Daemon, damit er das Programm nie am Beenden hindert.
        # Genau deshalb muss hier auf ihn gewartet werden: sonst endet der
        # Prozess mitten im Aufräumen, und ein headless Chrome bleibt stehen.
        thread, self._abbruch_thread = self._abbruch_thread, None
        if thread is not None:
            thread.join(self.ABBRUCH_FRIST + 8.0)
        self._alle_beenden(self._browser_einsammeln())

        # Rückfallschirm: alles, was dieser Lauf gestartet hat und noch lebt.
        # Nötig, weil oben an mehreren Stellen aufgegeben wird, sobald eine
        # Frist reisst — ein hängendes `quit`, ein Thread, der seine fünf
        # Sekunden überzieht. Ohne diesen Kehraus bleibt genau dann ein
        # headless Chrome stehen, und über Tage summiert sich das zu Dutzenden.
        try:
            geerbt = prozesse.aufraeumen(f"{prozesse.MARKER}{os.sep}{os.getpid()}-")
            if geerbt:
                self.log(f"{geerbt} hängende Renderbrowser beendet", "warning")
        except Exception:
            pass

        try:
            self.session.close()
        except Exception:
            pass
