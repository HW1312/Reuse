"""Firmen-Webseiten auslesen: Kontaktdaten, Ansprechpartner, Technik.

Bisher wurde nur die Startseite geholt und dort die erste E-Mail per Regex
gesucht. Im DACH-Raum steht die Adresse aber fast nie auf der Startseite,
sondern auf `/kontakt` oder `/impressum` — und dort oft verschleiert, damit
Sammelprogramme sie nicht finden.

Drei Grundsätze:

  * **Nichts raten.** Jede Fundstelle ist die Umkehrung einer bekannten
    Kodierung oder steht wörtlich auf der Seite. Es werden keine
    Adressmuster erfunden („vorname.nachname@…"), keine Personen abgeleitet
    und keine Technikurteile ohne Messung gefällt.
  * **Aus den Links der Startseite gehen, nicht aus einer Ratenliste.**
    Erst wenn gar nichts verlinkt ist, wird ein einziger Pfad probiert.
  * **Früh aufhören.** Sobald E-Mail und Telefon stehen und das Impressum
    gesehen wurde, ist Schluss. Das drückt den Aufwand von vier Abrufen je
    Firma auf real knapp zwei.
"""

import html as html_mod
import re
import time
from urllib.parse import urljoin, urlparse

from . import suppe
from .lead_text import BAD_EMAIL_HOSTS, _falte, _pruefe_nummer, extract_phone

# -- Grenzen -----------------------------------------------------------------

MAX_SEITEN = 4              # Startseite + höchstens drei Unterseiten
MAX_BYTES = 800_000         # eine 40-MB-Seite darf die Suche nicht anhalten
TIMEOUT_STD = 6
PAUSE_HOST = 0.3            # zwei Abrufe auf denselben fremden Host

# Leerwerte aller Felder, die dieses Modul setzt. Wie `ratings.EMPTY`: damit
# ein Lead aus einer alten gespeicherten Suche dieselben Schlüssel hat und die
# Oberfläche nicht auf `None` läuft.
LEER = {
    "email2": "-", "email_eigen": None,
    "contact_person": "-", "contact_role": "-", "contact_beleg": "-",
    "social": "-", "social_links": {},
    # „-" heisst ausdrücklich **nicht geprüft** und ist von „fehler" zu
    # unterscheiden: über eine ungeprüfte Seite wird nichts behauptet.
    "web_status": "-",
    "web_https": None, "web_mobil": None, "web_cms": "-",
    "web_jahr": None, "web_ms": None, "web_kb": None, "web_cookie": None,
    "seiten": [],
}


def vervollstaendigen(lead):
    """Fehlende Schlüssel auffüllen — für Leads aus früheren Fassungen."""
    for feld, wert in LEER.items():
        if feld not in lead:
            lead[feld] = list(wert) if isinstance(wert, list) else (
                dict(wert) if isinstance(wert, dict) else wert)
    return lead


# -- Welche Unterseiten sich lohnen ------------------------------------------

# (Rang, Stichwörter). Kleiner Rang zuerst — die Kontaktseite trägt öfter eine
# brauchbare Adresse als das Impressum, das Impressum dafür den Namen.
KANDIDATEN = (
    (0, ("kontakt", "contact", "contatto", "anfrage", "standort", "anfahrt",
         "sprechstunde", "termin")),
    (1, ("impressum", "imprint", "legal", "mentionslegales", "rechtliches",
         "notelegali", "disclosure")),
    (2, ("ueberuns", "uberuns", "about", "team", "unternehmen", "praxis",
         "philosophie", "wirueberuns")),
)


def _kandidaten(soup, basis_url):
    """Je Rang höchstens einen Link — den mit dem kürzesten Pfad.

    „/kontakt" schlägt „/de/service/kontakt-formular-2": der kurze Pfad ist
    fast immer die echte Seite, der lange eine Unterseite davon.
    """
    heimat = _domain(basis_url)
    beste = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        ziel = urljoin(basis_url, href)
        if not ziel.startswith("http"):
            continue
        zielhost = _domain(ziel)
        # Nur die eigene Domain — sonst landet man im Impressum der Agentur.
        if zielhost != heimat and not zielhost.endswith("." + heimat):
            continue

        pfad = urlparse(ziel).path
        vergleich = _falte(pfad) + " " + _falte(a.get_text(" ", strip=True))
        for rang, woerter in KANDIDATEN:
            if not any(w in vergleich for w in woerter):
                continue
            vorhanden = beste.get(rang)
            if vorhanden is None or len(pfad) < len(vorhanden[1]):
                beste[rang] = (ziel, pfad)
            break
    return [beste[r][0] for r in sorted(beste)]


def _raten(soup, basis_url):
    """Ein einziger Versuch, wenn gar nichts verlinkt ist (JS-Menü)."""
    sprache = ""
    wurzel = soup.find("html")
    if wurzel is not None:
        sprache = (wurzel.get("lang") or "").lower()
    pfad = "/kontakt" if sprache.startswith("de") or not sprache else "/contact"
    return urljoin(basis_url, pfad)


# -- E-Mails: sechs Stufen ---------------------------------------------------

_MAIL_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,24}")

_AT = (r"(?:@|\(\s*at\s*\)|\[\s*at\s*\]|\{\s*at\s*\}|\s+at\s+|\(\s*ät\s*\)"
       r"|\[\s*ät\s*\]|&#0*64;|&#x0*40;)")
_DOT = (r"(?:\.|\(\s*(?:dot|punkt)\s*\)|\[\s*(?:dot|punkt)\s*\]"
        r"|\s+(?:dot|punkt)\s+|&#0*46;)")
_MAIL_OBF_RE = re.compile(
    rf"([A-Za-z0-9._%+-]{{1,64}})\s*{_AT}\s*"
    rf"([A-Za-z0-9-]{{1,60}}(?:\s*{_DOT}\s*[A-Za-z0-9-]{{1,60}})+)", re.IGNORECASE)
_DOT_RE = re.compile(_DOT, re.IGNORECASE)

# Umgedrehte Endungen — „hc.retsum@ofni" liest sich rückwärts als Adresse.
_RUECKWAERTS_RE = re.compile(r"\b(?:hc|ed|ta|moc|ten|gro|ue)\.[a-z0-9.-]{2,60}@")

_LITERAL_RE = re.compile(r"'([^'\\\n]{0,200})'|\"([^\"\\\n]{0,200})\"")


def _cf_decode(hexstr):
    """Cloudflares E-Mail-Schutz — das erste Byte ist der Schlüssel.

    Das ist keine Verschlüsselung, sondern eine Verschleierung mit
    mitgeliefertem Schlüssel; sie umzukehren ist Lesen, nicht Knacken.
    """
    try:
        schluessel = int(hexstr[:2], 16)
        return "".join(chr(int(hexstr[i:i + 2], 16) ^ schluessel)
                       for i in range(2, len(hexstr), 2))
    except (ValueError, IndexError):
        return ""


def mails_finden(soup, roh_html):
    """Alle plausiblen Adressen einer Seite — in Fundreihenfolge."""
    gefunden = []

    def merken(wert):
        wert = (wert or "").strip().strip(".,;:<>()[]").lower()
        if wert and _MAIL_RE.fullmatch(wert) and wert not in gefunden:
            gefunden.append(wert)

    entschaerft = html_mod.unescape(roh_html or "")

    # 1. mailto: — die sicherste Quelle. Erst nach unescape, sonst entgeht
    #    „&#109;ailto:".
    for treffer in re.finditer(r'mailto:([^"\'>\s?]+)', entschaerft, re.I):
        merken(treffer.group(1))

    # 2. Attribute und Cloudflare.
    for el in soup.find_all(attrs={"data-cfemail": True}):
        merken(_cf_decode(el["data-cfemail"]))
    for treffer in re.finditer(r"/cdn-cgi/l/email-protection#([0-9a-f]+)",
                               entschaerft, re.I):
        merken(_cf_decode(treffer.group(1)))
    for attr in ("data-email", "data-mail", "data-mailto"):
        for el in soup.find_all(attrs={attr: True}):
            merken(el[attr])

    # 3. Klartext — samt <noscript>, dort liegt oft die lesbare Fassung.
    text = soup.get_text(" ")
    for teil in (text, " ".join(x.get_text(" ") for x in soup.find_all("noscript"))):
        for treffer in _MAIL_RE.finditer(html_mod.unescape(teil)):
            merken(treffer.group(0))

    # 4. Verschleierte Schreibweisen: „name (at) firma [dot] ch".
    for treffer in _MAIL_OBF_RE.finditer(text):
        merken(treffer.group(1) + "@" + _DOT_RE.sub(".", treffer.group(2)).replace(" ", ""))

    # 5. Umgekehrter Text. Eng gefasst — nur wo eine umgedrehte Endung direkt
    #    vor dem @ steht, sonst wird aus jedem Fliesstext eine Adresse.
    for treffer in _RUECKWAERTS_RE.finditer(text.lower()):
        umfeld = text[max(0, treffer.start() - 40):treffer.end() + 40][::-1]
        for m in _MAIL_RE.finditer(umfeld):
            merken(m.group(0))

    # 6. Aus Skript-Bruchstücken zusammengesetzt — ohne JavaScript auszuführen:
    #    die Zeichenkettenteile werden nur aneinandergelegt.
    for script in soup.find_all("script"):
        quelltext = script.string or ""
        if len(quelltext) > 20000 or ("@" not in quelltext and "mail" not in quelltext.lower()):
            continue
        geklebt = "".join(a or b for a, b in _LITERAL_RE.findall(quelltext))
        for treffer in _MAIL_RE.finditer(geklebt):
            merken(treffer.group(0))

    return gefunden


# Rang des Postfachs. Kleiner ist besser; 99 heisst: nie nehmen.
LOKAL_RANG = {
    "info": 0, "kontakt": 0, "contact": 0,
    "mail": 1, "office": 1, "hallo": 1, "hello": 1, "praxis": 1,
    "empfang": 1, "sekretariat": 1, "welcome": 1,
    "anfrage": 2, "service": 2, "beratung": 2,
    "bestellung": 3, "shop": 3, "buchung": 3,
    "buchhaltung": 6, "rechnung": 6, "billing": 6,
    "jobs": 7, "bewerbung": 7, "karriere": 7, "presse": 7,
    "datenschutz": 8, "privacy": 8, "dsb": 8,
    "webmaster": 9, "admin": 9, "postmaster": 9, "hostmaster": 9,
    "noreply": 99, "no-reply": 99, "donotreply": 99, "abuse": 99, "spam": 99,
}

# Baukästen und Hoster: eine Adresse dort gehört nie der Firma.
FREMD_MAILHOSTS = ("wix.com", "wixpress.com", "jimdo", "squarespace", "weebly",
                   "godaddy", "hostpoint", "cyon", "infomaniak", "ionos",
                   "hostinger", "sentry.io", "wordpress.com", "example.",
                   "shopify", "webflow")

FREEMAIL = ("gmail.", "gmx.", "bluewin.ch", "hotmail.", "outlook.", "yahoo.",
            "web.de", "hispeed.ch", "sunrise.ch", "icloud.", "t-online.de",
            "aon.at", "chello.at", "protonmail.", "proton.me")


def mail_waehlen(kandidaten, firmen_host, firmen_name=""):
    """Die beste Adresse — und die zweitbeste auf derselben Domain.

    Der Domainabgleich ist der wichtigste Teil. Im Impressum steht regelmässig
    „Umsetzung: agentur.ch — info@agentur.ch". Ohne diese Prüfung landet die
    Agenturadresse als Firmenkontakt, und der Nutzer schreibt seinen
    Mitbewerber an.
    """
    heimat = _domain("https://" + (firmen_host or ""))
    gefaltet = _falte(firmen_name)
    bewertet = []

    for mail in kandidaten:
        lokal, _, domain = mail.partition("@")
        if not domain or any(x in mail for x in BAD_EMAIL_HOSTS):
            continue
        if any(x in domain for x in FREMD_MAILHOSTS):
            continue
        rang = LOKAL_RANG.get(lokal.split("+")[0], 4)
        if rang >= 99:
            continue

        eigen = bool(heimat) and (domain == heimat or domain.endswith("." + heimat)
                                  or heimat.endswith("." + domain))
        frei = any(x in domain for x in FREEMAIL)
        if not eigen and not frei:
            # Fremde Firmendomain — nur, wenn der Firmenname darin vorkommt.
            passt = gefaltet and (_falte(domain) in gefaltet or gefaltet in _falte(domain))
            if not passt:
                continue
        bewertet.append(((0 if eigen else 1), (3 if frei else 0), rang, len(mail),
                         mail, eigen))

    if not bewertet:
        return "-", "-", None
    bewertet.sort()
    beste = bewertet[0]
    zweite = "-"
    for eintrag in bewertet[1:]:
        # Nur eine zweite Adresse auf der eigenen Domain und mit anderem
        # Postfach — „info@" und „info@" derselben Firma ist keine Zusatzinfo.
        if eintrag[5] and eintrag[4].split("@")[0] != beste[4].split("@")[0]:
            zweite = eintrag[4]
            break
    return beste[4], zweite, beste[5]


# -- Social Media ------------------------------------------------------------
#
# Die Negativ-Vorschauen sind der Kern. Ohne sie wird jeder Teilen-Knopf eines
# Blogs zum „Firmenprofil" — „facebook.com/sharer/sharer.php?u=…" steht auf
# mehr Seiten als jedes echte Profil.

SOZIALE_NETZE = {
    "facebook": re.compile(
        r"^https?://(?:[\w-]+\.)?facebook\.com/"
        r"(?!sharer|share\.php|dialog/|tr\?|plugins/|events/)([\w.\-]{2,})", re.I),
    "instagram": re.compile(
        r"^https?://(?:www\.)?instagram\.com/(?!p/|reel/|reels/|explore/|share)"
        r"([\w.\-]{2,})", re.I),
    "linkedin": re.compile(
        r"^https?://(?:[\w-]+\.)?linkedin\.com/"
        r"(?:company|in|showcase)/([\w.\-%]{2,})", re.I),
    "tiktok": re.compile(r"^https?://(?:www\.)?tiktok\.com/@([\w.\-]{2,})", re.I),
    "youtube": re.compile(
        r"^https?://(?:www\.)?youtube\.com/"
        r"(?:@[\w.\-]{2,}|c/[\w.\-]{2,}|channel/[\w-]{6,}|user/[\w.\-]{2,})", re.I),
    "xing": re.compile(
        r"^https?://(?:www\.)?xing\.com/(?:profile|pages|companies)/([\w.\-]{2,})", re.I),
}

_KURZ = {"facebook": "FB", "instagram": "IG", "linkedin": "LI",
         "tiktok": "TT", "youtube": "YT", "xing": "XG"}


def social_finden(soup, basis_url):
    gefunden = {}
    for a in soup.find_all("a", href=True):
        ziel = urljoin(basis_url, a["href"].strip())
        # Teilen-Knöpfe tragen die eigene Adresse im Abfrageteil.
        if re.search(r"[?&](u|url|text|title|link)=", ziel, re.I):
            continue
        for netz, muster in SOZIALE_NETZE.items():
            if netz not in gefunden and muster.match(ziel):
                gefunden[netz] = ziel.split("?")[0]
                break
    return gefunden


# -- Ansprechpartner ---------------------------------------------------------

_PERSON_RE = re.compile(r"""
    (?P<rolle>Vertreten\s+durch|Vertretungsberechtigte[rn]?|
       Gesch[äa]ftsf[üu]hrer(?:in)?|Gesch[äa]ftsleitung|Inhaber(?:in)?|
       Eigent[üu]mer(?:in)?|Verantwortlich\s+f[üu]r\s+den\s+Inhalt|
       Praxisinhaber(?:in)?|Pr[äa]sident(?:in)?|Betreiber(?:in)?)
    \s*(?:\([^)]{0,40}\))?\s*[:\-–]?\s*
    (?:Herr\s+|Frau\s+|Dr\.\s*|med\.\s*|dent\.\s*|Prof\.\s*|lic\.\s*|iur\.\s*|
       Ing\.\s*|Dipl\.\s*[-\w]*\s*)*
    (?P<name>[A-ZÄÖÜ][\wäöüéèàç'’-]{1,20}(?:\s+[A-ZÄÖÜ][\wäöüéèàç'’-]{1,24}){1,2})
""", re.VERBOSE)

_RECHTSFORM_RE = re.compile(
    r"\b(GmbH|AG|SA|S[àa]rl|KG|OHG|e\.?K\.?|SE|UG|GbR|Ltd|Inc|Co)\b", re.I)


def person_finden(text, firmen_name=""):
    """(Name, Rolle) aus einem Impressum — oder ("-", "-").

    Bewusst streng und nur der erste Treffer: eine falsche Person im Feld ist
    schlimmer als gar keine. Wer „Sehr geehrter Herr Meier" schreibt, hat
    einen Namen erwartet, der auch stimmt.
    """
    gefaltet = _falte(firmen_name)
    for treffer in _PERSON_RE.finditer(text or ""):
        name = re.sub(r"\s+", " ", treffer.group("name")).strip()
        worte = name.split()
        if not 2 <= len(worte) <= 3:
            continue
        if any(len(w) < 2 for w in worte) or max(len(w) for w in worte) < 3:
            continue
        if any(c.isdigit() for c in name) or _RECHTSFORM_RE.search(name):
            continue
        # „Vertreten durch: Muster AG" — die Firma ist keine Person.
        if gefaltet and _falte(name) == gefaltet:
            continue
        rolle = re.sub(r"\s+", " ", treffer.group("rolle")).strip()
        return name, rolle
    return "-", "-"


# -- Technik-Signale ---------------------------------------------------------
#
# Alles hieraus stammt aus der Antwort, die ohnehin geholt wurde. Kein einziger
# zusätzlicher Abruf.

_GENERATOR_MARKEN = (
    ("wp-content/", "WordPress"), ("wp-includes/", "WordPress"),
    ("parastorage.com", "Wix"), ("wixstatic.com", "Wix"),
    ("jimstatic.com", "Jimdo"), ("jimdo.com", "Jimdo"),
    ("static1.squarespace.com", "Squarespace"),
    ("cdn.shopify.com", "Shopify"), ("webflow.js", "Webflow"),
    ("/_next/static", "Next.js"), ("typo3temp/", "TYPO3"),
    ("/sites/default/files", "Drupal"), ("joomla", "Joomla"),
    ("weebly.com", "Weebly"), ("cdn.editmysite.com", "Weebly"),
)

_COPYRIGHT_RE = re.compile(
    r"(?:©|&copy;|copyright)\s*(?:\d{4}\s*[-–]\s*)?(20\d{2})", re.I)

_COOKIE_MARKEN = ("cookieconsent", "cookiebot", "usercentrics", "borlabs",
                  "klaro", "onetrust", "cmplz", "iubenda", "cookie-notice",
                  "cookieyes", "termly")


def technik_lesen(res, soup, roh_html):
    """Was sich über den Zustand der Seite belegen lässt."""
    werte = {}
    # Nach der Weiterleitung, nicht die Adresse aus dem Verzeichnis: viele
    # Einträge nennen noch http://, die Seite leitet längst auf https um.
    werte["web_https"] = str(res.url).lower().startswith("https://")

    viewport = soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)})
    inhalt = (viewport.get("content") or "") if viewport is not None else ""
    handheld = soup.find("meta", attrs={"name": re.compile(r"HandheldFriendly", re.I)})
    werte["web_mobil"] = bool("width=" in inhalt.lower()) or handheld is not None

    cms = "-"
    generator = soup.find("meta", attrs={"name": re.compile(r"^generator$", re.I)})
    if generator is not None and generator.get("content"):
        cms = generator["content"].strip()[:60]
    else:
        klein = roh_html.lower()
        for marke, name in _GENERATOR_MARKEN:
            if marke in klein:
                cms = name
                break
    werte["web_cms"] = cms

    # Nur bei gefundenem Jahr urteilen. Viele Seiten setzen es per
    # `new Date().getFullYear()` — dann steht im Quelltext gar keines, und
    # daraus „veraltet" zu folgern wäre eine Erfindung.
    fuss = soup.find("footer")
    quelle = fuss.get_text(" ") if fuss is not None else roh_html[-4000:]
    jahre = [int(x) for x in _COPYRIGHT_RE.findall(quelle)]
    werte["web_jahr"] = max(jahre) if jahre else None

    try:
        werte["web_ms"] = int(res.elapsed.total_seconds() * 1000)
    except Exception:
        werte["web_ms"] = None
    # Entpackte Grösse — über die Leitung ging weniger.
    werte["web_kb"] = len(roh_html) // 1024
    werte["web_cookie"] = any(x in roh_html.lower() for x in _COOKIE_MARKEN)
    return werte


# -- Die Pipeline ------------------------------------------------------------

def _domain(url):
    host = urlparse(url or "").netloc.lower().split("@")[-1].split(":")[0]
    return host[4:] if host.startswith("www.") else host


def _holen(holen, url, timeout):
    """Eine Seite holen — mit Grössendeckel.

    Ohne den Deckel liest ein einziger fehlkonfigurierter Server die Suche
    tot: `res.text` zieht auch vierzig Megabyte in den Speicher.
    """
    res = holen(url, timeout=timeout, stream=True)
    if res.status_code != 200:
        res.close()
        return None, ""
    art = (res.headers.get("Content-Type") or "").lower()
    if art and "html" not in art and "text" not in art:
        res.close()
        return None, ""
    roh = res.raw.read(MAX_BYTES, decode_content=True) or b""
    res.close()
    # Kein `apparent_encoding`: das griffe auf `res.content` zu, und der Körper
    # ist hier bereits selbst gelesen. Steht keine Angabe im Kopf, ist utf-8
    # heute die richtige Annahme — Fehlzeichen werden ersetzt, nicht geworfen.
    kodierung = res.encoding or "utf-8"
    return res, roh.decode(kodierung, errors="replace")


def anreichern(lead, holen, cache=None, log=None, stop=None, grenzen=None,
               erlaubt=None):
    """Eine Firma anreichern. Ändert `lead` an Ort und Stelle.

    `holen(url, timeout=…, stream=…)` wird eingespritzt — der Scraper reicht
    seinen zentralen Abruf durch, und dieses Modul kennt weder `requests` noch
    den Proxy-Pool.

    Wichtig für die Nebenläufigkeit: verschachtelte Werte werden **ersetzt**
    und nie an Ort und Stelle geändert. Die Oberfläche kopiert Leads flach
    (`dict(lead)`), eine geteilte Liste würde sich sonst unter ihren Händen
    verändern.
    """
    vervollstaendigen(lead)
    webseite = lead.get("website") or "-"
    if webseite == "-":
        return False

    grenzen = grenzen or {}
    max_seiten = max(1, min(MAX_SEITEN, int(grenzen.get("seiten", MAX_SEITEN))))
    timeout = max(3, min(30, int(grenzen.get("timeout", TIMEOUT_STD))))

    if cache is not None:
        gemerkt = cache.lesen(webseite, erlaubt=erlaubt)
        if gemerkt:
            _uebernehmen(lead, gemerkt)
            return True

    firmen_host = _domain(webseite)
    mails, socials, besucht = [], {}, []
    person, rolle, beleg = "-", "-", "-"
    technik, impressum_gelesen = {}, False
    telefon = lead.get("phone") or "-"

    offen = [webseite]
    while offen and len(besucht) < max_seiten:
        if stop is not None and stop():
            break
        url = offen.pop(0)
        if url in besucht:
            continue
        if besucht:
            # Je Firmendomain nacheinander und mit Abstand: vier gleichzeitige
            # Anfragen auf denselben fremden Server sehen nach Angriff aus.
            time.sleep(PAUSE_HOST)

        try:
            res, roh_html = _holen(holen, url, timeout)
        except Exception:
            res, roh_html = None, ""
        if res is None or not roh_html:
            if not besucht:
                lead["web_status"] = "fehler"
                return True
            besucht.append(url)
            continue

        besucht.append(url)
        soup = suppe.kochen(roh_html)

        if len(besucht) == 1:
            lead["web_status"] = "ok"
            technik = technik_lesen(res, soup, roh_html)
            offen = _kandidaten(soup, str(res.url)) or [_raten(soup, str(res.url))]

        mails.extend(x for x in mails_finden(soup, roh_html) if x not in mails)
        for netz, ziel in social_finden(soup, str(res.url)).items():
            socials.setdefault(netz, ziel)

        if telefon == "-":
            telefon = _telefon_lesen(soup, roh_html)

        pfad = _falte(urlparse(url).path)
        if any(w in pfad for w in KANDIDATEN[1][1]) or "impressum" in pfad:
            impressum_gelesen = True
            if person == "-":
                person, rolle = person_finden(soup.get_text(" "), lead.get("name", ""))
                if person != "-":
                    beleg = url

        # Fertig, sobald alles Wesentliche steht — der Rest wäre Höflichkeit
        # gegenüber dem eigenen Zeitplan, nicht gegenüber der Firma.
        if mails and telefon != "-" and (person != "-" or impressum_gelesen):
            break

    beste, zweite, eigen = mail_waehlen(mails, firmen_host, lead.get("name", ""))
    werte = {
        "phone": telefon,
        "email": beste,
        "email2": zweite,
        "email_eigen": eigen,
        "contact_person": person,
        "contact_role": rolle,
        "contact_beleg": beleg,
        "social_links": dict(socials),
        "social": " · ".join(_KURZ[n] for n in SOZIALE_NETZE if n in socials) or "-",
        "seiten": list(besucht),
    }
    werte.update(technik)
    _uebernehmen(lead, werte)

    if cache is not None and lead.get("web_status") == "ok":
        cache.schreiben(webseite, werte)
    if log is not None and beste != "-":
        log(f"{lead.get('name', '?')}: {beste} ({len(besucht)} Seiten)", "info")
    return True


_TEL_HREF_RE = re.compile(r'href=["\']tel:([^"\']+)', re.I)


def _telefon_lesen(soup, roh_html):
    """Auf der Seite selbst ist ein tel:-Link die sicherste Quelle."""
    treffer = _TEL_HREF_RE.search(roh_html)
    if treffer:
        nummer = _pruefe_nummer(html_mod.unescape(treffer.group(1)))
        if nummer:
            return nummer
    nummer = extract_phone(soup.get_text(" "))
    return nummer if nummer != "-" else "-"


def _uebernehmen(lead, werte):
    """Gefundenes eintragen — nie einen belegten Wert überschreiben.

    Das Verzeichnis hat oft die bessere Telefonnummer (geprüft, formatiert);
    die Webseite hat oft die einzige E-Mail. Beides soll gelten.
    """
    for feld, wert in (werte or {}).items():
        if wert in (None, "-", "", [], {}):
            continue
        alt = lead.get(feld)
        if alt in (None, "-", "", [], {}) or feld in LEER:
            lead[feld] = dict(wert) if isinstance(wert, dict) else (
                list(wert) if isinstance(wert, list) else wert)
