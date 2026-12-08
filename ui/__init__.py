"""Die Oberfläche.

`MainWindow` wird erst beim Zugriff geladen (PEP 562). Sonst zöge jedes
`from ui.theme import …` das ganze Hauptfenster mit — samt eingebettetem
Chromium, Videoplayer und Scraper-Seiten — auch dort, wo nur Theme,
Bausteine oder Fensterrahmen gebraucht werden.
"""


def __getattr__(name):
    if name == "MainWindow":
        from .main_window import MainWindow
        globals()["MainWindow"] = MainWindow
        return MainWindow
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["MainWindow"]
