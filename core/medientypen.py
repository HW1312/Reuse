"""Erkennung von Medienart und Dateiendung.

Die Endung in einer Adresse ist ein Hinweis, kein Beweis. Moderne Bilddienste
liefern unter `/i/a8f3c2?w=1200` aus — dort steht überhaupt keine Endung — und
dieselbe Adresse gibt je nach `Accept`-Kopf ein WebP oder ein JPEG zurück.
Verlässlich ist erst, was der Server im `Content-Type` nennt, und wo auch der
schweigt (`application/octet-stream` ist die häufigste Ausrede), entscheiden
die ersten Bytes der Datei.

Die Rangfolge ist deshalb umgekehrt zur Bequemlichkeit: **Bytes schlagen
Kopfzeile schlägt Adresse.** Wo nichts davon greift, wird nichts geraten —
`bestimme` gibt dann eine leere Endung zurück. Eine falsch benannte Datei ist
schlimmer als eine ohne Endung: Windows öffnet sie mit dem falschen Programm
und meldet einen Defekt, der keiner ist.
"""

import os
from urllib.parse import urlparse

from .imagemeta import is_animated

# -- Endungen -> Art ------------------------------------------------------
#
# Bewusst nach Web-Wirklichkeit gewichtet: was nie in einem `<img>`- oder
# `<video>`-Tag steht, muss hier auch nicht stehen. Die Kamera-Rohformate und
# die Photoshop-Ablagen sind trotzdem aufgeführt — sie tauchen in
# Download-Bereichen von Fotografenseiten auf, und dort sollen sie als Bild
# und nicht als Unbekanntes gelten.

_BILD = (
    # Raster, Web
    ".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".webp", ".avif", ".jxl",
    ".bmp", ".dib", ".tif", ".tiff", ".ico", ".cur", ".heic", ".heif",
    ".jp2", ".j2k", ".jpf", ".jpx",
    # Raster, seltener
    ".tga", ".pbm", ".pgm", ".ppm", ".pnm", ".exr", ".hdr", ".dds",
    ".ktx", ".ktx2", ".basis",
    # Ebenen- und Vektorformate
    ".psd", ".psb", ".xcf", ".svg", ".svgz",
    # Kamera-Rohdaten
    ".raw", ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".orf",
    ".rw2", ".raf", ".pef", ".dng", ".3fr", ".iiq", ".x3f",
)

# Animiertes gilt in dieser Anwendung durchgehend als „GIF" — die Oberfläche
# kennt genau drei Kategorien, und ein APNG gehört sachlich zu den bewegten
# Bildern, nicht zu den stehenden.
_GIF = (".gif", ".apng", ".mng", ".tgs")

_VIDEO = (
    ".mp4", ".m4v", ".webm", ".ogv", ".mov", ".mkv", ".avi", ".flv", ".f4v",
    ".wmv", ".asf", ".mpg", ".mpeg", ".mpe", ".m2v", ".m2ts", ".mts", ".ts",
    ".vob", ".3gp", ".3g2", ".rm", ".rmvb", ".divx", ".mxf", ".dv", ".amv",
    ".gxf", ".roq", ".nsv",
)

# Kein Medium, sondern ein Verzeichnis von Bruchstücken. Wer eine `.m3u8` wie
# ein Video herunterlädt, bekommt eine Textdatei von zwei Kilobyte und die
# Meldung „erfolgreich". Diese Endungen bekommen deshalb eine eigene Art.
_MANIFEST = (".m3u8", ".mpd")

# `.ogg` fehlt mit Absicht in beiden Listen: der Container trägt genauso oft
# Ton wie Bild. Was wirklich drinsteckt, sagen erst Kopfzeile oder Bytes.
_MEHRDEUTIG = {".ogg", ".ogx"}

ART_VON_EXT = {}
for _ext in _BILD:
    ART_VON_EXT[_ext] = "image"
for _ext in _GIF:
    ART_VON_EXT[_ext] = "gif"
for _ext in _VIDEO:
    ART_VON_EXT[_ext] = "video"
for _ext in _MANIFEST:
    ART_VON_EXT[_ext] = "manifest"

# Rückwärtsverträglich für alles, was die Mengen bisher direkt abgefragt hat.
IMAGE_EXTS = frozenset(_BILD)
GIF_EXTS = frozenset(_GIF)
VIDEO_EXTS = frozenset(_VIDEO)
MANIFEST_EXTS = frozenset(_MANIFEST)
SVG_EXTS = frozenset({".svg", ".svgz"})


# -- Content-Type -> Endung ----------------------------------------------

MIME_ZU_EXT = {
    # Bild
    "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/pjpeg": ".jpg",
    "image/png": ".png", "image/apng": ".apng", "image/gif": ".gif",
    "image/webp": ".webp", "image/avif": ".avif", "image/avif-sequence": ".avif",
    "image/jxl": ".jxl", "image/jpegxl": ".jxl",
    "image/heic": ".heic", "image/heif": ".heif",
    "image/heic-sequence": ".heic", "image/heif-sequence": ".heif",
    "image/svg+xml": ".svg", "image/bmp": ".bmp", "image/x-ms-bmp": ".bmp",
    "image/tiff": ".tif", "image/x-tiff": ".tif",
    "image/x-icon": ".ico", "image/vnd.microsoft.icon": ".ico",
    "image/jp2": ".jp2", "image/jpx": ".jpx", "image/jpm": ".jp2",
    "image/x-targa": ".tga", "image/x-tga": ".tga",
    "image/vnd.adobe.photoshop": ".psd", "image/x-photoshop": ".psd",
    "image/x-xcf": ".xcf", "image/x-exr": ".exr", "image/vnd.radiance": ".hdr",
    "image/x-portable-pixmap": ".ppm", "image/x-portable-anymap": ".pnm",
    "image/x-adobe-dng": ".dng", "image/x-canon-cr2": ".cr2",
    "image/x-canon-cr3": ".cr3", "image/x-nikon-nef": ".nef",
    "image/x-sony-arw": ".arw", "image/x-olympus-orf": ".orf",
    "image/x-panasonic-rw2": ".rw2", "image/x-fuji-raf": ".raf",
    "image/ktx": ".ktx", "image/ktx2": ".ktx2", "image/vnd-ms.dds": ".dds",
    # Video
    "video/mp4": ".mp4", "video/x-m4v": ".m4v", "video/webm": ".webm",
    "video/ogg": ".ogv", "video/quicktime": ".mov",
    "video/x-matroska": ".mkv", "video/x-msvideo": ".avi", "video/avi": ".avi",
    "video/x-flv": ".flv", "video/x-f4v": ".f4v",
    "video/x-ms-wmv": ".wmv", "video/x-ms-asf": ".asf",
    "video/mpeg": ".mpg", "video/mp2t": ".ts", "video/mp2p": ".vob",
    "video/3gpp": ".3gp", "video/3gpp2": ".3g2",
    "video/vnd.dlna.mpeg-tts": ".m2ts", "video/x-dv": ".dv",
    "video/divx": ".divx", "application/mxf": ".mxf",
    # Streaming-Verzeichnisse
    "application/vnd.apple.mpegurl": ".m3u8",
    "application/x-mpegurl": ".m3u8", "audio/mpegurl": ".m3u8",
    "audio/x-mpegurl": ".m3u8", "application/dash+xml": ".mpd",
}


def mime_normalisieren(content_type):
    """`image/jpeg; charset=binary` -> `image/jpeg`. Leerer String, wenn nichts."""
    if not content_type:
        return ""
    return content_type.split(";")[0].strip().lower()


# -- Signaturen ----------------------------------------------------------
#
# Die ersten Bytes einer Datei. Mehr als 64 werden nie gebraucht — auch die
# ISO-Container tragen ihre Kennung in den ersten zwölf.

KOPF_BYTES = 64

# Für die Frage „bewegt es sich?" reichen 64 Bytes nicht: ein WebP verrät es
# zwar in den ersten 21, ein APNG aber erst mit seinem `acTL`-Block, und der
# steht hinter den Farbtabellen. Wer die Bytes ohnehin in der Hand hat, gibt
# deshalb besser so viele mit.
ANIM_BYTES = 4096


def _iso_bmff(kopf):
    """MP4 und Verwandte: ab Byte 4 steht `ftyp`, danach die Marke.

    Alle diese Formate teilen sich denselben Container; erst die Marke sagt,
    ob ein Bild (AVIF, HEIC) oder ein Film darin steckt. Ohne diese
    Unterscheidung landete jedes iPhone-Foto im Video-Ordner.
    """
    if len(kopf) < 12 or kopf[4:8] != b"ftyp":
        return None
    marke = kopf[8:12].decode("ascii", "ignore").strip().lower()
    if marke in ("avif", "avis"):
        return ".avif"
    if marke in ("heic", "heix", "hevc", "hevx", "heim", "heis"):
        return ".heic"
    if marke in ("mif1", "msf1", "heif"):
        return ".heif"
    if marke in ("qt", "qt  "):
        return ".mov"
    if marke.startswith("3g"):
        return ".3gp"
    if marke in ("m4v", "m4vp"):
        return ".m4v"
    if marke in ("m4a", "m4b", "m4p"):
        return None                       # Ton, kein Medium für diese Liste
    if marke in ("crx", "cr3"):
        return ".cr3"
    return ".mp4"


def _matroska(kopf):
    """EBML-Kopf. `webm` und `mkv` sind derselbe Container, der DocType trennt."""
    if not kopf.startswith(b"\x1a\x45\xdf\xa3"):
        return None
    return ".webm" if b"webm" in kopf[:40] else ".mkv"


def _riff(kopf):
    """RIFF trägt seine Art an Position 8 — WebP und AVI teilen sich den Rahmen."""
    if len(kopf) < 12 or not kopf.startswith(b"RIFF"):
        return None
    art = kopf[8:12]
    if art == b"WEBP":
        return ".webp"
    if art == b"AVI ":
        return ".avi"
    return None


def _ogg(kopf):
    """Ogg trägt Ton oder Bild. Der Codec-Name steht im ersten Paket."""
    if not kopf.startswith(b"OggS"):
        return None
    if b"theora" in kopf or b"\x80theora" in kopf:
        return ".ogv"
    if b"\x40\x00webm" in kopf or b"VP80" in kopf:
        return ".ogv"
    return ".ogg"      # sehr wahrscheinlich Vorbis/Opus, also Ton


_SIGNATUREN = (
    (b"\xff\xd8\xff", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
    (b"BM", ".bmp"),
    (b"II*\x00", ".tif"),
    (b"MM\x00*", ".tif"),
    (b"\x00\x00\x01\x00", ".ico"),
    (b"\x00\x00\x02\x00", ".cur"),
    (b"8BPS", ".psd"),
    (b"gimp xcf", ".xcf"),
    (b"\x76\x2f\x31\x01", ".exr"),
    (b"#?RADIANCE", ".hdr"),
    (b"DDS ", ".dds"),
    (b"\xabKTX", ".ktx"),
    (b"\x00\x00\x00\x0cjP  ", ".jp2"),
    (b"\xff\x4f\xff\x51", ".j2k"),
    (b"\xff\x0a", ".jxl"),
    (b"\x00\x00\x00\x0cJXL \r\n\x87\n", ".jxl"),
    (b"FLV\x01", ".flv"),
    (b"\x30\x26\xb2\x75", ".wmv"),
    (b"\x00\x00\x01\xba", ".mpg"),
    (b"\x00\x00\x01\xb3", ".mpg"),
    (b".RMF", ".rm"),
    (b"#EXTM3U", ".m3u8"),
)


def sniff_ext(kopf):
    """Endung aus den ersten Bytes. None, wenn nichts sicher zu erkennen ist.

    `kopf` sind die ersten Bytes der Datei — `KOPF_BYTES` genügen. Es wird
    lieber None zurückgegeben als eine unsichere Vermutung: der Aufrufer hat
    mit der Kopfzeile noch eine zweite Quelle.
    """
    if not kopf:
        return None
    for treffer in (_iso_bmff(kopf), _matroska(kopf), _riff(kopf), _ogg(kopf)):
        if treffer:
            return treffer
    for magie, ext in _SIGNATUREN:
        if kopf.startswith(magie):
            return ext
    # SVG und DASH sind Text; sie beginnen je nach Erzeuger mit einer
    # XML-Deklaration, einem Kommentar oder gleich mit dem Wurzelelement.
    anfang = kopf[:KOPF_BYTES].lstrip()[:64].lower()
    if anfang.startswith(b"<?xml") or anfang.startswith(b"<!--") or anfang.startswith(b"<"):
        if b"<svg" in kopf.lower():
            return ".svg"
        if b"<mpd" in kopf.lower():
            return ".mpd"
    return None


def ist_html(kopf, content_type=""):
    """Fehlerseite statt Datei?

    Server antworten auf abgelaufene Bild-Adressen gern mit HTTP 200 und einer
    Anmeldeseite. Ohne diese Prüfung landet die als `.jpg` im Bilderordner.
    """
    if mime_normalisieren(content_type) in ("text/html", "application/xhtml+xml"):
        return True
    if not kopf:
        return False
    anfang = kopf.lstrip()[:64].lower()
    return anfang.startswith(b"<!doctype html") or anfang.startswith(b"<html")


# -- Zusammenführung -----------------------------------------------------

def ext_aus_url(url):
    """Endung aus dem Pfad. Der Query-String zählt nicht mit."""
    if not url:
        return ""
    # Ein Schrägstrich am Ende gehört nicht zum Namen: KVS liefert jede Datei
    # unter `…/6320_480p.mp4/` aus, und ohne ihn abzuschneiden hätte sie gar
    # keine Endung.
    pfad = urlparse(url).path.rstrip("/")
    ext = os.path.splitext(pfad)[1].lower()
    # Eine „Endung" von zwölf Zeichen ist keine, sondern ein Teil des Namens.
    return ext if 1 < len(ext) <= 8 and ext[1:].isalnum() else ""


def art_von_ext(ext, standard=None):
    """Welche der drei Kategorien gehört zu dieser Endung? `standard` sonst."""
    if not ext:
        return standard
    return ART_VON_EXT.get(ext.lower(), standard)


def bestimme(url, content_type=None, kopf=None, standard_art=None):
    """Endung und Art einer Ressource.

    Gibt `(ext, art, quelle)` zurück. `ext` ist leer, wenn sich nichts belegen
    lässt — dann wird der Aufrufer nichts erfinden. `art` ist eine der
    Kategorien `image`, `gif`, `video`, `manifest` oder `html`, sonst
    `standard_art`. `quelle` benennt, worauf die Entscheidung beruht, damit das
    Protokoll nachvollziehbar bleibt.

    Reihenfolge: Bytes, dann Kopfzeile, dann Adresse. Die Adresse steht zuletzt,
    weil sie am leichtesten lügt — ein CDN, das `/bild.jpg` als WebP ausliefert,
    ist Alltag, nicht Ausnahme.

    Zum Schluss steht die Frage, ob sich etwas bewegt: was animiert ist, gehört
    zu den GIFs, nicht zu den Bildern. Ein animiertes WebP ist sachlich ein
    bewegtes Bild — dass sein Container derselbe ist wie beim stehenden, ändert
    daran nichts. Die Endung bleibt dabei die richtige (`.webp` bleibt `.webp`);
    nur die Einordnung wechselt, und mit ihr der Zielordner.
    """
    ext, art, quelle = _bestimme_roh(url, content_type, kopf, standard_art)
    if art == "image" and is_animated(kopf):
        return ext, "gif", f"{quelle}, animated"
    return ext, art, quelle


def _bestimme_roh(url, content_type, kopf, standard_art):
    if ist_html(kopf, content_type or ""):
        return "", "html", "HTML response"

    aus_bytes = sniff_ext(kopf)
    if aus_bytes:
        return aus_bytes, art_von_ext(aus_bytes, standard_art), "file content"

    mime = mime_normalisieren(content_type)
    aus_mime = MIME_ZU_EXT.get(mime)
    if aus_mime:
        return aus_mime, art_von_ext(aus_mime, standard_art), "Content-Type"

    aus_url = ext_aus_url(url)
    # `/bild.php?id=9` hat zwar eine Endung, aber keine, die eine Datei
    # benennen dürfte. Nur bekannte Medien-Endungen taugen als Ergebnis.
    belegbar = aus_url if aus_url in ART_VON_EXT else ""
    if belegbar and aus_url not in _MEHRDEUTIG:
        return belegbar, ART_VON_EXT[belegbar], "URL"

    # Der Server nennt wenigstens die Gattung — das reicht für die Einordnung,
    # nicht aber für einen Dateinamen.
    if mime.startswith("video/"):
        return belegbar, "video", "Content-Type (major type)"
    if mime.startswith("image/"):
        return belegbar, "image", "Content-Type (major type)"

    return belegbar, art_von_ext(belegbar, standard_art), "undetermined"
