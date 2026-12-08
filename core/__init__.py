"""Der Kern — Scraper, Einstellungen, Proxys.

**Geladen wird erst beim Zugriff.** Früher stand hier eine Reihe gewöhnlicher
Importe, und damit zog jedes `from core import irgendwas` den ganzen Kern mit:
BeautifulSoup, lxml, Pillow, Selenium, den Medien- und den Lead-Scraper — auch
dort, wo nur ein kleines Hilfsmodul gebraucht wird, etwa im Start der App, der
schnell ein Fenster zeigen soll.

`__getattr__` auf Modulebene (PEP 562) löst das, ohne dass sich für Aufrufer
etwas ändert: `from core import UniversalWebScraper` funktioniert wie zuvor,
nur wird `media_scraper` dabei erst in diesem Augenblick geladen. Wer ein
Untermodul direkt nimmt (`from core import helfer`), bekommt gar nichts
davon.
"""

from importlib import import_module

# Name -> Modul, in dem er steht. Das ist die ganze Buchführung; sie muss
# gepflegt werden, wenn hier etwas dazukommt — ein Name ohne Eintrag ist ein
# `AttributeError`, und zwar ein lauter.
_HERKUNFT = {
    "CONFIG_FILE": "config",
    "DEFAULT_BLACKLIST": "config",
    "DEFAULT_SETTINGS": "config",
    "load_settings": "config",
    "save_settings": "config",
    "LeadCache": "lead_cache",
    "COUNTRY_PRESETS": "lead_scraper",
    "BusinessLeadScraper": "lead_scraper",
    "MediaCache": "media_cache",
    "UniversalWebScraper": "media_scraper",
    "beste_varianten": "media_scraper",
    "groessen_variante": "media_scraper",
    "is_junk_icon": "media_scraper",
    "is_svg": "media_scraper",
    "parse_filter_names": "media_scraper",
    "resolve_thumbnail_url": "media_scraper",
    "ROTATION_MODES": "proxies",
    "Proxy": "proxies",
    "ProxyPool": "proxies",
    "check_proxy": "proxies",
    "parse_proxy": "proxies",
    "parse_proxy_list": "proxies",
    "format_rating": "ratings",
    "Sammelkorb": "sammelkorb",
}

__all__ = sorted(_HERKUNFT)


def __getattr__(name):
    modul = _HERKUNFT.get(name)
    if modul is None:
        # Muss ein AttributeError sein und kein ImportError: `from core import
        # helfer` fragt zuerst hier nach und lädt das Untermodul erst, wenn
        # es hier nichts gibt.
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    wert = getattr(import_module(f".{modul}", __name__), name)
    # Merken, damit der zweite Zugriff ohne Umweg geht.
    globals()[name] = wert
    return wert


def __dir__():
    return __all__
