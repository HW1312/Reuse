"""Der eine Trichter, durch den jeder Provider muss.

Vorbild ist `add_candidate` im Medien-Scraper: alle Fundstellen münden in eine
einzige Stelle, die normalisiert, filtert und aufnimmt. Vorher lag das als
Closure `add_lead` mitten in `scrape_leads` — dadurch konnte nur diese eine
Funktion Leads erzeugen, und jeder neue Provider hätte sie durchreichen müssen.
"""

import re
import threading
from urllib.parse import quote_plus, urlparse

from .. import lead_history, ratings
from ..lead_text import JUNK_COMPANY_NAMES, _LISTICLE_RE


def _host(wert):
    """Vergleichsform eines Hosts — ohne „www.", ohne Port.

    Bewusst kein lstrip("www."): das entfernt Zeichen und nicht das Präfix,
    aus „web.de" würde damit „eb.de".
    """
    host = (wert or "").lower().split("@")[-1].split("/")[0].split(":")[0]
    return host[4:] if host.startswith("www.") else host


class LeadSammler:
    """Nimmt Rohtreffer entgegen und macht daraus Leads — oder verwirft sie.

    Kein Provider entscheidet je selbst über Dedup, Kontingent oder Callback.
    Der Sammler ist verriegelt, damit Provider auch aus Threads liefern dürfen.
    """

    def __init__(self, *, query, ort, land_name, max_treffer,
                 bekannt=None, on_lead=None, log=None):
        self.leads = []
        self.query = query
        self.ort = ort
        self.land_name = land_name
        self.max_treffer = max(1, int(max_treffer or 1))
        self.uebersprungen_bekannt = 0
        self.verworfen = {}            # Grund → Anzahl, für die Schlussbilanz

        self._laufend = set()          # Kennungen dieses Durchgangs
        self._bekannt = set(bekannt or ())
        self._hosts = set()            # Domains schon aufgenommener Webseiten
        self._on_lead = on_lead
        self._log = log or (lambda msg, level="info": None)
        self._lock = threading.Lock()

    # -- Abfragen, die Provider vor teuren Abrufen stellen dürfen --------

    def voll(self):
        return len(self.leads) >= self.max_treffer

    def rest(self):
        return max(0, self.max_treffer - len(self.leads))

    def kennt_host(self, host):
        """Steht diese Domain schon in der Liste?

        Ersetzt das frühere `gesehene_hosts`-Set aus `_provider_web` und wirkt
        dadurch providerübergreifend: was local.ch geliefert hat, holt die
        Websuche nicht ein zweites Mal.
        """
        basis = _host(host)
        if not basis:
            return False
        with self._lock:
            return basis in self._hosts

    def kennt_namen(self, name):
        """Steht diese Firma schon in der Liste?

        Provider fragen das, bevor sie eine Detailseite holen — ein Abruf für
        eine Firma, die ohnehin verworfen wird, ist reine Wartezeit.
        """
        kennungen = lead_history.firmen_kennungen({"name": name})
        laufend = {k for k in kennungen if k.startswith("n:")}
        if not laufend:
            return False
        with self._lock:
            return bool(laufend & self._laufend)

    # -- Aufnahme --------------------------------------------------------

    def aufnehmen(self, roh):
        """Einen Rohtreffer prüfen und ggf. als Lead aufnehmen."""
        return self.add(roh.name, roh.telefon, roh.email, roh.webseite,
                        roh.adresse, roh.bewertung, quelle=roh.quelle,
                        lat=roh.lat, lon=roh.lon)

    def add(self, name, phone="-", email="-", website="-", address="-",
            rating=None, quelle="", lat=None, lon=None):
        name = re.sub(r"\s+", " ", (name or "")).strip()
        if len(name) < 3:
            return self._verwerfen("kein Name")
        klein = name.lower()
        if any(x in klein for x in JUNK_COMPANY_NAMES):
            return self._verwerfen("Rubrik statt Firma")
        if _LISTICLE_RE.search(name):
            return self._verwerfen("Liste statt Firma")

        entwurf = {"name": name, "phone": phone, "website": website, "email": email}
        kennungen = lead_history.firmen_kennungen(entwurf)
        # Wiedererkennung im Lauf nur über den Namen. Die Domain bleibt bewusst
        # aussen vor: Filialen einer Kette teilen sie sich, das wäre eine
        # Falschfusion — und die Telefonnummer ebenso (Zentralnummer).
        laufend = {k for k in kennungen if k.startswith("n:")}

        with self._lock:
            if laufend & self._laufend:
                return self._verwerfen("schon in diesem Durchgang", gesperrt=True)

            # Bereits bekannte Firmen belegen das Kontingent NICHT: die Suche
            # gräbt dadurch von selbst tiefer und liefert wirklich Neues.
            if self._bekannt and (kennungen & self._bekannt):
                self._laufend |= laufend
                self.uebersprungen_bekannt += 1
                return False

            if len(self.leads) >= self.max_treffer:
                return self._verwerfen("Kontingent voll", gesperrt=True)

            self._laufend |= laufend
            lead = self._bauen(name, phone, email, website, address, rating,
                               quelle, lat, lon)
            self.leads.append(lead)
            if lead["website"] != "-":
                self._hosts.add(_host(urlparse(lead["website"]).netloc))
            nummer = len(self.leads)

        rating_text = ratings.format_rating(lead["rating"], lead["rating_count"])
        herkunft = f" · {quelle}" if quelle else ""
        self._log(f"Lead #{nummer}: {name} · {lead['phone']} · "
                  f"★ {rating_text}{herkunft}", "success")
        if self._on_lead:
            self._on_lead(lead)
        return True

    # -- innen -----------------------------------------------------------

    def _bauen(self, name, phone, email, website, address, rating, quelle, lat, lon):
        clean_addr = address if (address and address != "-") else "-"
        lead = {
            "id": len(self.leads),
            "name": name,
            "category": self.query,
            "phone": phone if (phone and len(phone) >= 8) else "-",
            "email": email if email else "-",
            "website": website if (website and website.startswith("http")) else "-",
            "address": clean_addr,
            "location": self.ort or self.land_name,
            "maps_url": "https://www.google.com/maps/search/?api=1&query=" + quote_plus(
                name + ' ' + (clean_addr if clean_addr != '-'
                              else (self.ort or self.land_name or ''))
            ),
            # Woher der Treffer stammt. Stand bisher nie im Lead, obwohl
            # ui/mcp_bridge.py es ausliest — deshalb kam dort immer "".
            "source": quelle or "-",
        }
        # Koordinaten liefert nur OpenStreetMap; sonst bleibt es bei der
        # Textsuche in der Karte.
        if lat is not None and lon is not None:
            lead["lat"], lead["lon"] = lat, lon
        # Bewertung nur setzen, wenn sie tatsächlich belegt ist.
        lead.update(rating.as_dict() if rating else ratings.EMPTY)
        return lead

    def _verwerfen(self, grund, gesperrt=False):
        """Zählt den Grund. `gesperrt` heisst: das Schloss ist schon gehalten."""
        if gesperrt:
            self.verworfen[grund] = self.verworfen.get(grund, 0) + 1
        else:
            with self._lock:
                self.verworfen[grund] = self.verworfen.get(grund, 0) + 1
        return False
