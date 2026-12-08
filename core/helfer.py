"""Externe Helfer: yt-dlp und ffmpeg — finden, holen, wieder loswerden.

Zwei Programme, die diese App nicht ersetzen kann und auch nicht sollte:

  * **yt-dlp** kennt die Eigenheiten hunderter Videoportale und setzt
    HLS/DASH-Streams aus ihren Bruchstücken wieder zusammen. Genau daran
    scheitert der eigene Scanner heute — er erkennt `.m3u8`-Verzeichnisse und
    überspringt sie mit einer Notiz, weil ihm das Zusammensetzen fehlt.
  * **ffmpeg** braucht yt-dlp, sobald Bild- und Tonspur getrennt geliefert
    werden, und es schneidet Teilstücke aus langen Dateien.

**Warum nicht einfach mitliefern?** Weil beides zusammen den Installer um rund
achtzig Megabyte aufbläht, und die meisten Scans brauchen keines davon: Bilder
und GIFs kommen ohne aus. Deshalb sind sie überall freiwillig — im Installer
als Häkchen, im laufenden Programm als Rückfrage, in den Einstellungen als
Knopf. Wer nie ein Video von einer Streamingseite holt, merkt nie, dass es sie
gibt.

**Wo sie landen.** Im Datenordner unter `helfer/`. Nicht im Programmordner: der
liegt bei einer Installation unter „Programme", und dorthin darf ein laufendes
Programm nicht schreiben. Gesucht wird zusätzlich im `PATH` — wer ffmpeg
ohnehin auf dem Rechner hat, soll es nicht ein zweites Mal herunterladen.

**Zur Lizenz.** Geholt werden die LGPL-Bauten von ffmpeg, nicht die GPL-Bauten.
Der Unterschied betrifft mitkompilierte Zusatzbibliotheken und ist für das
Weitergeben des eigenen Programms der entscheidende Punkt. Wer das Programm
weitergibt, sollte das trotzdem selbst prüfen — diese Zeile ist ein Hinweis,
keine Rechtsauskunft.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import requests

from .paths import data_dir

_KEIN_FENSTER = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Woher die Bauten kommen. Beide Adressen zeigen auf „latest" und bleiben
# damit gültig, ohne dass hier eine Versionsnummer gepflegt werden muss.
QUELLEN = {
    "yt-dlp": {
        "name": "yt-dlp",
        "zweck": "Lädt Videos von Streamingseiten und setzt HLS/DASH zusammen",
        # Die Ordnerfassung, nicht die Einzeldatei. Die Einzeldatei entpackt
        # sich bei *jedem* Aufruf erst nach %TEMP% — nachgemessen 1,9–2,5 s,
        # bevor yt-dlp überhaupt etwas tut. Die Ordnerfassung startet in 0,4 s.
        # Bei der Videovorschau wird es für jeden Klick gerufen, da ist das
        # der grösste Teil der Wartezeit.
        "datei": "yt-dlp/yt-dlp.exe",
        "url": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_win.zip",
        "art": "ordner",
        "version_schalter": "--version",
        "etwa_mb": 18,          # nachgemessen: 17,2 MB, entpackt 30 MB
        # So lag er früher da. Er wird weiter gefunden — er funktioniert ja —,
        # gilt aber als veraltet, bis ihn ein neues Holen ersetzt.
        "alt": "yt-dlp.exe",
    },
    "ffmpeg": {
        "name": "ffmpeg",
        "zweck": "Fügt Bild- und Tonspur zusammen und schneidet Teilstücke",
        "datei": "ffmpeg.exe",
        "url": ("https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
                "ffmpeg-master-latest-win64-lgpl.zip"),
        "art": "zip",
        "version_schalter": "-version",
        # Aus dem Archiv wird nur das Nötige geholt — der Rest sind Bibliotheken
        # und Dokumentation, die hier niemand braucht.
        "aus_zip": ("ffmpeg.exe", "ffprobe.exe"),
        # Nachgemessen, nicht geschätzt: der statische LGPL-Bau lädt 141 MB.
        # Behalten wird davon nur ein Bruchteil — die beiden Programme.
        "etwa_mb": 141,
    },
}


def helfer_ordner():
    ordner = data_dir() / "helfer"
    ordner.mkdir(parents=True, exist_ok=True)
    return ordner


def finden(schluessel):
    """Wo liegt dieser Helfer? `Path` oder None.

    Erst der eigene Ordner, dann der `PATH`. Die Reihenfolge ist Absicht: was
    diese App geholt hat, ist die Fassung, mit der sie getestet wurde. Ein
    älteres ffmpeg irgendwo im System soll sie nicht verdrängen — gefunden
    werden soll es aber, wenn sonst nichts da ist.
    """
    spec = QUELLEN.get(schluessel)
    if not spec:
        return None

    eigen = helfer_ordner() / spec["datei"]
    if eigen.is_file():
        return eigen
    alt = _alt_pfad(spec)
    if alt is not None and alt.is_file():
        return alt

    im_pfad = shutil.which(Path(spec["datei"]).stem)
    return Path(im_pfad) if im_pfad else None


def _alt_pfad(spec):
    """Wo eine frühere Fassung dieses Helfers lag — oder None."""
    return helfer_ordner() / spec["alt"] if spec.get("alt") else None


def version(schluessel):
    """Versionszeile des Helfers — oder leer, wenn er nicht antwortet.

    Die beiden verlangen verschiedene Schalter: ffmpeg kennt `-version` mit
    einem Strich, yt-dlp will `--version` mit zweien und gibt auf den einfachen
    Strich hin seine Fehlersuch-Ausgabe aus. Deshalb steht der Schalter in der
    Beschreibung des jeweiligen Helfers und nicht fest im Code.

    Übersprungen werden ausserdem Zeilen, die mit `[` beginnen: yt-dlp stellt
    seiner Antwort je nach Umgebung Meldungen wie `[debug] …` voran, und die
    ist keine Version.
    """
    pfad = finden(schluessel)
    spec = QUELLEN.get(schluessel) or {}
    if pfad is None:
        return ""
    try:
        fertig = subprocess.run([str(pfad), spec.get("version_schalter", "-version")],
                                capture_output=True, text=True, timeout=15,
                                creationflags=_KEIN_FENSTER)
    except Exception:
        return ""
    for zeile in (fertig.stdout or fertig.stderr or "").splitlines():
        zeile = zeile.strip()
        if zeile and not zeile.startswith("["):
            return zeile if len(zeile) <= 60 else zeile[:57] + "…"
    return ""


def bestand():
    """Zustand beider Helfer — für die Einstellungen und die Rückfrage."""
    stand = {}
    for schluessel, spec in QUELLEN.items():
        pfad = finden(schluessel)
        eigen = helfer_ordner() / spec["datei"]
        veraltet = pfad is not None and pfad == _alt_pfad(spec)
        stand[schluessel] = {
            "name": spec["name"],
            "zweck": spec["zweck"],
            "pfad": pfad,
            "da": pfad is not None,
            # Ob wir ihn selbst geholt haben, entscheidet darüber, ob wir ihn
            # auch entfernen dürfen. Ein systemweites ffmpeg gehört uns nicht.
            "eigen": pfad is not None and (pfad == eigen or veraltet),
            "veraltet": veraltet,
            "etwa_mb": spec["etwa_mb"],
        }
    return stand


def fehlende(schluessel_liste):
    """Welche davon fehlen? Reihenfolge bleibt erhalten."""
    return [s for s in schluessel_liste if finden(s) is None]


# ----------------------------------------------------------------------
# Beschaffen
# ----------------------------------------------------------------------

def holen(schluessel, fortschritt=None, abbruch=None):
    """Den Helfer herunterladen und ablegen. Gibt `(erfolg, meldung)`.

    `fortschritt(geladen, gesamt)` wird während des Ladens gerufen, `abbruch()`
    entscheidet vor jedem Brocken, ob abgebrochen werden soll. Beides optional.

    Geschrieben wird über eine Nebendatei: ein Abbruch mitten im Laden darf
    keine halbe `ffmpeg.exe` hinterlassen, die beim nächsten Start als
    vorhanden gilt und dann nicht startet.
    """
    spec = QUELLEN.get(schluessel)
    if not spec:
        return False, f"Unbekannter Helfer: {schluessel}"

    ziel = helfer_ordner() / spec["datei"]
    tmp = None
    try:
        with requests.get(spec["url"], stream=True, timeout=60) as antwort:
            antwort.raise_for_status()
            gesamt = int(antwort.headers.get("Content-Length") or 0)
            geladen = 0

            endung = ".zip" if spec["art"] in ("zip", "ordner") else ".part"
            with tempfile.NamedTemporaryFile(delete=False, suffix=endung,
                                             dir=str(helfer_ordner())) as f:
                tmp = Path(f.name)
                for brocken in antwort.iter_content(chunk_size=262144):
                    if abbruch is not None and abbruch():
                        return False, "Abgebrochen"
                    f.write(brocken)
                    geladen += len(brocken)
                    if fortschritt is not None:
                        fortschritt(geladen, gesamt)

        if spec["art"] == "zip":
            geholt = _aus_zip(tmp, spec["aus_zip"])
            if not geholt:
                return False, "Im Archiv war nicht das erwartete Programm"
        elif spec["art"] == "ordner":
            ok, meldung = _ordner_einsetzen(tmp, ziel)
            if not ok:
                return False, meldung
            # Die alte Einzeldatei ist damit überflüssig. Läuft sie gerade,
            # bleibt sie eben liegen — gefunden wird ab jetzt die neue.
            alt = _alt_pfad(spec)
            if alt is not None:
                try:
                    alt.unlink(missing_ok=True)
                except OSError:
                    pass
        else:
            tmp.replace(ziel)
            tmp = None

        if not (helfer_ordner() / spec["datei"]).is_file():
            return False, "Datei kam nicht an"
        return True, f"{spec['name']} ist bereit"

    except requests.RequestException as e:
        return False, f"Download fehlgeschlagen: {e}"
    except (OSError, zipfile.BadZipFile) as e:
        return False, f"Ablegen fehlgeschlagen: {e}"
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _aus_zip(archiv, namen):
    """Die genannten Programme aus dem Archiv holen — egal, wie tief sie liegen.

    Die ffmpeg-Bauten packen alles in einen Ordner, dessen Name die Fassung
    enthält und sich damit bei jedem Bau ändert. Deshalb wird nach dem
    Dateinamen gesucht statt nach einem festen Pfad.
    """
    ordner = helfer_ordner()
    geholt = []
    with zipfile.ZipFile(archiv) as zf:
        for eintrag in zf.namelist():
            kurz = eintrag.rsplit("/", 1)[-1]
            if kurz in namen:
                with zf.open(eintrag) as quelle, open(ordner / kurz, "wb") as ziel:
                    shutil.copyfileobj(quelle, ziel)
                geholt.append(kurz)
    return geholt


def _ordner_einsetzen(archiv, ziel):
    """Das ganze Archiv als Ordner ablegen, in dem `ziel` liegt. `(erfolg, meldung)`.

    Erst daneben entpacken, dann umbenennen: ein Abbruch mittendrin darf
    keinen halben Ordner hinterlassen, dessen Exe zwar da ist, der aber
    beim Start die Hälfte seiner Bibliotheken vermisst.
    """
    ordner = ziel.parent
    neu = Path(tempfile.mkdtemp(prefix=f".{ordner.name}-neu-", dir=str(ordner.parent)))
    alt = None
    try:
        with zipfile.ZipFile(archiv) as zf:
            zf.extractall(neu)
        # Liegt die Exe eine Ebene tiefer, ist das der eigentliche Ordner.
        exe = next(neu.rglob(ziel.name), None)
        if exe is None:
            return False, "Im Archiv war nicht das erwartete Programm"
        quelle = exe.parent

        if ordner.exists():
            beiseite = ordner.with_name(f".{ordner.name}-alt")
            shutil.rmtree(beiseite, ignore_errors=True)
            try:
                ordner.rename(beiseite)
            except OSError:
                return False, (f"{ziel.stem} läuft gerade und lässt sich nicht "
                               "ersetzen — gleich noch einmal versuchen")
            alt = beiseite
        try:
            quelle.rename(ordner)
        except OSError:
            # Den bisherigen zurückstellen: lieber die alte Fassung als keine.
            if alt is not None:
                alt.rename(ordner)
                alt = None
            raise
        return True, ""
    finally:
        shutil.rmtree(neu, ignore_errors=True)
        if alt is not None:
            shutil.rmtree(alt, ignore_errors=True)


def entfernen(schluessel):
    """Einen selbst geholten Helfer wieder wegnehmen. `(erfolg, meldung)`.

    Angefasst wird ausschliesslich der eigene Ordner. Ein ffmpeg, das schon
    vorher auf dem Rechner lag, hat diese App nicht installiert und entfernt
    sie auch nicht — das wäre ein Eingriff in ein fremdes System.
    """
    spec = QUELLEN.get(schluessel)
    if not spec:
        return False, f"Unbekannter Helfer: {schluessel}"

    ordner = helfer_ordner()
    weg = 0
    if spec["art"] == "ordner":
        eigener = (ordner / spec["datei"]).parent
        if eigener.is_dir():
            try:
                shutil.rmtree(eigener)
            except OSError as e:
                return False, f"{eigener.name} liess sich nicht entfernen: {e}"
            weg += 1
        dateien = [spec["alt"]] if spec.get("alt") else []
    else:
        dateien = [spec["datei"]] + list(spec.get("aus_zip") or ())
    for name in dict.fromkeys(dateien):
        pfad = ordner / name
        try:
            if pfad.is_file():
                pfad.unlink()
                weg += 1
        except OSError as e:
            return False, f"{name} liess sich nicht entfernen: {e}"

    if not weg:
        return False, f"{spec['name']} lag nicht im eigenen Ordner"
    return True, f"{spec['name']} entfernt"
