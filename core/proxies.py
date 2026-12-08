"""Proxy-Verwaltung: Parsen, Pool, Rotation, Statusprüfung.

Unterstützte Eingabeformate (ein Proxy pro Zeile):

    203.0.113.10:8080:benutzer:passwort         host:port:user:pass
    203.0.113.10:8080                            host:port
    user:pass@203.0.113.10:8080                  user:pass@host:port
    http://user:pass@203.0.113.10:8080           mit Schema
    socks5://203.0.113.10:1080                   SOCKS
    203.0.113.10:8080@benutzer:passwort          host:port@user:pass
    benutzer:passwort:203.0.113.10:8080          user:pass:host:port

Trennzeichen dürfen auch `;` oder Whitespace statt `:` sein — die üblichen
Copy-&-Paste-Varianten aus Proxy-Listen werden mit abgedeckt.
"""

import ipaddress
import random
import re
import threading
import time
from dataclasses import dataclass, field

import requests

SCHEMES = ("http", "https", "socks4", "socks5", "socks5h")

# Reihenfolge der Rotation
ROTATION_MODES = {
    "off": "Aus — direkte Verbindung",
    "sticky": "Fest — immer der erste funktionierende Proxy",
    "round": "Rotierend — der Reihe nach",
    "random": "Zufällig — bei jeder Anfrage",
}

DEFAULT_CHECK_URL = "https://api.ipify.org?format=json"


def _looks_like_host(value):
    if not value:
        return False
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        pass
    # Hostname mit mindestens einem Punkt und erlaubten Zeichen
    return bool(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9\-.]*[A-Za-z0-9])?", value)) and "." in value


def _looks_like_port(value):
    return bool(re.fullmatch(r"\d{1,5}", value or "")) and 0 < int(value) <= 65535


@dataclass
class Proxy:
    host: str
    port: int
    username: str = ""
    password: str = ""
    scheme: str = "http"

    # Laufzeit-Status (nicht gespeichert)
    status: str = "unknown"       # unknown | ok | fail | checking
    latency_ms: int | None = None
    exit_ip: str = ""
    error: str = ""
    checked_at: float | None = None
    uses: int = 0
    failures: int = 0

    @property
    def key(self):
        # Benutzer gehört dazu: derselbe Endpunkt mit anderen Zugangsdaten ist
        # bei rotierenden Anbietern ein eigener Proxy, kein Duplikat.
        return f"{self.scheme}://{self.username}@{self.host}:{self.port}"

    @property
    def label(self):
        auth = f"{self.username}@" if self.username else ""
        return f"{self.scheme}://{auth}{self.host}:{self.port}"

    def url(self, hide_password=False):
        if self.username:
            pw = "***" if hide_password else self.password
            return f"{self.scheme}://{self.username}:{pw}@{self.host}:{self.port}"
        return f"{self.scheme}://{self.host}:{self.port}"

    def requests_dict(self):
        """Mapping für `requests` — beide Protokolle über denselben Proxy."""
        url = self.url()
        return {"http": url, "https": url}

    def to_line(self):
        """Kanonische Schreibweise zum Speichern."""
        if self.username:
            return f"{self.scheme}://{self.username}:{self.password}@{self.host}:{self.port}"
        return f"{self.scheme}://{self.host}:{self.port}"


def parse_proxy(raw):
    """Erkennt die gängigen Proxy-Schreibweisen. Gibt None zurück, wenn nichts passt."""
    if not raw:
        return None
    text = raw.strip()
    if not text or text.startswith("#"):
        return None

    scheme = "http"
    m = re.match(r"^([A-Za-z][A-Za-z0-9+\-.]*)://(.*)$", text)
    if m:
        candidate = m.group(1).lower()
        if candidate in SCHEMES:
            scheme = candidate
            text = m.group(2)
        else:
            return None

    # Trennzeichen vereinheitlichen: ';' und Whitespace wie ':' behandeln,
    # '@' bleibt als Auth-Trenner erhalten.
    text = re.sub(r"[;\s]+", ":", text.strip()).strip(":")
    if not text:
        return None

    host = port = user = password = None

    if "@" in text:
        left, _, right = text.rpartition("@")
        lp = [p for p in left.split(":") if p != ""]
        rp = [p for p in right.split(":") if p != ""]
        # Variante A: user:pass@host:port
        if len(rp) == 2 and _looks_like_host(rp[0]) and _looks_like_port(rp[1]):
            host, port = rp[0], rp[1]
            if len(lp) >= 2:
                user, password = lp[0], ":".join(lp[1:])
            elif len(lp) == 1:
                user = lp[0]
        # Variante B: host:port@user:pass
        elif len(lp) == 2 and _looks_like_host(lp[0]) and _looks_like_port(lp[1]):
            host, port = lp[0], lp[1]
            if len(rp) >= 2:
                user, password = rp[0], ":".join(rp[1:])
            elif len(rp) == 1:
                user = rp[0]
        else:
            return None
    else:
        parts = [p for p in text.split(":") if p != ""]
        if len(parts) == 2:
            if _looks_like_host(parts[0]) and _looks_like_port(parts[1]):
                host, port = parts
            else:
                return None
        elif len(parts) == 4:
            # host:port:user:pass  ODER  user:pass:host:port
            if _looks_like_host(parts[0]) and _looks_like_port(parts[1]):
                host, port, user, password = parts
            elif _looks_like_host(parts[2]) and _looks_like_port(parts[3]):
                user, password, host, port = parts
            else:
                return None
        elif len(parts) == 3 and _looks_like_host(parts[0]) and _looks_like_port(parts[1]):
            # host:port:user  (Passwort fehlt)
            host, port, user = parts
        elif len(parts) > 4:
            # Passwort enthält selbst Doppelpunkte — der Rest wandert ins Passwort.
            if _looks_like_host(parts[0]) and _looks_like_port(parts[1]):
                host, port, user = parts[0], parts[1], parts[2]
                password = ":".join(parts[3:])
            elif _looks_like_host(parts[-2]) and _looks_like_port(parts[-1]):
                host, port = parts[-2], parts[-1]
                user = parts[0]
                password = ":".join(parts[1:-2])
            else:
                return None
        else:
            return None

    if not (_looks_like_host(host) and _looks_like_port(port)):
        return None

    return Proxy(host=host, port=int(port), username=user or "", password=password or "",
                 scheme=scheme)


def parse_proxy_list(text):
    """Parst mehrere Zeilen. Gibt (proxies, fehlerhafte_zeilen) zurück."""
    proxies, bad = [], []
    seen = set()
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        p = parse_proxy(line)
        if p is None:
            bad.append(line)
            continue
        if p.key in seen:
            continue
        seen.add(p.key)
        proxies.append(p)
    return proxies, bad


def check_proxy(proxy, timeout=12, url=DEFAULT_CHECK_URL):
    """Testet einen Proxy und schreibt das Ergebnis in das Objekt zurück."""
    proxy.status = "checking"
    started = time.perf_counter()
    try:
        res = requests.get(url, proxies=proxy.requests_dict(), timeout=timeout,
                           headers={"User-Agent": "Mozilla/5.0"})
        res.raise_for_status()
        proxy.latency_ms = int((time.perf_counter() - started) * 1000)
        try:
            proxy.exit_ip = res.json().get("ip", "")
        except Exception:
            proxy.exit_ip = res.text.strip()[:40]
        proxy.status = "ok"
        proxy.error = ""
    except Exception as e:
        proxy.status = "fail"
        proxy.latency_ms = None
        proxy.exit_ip = ""
        proxy.error = _short_error(e)
    proxy.checked_at = time.time()
    return proxy


def _short_error(exc):
    """Macht aus der rohen requests/urllib3-Exception einen lesbaren Satz."""
    text = re.sub(r"\s+", " ", str(exc))
    low = text.lower()

    # Reihenfolge zählt: spezifische Fälle vor den allgemeinen.
    if "missing dependencies for socks" in low:
        return "SOCKS-Unterstützung fehlt (pip install PySocks)"
    if "407" in text or "proxyauthenticationrequired" in low:
        return "407 — Anmeldung am Proxy fehlgeschlagen"
    if "tunnel connection failed" in low:
        return "Tunnel abgelehnt (Zugangsdaten oder Zugriff?)"
    if "10061" in text or "connection refused" in low or "actively refused" in low:
        return "Verbindung abgelehnt — niemand hört auf dem Port"
    if "timed out" in low or "timeout" in low:
        return "Zeitüberschreitung"
    if "getaddrinfo" in low or "name or service not known" in low \
            or "failed to resolve" in low or "11001" in text:
        return "Host nicht auflösbar"
    if "certificate" in low or "sslerror" in low:
        return "TLS-/Zertifikatsfehler"
    if "socks" in low and "unreachable" in low:
        return "SOCKS-Ziel nicht erreichbar"
    if "remote end closed" in low or "connection reset" in low:
        return "Verbindung vom Proxy getrennt"

    # Nur die Ursache in Klammern zeigen, nicht den ganzen Pool-Sermon.
    m = re.search(r"Caused by [A-Za-z]+\((?:'|\")?(.*?)(?:'|\")?\)\)?$", text)
    if m:
        text = m.group(1)
    return text[:70]


class ProxyPool:
    """Hält die Proxy-Liste und entscheidet, welcher Proxy als Nächstes dran ist."""

    def __init__(self, proxies=None, mode="off", skip_failed=True):
        self._lock = threading.Lock()
        self.proxies = list(proxies or [])
        self.mode = mode if mode in ROTATION_MODES else "off"
        self.skip_failed = skip_failed
        self._index = 0

    # -- Bestand ---------------------------------------------------------

    def set_proxies(self, proxies):
        with self._lock:
            self.proxies = list(proxies)
            self._index = 0

    def add(self, proxies):
        with self._lock:
            known = {p.key for p in self.proxies}
            added = [p for p in proxies if p.key not in known]
            self.proxies.extend(added)
            return len(added)

    def remove(self, keys):
        with self._lock:
            keys = set(keys)
            self.proxies = [p for p in self.proxies if p.key not in keys]
            self._index = 0

    def clear(self):
        with self._lock:
            self.proxies.clear()
            self._index = 0

    def __len__(self):
        return len(self.proxies)

    # -- Auswahl ---------------------------------------------------------

    def _candidates(self):
        if not self.skip_failed:
            return list(self.proxies)
        usable = [p for p in self.proxies if p.status != "fail"]
        # Wenn alles als defekt markiert ist, lieber alles probieren als nichts.
        return usable or list(self.proxies)

    def next_proxy(self):
        """Liefert den nächsten Proxy gemäss Modus — oder None für Direktverbindung."""
        with self._lock:
            if self.mode == "off" or not self.proxies:
                return None
            pool = self._candidates()
            if not pool:
                return None

            if self.mode == "sticky":
                chosen = pool[0]
            elif self.mode == "random":
                chosen = random.choice(pool)
            else:  # round
                chosen = pool[self._index % len(pool)]
                self._index = (self._index + 1) % len(pool)

            chosen.uses += 1
            return chosen

    def report_failure(self, proxy):
        if proxy is None:
            return
        with self._lock:
            proxy.failures += 1
            if proxy.failures >= 3:
                proxy.status = "fail"
                proxy.error = proxy.error or "Mehrfach fehlgeschlagen"

    def report_success(self, proxy):
        if proxy is None:
            return
        with self._lock:
            proxy.failures = 0
            if proxy.status == "unknown":
                proxy.status = "ok"

    # -- Statistik --------------------------------------------------------

    def stats(self):
        ok = sum(1 for p in self.proxies if p.status == "ok")
        fail = sum(1 for p in self.proxies if p.status == "fail")
        return {
            "total": len(self.proxies),
            "ok": ok,
            "fail": fail,
            "unknown": len(self.proxies) - ok - fail,
            "mode": self.mode,
        }

    # -- Persistenz -------------------------------------------------------

    def to_settings(self):
        return {
            "proxy_mode": self.mode,
            "proxy_skip_failed": self.skip_failed,
            "proxies": [p.to_line() for p in self.proxies],
        }

    @classmethod
    def from_settings(cls, settings):
        proxies, _bad = parse_proxy_list("\n".join(settings.get("proxies", [])))
        return cls(proxies,
                   mode=settings.get("proxy_mode", "off"),
                   skip_failed=settings.get("proxy_skip_failed", True))


class ProxySession:
    """Kleiner Adapter: legt vor jeder Anfrage den passenden Proxy auf eine Session.

    Wird von den Scrapern benutzt, damit Rotation ohne Umbau der Scrape-Logik
    funktioniert.
    """

    def __init__(self, session, pool):
        self.session = session
        self.pool = pool
        self.current = None

    def apply(self):
        """Setzt den nächsten Proxy auf die Session. Gibt den gewählten Proxy zurück."""
        if self.pool is None:
            return None
        proxy = self.pool.next_proxy()
        self.current = proxy
        self.session.proxies = proxy.requests_dict() if proxy else {}
        return proxy
