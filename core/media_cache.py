"""Zwischenspeicher für Medien-Scans — „Smart Cache".

Zwei Dinge werden gemerkt, und sie sind unterschiedlich viel wert:

  * **Was auf einer Seite gefunden wurde.** Damit steht die Liste beim zweiten
    Aufruf sofort da, statt dass man dem Scan zusieht. Das ist eine Momentauf-
    nahme und kann veralten — der Scan läuft trotzdem weiter und ersetzt sie.
  * **Die Auflösung je Mediendatei.** Die ändert sich unter derselben Adresse
    praktisch nie, kostet aber je Datei einen eigenen Abruf. Bei ein paar
    tausend Treffern ist das der eigentliche Gewinn.

Alles liegt in einer JSON-Datei im Datenordner. Ein kaputter oder alter Stand
wird stillschweigend verworfen: ein Zwischenspeicher darf nie der Grund sein,
warum die App nicht startet.
"""

import json
import threading
import time

from .paths import data_dir

DATEI = "media_cache.json"
VERSION = 1

SEITEN_MAX = 150            # so viele Seiten werden behalten
ITEMS_MAX = 40000           # so viele gemerkte Treffer über alle Seiten hinweg
MASSE_MAX = 60000           # so viele Auflösungen (URL -> Breite/Höhe)
ALTER_MAX = 30 * 24 * 3600  # 30 Tage; danach gilt ein Eintrag als überholt

# Nur diese Felder wandern in den Speicher. Alles andere (Häkchen, laufende
# Nummer) gehört zum aktuellen Lauf und hätte dort nichts verloren.
FELDER = ("url", "type", "filename", "ext", "source", "page")


def cache_file():
    return data_dir() / DATEI


class MediaCache:
    """Gemerkte Scans. Lesen ist optional, Schreiben immer erlaubt."""

    def __init__(self, sofort_laden=True):
        """`sofort_laden=False` überlässt dem Aufrufer, wann gelesen wird.

        Das Einlesen kostet bei einem gefüllten Speicher gut hundert
        Millisekunden. Im Aufbau des Hauptfensters wären das hundert
        Millisekunden, in denen noch gar kein Fenster zu sehen ist — deshalb
        darf der Aufrufer es hinter den ersten Bildaufbau schieben.
        """
        self.seiten = {}        # seiten-url -> {"zeit": float, "items": [...]}
        self.masse = {}         # medien-url -> [breite, höhe, animiert]
        self._schmutzig = False
        self._schreib_sperre = threading.Lock()     # es schreibt immer nur einer
        self._schreiber = None                      # laufender Hintergrund-Thread
        if sofort_laden:
            self.laden()

    # -- Datei ----------------------------------------------------------

    def laden(self):
        pfad = cache_file()
        try:
            roh = json.loads(pfad.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(roh, dict) or roh.get("version") != VERSION:
            return

        jetzt = time.time()
        seiten = roh.get("seiten")
        if isinstance(seiten, dict):
            for url, eintrag in seiten.items():
                if not isinstance(eintrag, dict) or not isinstance(eintrag.get("items"), list):
                    continue
                if jetzt - float(eintrag.get("zeit") or 0) > ALTER_MAX:
                    continue
                self.seiten[url] = {"zeit": float(eintrag.get("zeit") or 0),
                                    "items": eintrag["items"]}
        masse = roh.get("masse")
        if isinstance(masse, dict):
            # Früher standen dort drei Werte (Breite, Höhe, animiert), heute
            # fünf. Alte Einträge bleiben gültig und werden aufgefüllt —
            # dafür lohnt kein Wegwerfen eines gefüllten Speichers.
            self.masse = {u: (v if len(v) == 5 else v + [0.0, 0])
                          for u, v in masse.items()
                          if isinstance(v, list) and len(v) in (3, 5)}

    def speichern(self, im_hintergrund=True):
        """Wegschreiben — standardmässig, ohne die Oberfläche anzuhalten.

        Gerufen wird das nach jedem Auflösungs-Lauf. Das Umwandeln nach JSON
        und der Schreibvorgang dauern zusammen bei gefülltem Speicher gut
        hundert Millisekunden; im GUI-Thread wäre das ein sichtbarer Hänger
        nach jedem Scan. Beides läuft deshalb in einem eigenen Thread.

        Mitgegeben wird eine flache Kopie: gedumpt wird ausserhalb des
        GUI-Threads, und dort darf sich nichts mehr unter den Händen ändern.
        Flach genügt, weil die Werte nie an Ort und Stelle geändert, sondern
        stets ersetzt werden — die Kopie hält also den alten Stand fest.

        `im_hintergrund=False` wartet, bis alles auf der Platte steht. Nötig
        beim Beenden: ein Hintergrund-Thread würde sonst mitten im Schreiben
        abgerissen.
        """
        if not im_hintergrund:
            self.abwarten()
        if not self._schmutzig:
            return
        self._aufraeumen()
        daten = {"version": VERSION,
                 "seiten": dict(self.seiten),
                 "masse": dict(self.masse)}
        self._schmutzig = False

        if not im_hintergrund:
            self._schreiben(daten)
            return
        self._schreiber = threading.Thread(target=self._schreiben, args=(daten,),
                                           name="media-cache-save", daemon=True)
        self._schreiber.start()

    def _schreiben(self, daten):
        with self._schreib_sperre:
            try:
                pfad = cache_file()
                pfad.parent.mkdir(parents=True, exist_ok=True)
                # Über eine Nebendatei: ein Absturz mitten im Schreiben darf
                # keinen halben Speicher hinterlassen.
                teil = pfad.with_suffix(pfad.suffix + ".part")
                teil.write_text(json.dumps(daten, ensure_ascii=False), encoding="utf-8")
                teil.replace(pfad)
            except OSError:
                # Ein nicht schreibbarer Cache ist kein Beinbruch — aber der
                # Stand ist weiterhin ungesichert.
                self._schmutzig = True

    def abwarten(self, frist=10.0):
        """Auf einen laufenden Schreibvorgang warten."""
        schreiber = self._schreiber
        if schreiber is not None and schreiber.is_alive():
            schreiber.join(frist)

    def _aufraeumen(self):
        if len(self.seiten) > SEITEN_MAX:
            nach_alter = sorted(self.seiten.items(), key=lambda kv: kv[1]["zeit"], reverse=True)
            self.seiten = dict(nach_alter[:SEITEN_MAX])

        # Der Deckel auf die Seitenzahl allein sagt nichts über die Dateigrösse:
        # eine einzige Bildergalerie bringt es auf zehntausend Treffer. Ohne
        # diese zweite Grenze wächst die Datei in die hunderte Megabyte, und
        # dann kostet jedes Lesen und Schreiben Sekunden.
        # Abgeschnitten wird seitenweise: eine halbe Seite wäre schlimmer als
        # keine — sie meldete beim nächsten Aufruf zu wenige Treffer als
        # vollständigen Stand.
        if sum(len(e["items"]) for e in self.seiten.values()) > ITEMS_MAX:
            behalten = {}
            summe = 0
            for url, eintrag in sorted(self.seiten.items(),
                                       key=lambda kv: kv[1]["zeit"], reverse=True):
                anzahl = len(eintrag["items"])
                if behalten and summe + anzahl > ITEMS_MAX:
                    continue
                behalten[url] = eintrag
                summe += anzahl
            self.seiten = behalten

        if len(self.masse) > MASSE_MAX:
            # Ohne Zeitstempel je Eintrag bleibt nur: den Überhang abschneiden.
            self.masse = dict(list(self.masse.items())[-MASSE_MAX:])

    # -- Seiten ---------------------------------------------------------

    @staticmethod
    def _schluessel(url):
        return (url or "").strip().rstrip("/").lower()

    def seite_lesen(self, url, erlaubt=None):
        """Gemerkte Treffer einer Seite — frische Kopien, samt bekannter Masse.

        `erlaubt` ist eine Prüffunktion `url -> bool`. Sie muss hier greifen,
        weil ein Eintrag gemerkt wurde, bevor der Nutzer ihn gesperrt hat:
        gefiltert wird sonst nur beim Scan, und der gemerkte Stand käme
        ungefiltert an der Sperre vorbei.
        """
        eintrag = self.seiten.get(self._schluessel(url))
        if not eintrag:
            return [], 0.0

        items = []
        for roh in eintrag["items"]:
            if not isinstance(roh, dict) or not roh.get("url"):
                continue
            if erlaubt is not None and not erlaubt(roh["url"]):
                continue
            item = {feld: roh.get(feld, "") for feld in FELDER}
            item["id"] = len(items)
            item["type"] = item.get("type") or "image"
            # Nicht gemerkt, sondern aus der Herkunft abgeleitet — wie im Scan.
            # Ohne das spielte die Vorschau eine Seite oder ein Manifest direkt
            # ab, statt yt-dlp zu fragen.
            item["stream"] = item["source"] in ("Stream", "Seite")
            self.masse_anwenden(item)
            items.append(item)
        return items, eintrag["zeit"]

    def seite_schreiben(self, url, items):
        if not url:
            return
        self.seiten[self._schluessel(url)] = {
            "zeit": time.time(),
            "items": [{feld: item.get(feld, "") for feld in FELDER} for item in items],
        }
        self._schmutzig = True

    # -- Auflösungen ----------------------------------------------------

    def masse_anwenden(self, item):
        """Bekanntes zu einem Treffer eintragen. True, wenn etwas dastand."""
        werte = self.masse.get(item.get("url"))
        if not werte:
            return False
        breite, hoehe, animiert, dauer, bytes_ = werte
        if breite and hoehe:
            item["width"], item["height"] = breite, hoehe
        item["animated"] = bool(animiert)
        if dauer:
            item["duration"] = float(dauer)
        if bytes_:
            item["bytes"] = int(bytes_)
        # Ein animiertes Bild ist der Sache nach ein GIF — wie beim frischen Lauf.
        if item.get("animated") and item.get("type") == "image":
            item["type"] = "gif"
        return True

    def masse_schreiben(self, treffer):
        """`treffer`: Folge von (url, breite, höhe, animiert, dauer, bytes)."""
        for url, breite, hoehe, animiert, dauer, bytes_ in treffer:
            # Was diesmal unbekannt blieb, darf einen früheren Wert nicht
            # überschreiben: die Laufzeit kann aus dem Dateiende kommen, die
            # Auflösung aus dem Kopf.
            alt = self.masse.get(url) or [0, 0, False, 0.0, 0]
            self.masse[url] = [
                int(breite) or alt[0],
                int(hoehe) or alt[1],
                bool(animiert) or bool(alt[2]),
                round(float(dauer), 2) or alt[3],
                int(bytes_) or alt[4],
            ]
        if treffer:
            self._schmutzig = True

    # -- Verwaltung -----------------------------------------------------

    def gesperrte_finden(self, erlaubt):
        """Welche Adressen fallen unter die Sperre? Nur nachsehen, nichts ändern.

        Das ist der teure Teil des Ausmistens: `erlaubt` zerlegt jede Adresse
        und hält sie gegen sämtliche Muster, und hier stehen zehntausende. Im
        GUI-Thread waren das gemessene zwei Sekunden totes Fenster, sobald man
        im Kontextmenü etwas gesperrt hat. Getrennt herausgezogen darf dieser
        Teil nebenher laufen; `bereinigen` bekommt danach nur noch eine Menge
        vorgelegt und ist mit einem Blick je Eintrag fertig.

        Gearbeitet wird auf Momentaufnahmen der beiden Verzeichnisse: ein
        laufender Scan schreibt weiter hinein, und eine Schleife über ein
        Verzeichnis, das sich unter ihr ändert, bricht ab. `list()` darüber ist
        ein einziger Schritt und kann deshalb nichts halbes erwischen.

        Was währenddessen neu hereinkommt, bleibt diesmal unbesehen — beim
        nächsten Ausmisten ist es dran. Ein Zwischenspeicher darf hinterherhinken.
        """
        gesperrt = set()
        for url in list(self.masse):
            if not erlaubt(url):
                gesperrt.add(url)
        for _seite, eintrag in list(self.seiten.items()):
            for roh in list(eintrag.get("items") or ()):
                if not isinstance(roh, dict):
                    continue
                url = roh.get("url")
                if url and url not in gesperrt and not erlaubt(url):
                    gesperrt.add(url)
        return gesperrt

    def bereinigen(self, erlaubt):
        """Gesperrte Adressen aus dem Speicher werfen.

        Wer nachträglich etwas sperrt, erwartet, dass es weg ist — nicht, dass
        es im Zwischenspeicher weiterlebt und beim nächsten Aufruf wieder
        auftaucht. Beim Lesen wird zwar ohnehin gefiltert, aber dann bliebe
        der Müll auf der Platte liegen und zählte in den Kennzahlen mit.

        Gibt zurück, wie viele Treffer und Auflösungen entfernt wurden.
        """
        entfernte_items = 0
        leere_seiten = []

        for url, eintrag in self.seiten.items():
            behalten = [roh for roh in eintrag["items"]
                        if isinstance(roh, dict) and roh.get("url")
                        and erlaubt(roh["url"])]
            weggefallen = len(eintrag["items"]) - len(behalten)
            if not weggefallen:
                continue
            entfernte_items += weggefallen
            eintrag["items"] = behalten
            if not behalten:
                leere_seiten.append(url)

        # Eine Seite ohne verbliebene Treffer ist wertlos: sie würde beim
        # nächsten Aufruf nur „0 Treffer aus dem Zwischenspeicher" melden.
        for url in leere_seiten:
            del self.seiten[url]

        vorher = len(self.masse)
        self.masse = {u: v for u, v in self.masse.items() if erlaubt(u)}
        entfernte_masse = vorher - len(self.masse)

        if entfernte_items or entfernte_masse:
            self._schmutzig = True
        return {"items": entfernte_items, "seiten": len(leere_seiten),
                "masse": entfernte_masse}

    def seite_vergessen(self, url):
        """Nur eine Seite verwerfen — die Auflösungen bleiben.

        Die gemerkten Masse hängen an der Mediendatei, nicht an der Seite:
        dieselbe Datei taucht oft auf mehreren Seiten auf, und ihre Auflösung
        ändert sich unter derselben Adresse ohnehin nicht. Sie mitzulöschen
        würde also nur Abrufe kosten, ohne etwas zu bereinigen.

        Gibt zurück, wie viele Treffer verworfen wurden.
        """
        eintrag = self.seiten.pop(self._schluessel(url), None)
        if eintrag is None:
            return 0
        self._schmutzig = True
        return len(eintrag.get("items") or ())

    def kennt_seite(self, url):
        return self._schluessel(url) in self.seiten

    def leeren(self):
        # Erst einen laufenden Schreibvorgang abwarten: der hält den alten
        # Stand in der Hand und legte ihn sonst gleich wieder ab.
        self.abwarten()
        self.seiten.clear()
        self.masse.clear()
        self._schmutzig = True
        try:
            cache_file().unlink(missing_ok=True)
            self._schmutzig = False
        except OSError:
            pass

    def seiten_uebersicht(self):
        """Je gemerkte Seite: Adresse, Trefferzahl, Belegung, Alter.

        Die Belegung wird ausgerechnet, nicht geschätzt: es gibt keinen
        gespeicherten Wert dafür, und eine erfundene Zahl wäre hier nutzlos —
        man will ja gerade wissen, welche Seite die Datei aufbläht. Gemessen
        wird, was der Eintrag in der JSON-Datei tatsächlich einnimmt.

        Kostet einen Serialisierungslauf über den halben Speicher. Der Aufrufer
        soll das im Hintergrund tun; im Zeichen-Thread wären das bei einer
        gefüllten Datei zehntel Sekunden Stillstand.
        """
        jetzt = time.time()
        zeilen = []
        for url, eintrag in list(self.seiten.items()):
            items = eintrag.get("items") or []
            try:
                groesse = len(json.dumps(eintrag, ensure_ascii=False).encode("utf-8"))
            except (TypeError, ValueError):
                groesse = 0
            zeilen.append({
                "url": url,
                "items": len(items),
                "bytes": groesse,
                "alter": max(0.0, jetzt - float(eintrag.get("zeit") or 0)),
            })
        zeilen.sort(key=lambda z: z["bytes"], reverse=True)
        return zeilen

    def masse_kennzahl(self):
        """Wie viel die Auflösungen allein belegen.

        Getrennt ausgewiesen, weil sie sich anders verhalten als die Seiten:
        sie hängen an der Mediendatei, veralten praktisch nie und sind der
        eigentliche Gewinn des Speichers. Wer aufräumt, soll sehen, dass das
        Wegwerfen der Seiten die Datei kaum kleiner macht — und dass der
        grosse Posten der ist, den man am wenigsten missen will.
        """
        try:
            return len(json.dumps(self.masse, ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError):
            return 0

    def kennzahlen(self):
        groesse = 0
        try:
            groesse = cache_file().stat().st_size
        except OSError:
            pass
        return {"seiten": len(self.seiten), "masse": len(self.masse), "bytes": groesse}
