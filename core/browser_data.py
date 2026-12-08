"""Verlauf und Download-Liste des eingebauten Browsers.

QtWebEngine führt keinen für die App lesbaren Verlauf — der wird hier selbst
geführt und als JSON neben der Konfiguration abgelegt.
"""

import json
import time
from pathlib import Path
from urllib.parse import urlparse

from .paths import profil_dir

DATA_DIR = profil_dir()
HISTORY_FILE = DATA_DIR / "history.json"
DOWNLOADS_FILE = DATA_DIR / "downloads.json"

MAX_HISTORY = 5000

SEARCH_ENGINES = {
    "duckduckgo": ("DuckDuckGo", "https://duckduckgo.com/?q={}"),
    "google": ("Google", "https://www.google.com/search?q={}"),
    "bing": ("Bing", "https://www.bing.com/search?q={}"),
    "startpage": ("Startpage", "https://www.startpage.com/sp/search?query={}"),
    "brave": ("Brave Search", "https://search.brave.com/search?q={}"),
}


def _load(path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def _save(path, data):
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return True
    except Exception:
        return False


class HistoryStore:
    """Chronologischer Verlauf, neueste Einträge zuerst."""

    def __init__(self):
        self.entries = _load(HISTORY_FILE, [])
        self.enabled = True

    def add(self, url, title=""):
        if not self.enabled or not url:
            return
        if url.startswith(("about:", "data:", "chrome-error:")):
            return

        now = time.time()
        # Dieselbe Adresse direkt hintereinander nicht doppelt eintragen
        if self.entries and self.entries[0].get("url") == url:
            self.entries[0]["title"] = title or self.entries[0].get("title", "")
            self.entries[0]["time"] = now
            return

        self.entries.insert(0, {
            "url": url,
            "title": title or url,
            "host": (urlparse(url).hostname or ""),
            "time": now,
        })
        del self.entries[MAX_HISTORY:]

    def update_title(self, url, title):
        for entry in self.entries[:12]:
            if entry.get("url") == url and title:
                entry["title"] = title
                return

    def search(self, needle):
        needle = (needle or "").strip().lower()
        if not needle:
            return list(self.entries)
        return [e for e in self.entries
                if needle in e.get("title", "").lower() or needle in e.get("url", "").lower()]

    def remove(self, urls):
        urls = set(urls)
        self.entries = [e for e in self.entries if e.get("url") not in urls]
        self.save()

    def clear(self, since=None):
        """`since` als Unix-Zeit; None löscht alles."""
        if since is None:
            self.entries = []
        else:
            self.entries = [e for e in self.entries if e.get("time", 0) < since]
        self.save()

    def save(self):
        _save(HISTORY_FILE, self.entries)


class DownloadStore:
    def __init__(self):
        self.entries = _load(DOWNLOADS_FILE, [])

    def add(self, name, path, url=""):
        self.entries.insert(0, {
            "name": name, "path": str(path), "url": url,
            "time": time.time(), "state": "läuft",
        })
        del self.entries[500:]

    def finish(self, name, state, size=0):
        for entry in self.entries:
            if entry.get("name") == name and entry.get("state") == "läuft":
                entry["state"] = state
                entry["size"] = size
                break
        self.save()

    def clear(self):
        self.entries = []
        self.save()

    def save(self):
        _save(DOWNLOADS_FILE, self.entries)


def time_ranges():
    """Zeitfenster für „Daten löschen"."""
    now = time.time()
    return [
        ("Letzte Stunde", now - 3600),
        ("Letzte 24 Stunden", now - 86400),
        ("Letzte 7 Tage", now - 7 * 86400),
        ("Letzte 4 Wochen", now - 28 * 86400),
        ("Gesamte Zeit", None),
    ]


def format_time(ts):
    try:
        return time.strftime("%d.%m.%Y  %H:%M", time.localtime(ts))
    except Exception:
        return ""
