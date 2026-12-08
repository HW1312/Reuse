"""Google Places API (New) als Lead-Quelle.

Die mit Abstand vollständigste Quelle, besonders ausserhalb des DACH-Raums —
und die einzige, die einen Schlüssel und ein Abrechnungskonto verlangt.
Deshalb ist sie standardmässig aus und läuft ohne hinterlegten Schlüssel gar
nicht erst an.

Zwei Dinge, die man beim Einschalten wissen sollte:

  * **Es kostet.** Ein Abruf liefert bis zu 20 Betriebe. Die Feldauswahl
    unten (Website, Telefon, Bewertung) fällt in die Enterprise-Stufe; die
    hat ein kleineres Freikontingent als die günstigeren Stufen. Deshalb
    zählt dieser Provider seine Abrufe und schreibt sie ins Protokoll —
    stille Kosten sind schlechte Kosten.
  * **Der Zugriff ist nicht anonym.** Jeder Aufruf hängt am Schlüssel und ist
    dem Cloud-Projekt zugeordnet. Anders als bei den Verzeichnissen hilft
    hier kein Proxy: nicht die IP-Adresse weist uns aus, sondern der
    Schlüssel. Ein Rotieren wäre wirkungslos, deshalb unterbleibt es.
"""

from . import basis
from .basis import Provider, Rohtreffer, registrieren
from .. import ratings

ENDPUNKT = "https://places.googleapis.com/v1/places:searchText"

# Welche Felder geholt werden, entscheidet über den Preis: abgerechnet wird
# nach der höchsten Stufe, die in der Auswahl vorkommt. `websiteUri`,
# `nationalPhoneNumber` und `rating` liegen alle in der Enterprise-Stufe —
# wer sie weglässt, landet in Pro und zahlt weniger. Ohne Website und Telefon
# wäre die Quelle für eine Lead-Suche allerdings wertlos.
FELDER = ",".join((
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.location",
    "places.websiteUri",
    "places.nationalPhoneNumber",
    "places.internationalPhoneNumber",
    "places.rating",
    "places.userRatingCount",
    "nextPageToken",
))

SEITE_MAX = 20          # mehr gibt die Schnittstelle je Abruf nicht her


@registrieren
class GooglePlacesProvider(Provider):
    id = "google_places"
    name = "Google Places"
    laender = ("*",)
    # Vor OpenStreetMap, hinter den nationalen Verzeichnissen: wer dafür
    # bezahlt, will die Treffer auch sehen — aber die kostenlosen Quellen
    # zuerst abzugrasen spart bare Münze.
    rang = 40
    seiten = 3
    standard = False
    beschreibung = ("Kostenpflichtig, braucht einen API-Schlüssel. Sehr gute "
                    "Abdeckung weltweit, mit Bewertung und Telefonnummer. "
                    "Ein Abruf liefert bis zu 20 Betriebe.")

    def anwendbar(self, auftrag):
        """Ohne Schlüssel gar nicht erst antreten.

        Ein Abruf ohne Schlüssel wäre ein sicherer Fehlschlag — und eine
        Warnzeile im Protokoll bei jeder Suche, die niemand braucht.
        """
        return bool(self._schluessel(auftrag))

    @staticmethod
    def _schluessel(auftrag):
        return (auftrag.einstellungen.get("google_places_key") or "").strip()

    def suche(self, auftrag):
        kopf = {
            "X-Goog-Api-Key": self._schluessel(auftrag),
            "X-Goog-FieldMask": FELDER,
            "Content-Type": "application/json",
        }
        anfrage = {
            "textQuery": f"{auftrag.query} {auftrag.ort} {auftrag.land_name}".strip(),
            "pageSize": SEITE_MAX,
        }
        if auftrag.land and auftrag.land != "GLOBAL":
            anfrage["regionCode"] = auftrag.land

        grenze = auftrag.seiten_grenze(self.seiten)
        abrufe = 0
        for seite in range(grenze):
            if auftrag.stop or auftrag.sammler.voll():
                break
            try:
                # Kein Proxy: hier weist uns der Schlüssel aus, nicht die
                # IP-Adresse. Ein Wechsel des Ausgangs brächte nichts und
                # würde nur die Rotation der anderen Quellen durcheinander
                # bringen.
                res = auftrag.scraper.anfrage("POST", ENDPUNKT, json=anfrage,
                                              headers=kopf, timeout=20,
                                              versuche=2, ohne_proxy=True)
            except basis.SperrErkannt:
                raise
            except Exception as e:
                auftrag.log(f"Google Places: {e}", "warning")
                break

            if res.status_code != 200:
                # Abgelehnte Anfragen werden nicht abgerechnet — sie gehören
                # deshalb auch nicht in die Kostenzeile.
                auftrag.log(f"Google Places: {self._fehlertext(res)}", "warning")
                break
            abrufe += 1

            daten = res.json()
            for eintrag in daten.get("places") or []:
                if auftrag.stop or auftrag.sammler.voll():
                    break
                roh = self._lesen(eintrag)
                if roh:
                    yield roh

            weiter = daten.get("nextPageToken")
            if not weiter:
                break
            anfrage["pageToken"] = weiter

        if abrufe:
            auftrag.log(f"Google Places: {abrufe} kostenpflichtige Abfragen "
                        f"(je bis {SEITE_MAX} Betriebe).", "info")

    @staticmethod
    def _fehlertext(res):
        """Aus der Antwort eine Zeile machen, mit der man etwas anfangen kann."""
        try:
            fehler = (res.json().get("error") or {}).get("message") or ""
        except Exception:
            fehler = ""
        if res.status_code in (401, 403):
            return (f"Schlüssel abgelehnt ({res.status_code}). Prüfe in der Google "
                    f"Cloud Console, ob die Places API aktiviert und ein "
                    f"Abrechnungskonto hinterlegt ist. {fehler}".strip())
        if res.status_code == 400:
            return f"Anfrage abgelehnt (400). {fehler}".strip()
        return f"HTTP {res.status_code}. {fehler}".strip()

    def _lesen(self, eintrag):
        name = ((eintrag.get("displayName") or {}).get("text") or "").strip()
        if not name:
            return None

        telefon = basis.pruefe_nummer(
            eintrag.get("nationalPhoneNumber")
            or eintrag.get("internationalPhoneNumber")) or "-"

        webseite = (eintrag.get("websiteUri") or "").strip()
        if not basis.ist_firmenwebseite(webseite):
            webseite = "-"

        # Bewertung nur, wenn sie tatsächlich mitkommt — geraten wird nichts.
        bewertung = None
        wert = eintrag.get("rating")
        if wert:
            bewertung = ratings.Rating(round(float(wert), 2),
                                       eintrag.get("userRatingCount"),
                                       self.name)

        ort = eintrag.get("location") or {}
        return Rohtreffer(
            name=name,
            telefon=telefon,
            webseite=webseite,
            adresse=(eintrag.get("formattedAddress") or "-").strip() or "-",
            bewertung=bewertung,
            quelle=self.name,
            lat=ort.get("latitude"),
            lon=ort.get("longitude"),
        )
