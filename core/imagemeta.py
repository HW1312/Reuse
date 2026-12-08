"""Bildmasse aus den ersten Bytes einer Datei lesen.

Für den Grössen-Filter der Medien-Seite müssen von hunderten Treffern die
Auflösungen bekannt sein. Die Dateien dafür ganz zu laden wäre Verschwendung —
Breite und Höhe stehen bei jedem gängigen Format im Kopf der Datei, meist in
den ersten paar hundert Bytes. Genau die holt der Scanner per `Range`.

Bewusst ohne Pillow: die App bringt keine Bildbibliothek mit, und für das
Auslesen von zwei Zahlen lohnt sich keine.
"""

import struct


def size_from_bytes(data):
    """(breite, höhe) oder None, wenn das Format unbekannt oder zu kurz ist."""
    if not data or len(data) < 16:
        return None
    for leser in (_png, _gif, _webp, _bmp, _jpeg):
        try:
            masse = leser(data)
        except (struct.error, IndexError, ValueError):
            continue
        if masse and masse[0] > 0 and masse[1] > 0:
            return masse
    return None


def video_size_from_bytes(data):
    """(breite, höhe) eines MP4/MOV aus dem Dateikopf — oder None.

    Die Masse stehen im `tkhd`-Block jeder Spur. Das klappt, solange der
    `moov`-Block vorne liegt (bei Web-Videos die Regel, „faststart"); liegt er
    am Dateiende, bleibt die Auflösung hier unbekannt und wird erst beim
    Abspielen nachgetragen.
    """
    moov = _moov(data)
    if moov is None:
        return None

    beste = None
    for trak in _find_boxes(moov, b"trak"):
        tkhd = _find_box(trak, b"tkhd")
        if not tkhd or len(tkhd) < 84:
            continue
        version = tkhd[0]
        pos = 88 if version == 1 else 76        # Beginn von width/height
        if len(tkhd) < pos + 8:
            continue
        breite, hoehe = struct.unpack(">II", tkhd[pos:pos + 8])
        breite, hoehe = breite >> 16, hoehe >> 16   # 16.16-Festkomma
        if breite > 0 and hoehe > 0:
            # Die Tonspur meldet 0×0; von mehreren Bildspuren zählt die grösste.
            if beste is None or breite * hoehe > beste[0] * beste[1]:
                beste = (breite, hoehe)
    return beste


def _moov(data):
    """Der `moov`-Block eines MP4 — oder None.

    Erst die Box-Kette von vorn. Schlägt das fehl, ist das Bruchstück aus der
    Mitte oder vom Dateiende: dann hilft nur, den Blockanfang zu suchen.
    """
    moov = _find_box(data, b"moov")
    if moov is not None:
        return moov
    stelle = data.rfind(b"moov")
    if stelle >= 4:
        for typ, inhalt in _boxes(data[stelle - 4:]):
            if typ == b"moov":
                return inhalt
    return None


def video_duration_from_bytes(data):
    """Laufzeit eines MP4/MOV in Sekunden — oder None.

    Sie steht im `mvhd`-Block als Zählerstand plus Zeitbasis; 25000 Einheiten
    bei einer Basis von 1000 sind also 25 Sekunden. Dieselbe Einschränkung wie
    bei der Auflösung: der `moov`-Block muss im geholten Stück liegen.
    """
    moov = _moov(data)
    if moov is None:
        return None
    mvhd = _find_box(moov, b"mvhd")
    if not mvhd or len(mvhd) < 20:
        return None

    try:
        if mvhd[0] == 1:                       # 64-Bit-Zeitstempel
            if len(mvhd) < 32:
                return None
            zeitbasis, zaehler = struct.unpack(">IQ", mvhd[20:32])
        else:
            zeitbasis, zaehler = struct.unpack(">II", mvhd[12:20])
    except struct.error:
        return None

    # 0xFFFFFFFF heisst „unbekannt" — bei Streams durchaus üblich.
    if not zeitbasis or zaehler <= 0 or zaehler == 0xFFFFFFFF:
        return None
    sekunden = zaehler / zeitbasis
    return sekunden if 0 < sekunden < 30 * 24 * 3600 else None


def _boxes(data):
    """Läuft die Box-Kette eines MP4 ab: (typ, inhalt)."""
    pos, ende = 0, len(data)
    while pos + 8 <= ende:
        groesse = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        kopf = 8
        if groesse == 1:                        # 64-Bit-Länge
            if pos + 16 > ende:
                return
            groesse = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
            kopf = 16
        elif groesse == 0:                      # bis Dateiende
            groesse = ende - pos
        if groesse < kopf:
            return
        yield typ, data[pos + kopf:pos + groesse]
        pos += groesse


def _find_box(data, name):
    for typ, inhalt in _boxes(data):
        if typ == name:
            return inhalt
    return None


def _find_boxes(data, name):
    return [inhalt for typ, inhalt in _boxes(data) if typ == name]


def probe_bytes(data):
    """(breite, höhe, animiert) — oder None.

    Ob sich etwas bewegt, steht im selben Dateikopf, den wir ohnehin schon
    haben: WebP setzt dafür ein Flag, PNG bekommt einen `acTL`-Block, und ein
    animiertes GIF hat mehr als einen Bildblock. Das ist der Unterschied
    zwischen „Bild" und „GIF" — und ein animiertes WebP gehört zu Letzterem,
    auch wenn die Dateiendung etwas anderes behauptet.
    """
    masse = size_from_bytes(data)
    if masse is not None:
        return masse[0], masse[1], is_animated(data)
    masse = video_size_from_bytes(data)         # kein Bild — vielleicht ein Video
    if masse is not None:
        return masse[0], masse[1], False
    return None


def is_animated(data):
    if not data or len(data) < 16:
        return False
    try:
        if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            # VP8X: Kennzeichenbyte direkt hinter der Blockgrösse, Bit 2 = ANIM
            return data[12:16] == b"VP8X" and bool(data[20] & 0x02)
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return b"acTL" in data[:4096]            # APNG
        if data.startswith((b"GIF87a", b"GIF89a")):
            # Mehr als ein Grafiksteuerblock heisst: mehr als ein Einzelbild.
            return data.count(b"\x21\xf9\x04") > 1
    except (IndexError, ValueError):
        pass
    return False


def _png(data):
    # \x89PNG\r\n\x1a\n, dann IHDR mit Breite und Höhe als 32-Bit-Zahlen
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def _gif(data):
    if not data.startswith((b"GIF87a", b"GIF89a")):
        return None
    return struct.unpack("<HH", data[6:10])


def _webp(data):
    if not (data.startswith(b"RIFF") and data[8:12] == b"WEBP"):
        return None
    kennung = data[12:16]
    if kennung == b"VP8X":                       # erweitert (auch animiert)
        breite = int.from_bytes(data[24:27], "little") + 1
        hoehe = int.from_bytes(data[27:30], "little") + 1
        return breite, hoehe
    if kennung == b"VP8 ":                       # verlustbehaftet
        return (struct.unpack("<H", data[26:28])[0] & 0x3FFF,
                struct.unpack("<H", data[28:30])[0] & 0x3FFF)
    if kennung == b"VP8L":                       # verlustfrei
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    return None


def _bmp(data):
    if not data.startswith(b"BM"):
        return None
    breite, hoehe = struct.unpack("<ii", data[18:26])
    return abs(breite), abs(hoehe)               # negative Höhe = von oben nach unten


def _jpeg(data):
    if not data.startswith(b"\xff\xd8"):
        return None
    # Segmentkette durchgehen, bis ein SOF-Marker die Masse nennt.
    pos = 2
    ende = len(data)
    while pos + 9 < ende:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        laenge = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        # SOF0..SOF15, ohne die Huffman-/Arithmetik-Tabellen dazwischen
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            hoehe, breite = struct.unpack(">HH", data[pos + 5:pos + 9])
            return breite, hoehe
        pos += 2 + laenge
    return None
