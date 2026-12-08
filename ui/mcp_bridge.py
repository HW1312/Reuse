"""Führt die MCP-Werkzeuge aus — im richtigen Thread.

Der HTTP-Server läuft in einem Nebenthread. Zwei Sorten Werkzeuge:

* **Netzwerk** (Leads, Medien-Scan, Downloads) benutzen `requests` und dürfen
  dort bleiben, wo sie sind. Sie auf den GUI-Thread zu holen würde die
  Oberfläche für die Dauer der Abfrage einfrieren. Weil sie lange dauern
  können, laufen sie als **Auftrag** in einem eigenen Faden: ist er nach
  `wait_seconds` nicht fertig, bekommt der Client eine `job_id` und fragt mit
  `job_status` nach (siehe `_Auftrag`).
* **Qt** (rendern, Browser, Medien-Seite) fassen Qt-Objekte an und müssen auf
  den GUI-Thread. Dafür wandert ein Auftrag per Signal hinüber; der aufrufende
  Thread wartet auf ein Ereignis, bis die Antwort da ist.

Weil das Laden einer Seite selbst asynchron ist, wird ein Auftrag nicht im
Signal-Slot fertig, sondern später aus einem Rückruf heraus.
"""

import csv
import json
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView

from core import UniversalWebScraper, medientypen, protokoll
from core.lead_scraper import BusinessLeadScraper
from core.mcp_server import ToolError
from core.mcp_tools import TIEFE_MAX, WARTEN_MAX, WARTEN_STANDARD
from core.ratings import format_rating

from .browser import shared_profile
from .tasks import USER_AGENT, DimensionScanTask

# Werkzeuge, die Qt anfassen und deshalb auf den GUI-Thread gehören
QT_TOOLS = {
    "render_page", "render_html",
    "browser_open", "browser_state", "browser_wait", "browser_click",
    "browser_type", "browser_scroll", "browser_eval", "proxy_rotate",
    "media_page_scan", "media_page_items",
}

GESAMT_FRIST = 120.0      # Sekunden, bis ein Aufruf als gescheitert gilt
LADE_FRIST = 30000        # Millisekunden für das Laden einer Seite
MESS_MAX = 150            # so viele Treffer misst scan_media höchstens
LISTE_MAX = 300           # so viele Treffer gibt scan_media höchstens zurück

# Derselbe Vorgabewert wie im Eingabefeld der Medien-Seite.
STANDARD_ZIEL = Path.home() / "Downloads" / "ScrapedContent"


class _Job:
    """Ein Werkzeugaufruf auf dem Weg zum GUI-Thread und zurück."""

    def __init__(self, name, args):
        self.name = name
        self.args = args
        self.result = None
        self.error = None
        self._done = threading.Event()

    def finish(self, result=None, error=None):
        if self._done.is_set():
            return
        self.result = result
        self.error = error
        self._done.set()

    def erledigt(self):
        return self._done.is_set()

    def wait(self, timeout):
        return self._done.wait(timeout)


class _Auftrag:
    """Ein langer Werkzeugaufruf, der in seinem eigenen Faden weiterläuft.

    Clients brechen einen Aufruf nach ein bis zwei Minuten ab. Ein Download von
    zweihundert Videos dauert länger — lief er im Aufruf selbst, sähe niemand
    sein Ergebnis, und aufhalten liesse er sich auch nicht mehr. Als Auftrag
    läuft er weiter, meldet seinen Stand und lässt sich abbrechen.
    """

    def __init__(self, werkzeug):
        self.kennung = secrets.token_hex(6)
        self.werkzeug = werkzeug
        self.beginn = time.time()
        self.ende = None
        self.ergebnis = None
        self.fehler = None
        self.abgebrochen = False
        self.stand = {}             # Fortschritt, je Werkzeug frei belegt
        self.abbrechen = None       # gesetzt, sobald es etwas aufzuhalten gibt
        self._fertig = threading.Event()

    @property
    def laeuft(self):
        return not self._fertig.is_set()

    def fertig(self, ergebnis=None, fehler=None):
        self.ergebnis, self.fehler = ergebnis, fehler
        self.ende = time.time()
        self._fertig.set()

    def warten(self, sekunden):
        return self._fertig.wait(max(0.0, float(sekunden)))

    def bericht(self):
        if self.laeuft:
            zustand = "running"
        elif self.abgebrochen:
            zustand = "cancelled"
        else:
            zustand = "error" if self.fehler else "done"
        aus = {"job_id": self.kennung, "tool": self.werkzeug, "status": zustand,
               "seconds": round((self.ende or time.time()) - self.beginn, 1)}
        if self.stand:
            aus["progress"] = dict(self.stand)
        if self.fehler:
            aus["error"] = self.fehler
        # Auch nach einem Abbruch: was bis dahin geladen war, liegt auf der Platte.
        if not self.laeuft and self.ergebnis is not None:
            aus["result"] = self.ergebnis
        return aus


class McpBridge(QObject):
    """Nimmt Werkzeugaufrufe entgegen und führt sie aus."""

    _job_ready = Signal(object)

    AUFTRAEGE_MAX = 50          # so viele Aufträge bleiben abfragbar

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self._views = []            # verhindert das Einsammeln laufender Renderer
        self._auftraege = {}        # job_id -> _Auftrag
        self._auftrag_sperre = threading.Lock()
        self._job_ready.connect(self._run_on_gui, Qt.QueuedConnection)

    # ------------------------------------------------------------------
    # Einstieg — wird aus dem Server-Thread gerufen
    # ------------------------------------------------------------------

    def call(self, name, args):
        if name in QT_TOOLS:
            job = _Job(name, args)
            self._job_ready.emit(job)
            if not job.wait(GESAMT_FRIST):
                raise ToolError(f"Zeitüberschreitung nach {int(GESAMT_FRIST)} s")
            if job.error:
                raise ToolError(job.error)
            return job.result

        handler = getattr(self, f"_t_{name}", None)
        if handler is None:
            raise ToolError(f"Werkzeug nicht umgesetzt: {name}")
        return handler(args)

    def _run_on_gui(self, job):
        handler = getattr(self, f"_t_{job.name}", None)
        if handler is None:
            job.finish(error=f"Werkzeug nicht umgesetzt: {job.name}")
            return
        try:
            handler(job.args, job)
        except ToolError as e:
            job.finish(error=str(e))
        except Exception as e:
            job.finish(error=f"{type(e).__name__}: {e}")

    # ------------------------------------------------------------------
    # Aufträge
    # ------------------------------------------------------------------

    def _im_hintergrund(self, werkzeug, args, arbeit):
        """`arbeit(auftrag)` in eigenem Faden. Das Ergebnis, wenn es rechtzeitig kommt."""
        auftrag = _Auftrag(werkzeug)
        with self._auftrag_sperre:
            self._auftraege[auftrag.kennung] = auftrag
            # Die ältesten fertigen vergessen; laufende bleiben immer abfragbar.
            fertige = [k for k, a in self._auftraege.items() if not a.laeuft]
            for kennung in fertige[:max(0, len(self._auftraege) - self.AUFTRAEGE_MAX)]:
                del self._auftraege[kennung]

        def laufen():
            try:
                auftrag.fertig(ergebnis=arbeit(auftrag))
            except ToolError as e:
                auftrag.fertig(fehler=str(e))
            except Exception as e:
                auftrag.fertig(fehler=f"{type(e).__name__}: {e}")

        threading.Thread(target=laufen, name=f"mcp-{werkzeug}", daemon=True).start()
        if auftrag.warten(_wartezeit(args)):
            if auftrag.fehler:
                raise ToolError(auftrag.fehler)
            return auftrag.ergebnis
        return dict(auftrag.bericht(),
                    hint="Läuft noch. Mit job_status und dieser job_id nachfragen.")

    def _auftrag(self, args):
        kennung = _pflicht(args, "job_id")
        with self._auftrag_sperre:
            auftrag = self._auftraege.get(kennung)
        if auftrag is None:
            raise ToolError("Unbekannte job_id — nach einem Neustart der App oder "
                            f"nach {self.AUFTRAEGE_MAX} weiteren Aufträgen ist sie vergessen.")
        return auftrag

    def _t_job_status(self, args):
        auftrag = self._auftrag(args)
        auftrag.warten(_zahl(args, "wait_seconds", 0, 0, WARTEN_MAX))
        return auftrag.bericht()

    def _t_job_cancel(self, args):
        auftrag = self._auftrag(args)
        if not auftrag.laeuft:
            return auftrag.bericht()
        if auftrag.abbrechen is None:
            raise ToolError("Dieser Auftrag lässt sich gerade nicht abbrechen.")
        auftrag.abgebrochen = True
        auftrag.abbrechen()
        auftrag.warten(15)
        return auftrag.bericht()

    # ------------------------------------------------------------------
    # Seiten rendern — in einer eigenen, unsichtbaren Ansicht
    # ------------------------------------------------------------------

    def _neue_ansicht(self, breite=1280, hoehe=900):
        """Unsichtbare Ansicht auf dem gemeinsamen Profil.

        Bewusst kein `BrowserView`: dessen `createWindow` würde Pop-ups als
        neue Tabs in der sichtbaren Oberfläche öffnen.
        """
        view = QWebEngineView()
        view.setPage(QWebEnginePage(shared_profile(), view))
        view.setAttribute(Qt.WA_DontShowOnScreen, True)
        view.resize(breite, hoehe)
        view.show()
        self._views.append(view)
        return view

    def _entsorge(self, view):
        try:
            self._views.remove(view)
        except ValueError:
            pass
        try:
            view.stop()
            view.setPage(None)
            view.deleteLater()
        except Exception:
            pass

    def _lade_und_werte_aus(self, url, wait_ms, job, auswertung, breite=1280, hoehe=900):
        """Lädt eine Adresse und ruft danach `auswertung(view, fertig)` auf."""
        qurl = QUrl(url)
        if not qurl.isValid() or not qurl.scheme():
            job.finish(error=f"Keine gültige Adresse: {url}")
            return

        view = self._neue_ansicht(breite, hoehe)
        zustand = {"fertig": False}

        def abschluss(ergebnis=None, fehler=None):
            if zustand["fertig"]:
                return
            zustand["fertig"] = True
            self._entsorge(view)
            job.finish(result=ergebnis, error=fehler)

        def bei_ladeende(ok):
            if zustand["fertig"]:
                return
            if not ok:
                abschluss(fehler=f"Seite konnte nicht geladen werden: {url}")
                return
            QTimer.singleShot(max(0, int(wait_ms)),
                              lambda: auswertung(view, abschluss))

        view.loadFinished.connect(bei_ladeende)
        QTimer.singleShot(LADE_FRIST,
                          lambda: abschluss(fehler=f"Zeitüberschreitung beim Laden von {url}"))
        view.setUrl(qurl)

    def _t_render_page(self, args, job):
        url = _pflicht(args, "url")
        wait = int(args.get("wait_ms", 800))

        def auswerten(view, fertig):
            js = "document.body ? document.body.innerText : ''"
            view.page().runJavaScript(js, lambda text: fertig({
                "url": view.url().toString(),
                "title": view.title(),
                "text": (text or "").strip(),
                "length": len(text or ""),
            }))

        self._lade_und_werte_aus(url, wait, job, auswerten)

    def _t_render_html(self, args, job):
        url = _pflicht(args, "url")
        wait = int(args.get("wait_ms", 800))

        def auswerten(view, fertig):
            js = "document.documentElement ? document.documentElement.outerHTML : ''"
            view.page().runJavaScript(js, lambda html: fertig({
                "url": view.url().toString(),
                "title": view.title(),
                "html": html or "",
                "length": len(html or ""),
            }))

        self._lade_und_werte_aus(url, wait, job, auswerten)

    # ------------------------------------------------------------------
    # Browser steuern — auf den sichtbaren Tabs
    # ------------------------------------------------------------------

    def _aktive_seite(self):
        view = self.window.browser.current_view()
        if view is None:
            raise ToolError("Im Browser ist kein Tab offen")
        return view

    @staticmethod
    def _rahmen_kette(view, muster):
        """Hauptrahmen bis zum gesuchten Rahmen, in dieser Reihenfolge.

        Die ganze Kette statt nur des Ziels: für einen echten Klick muss die
        Lage jedes Rahmens in seinem Elternrahmen aufaddiert werden.
        """
        haupt = view.page().mainFrame()
        muster = (muster or "").strip()
        if not muster:
            return [haupt]
        offen = [[haupt]]
        while offen:
            kette = offen.pop(0)
            for kind in kette[-1].children():
                weiter = kette + [kind]
                if muster in kind.url().toString():
                    return weiter
                offen.append(weiter)
        raise ToolError(f"Kein Rahmen, dessen Adresse „{muster}“ enthält — "
                        "browser_state listet die Rahmen der Seite.")

    def _js_auf_aktiver_seite(self, script, job, umformen=None, rahmen=""):
        """Ein Skript, das ein Objekt liefert, im Tab oder Rahmen ausführen."""
        view = self._aktive_seite()
        ziel = self._rahmen_kette(view, rahmen)[-1]

        def antwort(wert):
            # Ausnahmen hier landen sonst in Qts Rückruf und nie beim Aufrufer.
            try:
                job.finish(result=umformen(wert) if umformen else wert)
            except ToolError as e:
                job.finish(error=str(e))
            except Exception as e:
                job.finish(error=f"{type(e).__name__}: {e}")

        _js_json(ziel, script, antwort)
        QTimer.singleShot(15000,
                          lambda: job.finish(error="Zeitüberschreitung im Browser"))

    def _t_browser_open(self, args, job):
        url = _pflicht(args, "url")
        neu = bool(args.get("new_tab", True))
        warten = bool(args.get("wait", True))
        browser = self.window.browser
        view = browser.open_url(url, new_tab=neu)
        self.window.switch_page("browser")
        if view is None:
            job.finish(error=f"Adresse nicht verwendbar: {url}")
            return

        def ergebnis(geladen):
            try:
                return {"opened": url, "url": view.url().toString(),
                        "title": view.title(), "loaded": geladen,
                        "tabs": browser.tab_count()}
            except RuntimeError:
                return {"opened": url, "loaded": False, "note": "Tab wurde geschlossen"}

        if not warten:
            job.finish(result=ergebnis(False))
            return

        # Früher kam die Antwort sofort — ein gleich folgendes browser_eval
        # lief dann auf der halb geladenen oder noch der alten Seite.
        zustand = {"fertig": False}

        def fertig(ok):
            if zustand["fertig"]:
                return
            zustand["fertig"] = True
            try:
                view.loadFinished.disconnect(fertig)
            except (RuntimeError, TypeError):
                pass
            job.finish(result=ergebnis(bool(ok)))

        view.loadFinished.connect(fertig)
        QTimer.singleShot(LADE_FRIST, lambda: fertig(False))

    def _t_browser_state(self, args, job):
        browser = self.window.browser
        tabs = []
        for i in range(browser.tabs.count()):
            v = browser.tabs.widget(i)
            if v is None:
                continue
            tabs.append({"index": i, "title": v.title(),
                         "url": v.url().toString(),
                         "active": i == browser.tabs.currentIndex()})
        aktiv = browser.current_view()
        blocker = {}
        if browser._interceptor is not None:
            blocker = dict(browser._interceptor.counts_for(browser._current_host()))

        rahmen = []
        if aktiv is not None:
            offen = [(kind, 1) for kind in aktiv.page().mainFrame().children()]
            while offen and len(rahmen) < 50:
                frame, tiefe = offen.pop(0)
                rahmen.append({"url": frame.url().toString(), "depth": tiefe})
                offen.extend((kind, tiefe + 1) for kind in frame.children())

        job.finish(result={
            "tabs": tabs,
            "active_url": aktiv.url().toString() if aktiv else "",
            "active_title": aktiv.title() if aktiv else "",
            "loading": aktiv.page().isLoading() if aktiv else False,
            "frames": rahmen,
            "blocked_on_page": blocker,
            "blocker_enabled": browser.filters.enabled,
        })

    def _t_browser_wait(self, args, job):
        view = self._aktive_seite()
        selektor = (args.get("selector") or "").strip()
        rahmen = args.get("frame")
        dauer = _zahl(args, "timeout_ms", 15000, 100, 100000)
        beginn = time.monotonic()
        frist = beginn + dauer / 1000.0
        script = f"""(function() {{
  var sel = {json.dumps(selektor)};
  return {{ready: document.readyState, url: location.href,
           found: sel ? !!document.querySelector(sel) : null}};
}})();"""

        def pruefen():
            if job.erledigt():
                return
            try:
                ziel = self._rahmen_kette(view, rahmen)[-1]
                laedt = view.page().isLoading()
            except ToolError as e:
                # Der Rahmen kann erst noch entstehen.
                if time.monotonic() > frist:
                    job.finish(error=str(e))
                else:
                    QTimer.singleShot(300, pruefen)
                return
            except RuntimeError:
                job.finish(error="Der Tab wurde geschlossen")
                return

            def antwort(stand):
                if job.erledigt():
                    return
                stand = stand if isinstance(stand, dict) else {}
                if (not laedt and stand.get("ready") == "complete"
                        and (not selektor or stand.get("found"))):
                    job.finish(result=dict(stand, waited_ms=int(
                        (time.monotonic() - beginn) * 1000)))
                elif time.monotonic() > frist:
                    job.finish(error="Zeitüberschreitung — zuletzt: "
                                     + json.dumps(dict(stand, loading=laedt)))
                else:
                    QTimer.singleShot(300, pruefen)

            _js_json(ziel, script, antwort)

        pruefen()
        # Falls ein Rahmen während des Wartens verschwindet und nie antwortet.
        QTimer.singleShot(dauer + 2000,
                          lambda: job.finish(error="Zeitüberschreitung beim Warten"))

    def _t_browser_click(self, args, job):
        selector = _pflicht(args, "selector")
        rahmen = args.get("frame")
        if not bool(args.get("trusted", True)):
            script = f"""(function() {{
  var el = document.querySelector({json.dumps(selector)});
  if (!el) return {{ok: false, reason: 'kein Element passt auf den Selektor'}};
  el.scrollIntoView({{block: 'center'}});
  el.click();
  return {{ok: true, tag: el.tagName, text: (el.innerText || '').slice(0, 120), trusted: false}};
}})();"""
            self._js_auf_aktiver_seite(script, job, _pruefe_js, rahmen)
            return

        # Ein Klick per `element.click()` kommt mit `isTrusted = false` an, und
        # viele Seiten übergehen ihn — Player, Zustimmungsbanner, alles hinter
        # einer Nutzergeste. Ein echter Mausklick muss auf die sichtbare Fläche,
        # also muss der Browser-Reiter vorn sein.
        self.window.switch_page("browser")
        view = self._aktive_seite()
        kette = self._rahmen_kette(view, rahmen)

        def klicken(punkt):
            x, y, element = punkt
            zoom = view.zoomFactor()
            wx, wy = x * zoom, y * zoom
            ziel = view.focusProxy() or view
            if not (0 <= wx < ziel.width() and 0 <= wy < ziel.height()):
                job.finish(error="Das Element liegt ausserhalb des sichtbaren "
                                 "Bereichs — trusted=false versuchen")
                return
            _mausklick(ziel, wx, wy)
            job.finish(result=dict(element, ok=True, trusted=True,
                                   x=round(wx), y=round(wy)))

        self._element_mitte(kette, selector, klicken, job)

    def _element_mitte(self, kette, selector, weiter, job):
        """Die Mitte des Elements in Koordinaten des Hauptrahmens ermitteln.

        Drei Schritte, jeder ein eigener JavaScript-Aufruf, weil jeder Rahmen
        seinen eigenen Rückruf braucht: erst ins Bild scrollen, dann das Element
        im Zielrahmen vermessen, dann die Lage jedes Rahmens in seinem
        Elternrahmen aufaddieren. Gemessen wird erst nach dem Scrollen — ein
        Scrollen im inneren Rahmen kann die äusseren mitbewegen.
        """
        sel = json.dumps(selector)
        scrollen = f"""(function() {{
  var el = document.querySelector({sel});
  if (!el) return {{ok: false, reason: 'kein Element passt auf den Selektor'}};
  el.scrollIntoView({{block: 'center', inline: 'center'}});
  return {{ok: true}};
}})();"""
        messen = f"""(function() {{
  var el = document.querySelector({sel});
  if (!el) return {{ok: false, reason: 'das Element ist verschwunden'}};
  var r = el.getBoundingClientRect();
  if (!r.width || !r.height) return {{ok: false, reason: 'das Element ist nicht sichtbar'}};
  var x = r.left + r.width / 2, y = r.top + r.height / 2;
  var oben = document.elementFromPoint(x, y);
  var verdeckt = oben && oben !== el && !el.contains(oben)
      ? (oben.tagName + (oben.id ? '#' + oben.id : '') +
         (typeof oben.className === 'string' && oben.className ? '.' + oben.className.split(' ')[0] : ''))
      : '';
  return {{ok: true, x: x, y: y, tag: el.tagName,
           text: (el.innerText || '').slice(0, 120), covered_by: verdeckt}};
}})();"""

        def fehler_oder(wert):
            if not isinstance(wert, dict):
                job.finish(error="Keine Antwort aus der Seite")
                return None
            if wert.get("ok") is False:
                job.finish(error=wert.get("reason", "Aktion fehlgeschlagen"))
                return None
            return wert

        def nach_scrollen(wert):
            if fehler_oder(wert) is not None:
                QTimer.singleShot(250, lambda: _js_json(kette[-1], messen, nach_messen))

        def nach_messen(wert):
            element = fehler_oder(wert)
            if element is None:
                return
            punkt = [element.pop("x"), element.pop("y")]
            element.pop("ok", None)
            if not element.get("covered_by"):
                element.pop("covered_by", None)
            if len(kette) > 1:
                element["frame"] = kette[-1].url().toString()
            versatz(len(kette) - 2, punkt, element)

        def versatz(stufe, punkt, element):
            if stufe < 0:
                weiter((punkt[0], punkt[1], element))
                return
            eltern, kind = kette[stufe], kette[stufe + 1]
            geschwister = eltern.children()
            stelle = next((i for i, f in enumerate(geschwister)
                           if f.url() == kind.url() and f.htmlName() == kind.htmlName()), 0)
            script = f"""(function(name, url, stelle) {{
  var alle = Array.prototype.slice.call(document.querySelectorAll('iframe, frame'));
  var el = null;
  if (name) el = alle.filter(function(f) {{ return f.name === name || f.id === name; }})[0] || null;
  if (!el) el = alle.filter(function(f) {{ return f.src === url; }})[0] || null;
  if (!el) el = alle[stelle] || null;
  if (!el) return {{ok: false, reason: 'Rahmen im Elternrahmen nicht gefunden'}};
  var r = el.getBoundingClientRect();
  return {{ok: true, x: r.left + el.clientLeft, y: r.top + el.clientTop}};
}})({json.dumps(kind.htmlName())}, {json.dumps(kind.url().toString())}, {stelle});"""

            def antwort(wert):
                lage = fehler_oder(wert)
                if lage is not None:
                    versatz(stufe - 1, [punkt[0] + lage["x"], punkt[1] + lage["y"]], element)

            _js_json(eltern, script, antwort)

        _js_json(kette[-1], scrollen, nach_scrollen)
        QTimer.singleShot(15000, lambda: job.finish(error="Zeitüberschreitung im Browser"))

    def _t_browser_type(self, args, job):
        selector = _pflicht(args, "selector")
        text = args.get("text", "")
        absenden = bool(args.get("submit", False))
        script = f"""(function() {{
  var el = document.querySelector({json.dumps(selector)});
  if (!el) return {{ok: false, reason: 'kein Element passt auf den Selektor'}};
  var text = {json.dumps(text)};
  el.scrollIntoView({{block: 'center'}});
  el.focus();
  if (el.isContentEditable) {{
    el.textContent = text;
    el.dispatchEvent(new InputEvent('input', {{bubbles: true, inputType: 'insertText', data: text}}));
  }} else {{
    var proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype
              : el instanceof HTMLInputElement ? HTMLInputElement.prototype
              : el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : null;
    if (!proto) return {{ok: false, reason: 'das Element ist kein Eingabefeld'}};
    // Über den Setter des Prototyps statt `el.value = …`: React und Vue
    // merken sich den Wert selbst und übersehen eine direkte Zuweisung.
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, text);
    el.dispatchEvent(new Event('input', {{bubbles: true}}));
    el.dispatchEvent(new Event('change', {{bubbles: true}}));
  }}
  if ({json.dumps(absenden)}) {{
    var form = el.form || el.closest('form');
    if (form && form.requestSubmit) form.requestSubmit();
    else if (form) form.submit();
    else ['keydown', 'keypress', 'keyup'].forEach(function(t) {{
      el.dispatchEvent(new KeyboardEvent(t, {{key: 'Enter', code: 'Enter', keyCode: 13,
                                              which: 13, bubbles: true}}));
    }});
  }}
  // Nur die Länge zurück: das Feld kann ein Passwort sein.
  return {{ok: true, tag: el.tagName, length: text.length}};
}})();"""
        self._js_auf_aktiver_seite(script, job, _pruefe_js, args.get("frame"))

    def _t_browser_scroll(self, args, job):
        selector = (args.get("selector") or "").strip()
        wohin = (args.get("to") or "").strip().lower()
        pixel = int(args.get("pixels") or 0)
        if wohin not in ("", "top", "bottom"):
            raise ToolError("to muss top oder bottom sein")
        if not (selector or wohin or pixel):
            raise ToolError("selector, to oder pixels angeben")
        script = f"""(function() {{
  var sel = {json.dumps(selector)}, wohin = {json.dumps(wohin)}, pixel = {pixel};
  var s = document.scrollingElement || document.documentElement;
  if (sel) {{
    var el = document.querySelector(sel);
    if (!el) return {{ok: false, reason: 'kein Element passt auf den Selektor'}};
    el.scrollIntoView({{block: 'center'}});
  }} else if (wohin === 'top') {{
    window.scrollTo(0, 0);
  }} else if (wohin === 'bottom') {{
    window.scrollTo(0, s.scrollHeight);
  }} else {{
    window.scrollBy(0, pixel);
  }}
  return {{ok: true, scrollY: Math.round(window.scrollY), scrollHeight: s.scrollHeight,
           viewport: window.innerHeight}};
}})();"""
        self._js_auf_aktiver_seite(script, job, _pruefe_js, args.get("frame"))

    def _t_browser_eval(self, args, job):
        script = _pflicht(args, "script")
        view = self._aktive_seite()
        ziel = self._rahmen_kette(view, args.get("frame"))[-1]
        # Der Rückgabewert soll auch ein Objekt sein dürfen — dafür muss er als
        # JSON über die Grenze (siehe `_js_json`). Ausgewertet wird über `eval`,
        # damit auch Anweisungsfolgen wie `var a = 1; a + 1` ihren letzten Wert
        # liefern. Verbietet die Seite `eval` (CSP), ist das Skript nicht
        # gelaufen und läuft einmal direkt — dann kommen nur Text, Zahlen und
        # Wahrheitswerte zurück.
        verpackt = f"""(function() {{
  var wert;
  try {{ wert = (0, eval)({json.dumps(script)}); }}
  catch (e) {{ return {{fehler: String(e && e.message || e), csp: e instanceof EvalError}}; }}
  try {{ JSON.stringify(wert); return {{wert: wert === undefined ? null : wert}}; }}
  catch (e) {{ return {{wert: String(wert)}}; }}
}})()"""

        def roh(wert):
            job.finish(result={"result": wert, "note": "Die Seite verbietet eval — "
                               "Objekte kommen hier nur als leerer Text an."})

        def antwort(ergebnis):
            if not isinstance(ergebnis, dict):
                job.finish(error="Keine Antwort aus der Seite")
            elif ergebnis.get("csp"):
                ziel.runJavaScript(script, 0, roh)
            elif "fehler" in ergebnis:
                job.finish(error=f"JavaScript-Fehler: {ergebnis['fehler']}")
            else:
                job.finish(result={"result": ergebnis.get("wert")})

        _js_json(ziel, verpackt, antwort)
        QTimer.singleShot(15000, lambda: job.finish(error="Zeitüberschreitung im Browser"))

    # ------------------------------------------------------------------
    # Proxys
    # ------------------------------------------------------------------

    def _t_proxy_rotate(self, args, job):
        proxy = self.window.browser.rotate_proxy(announce=True)
        job.finish(result={
            "active": proxy.label if proxy else None,
            "note": "Ohne aktiven Pool bleibt die Verbindung direkt.",
        })

    def _t_proxy_status(self, args):
        pool = self.window.proxy_pool
        s = self.window.settings
        stats = pool.stats() if pool else {"total": 0, "ok": 0, "fail": 0, "unknown": 0}
        aktiv = self.window.browser.active_proxy()
        return {
            "mode": s.get("proxy_mode", "off"),
            "for_scraper": bool(s.get("proxy_for_scraper", True)),
            "for_browser": bool(s.get("proxy_for_browser", False)),
            "stats": stats,
            # Kennwörter bleiben aussen vor — `label` enthält nur Benutzername,
            # Host und Port.
            "active": aktiv.label if aktiv else None,
        }

    # ------------------------------------------------------------------
    # Leads — laufen als Auftrag
    # ------------------------------------------------------------------

    def _pool_fuer_scraper(self):
        s = self.window.settings
        if s.get("proxy_mode", "off") == "off" or not s.get("proxy_for_scraper", True):
            return None
        return self.window.proxy_pool

    def _t_find_leads(self, args):
        query = _pflicht(args, "query")
        ort = _pflicht(args, "location")
        land = (args.get("country") or "CH").upper()
        limit = _zahl(args, "limit", 20, 1, 100)

        def arbeit(auftrag):
            scraper = BusinessLeadScraper(
                proxy_pool=self._pool_fuer_scraper(),
                threads=int(self.window.settings.get("threads", 8)),
                einstellungen=self.window.settings,
                lead_cache=getattr(self.window, "lead_cache", None))
            auftrag.abbrechen = lambda: setattr(scraper, "stop_requested", True)
            try:
                leads = scraper.scrape_leads(query, ort, country_code=land,
                                             max_results=limit)
            finally:
                scraper.close()
            return self._leads_ergebnis(leads[:limit], query, ort, land)

        return self._im_hintergrund("find_leads", args, arbeit)

    def _leads_ergebnis(self, leads, query, ort, land):
        ergebnis = []
        for lead in leads:
            ergebnis.append({
                "name": lead.get("name", ""),
                "phone": lead.get("phone", ""),
                "email": lead.get("email", ""),
                "email2": lead.get("email2", "-"),
                "address": lead.get("address", ""),
                "website": lead.get("website", ""),
                "rating": lead.get("rating"),
                "rating_count": lead.get("rating_count"),
                "rating_source": lead.get("rating_source", ""),
                "rating_display": format_rating(lead.get("rating"),
                                                lead.get("rating_count")),
                "score": lead.get("score", 0),
                "score_reasons": [g["text"] for g in (lead.get("score_gruende") or [])],
                "contact_person": lead.get("contact_person", "-"),
                "contact_role": lead.get("contact_role", "-"),
                "social_links": lead.get("social_links") or {},
                "web_status": lead.get("web_status", "-"),
                "web_cms": lead.get("web_cms", "-"),
                "web_https": lead.get("web_https"),
                "web_mobile": lead.get("web_mobil"),
                "web_year": lead.get("web_jahr"),
                # Stand hier schon immer, war aber immer leer: das Feld wurde
                # nirgends gesetzt. Jetzt trägt es der Sammler ein.
                "source": lead.get("source", "-"),
            })
        self.window.mcp_last_leads = ergebnis
        mit_bewertung = sum(1 for r in ergebnis if r["rating"] is not None)
        return {
            "query": f"{query} in {ort} ({land})",
            "count": len(ergebnis),
            "with_rating": mit_bewertung,
            "with_email": sum(1 for r in ergebnis if r["email"] not in ("", "-")),
            "note": "Bewertungen und Technikangaben stehen nur dort, wo sie belegt "
                    "sind — geraten wird nichts. `score` folgt dem in den "
                    "Einstellungen gewählten Profil, `score_reasons` erklärt ihn. "
                    "Teilweise © OpenStreetMap-Mitwirkende (ODbL).",
            "leads": ergebnis,
        }

    # ------------------------------------------------------------------
    # Medien — Scan, Messung, Auflösen, Downloads
    # ------------------------------------------------------------------

    def _zielordner(self):
        """Der Zielordner der Medien-Seite — dort landen auch Downloads über MCP.

        Früher stand hier fest `Downloads\\ScrapedContent`, gleich was auf der
        Medien-Seite eingestellt war, obwohl der MCP-Reiter den eingestellten
        Ordner versprach.
        """
        return Path(getattr(self.window, "download_dir", "") or STANDARD_ZIEL)

    def _neuer_scraper(self, render_js=False, fuer_download=False):
        """Scraper mit den Einstellungen der App und, falls aktiv, dem Proxy-Pool."""
        dubletten = None
        if fuer_download and self.window.settings.get("dedup_downloads", True):
            dubletten = getattr(self.window, "dubletten", None)
        return UniversalWebScraper(
            output_dir=str(self._zielordner()),
            use_selenium=bool(render_js),
            proxy_pool=self._pool_fuer_scraper(),
            dublette_index=dubletten,
            # Ins Laufprotokoll statt auf die Konsole — sonst fände read_log
            # von einem Scan über MCP keine Zeile.
            log_callback=lambda text, stufe="info": protokoll.schreiben(text, "mcp", stufe),
        )

    def _t_scan_media(self, args):
        url = _pflicht(args, "url")
        art = (args.get("kind") or "all").lower()
        tiefe = _zahl(args, "depth", 1, 1, TIEFE_MAX)
        render = bool(args.get("render_js", False))
        messen = bool(args.get("measure", True))

        def arbeit(auftrag):
            s = dict(self.window.settings, depth=tiefe)
            scraper = self._neuer_scraper(render_js=render)
            auftrag.abbrechen = scraper.stop
            auftrag.stand["phase"] = "scan"
            try:
                items = scraper.scan_media(url, s)
            finally:
                scraper.close()
            if art != "all":
                items = [i for i in items if i.get("type") == art]

            entfernt = 0
            if messen and not auftrag.abgebrochen:
                auftrag.stand["phase"] = "measure"
                items, entfernt = self._messen(items, auftrag)

            zusammenfassung = {}
            for i in items:
                zusammenfassung[i["type"]] = zusammenfassung.get(i["type"], 0) + 1
            return {
                "url": url,
                "count": len(items),
                "by_type": zusammenfassung,
                "removed_not_media": entfernt,
                "truncated": len(items) > LISTE_MAX,
                "items": [_treffer(i) for i in items[:LISTE_MAX]],
            }

        return self._im_hintergrund("scan_media", args, arbeit)

    def _messen(self, items, auftrag):
        """Auflösung, Laufzeit und Grösse nachtragen — wie die Medien-Seite.

        Dieselbe Messung wie dort, mit demselben Urteil: steht hinter einer
        Adresse eine Webseite statt einer Datei, fliegt sie hinaus. Seiten und
        Manifeste werden nicht gemessen; hinter ihnen steht absichtlich keine
        Datei.
        """
        messer = DimensionScanTask()
        ziele = [i for i in items
                 if i.get("type") in ("image", "gif", "video") and not i.get("stream")]
        ziele = ziele[:MESS_MAX]
        webseiten = set()

        def eins(item):
            if auftrag.abgebrochen:
                return
            kopf = {"User-Agent": USER_AGENT}
            if item.get("page"):
                kopf["Referer"] = item["page"]
            try:
                masse, dauer, groesse, html = messer._masse(
                    item["url"], kopf, item.get("type") == "video")
            except Exception:
                return
            if html:
                webseiten.add(item["url"])
                return
            breite, hoehe, animiert = masse or (0, 0, False)
            if breite and hoehe:
                item["width"], item["height"] = breite, hoehe
            if animiert and item.get("type") == "image":
                item["type"] = "gif"
            if dauer:
                item["duration"] = round(float(dauer), 2)
            if groesse:
                item["bytes"] = int(groesse)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(eins, ziele))
        auftrag.stand["measured"] = len(ziele)
        rest = [i for i in items if i["url"] not in webseiten]
        return rest, len(items) - len(rest)

    def _t_resolve_video(self, args):
        url = _pflicht(args, "url")
        referer = (args.get("referer") or "").strip() or None

        def arbeit(auftrag):
            scraper = self._neuer_scraper()
            auftrag.abbrechen = scraper.stop
            try:
                ziel = scraper.adresse_aufloesen(url, referer=referer)
            finally:
                scraper.close()
            if not ziel:
                raise ToolError("Keine abspielbare Adresse gefunden — möglich sind "
                                "Anmeldung, Regionssperre oder eine Seite, die "
                                "yt-dlp nicht kennt. read_log zeigt Einzelheiten.")
            ext = medientypen.bestimme(ziel, standard_art="video")[0]
            return {"url": url, "playable_url": ziel,
                    "is_manifest": ext in (".m3u8", ".mpd"),
                    "note": "Die Adresse gilt oft nur wenige Stunden."}

        return self._im_hintergrund("resolve_video", args, arbeit)

    def _t_download_media(self, args):
        url = _pflicht(args, "url")
        art = (args.get("kind") or "all").lower()
        tiefe = _zahl(args, "depth", 1, 1, TIEFE_MAX)
        limit = _zahl(args, "limit", 25, 1, 200)

        def arbeit(auftrag):
            # Die Tiefe gehört begrenzt wie bei scan_media — sonst galt die aus
            # den Einstellungen der App, und die darf dort sogar auf ∞ stehen.
            s = dict(self.window.settings, depth=tiefe)
            scraper = self._neuer_scraper(fuer_download=True)
            auftrag.abbrechen = scraper.stop
            try:
                auftrag.stand["phase"] = "scan"
                items = scraper.scan_media(url, s)
                if art != "all":
                    items = [i for i in items if i.get("type") == art]
                if auftrag.abgebrochen:
                    return self._download_ergebnis([], {})
                return self._laden(scraper, items[:limit], s, auftrag)
            finally:
                scraper.close()

        return self._im_hintergrund("download_media", args, arbeit)

    def _t_download_urls(self, args):
        roh = args.get("items")
        if not isinstance(roh, list) or not roh:
            raise ToolError("items muss eine nicht leere Liste sein")
        if len(roh) > 500:
            raise ToolError("Höchstens 500 Einträge je Aufruf")
        items = [_eintrag(r) for r in roh]

        def arbeit(auftrag):
            s = dict(self.window.settings)
            scraper = self._neuer_scraper(fuer_download=True)
            auftrag.abbrechen = scraper.stop
            try:
                return self._laden(scraper, items, s, auftrag)
            finally:
                scraper.close()

        return self._im_hintergrund("download_urls", args, arbeit)

    def _laden(self, scraper, items, settings, auftrag):
        """Den Download laufen lassen und je Eintrag berichten, was geschah."""
        for nummer, item in enumerate(items):
            item["id"] = nummer
        meldungen = {}
        sperre = threading.Lock()
        auftrag.stand.update(phase="download", total=len(items), done=0,
                             saved=0, duplicates=0, failed=0)
        zaehler = {"fertig": "saved", "doppelt": "duplicates",
                   "fehler": "failed", "abbruch": "failed"}

        def melder(kennung, meldung):
            status = meldung.get("status")
            if status == "laeuft":
                return
            with sperre:
                meldungen[kennung] = meldung
                auftrag.stand["done"] += 1
                auftrag.stand[zaehler.get(status, "failed")] += 1

        scraper.download_items(items, settings, melder=melder)
        return self._download_ergebnis(items, meldungen)

    def _download_ergebnis(self, items, meldungen):
        dateien = []
        for item in items:
            meldung = meldungen.get(item["id"], {"status": "abbruch"})
            eintrag = {"url": item["url"], "status": meldung.get("status")}
            if meldung.get("pfad"):
                eintrag["path"] = str(meldung["pfad"])
            if meldung.get("text"):
                eintrag["error"] = meldung["text"]
            dateien.append(eintrag)
        anzahl = {s: sum(1 for d in dateien if d["status"] == s)
                  for s in ("fertig", "doppelt", "fehler", "abbruch")}
        return {
            "folder": str(self._zielordner()),
            "requested": len(items),
            "saved": anzahl["fertig"],
            "duplicates": anzahl["doppelt"],
            "failed": anzahl["fehler"] + anzahl["abbruch"],
            "note": "Dateien tragen Zufallsnamen. „doppelt“ heisst: derselbe "
                    "Inhalt lag schon vor, path zeigt das Original.",
            "files": dateien,
        }

    def _t_export_leads(self, args):
        leads = getattr(self.window, "mcp_last_leads", None) or \
            self.window.leads_page.leads
        if not leads:
            raise ToolError("Keine Leads vorhanden — zuerst find_leads aufrufen "
                            "oder auf der Leads-Seite suchen.")

        art = (args.get("format") or "csv").lower()
        if art not in ("csv", "json"):
            raise ToolError("format muss csv oder json sein")

        name = (args.get("filename") or "").strip()
        if not name:
            name = f"leads_{time.strftime('%Y-%m-%d_%H%M')}.{art}"
        name = Path(name).name          # keine Pfadangaben von aussen
        if not name.lower().endswith("." + art):
            name += "." + art

        ordner = self._zielordner()
        ordner.mkdir(parents=True, exist_ok=True)
        pfad = ordner / name

        if art == "json":
            pfad.write_text(json.dumps(leads, ensure_ascii=False, indent=2),
                            encoding="utf-8")
        else:
            felder = ["score", "name", "phone", "email", "email2", "address",
                      "website", "contact_person", "contact_role",
                      "rating", "rating_count", "rating_source",
                      "web_cms", "web_status", "source"]
            with open(pfad, "w", newline="", encoding="utf-8-sig") as f:
                schreiber = csv.DictWriter(f, fieldnames=felder, delimiter=";",
                                           extrasaction="ignore")
                schreiber.writeheader()
                # Verschachteltes (social_links, score_gruende) passt nicht in
                # eine Zelle — dafür gibt es das JSON-Format.
                schreiber.writerows(leads)

        return {"saved": str(pfad), "count": len(leads), "format": art}

    # ------------------------------------------------------------------
    # Medien-Seite der App
    # ------------------------------------------------------------------

    def _medienliste(self, args):
        seite = self.window.media_page
        art = (args.get("kind") or "all").lower()
        ab = _zahl(args, "offset", 0, 0, 10 ** 9)
        limit = _zahl(args, "limit", 200, 1, 1000)
        auswahl = [x for x in seite.items if art == "all" or x.get("type") == art]
        return {
            "url": seite.url_input.text().strip(),
            "folder": str(self._zielordner()),
            "scan_running": seite.scan_task.is_running(),
            "measuring": seite.dimension_task.is_running(),
            "count": len(auswahl),
            "offset": ab,
            "items": [dict(_treffer(x), id=x.get("id"),
                           checked=x.get("id") in seite.checked_ids,
                           visible=seite._item_visible(x))
                      for x in auswahl[ab:ab + limit]],
        }

    def _t_media_page_items(self, args, job):
        job.finish(result=self._medienliste(args))

    def _t_media_page_scan(self, args, job):
        url = _pflicht(args, "url")
        seite = self.window.media_page
        if seite.scan_task.is_running():
            raise ToolError("Auf der Medien-Seite läuft schon ein Scan — "
                            "media_page_items zeigt den Stand.")
        frist = _wartezeit(args)
        zustand = {"fertig": False}
        alles = {"kind": "all", "limit": 1000}

        def beenden(ergebnis):
            if zustand["fertig"]:
                return
            zustand["fertig"] = True
            try:
                seite.dimension_task.finished.disconnect(nach_messung)
            except (RuntimeError, TypeError):
                pass
            job.finish(result=ergebnis)

        # Fertig ist der Scan erst mit der Messung: erst dann sind Auflösungen
        # eingetragen und Webseiten ohne Datei aussortiert. Dieser Rückruf hängt
        # hinter dem der Medien-Seite und sieht deshalb schon deren Ergebnis.
        def nach_messung(*_):
            if not seite.scan_task.is_running():
                beenden(self._medienliste(alles))

        seite.dimension_task.finished.connect(nach_messung)
        seite.url_input.setText(url)
        self.window.switch_page("media")
        seite.start_scan()
        QTimer.singleShot(int(frist * 1000), lambda: beenden(dict(
            self._medienliste(alles),
            hint="Läuft noch — mit media_page_items nachsehen.")))

    # ------------------------------------------------------------------
    # Protokoll
    # ------------------------------------------------------------------

    LOG_LESEN_MAX = 2_000_000       # Bytes vom Dateiende

    def _t_read_log(self, args):
        anzahl = _zahl(args, "lines", 200, 1, 2000)
        enthaelt = (args.get("contains") or "").strip().lower()
        stufe = (args.get("level") or "").strip().upper()
        pfad = protokoll.pfad()
        try:
            with open(pfad, "rb") as f:
                f.seek(0, 2)
                groesse = f.tell()
                f.seek(max(0, groesse - self.LOG_LESEN_MAX))
                roh = f.read()
        except OSError as e:
            raise ToolError(f"Protokoll nicht lesbar: {e}")

        zeilen = roh.decode("utf-8", "replace").splitlines()
        if groesse > self.LOG_LESEN_MAX:
            zeilen = zeilen[1:]         # die erste ist angeschnitten
        if stufe:
            # Aufbau: `05:11:43  INFO     [app] …` — die Stufe ist das zweite Wort.
            zeilen = [z for z in zeilen if z.split(None, 2)[1:2] == [stufe]]
        if enthaelt:
            zeilen = [z for z in zeilen if enthaelt in z.lower()]
        return {"file": str(pfad), "count": min(anzahl, len(zeilen)),
                "lines": zeilen[-anzahl:]}


# ----------------------------------------------------------------------

def _pflicht(args, name):
    wert = (args or {}).get(name)
    if wert is None or (isinstance(wert, str) and not wert.strip()):
        raise ToolError(f"Pflichtangabe fehlt: {name}")
    return wert.strip() if isinstance(wert, str) else wert


def _zahl(args, name, standard, kleinste, groesste):
    try:
        wert = int((args or {}).get(name, standard))
    except (TypeError, ValueError):
        raise ToolError(f"{name} muss eine ganze Zahl sein")
    return max(kleinste, min(wert, groesste))


def _wartezeit(args):
    return _zahl(args, "wait_seconds", WARTEN_STANDARD, 0, WARTEN_MAX)


def _js_json(ziel, script, rueckruf):
    """Ein Skript ausführen, das ein Objekt liefert, und das Objekt zurückgeben.

    PySide6 reicht aus `runJavaScript` nur Text, Zahlen und Wahrheitswerte
    durch; Objekte und Listen kommen als leere Zeichenkette an — geprüft mit
    6.11, für Seite wie Rahmen. Früher meldeten Klick und Tippen deshalb nie,
    dass kein Element passte. Also geht das Ergebnis als JSON über die Grenze.
    `ziel` ist eine `QWebEnginePage` oder ein `QWebEngineFrame`.
    """
    def auspacken(roh):
        try:
            rueckruf(json.loads(roh) if isinstance(roh, str) and roh else None)
        except ValueError:
            rueckruf(None)

    ziel.runJavaScript(f"JSON.stringify({script.strip().rstrip(';')})", 0, auspacken)


def _pruefe_js(wert):
    """Die Klick-/Tipp-Skripte melden Misserfolg selbst zurück."""
    if isinstance(wert, dict) and wert.get("ok") is False:
        raise ToolError(wert.get("reason", "Aktion fehlgeschlagen"))
    return wert


def _treffer(item):
    """Ein Treffer so, wie ihn ein Client braucht.

    `needs_resolve` trennt Videoseiten von Dateien: hinter einer Seite steht
    HTML, erst `resolve_video` oder yt-dlp beim Download findet die Datei.
    `via_ytdlp` gilt zusätzlich für HLS/DASH-Manifeste.
    """
    aus = {
        "url": item["url"],
        "type": item.get("type"),
        "ext": item.get("ext") or "",
        "source": item.get("source") or "",
        "page": item.get("page") or "",
        "needs_resolve": item.get("source") == "Seite",
        "via_ytdlp": bool(item.get("stream")),
    }
    for feld in ("width", "height", "duration", "bytes"):
        if item.get(feld):
            aus[feld] = item[feld]
    return aus


def _eintrag(roh):
    """Einen Eintrag aus download_urls in die Form des Scrapers bringen."""
    if isinstance(roh, str):
        roh = {"url": roh}
    if not isinstance(roh, dict):
        raise ToolError("Jeder Eintrag in items braucht mindestens eine url")
    url = str(roh.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ToolError(f"Keine gültige Adresse: {url[:80]}")

    gewuenscht = str(roh.get("type") or "").lower()
    ext, art, _quelle = medientypen.bestimme(url, standard_art=gewuenscht or "video")
    manifest = art == "manifest"
    # Ohne Endung ist eine Adresse meist eine Videoseite — ausser der Client
    # sagt ausdrücklich, dass es ein Bild ist: Bilddienste liefern oft ohne
    # Endung aus, und die gehören nicht zu yt-dlp.
    stream = (bool(roh.get("needs_resolve") or roh.get("via_ytdlp")) or manifest
              or (not ext and gewuenscht not in ("image", "gif")))
    if art not in ("image", "gif", "video"):
        art = gewuenscht if gewuenscht in ("image", "gif", "video") else "video"
    return {"url": url, "type": art, "ext": ext, "filename": "",
            "stream": stream, "page": str(roh.get("page") or "")}


def _mausklick(ziel, x, y):
    """Ein Mausklick, wie ihn ein Mensch auslöst — mit `isTrusted` in der Seite.

    Erst die Bewegung: manche Knöpfe hängen ihren Klick erst an, wenn der
    Zeiger über ihnen war.
    """
    punkt = QPointF(x, y)
    weltweit = QPointF(ziel.mapToGlobal(punkt.toPoint()))
    for art, knopf, knoepfe in (
            (QEvent.MouseMove, Qt.NoButton, Qt.NoButton),
            (QEvent.MouseButtonPress, Qt.LeftButton, Qt.LeftButton),
            (QEvent.MouseButtonRelease, Qt.LeftButton, Qt.NoButton)):
        QCoreApplication.sendEvent(
            ziel, QMouseEvent(art, punkt, weltweit, knopf, knoepfe, Qt.NoModifier))
