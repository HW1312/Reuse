"""Persistente Einstellungen des Scrapers."""

import json

from .paths import data_dir

# Aus dem Quellordner: neben dem Projekt. Als installiertes Programm:
# im Benutzerprofil — siehe core/paths.py.
CONFIG_FILE = data_dir() / "config.json"

DEFAULT_BLACKLIST = [
    "*media1.giphy.com*",
    "*preview.redd.it*",
    "*styles.redditmedia.com*",
    "*www.redditstatic.com*",
    "*google-analytics.com*",
    "*doubleclick.net*",
    "*facebook.com*",
    "*googletagmanager.com*",
    "*cky-placeholder.svg*",
    "*close.png*",
    "*close.svg*",
    "*empty.png*",
    "*1px.png*",
    "*1px.gif*",
    "*pixel.png*",
    "*pixel.gif*",
    "*spacer.gif*",
    "*favicon*",
    "*logo.svg*",
    "*logo-w.svg*",
    "*google-icon*",
    "*loader.gif*",
]

DEFAULT_SETTINGS = {
    "depth": 1,
    "threads": 8,
    # Scroll- und „Mehr laden"-Runden je Seite (nur mit JavaScript-Rendering)
    "scroll_rounds": 10,
    # Notbremse: so lange darf eine Seite mit JavaScript-Rendering höchstens dauern
    "page_timeout": 20,
    # Render-Browser lädt keine Bilddaten — nur die Adressen zählen
    "render_block_images": False,
    # Werbung, Tracker und Mining-Skripte im Render-Browser nicht laden —
    # dieselben mitgelieferten Listen wie im eingebauten Browser.
    "render_block_ads": True,
    # Seitenabrufe per HTTP mit dem Verbindungs-Fingerabdruck eines echten
    # Chrome (curl_cffi). Ohne das Paket wirkungslos — dann wie bisher requests.
    "http_chrome_tarnung": True,
    # Mehrere Render-Browser parallel. Aus: ein Browser baut die Seiten
    # nacheinander auf. Wirkt erst ab Scan-Tiefe 2 und kostet Arbeitsspeicher.
    "render_pool": False,
    "render_browsers": 3,
    # Treffer schon während des Scans anzeigen
    "live_results": True,
    # Antwortet der Server mit 429 (Rate-Limit), hält der Scan an und wartet
    # auf „Weiter scannen". An: solche Seiten werden übergangen wie früher.
    "ignore_429": False,
    # Steckt eine Seite hinter einer Bot-Prüfung (Cloudflare & Co.) und der
    # Scan läuft ohne JavaScript-Rendering, wird für genau diese Seiten ein
    # Render-Browser gestartet. Aus: solche Seiten werden nur gemeldet.
    "bot_schutz_browser": True,
    # Liegt dieselbe Aufnahme zweimal vor — einmal als Fassung des Players,
    # einmal als Teilen-Fassung aus `og:video` bzw. ld+json —, nur die des
    # Players zeigen. Umzuschalten neben „Live", nicht hier drin.
    "spieler_vorrang": True,
    # Gemerkte Scans beim Suchen verwenden (gefüllt wird der Speicher immer)
    "smart_cache": True,
    # Vor dem Leeren des Zwischenspeichers nachfragen
    "cache_clear_confirm": True,
    "min_image_kb": 5,
    "min_image_width": 50,
    "min_image_height": 50,
    "min_gif_kb": 10,
    "min_gif_width": 50,
    "min_gif_height": 50,
    "min_video_kb": 50,
    "filter_small_pixels": True,
    "filter_junk_icons": True,
    # SVG-Dateien (Vektorgrafiken) grundsätzlich überspringen
    "filter_svg": False,
    # Eigene Dateinamen ausfiltern: Schalter und Liste (Komma oder je Zeile)
    "filter_custom_names": False,
    "custom_filter_names": [],
    # Welche Medienarten ein Scan überhaupt einsammelt. Leer gilt als „alles".
    "scan_types": ["image", "gif", "video"],
    # WebP pauschal als GIF führen — für Seiten, die nur bewegte WebP zeigen.
    # Aus, weil die meisten WebP im Netz Standbilder sind.
    "webp_als_gif": False,

    # Downloadtempo: langsam | mittel | schnell | voll. Die drei gebremsten
    # Stufen sind Anteile der gemessenen Bandbreite.
    "download_tempo": "voll",
    "download_tempo_fragen": True,      # Rückfrage vor jedem Download
    # Kleinste Dateien zuerst laden (unbekannte Grössen geschätzt, Streams
    # zuletzt). Die Gesamtzeit bleibt gleich, fertig ist aber früher mehr.
    "download_kleine_zuerst": True,
    # Grosse Dateien (ab 20 MB) in so vielen Abschnitten gleichzeitig laden.
    # Viele Server bremsen je Verbindung; 1 = aus, eine Verbindung je Datei.
    "download_abschnitte": 4,
    "bandbreite": 0.0,                  # zuletzt gemessene Bytes/s
    "bandbreite_zeit": 0.0,             # wann gemessen wurde (Unixzeit)
    "bandbreite_messen": True,          # beim Start im Hintergrund messen
    "resolve_thumbnails": True,
    # Von derselben Datei in mehreren Auflösungen nur die grösste listen
    # (…_loop_1280.mp4 statt zusätzlich …_loop_640.mp4)
    "prefer_best_variant": True,
    # Dieselbe Datei nicht zweimal ablegen — erkannt am Inhalt, nicht am Namen.
    # Verglichen wird über alle Scans hinweg, nicht nur innerhalb eines Laufs.
    "dedup_downloads": True,
    # Nicht mehr nachfragen, wenn für Streams yt-dlp oder ffmpeg fehlen.
    # Der Download läuft dann ohne sie, und die Streams werden übersprungen.
    "helfer_nicht_fragen": False,
    "theme": "dark",
    "blacklisted_patterns": DEFAULT_BLACKLIST.copy(),

    # Oberfläche
    "sidebar_collapsed": False,
    # Lautstärke der Videowiedergabe in Prozent — gilt für Vorschau, eigenes
    # Fenster und Vollbild und überlebt den Programmstart.
    "video_volume": 50,
    "show_log_window": False,       # Protokoll ist aus und hat ein eigenes Fenster
    "log_window_on_top": False,     # Protokollfenster über allem halten

    # Aufnahmeschutz („Stream Proof") — was beim Bildschirmteilen fehlen soll.
    # Entweder pauschal alles, oder einzeln ausgewählte Fenster.
    "stream_proof_alle": False,
    "stream_proof_fenster": [],     # Schlüssel: "haupt", "protokoll", "proxy"
    # Der Titel eines geschützten Fensters steht weiterhin in der Taskleiste
    # und in jeder Fensterauswahl — die Tarnung ersetzt ihn, solange der
    # Schutz gilt. Leerer Name heisst: der Standard aus ui/aufnahmeschutz.py.
    "stream_proof_tarnung": False,
    "stream_proof_tarnname": "",

    # MCP-Server — aus, und nichts freigegeben, bis der Nutzer es anhakt
    "mcp_enabled": False,
    "mcp_port": 8765,
    "mcp_token": "",                # wird beim ersten Öffnen des Reiters erzeugt
    "mcp_allowed": [],              # Gruppen-Ids aus core/mcp_tools.py

    # Lead-Recherche
    # Leer heisst „die Standardquellen" — eine neu hinzugekommene Quelle ist
    # dadurch von selbst dabei, ohne dass die Datei angefasst werden muss.
    "lead_providers": [],
    "lead_takt": 1.0,               # Faktor auf die Mindestabstände je Portal
    "lead_seiten": 4,               # Seiten je Verzeichnis
    "lead_enrich": True,            # Firmen-Webseiten auslesen
    "lead_enrich_seiten": 3,        # Unterseiten je Firma (zusätzlich zur Startseite)
    "lead_enrich_timeout": 6,
    "lead_enrich_cache": True,
    "lead_score_profil": "akquise_web",
    # Bewusst flach und nur die Abweichungen: `load_settings` mischt nur die
    # oberste Ebene, ein verschachteltes Standard-Dict würde von der
    # gespeicherten Datei komplett ersetzt — und ein später hinzugekommenes
    # Signal fehlte dann stillschweigend. Schlüssel: "profil.signal".
    "lead_score_gewichte": {},
    "lead_score_min": 0,            # Anzeigefilter der Leads-Seite
    # Google Places. Ohne Schlüssel läuft die Quelle gar nicht erst an; sie
    # ist zudem nicht in den Standardquellen und muss angehakt werden.
    "google_places_key": "",

    # Proxys
    "proxies": [],
    "proxy_mode": "off",            # off | sticky | round | random
    "proxy_skip_failed": True,
    "proxy_for_scraper": True,
    "proxy_for_browser": False,
    "proxy_check_url": "https://api.ipify.org?format=json",

    # Browser-Erweiterungen (Userscripts)
    "extensions_enabled": True,
    "extensions_disabled": [],      # Dateinamen, die deaktiviert sind
    # Angeheftete Symbole rechts in der Browserleiste. Leer wie in Chrome —
    # der Blocker hat ohnehin schon sein Schild in der Omnibox.
    "extensions_pinned": [],

    # Ad- & Tracker-Blocker
    "blocker_enabled": True,
    "blocker_categories": ["ads", "trackers", "mining"],
    "blocker_third_party_only": True,
    "blocker_cosmetic": True,
    "blocker_rules": [],
    "blocker_allowlist": [],

    # NSFW-Modus. Aus, und damit fehlt der Reiter „NSFW-Galerie" in der
    # Seitenleiste komplett — wer die App vorführt, soll ihn nicht erklären
    # müssen. Der Pfad zeigt auf den Ordner mit den Galerie-Unterordnern;
    # die Link-Ablage (todos.json) wird daneben erwartet.
    "nsfw_mode": False,
    "nsfw_gallery_pfad": "",
    # Der Port, auf dem die Galerie zuletzt lief. Er muss über Neustarts
    # gleich bleiben, weil `localStorage` an der Herkunft hängt: mit einem
    # neuen Port wäre die Seite für Chromium eine andere, und der
    # „Panic"-Schalter stünde bei jedem Start wieder auf Anfang. 0 heisst
    # „noch keiner" — dann sucht das Betriebssystem einen und er wird hier
    # vermerkt.
    "nsfw_port": 0,

    # Browser
    "search_engine": "duckduckgo",
    "browser_home": "",
    "history_enabled": True,
    "js_enabled": True,
    "images_enabled": True,
    "do_not_track": True,
    "block_third_party_cookies": False,
    "no_persistent_cookies": False,
}


def load_settings():
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            merged = DEFAULT_SETTINGS.copy()
            merged.update(saved)
            return merged
        except Exception:
            pass
    return DEFAULT_SETTINGS.copy()


def save_settings(settings):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=4, ensure_ascii=False)
        return True
    except Exception as e:
        print(f"Fehler beim Speichern der Konfiguration: {e}")
        return False
