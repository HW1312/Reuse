"""Zwischenspeicher für die Firmen-Anreicherung.

Gebaut nach dem Muster von `core/media_cache.py` — atomar geschrieben, im
Hintergrund, versioniert, gedeckelt, mit Altersverfall.

Zwei Unterschiede zum Vorbild, beide mit Grund:

  * **Zwei Fristen statt einer.** Kontaktdaten (E-Mail, Telefon, Person,
    Social) halten vierzehn Tage, Technikdaten (Ladezeit, Grösse, CMS) nur
    sieben. Eine veraltete Mailadresse ist ein Fehler im Ergebnis — der Nutzer
    schreibt ins Leere. Eine veraltete Ladezeit ist nur ungenau. Beim Lesen
    fällt deshalb nur der abgelaufene Block weg, nicht der ganze Eintrag.
  * **Mehrere Schreiber.** Beim MediaCache schreibt nur der Scan-Thread; hier
    arbeiten mehrere Anreicherer gleichzeitig. Die Zuweisung ist deshalb
    verriegelt.

Bewusst **nicht** gespeichert werden Score und Begründungen: die hängen am
Profil und den Gewichten des Nutzers, nicht an der Firma. Sie werden beim
Lesen neu gerechnet — dieselbe Arbeitsteilung wie `masse_anwenden` im
Vorbild. Dadurch entwertet ein Profilwechsel den Speicher nicht.

Schlüssel ist die Firmendomain und nicht die volle Adresse: derselbe Betrieb
taucht als http://, https://, mit und ohne „www" auf.
"""

import json
import threading
import time

from .paths import data_dir

DATEI = "lead_cache.json"
VERSION = 1

DOMAINS_MAX = 3000
BYTES_MAX = 4 * 1024 * 1024
ALTER_KONTAKT = 14 * 24 * 3600
ALTER_TECHNIK = 7 * 24 * 3600

# Kontaktblock: hält lange. Technikblock: hält kurz.
KONTAKT_FELDER = ("email", "email2", "email_eigen", "phone",
                  "contact_person", "contact_role", "contact_beleg",
                  "social", "social_links", "seiten")
TECHNIK_FELDER = ("web_status", "web_https", "web_mobil", "web_cms",
                  "web_jahr", "web_ms", "web_kb", "web_cookie")


def cache_file():
    return data_dir() / DATEI


def domain_von(website):
    """https://WWW.Muster-AG.ch/kontakt/ → muster-ag.ch"""
    wert = (website or "").strip().lower()
    if not wert or wert == "-":
        return ""
    if "://" in wert:
        wert = wert.split("://", 1)[1]
    wert = wert.split("/")[0].split("@")[-1].split(":")[0]
    return wert[4:] if wert.startswith("www.") else wert


class LeadCache:
    """Gemerkte Anreicherungen je Firmendomain."""

    def __init__(self, sofort_laden=True):
        self.eintraege = {}          # domain -> {"zeit","tzeit","kontakt","technik"}
        self._schmutzig = False
        self._lock = threading.Lock()               # mehrere Anreicherer
        self._schreib_sperre = threading.Lock()     # es schreibt immer nur einer
        self._schreiber = None
        self.treffer = 0             # Kennzahl je Lauf, für die Bilanzzeile
        if sofort_laden:
            self.laden()

    # -- Datei ----------------------------------------------------------

    def laden(self):
        try:
            roh = json.loads(cache_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        # Ein Zwischenspeicher darf nie der Grund sein, warum die App nicht
        # startet: passt die Version nicht, wird er stillschweigend verworfen.
        if not isinstance(roh, dict) or roh.get("version") != VERSION:
            return
        jetzt = time.time()
        for domain, eintrag in (roh.get("eintraege") or {}).items():
            if not isinstance(eintrag, dict):
                continue
            zeit = float(eintrag.get("zeit") or 0)
            if jetzt - zeit > ALTER_KONTAKT:
                continue
            self.eintraege[domain] = {
                "zeit": zeit,
                "tzeit": float(eintrag.get("tzeit") or 0),
                "kontakt": eintrag.get("kontakt") or {},
                "technik": eintrag.get("technik") or {},
            }

    def speichern(self, im_hintergrund=True):
        if not im_hintergrund:
            self.abwarten()
        if not self._schmutzig:
            return
        with self._lock:
            self._aufraeumen()
            daten = {"version": VERSION, "eintraege": dict(self.eintraege)}
            self._schmutzig = False

        if not im_hintergrund:
            self._schreiben(daten)
            return
        self._schreiber = threading.Thread(target=self._schreiben, args=(daten,),
                                           name="lead-cache-save", daemon=True)
        self._schreiber.start()

    def _schreiben(self, daten):
        with self._schreib_sperre:
            try:
                pfad = cache_file()
                pfad.parent.mkdir(parents=True, exist_ok=True)
                # Über eine Nebendatei: ein Absturz mitten im Schreiben darf
                # keinen halben Speicher hinterlassen.
                teil = pfad.with_suffix(pfad.suffix + ".part")
                text = json.dumps(daten, ensure_ascii=False)
                # Zweiter, unabhängiger Deckel: die Zahl der Domains sagt
                # nichts über die Dateigrösse, wenn eine davon dreissig
                # Social-Links und fünf besuchte Seiten mitbringt.
                if len(text) > BYTES_MAX:
                    kurz = sorted(daten["eintraege"].items(),
                                  key=lambda kv: -(kv[1].get("zeit") or 0))
                    daten = {"version": VERSION,
                             "eintraege": dict(kurz[:max(100, DOMAINS_MAX // 2)])}
                    text = json.dumps(daten, ensure_ascii=False)
                teil.write_text(text, encoding="utf-8")
                teil.replace(pfad)
            except OSError:
                self._schmutzig = True

    def abwarten(self, frist=10.0):
        schreiber = self._schreiber
        if schreiber is not None and schreiber.is_alive():
            schreiber.join(frist)

    def _aufraeumen(self):
        if len(self.eintraege) > DOMAINS_MAX:
            nach_alter = sorted(self.eintraege.items(),
                                key=lambda kv: kv[1].get("zeit") or 0, reverse=True)
            self.eintraege = dict(nach_alter[:DOMAINS_MAX])

    # -- Lesen und Schreiben --------------------------------------------

    def lesen(self, website, erlaubt=None):
        """Gemerkte Angaben zu einer Firmendomain — oder {}.

        `erlaubt` ist eine Prüffunktion `url -> bool`. Sie muss hier greifen,
        weil ein Eintrag gemerkt wurde, bevor der Nutzer die Domain gesperrt
        hat: sonst käme der gemerkte Stand an der Sperre vorbei.
        """
        domain = domain_von(website)
        if not domain:
            return {}
        if erlaubt is not None and not erlaubt(website):
            return {}

        with self._lock:
            eintrag = self.eintraege.get(domain)
            if not eintrag:
                return {}
            jetzt = time.time()
            werte = {}
            if jetzt - (eintrag.get("zeit") or 0) < ALTER_KONTAKT:
                werte.update(eintrag.get("kontakt") or {})
            # Der Technikblock verfällt früher — ein CMS-Update ändert ihn.
            if jetzt - (eintrag.get("tzeit") or 0) < ALTER_TECHNIK:
                werte.update(eintrag.get("technik") or {})
            if werte:
                self.treffer += 1
            return werte

    def schreiben(self, website, werte):
        domain = domain_von(website)
        if not domain or not werte:
            return
        jetzt = time.time()
        kontakt = {k: werte[k] for k in KONTAKT_FELDER if k in werte}
        technik = {k: werte[k] for k in TECHNIK_FELDER if k in werte}
        with self._lock:
            alt = self.eintraege.get(domain) or {}
            eintrag = {
                "zeit": jetzt if kontakt else (alt.get("zeit") or 0),
                "tzeit": jetzt if technik else (alt.get("tzeit") or 0),
                # Was diesmal nicht gefunden wurde, darf einen früheren Wert
                # nicht löschen: die Mail kann von der Kontaktseite kommen,
                # die Technik von der Startseite.
                "kontakt": {**(alt.get("kontakt") or {}), **kontakt},
                "technik": {**(alt.get("technik") or {}), **technik},
            }
            self.eintraege[domain] = eintrag
            self._schmutzig = True

    # -- Verwaltung -----------------------------------------------------

    def vergessen(self, website):
        """Eine Domain verwerfen — für „Anreicherung neu holen"."""
        domain = domain_von(website)
        with self._lock:
            weg = self.eintraege.pop(domain, None) is not None
            if weg:
                self._schmutzig = True
        return weg

    def bereinigen(self, erlaubt):
        """Gesperrte Domains aus dem Speicher werfen."""
        with self._lock:
            vorher = len(self.eintraege)
            self.eintraege = {d: e for d, e in self.eintraege.items()
                              if erlaubt("https://" + d)}
            entfernt = vorher - len(self.eintraege)
            if entfernt:
                self._schmutzig = True
        return entfernt

    def leeren(self):
        # Erst einen laufenden Schreibvorgang abwarten: der hält den alten
        # Stand in der Hand und legte ihn sonst gleich wieder ab.
        self.abwarten()
        with self._lock:
            self.eintraege.clear()
            self._schmutzig = True
        try:
            cache_file().unlink(missing_ok=True)
            self._schmutzig = False
        except OSError:
            pass

    def kennzahlen(self):
        groesse = 0
        try:
            groesse = cache_file().stat().st_size
        except OSError:
            pass
        return {"firmen": len(self.eintraege), "bytes": groesse}
