"""Browser-Erweiterungen als Userscripts.

Wichtige Einordnung: QtWebEngine bringt Chromiums Extension-Subsystem **nicht**
mit. `.crx`-Dateien aus dem Chrome Web Store lassen sich deshalb nicht laden —
das ist eine Grenze der Engine, kein fehlendes Feature dieser App.

Was geht, und was hier umgesetzt ist:

* **Userscripts** im Greasemonkey-Stil (`.js` mit ==UserScript==-Kopf). Sie
  laufen auf passenden Seiten und können das DOM beliebig verändern —
  damit lässt sich der Grossteil dessen bauen, wofür man sonst eine
  Erweiterung nimmt.

Das Blockieren von Werbung und Trackern steckt in `core/blocklists.py`.
Skripte liegen in `extensions/` neben der App.
"""

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .paths import bundle_dir, data_dir

# Beim installierten Programm liegt der Ordner im Benutzerprofil, sonst neben
# dem Projekt — siehe core/paths.py.
EXTENSIONS_DIR = data_dir() / "extensions"

_META_BLOCK_RE = re.compile(
    r"//\s*==UserScript==(.*?)//\s*==/UserScript==", re.S | re.I)
_META_LINE_RE = re.compile(r"//\s*@(\S+)\s+(.*?)\s*$", re.M)

RUN_AT_VALUES = {"document-start", "document-end", "document-idle"}

# Fällt ein Skript ohne @icon an, wird anhand von Name und Beschreibung
# geraten. Die Namen stammen aus ui/icons.py; unbekannte fallen dort
# ohnehin auf ein neutrales Symbol zurück.
DEFAULT_ICON = "puzzle"

_ICON_HINTS = (
    (r"cookie|consent|einwillig|dsgvo|gdpr", "cookie"),
    (r"scroll|lazy|nachlad|infinite", "chevrons-down"),
    (r"paywall|popup|overlay|abo|schranke", "unlock"),
    (r"link|url|sammler", "link"),
    (r"bild|image|foto|photo|thumbnail", "image"),
    (r"video|medien|media|film|stream", "film"),
    (r"lese|reader|artikel|text", "file-text"),
    (r"such|search|find", "search"),
    (r"download|speicher|save", "download"),
    (r"block|werbung|tracker|ad-?block", "shield"),
    (r"dark|theme|nacht|farbe", "moon"),
    (r"tabelle|table|export|csv", "table"),
    (r"zeit|clock|timer", "clock"),
)


def guess_icon(text):
    """Rät ein passendes Symbol aus Name und Beschreibung eines Skripts."""
    text = (text or "").lower()
    for muster, name in _ICON_HINTS:
        if re.search(muster, text):
            return name
    return DEFAULT_ICON


@dataclass
class UserScript:
    path: Path
    name: str
    description: str = ""
    version: str = ""
    author: str = ""
    matches: list = field(default_factory=list)      # z. B. ['*://*.example.com/*']
    exclude: list = field(default_factory=list)
    run_at: str = "document-end"
    icon: str = ""                                   # @icon, sonst geraten
    source: str = ""
    enabled: bool = True
    error: str = ""

    @property
    def filename(self):
        return self.path.name

    @property
    def icon_name(self):
        """Symbol für Leiste, Popup und Verwaltung."""
        return self.icon or guess_icon(f"{self.name} {self.description}")

    @property
    def body(self):
        """Quelltext ohne den ==UserScript==-Kopf.

        Wichtig: QtWebEngine parst so einen Kopf selbst und wendet @match als
        Chrome-Match-Pattern an. Ein `@match *` ist dort ungültig, das Skript
        würde nirgends laufen. Da diese App das Matching im Wrapper selbst
        erledigt, muss der Kopf raus.
        """
        return _META_BLOCK_RE.sub("", self.source, count=1).lstrip("\n")

    def matches_url(self, url):
        if not self.matches:
            return True                     # ohne @match überall aktiv
        if any(_glob_match(p, url) for p in self.exclude):
            return False
        return any(_glob_match(p, url) for p in self.matches)


def _glob_match(pattern, url):
    """Vereinfachtes Chrome-Match-Pattern: * als Platzhalter."""
    pattern = pattern.strip()
    if not pattern:
        return False
    if pattern in ("*", "<all_urls>"):
        return True
    regex = re.escape(pattern).replace(r"\*", ".*")
    return re.match(f"^{regex}$", url or "", re.I) is not None


def parse_userscript(path, source=None):
    """Liest Metadaten aus dem ==UserScript==-Kopf."""
    path = Path(path)
    if source is None:
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            return UserScript(path=path, name=path.stem, error=str(e), source="")

    script = UserScript(path=path, name=path.stem, source=source)

    block = _META_BLOCK_RE.search(source)
    if not block:
        return script     # gültig, nur ohne Metadaten

    for key, value in _META_LINE_RE.findall(block.group(1)):
        key = key.lower()
        if key == "name":
            script.name = value
        elif key in ("description", "desc"):
            script.description = value
        elif key == "version":
            script.version = value
        elif key == "author":
            script.author = value
        elif key in ("match", "include"):
            script.matches.append(value)
        elif key == "exclude":
            script.exclude.append(value)
        elif key == "icon":
            script.icon = value.strip()
        elif key == "run-at":
            v = value.strip().lower()
            if v in RUN_AT_VALUES:
                script.run_at = v
    return script


def load_userscripts(directory=None, disabled=()):
    """Lädt alle .js aus dem Erweiterungsordner (alphabetisch)."""
    directory = Path(directory or EXTENSIONS_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    disabled = set(disabled or ())

    scripts = []
    for path in sorted(directory.glob("*.js")):
        script = parse_userscript(path)
        script.enabled = script.filename not in disabled
        scripts.append(script)
    return scripts


def seed_bundled_scripts(directory=None):
    """Legt die mitgelieferten Skripte im Benutzerordner ab.

    Als installiertes Programm liegen die Skripte schreibgeschützt im
    Anwendungsordner, gelesen wird aber aus `%LOCALAPPDATA%`. Ohne diesen
    Schritt käme dort nie eines an. Im Quellbetrieb sind beide Ordner
    derselbe — dann ist nichts zu tun.

    Einmal kopierte Dateien werden in `.mitgeliefert` vermerkt und danach
    nicht wieder angelegt: eigene Änderungen bleiben erhalten, und ein
    absichtlich gelöschtes Skript kommt nicht bei jedem Start zurück.
    """
    directory = Path(directory or EXTENSIONS_DIR)
    quelle = bundle_dir() / "extensions"
    try:
        if not quelle.is_dir() or quelle.resolve() == directory.resolve():
            return []
    except OSError:
        return []

    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / ".mitgeliefert"
    try:
        bekannt = set(marker.read_text(encoding="utf-8").split())
    except OSError:
        bekannt = set()

    kopiert = []
    for src in sorted(quelle.glob("*.js")):
        if src.name in bekannt or (directory / src.name).exists():
            bekannt.add(src.name)
            continue
        try:
            shutil.copyfile(src, directory / src.name)
        except OSError:
            continue
        bekannt.add(src.name)
        kopiert.append(directory / src.name)

    if kopiert:
        try:
            marker.write_text("\n".join(sorted(bekannt)) + "\n", encoding="utf-8")
        except OSError:
            pass
    return kopiert


def ensure_sample_script(directory=None):
    """Legt beim ersten Start ein lauffähiges Beispiel an, damit das Format klar ist."""
    directory = Path(directory or EXTENSIONS_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    sample = directory / "beispiel-lesemodus.js"
    if sample.exists() or any(directory.glob("*.js")):
        return None

    sample.write_text('''// ==UserScript==
// @name         Reading mode notice
// @description  Sample userscript: shows a notice in the top right corner.
// @version      1.0
// @author       Reuse
// @icon         file-text
// @match        *
// @run-at       document-end
// ==/UserScript==

(function () {
  const box = document.createElement("div");
  box.textContent = "Userscript active";
  box.style.cssText = [
    "position:fixed", "top:12px", "right:12px", "z-index:2147483647",
    "background:#4c8dff", "color:#fff", "font:600 12px/1.4 Segoe UI, sans-serif",
    "padding:6px 10px", "border-radius:999px", "opacity:0.92",
    "pointer-events:none"
  ].join(";");
  document.body.appendChild(box);
  setTimeout(() => box.remove(), 2500);
})();
''', encoding="utf-8")
    return sample
