# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller-Bauplan für Reuse.

Bewusst ein Ordner-Build (kein --onefile): QtWebEngine startet einen eigenen
Hilfsprozess (QtWebEngineProcess.exe) und lädt Ressourcen von der Platte.
Aus einem selbstentpackenden Einzel-Exe heraus ist das fehleranfällig und
langsam; das Setup packt den Ordner ohnehin ein.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

PROJECT = Path(SPECPATH).parent
ICON = Path(SPECPATH) / "app.ico"

datas = [
    # Beispiel-Userscript und Kurzdoku mitliefern
    (str(PROJECT / "extensions"), "extensions"),
    (str(PROJECT / "README.md"), "."),
    # Oberfläche der NSFW-Galerie. Reine Web-Dateien, die der lokale Server
    # aus `core/nsfw_server.py` ausliefert — PyInstaller sieht sie in keinem
    # Import, sie müssen deshalb ausdrücklich hier stehen.
    (str(PROJECT / "nsfw_web"), "nsfw_web"),
]
datas += collect_data_files("PySide6", includes=["**/qt.conf"])

hiddenimports = [
    # `core/__init__.py` lädt seine Module erst beim Zugriff (PEP 562) und
    # holt sie über `import_module(f".{modul}")` — einen Namen, den
    # PyInstaller beim Durchsehen des Quelltextes unmöglich finden kann.
    # Ohne diese Liste bricht das gepackte Programm schon in der ersten Zeile
    # von `ui/main_window.py` ab: „No module named 'core.lead_cache'".
    # Die Namen entsprechen den Werten in `_HERKUNFT`.
    "core.config",
    "core.lead_cache",
    "core.lead_scraper",
    "core.media_cache",
    "core.media_scraper",
    "core.proxies",
    "core.ratings",
    "core.sammelkorb",
    # Dasselbe in `ui/__init__.py` für das Hauptfenster.
    "ui.main_window",
    # Der Videoplayer der Medien-Seite. Qt Multimedia bringt sein eigenes
    # FFmpeg-Backend mit — das spielt H.264/MP4, was dem Chromium von
    # QtWebEngine mangels proprietärer Codecs verwehrt bleibt.
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    # Wird erst zur Laufzeit importiert (Medien-Seite, Checkbox
    # „JavaScript-Rendering"), deshalb von PyInstaller nicht gefunden.
    "selenium",
    "selenium.webdriver",
    "selenium.webdriver.chrome.options",
    "selenium.webdriver.common.by",
    "selenium.webdriver.support.ui",
    "selenium.webdriver.support.expected_conditions",
    # HTTP-Abrufe mit Chrome-Fingerabdruck (`core/media_scraper.py`). Der
    # Import steht in einem try-Block; mit `_wrapper.pyd` bringt das Paket
    # seine eigene curl-Bibliothek mit.
    "curl_cffi",
    "curl_cffi.requests",
    "curl_cffi._wrapper",
    # Die Lead-Quellen. `core/lead_scraper.py` holt das Paket erst zur
    # Laufzeit (sonst gäbe es einen Import-Ring), und die Quellen selbst
    # registrieren sich über einen Dekorator — es gibt also keine Zeile, in
    # der eine einzelne Quelle namentlich importiert wird. Fehlten sie im
    # Bauplan, wäre die Registry im fertigen Programm leer und die Lead-Suche
    # liefe stumm ins Nichts.
    "core.lead_providers",
    "core.lead_providers.at",
    "core.lead_providers.ch",
    "core.lead_providers.de",
    "core.lead_providers.google_places",
    "core.lead_providers.osm",
    "core.lead_providers.web",
    # Der HTML-Parser. `core/suppe.py` fragt ihn nur über seinen Namen bei
    # BeautifulSoup an — es gibt also keine Importzeile, die PyInstaller
    # finden könnte. Ohne ihn fällt das gepackte Programm stumm auf
    # `html.parser` zurück, und damit steht beim Scannen die Oberfläche.
    "lxml",
    "lxml.etree",
    "lxml._elementpath",
]

excludes = [
    "tkinter",          # nur die alte legacy_tkinter_app.py braucht das
    "PIL",              # wird von der neuen App nicht mehr benutzt
    "matplotlib",
    "numpy",
    "pytest",
    "PySide6.QtQuick3D",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtSerialPort",
    "PySide6.QtTest",
]

a = Analysis(
    [str(PROJECT / "main.py")],
    pathex=[str(PROJECT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Reuse",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                  # UPX und QtWebEngine vertragen sich schlecht
    console=False,              # kein schwarzes Konsolenfenster
    disable_windowed_traceback=False,
    icon=str(ICON) if ICON.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Reuse",
)
