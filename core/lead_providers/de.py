"""Deutsche Verzeichnisse: gelbeseiten, dasoertliche, dastelefonbuch, 11880.

Vier Quellen statt einer, weil sie sich kaum überschneiden: gelbeseiten führt
Gewerbe mit Werbeeintrag, das Telefonbuch führt alles mit Anschluss, 11880
liegt dazwischen. Der Sammler wirft die Doppelten ohnehin heraus.
"""

import re
from urllib.parse import quote_plus

from . import basis, detail, karte
from .. import ratings
from .basis import Provider, registrieren, slug

# Karten heissen überall anders und werden alle paar Monate umbenannt. Statt
# je Portal einen Selektor zu pflegen, werden Kandidaten probiert.
_KARTEN_WAHL = ("li[class*=result]", "li[class*=hit]", "li[class*=entry]",
                "article", "div[class*=result]", "div[class*=hit]",
                "div[class*=entry]", "div[class*=treffer]", "li[class*=item]")

# Ein Element mit so viel Text ist keine Karte, sondern der Behälter drumherum.
_KARTE_MAX_TEXT = 2500


def _karten(soup, provider=None):
    """Die Trefferkarten einer Ergebnisseite — welcher Bauart auch immer.

    Nicht „der erste Selektor, der etwas findet": auf herold.at trifft
    `article` zuerst, liefert aber die Randspalten („Verwandte Branchen",
    „Bundesland") statt der Firmen. Deshalb wird gemessen — gewertet wird, wie
    viele Elemente eine Überschrift **und** ein Erkennungsmerkmal (Telefon,
    Adresse oder Link) tragen. Der Sieger wird gemerkt: das Messen kostet nur
    auf der ersten Seite.
    """
    gemerkt = getattr(provider, "_wahl", None) if provider is not None else None
    if gemerkt:
        gefunden = _tauglich(soup.select(gemerkt))
        if gefunden:
            return gefunden

    bester, beste_punkte = [], 0
    for wahl in _KARTEN_WAHL:
        gefunden = _tauglich(soup.select(wahl))
        if len(gefunden) < 3:
            continue
        punkte = sum(1 for x in gefunden if _sieht_nach_firma_aus(x, provider))
        if punkte > beste_punkte:
            bester, beste_punkte = gefunden, punkte
            if provider is not None:
                provider._wahl = wahl
    return bester


def _tauglich(elemente):
    """Behälter aussortieren: eine Karte beschreibt eine Firma, keine Liste."""
    return [x for x in elemente if len(x.get_text()) <= _KARTE_MAX_TEXT]


def _sieht_nach_firma_aus(el, provider=None):
    if not karte.name_lesen(el, provider):
        return False
    if el.find('a', href=re.compile(r'tel:|mailto:', re.I)):
        return True
    text = el.get_text(" ", strip=True)
    return (basis.extract_phone(text) != "-"
            or basis.extract_street_address(text) != "-")


class _VerzeichnisProvider(Provider):
    """Gemeinsamer Ablauf: Seite holen, Karten lesen, blättern.

    Unterklassen sagen nur, wie die URL je Seite aussieht — alles andere ist
    für alle vier gleich.
    """

    timeout = 12

    def url(self, auftrag, seite):
        raise NotImplementedError

    def url_ausweich(self, auftrag, seite):
        """Zweite Adresse, falls die erste ins Leere läuft.

        Manche Portale kennen nicht jede Kombination aus Ort und Branche als
        eigenen Pfad. Ohne Ausweg meldete der Provider dann „0 neue Firmen"
        und wäre für diese Stadt schlicht taub.
        """
        return None

    def suche(self, auftrag):
        grenze = auftrag.seiten_grenze(self.seiten)
        ausweich = False
        for seite in range(1, grenze + 1):
            if auftrag.stop or auftrag.sammler.voll():
                return
            ziel = (self.url_ausweich(auftrag, seite) if ausweich
                    else self.url(auftrag, seite))
            soup = auftrag.suppe(ziel, timeout=self.timeout) if ziel else None
            if soup is None and seite == 1 and not ausweich:
                ziel = self.url_ausweich(auftrag, 1)
                if ziel:
                    auftrag.log(f"{self.name}: kennt „{auftrag.ort}“ nicht direkt — "
                                f"weiche auf die übergeordnete Region aus.", "info")
                    ausweich = True
                    soup = auftrag.suppe(ziel, timeout=self.timeout)
            if soup is None:
                return
            karten = _karten(soup, self)
            if not karten:
                return
            roh = [x for x in (karte.lesen(k, self, self.name, self.basis_url)
                               for k in karten) if x]
            if not roh:
                return

            # Nur so viele Detailseiten holen, wie noch gebraucht werden — mit
            # etwas Reserve, weil der Sammler Doppelte verwirft.
            detail.nachschlagen(auftrag, self, roh, grenze=auftrag.sammler.rest() + 5)

            for treffer in roh:
                if auftrag.stop or auftrag.sammler.voll():
                    return
                yield treffer


@registrieren
class GelbeSeitenProvider(_VerzeichnisProvider):
    id = "gelbeseiten"
    name = "gelbeseiten.de"
    laender = ("DE",)
    rang = 10
    seiten = 3
    basis_url = "https://www.gelbeseiten.de"
    detail_muster = re.compile(r"/gsbiz/|/branchenbuch/")
    beschreibung = "Das grösste deutsche Branchenverzeichnis, mit Bewertungen."

    def bewertung(self, card):
        # gelbeseiten hat einen eigenen Bewertungsblock — eigener Leser.
        return ratings.from_gelbeseiten_article(card)

    def url(self, auftrag, seite):
        # Die Suche liegt auf einem Pfad, geblättert wird per Parameter.
        pfad = (f"{self.basis_url}/Suche/{quote_plus(auftrag.begriff)}"
                f"/{quote_plus(auftrag.ort)}")
        return pfad if seite == 1 else f"{pfad}?umkreis=-1&position={(seite - 1) * 20}"


@registrieren
class DasOertlicheProvider(_VerzeichnisProvider):
    """Das Örtliche.

    Blättert über `recFrom` in 25er-Schritten. Telefonnummern werden teils per
    Skript zusammengesetzt — greift der tel:-Link nicht, fängt `extract_phone`
    den Kartentext ab, und was dann noch fehlt, holt die Anreicherung.
    """

    id = "dasoertliche"
    name = "dasoertliche.de"
    laender = ("DE",)
    rang = 20
    seiten = 3
    basis_url = "https://www.dasoertliche.de"
    detail_muster = re.compile(r"/Themen/|/\?form_name=detail")
    beschreibung = "Deutsches Telefon- und Branchenbuch. Ergänzt Einträge ohne Werbeeintrag."

    def url(self, auftrag, seite):
        pfad = (f"{self.basis_url}/Controller?form_name=search_nat"
                f"&kw={quote_plus(auftrag.begriff)}&ci={quote_plus(auftrag.ort)}")
        return pfad if seite == 1 else f"{pfad}&recFrom={1 + 25 * (seite - 1)}"


@registrieren
class DasTelefonbuchProvider(_VerzeichnisProvider):
    """Das Telefonbuch — die härteste Bot-Abwehr der vier.

    Deshalb steht der Host in `lead_scraper.TAKT` mit 0,8 s statt 0,4 s, und
    deshalb ist dieser Provider der wahrscheinlichste Kandidat für die
    Sperr-Erkennung. Wird er abgewiesen, übernehmen die anderen drei.
    """

    id = "dastelefonbuch"
    name = "dastelefonbuch.de"
    laender = ("DE",)
    rang = 22
    seiten = 3
    basis_url = "https://www.dastelefonbuch.de"
    detail_muster = re.compile(r"/Detail/|/Firma/")
    beschreibung = "Deutsches Telefonbuch. Liefert oft die Homepage mit — reagiert empfindlich auf Tempo."

    def url(self, auftrag, seite):
        pfad = (f"{self.basis_url}/Suche/{quote_plus(auftrag.begriff)}"
                f"/{quote_plus(auftrag.ort)}")
        return pfad if seite == 1 else f"{pfad}/{seite}"


@registrieren
class Elf1880Provider(_VerzeichnisProvider):
    id = "elf1880"
    name = "11880.com"
    laender = ("DE",)
    rang = 24
    seiten = 3
    basis_url = "https://www.11880.com"
    detail_muster = re.compile(r"/branchenbuch/")
    beschreibung = "Deutsches Branchenverzeichnis mit Bewertungen."

    def url(self, auftrag, seite):
        pfad = (f"{self.basis_url}/suche/{slug(auftrag.begriff)}"
                f"/{slug(auftrag.ort)}")
        return pfad if seite == 1 else f"{pfad}?page={seite}"
