"""Leads bewerten — nachvollziehbar, nicht geschätzt.

Ein Score ist nur so viel wert wie seine Begründung. Deshalb trägt jeder Lead
neben der Zahl eine Liste von Zeilen wie „+20 nicht mobiltauglich (kein
Viewport-Meta)". Wer die Zahl anzweifelt, sieht sofort, woher sie kommt — und
kann das Gewicht in den Einstellungen ändern.

Zwei Profile, weil „guter Lead" zwei verschiedene Dinge heissen kann:

  * **akquise_web** — für die Akquise von Webdesign. Eine Firma *ohne* oder
    mit veralteter Webseite ist hier der heisse Lead.
  * **kontaktdaten** — für allgemeine Kaltakquise. Hier zählt, wie
    vollständig die Kontaktdaten sind; eine fehlende Webseite ist ein Mangel.

Gerechnet wird die rohe Punktsumme mit hartem Deckel bei 100, ohne Normierung.
Nur so bedeutet „+20" in der Begründung dieselbe 20, die in den Einstellungen
steht. Auch die Deckelung erscheint als eigene Zeile, statt still zu wirken.
"""

import time

PROFILE = {
    "akquise_web": "Webdesign-Akquise (schlechte Website = heisser Lead)",
    "kontaktdaten": "Kaltakquise (vollständige Kontaktdaten zählen)",
}
INDEX = {"akquise_web": 0, "kontaktdaten": 1}
STANDARD_PROFIL = "akquise_web"

# signal -> (punkte akquise_web, punkte kontaktdaten, begründungstext)
SIGNALE = {
    # Was erreichbar macht
    "hat_email":          (5, 25, "E-Mail vorhanden"),
    "email_firmendomain": (3, 8, "E-Mail auf eigener Domain"),
    "hat_telefon":        (5, 20, "Telefon vorhanden"),
    "hat_adresse":        (2, 10, "Adresse vollständig"),
    "hat_person":         (5, 12, "Ansprechpartner belegt ({rolle})"),
    "hat_social":         (3, 5, "{anzahl} Social-Media-Profil(e)"),
    "gute_bewertung":     (0, 5, "belegte Bewertung ab 4,0"),

    # Was den Webdesign-Bedarf zeigt
    "keine_website":      (30, -10, "keine Website gefunden"),
    "website_tot":        (25, -5, "Website nicht erreichbar"),
    "kein_https":         (15, 0, "kein HTTPS"),
    "kein_viewport":      (20, 0, "nicht mobiltauglich (kein Viewport-Meta)"),
    "veraltet":           (15, 0, "Copyright {jahr} — {alter} Jahre alt"),
    "baukasten":          (10, 0, "Baukasten-System ({cms})"),
    "langsam":            (8, 0, "Startseite langsam ({ms} ms)"),
    "riesig":             (5, 0, "Startseite sehr gross ({kb} KB)"),
    "website_modern":     (-15, 0, "Website technisch aktuell"),
}

LEER = {"score": 0, "score_profil": "", "score_gruende": []}

# Baukästen sind ohne Ausnahme responsiv. Ein fehlendes Viewport-Meta wäre
# dort ein Messfehler und kein Mangel — deshalb wird das Signal unterdrückt.
BAUKAESTEN = ("wix", "jimdo", "squarespace", "weebly", "godaddy", "webnode",
              "site123", "strato", "1&1 ionos")

LANGSAM_MS = 2500
RIESIG_KB = 2000
ALT_AB_JAHREN = 3


def vervollstaendigen(lead):
    for feld, wert in LEER.items():
        if feld not in lead:
            lead[feld] = list(wert) if isinstance(wert, list) else wert
    return lead


def punkte(signal, profil, gewichte=None):
    """Gewicht eines Signals — eigene Einstellung schlägt Voreinstellung."""
    if gewichte:
        eigen = gewichte.get(f"{profil}.{signal}")
        if eigen is not None:
            try:
                return int(eigen)
            except (TypeError, ValueError):
                pass
    werte = SIGNALE.get(signal)
    if not werte:
        return 0
    return werte[INDEX.get(profil, 0)]


def bewerten(lead, profil=STANDARD_PROFIL, gewichte=None, jahr=None):
    """Setzt score, score_profil und score_gruende — und gibt den Score zurück."""
    if profil not in INDEX:
        profil = STANDARD_PROFIL
    treffer = signale_sammeln(lead, jahr or time.localtime().tm_year)

    roh, gruende = 0, []
    for signal, werte in treffer:
        wert = punkte(signal, profil, gewichte)
        if not wert:
            continue
        roh += wert
        gruende.append({"signal": signal, "punkte": wert,
                        "text": SIGNALE[signal][2].format(**werte)})
    gruende.sort(key=lambda g: -abs(g["punkte"]))

    if roh > 100:
        # Die Deckelung wird ausgewiesen statt still angewandt: sonst sähen
        # zwei sehr unterschiedliche Leads beide nach „100" aus, ohne dass die
        # Begründung das erklärt.
        gruende.append({"signal": "deckel", "punkte": 100 - roh,
                        "text": f"gedeckelt bei 100 (roh: {roh})"})

    lead["score"] = max(0, min(100, roh))
    lead["score_profil"] = profil
    lead["score_gruende"] = gruende
    return lead["score"]


def signale_sammeln(lead, jahr):
    """Welche Signale ein Lead auslöst — ohne Gewichtung.

    Die Trennung von Signal und Gewicht ist der Grund, warum ein Profilwechsel
    keinen einzigen Abruf kostet: die Rohdaten liegen im Lead, nur die
    Umrechnung ändert sich.
    """
    treffer = []

    def da(feld):
        return (lead.get(feld) or "-") not in ("-", "", None)

    if da("email"):
        treffer.append(("hat_email", {}))
    if lead.get("email_eigen"):
        treffer.append(("email_firmendomain", {}))
    if da("phone"):
        treffer.append(("hat_telefon", {}))
    if da("address"):
        treffer.append(("hat_adresse", {}))
    if da("contact_person"):
        treffer.append(("hat_person", {"rolle": lead.get("contact_role") or "belegt"}))
    if lead.get("social_links"):
        treffer.append(("hat_social", {"anzahl": len(lead["social_links"])}))
    try:
        if float(lead.get("rating") or 0) >= 4.0:
            treffer.append(("gute_bewertung", {}))
    except (TypeError, ValueError):
        pass

    if not da("website"):
        treffer.append(("keine_website", {}))
        return treffer

    status = lead.get("web_status") or "-"
    if status == "fehler":
        treffer.append(("website_tot", {}))
        return treffer
    if status != "ok":
        # Nicht geprüft heisst: über die Technik wird nichts behauptet — weder
        # gut noch schlecht. Ein Lead aus einer alten gespeicherten Suche
        # bekommt so einen ehrlichen Kontaktdaten-Score statt einer Erfindung.
        return treffer

    cms = (lead.get("web_cms") or "-").lower()
    baukasten = any(x in cms for x in BAUKAESTEN)

    if lead.get("web_https") is False:
        treffer.append(("kein_https", {}))
    if lead.get("web_mobil") is False and not baukasten:
        treffer.append(("kein_viewport", {}))
    if baukasten:
        treffer.append(("baukasten", {"cms": lead.get("web_cms")}))

    copyright_jahr = lead.get("web_jahr")
    alt = False
    if copyright_jahr:
        try:
            alter = jahr - int(copyright_jahr)
            if alter >= ALT_AB_JAHREN:
                alt = True
                treffer.append(("veraltet", {"jahr": copyright_jahr, "alter": alter}))
        except (TypeError, ValueError):
            copyright_jahr = None

    if (lead.get("web_ms") or 0) >= LANGSAM_MS:
        treffer.append(("langsam", {"ms": lead["web_ms"]}))
    if (lead.get("web_kb") or 0) >= RIESIG_KB:
        treffer.append(("riesig", {"kb": lead["web_kb"]}))

    # „Modern" ist bewusst eine Und-Verknüpfung und kein Punktabzug für jedes
    # fehlende Problem: ein aktuelles Copyright-Jahr allein sagt wenig, weil es
    # oft automatisch gesetzt wird.
    if (lead.get("web_https") and lead.get("web_mobil") and not alt
            and not baukasten and (lead.get("web_ms") or 0) < LANGSAM_MS):
        treffer.append(("website_modern", {}))
    return treffer


def zusammenfassen(gruende, hoechstens=5):
    """Die wichtigsten Begründungszeilen als Text — für Tooltip und Report."""
    zeilen = [f"{g['punkte']:+d}  {g['text']}" for g in (gruende or [])[:hoechstens]]
    return "\n".join(zeilen) or "noch nicht bewertet"
