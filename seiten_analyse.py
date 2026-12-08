"""Nachsehen, wie eine Videoseite ihr Material ausliefert.

Der Scanner findet auf manchen Seiten *eine* Adresse und hoert damit auf —
obwohl der Player daneben etwas ganz anderes spielt. Das faellt erst an der
fertigen Datei auf: falsche Aufloesung, Wasserzeichen, halbe Laenge. Woran es
liegt, steht nirgends; man muss der Seite beim Arbeiten zusehen.

Genau das tut dieses Werkzeug. Es macht die Seite in einem echten Browser auf,
startet den Player und schreibt mit, was ueber die Leitung geht. Danach stellt
es drei Sichten nebeneinander:

  * **Was der Scanner naehme.** Dieselben Muster, die `core.media_scraper` auf
    den Quelltext loslaesst — importiert, nicht nachgebaut, sonst weicht der
    Bericht mit der Zeit von der Wirklichkeit ab.
  * **Was der Player anfordert.** Der Netzwerkverkehr, sortiert nach
    Manifesten, fertigen Dateien und Bruchstuecken.
  * **Was yt-dlp sieht.** Kennt yt-dlp die Seite, listet es alle Qualitaets-
    stufen auf — die knappste Antwort auf die Frage, ob es eine bessere gibt.

Manifeste und JSON-Antworten werden im Wortlaut mitgeschrieben: in einer
Master-`.m3u8` stehen saemtliche Varianten samt Aufloesung, und darin liegt
meistens die Antwort.

    python seiten_analyse.py "https://…/video?id=123"
    python seiten_analyse.py URL --warten 40 --headless

Ohne `--headless` geht ein sichtbares Fenster auf. Das ist Absicht: Alters-
abfragen und Zustimmungsbanner lassen sich dann von Hand wegklicken, und
manche Seiten liefern einem headless-Browser von vornherein weniger.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime
from urllib.parse import urljoin, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import suppe
from core.media_scraper import (IMG_JSON_KEYS, VIDEO_JSON_KEYS,
                                VIDEO_JSON_VAGE, flache_daten_paare,
                                ist_flacher_datenblock, ist_videokarte,
                                json_adresse_saeubern, weiterleitungs_ziel)

# Endungen, an denen ein Bruchstueck eines Streams zu erkennen ist. Sie einzeln
# aufzufuehren waere sinnlos — von denen gehen hunderte ueber die Leitung.
# Gezaehlt wird ihr Verzeichnis.
BRUCHSTUECK = (".ts", ".m4s", ".aac", ".vtt")
MANIFEST = (".m3u8", ".mpd")
DATEI = (".mp4", ".webm", ".m4v", ".mov", ".mkv", ".flv")

# Antworten, deren Wortlaut mitgeschrieben wird. Alles andere waere Ballast:
# Bilder, Schriften und Werbeskripte sagen ueber die Auslieferung nichts.
WORTLAUT_MIMES = ("json", "mpegurl", "dash+xml", "javascript", "xml")

# Der Anstoss fuer den Player. Steht als eigene Zeichenkette hier, weil er an
# drei Stellen gebraucht wird: im Hauptrahmen, in jedem eingebetteten Rahmen
# und noch einmal waehrend des Mitlesens.
ANSPIELEN = """
    const gefunden = [];
    for (const v of document.querySelectorAll('video')) {
        try { v.muted = true; const p = v.play(); if (p) p.catch(function(){}); } catch (e) {}
        gefunden.push(v.currentSrc || v.src || '');
    }
    for (const s of document.querySelectorAll(
            '[class*=play i],[id*=play i],[aria-label*=play i],[class*=poster i]')) {
        try { s.click(); } catch (e) {}
    }
    return gefunden;
"""


def endung(adresse):
    pfad = urlparse(adresse).path.lower()
    punkt = pfad.rfind(".")
    return pfad[punkt:] if punkt > 0 and len(pfad) - punkt <= 6 else ""


class Mitschrift:
    """Was der Browser angefordert und bekommen hat.

    Der Puffer von Chrome wird beim Auslesen geleert, also wird laufend
    ausgelesen statt einmal am Schluss. Das hat einen zweiten Grund: den
    Wortlaut einer Antwort gibt Chrome nur heraus, solange sie im Speicher
    liegt. Wer bis zum Ende wartet, bekommt bei den fruehen Antworten — und das
    sind die interessanten — nichts mehr.
    """

    def __init__(self, treiber, log):
        self.treiber = treiber
        self.log = log
        self.antworten = {}          # Adresse -> Angaben
        self.koerper = {}            # Adresse -> Wortlaut
        self._gesehen = set()

    def abholen(self):
        try:
            eintraege = self.treiber.get_log("performance")
        except Exception as e:
            self.log(f"  Netzwerkprotokoll nicht lesbar: {e}")
            return

        for eintrag in eintraege:
            try:
                nachricht = json.loads(eintrag.get("message", "{}"))["message"]
            except (ValueError, KeyError, TypeError):
                continue
            if nachricht.get("method") != "Network.responseReceived":
                continue
            p = nachricht.get("params") or {}
            antwort = p.get("response") or {}
            adresse = antwort.get("url") or ""
            if not adresse.startswith("http") or adresse in self._gesehen:
                continue
            self._gesehen.add(adresse)

            mime = (antwort.get("mimeType") or "").lower()
            kopf = antwort.get("headers") or {}
            self.antworten[adresse] = {
                "url": adresse,
                "mime": mime,
                "status": antwort.get("status"),
                "typ": p.get("type"),
                "laenge": kopf.get("content-length") or kopf.get("Content-Length"),
            }

            if any(m in mime for m in WORTLAUT_MIMES) and len(self.koerper) < 120:
                self._koerper_holen(adresse, p.get("requestId"))

    def _koerper_holen(self, adresse, kennung):
        if not kennung:
            return
        try:
            antwort = self.treiber.execute_cdp_cmd(
                "Network.getResponseBody", {"requestId": kennung})
        except Exception:
            # Antwort schon verworfen oder nie gepuffert — kein Fehler, nur
            # eine Luecke im Bericht.
            return
        if antwort.get("base64Encoded"):
            return
        text = antwort.get("body") or ""
        if text.strip():
            self.koerper[adresse] = text[:400000]


def player_starten(treiber, log):
    """Den Player zum Spielen bringen — sonst geht keine Adresse ueber die Leitung.

    Ein Player meldet sich nicht von selbst. Erst der Start baut die Adresse
    zusammen, und genau die wird gesucht. Drei Wege, weil keiner ueberall
    funktioniert: das Video direkt anspielen, die ueblichen Schaltflaechen
    anklicken, und dasselbe noch einmal in jedem eingebetteten Rahmen — auf
    vielen Seiten liegt der Player in einem `<iframe>`.
    """
    try:
        treffer = treiber.execute_script(ANSPIELEN) or []
        if any(treffer):
            log(f"  <video> spielt: {[t for t in treffer if t]}")
    except Exception as e:
        log(f"  Anspielen im Hauptrahmen fehlgeschlagen: {e}")

    rahmen = []
    try:
        for f in treiber.find_elements("tag name", "iframe"):
            rahmen.append(f.get_attribute("src") or "")
            try:
                treiber.switch_to.frame(f)
                treiber.execute_script(ANSPIELEN)
            except Exception:
                pass
            finally:
                treiber.switch_to.default_content()
    except Exception:
        pass
    return rahmen


VIDEO_STAND = """
    const aus = [];
    for (const v of document.querySelectorAll('video')) {
        aus.push({
            currentSrc: v.currentSrc || '',
            src: v.src || '',
            poster: v.poster || '',
            breite: v.videoWidth, hoehe: v.videoHeight,
            dauer: v.duration,
            fehler: v.error ? v.error.code + ' ' + (v.error.message || '') : '',
            quellen: Array.prototype.map.call(
                v.querySelectorAll('source'),
                function (s) {
                    return {src: s.src, typ: s.type,
                            label: s.getAttribute('label') || ''};
                }),
        });
    }
    return aus;
"""


def video_stand(treiber):
    """Was die `<video>`-Elemente nach dem Anspielen von sich sagen.

    Auch die in eingebetteten Rahmen — dort steht der Player meistens. Jeder
    Eintrag nennt unter `rahmen` die Adresse seines Rahmens, leer im Hauptrahmen.
    """
    aus = []
    try:
        aus += [dict(v, rahmen="") for v in treiber.execute_script(VIDEO_STAND) or []]
        rahmen = treiber.find_elements("tag name", "iframe")
    except Exception:
        return aus
    for f in rahmen:
        try:
            quelle = f.get_attribute("src") or ""
            treiber.switch_to.frame(f)
            aus += [dict(v, rahmen=quelle)
                    for v in treiber.execute_script(VIDEO_STAND) or []]
        except Exception:
            pass
        finally:
            treiber.switch_to.default_content()
    return aus


def scanner_sicht(quelltext, url):
    """Was `core.media_scraper` aus diesem Quelltext holen wuerde.

    Die Muster kommen aus dem Scanner selbst. Aendert er sich, aendert sich der
    Bericht mit — ein nachgebautes Muster waere nach der ersten Anpassung eine
    Luege.
    """
    # Flachgeklopfte Datenblöcke (Nuxt) liest der Scanner aufgelöst — der
    # Bericht muss sie genauso lesen, sonst meldet er „nichts", wo der Scanner
    # längst fündig wird. Die aufgelösten Paare stehen am Ende.
    suchtext = quelltext
    suppe_ = suppe.kochen(quelltext)
    for skript in suppe_.find_all("script"):
        if ist_flacher_datenblock(skript):
            suchtext += "\n" + flache_daten_paare(skript.get_text())

    aus = []
    for regex, art, herkunft in ((VIDEO_JSON_KEYS, "video", "benannt"),
                                 (VIDEO_JSON_VAGE, "video", "vage"),
                                 (IMG_JSON_KEYS, "image", "benannt")):
        for m in regex.finditer(suchtext):
            adresse = json_adresse_saeubern(m.group(1))
            if adresse.startswith(("http", "//", "/")):
                aus.append({"url": adresse, "art": art, "schluessel": herkunft})
    # Kacheln eines Verzeichnisses: Vorschaubild + Laufzeit, Ziel auf einer
    # fremden Domain, gern hinter einer Weiterleitung versteckt.
    eigene = urlparse(url).netloc
    for link in suppe_.find_all("a", href=True):
        if ist_videokarte(link):
            ziel = urljoin(url, link["href"].strip())
            ziel = weiterleitungs_ziel(ziel) or ziel
            if urlparse(ziel).netloc != eigene:
                aus.append({"url": ziel, "art": "video", "schluessel": "Kachel"})
    # Reihenfolge behalten, Doppelte weg: welcher Treffer zuerst kam, sagt
    # etwas darueber, welchen der Scanner nimmt.
    gesehen, eindeutig = set(), []
    for e in aus:
        if e["url"] not in gesehen:
            gesehen.add(e["url"])
            eindeutig.append(e)
    return eindeutig


def yt_dlp_sicht(url, log):
    """yt-dlp nach den Qualitaetsstufen fragen. Kennt es die Seite, ist man fertig."""
    ordner = os.path.join(os.path.dirname(os.path.abspath(__file__)), "helfer")
    # Erst die Ordnerfassung, dann die alte Einzeldatei (siehe core/helfer.py).
    pfad = next((p for p in (os.path.join(ordner, "yt-dlp", "yt-dlp.exe"),
                             os.path.join(ordner, "yt-dlp.exe"))
                 if os.path.exists(p)), "yt-dlp")
    try:
        lauf = subprocess.run([pfad, "-F", "--no-warnings", url],
                              capture_output=True, text=True, timeout=120,
                              encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return "yt-dlp nicht gefunden."
    except subprocess.TimeoutExpired:
        return "yt-dlp hat nach 120 s nicht geantwortet."
    log(f"  yt-dlp beendet mit {lauf.returncode}")
    return (lauf.stdout or "") + (("\n[stderr]\n" + lauf.stderr) if lauf.stderr else "")


def bericht_schreiben(ziel, url, daten):
    """Alles Gefundene als lesbaren Bericht ablegen."""
    z = ["# Seitenanalyse\n",
         f"- Adresse: {url}",
         f"- Zeitpunkt: {datetime.now():%Y-%m-%d %H:%M:%S}",
         f"- Antworten insgesamt: {len(daten['antworten'])}\n",
         "## Was der Player abspielt (`<video>` nach dem Start)\n"]

    if daten["video"]:
        for v in daten["video"]:
            z.append(f"- currentSrc: `{v['currentSrc'] or '—'}`")
            if v.get("rahmen"):
                z.append(f"  - im Rahmen `{v['rahmen']}`")
            z.append(f"  - src: `{v['src'] or '—'}`, "
                     f"Bild: {v['breite']}×{v['hoehe']}, Dauer: {v['dauer']}")
            if v.get("fehler"):
                z.append(f"  - Fehler: `{v['fehler']}`")
            for q in v["quellen"]:
                z.append(f"  - <source> `{q['src']}` ({q['typ']} {q['label']})")
    else:
        z.append("_Kein `<video>`-Element gefunden, auch in keinem Rahmen — der "
                 "Player baut sich vermutlich erst beim Klick auf._")
    z.append("")

    for titel, schluessel in (("Manifeste (HLS/DASH)", "manifeste"),
                              ("Fertige Videodateien", "dateien")):
        z.append(f"## {titel}\n")
        if not daten[schluessel]:
            z.append("_nichts_\n")
            continue
        for a in daten[schluessel]:
            ang = daten["antworten"].get(a, {})
            z.append(f"- `{a}`")
            z.append(f"  - {ang.get('mime', '?')}, Status {ang.get('status')}, "
                     f"Laenge {ang.get('laenge') or '?'}")
        z.append("")

    z.append("## Bruchstuecke (Streamteile, nach Verzeichnis)\n")
    if daten["bruchstuecke"]:
        for verz, anzahl in sorted(daten["bruchstuecke"].items(),
                                   key=lambda x: -x[1]):
            z.append(f"- {anzahl}× `{verz}`")
    else:
        z.append("_keine_")
    z.append("")

    z.append("## Was der Scanner aus dem Quelltext naehme\n")
    z.append("Reihenfolge wie im Quelltext — der erste benannte Treffer ist "
             "typischerweise der, der in der Liste landet.\n")
    for e in daten["scanner"][:60]:
        z.append(f"- [{e['art']}/{e['schluessel']}] `{e['url']}`")
    if not daten["scanner"]:
        z.append("_nichts_")
    z.append("")

    z.append("## Eingebettete Rahmen\n")
    for r in daten["rahmen"]:
        z.append(f"- `{r}`")
    if not daten["rahmen"]:
        z.append("_keine_")
    z.append("")

    z.append("## Auffaellige Antworten (JSON / API)\n")
    for a in daten["auffaellig"]:
        ang = daten["antworten"].get(a, {})
        z.append(f"- `{a}` — {ang.get('mime')} ({ang.get('typ')})")
    if not daten["auffaellig"]:
        z.append("_keine_")
    z.append("")

    z.append("## yt-dlp\n")
    z.append("```\n" + daten["ytdlp"].strip() + "\n```\n")

    with open(os.path.join(ziel, "bericht.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(z))


def main():
    p = argparse.ArgumentParser(
        description="Mitlesen, wie eine Videoseite ihr Material ausliefert.")
    p.add_argument("url")
    p.add_argument("--warten", type=float, default=30.0,
                   help="Sekunden mitlesen, nachdem die Seite steht (Vorgabe 30)")
    p.add_argument("--headless", action="store_true",
                   help="ohne sichtbares Fenster — Altersabfragen bleiben dann stehen")
    p.add_argument("--ziel", default="analyse",
                   help="Ordner fuer die Berichte (Vorgabe: ./analyse)")
    args = p.parse_args()

    def log(text):
        print(text, flush=True)

    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    o = Options()
    if args.headless:
        o.add_argument("--headless=new")
    o.add_argument("--window-size=1600,1000")
    o.add_argument("--mute-audio")
    o.add_argument("--autoplay-policy=no-user-gesture-required")
    o.add_argument("--disable-blink-features=AutomationControlled")
    o.add_argument("--no-first-run")
    o.add_argument("--no-default-browser-check")
    # Derselbe Mitschnitt, den auch der Scanner benutzt.
    o.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    # Ohne diese beiden fehlte im Mitschnitt der Verkehr aus Rahmen fremder
    # Domains — also der eingebettete Player. Naeheres beim Render-Browser in
    # `core.media_scraper`.
    o.add_argument("--disable-site-isolation-trials")
    o.add_argument("--disable-features=IsolateOrigins,site-per-process")

    wirt = urlparse(args.url).netloc.replace(":", "_") or "seite"
    ziel = os.path.join(args.ziel, f"{wirt}-{datetime.now():%Y%m%d-%H%M%S}")
    os.makedirs(ziel, exist_ok=True)

    log(f"Browser startet{' (headless)' if args.headless else ''} …")
    treiber = webdriver.Chrome(options=o)
    rahmen, quelltext, stand = [], "", []
    try:
        treiber.set_page_load_timeout(90)
        mit = Mitschrift(treiber, log)
        log(f"Seite wird geoeffnet: {args.url}")
        try:
            treiber.get(args.url)
        except Exception as e:
            log(f"  Seitenaufbau abgebrochen ({e}) — es wird trotzdem mitgelesen.")

        mit.abholen()
        time.sleep(2)
        log("Player wird gestartet …")
        rahmen = player_starten(treiber, log)

        log(f"{args.warten:.0f} s mitlesen." +
            ("" if args.headless else " Altersabfrage jetzt wegklicken, falls eine kommt."))
        ende = time.monotonic() + args.warten
        runde = 0
        while time.monotonic() < ende:
            time.sleep(2.0)
            mit.abholen()
            runde += 1
            # Der Player braucht mitunter einen zweiten Anstoss: erst nach dem
            # Wegklicken eines Banners nimmt er den Klick ueberhaupt an.
            if runde % 5 == 0:
                try:
                    treiber.execute_script(ANSPIELEN)
                except Exception:
                    pass
        mit.abholen()

        try:
            quelltext = treiber.page_source or ""
        except Exception:
            pass
        stand = video_stand(treiber)
    finally:
        try:
            treiber.quit()
        except Exception:
            pass

    manifeste, dateien, auffaellig = [], [], []
    bruchstuecke = defaultdict(int)
    for adresse, ang in mit.antworten.items():
        ext, mime = endung(adresse), ang["mime"]
        if ext in MANIFEST or "mpegurl" in mime or "dash+xml" in mime:
            manifeste.append(adresse)
        elif ext in DATEI or mime.startswith("video/"):
            dateien.append(adresse)
        elif ext in BRUCHSTUECK:
            bruchstuecke[adresse.rsplit("/", 1)[0]] += 1
        elif "json" in mime:
            auffaellig.append(adresse)

    daten = {
        "url": args.url,
        "antworten": mit.antworten,
        "manifeste": manifeste,
        "dateien": dateien,
        "bruchstuecke": dict(bruchstuecke),
        "auffaellig": auffaellig,
        "rahmen": [r for r in rahmen if r],
        "video": stand,
        "scanner": scanner_sicht(quelltext, args.url),
        "ytdlp": yt_dlp_sicht(args.url, log),
    }

    with open(os.path.join(ziel, "netzwerk.json"), "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in daten.items() if k != "ytdlp"},
                  f, indent=2, ensure_ascii=False)

    # Der Wortlaut der Manifeste und JSON-Antworten ist der eigentliche Fund:
    # in einer Master-Playlist stehen alle Varianten mit Aufloesung und Bitrate.
    koerper_ordner = os.path.join(ziel, "antworten")
    os.makedirs(koerper_ordner, exist_ok=True)
    for i, (adresse, text) in enumerate(mit.koerper.items()):
        name = re.sub(r"[^A-Za-z0-9._-]", "_", adresse.rsplit("/", 1)[-1])[:60]
        with open(os.path.join(koerper_ordner, f"{i:03d}_{name or 'antwort'}.txt"),
                  "w", encoding="utf-8") as f:
            f.write(f"# {adresse}\n\n{text}")

    if quelltext:
        with open(os.path.join(ziel, "quelltext.html"), "w", encoding="utf-8") as f:
            f.write(quelltext)

    bericht_schreiben(ziel, args.url, daten)

    log("")
    log(f"Fertig. {len(mit.antworten)} Antworten, {len(manifeste)} Manifest(e), "
        f"{len(dateien)} Videodatei(en), {len(mit.koerper)} Wortlaute.")
    log(f"Bericht: {os.path.abspath(os.path.join(ziel, 'bericht.md'))}")


if __name__ == "__main__":
    main()
