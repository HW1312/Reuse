"""Eine Trefferkarte lesen — für alle Verzeichnisse dieselbe Strategie.

Jedes Portal benennt seine CSS-Klassen anders und baut sie alle paar Monate
um. Deshalb wird hier bewusst *generisch* gelesen: Überschrift als Name, dann
der ganze Kartentext durch die vorhandenen Erkenner für Telefon und Adresse,
und die Links einmal durchgehen. Das überlebt einen Umbau, ein Satz exakter
Selektoren nicht.
"""

import re

from . import basis
from .. import ratings

_TEL_RE = re.compile(r"tel:", re.I)
_MAIL_RE = re.compile(r"mailto:", re.I)
_MAIL_TEXT_RE = re.compile(r"([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})")

# Überschriften, hinter denen keine Firma steht, sondern die Seitenmechanik.
_KEIN_NAME = ('ergebnisse', 'suche', 'filter', 'sortieren', 'kategorie',
              'anzeige', 'werbung', 'seite ', 'verwandte', 'bundesland',
              'des monats', 'beliebte', 'weitere', 'in der nähe')


# Linktexte, die überall gleich heissen und nie der Firmenname sind.
_KEIN_LINKTEXT = ('mehr details', 'details', 'anzeigen', 'route', 'anrufen',
                  'mehr', 'weiter', 'öffnen', 'oeffnen', 'merken', 'teilen',
                  'bewerten', 'website', 'webseite', 'e-mail', 'email', 'karte')

# Bewertungen kleben oft direkt am Namen: „Muster GmbH 5.0 (5)".
_ANHANG_RE = re.compile(r"\s*\d(?:[.,]\d)?\s*\(\d+\)\s*$")


def _sauber(text):
    """Prüft einen Namenskandidaten und gibt ihn aufgeräumt zurück."""
    name = re.sub(r"\s+", " ", (text or "")).strip()
    name = _ANHANG_RE.sub("", name).strip(" ·|–—-")
    if len(name) < 3 or len(name) > 120:
        return ""
    # „Verwandte Branchen:", „Bundesland:" — ein Doppelpunkt am Ende macht aus
    # der Überschrift eine Rubrik. Firmen heissen nicht so.
    if name.endswith(":"):
        return ""
    klein = name.lower()
    if klein in _KEIN_LINKTEXT or any(x in klein for x in _KEIN_NAME):
        return ""
    return name


def name_lesen(card, provider=None):
    """Der Firmenname einer Karte — über mehrere Quellen absteigend.

    Eine Überschrift allein reicht nicht: herold.at rendert den Namen als
    Linktext ohne jedes h-Element, und wer nur nach `h2` sucht, findet dort
    genau nichts. Deshalb vier Quellen in absteigender Verlässlichkeit.
    """
    h = card.find(['h1', 'h2', 'h3', 'h4'])
    if h is not None:
        name = _sauber(h.get_text(" ", strip=True))
        if name:
            return name

    for el in card.select("[itemprop=name]"):
        name = _sauber(el.get("content") or el.get_text(" ", strip=True))
        if name:
            return name

    # Der Link auf die eigene Detailseite trägt den Namen — mal als Text, mal
    # nur im aria-label des Bildlinks daneben.
    if provider is not None:
        kandidaten = []
        for a in card.find_all('a', href=True):
            if not provider.ist_detail(a['href']):
                continue
            kandidaten.append(_sauber(a.get_text(" ", strip=True)))
            beschriftung = a.get("aria-label") or ""
            # „Muster GmbH anzeigen" — das Verb gehört nicht zum Namen.
            kandidaten.append(_sauber(re.sub(r"\s+anzeigen\s*$", "", beschriftung,
                                             flags=re.I)))
        gueltig = [x for x in kandidaten if x]
        if gueltig:
            return max(gueltig, key=len)

    for el in card.select("[class*=title], [class*=name], [class*=Title], [class*=Name]"):
        name = _sauber(el.get_text(" ", strip=True))
        if name:
            return name
    return ""


def lesen(card, provider=None, quelle="", basis_url=None):
    """Eine Karte in einen Rohtreffer übersetzen — oder None.

    `provider.detail_muster` trennt die eigene Detailseite des Portals von der
    Webseite der Firma. Ohne diese Trennung würde `_ist_firmenwebseite` den
    Portal-Link ablehnen (die Domain steht in DIRECTORY_DOMAINS) und wir
    verlören den Nachschlag.
    """
    name = name_lesen(card, provider)
    if not name:
        return None

    text = card.get_text(separator=' ')

    tel_a = card.find('a', href=_TEL_RE)
    telefon = tel_a['href'].split(':', 1)[1].strip() if tel_a else ""
    telefon = basis.pruefe_nummer(telefon) or basis.extract_phone(text)

    mail_a = card.find('a', href=_MAIL_RE)
    email = mail_a['href'].split(':', 1)[1].split('?')[0].strip() if mail_a else ""
    if not email:
        treffer = _MAIL_TEXT_RE.search(text)
        email = treffer.group(1) if treffer else ""
    if email and any(x in email.lower() for x in basis.BAD_EMAIL_HOSTS):
        email = ""

    # Ein einziger Durchgang über die Links: Firmenwebseite und Detailseite
    # entstehen aus derselben Liste.
    webseite, detail = "-", None
    for a in card.find_all('a', href=True):
        href = a['href']
        if basis.ist_firmenwebseite(href):
            if webseite == "-":
                webseite = href
        elif detail is None and provider is not None and provider.ist_detail(href):
            detail = _absolut(href, basis_url)

    bewertung = provider.bewertung(card) if provider is not None \
        else ratings.from_generic_card(card, quelle)

    return basis.Rohtreffer(
        name=name,
        telefon=telefon or "-",
        email=email or "-",
        webseite=webseite,
        adresse=basis.extract_street_address(text),
        bewertung=bewertung,
        quelle=quelle,
        detail=detail,
    )


def _absolut(href, basis_url):
    if not basis_url or href.startswith("http"):
        return href
    from urllib.parse import urljoin
    return urljoin(basis_url, href)
