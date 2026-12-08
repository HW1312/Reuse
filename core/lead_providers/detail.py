"""Die Detailseite eines Verzeichniseintrags nachschlagen.

Trefferlisten sind absichtlich karg: gelbeseiten.de schreibt „E-Mail" und
„Webseite" als Knöpfe in die Karte, die eigentliche Adresse steht erst eine
Ebene tiefer. Ohne diesen Nachschlag liefert Deutschland fünfzehn Firmen mit
Telefonnummer und sonst nichts — und die Anreicherung kann nicht einspringen,
weil ihr die Webseite fehlt, an der sie ansetzen würde.

Der Aufbau einer Detailseite ist überall derselbe: ein tel:-Link, ein
mailto:-Link, ein Link zur Firmenwebseite und schema.org. Deshalb genügt eine
Funktion für alle Portale.
"""

import re

from . import basis
from .. import ratings

_TEL_RE = re.compile(r'tel:', re.I)
_MAIL_RE = re.compile(r'mailto:', re.I)
_MAIL_TEXT_RE = re.compile(r"([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})")


def nachschlagen(auftrag, provider, treffer, grenze=None):
    """Lücken in einer Trefferliste über die Detailseiten füllen.

    Läuft parallel, weil die Abrufe fast nur Wartezeit sind — vierzig
    Detailseiten nacheinander kosten über zehn Sekunden, nebeneinander unter
    einer. Nachgeschlagen wird nur, wo wirklich etwas fehlt.
    """
    offen = [x for x in treffer if x.detail and x.unvollstaendig()]
    if grenze is not None:
        offen = offen[:max(0, grenze)]
    if not offen:
        return

    ergebnisse = auftrag.scraper.parallel(
        lambda x: lesen(auftrag, x.detail, x, provider.name), offen)
    for roh, gefunden in zip(offen, ergebnisse):
        if gefunden:
            roh.ergaenzen(gefunden)


def lesen(auftrag, link, roh, quelle=""):
    """Was auf der Detailseite steht — nur die Felder, die noch fehlen."""
    gefunden = {}
    try:
        soup = auftrag.suppe(link, timeout=8)
        if soup is None:
            return gefunden
        text = soup.get_text(separator=' ')

        # Detailseiten tragen schema.org/aggregateRating — die verlässlichste
        # Quelle, deshalb wird sie auch dann geholt, wenn schon eine Bewertung
        # aus der Karte vorliegt (die ist oft gerundet und ohne Anzahl).
        if roh.bewertung is None:
            bewertung = ratings.from_page(soup, quelle)
            if bewertung is not None:
                gefunden["bewertung"] = bewertung

        if roh.telefon == "-":
            el = soup.find('a', href=_TEL_RE)
            nummer = basis.pruefe_nummer(el['href'].split(':', 1)[1]) if el else None
            nummer = nummer or (basis.extract_phone(text) if not el else None)
            if nummer and nummer != "-":
                gefunden["telefon"] = nummer

        if roh.email == "-":
            el = soup.find('a', href=_MAIL_RE)
            mail = el['href'].split(':', 1)[1].split('?')[0].strip() if el else ""
            if not mail:
                m = _MAIL_TEXT_RE.search(text)
                mail = m.group(1).strip() if m else ""
            if mail and not any(x in mail.lower() for x in basis.BAD_EMAIL_HOSTS):
                gefunden["email"] = mail

        if roh.webseite == "-":
            web = _webseite(soup)
            if web:
                gefunden["webseite"] = web

        if roh.adresse == "-":
            adresse = basis.extract_street_address(text)
            if adresse != "-":
                gefunden["adresse"] = adresse
    except basis.SperrErkannt:
        raise
    except Exception:
        pass
    return gefunden


# Verzeichnisse markieren den echten Firmenlink — ohne diesen Hinweis erwischt
# man den erstbesten externen Link, und das ist mal „Eintrag ändern", mal ein
# Gütesiegel wie swissmadesoftware.org.
_MARKIERUNGEN = (
    {'data-testid': 'contact-link'},            # local.ch
    {'data-role': 'homepage'},
    {'rel': 'nofollow noopener'},
)


def _webseite(soup):
    for attrs in _MARKIERUNGEN:
        el = soup.find('a', attrs=attrs, href=re.compile(r'^https?://', re.I))
        if el is not None and basis.ist_firmenwebseite(el['href']):
            return el['href']
    for el in soup.find_all('a', href=True):
        if basis.ist_firmenwebseite(el['href']):
            return el['href']
    return ""
