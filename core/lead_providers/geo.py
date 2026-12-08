"""Ortsnamen zu Koordinaten — über Nominatim, mit dauerhaftem Zwischenspeicher.

Die Nutzungsbedingungen von Nominatim sind ausdrücklich: höchstens eine
Anfrage pro Sekunde, ein eigener User-Agent, und **Ergebnisse müssen
zwischengespeichert werden**. Der Takt steht in `lead_scraper.TAKT`, der
Speicher ist diese Datei. Damit kostet dieselbe Suche beim zweiten Mal null
Anfragen — die Regel ist erfüllt und nicht nur gestreift.

Stadtgrenzen ändern sich nicht wöchentlich, deshalb hält ein Eintrag 90 Tage.
"""

import json
import threading
import time
from urllib.parse import quote_plus

from ..paths import data_dir

DATEI = "geo_cache.json"
# Fassung 2: die Umgrenzung wird jetzt in Overpass-Reihenfolge abgelegt.
VERSION = 2
ALTER_MAX = 90 * 24 * 3600
EINTRAEGE_MAX = 500

_lock = threading.Lock()
_speicher = None        # Schlüssel → {"bbox": [...], "zeit": ...}


def _pfad():
    return data_dir() / DATEI


def _laden():
    global _speicher
    if _speicher is not None:
        return _speicher
    _speicher = {}
    try:
        daten = json.loads(_pfad().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _speicher
    # Ein Zwischenspeicher darf nie der Grund sein, warum etwas nicht geht:
    # passt die Version nicht, wird er stillschweigend verworfen.
    if not isinstance(daten, dict) or daten.get("version") != VERSION:
        return _speicher
    jetzt = time.time()
    for schluessel, eintrag in (daten.get("orte") or {}).items():
        if isinstance(eintrag, dict) and jetzt - (eintrag.get("zeit") or 0) < ALTER_MAX:
            _speicher[schluessel] = eintrag
    return _speicher


def _schreiben():
    """Atomar über eine .part-Datei — ein Absturz beim Schreiben darf keine
    halbe JSON hinterlassen, die beim nächsten Start alles verwirft."""
    try:
        eintraege = sorted(_speicher.items(), key=lambda x: -(x[1].get("zeit") or 0))
        daten = {"version": VERSION, "orte": dict(eintraege[:EINTRAEGE_MAX])}
        pfad = _pfad()
        teil = pfad.with_suffix(pfad.suffix + ".part")
        teil.write_text(json.dumps(daten, ensure_ascii=False), encoding="utf-8")
        teil.replace(pfad)
    except OSError:
        pass


def ort_aufloesen(auftrag, ort, land=""):
    """Umgrenzung eines Ortes als **(süd, west, nord, ost)** — oder None.

    Bewusst die Bounding-Box und nicht die OSM-Fläche: die Fläche verlangt eine
    zweite Auflösung und hat einen Sonderfall für Orte, die als Punkt statt als
    Beziehung erfasst sind. Für eine Umkreissuche reicht das Rechteck.

    Achtung auf die Reihenfolge: Nominatim liefert `[süd, nord, west, ost]`,
    Overpass erwartet `(süd, west, nord, ost)`. Unverändert durchgereicht
    ergibt das eine Umgrenzung, deren Norden südlich ihres Südens liegt — und
    Overpass antwortet mit „400 Bad Request". Umgestellt wird deshalb genau
    hier, damit kein Aufrufer es ein zweites Mal falsch machen kann.
    """
    schluessel = f"{(ort or '').strip().lower()}|{(land or '').lower()}"
    if not schluessel.strip("|"):
        return None

    with _lock:
        eintrag = _laden().get(schluessel)
    if eintrag:
        return tuple(eintrag["bbox"])

    url = ("https://nominatim.openstreetmap.org/search"
           f"?q={quote_plus(ort)}&format=jsonv2&limit=1&addressdetails=0")
    if land and land != "GLOBAL":
        url += f"&countrycodes={land.lower()}"

    try:
        # Eigener User-Agent ist bei Nominatim Pflicht, nicht Höflichkeit.
        from .osm import KOPFZEILEN
        res = auftrag.scraper.get(url, timeout=15, headers=KOPFZEILEN)
        if res.status_code != 200:
            auftrag.log(f"Location lookup “{ort}”: HTTP {res.status_code}", "warning")
            return None
        treffer = res.json()
    except Exception as e:
        auftrag.log(f"Location lookup “{ort}”: {e}", "warning")
        return None

    if not treffer or "boundingbox" not in treffer[0]:
        auftrag.log(f"Location lookup: “{ort}” not found.", "warning")
        return None
    try:
        sued, nord, west, ost = (float(x) for x in treffer[0]["boundingbox"])
    except (TypeError, ValueError):
        return None
    bbox = (sued, west, nord, ost)

    with _lock:
        _laden()[schluessel] = {"bbox": list(bbox), "zeit": time.time()}
        _schreiben()
    return bbox
