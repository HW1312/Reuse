"""Suchmaschinen als Auffangnetz, wenn die Verzeichnisse zu wenig liefern.

Eine Suchmaschine liefert Seiten, keine Firmen: Ranglisten („Die 10 besten …"),
Portale und Tourismusseiten stehen ganz oben. Deshalb wird hier hart gefiltert —
lieber drei echte Firmen als fünfzehn Listenartikel.
"""

import re
from urllib.parse import quote_plus, unquote, urlparse

from . import basis
from .basis import Provider, Rohtreffer, registrieren

_MAIL_RE = re.compile(r"([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})")


class SuchmaschinenProvider(Provider):
    """Gemeinsamer Ablauf für alle Maschinen.

    Unterschiedlich ist nur, wie ein Treffer aus dem HTML gelesen wird und wie
    geblättert wird. Filterung, Namensbildung und Buchführung sind für alle
    gleich — sonst hätte jede neue Maschine dieselben Fehler noch einmal.
    """

    rang = 90
    seiten = 3

    def treffer(self, soup):
        """(titel, url, schnipsel_text) je Treffer."""
        raise NotImplementedError

    def naechste(self, soup, seite, auftrag):
        """URL oder (url, formulardaten) der Folgeseite — None heisst Schluss."""
        return None

    def suche(self, auftrag):
        bilanz = [0, 0]     # übernommen, übersprungen
        for term in self._begriffe(auftrag):
            if auftrag.stop or auftrag.sammler.voll():
                break
            yield from self._eine_suche(auftrag, term, bilanz)
        auftrag.log(f"{self.name}: {bilanz[0]} Firmenseiten übernommen, "
                    f"{bilanz[1]} Listen- und Verzeichnisseiten übersprungen.", "info")

    def _begriffe(self, auftrag):
        kurz = auftrag.begriff
        return [
            f"{auftrag.query} {auftrag.ort} {auftrag.land_name}".strip(),
            # Suchmaschinen stellen Ranglisten nach vorn. „Kontakt" und der
            # Ausschluss von „beste/besten/top" holt stattdessen die
            # Firmenseiten selbst hoch — bei „Restaurant Zug" ist das der
            # Unterschied zwischen einem Treffer und neun.
            f'{kurz} {auftrag.ort} {auftrag.land_name} "Kontakt" -beste -besten -top'.strip(),
        ]

    def _eine_suche(self, auftrag, term, bilanz):
        ziel = self.start(term)
        grenze = auftrag.seiten_grenze(self.seiten)
        for seite in range(1, grenze + 1):
            if auftrag.stop or auftrag.sammler.voll() or ziel is None:
                return
            soup = self._holen(auftrag, ziel)
            if soup is None:
                return
            for titel, url, text in self.treffer(soup):
                if auftrag.stop or auftrag.sammler.voll():
                    return
                roh = self._pruefen(auftrag, titel, url, text, bilanz)
                if roh:
                    yield roh
            ziel = self.naechste(soup, seite, auftrag)

    @staticmethod
    def _holen(auftrag, ziel):
        if isinstance(ziel, tuple):
            return auftrag.suppe_post(ziel[0], ziel[1], timeout=12)
        return auftrag.suppe(ziel, timeout=12)

    def _pruefen(self, auftrag, titel, url, text, bilanz):
        if not url or not url.startswith("http"):
            return None
        host = urlparse(url).netloc.lower()
        if not host or auftrag.sammler.kennt_host(host):
            return None
        if basis.ist_verzeichnis(host) or basis.LISTICLE_RE.search(titel or ""):
            bilanz[1] += 1
            return None

        email = "-"
        treffer = _MAIL_RE.search(text or "")
        if treffer and not any(x in treffer.group(1).lower() for x in basis.BAD_EMAIL_HOSTS):
            email = treffer.group(1).strip()

        bilanz[0] += 1
        # Suchtreffer liefern keine Bewertung — die kommt später ggf. aus der
        # Firmen-Webseite (lead_enrich).
        return Rohtreffer(
            name=basis.firmenname(titel, host),
            telefon=basis.extract_phone(text or ""),
            email=email,
            webseite=url,
            adresse=basis.extract_street_address(text or ""),
            quelle=self.name,
        )


@registrieren
class DuckDuckGoProvider(SuchmaschinenProvider):
    """DuckDuckGo über den HTML-Endpunkt.

    Geblättert wird per POST und nicht per Parameter: am Seitenfuss steht ein
    Formular mit versteckten Feldern (`vqd`, `nextParams`, …). Kein Feldname
    wird hier hartkodiert — welche Felder DuckDuckGo mitschickt, ist deren
    Sache und ändert sich.
    """

    id = "duckduckgo"
    name = "DuckDuckGo"
    laender = ("*",)
    rang = 90
    seiten = 3
    beschreibung = "Web-Suche als Auffangnetz. Findet Firmenseiten ohne Verzeichniseintrag."

    ENDPUNKT = "https://html.duckduckgo.com/html/"

    def start(self, term):
        return f"{self.ENDPUNKT}?q={quote_plus(term)}"

    def treffer(self, soup):
        for a in soup.find_all('a', class_='result__a'):
            roh = a.get('href', '')
            url = unquote(roh.split('uddg=')[1].split('&')[0]) if 'uddg=' in roh else roh
            if url.startswith('//'):
                url = 'https:' + url
            # Anzeigen laufen als Weiterleitung über duckduckgo.com/y.js.
            if 'duckduckgo.' in url or 'ad_domain=' in roh:
                continue

            # Nur der Beschreibungstext. Der ganze Trefferblock enthält auch
            # Titel und URL — aus deren Ziffern (etwa
            # „Restaurants-g188110-Zug.html") wurden sonst „Telefonnummern".
            block = a.find_parent('div', class_='result__body')
            schnipsel = block.find(class_='result__snippet') if block else None
            quelle = schnipsel if schnipsel is not None else block
            yield (a.get_text(strip=True), url,
                   quelle.get_text(separator=' ') if quelle is not None else "")

    def naechste(self, soup, seite, auftrag):
        form = soup.select_one("div.nav-link form") or soup.select_one("form.nav-link")
        if form is None:
            return None
        daten = {i["name"]: i.get("value", "")
                 for i in form.find_all("input") if i.get("name")}
        return (self.ENDPUNKT, daten) if daten else None


@registrieren
class MojeekProvider(SuchmaschinenProvider):
    """Mojeek — eigener Index, also wirklich andere Treffer.

    Bing und Google leiten sich gegenseitig ab; Mojeek crawlt selbst. Genau
    deshalb steht es hier: eine zweite Maschine mit demselben Index wäre nur
    ein zweiter Abruf für dieselbe Liste.
    """

    id = "mojeek"
    name = "Mojeek"
    laender = ("*",)
    rang = 95
    seiten = 2
    # Mojeek stellt uns ohne Proxy eine Prüfseite vor die Nase („<title>Captcha
    # </title>"). Der Sperrmelder erkennt das und weicht zurück — aber der
    # Abruf wäre bei jeder Suche umsonst. Deshalb aus, bis der Nutzer ihn mit
    # einer Proxy-Liste einschaltet.
    standard = False
    beschreibung = ("Zweite Web-Suche mit eigenem Index — findet, was DuckDuckGo "
                    "nicht zeigt. Verlangt meist eine Proxy-Liste.")

    def start(self, term):
        self._term = term
        return f"https://www.mojeek.com/search?q={quote_plus(term)}"

    def treffer(self, soup):
        for li in soup.select("ul.results-standard li, ul.results li"):
            a = li.select_one("a.title") or li.find("a", href=True)
            if a is None:
                continue
            schnipsel = li.select_one("p.s") or li
            yield (a.get_text(strip=True), a.get("href", ""),
                   schnipsel.get_text(separator=' '))

    def naechste(self, soup, seite, auftrag):
        return f"https://www.mojeek.com/search?q={quote_plus(self._term)}&s={seite * 10}"
