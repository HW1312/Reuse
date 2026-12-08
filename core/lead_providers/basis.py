"""Grundlage aller Lead-Quellen: Rohtreffer, Provider, Registry, Suchauftrag.

Vorbild ist `core/supported_sites.py`: die Liste der Quellen ist eine
Datentabelle, kein Regelwerk. Eine Quelle hinzuzufügen heisst, eine Klasse
anzuhängen — nicht, eine Fallunterscheidung zu erweitern.
"""

import re
from dataclasses import dataclass, field

from .. import lead_text as _t
# Nicht als blosses `suppe`: die Klasse hier hat selbst eine Methode dieses
# Namens. Beides ginge nebeneinander gut, wäre beim Lesen aber eine Falle.
from .. import suppe as _suppe

_UMLAUT_SLUG = str.maketrans({
    "ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e", "ê": "e",
    "à": "a", "â": "a", "á": "a", "ô": "o", "ó": "o", "î": "i", "ï": "i", "ç": "c",
})


def slug(text):
    """„St. Gallen" → „st-gallen", „Zahnärzte" → „zahnaerzte".

    Verzeichnisse mit Pfad-URLs (herold.at, 11880.com) erwarten genau diese
    Form. Trifft sie nicht, antwortet die Seite mit 404 — das kostet einen
    Abruf und sonst nichts.
    """
    text = (text or "").lower().translate(_UMLAUT_SLUG)
    return re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9]+", "-", text)).strip("-")


@dataclass
class Rohtreffer:
    """Was ein Provider liefert — noch kein Lead, nur ein Kandidat.

    Der Sammler entscheidet, ob daraus ein Lead wird. Kein Provider baut je
    selbst ein Lead-Dict, sonst wäre die Dedup-Logik wieder an N Stellen.
    """
    name: str
    telefon: str = "-"
    email: str = "-"
    webseite: str = "-"
    adresse: str = "-"
    bewertung: object = None       # ratings.Rating oder None — nie erfunden
    quelle: str = ""
    detail: str = None             # eigene Detailseite, für Nachschlag
    lat: float = None
    lon: float = None

    def unvollstaendig(self):
        """Lohnt sich für diesen Treffer ein Abruf der Detailseite?"""
        return (self.telefon == "-" or self.email == "-"
                or self.webseite == "-" or self.bewertung is None)

    def ergaenzen(self, werte):
        """Nachgeschlagene Felder übernehmen — nie etwas überschreiben."""
        for feld, wert in (werte or {}).items():
            if getattr(self, feld, None) in (None, "-", ""):
                setattr(self, feld, wert)


@dataclass
class Suchauftrag:
    """Alles, was ein Provider für einen Durchgang braucht."""
    scraper: object
    sammler: object
    query: str                     # wie eingegeben, z. B. „Gastronomie & Restaurant"
    begriff: str                   # gekürzt, z. B. „Gastronomie"
    ort: str
    land: str                      # CH | DE | AT | GLOBAL
    land_name: str
    einstellungen: dict = field(default_factory=dict)
    # Treffer, die eine Quelle über ihren Anteil hinaus geliefert hat. Sie
    # werden am Ende nachgereicht, falls dann noch Platz ist.
    reserve: list = field(default_factory=list)

    # -- was Provider benutzen dürfen -----------------------------------
    def suppe(self, url, timeout=12, **kw):
        """Seite holen und parsen.

        Die einzige Netz-Tür für Provider. Wer später einen Browser
        dazwischenschieben will, tauscht diese Methode — und sonst nichts.
        """
        res = self.scraper.get(url, timeout=timeout, **kw)
        if res.status_code != 200:
            return None
        return _suppe.kochen(res.text)

    def suppe_post(self, url, daten, timeout=12, **kw):
        res = self.scraper.post(url, data=daten, timeout=timeout, **kw)
        if res.status_code != 200:
            return None
        return _suppe.kochen(res.text)

    def log(self, msg, level="info"):
        self.scraper.log(msg, level)

    @property
    def stop(self):
        return self.scraper.stop_requested

    def seiten_grenze(self, standard):
        try:
            return max(1, min(20, int(self.einstellungen.get("lead_seiten", standard))))
        except (TypeError, ValueError):
            return standard


class Provider:
    """Eine Lead-Quelle.

    `suche` ist ein **Generator**, keine Liste: der Provider gräbt dadurch nur
    so tief, wie der Sammler noch Platz hat, und ein `break` des Aufrufers
    beendet ihn sauber mitten im Blättern.
    """

    id = ""                # stabiler Schlüssel für config.json
    name = ""              # Anzeigename
    laender = ()           # ("CH",) — ("*",) heisst: jedes Land
    rang = 50              # klein zuerst: Verzeichnis 10–29, OSM 60, Suchmaschine 90+
    seiten = 4             # Obergrenze Seiten je Suche
    detail_muster = None   # re.Pattern auf href der eigenen Detailseite
    beschreibung = ""      # ein Satz für die Einstellungen
    # False heisst: läuft nur, wenn der Nutzer die Quelle ausdrücklich anhakt.
    # Für Dienste, die uns ohne Proxy ohnehin abweisen — sie kosten sonst bei
    # jeder Suche einen Abruf, um dasselbe Nein zu hören.
    standard = True
    # Höchstanteil am Kontingent. Unter 1.0 nur dort, wo eine Quelle zwar viel
    # liefert, aber wenig Kontaktdaten — sie soll die besseren Quellen dann
    # nicht verdrängen. Was über den Anteil hinausgeht, wird nicht verworfen,
    # sondern zurückgestellt und am Ende nachgereicht, falls Platz bleibt.
    anteil = 1.0

    def anwendbar(self, auftrag):
        return True

    def suche(self, auftrag):
        raise NotImplementedError

    def bewertung(self, card):
        """Bewertung aus einer Trefferkarte.

        Der Standard deckt die drei üblichen Schreibweisen ab. Portale mit
        eigenem Markup (local.ch, gelbeseiten.de) überschreiben das — der
        Rest bekommt es geschenkt, ohne eine eigene Funktion in ratings.py.
        """
        from .. import ratings
        return ratings.from_generic_card(card, self.name)

    # -- Hilfen für Unterklassen ----------------------------------------
    def ist_detail(self, href):
        return bool(self.detail_muster and href and self.detail_muster.search(href))


def laender_text(provider):
    """Die Länder einer Quelle als Text.

    Bewusst eine Funktion und keine Property: `alle()` liefert Klassen, und
    auf einer Klasse gäbe eine Property nur sich selbst zurück statt des
    Werts — ein Fehler, der erst beim Zeichnen der Oberfläche auffiele.
    """
    return "worldwide" if "*" in provider.laender else " · ".join(provider.laender)


# -- Registry ----------------------------------------------------------------

_REGISTER = {}


def registrieren(klasse):
    """Klassendekorator. Eine Quelle hinzufügen heisst: eine Klasse anhängen."""
    if not klasse.id:
        raise ValueError(f"{klasse.__name__} hat keine id")
    _REGISTER[klasse.id] = klasse
    return klasse


def alle():
    """Alle bekannten Provider-Klassen, Verzeichnisse zuerst."""
    return sorted(_REGISTER.values(), key=lambda k: (k.rang, k.id))


def fuer_land(land, erlaubt=None):
    """Provider dieses Landes in Laufreihenfolge.

    `erlaubt` ist die Menge der in den Einstellungen angehakten Ids. Leer oder
    None heisst „die Standardquellen" — so wirkt eine frische config.json wie
    erwartet, und ein neu hinzugekommener Provider ist von selbst dabei.
    Quellen mit `standard = False` bleiben dabei aussen vor; wer sie will,
    hakt sie an, und dann zählt nur noch die Liste.
    """
    erlaubt = set(erlaubt or ())
    return [k() for k in alle()
            if (k.id in erlaubt if erlaubt else k.standard)
            and ("*" in k.laender or land in k.laender)]


# Bequeme Durchreiche, damit die Provider-Module nicht alle einzeln aus
# lead_text importieren müssen.
extract_phone = _t.extract_phone
extract_street_address = _t.extract_street_address
pruefe_nummer = _t._pruefe_nummer
ist_firmenwebseite = _t._ist_firmenwebseite
ist_verzeichnis = _t._ist_verzeichnis
firmenname = _t._firmenname
falte = _t._falte
BAD_EMAIL_HOSTS = _t.BAD_EMAIL_HOSTS
LISTICLE_RE = _t._LISTICLE_RE


# `SperrErkannt` gehört zur Netzschicht und bleibt deshalb im Scraper. Der
# Import geht gut, weil der Scraper `lead_providers` seinerseits erst zur
# Laufzeit holt — die Kette endet hier und läuft nicht im Kreis.
from ..lead_scraper import SperrErkannt    # noqa: E402
