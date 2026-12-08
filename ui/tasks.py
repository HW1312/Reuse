"""Hintergrund-Aufgaben.

Die Scraper laufen in normalen Python-Threads (sie bringen ihre eigenen
ThreadPools mit). Die Kommunikation zur GUI läuft ausschliesslich über Qt-
Signale — deren Zustellung ist Thread-übergreifend sicher, weil Qt sie
automatisch in die GUI-Schlange einreiht.

Wichtig: hier werden nie QPixmap/QMovie erzeugt. Es werden rohe Bytes
geliefert, die GUI baut daraus die Grafikobjekte.
"""

import hashlib
import queue
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import requests
from PySide6.QtCore import QObject, Signal

from core import BusinessLeadScraper, UniversalWebScraper
from core import medientypen, tempo
from core.imagemeta import probe_bytes, video_duration_from_bytes
from core.media_scraper import USER_AGENT


def video_cache_path(url, max_bytes=0):
    """Wohin ein Video im Zwischenspeicher landet — je URL immer derselbe Ort.

    `max_bytes` markiert das angeschnittene Stück (nur für ein Standbild), damit
    es nicht mit der vollständigen Datei verwechselt wird.
    """
    ordner = Path(tempfile.gettempdir()) / "reuse-video"
    ordner.mkdir(parents=True, exist_ok=True)
    name = Path(urlparse(url).path).name or "video"
    stamp = hashlib.sha1(url.encode("utf-8", "ignore")).hexdigest()[:10]
    kopf = "kopf-" if max_bytes else ""
    return ordner / f"{kopf}{stamp}-{name[-60:]}"


# So viel darf der Video-Zwischenspeicher belegen. Seit die Vorschau jedes
# angesehene Video mitschreibt, wächst er mit jedem Klick — und liegt im
# Temp-Ordner, den Windows nur selten leert.
VIDEO_CACHE_MAX = 3 * 1024 ** 3


def video_cache_aufraeumen(grenze=VIDEO_CACHE_MAX):
    """Die ältesten Videos löschen, bis der Zwischenspeicher unter `grenze` ist.

    „Alt" heisst: am längsten nicht mehr angefasst. Wer ein Video wieder
    abspielt, frischt es auf (`video_cache_treffer`). Halbe Dateien (`.part`)
    gehören laufenden Abrufen und bleiben, solange sie jünger als eine Stunde
    sind.
    """
    ordner = video_cache_path("x").parent
    jetzt = time.time()
    dateien = []
    for pfad in ordner.iterdir():
        try:
            st = pfad.stat()
        except OSError:
            continue
        if pfad.suffix == ".part" and jetzt - st.st_mtime < 3600:
            continue
        dateien.append((st.st_mtime, st.st_size, pfad))
    belegt = sum(d[1] for d in dateien)
    for _zeit, groesse, pfad in sorted(dateien):
        if belegt <= grenze:
            break
        try:
            pfad.unlink()
            belegt -= groesse
        except OSError:
            pass            # gerade vom Player geöffnet — beim nächsten Mal


def video_cache_treffer(url):
    """Die fertige Kopie von `url` im Zwischenspeicher — oder None."""
    pfad = video_cache_path(url)
    try:
        if pfad.stat().st_size > 0:
            pfad.touch()    # frisch halten, sonst räumt die Grenze sie weg
            return pfad
    except OSError:
        pass
    return None


def _datei_holen(url, ziel, referer, weiter, max_bytes=0, fortschritt=None):
    """`url` stückweise nach `ziel` laden. `weiter()` False bricht ab.

    Erst unter `.part`, dann umbenannt: eine abgebrochene Datei darf nie als
    fertige Kopie gelten. Rückgabe True, wenn `ziel` jetzt vollständig ist.
    """
    headers = {"User-Agent": USER_AGENT}
    if referer:
        headers["Referer"] = referer
    if max_bytes:
        # Viele Server können das; wer nicht, schickt alles — dann wird nach
        # `max_bytes` einfach abgebrochen.
        headers["Range"] = f"bytes=0-{max_bytes - 1}"

    # Je Thread ein eigener Teil: Vorschau und Vorhalten können dieselbe
    # Datei gleichzeitig holen, und dürfen sich dabei nicht überschreiben.
    teil = ziel.with_suffix(ziel.suffix + f".{threading.get_ident()}.part")
    try:
        with requests.get(url, timeout=20, headers=headers, stream=True) as res:
            res.raise_for_status()
            # Eine Seite statt einer Datei: HTML gehört nicht in den Player.
            art = res.headers.get("Content-Type", "").lower()
            if art.startswith("text/"):
                raise ValueError(f"keine Videodatei, sondern {art}")
            gesamt = int(res.headers.get("Content-Length") or 0)
            geladen = 0
            with open(teil, "wb") as f:
                for chunk in res.iter_content(chunk_size=256 * 1024):
                    if not weiter():
                        return False
                    if not chunk:
                        continue
                    f.write(chunk)
                    geladen += len(chunk)
                    if fortschritt is not None:
                        fortschritt(geladen, gesamt)
                    if max_bytes and geladen >= max_bytes:
                        break
        teil.replace(ziel)
        return True
    finally:
        try:
            if teil.exists():
                teil.unlink()
        except OSError:
            pass


class _Task(QObject):
    log = Signal(str, str)          # nachricht, level

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = None

    def _run_in_thread(self, fn, *args):
        self._thread = threading.Thread(target=fn, args=args, daemon=True)
        self._thread.start()

    def is_running(self):
        return self._thread is not None and self._thread.is_alive()


class MediaScanTask(_Task):
    finished = Signal(list)
    found = Signal(list)            # Treffer einer fertigen Seite, noch während des Scans
    # Rate-Limit (429): {"url", "warten", "wartet"} — und sobald wirklich
    # gewartet wird (`wartet` True) dazu "offen", "gefunden", "ebene".
    # Weiter geht es erst mit `fortsetzen`.
    pausiert = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scraper = None
        self._abbruch = False

    def start(self, url, output_dir, use_selenium, settings, proxy_pool=None):
        self._abbruch = False
        self._run_in_thread(self._work, url, output_dir, use_selenium, settings, proxy_pool)

    def stop(self):
        # Das Flag muss unabhängig vom Scraper sein: der Start des Browsers
        # dauert seine Zeit, und in diesem Fenster gibt es noch gar keinen,
        # den man stoppen könnte. Genau dort lief der Abbruch bisher ins Leere.
        self._abbruch = True
        if self.scraper:
            self.scraper.stop()

    def fortsetzen(self):
        """Einen wegen 429 pausierten Scan dort weiterlaufen lassen, wo er stand."""
        if self.scraper:
            self.scraper.fortsetzen()

    def wird_abgebrochen(self):
        return self._abbruch

    def _work(self, url, output_dir, use_selenium, settings, proxy_pool):
        items = []
        try:
            self.scraper = UniversalWebScraper(
                output_dir=output_dir,
                use_selenium=use_selenium,
                log_callback=lambda m, l="info": self.log.emit(m, l),
                proxy_pool=proxy_pool,
                block_images=bool(settings.get("render_block_images", False)),
                # Ausgeschaltet heisst: genau ein Browser, wie bisher.
                render_browsers=(int(settings.get("render_browsers", 3))
                                 if settings.get("render_pool", False) else 1),
            )
            if self._abbruch:                      # während des Browserstarts geklickt
                self.scraper.stop()
                return
            items = self.scraper.scan_media(url, settings,
                                            on_found=lambda neue: self.found.emit(list(neue)),
                                            on_pause=lambda info: self.pausiert.emit(dict(info)))
        except Exception as e:
            self.log.emit(f"Scan fehlgeschlagen: {e}", "error")
        finally:
            if self.scraper:
                self.scraper.close()
            self.finished.emit(items)


class MediaDownloadTask(_Task):
    progress = Signal(int, int)     # erledigt, gesamt
    finished = Signal(int)
    # Stand einer *einzelnen* Datei: ihre `id` und ein Wörterbuch mit `status`
    # und, je nach Stand, `geladen`/`gesamt`/`pfad`/`text`. Siehe
    # `media_scraper.ZUSTAENDE`.
    stand = Signal(object, dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scraper = None

    def start(self, items, output_dir, settings, proxy_pool=None, dublette_index=None):
        self._run_in_thread(self._work, items, output_dir, settings, proxy_pool,
                            dublette_index)

    def stop(self):
        if self.scraper:
            self.scraper.stop()

    def abbrechen_einzeln(self, kennung):
        """Nur eine Datei des laufenden Downloads abbrechen."""
        scraper = self.scraper
        if scraper is not None and self.is_running():
            scraper.abbrechen_einzeln(kennung)

    def nachreichen(self, items):
        """Dateien in den laufenden Download einreihen. False: er ist vorbei.

        Damit wird aus „wiederholen" kein Warten: eine gescheiterte Datei geht
        sofort wieder los, während die übrigen noch laufen. Ist der Lauf schon
        durch, muss der Aufrufer einen neuen starten — das kann nur er
        entscheiden, denn nur er kennt Zielordner und Einstellungen.
        """
        scraper = self.scraper
        if scraper is None or not self.is_running():
            return False
        return scraper.nachreichen(items)

    def _work(self, items, output_dir, settings, proxy_pool, dublette_index=None):
        count = 0
        try:
            self.scraper = UniversalWebScraper(
                output_dir=output_dir,
                use_selenium=False,
                log_callback=lambda m, l="info": self.log.emit(m, l),
                proxy_pool=proxy_pool,
                # `None` schaltet die Dublettenprüfung ab — die Entscheidung
                # trifft der Aufrufer anhand der Einstellung, nicht der Scraper.
                dublette_index=dublette_index,
            )
            # Kein Browser vorweg, aber einer auf Abruf: kennt yt-dlp eine
            # Videoseite nicht, liest `_spielbare_adresse` im Browser mit, was
            # ihr Player lädt. Gestartet wird er erst dann (`_browser_holen`).
            self.scraper.use_selenium = True
            done = self.scraper.download_items(
                items, settings,
                progress_callback=lambda curr, total, _fp: self.progress.emit(curr, total),
                melder=lambda kennung, meldung: self.stand.emit(kennung, meldung),
            )
            count = len(done)
        except Exception as e:
            self.log.emit(f"Download fehlgeschlagen: {e}", "error")
        finally:
            if self.scraper:
                self.scraper.close()
            self.finished.emit(count)


class LeadScanTask(_Task):
    lead_found = Signal(dict)
    finished = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scraper = None
        self.uebersprungen = 0      # bereits aus früheren Durchgängen bekannt

    def start(self, query, location, country_code, max_results, proxy_pool=None, threads=8,
              bekannte_firmen=None, einstellungen=None, lead_cache=None):
        self._run_in_thread(self._work, query, location, country_code, max_results,
                            proxy_pool, threads, bekannte_firmen, einstellungen,
                            lead_cache)

    def stop(self):
        if self.scraper:
            self.scraper.stop()

    def _work(self, query, location, country_code, max_results, proxy_pool, threads=8,
              bekannte_firmen=None, einstellungen=None, lead_cache=None):
        total = 0
        self.uebersprungen = 0
        try:
            self.scraper = BusinessLeadScraper(
                log_callback=lambda m, l="info": self.log.emit(m, l),
                proxy_pool=proxy_pool,
                threads=threads,
                einstellungen=einstellungen,
                lead_cache=lead_cache,
            )
            leads = self.scraper.scrape_leads(
                query, location, country_code,
                max_results=max_results,
                on_lead_found_callback=lambda lead: self.lead_found.emit(dict(lead)),
                bekannte_firmen=bekannte_firmen,
            )
            total = len(leads)
            self.uebersprungen = getattr(self.scraper, "uebersprungen_bekannt", 0)
        except Exception as e:
            self.log.emit(f"Lead-Suche fehlgeschlagen: {e}", "error")
        finally:
            if self.scraper:
                self.scraper.close()
            self.finished.emit(total)


class BandbreiteTask(_Task):
    """Misst einmalig, was die Leitung hergibt.

    Läuft beim Programmstart im Hintergrund und meldet sich nur, wenn etwas
    herauskam. Das Ergebnis wird gemerkt und erst nach Tagen erneuert — bei
    jedem Start vierzig Megabyte zu ziehen wäre selbst der grösste
    Bandbreitenfresser des Programms.
    """

    fertig = Signal(float)          # Bytes/s, 0.0 = nicht messbar

    def __init__(self, parent=None):
        super().__init__(parent)
        self._abbruch = threading.Event()

    def start(self):
        self._abbruch.clear()
        self._run_in_thread(self._work)

    def stop(self):
        self._abbruch.set()

    def _work(self):
        wert = tempo.messen(abbruch=self._abbruch,
                            protokoll=lambda m, s="info": self.log.emit(m, s))
        self.fertig.emit(wert)


class ProxyCheckTask(_Task):
    """Prüft mehrere Proxys parallel und meldet jedes Ergebnis einzeln."""

    checked = Signal(str, object)   # proxy.key, proxy
    finished = Signal(int, int)     # ok, gesamt

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancel = threading.Event()

    def start(self, proxies, timeout=12, url=None, workers=8):
        self._cancel.clear()
        self._run_in_thread(self._work, list(proxies), timeout, url, workers)

    def cancel(self):
        self._cancel.set()

    def _work(self, proxies, timeout, url, workers):
        from concurrent.futures import ThreadPoolExecutor

        from core.proxies import DEFAULT_CHECK_URL, check_proxy

        target = url or DEFAULT_CHECK_URL
        ok = 0

        def one(proxy):
            if self._cancel.is_set():
                return None
            check_proxy(proxy, timeout=timeout, url=target)
            self.checked.emit(proxy.key, proxy)
            return proxy

        try:
            with ThreadPoolExecutor(max_workers=max(1, min(workers, len(proxies) or 1))) as pool:
                for result in pool.map(one, proxies):
                    if result is not None and result.status == "ok":
                        ok += 1
        except Exception as e:
            self.log.emit(f"Proxy-Prüfung fehlgeschlagen: {e}", "error")
        finally:
            self.finished.emit(ok, len(proxies))


class PreviewFetchTask(_Task):
    """Lädt eine Medien-URL als Rohbytes für die Vorschau.

    Mit `Referer` der gescannten Seite: Bilderdienste wie Giphy oder Reddit
    liefern sonst 403 statt der Datei, und die Vorschau bliebe leer. Die
    Zeitgrenze ist grosszügiger als bei einem Bild — animierte GIFs sind
    schnell ein paar Megabyte gross.
    """

    loaded = Signal(str, bytes, str)   # url, daten, content-type
    error = Signal(str, str)           # url, meldung

    def __init__(self, parent=None):
        super().__init__(parent)
        self._token = 0
        self._lock = threading.Lock()

    def start(self, url, referer=None):
        with self._lock:
            self._token += 1
            token = self._token
        self._run_in_thread(self._work, url, referer, token)

    def _is_current(self, token):
        with self._lock:
            return token == self._token

    def _work(self, url, referer, token):
        headers = {"User-Agent": USER_AGENT}
        if referer:
            headers["Referer"] = referer
        try:
            res = requests.get(url, timeout=20, headers=headers)
            res.raise_for_status()
            data = res.content
            ctype = res.headers.get("Content-Type", "")
            if self._is_current(token):
                self.loaded.emit(url, data, ctype)
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else "?"
            grund = {401: "Zugriff verweigert", 403: "Der Server gibt die Datei nur "
                                                     "auf seiner eigenen Seite heraus",
                     404: "Datei gibt es nicht mehr",
                     429: "Rate-Limit, zu viele Anfragen — "
                          "kurz warten"}.get(code, "Server lehnt ab")
            if self._is_current(token):
                self.error.emit(url, f"HTTP {code} — {grund}")
        except requests.Timeout:
            if self._is_current(token):
                self.error.emit(url, "Zeitüberschreitung beim Laden")
        except Exception as e:
            if self._is_current(token):
                self.error.emit(url, str(e))


class AdresseAufloesenTask(_Task):
    """Sucht über yt-dlp die spielbare Adresse hinter einer Video-Seite.

    Eigene Aufgabe, weil es dauert: yt-dlp holt die Seite, wertet sie aus und
    fragt teils noch eine Schnittstelle — gemessen ein bis drei Sekunden. Im
    Zeichen-Thread wäre das ein totes Fenster nach jedem Klick in die Liste.

    Wie bei der Vorschau gilt: nur die zuletzt angefragte Adresse zählt. Wer
    schnell durch die Liste klickt, soll nicht die Antwort von vorgestern
    sehen — deshalb die Marke.
    """

    gefunden = Signal(str, str)         # ursprungs-adresse, spielbare adresse
    fehlgeschlagen = Signal(str)        # ursprungs-adresse

    # Gemerkte Antworten, über alle Aufgaben hinweg: Seite -> (Adresse, Zeit).
    # Nur im Speicher und nur kurz — die aufgelösten Adressen tragen Schlüssel
    # und Ablaufzeit (`…,end=1789772400/…`) und sind nach Stunden wertlos.
    # Zum Hin- und Herschalten reicht das; einen Neustart überlebt es nicht.
    GUELTIG = 20 * 60
    _gemerkt = {}
    _gemerkt_lock = threading.Lock()

    @classmethod
    def gemerkt(cls, url):
        with cls._gemerkt_lock:
            eintrag = cls._gemerkt.get(url)
            if eintrag and time.monotonic() - eintrag[1] < cls.GUELTIG:
                return eintrag[0]
            cls._gemerkt.pop(url, None)
            return None

    @classmethod
    def vergessen(cls, url):
        """Die gemerkte Adresse taugt nicht mehr — beim nächsten Mal neu fragen."""
        with cls._gemerkt_lock:
            cls._gemerkt.pop(url, None)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._token = 0
        self._lock = threading.Lock()

    def start(self, url, referer=None):
        with self._lock:
            self._token += 1
            token = self._token
        schon = self.gemerkt(url)
        if schon:
            # Kein Thread nötig — aber trotzdem über das Signal, damit der
            # Aufrufer nur einen Weg kennen muss.
            self.gefunden.emit(url, schon)
            return
        self._run_in_thread(self._work, url, referer, token)

    def cancel(self):
        with self._lock:
            self._token += 1

    def _work(self, url, referer, token):
        scraper = None
        try:
            scraper = UniversalWebScraper(
                output_dir=video_cache_path("x").parent,
                use_selenium=False,
                log_callback=lambda m, l="info": self.log.emit(m, l))
            # Der Browser als Ausweg, wenn yt-dlp die Seite nicht kennt —
            # etwa eine Partner-Weiterleitung wie `register.….com/track/…`.
            # Ohne ihn blieb die Vorschau leer, obwohl dieselbe Seite im
            # eingebauten Browser spielte. Er startet erst, wenn yt-dlp
            # aufgibt; bei bekannten Portalen kostet das also nichts.
            scraper.use_selenium = True
            ziel = scraper.adresse_aufloesen(url, referer=referer)
        except Exception:
            ziel = None
        # Aufgeräumt wird erst nach der Meldung: `close` sucht noch nach
        # liegengebliebenen Browsern, gemessen 0,4 s — darauf soll die
        # Vorschau nicht warten.
        try:
            self._melden(url, ziel, token)
        finally:
            if scraper is not None:
                scraper.close()

    def _melden(self, url, ziel, token):
        with self._lock:
            aktuell = token == self._token
        # Auch eine überholte Antwort wird gemerkt: wer schnell weiterklickt
        # und zurückkommt, soll nicht noch einmal warten.
        if ziel:
            with self._gemerkt_lock:
                self._gemerkt[url] = (ziel, time.monotonic())
        if not aktuell:
            return
        if ziel:
            self.gefunden.emit(url, ziel)
        else:
            self.fehlgeschlagen.emit(url)


class DimensionScanTask(_Task):
    """Ermittelt Auflösung und Bewegtbild-Eigenschaft gefundener Treffer.

    Holt je Datei nur den Kopf (`Range`) und liest Breite, Höhe und das
    Animations-Kennzeichen daraus — ganze Dateien zu laden wäre bei hunderten
    Treffern unzumutbar.

    Das Messen läuft als **Werkbank mit Warteschlange**, nicht als ein Durchlauf
    über eine fertige Liste: der Scan reicht Treffer ein, sobald eine Seite
    fertig ist. Bei einem Crawl über hunderte Seiten stehen die ersten
    Auflösungen damit nach Sekunden statt nach Minuten — und ein animiertes WebP
    sitzt schon unter den GIFs, während hinten noch gecrawlt wird.

    Zwei Vorkehrungen halten das erträglich:

      * **Häppchen mit Taktbremse.** Ergebnisse werden gesammelt und höchstens
        alle `TAKT` Sekunden gemeldet. Ohne sie käme bei tröpfelnden Treffern
        für jeden einzelnen ein Signal, und die Oberfläche zeichnete mehr, als
        sie arbeitet.
      * **Wenige Arbeiter, solange der Scan läuft.** Messung und Crawl teilen
        sich Netz und Gegenstelle. Mit voller Besetzung von Anfang an holt man
        sich nur ein „429 Too Many Requests" — aufgestockt wird erst, wenn der
        Crawl durch ist und seine Threads frei werden.
    """

    results = Signal(list)              # [(url, breite, höhe, animiert, dauer, bytes), ...]
    # Adressen, hinter denen keine Mediendatei steht, und warum: "html" (eine
    # Webseite statt der Datei) oder "fehlt" (404/410 — die Datei gibt es nicht).
    untauglich = Signal(list, str)
    progress = Signal(int, int)         # erledigt, gesamt
    finished = Signal(int)              # wie viele Masse gefunden wurden

    KOPF_BYTES = 65536
    ENDE_BYTES = 262144                 # für MP4s, deren Index hinten liegt
    HAEPPCHEN = 60                      # so viele Treffer je Signal
    TAKT = 0.75                         # Sekunden; spätestens dann auch ein halbes
    ABHOLFRIST = 0.25                   # so lange wartet ein Arbeiter auf Nachschub

    # Diese Antworten sagen etwas über die Datei: es gibt sie nicht.
    VERSCHWUNDEN = frozenset({404, 410})
    # Und diese nur etwas über den Moment — Last, Drosselung, ein Aussetzer.
    VORUEBERGEHEND = frozenset({408, 425, 429, 500, 502, 503, 504})
    # Was am Moment scheiterte, bekommt einen zweiten Anlauf: erst nach der
    # Runde, nach einer Pause und mit wenigen Fäden. Wer bei zwölf Abrufen
    # gleichzeitig ein 429 bekam, bekäme es bei sofortiger Wiederholung wieder.
    NOCHMAL_ARBEITER = 2
    NOCHMAL_PAUSE = 2.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._token = 0
        self._warteschlange = queue.Queue()
        self._headers = {"User-Agent": USER_AGENT}
        self._arbeiter = 0              # laufende Fäden dieser Runde
        self._gesamt = 0
        self._erledigt = 0
        self._gefunden = 0
        self._puffer = []
        self._schrott = []              # Adressen ohne Mediendatei dahinter
        self._fehlt = []                # Adressen, die der Server nicht kennt
        self._nochmal = []              # (url, typ) für den zweiten Anlauf
        self._wiederholt = set()        # schon einmal zurückgelegte Adressen
        self._letzte_meldung = 0.0
        self._quelle_zu = True          # kommt noch etwas nach?
        self._bekannt = set()           # schon eingereihte Adressen

    # -- Steuerung ------------------------------------------------------

    def beginnen(self, referer=None):
        """Neue Runde eröffnen. Was noch lief, gilt danach als überholt."""
        with self._lock:
            self._token += 1
            self._warteschlange = queue.Queue()
            self._headers = {"User-Agent": USER_AGENT}
            if referer:
                self._headers["Referer"] = referer
            self._arbeiter = 0
            self._gesamt = self._erledigt = self._gefunden = 0
            self._puffer = []
            self._schrott = []
            self._fehlt = []
            self._nochmal = []
            self._wiederholt = set()
            self._letzte_meldung = time.monotonic()
            self._quelle_zu = False
            self._bekannt = set()

    def einreihen(self, items, arbeiter=3):
        """Treffer zum Messen anmelden — auch während der Scan noch läuft.

        `arbeiter` ist die gewünschte Besetzung, keine Zugabe: es werden nur so
        viele Fäden ergänzt, dass die Zahl erreicht wird. Mehrfach dieselbe
        Adresse einzureihen ist erlaubt und folgenlos — der Scan liefert seine
        Treffer am Ende noch einmal vollständig.
        """
        with self._lock:
            if self._quelle_zu:
                return 0
            token = self._token
            for item in items:
                url = item.get("url")
                if not url or url in self._bekannt:
                    continue
                self._bekannt.add(url)
                self._warteschlange.put((url, item.get("type")))
                self._gesamt += 1
            neue = self._aufstocken(arbeiter, token)
            erledigt, gesamt = self._erledigt, self._gesamt

        for faden in neue:
            faden.start()
        self.progress.emit(erledigt, gesamt)
        return gesamt

    def abschliessen(self, arbeiter=12):
        """Es kommt nichts mehr — jetzt darf mit voller Besetzung gemessen werden."""
        with self._lock:
            if self._quelle_zu:
                return
            self._quelle_zu = True
            token = self._token
            neue = self._aufstocken(arbeiter, token)
            leer = self._arbeiter == 0

        for faden in neue:
            faden.start()
        if leer:
            # Nichts mehr zu tun: der Abschluss kommt sonst von keinem Faden,
            # weil gar keiner läuft.
            self._abschluss_melden(token)

    def cancel(self):
        with self._lock:
            self._token += 1
            self._quelle_zu = True
            self._arbeiter = 0
            self._warteschlange = queue.Queue()
            self._nochmal = []

    def is_running(self):
        with self._lock:
            return self._arbeiter > 0

    def _aufstocken(self, wunsch, token, pause=0.0):
        """Fäden ergänzen, bis `wunsch` erreicht ist. Aufrufer hält die Sperre."""
        fehlen = max(0, min(wunsch, self._warteschlange.qsize()) - self._arbeiter)
        self._arbeiter += fehlen
        return [threading.Thread(target=self._arbeiten, args=(token, pause),
                                 name="masse", daemon=True)
                for _ in range(fehlen)]

    def _nochmal_starten(self, token):
        """Den zweiten Anlauf einreihen. Aufrufer hält die Sperre.

        Rückgabe: die neuen Fäden — leer heisst, es ist nichts mehr offen.
        """
        if not self._nochmal:
            return []
        for eintrag in self._nochmal:
            self._warteschlange.put(eintrag)
        self._nochmal = []
        return self._aufstocken(self.NOCHMAL_ARBEITER, token, pause=self.NOCHMAL_PAUSE)

    def _nochmal_vormerken(self, token, url, typ):
        """Für den zweiten Anlauf zurücklegen. False: den hatte sie schon."""
        with self._lock:
            if token != self._token or url in self._wiederholt:
                return False
            self._wiederholt.add(url)
            self._nochmal.append((url, typ))
            return True

    @classmethod
    def _fehlerart(cls, fehler):
        """Was ein gescheiterter Abruf heisst: "fehlt", "nochmal" oder None.

        None ist „unklar": ein 403 kann Hotlink-Schutz sein und die Datei
        trotzdem existieren, ein Formatfehler wird beim zweiten Mal nicht
        besser.
        """
        if isinstance(fehler, requests.HTTPError):
            status = getattr(fehler.response, "status_code", 0)
            if status in cls.VERSCHWUNDEN:
                return "fehlt"
            return "nochmal" if status in cls.VORUEBERGEHEND else None
        if isinstance(fehler, requests.RequestException):
            return "nochmal"            # Zeitüberschreitung, abgerissene Verbindung
        return None

    @staticmethod
    def _gesamtgroesse(res):
        """Dateigrösse aus den Kopfzeilen.

        Bei einem Teilabruf steht sie hinter dem Schrägstrich von
        `Content-Range`; `Content-Length` beschreibt dann nur das Stück und
        zählt deshalb nur bei einer vollen Antwort.
        """
        bereich = res.headers.get("Content-Range", "")
        if "/" in bereich:
            rest = bereich.rsplit("/", 1)[1].strip()
            if rest.isdigit():
                return int(rest)
        if res.status_code == 200:
            laenge = res.headers.get("Content-Length", "")
            if laenge.isdigit():
                return int(laenge)
        return 0

    def _stueck(self, url, headers, grenze):
        """(rohdaten, gesamtgrösse, content_type) — die Grösse kostet keinen extra Abruf."""
        res = requests.get(url, timeout=15, headers=headers, stream=True)
        try:
            res.raise_for_status()
            gesamt = self._gesamtgroesse(res)
            rohdaten = b""
            for chunk in res.iter_content(chunk_size=8192):
                rohdaten += chunk
                if len(rohdaten) >= grenze:
                    break
            return rohdaten, gesamt, res.headers.get("Content-Type", "")
        finally:
            res.close()

    def _masse(self, url, basis_headers, ist_video):
        """`(masse, dauer, gesamtgrösse, html)` — masse ist (breite, höhe, animiert).

        `html` heisst: der Server hat mit HTTP 200 geantwortet, aber eine
        Webseite geschickt statt einer Mediendatei. Das ist der Normalfall
        hinter einer Paywall oder Anmeldeschranke — die Adresse endet auf
        `.mp4`, zurück kommen zweieinhalb Kilobyte Anmeldeformular. Ohne diese
        Prüfung steht das als Video in der Liste, lässt sich nicht abspielen und
        landet beim Herunterladen als unbrauchbare Datei auf der Platte.
        """
        kopf = dict(basis_headers, Range=f"bytes=0-{self.KOPF_BYTES - 1}")
        daten, groesse, art = self._stueck(url, kopf, self.KOPF_BYTES)
        if medientypen.ist_html(daten, art):
            return None, None, groesse, True

        masse = probe_bytes(daten)
        if not ist_video:
            return masse, None, groesse, False

        dauer = video_duration_from_bytes(daten)
        if masse and dauer:
            return masse, dauer, groesse, False

        # MP4s ohne „faststart" tragen ihren Index (`moov`) am Dateiende. Für
        # Bilder lohnt der zweite Abruf nicht — deren Kopf steht immer vorn.
        ende = dict(basis_headers, Range=f"bytes=-{self.ENDE_BYTES}")
        daten2, groesse2, _art2 = self._stueck(url, ende, self.ENDE_BYTES)
        return (masse or probe_bytes(daten2),
                dauer or video_duration_from_bytes(daten2),
                groesse or groesse2, False)

    def _arbeiten(self, token, pause=0.0):
        """Ein Faden: nimmt aus der Schlange, bis nichts mehr kommt."""
        try:
            if pause:
                time.sleep(pause)
            while True:
                with self._lock:
                    if token != self._token:
                        return
                    zu = self._quelle_zu
                    headers = dict(self._headers)
                try:
                    url, typ = self._warteschlange.get(timeout=self.ABHOLFRIST)
                except queue.Empty:
                    # Leer heisst nur dann Feierabend, wenn auch nichts mehr
                    # nachkommt — sonst wartet der Faden auf die nächste Seite.
                    if zu:
                        return
                    continue
                try:
                    masse, dauer, groesse, html = self._masse(url, headers, typ == "video")
                    ergebnis = (url, masse, dauer, groesse, "html" if html else None)
                except Exception as fehler:
                    # Früher wurde jeder Fehler still zu „Auflösung unklar". Auf
                    # einer getesteten Seite waren das zu neun Zehnteln tote Adressen — und
                    # der Rest Abrufe, die beim zweiten Mal glatt durchgingen.
                    art = self._fehlerart(fehler)
                    if art == "nochmal" and self._nochmal_vormerken(token, url, typ):
                        continue
                    ergebnis = (url, None, None, 0, "fehlt" if art == "fehlt" else None)
                self._eintragen(token, ergebnis)
        finally:
            self._faden_endet(token)

    def _eintragen(self, token, ergebnis):
        url, masse, dauer, groesse, grund = ergebnis
        melden = schrott = fehlt = None
        with self._lock:
            if token != self._token:
                return
            self._erledigt += 1
            if grund == "html":
                # Keine Mediendatei — die Auflösung wäre hier nicht „unbekannt",
                # sondern gegenstandslos. Der Eintrag gehört aus der Liste.
                self._schrott.append(url)
            elif grund == "fehlt":
                # Dasselbe Urteil, anderer Grund: herunterladen liesse sich
                # das genauso wenig.
                self._fehlt.append(url)
            elif masse or dauer or groesse:
                # Auch ohne Auflösung ist die Zeile etwas wert, sobald Laufzeit
                # oder Dateigrösse bekannt sind.
                self._gefunden += 1
                breite, hoehe, animiert = masse or (0, 0, False)
                self._puffer.append((url, breite, hoehe, animiert,
                                     dauer or 0.0, groesse or 0))
            jetzt = time.monotonic()
            if ((self._puffer or self._schrott or self._fehlt)
                    and (len(self._puffer) >= self.HAEPPCHEN
                         or jetzt - self._letzte_meldung >= self.TAKT)):
                melden, self._puffer = self._puffer, []
                schrott, self._schrott = self._schrott, []
                fehlt, self._fehlt = self._fehlt, []
                self._letzte_meldung = jetzt
            erledigt, gesamt = self._erledigt, self._gesamt

        if melden:
            self.results.emit(melden)
        if schrott:
            self.untauglich.emit(schrott, "html")
        if fehlt:
            self.untauglich.emit(fehlt, "fehlt")
        if erledigt % 10 == 0 or erledigt == gesamt:
            self.progress.emit(erledigt, gesamt)

    def _faden_endet(self, token):
        with self._lock:
            if token != self._token:
                return              # überholte Runde: der Zähler steht schon neu
            self._arbeiter -= 1
            if self._arbeiter or not self._quelle_zu:
                return
            # Der letzte Faden der Runde. Liegt noch etwas für den zweiten
            # Anlauf bereit, ist das nicht das Ende, sondern dessen Beginn.
            neue = self._nochmal_starten(token)
        for faden in neue:
            faden.start()
        if not neue:
            self._abschluss_melden(token)

    def _abschluss_melden(self, token):
        with self._lock:
            if token != self._token:
                return
            rest, self._puffer = self._puffer, []
            schrott, self._schrott = self._schrott, []
            fehlt, self._fehlt = self._fehlt, []
            gefunden, erledigt, gesamt = self._gefunden, self._erledigt, self._gesamt
        if rest:
            self.results.emit(rest)
        if schrott:
            self.untauglich.emit(schrott, "html")
        if fehlt:
            self.untauglich.emit(fehlt, "fehlt")
        self.progress.emit(erledigt, gesamt)
        self.finished.emit(gefunden)


class VideoFetchTask(_Task):
    """Holt ein Video in den Zwischenspeicher, damit es lokal abgespielt werden kann.

    Nötig, wenn der Player nicht direkt streamen darf — etwa bei Hotlink-Schutz,
    wo der Server einen `Referer` der Ursprungsseite sehen will. Anders als die
    Bildvorschau läuft das hier stückweise auf die Platte statt in den Speicher;
    Videos sind zu gross für RAM.

    Mit `max_bytes` wird nur der Anfang geholt. Das reicht dem Player, um ein
    Standbild daraus zu ziehen, ohne dafür 300 MB zu laden.
    """

    progress = Signal(str, int, int)    # url, geladen, gesamt (0 = unbekannt)
    loaded = Signal(str, str)           # url, dateipfad
    error = Signal(str, str)            # url, meldung

    def __init__(self, parent=None):
        super().__init__(parent)
        self._token = 0
        self._lock = threading.Lock()

    def start(self, url, referer=None, max_bytes=0):
        """`max_bytes` > 0 holt nur den Anfang — genug für ein Standbild."""
        with self._lock:
            self._token += 1
            token = self._token
        self._run_in_thread(self._work, url, referer, max_bytes, token)

    def cancel(self):
        with self._lock:
            self._token += 1

    def _is_current(self, token):
        with self._lock:
            return token == self._token

    def _work(self, url, referer, max_bytes, token):
        ziel = video_cache_path(url, max_bytes)
        if ziel.exists() and ziel.stat().st_size > 0:
            if self._is_current(token):
                self.loaded.emit(url, str(ziel))
            return

        def fortschritt(geladen, gesamt):
            if not max_bytes:
                self.progress.emit(url, geladen, gesamt)

        try:
            # Wechselt die Auswahl, bricht der Abruf ab.
            fertig = _datei_holen(url, ziel, referer,
                                  lambda: self._is_current(token),
                                  max_bytes=max_bytes, fortschritt=fortschritt)
            if fertig and self._is_current(token):
                self.loaded.emit(url, str(ziel))
        except Exception as e:
            if self._is_current(token):
                self.error.emit(url, str(e))
        if not max_bytes:
            video_cache_aufraeumen()


class VideoVorhalteTask(_Task):
    """Legt ein Video, das gerade in der Vorschau läuft, still im Zwischenspeicher ab.

    Der Player streamt, und was er streamt, ist beim nächsten Klick weg. Wer
    zwischen zwei Treffern hin und her schaltete, wartete jedes Mal erneut auf
    yt-dlp und lud das Video von vorn. Diese Aufgabe lädt parallel eine Kopie;
    ist sie fertig, spielt die Vorschau beim nächsten Mal von der Platte.

    Abgelegt wird unter der Adresse des *Treffers*, nicht unter der
    aufgelösten: die trägt ein Ablaufdatum und ist morgen eine andere.

    Anders als der Abruf für den Player läuft das weiter, wenn die Auswahl
    wechselt — sonst hätte man nur von Videos etwas, die man bis zum Ende
    ansieht. Damit Durchklicken keine Lawine auslöst, laufen höchstens
    `GLEICHZEITIG` Abrufe; ein neuer verdrängt den ältesten.
    """

    GLEICHZEITIG = 2

    fertig = Signal(str, str)           # treffer-adresse, dateipfad

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._laufend = []              # treffer-adressen, älteste zuerst

    def start(self, kennung, url, referer=None):
        """`kennung` ist die Adresse des Treffers, `url` die ladbare Datei."""
        with self._lock:
            if kennung in self._laufend or video_cache_treffer(kennung):
                return
            self._laufend.append(kennung)
            del self._laufend[:-self.GLEICHZEITIG]      # die ältesten fallen raus
        threading.Thread(target=self._work, args=(kennung, url, referer),
                         daemon=True).start()

    def laeuft(self, kennung):
        with self._lock:
            return kennung in self._laufend

    def _work(self, kennung, url, referer):
        ok = False
        try:
            ok = _datei_holen(url, video_cache_path(kennung), referer,
                              lambda: self.laeuft(kennung))
        except Exception as e:
            self.log.emit(f"Video nicht zwischengespeichert ({e})", "info")
        finally:
            with self._lock:
                if kennung in self._laufend:
                    self._laufend.remove(kennung)
        if ok:
            self.fertig.emit(kennung, str(video_cache_path(kennung)))
            video_cache_aufraeumen()
