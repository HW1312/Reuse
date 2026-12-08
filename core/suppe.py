"""Eine Stelle, an der entschieden wird, womit HTML zerlegt wird.

BeautifulSoup nimmt den Parser als Zeichenkette entgegen, und die stand bisher
an fünf Stellen einzeln im Code — jede mit `"html.parser"`. Das ist der in
Python geschriebene Rückfallparser, und genau darin lag ein Problem, das man
der Zeile nicht ansieht.

**Warum das die Oberfläche anhielt.** Das Auswerten einer Seite läuft in den
Scan-Fäden, nicht im Zeichen-Thread — trotzdem stand das Fenster währenddessen.
Der Grund ist der Interpreter selbst: `html.parser` besteht aus Python-Code und
hält deshalb den GIL über die gesamte Parse-Dauer. Der Zeichen-Thread braucht
den GIL aber für *jedes* Qt-Ereignis, das er verarbeitet. Bei zwei gleichzeitig
auswertenden Fäden bekommt er ihn nur noch in Splittern.

Gemessen an einer 716-KB-Seite, mit zwei auswertenden Fäden nebenher, am Verzug
eines 250-ms-Takts im Hauptfaden — also genau dem, was als Ruckeln ankommt:

    html.parser     Median 14,4 ms     schlechtester Fall 44,5 ms
    lxml            Median  0,4 ms     schlechtester Fall  1,9 ms

`lxml` parst in C und gibt den GIL dabei frei. Es ist obendrein schneller
(90 ms statt 124 ms für dieselbe Seite), aber das ist hier der Nebengewinn —
der eigentliche ist, dass der Zeichen-Thread wieder drankommt.

**Freiwillig.** Fehlt `lxml`, wird weiter mit `html.parser` gearbeitet. Das ist
langsamer und ruckeliger, aber es läuft; ein Scraper, der ohne ein
Zusatzpaket gar nicht mehr startet, wäre der schlechtere Tausch. Geprüft wird
einmal beim ersten Aufruf statt bei jeder Seite.

**Gleiches Ergebnis.** Ein anderer Parser repariert kaputtes HTML anders, und
das könnte andere Treffer bedeuten. Gegengeprüft auf vier Seiten (faphouse-
Video und -Startseite, Wikipedia, Hacker News): gefundene Medien und
Unterseiten sind bis auf die Adresse identisch.
"""

from bs4 import BeautifulSoup

# Reihenfolge ist die Rangfolge. `html.parser` steht am Ende und ist immer da.
PARSER = ("lxml", "html.parser")

_gewaehlt = None


def parser_name():
    """Welcher Parser wird benutzt? Ermittelt beim ersten Aufruf, dann gemerkt."""
    global _gewaehlt
    if _gewaehlt is None:
        for name in PARSER:
            try:
                BeautifulSoup("", name)
            except Exception:
                continue        # nicht installiert — der nächste ist dran
            _gewaehlt = name
            break
        else:
            _gewaehlt = "html.parser"
    return _gewaehlt


def kochen(html, **kw):
    """HTML zu einem Baum — mit dem schnellsten verfügbaren Parser."""
    return BeautifulSoup(html or "", parser_name(), **kw)
