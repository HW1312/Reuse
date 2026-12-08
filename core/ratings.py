"""Echte Bewertungen aus den Quellseiten lesen.

Grundregel: es wird nichts erfunden. Findet sich keine Bewertung, ist das
Ergebnis `None` — die Oberfläche zeigt dann „keine Bewertung" statt einer Zahl.

Reihenfolge der Versuche pro Lead:
  1. Anbieter-spezifisches Markup in der Trefferkarte  (kostenlos, schon geladen)
  2. schema.org `aggregateRating` als JSON-LD oder Microdata auf der
     Detailseite des Verzeichnisses
  3. dasselbe auf der Firmen-Webseite
"""

import json
import re

from bs4 import BeautifulSoup

from . import suppe

# „4,9 (1424)" bzw. „5 (5)" wie in den local.ch-Karten
_LOCAL_CARD_RE = re.compile(r"(?<![\d.,])([0-5](?:[.,]\d)?)\s*\((\d{1,7})\)")

# „Durchschnittliche Bewertung: 4.8 von 5 Sternen, 1231 Bewertungen"
_SEARCH_CH_RE = re.compile(
    r"([0-5](?:[.,]\d+)?)\s*von\s*5\s*Sternen(?:\s*,\s*([\d'’.\s]+)\s*Bewertung)?",
    re.IGNORECASE)

# „4.9/5"
_STARS_TITLE_RE = re.compile(r"([0-5](?:[.,]\d+)?)\s*/\s*5")

# Bewusst eng: „35 Bewertungen" bzw. „1'424 Bewertungen". Ohne die Begrenzung
# schluckt der Ausdruck sonst benachbarte IDs wie 4700000314.
_COUNT_NEARBY_RE = re.compile(
    r"(?<![\d.,'’])(\d{1,3}(?:[.'’ ]\d{3})*|\d{1,6})\s*Bewertung", re.IGNORECASE)


class Rating:
    """Eine belegte Bewertung. `value` ist immer auf 5 Sterne normiert."""

    __slots__ = ("value", "count", "source")

    def __init__(self, value, count=None, source=""):
        self.value = value
        self.count = count
        self.source = source

    def as_dict(self):
        return {"rating": self.value, "rating_count": self.count, "rating_source": self.source}

    def __repr__(self):
        return f"Rating({self.value!r}, {self.count!r}, {self.source!r})"


EMPTY = {"rating": None, "rating_count": None, "rating_source": ""}


def _to_float(text):
    if text is None:
        return None
    try:
        value = float(str(text).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None
    if 0 < value <= 5:
        return round(value, 2)
    # Manche Seiten geben 0–100 oder 0–10 an
    if 5 < value <= 10:
        return round(value / 2, 2)
    if 10 < value <= 100:
        return round(value / 20, 2)
    return None


def _to_int(text):
    if text is None:
        return None
    digits = re.sub(r"[^\d]", "", str(text))
    if not digits:
        return None
    try:
        n = int(digits)
    except ValueError:
        return None
    return n if n > 0 else None


# ----------------------------------------------------------------------
# schema.org — JSON-LD und Microdata
# ----------------------------------------------------------------------

def _iter_json_objects(node):
    """Läuft rekursiv durch verschachtelte JSON-LD-Strukturen."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_json_objects(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_json_objects(item)


def from_json_ld(soup, source=""):
    """Sucht `aggregateRating` in allen ld+json-Blöcken."""
    for script in soup.find_all("script", type=lambda v: v and "ld+json" in v):
        raw = script.string or script.get_text() or ""
        raw = raw.strip()
        if not raw or "ating" not in raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        for obj in _iter_json_objects(data):
            agg = obj.get("aggregateRating")
            if not isinstance(agg, dict):
                continue
            value = _to_float(agg.get("ratingValue"))
            if value is None:
                continue
            count = _to_int(agg.get("ratingCount")) or _to_int(agg.get("reviewCount"))
            return Rating(value, count, source or "schema.org")
    return None


def from_microdata(soup, source=""):
    """Fallback für Seiten mit itemprop-Auszeichnung statt JSON-LD."""
    value_el = soup.find(attrs={"itemprop": "ratingValue"})
    if not value_el:
        return None
    raw = value_el.get("content") or value_el.get_text(strip=True)
    value = _to_float(raw)
    if value is None:
        return None
    count = None
    for prop in ("ratingCount", "reviewCount"):
        el = soup.find(attrs={"itemprop": prop})
        if el:
            count = _to_int(el.get("content") or el.get_text(strip=True))
            if count:
                break
    return Rating(value, count, source or "schema.org")


def from_page(html_or_soup, source=""):
    """Bewertung aus einer beliebigen Seite (Detailseite, Firmen-Website)."""
    soup = html_or_soup if isinstance(html_or_soup, BeautifulSoup) \
        else suppe.kochen(html_or_soup)
    return from_json_ld(soup, source) or from_microdata(soup, source)


# ----------------------------------------------------------------------
# Anbieter-spezifisch, direkt aus der Trefferkarte
# ----------------------------------------------------------------------

def from_local_ch_card(card):
    """local.ch rendert die Bewertung als „5 (5)" in die Karte."""
    text = card.get_text(" ", strip=True)
    for el in card.find_all(attrs={"aria-label": True}):
        label = el["aria-label"]
        if "ewertung" in label:
            m = _LOCAL_CARD_RE.search(label) or _SEARCH_CH_RE.search(label)
            if m:
                value = _to_float(m.group(1))
                if value:
                    return Rating(value, _to_int(m.group(2)), "local.ch")

    m = _LOCAL_CARD_RE.search(text)
    if not m:
        return None
    value = _to_float(m.group(1))
    count = _to_int(m.group(2))
    if value is None or count is None:
        return None
    return Rating(value, count, "local.ch")


def from_search_ch_container(container):
    """search.ch legt alles in das title-Attribut von span.tel-rating."""
    span = container.select_one("span.tel-rating") if container else None
    if span is None:
        return None
    title = span.get("title") or span.get_text(" ", strip=True)
    m = _SEARCH_CH_RE.search(title or "")
    if not m:
        return None
    value = _to_float(m.group(1))
    if value is None:
        return None
    return Rating(value, _to_int(m.group(2)), "search.ch")


def from_gelbeseiten_article(article):
    """gelbeseiten.de rendert Wert und Anzahl in einem eigenen Block:

        <div data-bewertungen="bewertungen">
          <span class="mod-BewertungKompakt__number">4,9</span>
          <div class="mod-Stars" data-float="4,9" title="4.9/5">…</div>
          <span class="mod-BewertungKompakt__text">35 Bewertungen</span>
        </div>
    """
    box = article.select_one("[data-bewertungen]") or article

    value = None
    num = box.select_one(".mod-BewertungKompakt__number")
    if num:
        value = _to_float(num.get_text(strip=True))
    if value is None:
        stars = box.select_one(".mod-Stars")
        if stars:
            value = _to_float(stars.get("data-float"))
            if value is None and stars.get("title"):
                m = _STARS_TITLE_RE.search(stars["title"])
                if m:
                    value = _to_float(m.group(1))
    if value is None:
        return None

    # Anzahl nur aus dem Bewertungsblock lesen — im übrigen Artikel stehen IDs.
    count = None
    text_el = box.select_one(".mod-BewertungKompakt__text")
    if text_el:
        m = _COUNT_NEARBY_RE.search(text_el.get_text(" ", strip=True))
        if m:
            count = _to_int(m.group(1))
    return Rating(value, count, "gelbeseiten.de")


def from_generic_card(card, source=""):
    """Bewertung aus einer beliebigen Verzeichniskarte.

    Ein Topf für alle Portale, die kein eigenes Markup verdienen: herold.at,
    11880.com, dasoertliche.de und was noch dazukommt. Sie schreiben ihre
    Bewertung entweder als „4,8 (37)", als „4.8/5" in einem title/aria-label,
    oder als schema.org-Auszeichnung in die Karte — alle drei Formen sind hier
    abgedeckt, und keine davon wird geraten.
    """
    if card is None:
        return None

    for el in card.find_all(attrs={"aria-label": True}):
        label = el["aria-label"]
        if "ewertung" not in label and "ating" not in label and "tern" not in label:
            continue
        m = _LOCAL_CARD_RE.search(label) or _SEARCH_CH_RE.search(label) \
            or _STARS_TITLE_RE.search(label)
        value = _to_float(m.group(1)) if m else None
        if value is not None:
            zahl = m.group(2) if m.lastindex and m.lastindex >= 2 else None
            return Rating(value, _to_int(zahl), source)

    for el in card.find_all(attrs={"title": True}):
        m = _STARS_TITLE_RE.search(el["title"])
        if m:
            value = _to_float(m.group(1))
            if value is not None:
                treffer = _COUNT_NEARBY_RE.search(card.get_text(" ", strip=True))
                return Rating(value, _to_int(treffer.group(1)) if treffer else None, source)

    text = card.get_text(" ", strip=True)
    m = _LOCAL_CARD_RE.search(text)
    if m:
        value, count = _to_float(m.group(1)), _to_int(m.group(2))
        if value is not None and count is not None:
            return Rating(value, count, source)

    # Zuletzt das Verlässlichste, falls das Portal es in die Karte legt.
    return from_json_ld(card, source) or from_microdata(card, source)


def format_rating(value, count=None):
    """Einheitliche Anzeige: „4,9 (1424)" oder „—"."""
    if value is None:
        return "—"
    text = f"{value:.1f}".replace(".", ",")
    if count:
        return f"{text} ({count})"
    return text
