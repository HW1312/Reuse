"""Österreichische Verzeichnisse: herold.at.

Bis hierher hatte Österreich als einziges Land mit eigenem Städte- und
Branchenpreset gar kein Verzeichnis — `scrape_leads` verzweigte nur auf CH und
DE, alles andere fiel auf die Websuche zurück. Das war die grösste Lücke.
"""

import re

from . import de
from .basis import falte, registrieren, slug

# herold gliedert nach Bundesland, und nicht jede Stadt hat für jede Branche
# einen eigenen Pfad: „/graz/zahnarzt/" gibt es nicht, „/steiermark/zahnarzt/"
# schon. Diese Tabelle ist der Ausweg — reine Daten, wie die Branchentabelle
# von OpenStreetMap. Wien, Salzburg und Vorarlberg tragen ihren Landesnamen
# selbst und brauchen keinen Eintrag.
BUNDESLAND = {}
for _land, _orte in {
    "wien": ("wien",),
    "niederoesterreich": ("st polten", "sankt polten", "wiener neustadt", "krems",
                          "baden", "amstetten", "moedling", "modling", "tulln",
                          "klosterneuburg", "schwechat", "stockerau"),
    "oberoesterreich": ("linz", "wels", "steyr", "leonding", "traun", "braunau",
                        "ried", "vocklabruck", "gmunden"),
    "steiermark": ("graz", "leoben", "kapfenberg", "bruck an der mur", "weiz",
                   "knittelfeld", "deutschlandsberg"),
    "tirol": ("innsbruck", "kufstein", "telfs", "hall in tirol", "schwaz",
              "worgl", "lienz", "kitzbuhel"),
    "kaernten": ("klagenfurt", "villach", "wolfsberg", "spittal", "feldkirchen",
                 "st veit", "sankt veit"),
    "salzburg": ("salzburg", "hallein", "saalfelden", "wals", "zell am see"),
    "vorarlberg": ("dornbirn", "bregenz", "feldkirch", "bludenz", "hohenems",
                   "lustenau", "hard", "rankweil"),
    "burgenland": ("eisenstadt", "neusiedl", "oberwart", "mattersburg"),
}.items():
    for _ort in _orte:
        BUNDESLAND[falte(_ort)] = _land


@registrieren
class HeroldProvider(de._VerzeichnisProvider):
    """herold.at — die österreichischen Gelben Seiten.

    Pfad-URLs mit Slugs. Trifft der Slug nicht, antwortet die Seite mit 404;
    das kostet einen Abruf und sonst nichts, der nächste Provider übernimmt.
    """

    id = "herold"
    name = "herold.at"
    laender = ("AT",)
    rang = 10
    seiten = 4
    basis_url = "https://www.herold.at"
    # Listen liegen unter /gelbe-seiten/{ort}/{branche}/, ein einzelner
    # Eintrag eine Ebene tiefer.
    detail_muster = re.compile(r"/gelbe-seiten/[^/]+/[^/]+/[^/]+/?$")
    beschreibung = "Österreichisches Branchenverzeichnis mit Adresse, Telefon und Bewertung."

    def url(self, auftrag, seite):
        return self._pfad(slug(auftrag.ort), auftrag, seite)

    def url_ausweich(self, auftrag, seite):
        land = BUNDESLAND.get(falte(auftrag.ort))
        return self._pfad(land, auftrag, seite) if land else None

    def _pfad(self, ort, auftrag, seite):
        pfad = f"{self.basis_url}/gelbe-seiten/{ort}/{slug(auftrag.begriff)}/"
        return pfad if seite == 1 else f"{pfad}seite/{seite}/"
