"""Schweizer Verzeichnisse: local.ch und search.ch."""

import re
from urllib.parse import quote_plus

from . import basis, detail, karte
from .. import ratings
from .basis import Provider, Rohtreffer, registrieren


@registrieren
class LocalChProvider(Provider):
    """local.ch, Seite für Seite.

    Eine Seite fasst rund 45 Firmen. Früher wurde nur die erste geholt — wer
    120 Leads wollte, bekam deshalb nie mehr als etwa 30. Die Detailseiten
    einer Seite laufen parallel, weil sie den Löwenanteil der Wartezeit
    ausmachen (40 Abrufe à 0,3 s ergaben seriell 13 Sekunden).
    """

    id = "local_ch"
    name = "local.ch"
    laender = ("CH",)
    rang = 10
    seiten = 6
    detail_muster = re.compile(r"/de/[dq]/")
    beschreibung = "Das grösste Schweizer Branchenverzeichnis. Liefert Adresse, Telefon und Bewertung."

    def bewertung(self, card):
        # local.ch rendert „5 (5)" in ein aria-label — eigener Leser.
        return ratings.from_local_ch_card(card)

    def suche(self, auftrag):
        grenze = auftrag.seiten_grenze(self.seiten)
        for seite in range(1, grenze + 1):
            if auftrag.stop or auftrag.sammler.voll():
                return
            url = (f"https://www.local.ch/de/q?what={quote_plus(auftrag.begriff)}"
                   f"&where={quote_plus(auftrag.ort)}&page={seite}")
            soup = auftrag.suppe(url, timeout=12)
            if soup is None:
                return

            karten = soup.find_all(['div', 'article'],
                                   attrs={'data-test-id': re.compile(r'card|entry', re.I)}) \
                or soup.find_all('article')
            roh = [x for x in (karte.lesen(k, self, self.name, "https://www.local.ch")
                               for k in karten) if x]
            if not roh:
                return

            # Nur so viele Detailseiten holen, wie noch gebraucht werden.
            roh = roh[:auftrag.sammler.rest() + 5] or roh[:1]
            detail.nachschlagen(auftrag, self, roh)

            for treffer in roh:
                if auftrag.stop or auftrag.sammler.voll():
                    return
                yield treffer

            if len(karten) < 10:      # letzte Seite
                return


@registrieren
class SearchChProvider(Provider):
    """search.ch — liefert Adresse, Telefon und Bewertung fix und fertig.

    Der frühere Selektor (`a.tel-name`) traf seit einem Umbau der Seite nichts
    mehr: der Provider lief, kostete Zeit und brachte null Treffer. Die heutige
    Struktur hat eigene Felder je Angabe, dadurch braucht es hier weder Regex
    noch Detailseiten. `pages=N` liefert N Seiten auf einmal — ein Abruf statt N.
    """

    id = "search_ch"
    name = "search.ch"
    laender = ("CH",)
    rang = 20
    beschreibung = "Schweizer Telefonbuch. Ergänzt local.ch um Einträge ohne Branchenbucheintrag."

    def suche(self, auftrag):
        seiten = max(1, min(9, (auftrag.sammler.rest() + 9) // 10))
        url = (f"https://www.search.ch/tel/?was={quote_plus(auftrag.begriff)}"
               f"&wo={quote_plus(auftrag.ort)}&pages={seiten}&alltl=1")
        soup = auftrag.suppe(url, timeout=20)
        if soup is None:
            return

        eintraege = soup.find_all(class_="tel-resultentry")
        auftrag.log(f"search.ch: {len(eintraege)} Einträge auf {seiten} Seiten", "info")
        for eintrag in eintraege:
            if auftrag.stop or auftrag.sammler.voll():
                return
            kopf = eintrag.find(['h2', 'h3']) or eintrag.find('a')
            name = kopf.get_text(" ", strip=True) if kopf else ""
            if not name:
                continue

            def feld(k):
                el = eintrag.find(class_=k)
                return el.get_text(" ", strip=True) if el else ""

            # „044 487 17 00 *" — der Stern markiert Werbeeinträge.
            telefon = basis.pruefe_nummer(feld("tel-number").rstrip(" *")) or "-"
            adresse = feld("tel-address") or "-"

            webseite = "-"
            for a in eintrag.find_all('a', href=True):
                if basis.ist_firmenwebseite(a['href']):
                    webseite = a['href']
                    break

            yield Rohtreffer(name=name, telefon=telefon, adresse=adresse,
                             webseite=webseite, quelle=self.name,
                             bewertung=ratings.from_search_ch_container(eintrag))

