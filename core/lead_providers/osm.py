"""OpenStreetMap über die Overpass-API — die einzige weltweite Quelle.

Zwei Dinge unterscheiden sie von allen anderen Providern:

  * Sie liefert **strukturierte Felder** statt geparstem HTML. Telefon, E-Mail,
    Webseite und Adresse stehen als Tags da; nichts muss aus Fliesstext geraten
    werden.
  * Sie gilt für jedes Land. Bis hierher hatten „International" und Österreich
    gar kein Verzeichnis.

Dafür ist sie ein Gemeingut mit Grenzen. Die Auslegung des Fair Use hier:
höchstens zwei Abfragen je Suche, nie aus Threads, drei Sekunden Mindestabstand
(steht in `lead_scraper.TAKT`), harte Deckel in der Abfrage selbst, und ein
eigener User-Agent. Antwortet eine Instanz nicht, wird die nächste probiert —
die Hauptinstanz liefert regelmässig 504.

Lizenz: die Daten stehen unter ODbL. Jeder Treffer trägt deshalb
`source = "OpenStreetMap"`, und Report wie Export nennen die Quelle.
"""

import re

from . import basis, osm_tags
from .basis import Provider, Rohtreffer, registrieren
from .geo import ort_aufloesen
from ..version import APP_NAME, APP_VERSION

QUELLE = "OpenStreetMap"

# Die OSM-Dienste erwarten eine ehrliche Kennung statt einer Browser-Maske —
# bei Nominatim steht es in den Nutzungsbedingungen, und Overpass antwortet
# auf den Browser-User-Agent aus dem Medien-Scraper schlicht mit „406 Not
# Acceptable". Diese Kopfzeile gehört also nicht zur Höflichkeit, sie ist die
# Eintrittskarte.
KOPFZEILEN = {
    "User-Agent": f"{APP_NAME.replace(' ', '')}/{APP_VERSION} (Lead-Recherche)",
    "Accept": "application/json",
}

# Antwortet eine Instanz nicht, übernimmt die nächste.
SPIEGEL = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

MAX_TREFFER = 200       # harter Deckel in der Abfrage selbst

# Zeitbudget. Die Hauptinstanz braucht für eine Stadtabfrage gemessene 15–25
# Sekunden und bekommt deshalb Luft; die Ausweichinstanzen sind ein Versuch
# wert, aber keine Geduld — sie stehen erfahrungsgemäss oft still. Ohne diese
# Trennung kostete ein schlechter Tag dreizehn Minuten für einen einzigen
# Provider, weil grosszügige Fristen mit Spiegeln und Wiederholungen
# multipliziert werden.
TIMEOUT_HAUPT = 45
TIMEOUT_SPIEGEL = 20

# Tag → Lead-Feld. Reihenfolge ist Rangfolge: der erste vorhandene gewinnt.
NAME_TAGS = ("name", "operator", "brand")
TEL_TAGS = ("phone", "contact:phone", "telephone", "contact:mobile", "mobile")
MAIL_TAGS = ("email", "contact:email")
WEB_TAGS = ("website", "contact:website", "url", "contact:url")


@registrieren
class OverpassProvider(Provider):
    id = "osm"
    name = QUELLE
    laender = ("*",)
    rang = 60
    # OSM kennt sehr viele Betriebe, aber nur bei wenigen steht eine
    # Telefonnummer oder Webseite dabei. Ohne diesen Anteil füllte es das
    # ganze Kontingent mit Namen ohne Kontaktdaten und verdrängte die
    # Websuche, die immerhin eine Firmenseite liefert. Der Überhang geht in
    # die Reserve und wird am Ende nachgereicht.
    anteil = 0.6
    beschreibung = ("Weltweite Kartendaten. Liefert Telefon, E-Mail und Webseite "
                    "strukturiert — dafür nie eine Bewertung. Quelle: ODbL.")

    def suche(self, auftrag):
        bbox = ort_aufloesen(auftrag, auftrag.ort, auftrag.land)
        if not bbox:
            return
        rechteck = "%.5f,%.5f,%.5f,%.5f" % bbox

        tags = osm_tags.tags_fuer(auftrag.begriff, basis.falte)
        # Bewusst genau **eine** Abfrage: eine Stadtabfrage kostet auf dem
        # Server zwanzig Sekunden, und eine zweite auf Verdacht verdoppelte
        # das. Passt ein Branchenwort, ist die Kategorie die bessere Frage;
        # sonst wird nach dem Namen gefiltert.
        abfrage = self._nach_tags(tags, rechteck) if tags \
            else self._nach_namen(auftrag.begriff, rechteck)
        if not abfrage:
            return

        elemente = self._abfragen(auftrag, abfrage)
        if not elemente:
            auftrag.log("OpenStreetMap: keine passenden Einträge.", "info")
            return

        auftrag.log(f"OpenStreetMap: {len(elemente)} Einträge im Kartenausschnitt.", "info")
        for element in elemente:
            if auftrag.stop or auftrag.sammler.voll():
                return
            roh = self._lesen(element)
            if roh:
                yield roh

    # -- Abfragen --------------------------------------------------------

    # Der Zeitdeckel in der Abfrage liegt knapp unter unserem eigenen: läuft
    # der Server ab, antwortet er mit einer Fehlermeldung — das ist eine
    # brauchbare Auskunft. Läuft stattdessen unsere Frist ab, brechen wir die
    # Verbindung ab und der Server hat umsonst gearbeitet.
    @staticmethod
    def _nach_tags(tags, rechteck):
        zeilen = []
        for tag in tags:
            schluessel, _, wert = tag.partition("=")
            zeilen.append(f'  nwr["{schluessel}"="{wert}"]({rechteck});')
        return (f"[out:json][timeout:{TIMEOUT_HAUPT - 5}];\n(\n" + "\n".join(zeilen)
                + f"\n);\nout tags center {MAX_TREFFER};")

    @staticmethod
    def _nach_namen(begriff, rechteck):
        """Rückfall: nach dem Namen filtern statt nach der Kategorie.

        Kostet mehr auf dem Server, deshalb nur die fünf Schlüssel, unter
        denen Gewerbe überhaupt erfasst wird.
        """
        muster = re.sub(r'[^\w äöüÄÖÜßéèàç-]', "", begriff or "").strip()[:40]
        if not muster:
            return None
        zeilen = [f'  nwr["{s}"]["name"~"{muster}",i]({rechteck});'
                  for s in osm_tags.RUECKFALL_SCHLUESSEL]
        return (f"[out:json][timeout:{TIMEOUT_HAUPT - 5}];\n(\n" + "\n".join(zeilen)
                + f"\n);\nout tags center {MAX_TREFFER};")

    def _abfragen(self, auftrag, abfrage):
        """Die Instanzen der Reihe nach — die erste, die antwortet, gewinnt.

        Jede Absage wird einzeln gemeldet. Nur den letzten Fehler zu zeigen
        wäre irreführend: „Zeitüberschreitung" liest sich wie ein langsamer
        Dienst, dabei kann die Hauptinstanz uns längst mit 429 abgewiesen
        haben — und das ist ein ganz anderes Problem.
        """
        gruende = []
        for nummer, spiegel in enumerate(SPIEGEL):
            if auftrag.stop:
                return []
            kurz = spiegel.split("//")[-1].split("/")[0]
            frist = TIMEOUT_HAUPT if nummer == 0 else TIMEOUT_SPIEGEL
            try:
                # versuche=1: eine überlastete Instanz beantwortet auch den
                # zweiten Anlauf nicht — der nächste Spiegel schon.
                res = auftrag.scraper.anfrage("POST", spiegel, data={"data": abfrage},
                                              timeout=frist, versuche=1,
                                              headers=KOPFZEILEN)
                if res.status_code != 200:
                    gruende.append(f"{kurz}: HTTP {res.status_code}")
                    continue
                return res.json().get("elements") or []
            except basis.SperrErkannt as e:
                # Eine abweisende Instanz beendet nicht den Provider — die
                # nächste hat ein eigenes Kontingent.
                gruende.append(f"{kurz}: {e}")
            except Exception as e:
                gruende.append(f"{kurz}: {type(e).__name__}")
        if gruende:
            auftrag.log("OpenStreetMap nicht erreichbar — " + " · ".join(gruende),
                        "warning")
        return []

    # -- Tag → Feld ------------------------------------------------------

    def _lesen(self, element):
        tags = element.get("tags") or {}
        name = _erster(tags, NAME_TAGS)
        if not name:
            return None

        telefon = basis.pruefe_nummer(_erster(tags, TEL_TAGS)) or "-"

        email = (_erster(tags, MAIL_TAGS) or "").strip().lower()
        if not email or "@" not in email or any(x in email for x in basis.BAD_EMAIL_HOSTS):
            email = "-"

        webseite = (_erster(tags, WEB_TAGS) or "").strip()
        if webseite and not webseite.startswith("http"):
            webseite = "https://" + webseite
        if not basis.ist_firmenwebseite(webseite):
            webseite = "-"

        mitte = element.get("center") or element
        lat, lon = mitte.get("lat"), mitte.get("lon")

        return Rohtreffer(
            name=name,
            telefon=telefon,
            email=email,
            webseite=webseite,
            adresse=_adresse(tags),
            # OSM kennt keine Bewertungen — und es wird nichts erfunden.
            bewertung=None,
            quelle=QUELLE,
            lat=lat, lon=lon,
        )


def _erster(tags, schluessel):
    for s in schluessel:
        wert = (tags.get(s) or "").strip()
        if wert:
            # „+41 44 123 45 67;+41 44 123 45 68" — mehrere Werte trennt OSM
            # mit Semikolon; der erste ist der Haupteintrag.
            return wert.split(";")[0].strip()
    return ""


def _adresse(tags):
    """„Bahnhofstrasse 1, 8001 Zürich" — lückentolerant zusammengesetzt."""
    strasse = " ".join(x for x in (tags.get("addr:street"),
                                   tags.get("addr:housenumber")) if x).strip()
    ort = " ".join(x for x in (tags.get("addr:postcode"),
                               tags.get("addr:city") or tags.get("addr:town")
                               or tags.get("addr:village")) if x).strip()
    teile = [x for x in (strasse, ort) if x]
    return ", ".join(teile) if teile else "-"
