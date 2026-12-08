"""Eingebauter Browser auf Basis von QtWebEngine (Chromium).

Nichts verlässt die App: Links, Karten, Videos, Vorschauen und Downloads
werden alle hier gerendert. `createWindow` fängt auch `target="_blank"` ab und
öffnet stattdessen einen neuen Tab in der App.
"""

import json
import secrets
import time
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtNetwork import QNetworkProxy
from PySide6.QtWebEngineCore import (
    QWebEngineContextMenuRequest,
    QWebEngineDownloadRequest,
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineScript,
    QWebEngineSettings,
    QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QLabel, QLineEdit, QMenu, QProgressBar, QTabBar, QWidget

from core import keksglas
from core.blocklists import CATEGORIES, FilterEngine, host_of
from core.media_scraper import seiten_schluessel
from core.paths import profil_dir

from . import icons
from .extensions_popup import BLOCKER_ID, ExtensionsPopup
from .tabstrip import ChromeTabs, TabCloseButton
from .theme import SP_1, SP_2
from .widgets import GhostIconButton, hbox, vbox

SEARCH_TEMPLATE = "https://duckduckgo.com/?q={}"
VIDEO_SUFFIXES = (".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".ogv", ".ts", ".m3u8")
_PROFILE = None


def shared_profile():
    """Ein persistentes Profil für die ganze App (Cookies, Cache, Logins)."""
    global _PROFILE
    if _PROFILE is None:
        storage = profil_dir() / "browser"
        storage.mkdir(parents=True, exist_ok=True)
        _PROFILE = QWebEngineProfile("Reuse")
        _PROFILE.setPersistentStoragePath(str(storage))
        _PROFILE.setCachePath(str(storage / "cache"))
        _PROFILE.setPersistentCookiesPolicy(QWebEngineProfile.AllowPersistentCookies)
        _PROFILE.setHttpUserAgent(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
        s = _PROFILE.settings()
        s.setAttribute(QWebEngineSettings.PluginsEnabled, True)
        s.setAttribute(QWebEngineSettings.FullScreenSupportEnabled, True)
        s.setAttribute(QWebEngineSettings.JavascriptCanOpenWindows, True)
        s.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
        s.setAttribute(QWebEngineSettings.ScrollAnimatorEnabled, True)
        s.setAttribute(QWebEngineSettings.PlaybackRequiresUserGesture, False)
    return _PROFILE


class Keksbruecke:
    """Reicht die Sitzung des eingebauten Browsers an Scanner und yt-dlp weiter.

    Der Render-Browser des Scanners wird von Selenium gesteuert, und das ist ihm
    anzusehen. Eine Zugangsprüfung, die auf Automatisierung achtet, lässt ihn
    stehen — dieselbe Seite geht hier auf, weil dies ein gewöhnlicher Browser
    ist, den ein Mensch bedient. Was er sich dabei an Zutritt erwirbt, hätten
    Scanner und Downloads gern.

    Gesammelt wird am Keksspeicher des Profils, also unabhängig davon, welcher
    Tab gerade offen ist. Mitgegeben werden Kennstring und der aktive Proxy:
    ein Zutrittskeks gilt nur unter beidem, siehe `core/keksglas.py`.
    """

    def __init__(self, panel):
        self._panel = panel
        self._faecher = {}              # Wirt -> {Keksname: Keks}
        store = shared_profile().cookieStore()
        if store is not None:
            store.cookieAdded.connect(self._dazu)
            store.cookieRemoved.connect(self._weg)

    @staticmethod
    def _text(wert):
        """`name()` und `value()` kommen als Bytes, `domain()` als Zeichenkette."""
        return wert if isinstance(wert, str) else bytes(wert).decode("utf-8", "replace")

    def _wirt(self, keks):
        # Der führende Punkt gehört zur Geltung, nicht zum Namen des Wirts.
        return self._text(keks.domain()).lstrip(".").lower()

    def _als_wörterbuch(self, keks):
        """In dieselbe Form bringen, die auch Selenium liefert."""
        ablauf = keks.expirationDate()
        return {
            "name": self._text(keks.name()),
            "value": self._text(keks.value()),
            # Mit führendem Punkt, wenn er da ist: daran hängt, ob der Keks auch
            # für Unterdomains gilt (siehe `keksglas._gilt_fuer`).
            "domain": self._text(keks.domain()),
            "path": keks.path(),
            "secure": keks.isSecure(),
            # Sitzungskekse tragen keinen Ablauf; 0 ist im Netscape-Format das
            # dafür vorgesehene Zeichen.
            "expiry": (int(ablauf.toSecsSinceEpoch())
                       if not keks.isSessionCookie() and ablauf.isValid() else 0),
        }

    def _dazu(self, keks):
        self._eintragen(keks, entfernen=False)

    def _weg(self, keks):
        self._eintragen(keks, entfernen=True)

    def _eintragen(self, keks, entfernen):
        try:
            wirt = self._wirt(keks)
            if not wirt:
                return
            fach = self._faecher.setdefault(wirt, {})
            name = self._text(keks.name())
            if entfernen:
                fach.pop(name, None)
            else:
                fach[name] = self._als_wörterbuch(keks)
            if not fach:
                return
            proxy = self._panel.active_proxy()
            keksglas.merken(wirt, list(fach.values()),
                            shared_profile().httpUserAgent(),
                            proxy.url() if proxy is not None else "")
        except Exception:
            # Ein Keks, der sich nicht lesen lässt, darf das Surfen nicht stören.
            pass


def _wrap_userscript(script):
    """Kapselt ein Userscript so, dass es nur auf passenden URLs läuft.

    QWebEngineScript kennt keine @match-Muster — die Prüfung muss deshalb
    im injizierten Code selbst stattfinden.
    """
    patterns = json.dumps(script.matches or ["*"])
    excludes = json.dumps(script.exclude or [])
    name = json.dumps(script.name)
    return f"""(function() {{
  var __match = function(pat, url) {{
    if (pat === '*' || pat === '<all_urls>') return true;
    var rx = pat.replace(/[.+^${{}}()|[\\]\\\\]/g, '\\\\$&').replace(/\\*/g, '.*');
    try {{ return new RegExp('^' + rx + '$', 'i').test(url); }} catch (e) {{ return false; }}
  }};
  var __url = location.href;
  if ({excludes}.some(function(p) {{ return __match(p, __url); }})) return;
  if (!{patterns}.some(function(p) {{ return __match(p, __url); }})) return;
  try {{
{script.body}
  }} catch (e) {{
    console.error('Userscript ' + {name} + ':', e);
  }}
}})();"""


def _css_injector(css):
    """Hängt das Cosmetic-CSS des Blockers in die Seite ein."""
    return f"""(function() {{
  var s = document.createElement('style');
  s.id = '__reuse_blocker_css';
  s.textContent = {json.dumps(css)};
  (document.head || document.documentElement).appendChild(s);
}})();"""


# Kennzeichen, an dem `WebPage` die Meldungen der Codec-Wache im übrigen
# Konsolenrauschen erkennt. Je Programmstart neu gewürfelt: die Wache läuft in
# einer eigenen Skriptwelt, deren Quelltext keine Seite zu sehen bekommt. Eine
# Seite kann das Kennzeichen also nicht nachmachen und dem Qt-Player keine
# Adressen unterschieben.
_CODEC_MARKE = f"__reuse_codec_{secrets.token_hex(8)}__"


def _codec_wache():
    """Meldet Videos, die am fehlenden H.264 scheitern — aus jedem Rahmen.

    Das PySide6-Wheel bringt Chromium ohne proprietäre Codecs. Ein MP4 mit
    H.264 lädt deshalb an und scheitert dann mit
    `DEMUXER_ERROR_NO_SUPPORTED_STREAMS`; der Player der Seite zeigt daraus
    etwas wie „html5: Video file not found". Die Datei ist da, sie lässt sich
    hier nur nicht dekodieren — der Qt-Player kann sie.

    Gemeldet wird mit `gewollt`:
      * **wahr**, wenn das Video scheitert, während der Nutzer es gerade
        angestossen hat, oder wenn er auf einen schon gescheiterten Player
        klickt. Dann übernimmt der Qt-Player.
      * **falsch**, wenn der Player beim Seitenaufbau vorgeladen hat und dabei
        gescheitert ist. Dann gibt es nur einen Hinweis — ein Fenster, das beim
        Öffnen einer Seite von selbst aufgeht, wäre ein Ärgernis.

    Nach dem Fehler blenden viele Player das `<video>` aus (0×0) und legen ihre
    Meldung darüber. Für den Klick zählt deshalb die nächste Hülle mit Fläche.
    Hintergrundvideos (`loop` und `muted`) bleiben aussen vor: der Knopf über
    einem Titelvideo soll kein Player-Fenster öffnen.
    """
    return """(function () {
  if (document.createElement('video').canPlayType('video/mp4; codecs="avc1.42E01E"')) return;
  var MARKE = %s;
  // So nennt Chromium einen fehlenden Codec. Ein 404 heisst anders und wird
  // nicht übergeben — sofern Chromium überhaupt einen Grund nennt (unten).
  var CODEC = /NO_SUPPORTED_STREAMS|DECODER_ERROR_NOT_SUPPORTED|PIPELINE_ERROR_DECODE/i;
  // Der Behälter, in dem H.264 steckt. Gebraucht, wo Chromium keinen Grund nennt.
  var MP4 = /[.](mp4|m4v|mov)([/?#]|$)/i;
  var gescheitert = [];
  // Wann in *diesem* Rahmen zuletzt jemand geklickt oder getippt hat.
  // `navigator.userActivation` taugt dafür nicht: Chromium teilt die
  // Aktivierung mit allen Rahmen derselben Herkunft. Auf einer Seite mit zehn
  // eingebetteten Playern desselben Anbieters galt ein Klick auf einen damit
  // für alle — und ein Nachbar, der gerade nachlud und scheiterte, öffnete ein
  // zweites Fenster.
  var letzteEingabe = -1e9;
  function merken(e) { if (e.isTrusted) letzteEingabe = performance.now(); }
  document.addEventListener('pointerdown', merken, true);
  document.addEventListener('keydown', merken, true);

  function melden(src, gewollt) {
    console.info(MARKE + JSON.stringify({src: src, seite: location.href, gewollt: gewollt}));
  }

  function flaeche(video) {
    var el = video;
    for (var stufe = 0; el && el !== document.body && stufe < 4; stufe++, el = el.parentElement) {
      var r = el.getBoundingClientRect();
      if (r.width && r.height) return r;
    }
    return null;
  }

  document.addEventListener('error', function (e) {
    var ziel = e.target, video, src;
    if (ziel instanceof HTMLVideoElement) {
      video = ziel;
      src = video.currentSrc || video.src;
      var fehler = video.error;
      if (!fehler || (fehler.code !== 3 && fehler.code !== 4)) return;
      // Den Grund nennt Chromium nur bei Videos derselben Herkunft. Bei
      // fremden bleibt er leer, und ein 404 sieht dann genauso aus —
      // gemessen: dieselbe H.264-Datei meldet im eigenen Rahmen
      // NO_SUPPORTED_STREAMS, von einer anderen Seite aus nichts.
      if (fehler.message ? !CODEC.test(fehler.message) : !MP4.test(src)) return;
    } else if (ziel instanceof HTMLSourceElement && ziel.parentElement instanceof HTMLVideoElement) {
      // Eine <source> scheitert immer ohne Grund.
      video = ziel.parentElement;
      src = ziel.src;
      if (!/mp4|quicktime/i.test(ziel.type) && !MP4.test(src)) return;
    } else {
      return;
    }
    // `blob:` kommt von MSE-Playern — diese Adresse kann niemand ausserhalb holen.
    if (!/^https?:/i.test(src || '') || (video.loop && video.muted)) return;
    var bekannt = gescheitert.filter(function (g) { return g.video === video; })[0];
    if (bekannt) bekannt.src = src; else gescheitert.push({video: video, src: src});
    melden(src, performance.now() - letzteEingabe < 5000);
  }, true);

  document.addEventListener('click', function (e) {
    if (!e.isTrusted || !gescheitert.length) return;
    if (e.target.closest && e.target.closest('a[href]')) return;
    for (var i = gescheitert.length - 1; i >= 0; i--) {
      var g = gescheitert[i], r = g.video.isConnected && flaeche(g.video);
      if (r && e.clientX >= r.left && e.clientX <= r.right &&
          e.clientY >= r.top && e.clientY <= r.bottom) {
        melden(g.src, true);
        return;
      }
    }
  }, true);
})();""" % json.dumps(_CODEC_MARKE)


# Wie `_CODEC_MARKE`, für die Meldungen des Videofinders.
_FINDER_MARKE = f"__reuse_finder_{secrets.token_hex(8)}__"


def _videofinder():
    """Findet das Video unter dem Zeiger — auch unter der Bedienleiste eines Players.

    Eigene Player legen eine Fläche über das `<video>`, auf die jeder Klick
    fällt. Chromium sieht beim Rechtsklick dann nur ein `<div>`, und viele
    Player fangen den Rechtsklick ohnehin ab und zeigen ihr eigenes Menü. Das
    Skript hilft auf drei Wegen:

      * **Bei jedem Rechtsklick** meldet es, welches Video unter dem Zeiger
        liegt. Das Kontextmenü bietet es dann an, obwohl Chromium es nicht sah.
      * **Umschalt + Rechtsklick** bekommt die Seite gar nicht erst zu sehen —
        so wie in Firefox. Chromium zeigt sein Menü, und damit unseres.
      * **Wählen** (`__reuseFinder('an')`): Fadenkreuz, das Video unter dem
        Zeiger wird umrahmt, ein Klick meldet es. Die Seite bekommt keinen der
        Klicks, solange gewählt wird — sonst startete der Player, oder ein Link
        darunter führte weg.

    Läuft in der Skriptwelt der App, nicht in der der Seite: `__reuseFinder`
    ist für die Seite unsichtbar, und sie kann weder wählen noch Meldungen
    fälschen (siehe `_CODEC_MARKE`).
    """
    return """(function () {
  if (window.__reuseFinder) return;
  var MARKE = %s;
  var scharf = false, rahmen = null, stil = null, geplant = false, lx = 0, ly = 0;
  var zuletzt = null;         // das Video des letzten Rechtsklicks

  function melden(daten) {
    console.info(MARKE + JSON.stringify(daten));
  }

  // `elementsFromPoint` sieht unter die Bedienfläche. Manche Player schalten
  // dem Video aber die Trefferprüfung ab (`pointer-events: none`) — dann
  // bleibt nur der Vergleich der Flächen, und ein laufendes Video geht vor.
  function videoAn(x, y) {
    var stapel = document.elementsFromPoint(x, y);
    for (var i = 0; i < stapel.length; i++) {
      if (stapel[i] instanceof HTMLVideoElement) return stapel[i];
      if (stapel[i].shadowRoot) {
        var innen = stapel[i].shadowRoot.elementsFromPoint(x, y);
        for (var j = 0; j < innen.length; j++)
          if (innen[j] instanceof HTMLVideoElement) return innen[j];
      }
    }
    var bestes = null, wert = 0, alle = document.getElementsByTagName('video');
    for (var k = 0; k < alle.length; k++) {
      var r = alle[k].getBoundingClientRect();
      if (x < r.left || x > r.right || y < r.top || y > r.bottom) continue;
      var w = r.width * r.height + (alle[k].paused ? 0 : 1e9);
      if (w > wert) { bestes = alle[k]; wert = w; }
    }
    return bestes;
  }

  function beschreiben(v) {
    var src = v.currentSrc || v.src || '';
    var quelle = !src && v.querySelector('source[src]');
    if (quelle) src = quelle.src;
    return {src: src, seite: location.href, titel: document.title};
  }

  function rahmenZeigen(v) {
    var r = v && v.getBoundingClientRect();
    if (!r || !r.width || !r.height) {
      if (rahmen) rahmen.style.display = 'none';
      return;
    }
    if (!rahmen) {
      rahmen = document.createElement('div');
      rahmen.style.cssText = 'position:fixed;z-index:2147483647;pointer-events:none;' +
        'box-sizing:border-box;border:3px solid #4c8dff;border-radius:6px;' +
        'background:rgba(76,141,255,.18);box-shadow:0 0 0 1px rgba(0,0,0,.5);';
      document.documentElement.appendChild(rahmen);
    }
    rahmen.style.left = r.left + 'px';
    rahmen.style.top = r.top + 'px';
    rahmen.style.width = r.width + 'px';
    rahmen.style.height = r.height + 'px';
    rahmen.style.display = 'block';
  }

  function schalten(an) {
    scharf = an;
    if (scharf && !stil) {
      stil = document.createElement('style');
      stil.textContent = 'html, html * { cursor: crosshair !important; }';
      document.documentElement.appendChild(stil);
    }
    if (!scharf) {
      if (stil) stil.remove();
      if (rahmen) rahmen.remove();
      stil = rahmen = null;
    }
  }

  window.__reuseFinder = function (befehl) {
    if (befehl === 'an' || befehl === 'aus') schalten(befehl === 'an');
    else if (befehl === 'pause' && zuletzt) zuletzt.pause();
    return scharf;
  };

  function schlucken(e) {
    if (!scharf || !e.isTrusted) return false;
    e.preventDefault();
    e.stopImmediatePropagation();
    return true;
  }

  window.addEventListener('contextmenu', function (e) {
    if (!e.isTrusted) return;
    if (schlucken(e)) {                     // Rechtsklick beim Wählen: aufhören
      melden({art: 'abbruch'});
      return;
    }
    zuletzt = videoAn(e.clientX, e.clientY);
    melden({art: 'zeiger', video: zuletzt ? beschreiben(zuletzt) : null});
    if (e.shiftKey) e.stopImmediatePropagation();
  }, true);

  // Manche Player öffnen ihr Menü schon beim Drücken der rechten Taste.
  ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'auxclick'].forEach(function (typ) {
    window.addEventListener(typ, function (e) {
      if (schlucken(e)) return;
      if (e.isTrusted && e.button === 2 && e.shiftKey) e.stopImmediatePropagation();
    }, true);
  });
  ['dblclick', 'touchstart', 'touchend'].forEach(function (typ) {
    window.addEventListener(typ, schlucken, true);
  });

  window.addEventListener('click', function (e) {
    if (!schlucken(e)) return;
    var v = videoAn(e.clientX, e.clientY);
    if (v) v.pause();                       // sonst liefe der Ton doppelt
    melden({art: 'gewaehlt', video: v ? beschreiben(v) : null});
  }, true);

  window.addEventListener('mousemove', function (e) {
    if (!scharf || !e.isTrusted) return;
    lx = e.clientX;
    ly = e.clientY;
    if (geplant) return;
    geplant = true;
    requestAnimationFrame(function () {
      geplant = false;
      if (scharf) rahmenZeigen(videoAn(lx, ly));
    });
  }, true);

  window.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && schlucken(e)) melden({art: 'abbruch'});
  }, true);
})();""" % json.dumps(_FINDER_MARKE)


def _herkunft(url):
    """`https://wirt:port` — so meldet Chromium, wer eine Anfrage stellte."""
    teile = urlparse(url or "")
    return f"{teile.scheme}://{teile.netloc}".lower() if teile.netloc else ""


def normalize_url(text, search_template=SEARCH_TEMPLATE):
    """Macht aus Nutzereingaben eine URL — oder eine Web-Suche."""
    text = (text or "").strip()
    if not text:
        return None
    if text.startswith(("http://", "https://", "file://", "about:", "data:", "qrc:")):
        return QUrl(text)
    if text.startswith("localhost") or text.startswith("127.0.0.1"):
        return QUrl("http://" + text)
    looks_like_host = (
        "." in text
        and " " not in text
        and not text.startswith(".")
        and not text.endswith(".")
    )
    if looks_like_host:
        return QUrl("https://" + text)
    return QUrl((search_template or SEARCH_TEMPLATE).format(quote_plus(text)))


class BlockingInterceptor(QWebEngineUrlRequestInterceptor):
    """Fragt für jede Anfrage die Filter-Engine und zählt Treffer je Seite.

    Nebenbei merkt er sich, welche Videos die Player einer Seite nachladen —
    siehe `strom_fuer`.
    """

    STROM_ENDUNGEN = (".m3u8", ".mpd")
    DATEI_ENDUNGEN = (".mp4", ".m4v", ".mov", ".webm", ".mkv")
    STROEME_JE_SEITE = 40
    STROEME_SEITEN = 30

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.blocked_count = 0
        self.per_host = {}      # seiten-host -> {kategorie: anzahl}
        self.do_not_track = True
        self._stroeme = {}      # seiten-adresse -> [(rang, adresse, herkunft)]

    def _mitlesen(self, info):
        """Videoverzeichnisse und -dateien mitschreiben, die eine Seite lädt."""
        url = info.requestUrl()
        if url.scheme() not in ("http", "https"):
            return
        seite = info.firstPartyUrl().toString()
        typ = info.resourceType()
        if typ == QWebEngineUrlRequestInfo.ResourceType.ResourceTypeMainFrame:
            self._stroeme.pop(seite, None)          # neu geladen: von vorn
            return
        pfad = url.path().lower()
        if pfad.endswith(self.STROM_ENDUNGEN):
            rang = 0
        elif (typ == QWebEngineUrlRequestInfo.ResourceType.ResourceTypeMedia
              or pfad.endswith(self.DATEI_ENDUNGEN)):
            rang = 1
        else:
            return
        adresse = url.toString()
        liste = self._stroeme.pop(seite, [])
        # Zurück ans Ende: so fällt beim Kürzen die Seite heraus, die am
        # längsten nichts mehr geladen hat.
        self._stroeme[seite] = liste
        if len(liste) < self.STROEME_JE_SEITE and all(e[1] != adresse for e in liste):
            liste.append((rang, adresse, _herkunft(info.initiator().toString())))
        while len(self._stroeme) > self.STROEME_SEITEN:
            self._stroeme.pop(next(iter(self._stroeme)))

    def strom_fuer(self, seite, rahmen=""):
        """Was der Player auf `seite` geladen hat — die beste Wahl, oder None.

        Für Videos mit `blob:`-Adresse: die hat sich der Player selbst gebaut,
        aus einem Verzeichnis (HLS/DASH), das er vorher geholt hat. Gilt sie
        ausserhalb der Seite nicht, ist dieses Verzeichnis der Weg dorthin.

        Verzeichnisse vor Dateien, und von beiden das erste: ein Master-
        Verzeichnis wird vor seinen Qualitätsstufen geholt. Stammt die Anfrage
        aus dem Rahmen des gewählten Videos, geht sie vor — eine Werbung in
        einem anderen Rahmen soll nicht gewinnen.
        """
        liste = self._stroeme.get(seite) or []
        if rahmen:
            eigen = [e for e in liste if e[2] == _herkunft(rahmen)]
            liste = eigen or liste
        return min(liste, key=lambda e: e[0])[1] if liste else None

    def reset_host(self, host):
        self.per_host.pop(host, None)

    def counts_for(self, host):
        return self.per_host.get(host, {})

    def total_for(self, host):
        return sum(self.per_host.get(host, {}).values())

    def interceptRequest(self, info):
        if self.do_not_track:
            info.setHttpHeader(b"DNT", b"1")
            info.setHttpHeader(b"Sec-GPC", b"1")
        try:
            self._mitlesen(info)
        except Exception:
            pass                # Mitlesen darf nie eine Anfrage aufhalten

        if not self.engine.enabled:
            return
        page_host = ""
        try:
            page_host = info.firstPartyUrl().host().lower()
        except Exception:
            pass

        # Den Host direkt weiterreichen statt die ganze Adresse: Qt hat sie
        # bereits zerlegt, und dieser Pfad läuft im GUI-Thread — bei einer
        # Nachrichtenseite mehrere hundert Mal je Aufbau.
        category = self.engine.block_host(info.requestUrl().host().lower(), page_host)
        if not category:
            return

        info.block(True)
        self.blocked_count += 1
        bucket = self.per_host.setdefault(page_host, {})
        bucket[category] = bucket.get(category, 0) + 1


class WebPage(QWebEnginePage):
    """Page, die neue Fenster in App-Tabs umleitet und JS-Rauschen schluckt."""

    def __init__(self, profile, panel, parent=None):
        super().__init__(profile, parent)
        self._panel = panel
        self.proxyAuthenticationRequired.connect(self._on_proxy_auth)

    def createWindow(self, _window_type):
        view = self._panel.new_tab(focus=True)
        return view.page()

    def javaScriptConsoleMessage(self, level, message, line, source):
        # Alles geschluckt — bis auf die Meldungen von Codec-Wache und Videofinder.
        for marke, ziel in ((_CODEC_MARKE, self._panel.video_ohne_codec),
                            (_FINDER_MARKE, self._panel.finder_meldung)):
            if not message.startswith(marke):
                continue
            try:
                daten = json.loads(message[len(marke):])
            except ValueError:
                return
            if isinstance(daten, dict):
                ziel(self, daten)
            return

    def _on_proxy_auth(self, _url, authenticator, _proxy_host):
        """Zugangsdaten für authentifizierte Proxys nachreichen."""
        proxy = self._panel.active_proxy()
        if proxy and proxy.username:
            authenticator.setUser(proxy.username)
            authenticator.setPassword(proxy.password)


class BrowserView(QWebEngineView):
    # So lange gilt die Meldung des Videofinders als die zum Rechtsklick.
    ZEIGER_FRIST = 2.0

    def __init__(self, panel, parent=None):
        super().__init__(parent)
        self._panel = panel
        self.zeiger = (None, 0.0)       # Video unter dem letzten Rechtsklick, Zeitpunkt
        self.menue_zeit = 0.0           # wann zuletzt unser Menü aufging
        self.setPage(WebPage(shared_profile(), panel, self))

    def _zeiger_video(self):
        """Was der Videofinder beim Rechtsklick unter dem Zeiger fand — oder None."""
        video, wann = self.zeiger
        return video if time.monotonic() - wann < self.ZEIGER_FRIST else None

    def contextMenuEvent(self, event):
        """Chromiums Standardmenü, ergänzt um das, was diese App ausmacht.

        Chromium bringt nur Browser-Handgriffe mit: Bild speichern, Adresse
        kopieren. Was hier fehlt, ist der Weg zurück in die App — ein Bild in
        einem eigenen Tab ansehen, eine Seite in den Scanner geben, ein Video
        an den Qt-Player reichen, dem anders als Chromium der H.264-Codec
        beiliegt.

        Die eigenen Einträge stehen **oben**, durch einen Trenner abgesetzt:
        wer sie sucht, findet sie an derselben Stelle, ohne an zwölf
        Standardeinträgen vorbeizulesen.
        """
        self.menue_zeit = time.monotonic()
        menu = self.createStandardContextMenu()
        # Erst sammeln, dann von hinten nach vorn einsetzen: `insertAction`
        # schiebt vor ein bestehendes Element, und nur so bleibt die
        # Reihenfolge die, in der sie hier steht.
        eigene = []

        # Chromium sieht nur, was direkt unter dem Zeiger liegt — bei einem
        # eigenen Player ist das dessen Bedienfläche. Der Videofinder hat
        # darunter nachgesehen, und er weiss auch, in welchem Rahmen: das ist
        # der Referer, den ein Hotlink-Schutz sehen will. Eine `blob:`-Adresse
        # löst `video_uebernehmen` auf; weiterreichen lässt sie sich nicht.
        video = self._video_url()
        gefunden = None if video else self._zeiger_video()
        if gefunden and str(gefunden.get("src") or "").startswith(("http://", "https://")):
            video = gefunden["src"]

        # Das Video der Seite hält erst an, wenn es wirklich übergeben wird —
        # ein Rechtsklick allein soll es nicht stoppen. Sonst liefe der Ton
        # doppelt.
        if gefunden:
            abspielen = lambda b=gefunden: self._panel.video_uebernehmen(self.page(), b)  # noqa: E731
        else:
            abspielen = lambda u=video: self._panel.request_video_player(u)  # noqa: E731
        if video or gefunden:
            eigene.append(("play", "Video im Player öffnen",
                           lambda: (self._panel.seitenvideo_anhalten(self), abspielen())))
        if video:
            eigene.append(("plus", "Video in den Sammelkorb legen",
                           lambda u=video: self._panel.korb_einlegen.emit([u])))

        bild = self._bild_url()
        if bild:
            eigene.append(("image", "Bild in neuem Tab öffnen",
                           lambda u=bild: self._panel.open_url(u, new_tab=True)))
            eigene.append(("download", "Bild in den Zielordner laden",
                           lambda u=bild: self._panel.medien_laden.emit([u])))
            eigene.append(("plus", "In den Sammelkorb legen",
                           lambda u=bild: self._panel.korb_einlegen.emit([u])))
            eigene.append(("search", "Bild-Adresse scannen",
                           lambda u=bild: self._panel.scan_requested.emit(u)))

        # Für Bild *und* Video: die Frage „warum fehlt das im Scan?" stellt sich
        # bei beiden, und sie ist von hier aus am schnellsten beantwortet — die
        # Adresse liegt schon vor, man muss sie nirgends hinkopieren.
        pruefling = bild or video
        if pruefling:
            eigene.append(("help-circle", "Würde der Scanner das nehmen?",
                           lambda u=pruefling: self._panel.pruefung_angefragt.emit(u)))

        auswahl = (self.selectedText() or "").strip()
        if auswahl:
            kurz = auswahl if len(auswahl) <= 28 else auswahl[:25] + "…"
            eigene.append(("search", f'„{kurz}" im Web suchen',
                           lambda t=auswahl: self._panel.suche_starten(t)))

        seite = self.url().toString()
        if seite:
            # Für den Player, der den Rechtsklick selbst behält: von hier aus
            # (neben dem Player) wählen, dann auf ihn klicken.
            if not (video or gefunden):
                eigene.append(("play", "Video auf der Seite wählen …\tAlt+V",
                               self._panel.video_waehlen))
            eigene.append(("image", "Alle Bilder dieser Seite übernehmen",
                           lambda: self._seiten_bilder_sammeln(in_korb=False)))
            eigene.append(("plus", "Alle Bilder dieser Seite in den Sammelkorb",
                           lambda: self._seiten_bilder_sammeln(in_korb=True)))
            eigene.append(("search", "Diese Seite scannen",
                           lambda u=seite: self._panel.scan_requested.emit(u)))
            eigene.append(("copy", "Seiten-Adresse kopieren",
                           lambda u=seite: QGuiApplication.clipboard().setText(u)))

        zuerst = menu.actions()[0] if menu.actions() else None
        if eigene:
            for symbol, text, tat in eigene:
                eintrag = QAction(self._panel._menu_icon(symbol), text, menu)
                eintrag.triggered.connect(lambda _=False, f=tat: f())
                menu.insertAction(zuerst, eintrag)

        # Sperren steht als Untermenü darunter — die Wahl der Reichweite
        # gehört an die Stelle, an der man sperrt, nicht in einen Dialog
        # danach. Siehe `_sperr_menue` auf der Medien-Seite: ein einzelner
        # Knopf machte jede Sperre stillschweigend zu einer dauerhaften.
        if bild or video:
            self._sperr_untermenue(menu, zuerst, bild or video)
        if zuerst is not None and (eigene or bild or video):
            menu.insertSeparator(zuerst)

        menu.popup(event.globalPos())

    def _sperr_untermenue(self, menu, vor, url):
        """„Sperren ▸ dauerhaft / nur hier / nur in diesem Scan"."""
        symbol = self._panel._menu_icon("slash")
        unter = QMenu("Adresse sperren", menu)
        unter.setIcon(symbol)
        wirt = seiten_schluessel(self.url().toString())
        unter.addAction(symbol, "… dauerhaft",
                        lambda: self._panel.sperren_angefragt.emit(url, "dauerhaft"))
        if wirt:
            unter.addAction(self._panel._menu_icon("globe"), f"… nur auf {wirt}",
                            lambda: self._panel.sperren_angefragt.emit(url, "seite"))
        unter.addAction(self._panel._menu_icon("clock"), "… nur in diesem Scan",
                        lambda: self._panel.sperren_angefragt.emit(url, "scan"))
        menu.insertMenu(vor, unter)

    def _seiten_bilder_sammeln(self, in_korb=False):
        """Alle Bildadressen des aufgebauten DOM einsammeln.

        Anders als „Diese Seite scannen": hier wird nichts gecrawlt und nichts
        neu geladen, sondern genommen, was der Browser gerade zeigt. Bei einer
        Seite, die man von Hand durchgescrollt hat, ist das oft genau das, was
        ein Scan nicht wieder hinbekommt.

        `currentSrc` vor `src`: bei einem `srcset` steht dort die Fassung, die
        der Browser tatsächlich geladen hat — also die in der richtigen Grösse
        für dieses Fenster, nicht der Platzhalter aus dem Quelltext.
        """
        js = """
        (function () {
            const raus = [];
            for (const img of document.images) {
                const u = img.currentSrc || img.src;
                if (u && u.startsWith('http')) raus.push(u);
            }
            // Als JSON: PySide6 reicht Listen aus runJavaScript nicht durch,
            // sie kämen als leerer Text an — und der Menüpunkt täte nichts.
            return JSON.stringify(Array.from(new Set(raus)));
        })();
        """
        self.page().runJavaScript(
            js, 0, lambda roh: self._bilder_weiterreichen(
                json.loads(roh) if isinstance(roh, str) and roh else [], in_korb))

    def _bilder_weiterreichen(self, adressen, in_korb):
        if not adressen:
            return
        signal = (self._panel.korb_einlegen if in_korb
                  else self._panel.medien_gefunden)
        signal.emit(list(adressen))

    def _bild_url(self):
        """Die Bildadresse unter dem Mauszeiger — oder nichts."""
        anfrage = self.lastContextMenuRequest()
        if anfrage is None:
            return ""
        if anfrage.mediaType() == QWebEngineContextMenuRequest.MediaType.MediaTypeImage:
            return anfrage.mediaUrl().toString()
        return ""

    def _video_url(self):
        """Die Videoadresse unter dem Mauszeiger — oder nichts."""
        anfrage = self.lastContextMenuRequest()
        if anfrage is None:
            return ""

        if anfrage.mediaType() == QWebEngineContextMenuRequest.MediaType.MediaTypeVideo:
            adresse = anfrage.mediaUrl().toString()
            if adresse:
                return adresse

        # Auch ein Link auf eine Videodatei zählt — dahinter steckt dasselbe.
        for kandidat in (anfrage.linkUrl().toString(), self.url().toString()):
            pfad = urlparse(kandidat).path.lower()
            if pfad.endswith(VIDEO_SUFFIXES):
                return kandidat
        return ""


class SecurityButton(GhostIconButton):
    """Das Seiten-Symbol links in der Omnibox — anklickbar wie in Chrome.

    Die Farbe kommt vom Verbindungszustand (grünes Schloss, gelbe Warnung),
    nicht aus der Palette wie beim GhostIconButton.
    """

    def __init__(self, on_click=None):
        super().__init__("info", "Seiten-Info", size=14, on_click=on_click)
        self.setObjectName("omniboxIcon")
        self._state_color = None
        self._refresh_icon()

    def set_state(self, icon_name, color, tooltip):
        self._state_color = color
        self.setToolTip(tooltip)
        self._icon_name = icon_name
        self._refresh_icon()

    def _refresh_icon(self):
        if not self._icon_name:
            return
        c = getattr(self, "_colors", None) or {}
        farbe = self._state_color or c.get("text_muted", "#8b99ad")
        self.setIcon(icons.icon(self._icon_name, farbe, self._icon_size))


class BrowserPanel(QWidget):
    """Vollwertiger Tab-Browser als normales Widget."""

    status_message = Signal(str, str)      # text, level
    title_changed = Signal(str)
    extensions_requested = Signal()
    proxies_requested = Signal()
    settings_requested = Signal()
    history_requested = Signal()
    downloads_requested = Signal()
    blocker_changed = Signal()             # Allowlist im Schild-Menü geändert
    extensions_changed = Signal(dict)      # Ein/Aus und Pins aus dem Panel
    video_requested = Signal(str, str)     # videoadresse, seitenadresse (als Referer)
    # Ein Video, dessen Adresse erst gesucht werden muss: seite, referer
    seite_aufloesen = Signal(str, str)
    scan_requested = Signal(str)           # Adresse aus dem Kontextmenü an den Scanner
    pruefung_angefragt = Signal(str)       # „Würde der Scanner das nehmen?"
    medien_laden = Signal(list)            # Adressen sofort in den Zielordner
    medien_gefunden = Signal(list)         # Adressen in die Trefferliste übernehmen
    sperren_angefragt = Signal(str, str)   # adresse, reichweite
    korb_einlegen = Signal(list)           # Adressen in den Sammelkorb
    korb_oeffnen = Signal()                # Korbfenster zeigen

    def __init__(self, parent=None, download_dir=None, home_html_provider=None,
                 history=None, downloads=None):
        super().__init__(parent)
        self._colors = None
        self._download_dir = Path(download_dir) if download_dir else Path.home() / "Downloads"
        self._home_html_provider = home_html_provider
        self._proxy_pool = None
        self._active_proxy = None
        self._auto_rotate = False
        self._interceptor = None
        # Sammelt ab jetzt jede Sitzung, die hier zustande kommt, und stellt sie
        # Scanner und Downloads zur Verfügung. Muss vor dem ersten Tab stehen —
        # was vorher an Keksen käme, sähe sie nicht.
        self._keksbruecke = Keksbruecke(self)
        self.filters = FilterEngine()
        self.history = history
        self.downloads = downloads
        self.search_template = SEARCH_TEMPLATE
        self._scripts = []          # alle bekannten Userscripts (auch die aus)
        self._pinned = []           # angeheftete Einträge, ids wie im Panel
        self._popup = None
        self._codec_letzte = ("", 0.0)      # zuletzt übergebenes Video, Zeitpunkt
        self._codec_hinweise = set()        # Seiten, auf denen schon ein Hinweis kam
        self._waehlt = None                 # der Tab, in dem gerade ein Video gewählt wird
        self._menue_hinweise = set()        # Wirte, auf denen der Tipp zu Umschalt kam

        root = vbox(self, spacing=0)

        # --- Tableiste ganz oben (wie in Chrome) -------------------------
        self.tabs = ChromeTabs()
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.newTabRequested.connect(self.new_tab_page)
        root.addWidget(self.tabs.strip())

        # --- Werkzeugleiste darunter ------------------------------------
        bar = QWidget()
        bar.setObjectName("browserToolbar")
        bar.setFixedHeight(44)
        # Oben knapper als unten: die Leiste über uns ist eng, die ganze Reihe
        # (Navigation, Omnibox, Icons rechts) rückt so einen Tick nach oben.
        bl = hbox(bar, margins=(SP_2, SP_1, SP_2, SP_2), spacing=SP_1)

        self.btn_back = GhostIconButton("arrow-left", "Zurück  (Alt+←)", on_click=self._go_back)
        self.btn_forward = GhostIconButton("arrow-right", "Vorwärts  (Alt+→)", on_click=self._go_forward)
        self.btn_reload = GhostIconButton("refresh", "Neu laden  (F5)", on_click=self._reload_or_stop)
        self.btn_home = GhostIconButton("home", "Startseite", on_click=self.go_home)
        for b in (self.btn_back, self.btn_forward, self.btn_reload, self.btn_home):
            b.setObjectName("navIcon")
            bl.addWidget(b)

        # Omnibox: Sicherheitssymbol + Eingabe in einer gemeinsamen Pille
        omnibox = QWidget()
        omnibox.setObjectName("omnibox")
        ol = hbox(omnibox, margins=(SP_2 + 2, 0, SP_2, 0), spacing=SP_2)

        self.btn_security = SecurityButton(on_click=self._show_site_info)
        ol.addWidget(self.btn_security)

        self.address = QLineEdit()
        self.address.setObjectName("omniboxInput")
        self.address.setPlaceholderText("Suchen oder Adresse eingeben")
        self.address.returnPressed.connect(self._navigate_from_address)
        ol.addWidget(self.address, 1)

        # Ohne Lambda bekäme der Slot das `checked`-Flag von clicked() als Anker.
        self.btn_shield = GhostIconButton("shield", "Blocker", size=15,
                                          on_click=lambda: self._show_shield_menu())
        self.btn_shield.setObjectName("omniboxIcon")
        ol.addWidget(self.btn_shield)

        self.lbl_blocked = QLabel("")
        self.lbl_blocked.setObjectName("blockCounter")
        self.lbl_blocked.hide()
        ol.addWidget(self.lbl_blocked)

        self.omnibox = omnibox
        self.address.installEventFilter(self)
        bl.addWidget(omnibox, 1)

        # Angeheftete Erweiterungen — wie die Icon-Reihe rechts in Chrome
        self.ext_bar = QWidget()
        self.ext_layout = hbox(self.ext_bar, spacing=0)
        self._pin_buttons = []
        bl.addWidget(self.ext_bar)

        self.btn_extensions = GhostIconButton("puzzle", "Erweiterungen  (Strg+E)",
                                              on_click=lambda: self._show_extensions_popup())
        # Öffnet direkt das Proxy-Fenster: das ist die einzige Stelle, an der
        # Proxys gesteuert werden. Ein Zwischenmenü hier hätte denselben
        # Zustand ein zweites Mal angezeigt.
        self.btn_proxy = GhostIconButton("route", "Proxys  (Strg+P)",
                                         on_click=self.proxies_requested.emit)
        # Der Korb steht in der Leiste, nicht im Menü: seine Zahl ist der
        # eigentliche Inhalt. Ein Korb, in den man hineinsehen muss, um zu
        # wissen, ob etwas drin ist, hätte den halben Nutzen.
        self.btn_korb = GhostIconButton("shopping-bag", "Sammelkorb",
                                        on_click=self.korb_oeffnen.emit)
        self.btn_menu = GhostIconButton("more", "Menü", on_click=self._show_main_menu)
        for b in (self.btn_extensions, self.btn_korb, self.btn_proxy, self.btn_menu):
            b.setObjectName("navIcon")
            bl.addWidget(b)

        root.addWidget(bar)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(3)
        self.progress.setRange(0, 100)
        self.progress.hide()
        root.addWidget(self.progress)

        root.addWidget(self.tabs.content(), 1)

        shared_profile().downloadRequested.connect(self._on_download)

        # Der Interceptor blockt auch nach dem Laden weiter (XHR, Lazy Loading).
        # Ein leiser Takt hält den Schild-Zähler aktuell. Er läuft nur, solange
        # der Browser auch zu sehen ist — auf der Medien- oder Lead-Seite gäbe
        # es sonst jede Sekunde Arbeit für eine Anzeige, die niemand sieht
        # (siehe `showEvent`/`hideEvent`).
        self._shield_timer = QTimer(self)
        self._shield_timer.setInterval(1200)
        self._shield_timer.timeout.connect(self._sync_shield)
        if self.isVisible():
            self._shield_timer.start()

        self._install_shortcuts()

    def showEvent(self, event):
        super().showEvent(event)
        # Der Takt entsteht ganz am Ende des Aufbaus — ein früher Aufruf träfe
        # sonst auf eine Leiste, die es noch gar nicht gibt.
        if getattr(self, "_shield_timer", None) is None:
            return
        self._sync_shield()             # der Zähler kann sich unterdessen bewegt haben
        self._shield_timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        if getattr(self, "_shield_timer", None) is not None:
            self._shield_timer.stop()

    def eventFilter(self, obj, event):
        """Fokusring der Omnibox — Chrome hebt die Leiste beim Tippen hervor."""
        if obj is self.address and event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            focused = event.type() == QEvent.FocusIn
            self.omnibox.setProperty("focused", "true" if focused else "false")
            self.omnibox.style().unpolish(self.omnibox)
            self.omnibox.style().polish(self.omnibox)
            if focused:
                self.address.selectAll()
        return super().eventFilter(obj, event)

    # -- Menüs -------------------------------------------------------------

    def _menu_icon(self, name):
        color = (self._colors or {}).get("text_muted", "#8b99ad")
        return icons.icon(name, color, 15)

    def _show_main_menu(self):
        """Das ⋮-Menü — Aufbau an Chrome angelehnt."""
        menu = QMenu(self)
        menu.addAction(self._menu_icon("plus"), "Neuer Tab\tStrg+T",
                       lambda: self.new_tab_page())
        menu.addSeparator()
        menu.addAction(self._menu_icon("clock"), "Verlauf\tStrg+H",
                       self.history_requested.emit)
        menu.addAction(self._menu_icon("download"), "Downloads\tStrg+J",
                       self.downloads_requested.emit)
        menu.addAction(self._menu_icon("puzzle"), "Erweiterungen\tStrg+E",
                       lambda: self._show_extensions_popup())
        menu.addAction(self._menu_icon("shield"), "Proxys\tStrg+P",
                       self.proxies_requested.emit)
        menu.addSeparator()

        zoom = menu.addMenu("Zoom")
        view = self.current_view()
        level = int((view.zoomFactor() if view else 1.0) * 100)
        zoom.addAction(f"Aktuell: {level} %").setEnabled(False)
        zoom.addSeparator()
        zoom.addAction(self._menu_icon("zoom-in"), "Vergrössern\tStrg++",
                       lambda: self._zoom(0.1))
        zoom.addAction(self._menu_icon("zoom-out"), "Verkleinern\tStrg+-",
                       lambda: self._zoom(-0.1))
        zoom.addAction("Zurücksetzen\tStrg+0", lambda: self._set_zoom(1.0))

        menu.addAction(self._menu_icon("search"), "Auf Seite suchen …\tStrg+F",
                       self._prompt_find)
        menu.addAction(self._menu_icon("play"), "Video auf der Seite wählen …\tAlt+V",
                       self.video_waehlen)
        menu.addSeparator()
        menu.addAction(self._menu_icon("trash"), "Browserdaten löschen …\tStrg+Shift+Entf",
                       self.settings_requested.emit)
        menu.addAction(self._menu_icon("sliders"), "Browser-Einstellungen …",
                       self.settings_requested.emit)
        menu.exec(self.btn_menu.mapToGlobal(self.btn_menu.rect().bottomLeft()))

    def _show_shield_menu(self, anchor=None):
        """Blocker-Status für die aktuelle Seite, wie das Schild in uBlock."""
        anchor = anchor or self.btn_shield
        host = self._current_host()
        menu = QMenu(self)

        if not self.filters.enabled:
            menu.addAction("Blocker ist ausgeschaltet").setEnabled(False)
            menu.addSeparator()
            menu.addAction(self._menu_icon("shield"), "Blocker einschalten",
                           lambda: self._set_blocker_enabled(True))
            menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
            return

        counts = self._interceptor.counts_for(host) if self._interceptor else {}
        total = sum(counts.values())
        header = menu.addAction(f"{total} Anfragen auf {host or 'dieser Seite'} blockiert")
        header.setEnabled(False)
        if counts:
            menu.addSeparator()
            for key, count in sorted(counts.items(), key=lambda kv: -kv[1]):
                label = CATEGORIES.get(key, (key,))[0] if key in CATEGORIES else key
                entry = menu.addAction(f"   {label}: {count}")
                entry.setEnabled(False)

        menu.addSeparator()
        allowed = self.filters.is_allowlisted(host)
        if allowed:
            menu.addAction(self._menu_icon("shield"), "Blocker hier wieder aktivieren",
                           lambda: self._toggle_site_allow(host, False))
        else:
            menu.addAction(self._menu_icon("slash"), "Auf dieser Seite pausieren",
                           lambda: self._toggle_site_allow(host, True))
        menu.addAction(self._menu_icon("power"), "Blocker ganz ausschalten",
                       lambda: self._set_blocker_enabled(False))
        menu.addSeparator()
        menu.addAction(self._menu_icon("sliders"), "Blocker-Einstellungen …",
                       self.extensions_requested.emit)
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    def _toggle_site_allow(self, host, allow):
        if not host:
            return
        self.filters.seite_erlauben(host, allow)
        if allow:
            self.status_message.emit(f"Blocker auf {host} pausiert", "info")
        else:
            self.status_message.emit(f"Blocker auf {host} wieder aktiv", "success")
        self.blocker_changed.emit()
        view = self.current_view()
        if view:
            view.reload()

    def _prompt_find(self):
        from PySide6.QtWidgets import QInputDialog
        text, ok = QInputDialog.getText(self, "Auf Seite suchen", "Suchbegriff:")
        view = self.current_view()
        if ok and view:
            view.findText(text)

    def _current_host(self):
        view = self.current_view()
        return host_of(view.url().toString()) if view else ""

    # -- Erweiterungs-Panel ------------------------------------------------

    def set_userscripts(self, scripts, pinned=None):
        """Merkt sich alle bekannten Skripte — auch die abgeschalteten.

        Das Panel muss sie zeigen können, `apply_extensions` injiziert nur die
        aktiven.
        """
        self._scripts = list(scripts or [])
        if pinned is not None:
            self._pinned = list(pinned)
        self._rebuild_pinned()

    def _blocker_summary(self):
        if not self.filters.enabled:
            return "Aus"
        host = self._current_host()
        if self.filters.is_allowlisted(host):
            return f"Auf {host} pausiert"
        total = self._interceptor.total_for(host) if self._interceptor else 0
        return f"{total} Anfragen hier blockiert · {self.filters.rule_count()} Regeln"

    def _show_extensions_popup(self, anchor=None):
        """Öffnet das Panel — oder schliesst es, wenn es schon offen ist."""
        anchor = anchor or self.btn_extensions

        if self._popup is not None:
            try:
                if self._popup.isVisible():
                    self._popup.close()
                    self._popup = None
                    return
            except RuntimeError:
                pass
            self._popup = None

        popup = ExtensionsPopup(self._scripts, self._pinned, self.filters.enabled,
                                self._blocker_summary(), self._colors or {}, self)
        popup.state_changed.connect(self._on_popup_state)
        popup.manage_requested.connect(self.extensions_requested.emit)
        popup.setAttribute(Qt.WA_DeleteOnClose)
        popup.destroyed.connect(lambda: self._forget_popup(popup))
        self._popup = popup
        popup.show_under(anchor)

    def _forget_popup(self, popup):
        """Identitätsvergleich, damit ein neu geöffnetes Panel nicht mit
        aufgeräumt wird, wenn das alte verzögert stirbt."""
        if self._popup is popup:
            self._popup = None

    def _on_popup_state(self, payload):
        """Panel-Schalter sofort wirksam machen und nach oben melden."""
        vorher = {s.filename for s in self._scripts if not s.enabled}

        self._pinned = list(payload.get("extensions_pinned") or [])
        disabled = set(payload.get("extensions_disabled") or [])
        for script in self._scripts:
            script.enabled = script.filename not in disabled
        self.filters.enabled = bool(payload.get("blocker_enabled", self.filters.enabled))

        self.apply_extensions(self._scripts)
        self._rebuild_pinned()
        self._sync_shield()
        self.extensions_changed.emit(payload)

        # Ein umgelegter Skript-Schalter tut auf der offenen Seite sichtbar
        # nichts — injiziert wird beim Laden. Ohne Hinweis wirkt das kaputt.
        if disabled != vorher:
            self.status_message.emit(
                "Userscripts geändert — wirkt beim nächsten Laden der Seite", "info")

    def _set_blocker_enabled(self, enabled):
        self.filters.enabled = bool(enabled)
        self._sync_shield()
        self._rebuild_pinned()
        self.extensions_changed.emit({
            "blocker_enabled": bool(enabled),
            "extensions_disabled": sorted(s.filename for s in self._scripts if not s.enabled),
            "extensions_pinned": list(self._pinned),
        })
        self.status_message.emit(
            "Blocker eingeschaltet" if enabled else "Blocker ausgeschaltet",
            "success" if enabled else "info")
        view = self.current_view()
        if view:
            view.reload()

    def _script_by_file(self, filename):
        return next((s for s in self._scripts if s.filename == filename), None)

    def _rebuild_pinned(self):
        """Baut die Icon-Reihe der angehefteten Erweiterungen neu auf."""
        for btn in self._pin_buttons:
            self.ext_layout.removeWidget(btn)
            btn.deleteLater()
        self._pin_buttons = []

        for ident in self._pinned:
            if ident == BLOCKER_ID:
                btn = GhostIconButton("shield" if self.filters.enabled else "slash",
                                      f"Werbe- & Trackerblocker — {self._blocker_summary()}")
                btn.clicked.connect(lambda _=False, b=btn: self._show_shield_menu(b))
            else:
                script = self._script_by_file(ident)
                if script is None:
                    continue
                state = "aktiv" if script.enabled else "aus"
                btn = GhostIconButton(icons.resolve(script.icon_name),
                                      f"{script.name} — {state}")
                btn.clicked.connect(
                    lambda _=False, s=script, b=btn: self._show_script_menu(s, b))
            btn.setObjectName("navIcon")
            if self._colors:
                btn.apply_palette(self._colors)
            self.ext_layout.addWidget(btn)
            self._pin_buttons.append(btn)

    def _show_script_menu(self, script, anchor=None):
        """Kleines Menü hinter einem angehefteten Userscript."""
        btn = anchor or self.btn_extensions
        menu = QMenu(self)
        head = menu.addAction(self._menu_icon(icons.resolve(script.icon_name)),
                              script.name)
        head.setEnabled(False)
        if script.description:
            desc = menu.addAction(f"   {script.description[:60]}")
            desc.setEnabled(False)
        menu.addSeparator()
        if script.enabled:
            menu.addAction(self._menu_icon("pause"), "Deaktivieren",
                           lambda: self._set_script_enabled(script, False))
        else:
            menu.addAction(self._menu_icon("check"), "Aktivieren",
                           lambda: self._set_script_enabled(script, True))
        menu.addAction(self._menu_icon("pin"), "Von der Leiste lösen",
                       lambda: self._unpin(script.filename))
        menu.addSeparator()
        menu.addAction(self._menu_icon("sliders"), "Erweiterungen verwalten …",
                       self.extensions_requested.emit)
        menu.exec(btn.mapToGlobal(btn.rect().bottomLeft()))

    def _set_script_enabled(self, script, enabled):
        script.enabled = bool(enabled)
        self.apply_extensions(self._scripts)
        self._rebuild_pinned()
        self.extensions_changed.emit({
            "extensions_disabled": sorted(s.filename for s in self._scripts if not s.enabled),
            "extensions_pinned": list(self._pinned),
            "blocker_enabled": self.filters.enabled,
        })
        self.status_message.emit(
            f"{script.name} {'aktiv' if enabled else 'deaktiviert'}",
            "success" if enabled else "info")

    def _unpin(self, ident):
        self._pinned = [p for p in self._pinned if p != ident]
        self._rebuild_pinned()
        self.extensions_changed.emit({
            "extensions_disabled": sorted(s.filename for s in self._scripts if not s.enabled),
            "extensions_pinned": list(self._pinned),
            "blocker_enabled": self.filters.enabled,
        })

    # -- Erweiterungen -----------------------------------------------------

    def apply_blocker(self, **options):
        """Konfiguriert die Filter-Engine und hängt den Interceptor ein."""
        self.filters.configure(**options)
        self._ensure_interceptor()
        self._sync_shield()
        self._rebuild_pinned()
        return self.filters.rule_count()

    def _ensure_interceptor(self):
        if self._interceptor is None:
            self._interceptor = BlockingInterceptor(self.filters, self)
            shared_profile().setUrlRequestInterceptor(self._interceptor)
        return self._interceptor

    def set_do_not_track(self, enabled):
        self._ensure_interceptor().do_not_track = bool(enabled)

    def set_block_third_party_cookies(self, enabled):
        """Cookies fremder Domains verwerfen — QtWebEngine filtert im Cookie-Store."""
        store = shared_profile().cookieStore()
        if store is None:
            return
        # PySide akzeptiert kein None zum Abschalten — stattdessen ein Filter,
        # der alles durchlässt.
        if enabled:
            store.setCookieFilter(lambda req: not req.thirdParty)
        else:
            store.setCookieFilter(lambda req: True)

    def apply_extensions(self, scripts):
        """Spielt Userscripts (und das Cosmetic-CSS des Blockers) ins Profil ein.

        Die @match-Prüfung passiert im injizierten Wrapper zur Laufzeit, weil
        QWebEngineScript selbst keine URL-Muster kennt.
        """
        collection = shared_profile().scripts()
        collection.clear()
        if scripts is not None:
            self._scripts = list(scripts)

        # Keine Erweiterung, liegt aber in derselben Sammlung — und `clear` hat
        # sie eben mit entfernt. Eingesetzt beim Anlegen des Dokuments: ein
        # Player, der schon beim Aufbau vorlädt, scheitert sonst, bevor jemand
        # zuhört. In jedem Rahmen, weil Player fast immer eingebettet sind.
        wache = QWebEngineScript()
        wache.setName("__codec_wache")
        wache.setWorldId(QWebEngineScript.ApplicationWorld)
        wache.setRunsOnSubFrames(True)
        wache.setInjectionPoint(QWebEngineScript.DocumentCreation)
        wache.setSourceCode(_codec_wache())
        collection.insert(wache)

        # Ebenso: der Videofinder. Vor den Skripten der Seite, sonst käme ein
        # Player, der den Rechtsklick abfängt, vor ihm dran.
        finder = QWebEngineScript()
        finder.setName("__videofinder")
        finder.setWorldId(QWebEngineScript.ApplicationWorld)
        finder.setRunsOnSubFrames(True)
        finder.setInjectionPoint(QWebEngineScript.DocumentCreation)
        finder.setSourceCode(_videofinder())
        collection.insert(finder)

        active = 0
        for script in scripts or []:
            if not script.enabled or script.error:
                continue
            qs = QWebEngineScript()
            qs.setName(script.filename)
            qs.setWorldId(QWebEngineScript.MainWorld)
            qs.setRunsOnSubFrames(False)
            qs.setInjectionPoint({
                "document-start": QWebEngineScript.DocumentCreation,
                "document-end": QWebEngineScript.DocumentReady,
                "document-idle": QWebEngineScript.Deferred,
            }.get(script.run_at, QWebEngineScript.DocumentReady))
            qs.setSourceCode(_wrap_userscript(script))
            collection.insert(qs)
            active += 1

        css = self.filters.cosmetic_css()
        if css:
            style = QWebEngineScript()
            style.setName("__blocker_cosmetic")
            style.setWorldId(QWebEngineScript.ApplicationWorld)
            style.setRunsOnSubFrames(True)
            style.setInjectionPoint(QWebEngineScript.DocumentReady)
            style.setSourceCode(_css_injector(css))
            collection.insert(style)

        return active

    # -- Proxy ------------------------------------------------------------

    def set_proxy_pool(self, pool, enabled=True, auto_rotate=False):
        """Bindet den Proxy-Pool an den Browser.

        QtWebEngine kennt nur einen anwendungsweiten Proxy — Rotation heisst
        hier also: vor der nächsten Navigation den Anwendungsproxy umsetzen.
        """
        self._proxy_pool = pool if enabled else None
        self._auto_rotate = auto_rotate and enabled
        self.rotate_proxy(announce=False)

    def active_proxy(self):
        return self._active_proxy

    def rotate_proxy(self, announce=True):
        """Wählt den nächsten Proxy und legt ihn als Anwendungsproxy fest."""
        proxy = self._proxy_pool.next_proxy() if self._proxy_pool else None
        self._active_proxy = proxy

        if proxy is None:
            QNetworkProxy.setApplicationProxy(QNetworkProxy(QNetworkProxy.NoProxy))
            self._sync_proxy_button()
            if announce:
                self.status_message.emit("Browser: direkte Verbindung (ohne Proxy)", "info")
            return None

        kind = QNetworkProxy.Socks5Proxy if proxy.scheme.startswith("socks") \
            else QNetworkProxy.HttpProxy
        qproxy = QNetworkProxy(kind, proxy.host, proxy.port)
        if proxy.username:
            qproxy.setUser(proxy.username)
            qproxy.setPassword(proxy.password)
        QNetworkProxy.setApplicationProxy(qproxy)
        self._sync_proxy_button()
        if announce:
            self.status_message.emit(f"Browser nutzt Proxy {proxy.host}:{proxy.port}", "info")
        return proxy

    def _sync_proxy_button(self):
        """Symbol bleibt gleich, der aktive Zustand wird eingefärbt."""
        proxy = self._active_proxy
        if proxy is None:
            self.btn_proxy.setToolTip("Kein Proxy aktiv — klicken zum Verwalten")
        else:
            self.btn_proxy.setToolTip(f"Aktiver Proxy: {proxy.label}\nKlicken öffnet das Proxy-Menü")
        self.btn_proxy.setProperty("active", "true" if proxy else "false")
        self.btn_proxy.style().unpolish(self.btn_proxy)
        self.btn_proxy.style().polish(self.btn_proxy)
        # Der aktive Zustand steckt jetzt in der Icon-Farbe, nicht mehr in
        # einer getönten Fläche — nach dem Umschalten neu einfärben.
        self.btn_proxy._refresh_icon()

    # -- Öffentliche API -------------------------------------------------

    def set_download_dir(self, path):
        if path:
            self._download_dir = Path(path)

    def new_tab(self, url=None, focus=True, label="Neuer Tab"):
        view = BrowserView(self)
        index = self.tabs.addTab(view, label)
        self._attach_close_button(index)

        view.titleChanged.connect(lambda t, v=view: self._on_title(v, t))
        view.iconChanged.connect(lambda i, v=view: self._on_icon(v, i))
        view.urlChanged.connect(lambda u, v=view: self._on_url(v, u))
        view.loadStarted.connect(lambda v=view: self._on_load_started(v))
        view.loadProgress.connect(lambda p, v=view: self._on_load_progress(v, p))
        view.loadFinished.connect(lambda ok, v=view: self._on_load_finished(v, ok))

        if url:
            view.setUrl(url if isinstance(url, QUrl) else QUrl(str(url)))
        if focus:
            self.tabs.setCurrentIndex(index)
        return view

    def open_url(self, url, new_tab=False, focus=True):
        """Öffnet eine Adresse — im aktuellen oder in einem neuen Tab."""
        qurl = url if isinstance(url, QUrl) else normalize_url(str(url))
        if qurl is None:
            return None
        view = self.current_view()
        if new_tab or view is None:
            return self.new_tab(qurl, focus=focus)
        view.setUrl(qurl)
        if focus:
            self.address.setText(qurl.toString())
        return view

    def open_html(self, html, title="Vorschau", base_url=None, new_tab=False, focus=True):
        """Rendert HTML direkt in der App (Karten, Medien-Vorschauen, Reports)."""
        view = self.current_view()
        if new_tab or view is None:
            view = self.new_tab(focus=focus, label=title)
        view.setHtml(html, QUrl(base_url) if base_url else QUrl("about:blank"))
        idx = self.tabs.indexOf(view)
        if idx >= 0:
            self.tabs.setTabText(idx, self._short(title))
        return view

    def current_view(self):
        return self.tabs.currentWidget()

    def korb_stand(self, anzahl):
        """Die Zahl im Korb-Knopf nachziehen.

        Nur der Hinweistext, kein Abzeichen: die Leiste ist eng, und eine Zahl
        am Symbol würde bei dreistelligen Körben über den Rand laufen.
        """
        self.btn_korb.setToolTip(
            "Sammelkorb — leer" if not anzahl else f"Sammelkorb — {anzahl} Stück")

    def current_url(self):
        """Adresse des offenen Tabs — leer, wenn keiner offen ist.

        Dient als Herkunftsangabe für alles, was aus dem Kontextmenü in die
        App wandert: bei Hotlink-Schutz entscheidet der Referer darüber, ob
        der Server die Datei überhaupt herausgibt.
        """
        view = self.current_view()
        return view.url().toString() if view else ""

    def request_video_player(self, url):
        """Ein Video aus dem Web an den Qt-Player weiterreichen."""
        view = self.current_view()
        seite = view.url().toString() if view else ""
        self.video_requested.emit(url, seite)

    # Ein Player meldet sein Scheitern gern mehrfach: am `<video>`, an jeder
    # `<source>`, dazu ein Wiederholungsversuch. Ein Klick soll ein Fenster geben.
    CODEC_SPERRFRIST = 3.0

    def video_ohne_codec(self, page, daten):
        """Ein Video scheiterte am fehlenden H.264 — siehe `_codec_wache`."""
        src = str(daten.get("src") or "")
        if not src.startswith(("http://", "https://")):
            return

        if daten.get("gewollt"):
            jetzt = time.monotonic()
            letzte, wann = self._codec_letzte
            if src == letzte and jetzt - wann < self.CODEC_SPERRFRIST:
                return
            self._codec_letzte = (src, jetzt)
            # Als Referer der Rahmen, nicht der Tab: das Video gehört zum
            # eingebetteten Player, und dessen Server prüft die Herkunft.
            seite = str(daten.get("seite") or "") or page.url().toString()
            self.video_requested.emit(src, seite)
            self.status_message.emit(
                "Video läuft im eingebauten Browser nicht (meist fehlt H.264) "
                "— es spielt im Qt-Player", "info")
            return

        # Nur ein Hinweis je Seite, und nur im Tab, den man gerade ansieht. Auf
        # einer Seite mit zehn vorladenden Playern scheitern zehn auf einmal.
        oben = page.url().toString()
        if oben in self._codec_hinweise or not self._is_current(page.parent()):
            return
        self._codec_hinweise.add(oben)
        self.status_message.emit(
            "Ein Video auf dieser Seite läuft im eingebauten Browser nicht "
            "(meist fehlt H.264) — ein Klick darauf spielt es im Qt-Player", "info")

    # -- Videofinder (siehe `_videofinder`) ---------------------------------

    def video_waehlen(self):
        """Das nächste Video, das angeklickt wird, geht an den Player.

        Für Player, die den Rechtsklick für ihr eigenes Menü behalten. Ein
        zweiter Aufruf bricht ab — dasselbe Tastenkürzel schaltet hin und her.
        """
        if self._waehlt is not None:
            self._waehlen_beenden("Videosuche abgebrochen")
            return
        view = self.current_view()
        if view is None or not view.url().toString().startswith(("http://", "https://")):
            return
        self._waehlt = view
        self._esc.setEnabled(True)
        self._finder(view, "an")
        self.status_message.emit("Video auf der Seite anklicken — Esc bricht ab", "info")

    def _waehlen_beenden(self, meldung=None):
        view, self._waehlt = self._waehlt, None
        self._esc.setEnabled(False)
        if view is not None:
            try:
                self._finder(view, "aus")
            except RuntimeError:
                pass                    # der Tab ist schon zu
        if meldung:
            self.status_message.emit(meldung, "info")

    def _finder(self, view, befehl):
        """Dem Videofinder in *jedem* Rahmen der Seite etwas sagen.

        `page().runJavaScript` erreicht nur den obersten Rahmen, Player stecken
        aber meist in einem eingebetteten. Welcher es ist, weiss man erst nach
        dem Klick — also alle.
        """
        js = f"window.__reuseFinder && window.__reuseFinder({json.dumps(befehl)})"

        def rahmen(frame):
            if frame.isValid():
                frame.runJavaScript(js, QWebEngineScript.ApplicationWorld)
            for kind in frame.children():
                rahmen(kind)

        rahmen(view.page().mainFrame())

    def seitenvideo_anhalten(self, view):
        """Das Video des letzten Rechtsklicks auf der Seite anhalten."""
        self._finder(view, "pause")

    def finder_meldung(self, page, daten):
        view = page.parent()
        art = daten.get("art")
        video = daten.get("video") if isinstance(daten.get("video"), dict) else None

        if art == "zeiger":
            view.zeiger = (video, time.monotonic())
            if video:
                # Zeigt die Seite stattdessen ihr eigenes Menü, merkt man das
                # nur daran, dass unseres ausbleibt.
                QTimer.singleShot(600, view, lambda: self._menue_verschluckt(view))
            return

        # Gemeldet wird nur, wenn wir scharf geschaltet haben. Ein Rahmen, der
        # es noch ist, obwohl wir fertig sind, redet ins Leere.
        if view is not self._waehlt:
            return
        if art == "abbruch":
            self._waehlen_beenden("Videosuche abgebrochen")
        elif art == "gewaehlt" and not video:
            self.status_message.emit(
                "Da ist kein Video — auf das Bild des Players klicken, oder Esc", "warning")
        elif art == "gewaehlt":
            self._waehlen_beenden()
            self.video_uebernehmen(page, video)

    def _menue_verschluckt(self, view):
        """Ein Rechtsklick auf ein Video, und unser Menü kam nicht: einmal erklären."""
        if abs(view.menue_zeit - view.zeiger[1]) < 1.0:
            return
        wirt = self._host(view.url().toString())
        if wirt in self._menue_hinweise or not self._is_current(view):
            return
        self._menue_hinweise.add(wirt)
        self.status_message.emit(
            "Der Player hat ein eigenes Menü — Umschalt + Rechtsklick zeigt unseres, "
            "Alt+V wählt ein Video direkt", "info")

    def video_uebernehmen(self, page, video):
        """Ein Video, das der Finder gemeldet hat, an den Player reichen.

        Eine gewöhnliche Adresse geht direkt hin. Ein `blob:` gilt nur in der
        Seite, die es gebaut hat: dann das Verzeichnis, das der Player dafür
        geladen hat — und wenn keines mitgelesen wurde, sucht yt-dlp.
        """
        src = str(video.get("src") or "")
        rahmen = str(video.get("seite") or "")
        oben = page.url().toString()
        seite = rahmen or oben
        if src.startswith(("http://", "https://")):
            self.video_requested.emit(src, seite)
            return

        strom = (self._interceptor.strom_fuer(oben, rahmen)
                 if self._interceptor is not None else None)
        if strom:
            self.video_requested.emit(strom, seite)
            return
        # Der eingebettete Rahmen zuerst: yt-dlp kennt viele Einbettungen, und
        # als Referer taugt die Seite, in die sie eingebettet sind.
        self.seite_aufloesen.emit(seite, oben if rahmen and rahmen != oben else "")

    def go_home(self):
        view = self.current_view() or self.new_tab(focus=True)
        self._show_home(view)

    def _show_home(self, view):
        if self._home_html_provider:
            view.setHtml(self._home_html_provider(), QUrl("about:blank"))
            idx = self.tabs.indexOf(view)
            if idx >= 0:
                self.tabs.setTabText(idx, "Start")
        else:
            view.setUrl(QUrl("https://duckduckgo.com"))

    def new_tab_page(self):
        """Von Hand geöffneter Tab (Strg+T, Plus-Knopf, Menü): Startseite
        zeigen und den Fokus in die Adressleiste legen — tippen geht sofort,
        ohne erst in das Feld klicken zu müssen."""
        view = self.new_tab(focus=True)
        self._show_home(view)
        self.focus_address()
        # Der Tab-Wechsel und der Seitenaufbau laufen noch durch die
        # Ereignisschleife — einmal nachfassen, damit der Fokus auch bleibt.
        QTimer.singleShot(0, self.focus_address)
        return view

    def home_status(self):
        """Zustand für die Status-Chips der Startseite."""
        return {
            "blocker_an": self.filters.enabled,
            "regeln": self.filters.rule_count(),
            "dnt": self._interceptor.do_not_track if self._interceptor else True,
            "proxy": self._active_proxy.label if self._active_proxy else "",
            "suchvorlage": self.search_template,
        }

    def tab_count(self):
        return self.tabs.count()

    def shutdown(self):
        """Alle Seiten abreissen, bevor das Profil verschwindet.


        Ohne das meldet Chromium beim Beenden „Release of profile requested but
        WebEnginePage still not deleted".
        """
        self._shield_timer.stop()
        if self._popup is not None:
            try:
                self._popup.close()
            except RuntimeError:
                pass
            self._popup = None
        while self.tabs.count():
            view = self.tabs.widget(0)
            self.tabs.removeTab(0)
            if view:
                view.stop()
                view.setPage(None)
                view.deleteLater()

    def focus_address(self):
        self.address.setFocus()
        self.address.selectAll()

    # -- Navigation ------------------------------------------------------

    def set_search_template(self, template):
        if template and "{}" in template:
            self.search_template = template

    def suche_starten(self, text):
        """Markierten Text über die eingestellte Suchmaschine öffnen.

        In einem neuen Tab: die Seite, auf der man gerade markiert hat, soll
        nicht verschwinden — sonst wäre die Suche ein Verlust, kein Zugewinn.
        """
        text = (text or "").strip()
        if not text:
            return
        qurl = normalize_url(text, self.search_template)
        if qurl is not None:
            self.new_tab(qurl, focus=True)

    def _navigate_from_address(self):
        qurl = normalize_url(self.address.text(), self.search_template)
        if qurl is None:
            return
        if self._auto_rotate:
            self.rotate_proxy(announce=False)
        view = self.current_view() or self.new_tab(focus=True)
        view.setUrl(qurl)

    def _go_back(self):
        view = self.current_view()
        if view:
            view.back()

    def _go_forward(self):
        view = self.current_view()
        if view:
            view.forward()

    def _reload_or_stop(self):
        view = self.current_view()
        if not view:
            return
        if self.progress.isVisible():
            view.stop()
        else:
            view.reload()

    def _zoom(self, delta):
        view = self.current_view()
        if view:
            view.setZoomFactor(max(0.3, min(3.0, view.zoomFactor() + delta)))

    def _set_zoom(self, factor):
        view = self.current_view()
        if view:
            view.setZoomFactor(factor)

    def close_tab(self, index):
        if index < 0 or index >= self.tabs.count():
            return
        widget = self.tabs.widget(index)
        self.tabs.removeTab(index)
        if widget:
            widget.deleteLater()
        if self.tabs.count() == 0:
            self.new_tab_page()

    # -- Signale der Views ------------------------------------------------

    def _is_current(self, view):
        return view is self.tabs.currentWidget()

    def _on_title(self, view, title):
        idx = self.tabs.indexOf(view)
        if idx >= 0:
            self.tabs.setTabText(idx, self._short(title or "Neuer Tab"))
            self.tabs.setTabToolTip(idx, title or "")
        if self._is_current(view):
            self.title_changed.emit(title or "")

    def _on_icon(self, view, qicon):
        idx = self.tabs.indexOf(view)
        if idx >= 0 and not qicon.isNull():
            self.tabs.setTabIcon(idx, qicon)

    def _on_url(self, view, qurl):
        if self._is_current(view):
            self.address.setText(self._display_url(qurl.toString()))
            self.address.setCursorPosition(0)
            self._sync_security(qurl.toString())
            self._sync_shield()
        self._sync_nav_buttons()

    def _sync_security(self, url):
        """Schloss/Info links in der Omnibox — wie Chromes Seiten-Symbol."""
        c = self._colors or {}
        if url.startswith("https://"):
            name, color = "lock", c.get("success", "#35c88f")
            tip = "Verbindung ist verschlüsselt (HTTPS)\nKlicken für Seiten-Info"
        elif url.startswith("http://"):
            name, color = "alert", c.get("warning", "#e2b04a")
            tip = "Unverschlüsselte Verbindung (HTTP)\nKlicken für Seiten-Info"
        else:
            name, color = "info", c.get("text_dim", "#5d6b80")
            tip = "Interne Seite\nKlicken für Seiten-Info"
        self.btn_security.set_state(name, color, tip)

    def _show_site_info(self):
        """Seiten-Info hinter dem Schloss — wie in Chrome anklickbar.

        Kein eigener Dialog, sondern ein Menü am Symbol: Verbindungsstatus,
        Blocker-Zähler und die zwei Handgriffe, die man von dort erwartet.
        """
        view = self.current_view()
        url = view.url().toString() if view else ""
        host = self._host(url)
        c = self._colors or {}
        menu = QMenu(self)

        if url.startswith("https://"):
            kopf = menu.addAction(icons.icon("lock", c.get("success", "#35c88f"), 15),
                                  f"{host} — Verbindung ist verschlüsselt")
            kopf.setEnabled(False)
        elif url.startswith("http://"):
            kopf = menu.addAction(icons.icon("alert", c.get("warning", "#e2b04a"), 15),
                                  f"{host} — Verbindung ist nicht verschlüsselt")
            kopf.setEnabled(False)
            hinweis = menu.addAction("   Eingaben auf dieser Seite können mitgelesen werden")
            hinweis.setEnabled(False)
        else:
            kopf = menu.addAction(self._menu_icon("info"),
                                  "Interne Seite — von dieser App erzeugt")
            kopf.setEnabled(False)

        menu.addSeparator()
        if self.filters.enabled and self._interceptor is not None and host:
            anzahl = self._interceptor.total_for(self._current_host())
            menu.addAction(self._menu_icon("shield"),
                           f"{anzahl} Anfragen blockiert — Details …",
                           lambda: self._show_shield_menu(self.btn_security))
        else:
            menu.addAction(self._menu_icon("shield"), "Blocker-Status …",
                           lambda: self._show_shield_menu(self.btn_security))

        if url and not url.startswith("about:"):
            menu.addAction(self._menu_icon("copy"), "Seiten-Adresse kopieren",
                           lambda u=url: QGuiApplication.clipboard().setText(u))
        menu.addSeparator()
        menu.addAction(self._menu_icon("trash"), "Browserdaten löschen …",
                       self.settings_requested.emit)
        menu.exec(self.btn_security.mapToGlobal(self.btn_security.rect().bottomLeft()))

    def _sync_shield(self):
        """Zeigt die Zahl blockierter Anfragen der aktuellen Seite."""
        if not self.filters.enabled or self._interceptor is None:
            self.lbl_blocked.hide()
            self.btn_shield.setToolTip("Blocker ist aus")
            self.btn_shield.set_icon_name("shield")
            return

        host = self._current_host()
        if self.filters.is_allowlisted(host):
            self.lbl_blocked.hide()
            self.btn_shield.set_icon_name("slash")
            self.btn_shield.setToolTip(f"Blocker auf {host} pausiert")
            return

        total = self._interceptor.total_for(host)
        self.btn_shield.set_icon_name("shield")
        self.btn_shield.setToolTip(f"{total} Anfragen auf dieser Seite blockiert")
        if total:
            self.lbl_blocked.setText(str(total))
            self.lbl_blocked.show()
        else:
            self.lbl_blocked.hide()

    def _on_load_started(self, view):
        # Zähler der Seite zurücksetzen, damit das Schild die aktuelle Ladung zeigt.
        if self._interceptor is not None:
            self._interceptor.reset_host(host_of(view.url().toString()))
        # Die neue Seite weiss nichts vom Wählen — ihr Finder ist nicht scharf.
        if view is self._waehlt:
            self._waehlen_beenden()
        if self._is_current(view):
            self.progress.setValue(2)
            self.progress.show()
            self.btn_reload.set_icon_name("x")
            self.btn_reload.setToolTip("Laden abbrechen")

    def _on_load_progress(self, view, value):
        if self._is_current(view):
            self.progress.setValue(value)

    def _on_load_finished(self, view, ok):
        if self._is_current(view):
            self.progress.hide()
            self.progress.setValue(0)
            self.btn_reload.set_icon_name("refresh")
            self.btn_reload.setToolTip("Neu laden  (F5)")
            self._sync_shield()
        if ok and self.history is not None:
            self.history.add(view.url().toString(), view.title())
        self._sync_nav_buttons()
        if not ok and self._is_current(view):
            url = view.url().toString()
            if url and not url.startswith("about:"):
                self.status_message.emit(f"Seite konnte nicht geladen werden: {self._host(url)}", "warning")

    def _on_tab_changed(self, index):
        if self._waehlt is not None:
            self._waehlen_beenden()
        view = self.tabs.widget(index)
        if view:
            url = view.url().toString()
            self.address.setText(self._display_url(url))
            self.address.setCursorPosition(0)
            self._sync_security(url)
            self._sync_shield()
            self.title_changed.emit(view.title() or "")
        self.progress.hide()
        self._sync_nav_buttons()

    def _sync_nav_buttons(self):
        view = self.current_view()
        has = view is not None
        self.btn_back.setEnabled(has and view.history().canGoBack())
        self.btn_forward.setEnabled(has and view.history().canGoForward())

    # -- Downloads --------------------------------------------------------

    def _on_download(self, item: QWebEngineDownloadRequest):
        target = self._download_dir
        try:
            target.mkdir(parents=True, exist_ok=True)
            item.setDownloadDirectory(str(target))
            item.accept()
            name = item.downloadFileName()
            if self.downloads is not None:
                self.downloads.add(name, target / name, item.url().toString())
            self.status_message.emit(f"Download gestartet: {name}", "info")
            item.isFinishedChanged.connect(lambda it=item: self._on_download_finished(it))
        except Exception as e:
            self.status_message.emit(f"Download fehlgeschlagen: {e}", "error")

    def _on_download_finished(self, item):
        name = item.downloadFileName()
        if item.state() == QWebEngineDownloadRequest.DownloadCompleted:
            if self.downloads is not None:
                self.downloads.finish(name, "fertig", item.receivedBytes())
            self.status_message.emit(f"Gespeichert: {name}", "success")
        elif item.state() == QWebEngineDownloadRequest.DownloadInterrupted:
            if self.downloads is not None:
                self.downloads.finish(name, "abgebrochen")
            self.status_message.emit(f"Download abgebrochen: {name}", "warning")

    # -- Kleinkram ---------------------------------------------------------

    def _attach_close_button(self, index):
        btn = TabCloseButton()
        if self._colors:
            btn.apply_palette(self._colors)
        # Über den Button-Identität statt über `index`, weil Tabs verschiebbar sind.
        btn.clicked.connect(lambda: self.close_tab(self._index_of_button(btn)))
        self.tabs.tabBar().setTabButton(index, QTabBar.RightSide, btn)

    def _index_of_button(self, btn):
        bar = self.tabs.tabBar()
        for i in range(bar.count()):
            if bar.tabButton(i, QTabBar.RightSide) is btn:
                return i
        return -1

    @staticmethod
    def _display_url(url):
        """about:blank trägt Startseite und interne Vorschauen — in der Leiste
        bleibt die Adresse leer, damit man sofort lostippen kann (wie in Chrome)."""
        return "" if url == "about:blank" else url

    @staticmethod
    def _short(text, limit=24):
        text = (text or "").strip()
        return text if len(text) <= limit else text[: limit - 1] + "…"

    @staticmethod
    def _host(url):
        try:
            return urlparse(url).netloc or url
        except Exception:
            return url

    def _install_shortcuts(self):
        def sc(seq, fn):
            s = QShortcut(QKeySequence(seq), self)
            s.setContext(Qt.WidgetWithChildrenShortcut)
            s.activated.connect(fn)

        sc("Ctrl+T", lambda: self.new_tab_page())
        sc("Ctrl+W", lambda: self.close_tab(self.tabs.currentIndex()))
        sc("Ctrl+L", self.focus_address)
        sc("Ctrl+H", self.history_requested.emit)
        sc("Ctrl+J", self.downloads_requested.emit)
        sc("Ctrl+F", self._prompt_find)
        sc("Ctrl+Shift+Delete", self.settings_requested.emit)
        sc("F5", self._reload_or_stop)
        sc("Ctrl+R", self._reload_or_stop)
        sc("Alt+Left", self._go_back)
        sc("Alt+Right", self._go_forward)
        sc("Ctrl++", lambda: self._zoom(0.1))
        sc("Ctrl+-", lambda: self._zoom(-0.1))
        sc("Ctrl+0", lambda: self.current_view() and self.current_view().setZoomFactor(1.0))
        sc("Alt+V", self.video_waehlen)

        # Nur scharf, solange gewählt wird: sonst nähme es der Seite jedes Esc
        # weg — das Schliessen eines Dialogs, das Verlassen des Vollbilds.
        # Das Skript fängt Esc zwar auch ab, aber nur im Rahmen, der gerade
        # die Tastatur hat; diese Abkürzung greift, wo immer der Fokus ist.
        self._esc = QShortcut(QKeySequence("Esc"), self)
        self._esc.setContext(Qt.WidgetWithChildrenShortcut)
        self._esc.setEnabled(False)
        self._esc.activated.connect(lambda: self._waehlen_beenden("Videosuche abgebrochen"))

    # -- Theme -------------------------------------------------------------

    def apply_palette(self, c):
        self._colors = c
        bar = self.tabs.tabBar()
        for i in range(bar.count()):
            btn = bar.tabButton(i, QTabBar.RightSide)
            if hasattr(btn, "apply_palette"):
                btn.apply_palette(c)
        view = self.current_view()
        self._sync_security(view.url().toString() if view else "")
        self._sync_shield()
