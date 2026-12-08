"""Eine Stelle für die Versionsnummer — und die Frage, ob es eine neuere gibt.

Neue Fassungen erscheinen als Releases auf GitHub. Gefragt wird nur, wenn
jemand auf „Check for updates" drückt: kein Abruf im Hintergrund, keine
Kennung, nichts ausser der einen Anfrage an die öffentliche GitHub-API.
"""

import re

APP_NAME = "Reuse"
APP_VERSION = "1.1.0"

REPO = "HW1312/Reuse"
UPDATE_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{REPO}/releases"


def _als_tupel(version):
    """`"v1.10.2"` -> `(1, 10, 2)`. Zahlen vergleichen, nicht Zeichenketten."""
    return tuple(int(z) for z in re.findall(r"\d+", version or ""))[:4]


def ist_neuer(andere, eigene=APP_VERSION):
    a, e = _als_tupel(andere), _als_tupel(eigene)
    return bool(a) and a > e


def neueste_version(timeout=10):
    """Das neueste Release auf GitHub. Rückgabe immer ein Wörterbuch:

    `status`: "neu" (es gibt eine neuere Fassung), "aktuell", "keins" (noch
    kein Release veröffentlicht) oder "fehler"; dazu `version`, `url`, `text`.
    """
    import requests
    try:
        antwort = requests.get(UPDATE_URL, timeout=timeout, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"{APP_NAME}/{APP_VERSION}",
        })
    except requests.RequestException as e:
        return {"status": "fehler", "version": "", "url": RELEASES_URL,
                "text": f"Couldn't reach GitHub ({e.__class__.__name__})."}
    if antwort.status_code == 404:
        return {"status": "keins", "version": "", "url": RELEASES_URL,
                "text": "No release has been published yet."}
    if antwort.status_code == 403:
        return {"status": "fehler", "version": "", "url": RELEASES_URL,
                "text": "GitHub is rate-limiting requests right now — try again later."}
    if not antwort.ok:
        return {"status": "fehler", "version": "", "url": RELEASES_URL,
                "text": f"GitHub answered with HTTP {antwort.status_code}."}
    try:
        daten = antwort.json()
    except ValueError:
        return {"status": "fehler", "version": "", "url": RELEASES_URL,
                "text": "GitHub sent an unexpected answer."}
    version = str(daten.get("tag_name") or daten.get("name") or "").lstrip("vV")
    url = daten.get("html_url") or RELEASES_URL
    if ist_neuer(version):
        return {"status": "neu", "version": version, "url": url,
                "text": f"Version {version} is available — you have {APP_VERSION}."}
    return {"status": "aktuell", "version": version, "url": url,
            "text": f"You're up to date ({APP_VERSION} is the latest release)."}
