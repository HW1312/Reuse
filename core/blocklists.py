"""Ad- und Tracker-Blocker.

Aufbau wie bei den üblichen Blockern, nur bewusst schlank gehalten:

* **Domain-Listen je Kategorie** (Werbung, Tracker, Social, Mining). Der
  Abgleich läuft über den Host und alle seine übergeordneten Domains, also
  `a.b.doubleclick.net` -> `b.doubleclick.net` -> `doubleclick.net`.
* **Drittanbieter-Prüfung**: standardmässig wird nur blockiert, was von einer
  anderen Domain kommt als die besuchte Seite. Das verhindert, dass eine Seite
  sich selbst zerlegt.
* **Ausnahmen** pro Seite (Allowlist) und globale Regeln aus importierten
  Listen im EasyList-Format (unterstützt wird die gängige Teilmenge).
* **Cosmetic-Filter**: CSS, das typische Werbeflächen ausblendet, damit keine
  leeren Rahmen stehen bleiben.
"""

import re
from urllib.parse import urlparse

# ----------------------------------------------------------------------
# Mitgelieferte Listen
# ----------------------------------------------------------------------

ADS = """
doubleclick.net googlesyndication.com googleadservices.com adservice.google.com
pagead2.googlesyndication.com 2mdn.net adnxs.com adnxs-simple.com rubiconproject.com
pubmatic.com criteo.com criteo.net taboola.com taboolasyndication.com outbrain.com
adform.net casalemedia.com openx.net smartadserver.com 33across.com sharethrough.com
teads.tv media.net amazon-adsystem.com yieldmo.com indexww.com bidswitch.net
adroll.com zedo.com adcolony.com applovin.com moatads.com adsrvr.org servebom.com
adtechus.com advertising.com revcontent.com mgid.com popads.net propellerads.com
exoclick.com juicyads.com trafficjunky.com adsterra.com clickadu.com hilltopads.net
smaato.net inmobi.com mopub.com chartboost.com vungle.com ironsrc.com
tapjoy.com startapp.com adtng.com adhigh.net adkernel.com admixer.net
gumgum.com sovrn.com lijit.com triplelift.com districtm.io undertone.com
yieldlab.net improvedigital.com stroeerdigitalgroup.de emetriq.de
adition.com adscale.de plista.com ligatus.com ad-srv.net
zemanta.com nativeads.com contentad.net revjet.com bidr.io
adsafeprotected.com serving-sys.com flashtalking.com sizmek.com
"""

TRACKERS = """
google-analytics.com ssl.google-analytics.com googletagmanager.com
googletagservices.com analytics.google.com hotjar.com hotjar.io
mixpanel.com segment.com segment.io amplitude.com fullstory.com
mouseflow.com crazyegg.com luckyorange.com luckyorange.net inspectlet.com
clarity.ms scorecardresearch.com quantserve.com quantcast.com
chartbeat.com chartbeat.net parsely.com parse.ly
branch.io appsflyer.com adjust.com kochava.com mparticle.com
heap.io heapanalytics.com statcounter.com sitemeter.com
hs-analytics.net hubspot.com pardot.com marketo.net munchkin.marketo.net
optimizely.com visualwebsiteoptimizer.com vwo.com abtasty.com
kameleoon.com dynamicyield.com monetate.net
newrelic.com nr-data.net
yandex.ru mc.yandex.ru top-fwz1.mail.ru
matomo.cloud piwik.pro
cxense.com tealiumiq.com krxd.net bluekai.com demdex.net
omtrdc.net 2o7.net everesttech.net adobedtm.com
exactag.com etracker.com etracker.de webtrekk.net wt-eu02.net
intercom.io intercomcdn.com drift.com driftt.com
"""

SOCIAL = """
connect.facebook.net facebook.net platform.twitter.com syndication.twitter.com
platform.linkedin.com snap.licdn.com px.ads.linkedin.com
analytics.tiktok.com ads.tiktok.com business-api.tiktok.com
assets.pinterest.com ct.pinterest.com log.pinterest.com
widgets.getpocket.com apis.google.com/js/plusone
addthis.com addtoany.com sharethis.com
"""

MINING = """
coinhive.com coin-hive.com cryptoloot.pro crypto-loot.com
jsecoin.com minero.cc webminepool.com coinimp.com
webmine.pro authedmine.com moneroocean.stream
"""

CATEGORIES = {
    "ads": ("Werbung", ADS),
    "trackers": ("Tracker & Analyse", TRACKERS),
    "social": ("Social-Widgets", SOCIAL),
    "mining": ("Krypto-Mining", MINING),
}

DEFAULT_ACTIVE = ("ads", "trackers", "mining")

# Was eine Kategorie bedeutet und was ihr Abschalten kostet. Steht hier statt
# in der Oberfläche, weil es zu den Listen gehört: wer eine Liste ändert,
# sieht die Beschreibung daneben.
BESCHREIBUNGEN = {
    "ads": ("Anzeigennetze und Werbeserver — die Bilder, Videos und Skripte, "
            "aus denen Werbeflächen bestehen. Abschalten heisst: Werbung "
            "lädt wieder mit."),
    "trackers": ("Analyse- und Messdienste, die dein Verhalten über Seiten "
                 "hinweg mitschreiben. Für die Darstellung braucht sie keine "
                 "Seite — beim Scrapen sparst du damit vor allem Ladezeit."),
    "social": ("Like-Knöpfe, Teilen-Leisten und eingebettete Feeds. Diese "
               "Liste ist bewusst aus: manche Seiten hängen ihren Login oder "
               "Kommentarbereich daran und wirken sonst kaputt."),
    "mining": ("Skripte, die im Hintergrund Kryptowährung schürfen und dabei "
               "deinen Prozessor auslasten. Es gibt keinen Grund, das je "
               "zuzulassen."),
}

# CSS gegen leere Werbeflächen. Bewusst konservativ — nur eindeutige Muster.
COSMETIC_CSS = """
[id^="google_ads_"], [id^="div-gpt-ad"], [id^="banner_ad"],
ins.adsbygoogle, .adsbygoogle,
iframe[src*="doubleclick.net"], iframe[src*="googlesyndication.com"],
iframe[id^="google_ads_iframe"], iframe[src*="adnxs.com"],
[class^="ad-slot"], [class*=" ad-slot"],
[class^="advertisement"], [class*=" advertisement"],
[data-ad-slot], [data-ad-client],
.taboola-container, #taboola-below-article, .OUTBRAIN,
aside[aria-label*="Werbung" i], div[aria-label*="Advertisement" i] {
  display: none !important;
}
"""


def _parse_domains(blob):
    return {d.strip().lower() for d in blob.split() if d.strip() and "." in d}


BUILTIN = {key: _parse_domains(blob) for key, (_label, blob) in CATEGORIES.items()}


# ----------------------------------------------------------------------
# EasyList-Teilmenge
# ----------------------------------------------------------------------

_RULE_DOMAIN = re.compile(r"^\|\|([a-z0-9.\-*]+)\^?(\$.*)?$", re.I)
_RULE_EXCEPT = re.compile(r"^@@\|\|([a-z0-9.\-*]+)\^?(\$.*)?$", re.I)
_RULE_COSMETIC = re.compile(r"^([^#]*)##(.+)$")


def parse_filter_list(text):
    """Liest die gängige Teilmenge des EasyList-Formats.

    Zurück kommt (block_domains, exception_domains, cosmetic_rules, ignoriert).
    Alles, was komplexere Optionen braucht, wird bewusst übersprungen statt
    halb falsch angewendet.
    """
    block, allow, cosmetic = set(), set(), []
    skipped = 0

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith(("!", "[")):
            continue

        m = _RULE_EXCEPT.match(line)
        if m:
            allow.add(m.group(1).lstrip("*.").lower())
            continue

        m = _RULE_DOMAIN.match(line)
        if m:
            options = m.group(2) or ""
            # Regeln, die nur für bestimmte Elementtypen gelten, überspringen
            if "$" in options and not re.search(r"third-party|3p", options):
                skipped += 1
                continue
            block.add(m.group(1).lstrip("*.").lower())
            continue

        m = _RULE_COSMETIC.match(line)
        if m:
            domains = [d for d in m.group(1).split(",") if d and not d.startswith("~")]
            cosmetic.append((domains, m.group(2)))
            continue

        skipped += 1

    return block, allow, cosmetic, skipped


# ----------------------------------------------------------------------
# Engine
# ----------------------------------------------------------------------

def host_of(url):
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def _domain_chain(host):
    """a.b.c.de -> a.b.c.de, b.c.de, c.de"""
    parts = host.split(".")
    for i in range(len(parts) - 1):
        yield ".".join(parts[i:])


def registrable(host):
    """Grobe „gleiche Seite"-Näherung: die letzten zwei Labels."""
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


_UNGEPRUEFT = object()      # „steht noch nicht im Gedächtnis" — None heisst „durchlassen"


class FilterEngine:

    URTEILE_MAX = 20000     # so viele Entscheidungen werden gemerkt

    def __init__(self):
        self.categories = {k: set(v) for k, v in BUILTIN.items()}
        self.active = set(DEFAULT_ACTIVE)
        self.custom = set()          # eigene Regeln des Nutzers
        self.exceptions = set()      # aus importierten Listen
        self.allowlist = set()       # Seiten, auf denen der Blocker ruht
        self.cosmetic_enabled = True
        self.third_party_only = True
        self._enabled = False
        self._urteile = {}           # (host, seiten-host) -> kategorie oder None

    # -- Konfiguration ---------------------------------------------------

    @property
    def enabled(self):
        return self._enabled

    @enabled.setter
    def enabled(self, wert):
        self._enabled = bool(wert)
        self.verwerfen()

    def verwerfen(self):
        """Gemerkte Entscheidungen wegwerfen.

        Nach jeder Änderung an den Regeln nötig — sonst blockte der Speicher
        weiter, was gerade freigegeben wurde. Wer `allowlist`, `custom` oder
        `categories` von aussen anfasst, statt `configure` zu benutzen, muss
        das hier selbst nachziehen.
        """
        self._urteile.clear()

    def seite_erlauben(self, host, erlaubt=True):
        """Den Blocker auf einer Seite pausieren oder wieder scharf stellen."""
        if not host:
            return
        if erlaubt:
            self.allowlist.add(host)
        else:
            self.allowlist.discard(host)
        self.verwerfen()

    def configure(self, *, enabled=None, active=None, custom_rules=None,
                  allowlist=None, third_party_only=None, cosmetic=None,
                  imported=None):
        if enabled is not None:
            self.enabled = bool(enabled)
        if active is not None:
            self.active = {a for a in active if a in self.categories}
        if custom_rules is not None:
            self.custom = {r.strip().lower().lstrip("*.")
                           for r in custom_rules if r.strip() and not r.startswith("#")}
        if allowlist is not None:
            self.allowlist = {h.strip().lower() for h in allowlist if h.strip()}
        if third_party_only is not None:
            self.third_party_only = bool(third_party_only)
        if cosmetic is not None:
            self.cosmetic_enabled = bool(cosmetic)
        if imported is not None:
            block, allow, _cos, _skipped = parse_filter_list(imported)
            self.categories.setdefault("imported", set())
            self.categories["imported"] = block
            self.exceptions = allow
            self.active.add("imported")
        self.verwerfen()

    def rule_count(self):
        total = sum(len(self.categories[c]) for c in self.active if c in self.categories)
        return total + len(self.custom)

    # -- Entscheidung -----------------------------------------------------

    def is_allowlisted(self, page_host):
        if not page_host:
            return False
        return any(d in self.allowlist for d in _domain_chain(page_host)) \
            or page_host in self.allowlist

    def should_block(self, url, page_host=""):
        """Gibt die Kategorie zurück, wenn blockiert werden soll — sonst None."""
        return self.block_host(host_of(url), page_host)

    def block_host(self, host, page_host=""):
        """Wie `should_block`, nur mit fertigem Host statt ganzer Adresse.

        Der Aufrufer im Browser hat den Host von Qt bereits zerlegt vorliegen.
        Ihn aus der Adresse ein zweites Mal herauszuziehen (`urlparse`) wäre
        der teuerste Einzelposten auf einem Pfad, der pro Seitenaufbau ein
        paar hundert Mal durchläuft — und zwar im GUI-Thread.
        """
        if not self._enabled or not host:
            return None

        # Gemerkt wird je Host-Paar, nicht je Adresse: eine Seite holt Dutzende
        # Dateien vom selben Server, und die Antwort ist für alle dieselbe.
        # Über Adressen zu gehen brächte wegen der Parameter kaum Treffer.
        schluessel = (host, page_host)
        urteil = self._urteile.get(schluessel, _UNGEPRUEFT)
        if urteil is not _UNGEPRUEFT:
            return urteil

        urteil = self._pruefen(host, page_host)
        if len(self._urteile) >= self.URTEILE_MAX:
            self._urteile.clear()       # einfacher als eine Verdrängungsordnung
        self._urteile[schluessel] = urteil
        return urteil

    def _pruefen(self, host, page_host):
        """Die eigentliche Entscheidung — ohne Gedächtnis."""
        if self.is_allowlisted(page_host):
            return None

        chain = list(_domain_chain(host))

        # Ausnahmen aus importierten Listen haben Vorrang
        if any(d in self.exceptions for d in chain):
            return None

        if self.third_party_only and page_host:
            if registrable(host) == registrable(page_host):
                return None

        for d in chain:
            if d in self.custom:
                return "custom"
        for cat in self.active:
            domains = self.categories.get(cat)
            if not domains:
                continue
            for d in chain:
                if d in domains:
                    return cat
        return None

    def cosmetic_css(self):
        return COSMETIC_CSS if (self.enabled and self.cosmetic_enabled) else ""
