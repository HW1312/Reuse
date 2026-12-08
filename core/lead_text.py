"""Textbausteine der Lead-Erkennung — Telefon, Adresse, Firmenname, Domains.

Reine Auswertung: kein Netz, keine Einstellungen, keine Abhängigkeit nach
oben. Vorher lag all das mitten im Scraper, und weil Provider und Anreicherung
es brauchen, hätte jedes dieser Module den Scraper importieren müssen — der
sie seinerseits importiert. Ein Ring, den man nicht auflösen kann, solange die
Bausteine dort liegen, wo sie benutzt werden statt dort, wo sie hingehören.
"""

import re
from urllib.parse import urlparse

JUNK_COMPANY_NAMES = {
    'entdecken', 'beliebte städte', 'support', 'unternehmen', 'lage', 'sprachen',
    'ergebnisse filtern', 'suche', 'filter', 'kategorie', 'region', 'karte', 'sortieren',
    'datenschutz', 'impressum', 'agb', 'kontakt', 'über uns', 'home', 'über local.ch',
    'firmensuche', 'ratgeber', 'rechtliches', 'branchen', 'orte', 'gelbe seiten', 'meine suche',
}

BAD_EMAIL_HOSTS = ('example.com', 'sentry.io', 'domain.com', 'wixpress.com', '.png', '.jpg')
# -- Telefonnummern ----------------------------------------------------------
#
# Der frühere Ausdruck (\+?\d{2,4}[\s/\-]?\d{2,4}…) griff jede Ziffernfolge ab
# und lieferte deshalb Datumsangaben wie „2026-06-09" als Rufnummer. Jetzt gilt:
# eine Nummer beginnt international (+ oder 00) oder national (führende 0) —
# oder sie steht direkt hinter einem Telefon-Stichwort.

_DATE_RE = re.compile(
    r"\b(?:\d{4}[./-]\d{1,2}[./-]\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4})\b")

_PHONE_RE = re.compile(r"""
    (?<![\d/.,:-])
    (
        (?:\+|00)\s?\d{1,3}(?:[\s./()-]{0,2}\d){6,13}   # +41 …, 0041 …
      | 0\d(?:[\s./()-]{0,2}\d){7,12}                   # 044 …, 030 …
    )
    (?![\d/.,:-])
""", re.VERBOSE)

# Fängt Schreibweisen ohne führende 0/+ ab, z. B. „Phone: (212) 555-1234".
_PHONE_KEYWORD_RE = re.compile(r"""
    (?:tel|telefon|telephone|phone|fon|mobil|mobile|handy|natel|rufnummer|call)
    \.?\s*:?\s*
    ((?:\+|00)?[\s(]*\d[\d\s./()-]{7,20}\d)
""", re.IGNORECASE | re.VERBOSE)


def _pruefe_nummer(roh):
    """Plausibilitätsprüfung — gibt die aufgeräumte Nummer zurück oder None."""
    roh = re.sub(r"\s+", " ", (roh or "").strip(" .,;:-/"))
    # Halbe Klammernpaare stammen aus dem Umfeld, nicht aus der Nummer.
    if roh.count("(") > roh.count(")"):
        roh = roh.lstrip("(").strip()
    elif roh.count(")") > roh.count("("):
        roh = roh.rstrip(")").strip()
    if not roh or _DATE_RE.search(roh):
        return None
    ziffern = re.sub(r"\D", "", roh)
    # Kürzer als 9 Ziffern ist keine vollständige Nummer, länger als 15 lässt
    # die Nummernplanung (E.164) nicht zu — das sind dann IDs oder IBANs.
    if not 9 <= len(ziffern) <= 15:
        return None
    if len(set(ziffern)) < 2:
        return None
    return roh


def extract_phone(text):
    """Erste plausible Telefonnummer aus einem Textblock — sonst „-"."""
    if not text:
        return "-"
    for treffer in _PHONE_KEYWORD_RE.finditer(text):
        nummer = _pruefe_nummer(treffer.group(1))
        if nummer:
            return nummer
    for treffer in _PHONE_RE.finditer(text):
        nummer = _pruefe_nummer(treffer.group(1))
        if nummer:
            return nummer
    return "-"


# -- Firmenname aus Suchtreffern --------------------------------------------

_UMLAUT_MAP = str.maketrans({
    "ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e", "ê": "e",
    "à": "a", "â": "a", "á": "a", "ô": "o", "ó": "o", "î": "i", "ï": "i", "ç": "c",
})


def _falte(text):
    """Vergleichsform: klein, ohne Umlaute, ohne Trenn- und Leerzeichen."""
    return re.sub(r"[^a-z0-9]", "", (text or "").lower().translate(_UMLAUT_MAP))


_INITIAL_MAP = str.maketrans("äöüéèàâáôóîïç", "aoueeaaaooiic")


def _initialen(text):
    """Anfangsbuchstaben der Wörter: „Zahnärzte Neustadt Passage" → „znp"."""
    worte = re.findall(r"[^\W\d_]+", (text or "").lower(), re.UNICODE)
    return "".join(w[0] for w in worte).translate(_INITIAL_MAP)


def _domain_base(host):
    """Hauptteil einer Domain: www.tripadvisor.ch → tripadvisor."""
    host = (host or "").lower().split(":")[0].strip(".")
    if host.startswith("www."):
        host = host[4:]
    teile = [t for t in host.split(".") if t]
    if not teile:
        return ""
    if len(teile) >= 3 and teile[-2] in ("co", "com", "org", "net", "ac", "gov"):
        return teile[-3]
    return teile[-2] if len(teile) >= 2 else teile[0]


def _name_aus_domain(host):
    """lachpraxis-bern.ch → „Lachpraxis Bern"."""
    basis = _domain_base(host)
    return " ".join(w.capitalize() for w in re.split(r"[-_]+", basis) if w)


# Bekannte Portale — dort steht nie eine einzelne Firma hinter der Domain.
DIRECTORY_DOMAINS = {
    # Branchen-, Bewertungs- und Buchungsportale
    "local", "search", "gelbeseiten", "dasoertliche", "dastelefonbuch", "11880",
    "herold", "firmenabc", "wlw", "yelp", "tripadvisor", "restaurantguru",
    "thefork", "lafourchette", "opentable", "quandoo", "falstaff", "gaultmillau",
    "michelin", "guide-michelin", "gastro", "zomato", "moneyhouse", "zefix",
    "comparis", "trustpilot", "provenexpert", "golocal", "meinestadt",
    "firmenwissen", "northdata", "cylex", "yellowpages", "swissdentalguide",
    "doctena", "jameda", "medicosearch", "onedoc", "myswitzerland",
    "docfinder", "netdoktor", "praktischarzt", "arzt-auskunft", "sanego",
    # Schwesterportale von local.ch — stehen auf jeder Detailseite im Fuss
    "localsearch", "localcities", "renovero",
    # Karten, Soziales, grosse Plattformen
    "google", "bing", "facebook", "instagram", "linkedin", "xing", "youtube",
    "twitter", "tiktok", "pinterest", "wikipedia", "wikiwand", "amazon", "ebay",
    "booking", "airbnb", "expedia", "holidaycheck", "reddit", "quora", "yahoo",
    # Stellenbörsen
    "indeed", "jobs", "jobscout24", "stepstone", "monster", "glassdoor",
    "jobagent", "ronorp",
    # Presse und Reisemagazine. Bei einer Suche wie „Restaurant Lissabon"
    # stehen deren Bestenlisten ganz oben und drängen die Betriebe selbst
    # heraus — genau die Sorte Treffer, die keine Firma ist.
    "telegraph", "cntraveller", "condenast", "eater", "timeout", "theguardian",
    "nytimes", "washingtonpost", "bbc", "cnn", "forbes", "businessinsider",
    "lonelyplanet", "culturetrip", "atlasobscura", "wanderlust", "therooftopguide",
    "spiegel", "zeit", "faz", "sueddeutsche", "welt", "focus", "stern", "bild",
    "nzz", "tagesanzeiger", "blick", "20min", "derstandard", "kurier", "krone",
    "chefkoch", "marmiton", "medium", "substack", "wordpress", "blogspot",
}

DIRECTORY_HOST_PARTS = ("verzeichnis", "branchenbuch", "firmensuche", "tourismus",
                        "tourism", "ranking", "vergleich", "testsieger",
                        "traveller", "travelblog", "magazin", "magazine",
                        "zeitung", "nachrichten", "wikipedia")

# local.ch listet rund 45 Firmen je Seite. Mehr als das deckt keine sinnvolle
# Anfrage ab — und begrenzt zugleich, wie viel eine Suche höchstens kostet.
LOCAL_CH_MAX_SEITEN = 6

# Titel von Ranglisten, Portalseiten und Artikeln — dahinter steckt keine Firma.
_LISTICLE_RE = re.compile(r"""
    ^\s*(?:die|das|the|les|los)?\s*\d{1,3}\s*(?:besten|beste|top|gr[öo]ssten|sch[öo]nsten)
  | \btop\s*\d{1,3}\b
  | \b(?:die|das|the)\s+beste[nr]?\b
  | \bbeste[nr]?\s+\d{1,3}\b
  | \branking\b | \bvergleich\b | \btestsieger\b
  | \b\d{1,5}\s+(?:eintr[äa]ge?|treffer|ergebnisse|firmen|adressen)\b
  | \bbranchenbuch\b | \bfirmensuche\b | \btelefonbuch\b
  | \b(?:öffnungszeiten|oeffnungszeiten)\b
  | \bwikipedia\b
  | \bstellenangebote?\b | \bstellenanzeigen?\b | \boffene\s+stellen\b
  | \berfahrungen\b | \bbewertungen\b | \btestbericht\b
  | \b(?:übersicht|uebersicht)\b
""", re.IGNORECASE | re.VERBOSE)

# Titelabschnitte, die nur die Unterseite benennen — nie den Firmennamen.
_GENERISCHE_SEGMENTE = {
    "home", "homepage", "startseite", "start", "willkommen", "welcome",
    "kontakt", "contact", "impressum", "über uns", "ueber uns", "about",
    "about us", "news", "aktuelles", "blog", "team", "leistungen", "services",
    "angebot", "angebote", "produkte", "shop", "jobs", "karriere", "anfahrt",
    "menu", "menü", "speisekarte", "galerie", "referenzen", "datenschutz",
}

_SEGMENT_RE = re.compile(r"\s*[|·•»]\s*|\s+[-–—]\s+|\s*::\s*|\s+:\s+")
_NUR_DOMAIN_RE = re.compile(r"(?:https?://)?[\w.-]+\.[a-z]{2,6}/?\Z", re.IGNORECASE)

# „Home [www.beispiel.ch]" — die Domain in Klammern sagt nichts Zusätzliches.
_KLAMMER_DOMAIN_RE = re.compile(
    r"[\[(]\s*(?:https?://)?[\w.-]+\.[a-z]{2,6}\s*[\])]", re.IGNORECASE)

# Höflichkeitsfloskeln vor dem eigentlichen Namen.
_EINLEITUNG_RE = re.compile(
    r"^(?:herzlich\s+)?willkommen\s+(?:bei|auf|in|im)\s+(?:der|dem|den|das|die)?\s*"
    r"|^welcome\s+to\s+(?:the\s+)?"
    r"|^(?:home|start|startseite)\s*[-–—:]\s*", re.IGNORECASE)


def _ist_verzeichnis(host):
    host = (host or "").lower()
    if _domain_base(host) in DIRECTORY_DOMAINS:
        return True
    return any(teil in host for teil in DIRECTORY_HOST_PARTS)


# Links, die in Verzeichniskarten neben der echten Webseite stehen: Gütesiegel,
# Messenger, Liefer- und Buchungsdienste. local.ch verlinkt auf vielen Karten
# das Logo von swissmadesoftware.org — das landete bisher als „Webseite" im
# Ergebnis, ebenso wa.me-Links als WhatsApp-Kontakt.
NON_WEBSITE_HOSTS = (
    'swissmadesoftware.org', 'wa.me', 'whatsapp.com', 'messenger.com',
    't.me', 'telegram.me', 'goo.gl', 'bit.ly',
    'eat.ch', 'smood.ch', 'just-eat', 'ubereats', 'lieferando',
    'lunchgate', 'bookatable', 'doodle.com', 'calendly.com',
    'twint.ch', 'paypal.', 'sumup.', 'trustindex', 'proven-expert',
)


def _ist_firmenwebseite(url):
    """Ist der Link die Webseite der Firma — oder nur Gütesiegel/Messenger?"""
    if not url or not url.startswith('http'):
        return False
    host = urlparse(url).netloc.lower()
    if not host or _ist_verzeichnis(host):
        return False
    return not any(teil in host for teil in NON_WEBSITE_HOSTS)


def _firmenname(titel, host):
    """Firmenname aus Seitentitel und Domain.

    Ein Titelabschnitt zählt nur, wenn er zur Domain passt — sonst gilt die
    Domain selbst. So wird aus dem SEO-Titel „Zahnarzt Bern - Schmerzfrei
    Lächeln …" auf lachpraxis-bern.ch nicht der Suchbegriff, sondern
    „Lachpraxis Bern". Erfunden wird dabei nichts: beide Quellen stehen im Treffer.
    """
    basis = _falte(_domain_base(host))
    bester = ""
    for teil in _SEGMENT_RE.split(_KLAMMER_DOMAIN_RE.sub(" ", titel or "")):
        teil = _EINLEITUNG_RE.sub("", re.sub(r"\s+", " ", teil).strip(" .,;–—-")).strip()
        if len(teil) < 3 or teil.lower() in _GENERISCHE_SEGMENTE:
            continue
        if _NUR_DOMAIN_RE.fullmatch(teil):
            continue  # sagt nichts, was die Domain nicht schon sagt
        gefaltet = _falte(teil)
        if len(gefaltet) < 3 or not basis:
            continue
        # Kurzdomains sind oft die Initialen: zbp.ch = Zahnärzte Bahnhof Plaza.
        passt = (gefaltet in basis
                 or (len(basis) >= 5 and basis in gefaltet)
                 or (len(basis) >= 3 and _initialen(teil) == basis))
        if passt and len(teil) > len(bester):
            bester = teil
    return bester or _name_aus_domain(host)


# -- Adressen ---------------------------------------------------------------
#
# Der alte Ausdruck liess vor der Hausnummer 3–40 beliebige Buchstaben zu und
# schluckte dadurch, was davor stand: aus „… Wandverkleidung Geschlossen
# Thurgauerstrasse 40 8050 Zürich" wurde „verkleidung Geschlossen
# Thurgauerstrasse 40, 8050 Zürich". Jetzt wird von hinten aufgebaut: erst
# Hausnummer + PLZ + Ort als Anker, dann rückwärts nur so viele Wörter, wie
# zum Strassennamen gehören können.

# „40 8050 Zürich" bzw. „40a, 8050 Zürich-Oerlikon"
#
# Der Ortsteil ist bewusst eng gefasst: ein Grundwort, dazu Bindestrich-Teile
# und nur echte Ortsverbinder („am Main", „ob der Enns"). Liesse man einfach
# ein weiteres grossgeschriebenes Wort zu, hiesse der Ort „Zürich Offerte".
_ORT_RE = re.compile(r"""
    \b(?P<nr>\d{1,4}\s?[a-zA-Z]?)
    \s*[,\s]\s*
    (?P<plz>\d{4,5})
    \s+
    (?P<ort>
        (?:St\.\s*|Sankt\s+|Bad\s+|La\s+|Le\s+|Les\s+)?
        [A-ZÄÖÜ][\wäöüÄÖÜß.'’]{1,24}
        (?:-[A-ZÄÖÜa-zäöü][\wäöüÄÖÜß.'’]{1,20})*
        (?:\s+(?:am|an|ob|bei|im|auf)\s+(?:der\s+|dem\s+)?[A-ZÄÖÜ][\wäöüÄÖÜß.'’]{1,20})?
    )
""", re.VERBOSE)

# Strassennamen ohne erkennbare Endung sind fast immer zweiteilig und fangen
# mit einem dieser Wörter an: „Im Grund", „Zur Mühle", „Rue de Lausanne".
_STRASSEN_PRAEFIX = re.compile(
    r"^(im|am|an|auf|zur|zum|beim|bei|hinter|unter|ober|vor|alte|alter|alten|"
    r"neue|neuer|neuen|obere|oberer|untere|unterer|rue|via|chemin|route|place|"
    r"avenue|corso|piazza|st\.|sankt)$", re.IGNORECASE)

# Endungen, an denen ein Strassenname sicher zu erkennen ist.
_STRASSEN_ENDUNG = re.compile(
    r"(strasse|straße|str\.?|gasse|weg|platz|allee|ring|damm|steig|halde|rain|"
    r"matte|acker|feld|hof|park|quai|promenade|boulevard|via|route|chemin|rue|"
    r"avenue|zelg|bühl|buehl|egg|garten|graben|markt|ufer|berg|au)$",
    re.IGNORECASE)

# Wörter, die in Verzeichniskarten direkt vor der Adresse stehen, aber nicht
# dazugehören: Öffnungsstatus, Wochentage, Rubriken.
_KEIN_STRASSENWORT = re.compile(
    r"^(geschlossen|geöffnet|geoeffnet|offen|öffnet|oeffnet|schliesst|schließt|"
    r"heute|morgen|jetzt|bis|ab|um|uhr|neu|mo|di|mi|do|fr|sa|so|montag|dienstag|"
    r"mittwoch|donnerstag|freitag|samstag|sonntag|und|oder|mit|für|fuer|in|am|"
    r"gmbh|ag|sa|sarl|kg|ohg|co|inh)$", re.IGNORECASE)


def extract_street_address(text):
    """Strasse + Nr. + PLZ + Ort aus einem Textblock — sonst „-"."""
    if not text:
        return "-"
    text = re.sub(r"[\s ]+", " ", text)
    for treffer in _ORT_RE.finditer(text):
        # Vom Anker aus rückwärts: das Wort direkt vor der Hausnummer ist der
        # Strassenname. Alles davor gehört nur dazu, wenn es ein Verbinder ist.
        worte = [w for w in (x.strip(" ,;·•|")
                             for x in text[:treffer.start("nr")].split(" ")) if w]
        if not worte:
            continue
        letztes = worte[-1]
        # Bruchstücke wie „verkleidung" entstehen beim Schneiden mitten im
        # Wort und fangen klein an; Öffnungsstatus fängt gross an, ist aber
        # trotzdem keine Strasse.
        if not letztes[:1].isupper() or _KEIN_STRASSENWORT.match(letztes):
            continue
        strasse = [letztes]
        if not _STRASSEN_ENDUNG.search(letztes) and len(worte) >= 2 \
                and _STRASSEN_PRAEFIX.match(worte[-2]):
            strasse.insert(0, worte[-2])
        nr = re.sub(r"\s+", "", treffer.group("nr"))
        ort = re.sub(r"\s+", " ", treffer.group("ort")).strip()
        return f"{' '.join(strasse)} {nr}, {treffer.group('plz')} {ort}"
    return "-"


