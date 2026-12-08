"""Ein Keksspeicher für den ganzen Prozess.

Zutritt zu einer Seite wird an einer Stelle erworben und an einer anderen
gebraucht. Wer sich anmeldet oder eine Prüfung besteht, ist der Browser; wer
davon lebt, sind der Scanner, die Downloads und yt-dlp — drei Wege, die je
eigene Scraper-Instanzen haben und einander nicht kennen. Die Kekse durch jede
dieser Ketten zu fädeln hiesse, drei Signaturen zu ändern, damit am Ende
dieselbe Handvoll Werte ankommt.

Deshalb liegen sie hier, und alle greifen darauf zu.

Drei Dinge gehören untrennbar zusammen und werden deshalb gemeinsam abgelegt:

  * **Die Kekse.** Was den Zutritt ausmacht.
  * **Der Kennstring.** Ein Zutrittskeks wie `cf_clearance` gilt nur unter dem,
    unter dem er ausgestellt wurde.
  * **Die Leitung.** Er gilt ausserdem nur von der Adresse aus, unter der er
    erworben wurde — wer über einen Proxy hereinkam, muss dabei bleiben.

Wer eines davon weglässt, hält einen Keks in der Hand, der nicht wirkt, und
sieht dieselbe Prüfung wie jemand ganz ohne. Das ist der Grund, warum hier
nichts einzeln zu holen ist.

Nichts davon wird auf die Platte geschrieben: Zutrittskekse halten Stunden, und
ein gespeicherter wäre beim nächsten Start meist abgelaufen und immer ein
Fundstück für jeden, der die Datei findet.
"""

import threading
from urllib.parse import urlparse

_glas = {}                  # Wirt -> Fach
_sperre = threading.Lock()
_stand = 0                  # zählt jede Änderung; daran hängt der Dateicache


def _wirt_von(roh):
    """`https://www.beispiel.com/x` und `www.beispiel.com` führen zum selben."""
    roh = (roh or "").strip().lower()
    if not roh:
        return ""
    return urlparse(roh).netloc or roh


def merken(wirt, kekse, kennung="", route=""):
    """Kekse für einen Wirt ablegen. Ersetzt, was dort stand."""
    global _stand
    wirt = _wirt_von(wirt)
    if not wirt or not kekse:
        return
    with _sperre:
        _glas[wirt] = {
            "kekse": list(kekse),
            "kennung": kennung or "",
            "route": route or "",
        }
        _stand += 1


def _gilt_fuer(keks, wirt):
    """Deckt dieser Keks den gesuchten Wirt ab?

    Ein Keks trägt seine Geltung selbst: ein führender Punkt in `domain` heisst
    „auch für alles darunter". Danach zu gehen ist genauer, als Domainnamen
    miteinander zu vergleichen — erworben wurde er auf `www.beispiel.com`, und
    ob er auch für das Manifest auf `cdn.beispiel.com` gilt, steht in ihm drin
    und nicht in der Ähnlichkeit der beiden Namen.
    """
    domain = (keks.get("domain") or "").lower().strip()
    if not domain:
        return False
    if domain.startswith("."):
        domain = domain[1:]
        return wirt == domain or wirt.endswith("." + domain)
    return wirt == domain


def holen(wirt):
    """`(kekse, kennung, route)` für diesen Wirt — oder `([], "", "")`.

    Zusammengetragen wird aus allen Fächern, denn ein Keks kann in dem einer
    anderen Domain liegen und trotzdem hier gelten. Kennstring und Leitung
    kommen aus dem Fach, das die meisten davon beigesteuert hat: sie gehören zu
    dem Zutritt, um den es geht.
    """
    wirt = _wirt_von(wirt)
    if not wirt:
        return [], "", ""
    treffer, bestes, kennung, route = [], 0, "", ""
    with _sperre:
        for fach in _glas.values():
            passend = [k for k in fach["kekse"] if _gilt_fuer(k, wirt)]
            if not passend:
                continue
            treffer += passend
            if len(passend) > bestes:
                bestes, kennung, route = len(passend), fach["kennung"], fach["route"]
    return treffer, kennung, route


def kennstring():
    """Irgendein hinterlegter Kennstring — für Wirte ohne eigene Kekse.

    Auch ohne Keks ist der Kennstring des echten Browsers die bessere Wahl als
    ein selbstgebauter: er passt zu dem, was die Seite beim Rendern gesehen hat.
    """
    with _sperre:
        for fach in _glas.values():
            if fach["kennung"]:
                return fach["kennung"]
    return ""


def stand():
    """Zähler, der sich bei jeder Änderung erhöht."""
    with _sperre:
        return _stand


def wirte():
    with _sperre:
        return sorted(_glas)


def leeren():
    global _stand
    with _sperre:
        _glas.clear()
        _stand += 1
