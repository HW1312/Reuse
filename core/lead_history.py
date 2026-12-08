"""Suchverlauf der Lead-Recherche — gespeicherte Suchen samt Ergebnis.

Jede abgeschlossene Suche landet als eigene JSON-Datei im Ordner `suchen`.
Eigene Datei je Suche, nicht eine grosse Sammeldatei: so kostet das Anzeigen
der Liste nur das Lesen der kleinen Kopfzeilen, und eine kaputte Datei reisst
nicht den ganzen Verlauf mit.

Der Verlauf hat zwei Zwecke:
  * eine frühere Suche wieder laden, ohne erneut zu scrapen
  * sehen, dass man dieselbe Branche am selben Ort schon einmal gesucht hat
"""

import json
import re
import time

from .paths import data_dir

VERLAUF_MAX = 60          # ältere Suchen werden verworfen
_DATEI_RE = re.compile(r"^\d{8}-\d{6}-[a-z0-9]{4}\.json$")


def verlauf_dir():
    ordner = data_dir() / "suchen"
    ordner.mkdir(parents=True, exist_ok=True)
    return ordner


def _schluessel(query, location, country):
    """Vergleichsform, damit „Zahnarzt / Zürich" und „zahnarzt/zuerich" gleich sind."""
    roh = f"{query}|{location}|{country}".lower()
    roh = roh.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))
    return re.sub(r"[^a-z0-9|]", "", roh)


def speichern(query, location, country, leads, dauer=None):
    """Eine abgeschlossene Suche ablegen und den Kopfsatz zurückgeben."""
    if not leads:
        return None
    jetzt = time.time()
    lokal = time.localtime(jetzt)
    name = time.strftime("%Y%m%d-%H%M%S", lokal) + "-%04x.json" % (int(jetzt * 1000) & 0xFFFF)
    kopf = {
        "id": name[:-5],
        "zeit": jetzt,
        "query": query,
        "location": location,
        "country": country,
        "anzahl": len(leads),
        "mit_telefon": sum(1 for x in leads if x.get("phone", "-") != "-"),
        "mit_email": sum(1 for x in leads if x.get("email", "-") != "-"),
        "mit_bewertung": sum(1 for x in leads if x.get("rating") is not None),
        "mit_social": sum(1 for x in leads if x.get("social_links")),
        "mit_person": sum(1 for x in leads if (x.get("contact_person") or "-") != "-"),
        "score_schnitt": (round(sum(int(x.get("score") or 0) for x in leads) / len(leads))
                          if leads else 0),
        "dauer": round(dauer, 1) if dauer else None,
        "schluessel": _schluessel(query, location, country),
    }
    try:
        (verlauf_dir() / name).write_text(
            json.dumps({"kopf": kopf, "leads": leads}, ensure_ascii=False, indent=1),
            encoding="utf-8")
    except OSError:
        return None
    _aufraeumen()
    return kopf


def liste():
    """Alle Kopfsätze, neueste zuerst — sortiert nach dem angezeigten Zeitpunkt."""
    eintraege = []
    try:
        dateien = list(verlauf_dir().glob("*.json"))
    except OSError:
        return []
    for pfad in dateien:
        if not _DATEI_RE.match(pfad.name):
            continue
        try:
            kopf = json.loads(pfad.read_text(encoding="utf-8")).get("kopf")
        except (OSError, ValueError):
            continue
        if isinstance(kopf, dict) and kopf.get("query"):
            kopf.setdefault("id", pfad.stem)
            eintraege.append(kopf)
    # Nach „zeit" und nicht nach dem Dateinamen: angezeigt wird die Zeit, also
    # muss auch danach sortiert werden.
    eintraege.sort(key=lambda k: k.get("zeit") or 0, reverse=True)
    return eintraege


def laden(eintrag_id):
    """Die Leads einer gespeicherten Suche — oder None.

    Hier werden fehlende Felder aufgefüllt. Das ist die einzige Lesetür des
    Verlaufs, also die richtige Stelle: eine Suche von vor dem Umbau kennt
    weder `score` noch `web_status`, und Oberfläche wie MCP-Schnittstelle
    dürfen darüber nicht stolpern. Bewertet wird dabei ehrlich — ein alter
    Lead hat `web_status = "-"`, und über ungeprüfte Technik wird nichts
    behauptet.
    """
    pfad = verlauf_dir() / f"{eintrag_id}.json"
    try:
        daten = json.loads(pfad.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    leads = daten.get("leads")
    if not isinstance(leads, list):
        return None

    from . import lead_enrich, lead_score
    for lead in leads:
        if not isinstance(lead, dict):
            continue
        lead.setdefault("source", "-")
        lead_enrich.vervollstaendigen(lead)
        lead_score.vervollstaendigen(lead)
    return leads


def loeschen(eintrag_id):
    try:
        (verlauf_dir() / f"{eintrag_id}.json").unlink()
        return True
    except OSError:
        return False


def alles_loeschen():
    anzahl = 0
    for pfad in verlauf_dir().glob("*.json"):
        if _DATEI_RE.match(pfad.name):
            try:
                pfad.unlink()
                anzahl += 1
            except OSError:
                pass
    return anzahl


def firmen_kennungen(lead):
    """Kennungen, an denen sich eine Firma wiedererkennen lässt.

    Nur der Name reicht nicht: „Müller AG", „Müller AG " und
    „Maler Müller AG" wären drei verschiedene Firmen. Deshalb zählen auch
    Telefonnummer und Domain — stimmt eines davon überein, ist es dieselbe.
    """
    kennungen = set()
    name = re.sub(r"[^a-z0-9]", "", (lead.get("name") or "").lower()
                  .translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})))
    if len(name) >= 4:
        kennungen.add("n:" + name)

    ziffern = re.sub(r"\D", "", lead.get("phone") or "")
    if len(ziffern) >= 9:
        # Landesvorwahl weg, damit +41 44 … und 044 … gleich sind.
        kennungen.add("t:" + ziffern[-9:])

    web = (lead.get("website") or "").lower()
    treffer = re.match(r"https?://(?:www\.)?([^/:]+)", web)
    if treffer:
        kennungen.add("w:" + treffer.group(1))

    mail = (lead.get("email") or "").strip().lower()
    if "@" in mail and not mail.startswith("-"):
        kennungen.add("m:" + mail)
    return kennungen


def bekannte_firmen(query, location, country):
    """Alle Firmenkennungen aus früheren Durchgängen derselben Suche.

    Damit lässt sich eine Wiederholung auf das beschränken, was noch nicht
    im Verlauf steht — statt dieselben Firmen erneut aufzulisten.
    """
    gesucht = _schluessel(query, location, country)
    bekannt = set()
    for kopf in liste():
        if kopf.get("schluessel") != gesucht:
            continue
        for lead in laden(kopf.get("id")) or []:
            bekannt |= firmen_kennungen(lead)
    return bekannt


def frueher_gesucht(query, location, country):
    """Kopfsatz der letzten gleichen Suche — sonst None.

    Damit kann die Oberfläche vor einer doppelten Recherche warnen, statt
    dieselben Firmen ein zweites Mal aus dem Netz zu holen.
    """
    gesucht = _schluessel(query, location, country)
    for kopf in liste():
        if kopf.get("schluessel") == gesucht:
            return kopf
    return None


def _aufraeumen():
    try:
        dateien = sorted((p for p in verlauf_dir().glob("*.json") if _DATEI_RE.match(p.name)),
                         reverse=True)
    except OSError:
        return
    for pfad in dateien[VERLAUF_MAX:]:
        try:
            pfad.unlink()
        except OSError:
            pass
