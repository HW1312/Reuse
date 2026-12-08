"""Business- & Lead-Scraper für Branchenverzeichnisse und Suchmaschinen.

Diese Datei ist der Ablauf: Netz (Takt, Wiederholung, Sperren), der Durchgang
über die Quellen aus `core/lead_providers`, und das Anstossen von Anreicherung
und Bewertung. Das Auswerten von Text steht in `core/lead_text.py`.
"""

import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from . import http_takt, lead_enrich, lead_history, lead_score
from .lead_text import (BAD_EMAIL_HOSTS, DIRECTORY_DOMAINS, JUNK_COMPANY_NAMES,
                        LOCAL_CH_MAX_SEITEN, NON_WEBSITE_HOSTS, _falte,
                        _firmenname, _ist_firmenwebseite, _ist_verzeichnis,
                        _LISTICLE_RE, _pruefe_nummer, extract_phone,
                        extract_street_address)
from .media_scraper import USER_AGENT

# Weiterhin von hier erreichbar: die Textbausteine sind umgezogen, aber
# bestehende Importe sollen nicht brechen.
__all__ = ["COUNTRY_PRESETS", "BusinessLeadScraper", "SperrErkannt", "ist_sperre",
           "extract_phone", "extract_street_address", "BAD_EMAIL_HOSTS",
           "JUNK_COMPANY_NAMES", "DIRECTORY_DOMAINS", "NON_WEBSITE_HOSTS",
           "LOCAL_CH_MAX_SEITEN"]

COUNTRY_PRESETS = {
    "CH": {
        "label": "Schweiz",
        "cities": ["Zürich", "Aarau", "Basel", "Bern", "Luzern", "St. Gallen", "Genf", "Lausanne", "Winterthur", "Zug"],
        "queries": ["Baugewerbe / Handwerk", "Döner & Kebab Imbiss", "Gastronomie & Restaurant", "Elektriker & Installation",
                    "Zahnarzt & Arztpraxis", "Immobilien & Treuhand", "IT & Softwareentwicklung", "Autowerkstatt & Garage"],
    },
    "DE": {
        "label": "Deutschland",
        "cities": ["Berlin", "München", "Hamburg", "Köln", "Frankfurt", "Stuttgart", "Düsseldorf", "Leipzig", "Dortmund", "Essen"],
        "queries": ["Baugewerbe / Handwerk", "Döner & Kebab Imbiss", "Gastronomie & Restaurant", "Elektriker & Elektronik",
                    "Zahnarzt & Facharzt", "Immobilienmakler", "IT Services & Cloud", "Autowerkstatt & Kfz"],
    },
    "AT": {
        "label": "Österreich",
        "cities": ["Wien", "Graz", "Linz", "Salzburg", "Innsbruck", "Klagenfurt", "Villach", "Wels", "Sankt Pölten", "Dornbirn"],
        "queries": ["Baugewerbe / Bauunternehmung", "Döner & Imbiss Stand", "Gastronomie & Wirtshaus", "Elektrotechnik",
                    "Zahnarzt", "Immobilien", "IT Consulting", "Autowerkstatt"],
    },
    "GLOBAL": {
        "label": "International",
        "cities": ["New York", "London", "Paris", "Berlin", "Zürich", "Tokyo", "Sydney"],
        "queries": ["Construction & Contracting", "Restaurant & Food", "Dentist & Healthcare",
                    "IT & Software Services", "Real Estate Agency"],
    },
}


# -- Netz: Wiederholung, Takt und Sperren ------------------------------------
#
# Bisher war jeder Abruf ein einziger Versuch: ein Zeitüberlauf, und der
# Provider brach ab. Und alle Threads liefen ungebremst auf denselben Host —
# genau das, was Verzeichnisse mit einer Sperre beantworten.

VERSUCHE = 3
RETRY_STATUS = (408, 425, 500, 502, 503, 504)
# Wie viele zurückgestellte Treffer höchstens aufgehoben werden. Sie kosten
# nur Arbeitsspeicher, aber unbegrenzt wäre unbegrenzt.
RESERVE_MAX = 300
BASIS_WARTE = 0.8
MAX_WARTE = 20.0

# Mindestabstand zweier Abrufe je Host, in Sekunden. Was hier nicht steht,
# läuft ungebremst — bei Firmen-Webseiten wird jeder Host ohnehin nur einmal
# berührt, dort wäre eine Bremse reine Zeitverschwendung.
TAKT = {
    "local.ch": 0.4, "search.ch": 0.4, "gelbeseiten.de": 0.4,
    "herold.at": 0.4, "firmenabc.at": 0.5,
    "dasoertliche.de": 0.4, "11880.com": 0.4, "dastelefonbuch.de": 0.8,
    "duckduckgo.com": 1.5, "mojeek.com": 1.5,
    "overpass-api.de": 3.0, "private.coffee": 3.0, "kumi.systems": 3.0,
    "openstreetmap.org": 1.1,       # Nominatim-Policy: höchstens 1 Anfrage/s
    # Bezahlt und mit Schlüssel — der Takt schützt hier nicht vor einer
    # Sperre, sondern vor einer versehentlich teuren Suche.
    "googleapis.com": 0.5,
}

# Auch ein HTTP 200 kann eine Sperrseite sein. Diese Wendungen stehen so nur
# auf einer Prüfseite und nirgends in einer Trefferliste.
SPERR_MARKEN = (
    "are you a robot", "sind sie ein roboter", "unusual traffic",
    "ungewöhnliche aktivität", "ungewohnliche aktivitat",
    "cf-browser-verification", "just a moment", "checking your browser",
    "enable javascript and cookies to continue", "verify you are human",
)

# Diese Wörter kommen auch harmlos vor — „captcha" steht im Skript jeder
# Seite mit Kontaktformular, „access denied" in mancher Fehlermeldung. Sie
# zählen deshalb nur zusammen mit dem zweiten Merkmal einer Prüfseite: sie
# ist kurz. Eine echte Trefferliste hat hunderte Kilobyte.
SCHWACHE_MARKEN = (
    "captcha", "access denied", "zugriff verweigert", "zu viele anfragen",
    "request blocked", "bot detection",
)
SPERRSEITE_MAX = 60_000


class SperrErkannt(Exception):
    """Der Gegenüber weist uns ab — dieser Provider ist für den Durchgang durch.

    Bewusst eine eigene Ausnahme und kein Rückgabewert: sie soll den Provider
    mitten im Blättern beenden, ohne dass jede Schleife danach fragen muss.
    """


def ist_sperre(res, nur_status=False):
    """(gesperrt, grund) für eine Antwort — Statuscode und Seiteninhalt.

    `nur_status=True` lässt den Inhalt ungelesen. Nötig bei `stream=True`:
    dort holt der Aufrufer die Antwort selbst häppchenweise, und ein Blick in
    `res.text` würde sie vorher vollständig herunterladen — genau das, was der
    Stream vermeiden soll.
    """
    if res is None:
        return False, ""
    if res.status_code == 429:
        return True, "429 — zu viele Anfragen"
    if res.status_code == 403:
        return True, "403 — Zugriff verweigert"
    if nur_status:
        return False, ""
    try:
        kopf = res.text[:6000].lower()
        laenge = len(res.content)
    except Exception:
        return False, ""

    for marke in SPERR_MARKEN:
        if marke in kopf:
            return True, f"Prüfseite ({marke})"
    if laenge <= SPERRSEITE_MAX:
        for marke in SCHWACHE_MARKEN:
            if marke in kopf:
                return True, f"Prüfseite ({marke})"
    return False, ""


class BusinessLeadScraper:
    def __init__(self, log_callback=None, proxy_pool=None, threads=8,
                 einstellungen=None, lead_cache=None):
        self.log_callback = log_callback or (lambda msg, level="info": print(f"[{level}] {msg}"))
        self.stop_requested = False
        self.proxy_pool = proxy_pool
        self.threads = max(1, min(32, int(threads or 1)))
        self.einstellungen = dict(einstellungen or {})
        self.lead_cache = lead_cache
        # requests.Session ist nicht threadsicher — deshalb eine je Thread.
        self._lokal = threading.local()
        self._sessions = []
        self._session_lock = threading.Lock()
        self._log_lock = threading.Lock()

        # Gewartet wird über ein Event und nie mit time.sleep: sonst wäre
        # „Abbrechen" während einer Wartezeit sekundenlang taub.
        self._abbruch = threading.Event()
        try:
            faktor = float(self.einstellungen.get("lead_takt", 1.0) or 1.0)
        except (TypeError, ValueError):
            faktor = 1.0
        self.bremse = http_takt.HostBremse(TAKT, standard=0.0, faktor=faktor)
        self._sperren = {}          # Host → [Anzahl, Zeitpunkt der letzten]
        self._sperr_lock = threading.Lock()
        self.abrufe = 0             # für die Bilanzzeile am Ende
        self._zaehl_lock = threading.Lock()
        self._sammler = None

        s = self.einstellungen
        self.enrich_an = bool(s.get("lead_enrich", True))
        self.enrich_grenzen = {
            "seiten": s.get("lead_enrich_seiten", 3) + 1,   # plus Startseite
            "timeout": s.get("lead_enrich_timeout", 6),
        }
        if not s.get("lead_enrich_cache", True):
            self.lead_cache = None
        self.score_profil = s.get("lead_score_profil") or lead_score.STANDARD_PROFIL
        self.score_gewichte = s.get("lead_score_gewichte") or {}

    @property
    def session(self):
        """Die Session des aufrufenden Threads, bei Bedarf frisch angelegt."""
        vorhanden = getattr(self._lokal, "session", None)
        if vorhanden is not None:
            return vorhanden
        neu = requests.Session()
        neu.headers.update({
            "User-Agent": USER_AGENT,
            "Accept-Language": "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7",
        })
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=self.threads, pool_maxsize=self.threads * 2)
        neu.mount("https://", adapter)
        neu.mount("http://", adapter)
        self._lokal.session = neu
        with self._session_lock:
            self._sessions.append(neu)
        return neu

    def log(self, msg, level="info"):
        # Aus mehreren Threads — sonst schieben sich die Zeilen ineinander.
        with self._log_lock:
            self.log_callback(msg, level)

    def parallel(self, funktion, elemente):
        """`funktion` auf jedes Element anwenden, Reihenfolge bleibt erhalten.

        Der Lead-Scraper wartet fast nur auf HTTP-Antworten; genau dafür sind
        Threads da. Ein einzelner Fehler kippt nicht den ganzen Durchgang —
        er wird zu None.
        """
        elemente = list(elemente)
        if not elemente:
            return []
        if len(elemente) == 1 or self.threads == 1:
            return [self._sicher(funktion, x) for x in elemente]
        with ThreadPoolExecutor(max_workers=min(self.threads, len(elemente))) as pool:
            return list(pool.map(lambda x: self._sicher(funktion, x), elemente))

    def _sicher(self, funktion, wert):
        if self.stop_requested:
            return None
        try:
            return funktion(wert)
        except Exception:
            return None

    def _warten(self, sekunden):
        """Wartet unterbrechbar. True heisst: abgebrochen."""
        if sekunden <= 0:
            return self._abbruch.is_set()
        return self._abbruch.wait(sekunden)

    def _sperre_melden(self, url, grund):
        """Zählt eine Sperre und sagt, ob der Provider aufgeben soll.

        Eine einzelne Abweisung kann Zufall sein — die zweite binnen einer
        Minute ist es nicht. Nachzudrücken macht den Bann nur länger, deshalb
        wird hier ausschliesslich zurückgewichen: langsamer werden, Ausgang
        wechseln, notfalls den Provider ruhen lassen. Eine Schutzmassnahme
        wird nie umgangen.
        """
        basis = http_takt.host_basis(url)
        jetzt = time.monotonic()
        with self._sperr_lock:
            anzahl, zuletzt = self._sperren.get(basis, (0, 0.0))
            anzahl = anzahl + 1 if jetzt - zuletzt < 60 else 1
            self._sperren[basis] = (anzahl, jetzt)

        if anzahl >= 2 or not self.proxy_pool:
            self.bremse.strafe(url, faktor=10.0, dauer=300.0)
            if not self.proxy_pool:
                # Der Hinweis auf Proxys gilt für Quellen, die wir wiederholt
                # anfragen. Eine einzelne Firmen-Webseite lehnt uns einfach ab
                # — dort wäre der Rat unpassend und würde nur verunsichern.
                rat = (" Für dieses Portal empfiehlt sich eine Proxy-Liste "
                       "(Reiter „Proxys“)." if basis in TAKT else "")
                self.log(f"{basis}: {grund}.{rat}", "warning")
            return True
        self.bremse.strafe(url, faktor=4.0, dauer=120.0)
        self.log(f"{basis}: {grund} — einmal langsamer und über einen anderen "
                 f"Ausgang erneut.", "warning")
        return False

    def anfrage(self, methode, url, versuche=None, ohne_proxy=False, **kwargs):
        """Zentraler Abruf — Takt, Proxy-Rotation, Wiederholung, Sperr-Erkennung.

        Jeder Provider geht hier durch; keiner bekommt eine eigene Session.
        Dadurch liegt alles, was mit Höflichkeit und Ausfällen zu tun hat, an
        genau einer Stelle.

        `versuche=1` schaltet die Wiederholung ab. Das ist für Dienste
        gedacht, die selbst schon eine Ausweichliste haben — dort ist der
        nächste Spiegel die bessere Wiederholung als derselbe Server.

        `ohne_proxy=True` für Dienste mit Schlüssel: dort weist uns der
        Schlüssel aus und nicht die IP-Adresse. Ein Ausgangswechsel brächte
        nichts, würde aber die Ausfallzählung der Proxys verfälschen.
        """
        versuche = max(1, int(versuche or VERSUCHE))
        letzter = None
        for versuch in range(versuche):
            if self.stop_requested:
                raise SperrErkannt("abgebrochen")
            if self.bremse.warte(url, self._abbruch):
                raise SperrErkannt("abgebrochen")

            # Der Proxy wird je Versuch neu gezogen: ein zweiter Anlauf über
            # denselben gerade abgewiesenen Ausgang wäre sinnlos.
            proxy = (self.proxy_pool.next_proxy()
                     if (self.proxy_pool and not ohne_proxy) else None)
            kw = dict(kwargs)
            if proxy is not None:
                kw.setdefault("proxies", proxy.requests_dict())
            with self._zaehl_lock:
                self.abrufe += 1

            try:
                res = self.session.request(methode, url, **kw)
            except Exception as e:
                if self.proxy_pool and proxy is not None:
                    self.proxy_pool.report_failure(proxy)
                letzter = e
                if versuch + 1 >= versuche:
                    raise
                if self._warten(self._pause(versuch)):
                    raise SperrErkannt("abgebrochen")
                continue

            if self.proxy_pool and proxy is not None:
                self.proxy_pool.report_success(proxy)

            # 403/429 und Prüfseiten gehen nicht in die Wiederholung, sondern
            # in den Sperrmelder — dort wird zurückgewichen statt nachgedrückt.
            gesperrt, grund = ist_sperre(res, nur_status=bool(kw.get("stream")))
            if gesperrt:
                if self._sperre_melden(url, grund) or versuch + 1 >= versuche:
                    raise SperrErkannt(grund)
                if self._warten(2.0 + random.random() * 2.0):
                    raise SperrErkannt("abgebrochen")
                continue

            if res.status_code in RETRY_STATUS and versuch + 1 < versuche:
                if self._warten(self._pause(versuch, res)):
                    raise SperrErkannt("abgebrochen")
                continue
            return res

        if letzter is not None:
            raise letzter
        raise requests.RequestException("kein Ergebnis")

    @staticmethod
    def _pause(versuch, res=None):
        """Exponentiell mit vollem Jitter — sonst klopfen alle Threads im
        Gleichschritt wieder an und der Server sieht erneut eine Welle."""
        if res is not None:
            kopf = res.headers.get("Retry-After", "")
            if kopf.strip().isdigit():
                return min(60.0, float(kopf.strip()))
        return min(MAX_WARTE, BASIS_WARTE * (2 ** versuch)) * (0.5 + random.random())

    def get(self, url, **kwargs):
        return self.anfrage("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self.anfrage("POST", url, **kwargs)

    def stop(self):
        self.stop_requested = True
        self._abbruch.set()
        self.log("Abbruch angefordert …", "warning")

    def close(self):
        with self._session_lock:
            offen, self._sessions = self._sessions, []
        for s in offen:
            try:
                s.close()
            except Exception:
                pass

    def scrape_leads(self, query, location, country_code="CH", max_results=30,
                     on_lead_found_callback=None, bekannte_firmen=None):
        """Sucht Firmen inkl. Telefon, E-Mail und Website — streamt jeden Treffer live zurück.

        `bekannte_firmen` ist eine Menge von Kennungen aus früheren Durchgängen
        derselben Suche. Treffer, die dort schon stehen, werden übersprungen —
        und zwar so, dass sie das Kontingent *nicht* belegen: die Suche gräbt
        dadurch von selbst tiefer und liefert wirklich Neues.
        """
        country_name = COUNTRY_PRESETS.get(country_code, COUNTRY_PRESETS["GLOBAL"])["label"]
        if country_code == "GLOBAL":
            country_name = ""

        self.log(f"Starte Recherche: '{query}' in {location} ({country_name or 'weltweit'}) · max. {max_results}", "info")
        bekannt = set(bekannte_firmen or ())
        if bekannt:
            self.log(f"{len(bekannt)} Kennungen aus früheren Durchgängen — bereits "
                     f"gefundene Firmen werden übersprungen.", "info")

        # Der Import steht hier und nicht oben: die Provider importieren aus
        # diesem Modul (extract_phone, _ist_firmenwebseite …), und ein Ring auf
        # Modulebene liesse sich nicht auflösen. PyInstaller findet den Import
        # trotzdem — er wird im Bytecode gefunden, nicht im Kopf der Datei.
        from . import lead_providers

        # Die Oberfläche wird aus mehreren Threads beliefert; das Signal darf
        # sich nicht überschneiden.
        melde_lock = threading.Lock()

        def melde(lead):
            if on_lead_found_callback:
                with melde_lock:
                    on_lead_found_callback(lead)

        # Ein eigener, kleinerer Pool über die ganze Suche. Bisher lief die
        # Anreicherung als Barriere *nach* allen Providern — die Tabelle stand
        # still, obwohl die Firmen längst da waren. Jetzt startet sie, sobald
        # ein Lead entsteht. Halb so gross wie `threads`, weil die Provider
        # `parallel()` selbst für ihre Detailseiten brauchen; sonst verhungert
        # die Verzeichnisphase.
        pool = ThreadPoolExecutor(max_workers=max(2, min(8, self.threads // 2)),
                                  thread_name_prefix="anreichern")
        auftraege = []

        def neuer_lead(lead):
            lead_enrich.vervollstaendigen(lead)
            lead_score.bewerten(lead, self.score_profil, self.score_gewichte)
            melde(lead)
            if self.enrich_an and lead["website"] != "-" and not self.stop_requested:
                auftraege.append(pool.submit(self._anreichern, lead, melde))

        sammler = lead_providers.LeadSammler(
            query=query, ort=location, land_name=country_name,
            max_treffer=max_results, bekannt=bekannt,
            on_lead=neuer_lead, log=self.log)
        self._sammler = sammler

        auftrag = lead_providers.Suchauftrag(
            scraper=self, sammler=sammler, query=query,
            begriff=query.split('&')[0].split('/')[0].strip(),
            ort=location, land=country_code, land_name=country_name,
            einstellungen=self.einstellungen)

        erlaubt = self.einstellungen.get("lead_providers") or ()
        quellen = lead_providers.fuer_land(country_code, erlaubt)
        if not quellen:
            self.log("Keine Quelle für dieses Land aktiv — bitte in den "
                     "Einstellungen unter „Leads“ prüfen.", "warning")
            pool.shutdown(wait=False)
            return sammler.leads

        try:
            for provider in quellen:
                if self.stop_requested or sammler.voll():
                    break
                if provider.anwendbar(auftrag):
                    self._provider_lauf(provider, auftrag)
            self._reserve_nachreichen(auftrag)
        finally:
            offen = sum(1 for f in auftraege if not f.done())
            if offen:
                self.log(f"Alle Quellen durch — {offen} Webseiten werden noch "
                         f"ausgelesen …", "info")
            pool.shutdown(wait=True)

        leads = sammler.leads
        self.log(self._bilanz(leads, sammler), "success")
        return leads

    def _reserve_nachreichen(self, auftrag):
        """Zurückgestellte Treffer nachreichen, solange Platz ist.

        Sie sind bereits geholt und ausgewertet; hier fällt kein Netzverkehr
        mehr an. Bleibt am Ende Platz, ist ein Treffer aus der Reserve allemal
        besser als eine kürzere Liste.
        """
        if not auftrag.reserve or auftrag.sammler.voll() or self.stop_requested:
            return
        vorher = len(auftrag.sammler.leads)
        for roh in auftrag.reserve:
            if self.stop_requested or auftrag.sammler.voll():
                break
            auftrag.sammler.aufnehmen(roh)
        neu = len(auftrag.sammler.leads) - vorher
        if neu:
            self.log(f"{neu} zurückgestellte Treffer nachgereicht (ohne neue Abrufe).",
                     "info")
        auftrag.reserve.clear()

    def _bilanz(self, leads, sammler):
        """Eine Zeile, die sagt, was die Suche gekostet und gebracht hat.

        Ohne sie merkt niemand, dass ein Provider stumm ins Leere lief oder
        die Anreicherung jede Firma doppelt geholt hat.
        """
        teile = [f"Fertig — {len(leads)} Unternehmen"]
        mit = lambda f: sum(1 for x in leads if (x.get(f) or "-") != "-")
        teile.append(f"{mit('phone')} mit Telefon, {mit('email')} mit E-Mail")
        bewertet = sum(1 for x in leads if x.get("rating") is not None)
        if bewertet:
            teile.append(f"{bewertet} mit Bewertung")
        if sammler.uebersprungen_bekannt:
            teile.append(f"{sammler.uebersprungen_bekannt} bereits bekannte übersprungen")
        teile.append(f"{self.abrufe} Abrufe")
        if self.lead_cache is not None and self.lead_cache.treffer:
            teile.append(f"{self.lead_cache.treffer} aus dem Zwischenspeicher")
        if self._sperren:
            teile.append(f"{sum(a for a, _ in self._sperren.values())} Abweisungen")
        return " · ".join(teile) + "."

    def _anreichern(self, lead, melde):
        """Eine Firma auslesen und neu bewerten — läuft im eigenen Pool."""
        if self.stop_requested:
            return
        try:
            lead_enrich.anreichern(
                lead, holen=self.get, cache=self.lead_cache, log=None,
                stop=lambda: self.stop_requested, grenzen=self.enrich_grenzen)
        except SperrErkannt:
            pass
        except Exception:
            pass
        # Die Bewertung wird nach jeder Anreicherung neu gerechnet: erst jetzt
        # stehen die Technikdaten, aus denen der halbe Score besteht.
        lead_score.bewerten(lead, self.score_profil, self.score_gewichte)
        melde(lead)

    @property
    def uebersprungen_bekannt(self):
        """Wie viele bereits bekannte Firmen übersprungen wurden.

        Liegt im Sammler, wird aber von ui/tasks.py am Scraper abgefragt.
        """
        return self._sammler.uebersprungen_bekannt if self._sammler else 0

    def _provider_lauf(self, provider, auftrag):
        """Einen Provider abarbeiten. Ein Fehler kippt nie den Durchgang.

        Bringt ein Provider nichts, ist das eine Warnung und keine Randnotiz:
        genau so lief search.ch monatelang ins Leere, nachdem die Seite ihre
        Klassennamen geändert hatte — er kostete Zeit und fiel niemandem auf.
        """
        start = time.monotonic()
        vorher = len(auftrag.sammler.leads)
        # Eine Quelle mit begrenztem Anteil darf das Kontingent nicht allein
        # füllen. Der Überhang wird zurückgestellt statt verworfen — bleibt am
        # Ende Platz, kostet er keinen einzigen zusätzlichen Abruf.
        deckel = (auftrag.sammler.max_treffer if provider.anteil >= 1.0
                  else max(1, round(auftrag.sammler.max_treffer * provider.anteil)))
        try:
            for roh in provider.suche(auftrag):
                if self.stop_requested or auftrag.sammler.voll():
                    break
                if len(auftrag.sammler.leads) - vorher >= deckel:
                    if len(auftrag.reserve) < RESERVE_MAX:
                        auftrag.reserve.append(roh)
                    continue
                auftrag.sammler.aufnehmen(roh)
        except SperrErkannt as e:
            self.log(f"{provider.name} weist uns ab ({e}) — für diesen Durchgang "
                     f"übersprungen.", "warning")
        except Exception as e:
            self.log(f"{provider.name}: {e}", "warning")

        neu = len(auftrag.sammler.leads) - vorher
        dauer = time.monotonic() - start
        self.log(f"{provider.name}: {neu} neue Firmen in {dauer:.1f} s",
                 "info" if neu else "warning")
