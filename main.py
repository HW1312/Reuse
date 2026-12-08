"""Reuse — Einstiegspunkt.

Qt/QtWebEngine-App mit eingebautem Chromium: Medien-Scraper, Business-Lead-
Recherche und ein vollwertiger Browser in derselben Oberfläche.

Start:  python main.py
"""

import os
import sys

# Muss vor dem Import von QtWebEngine gesetzt sein.
#
# `CompressionDictionaryTransport` ist Chromiums geteiltes Wörterbuch für
# komprimierte Antworten. Es bringt hier nichts — kaum eine Seite liefert
# solche Wörterbücher aus, und für einen Scraper wäre der Gewinn ohnehin nicht
# messbar. Dafür meldete sein SQLite-Speicher bei jedem Start zweimal
# „Invalid total_dict_size detected" ins Protokoll: harmlos, er räumt sich
# selbst auf, aber es ist eine Fehlerzeile, die keine ist — und genau die
# kosten beim Suchen nach echten Fehlern die meiste Zeit.
#
# Beide Namen sind nötig. Der erste schaltet den Teil ab, den Webseiten sehen;
# den Speicher, aus dem die Meldung kommt, hält das `…Backend`. Nur den ersten
# zu setzen ändert an der Zeile nichts — nachgemessen.
os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--autoplay-policy=no-user-gesture-required "
    "--disable-features=WebRtcHideLocalIpsWithMdns,"
    "CompressionDictionaryTransport,CompressionDictionaryTransportBackend",
)

# Zwei Quellen von Konsolenlärm, die nichts über die App aussagen:
#   * Das FFmpeg-Backend von Qt Multimedia schüttet bei jedem Video die
#     komplette Streamanalyse aus.
#   * libpng meckert über krumme Farbprofile in fremden PNGs („iCCP: extra
#     compressed data"). Das Bild wird trotzdem einwandfrei geladen, und die
#     Dateien stammen von fremden Servern — zu ändern ist daran nichts.
# Kritische Meldungen bleiben in beiden Fällen sichtbar.
os.environ.setdefault(
    "QT_LOGGING_RULES",
    "qt.multimedia.ffmpeg*=false;qt.gui.imageio.warning=false",
)

# Vor dem ersten Qt-Import: ab hier wird jede Ausnahme und jede Zeile auf
# Kanal 2 mitgeschrieben — auch die aus FFmpeg und Chromium. Angelegt wird die
# Datei aber erst unten, nach der Prüfung auf eine zweite Instanz.
from core import protokoll  # noqa: E402

protokoll.vorbereiten()

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core import einzelinstanz  # noqa: E402
from ui import MainWindow  # noqa: E402
from ui.theme import FONT_UI  # noqa: E402


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("Reuse")
    app.setOrganizationName("Reuse")
    app.setFont(QFont(FONT_UI, 10))

    # Vor dem Fenster, aber nach der QApplication: eine zweite Kopie würde sich
    # das Browserprofil mit der ersten teilen, und das verträgt Chromium nicht
    # (siehe core/einzelinstanz.py). Statt danebenzustarten holen wir die
    # vorhandene hervor und gehen wieder.
    if einzelinstanz.laeuft_schon():
        return

    # Jetzt steht fest, dass dieser Prozess der laufende ist: Protokoll frisch
    # anlegen. Eine Zeile weiter oben hätte die Zweitkopie das Protokoll der
    # ersten überschrieben.
    protokoll.festschreiben()
    protokoll.qt_meldungen_fangen()

    window = MainWindow()
    riegel = einzelinstanz.Riegel(window)        # noqa: F841 — hängt am Fenster
    window.show()

    sys.exit(app.exec())


def _report_start_failure(exc):
    """Startfehler sichtbar machen.

    Die gepackte .exe läuft ohne Konsole — ein Fehler beim Start würde sonst
    spurlos verpuffen und beim Empfänger als „nichts passiert" ankommen.
    Deshalb: Meldung auf den Bildschirm und Spur in eine Datei.
    """
    import traceback

    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))

    # Auch ins Laufprotokoll, falls es schon steht — dort sucht man später.
    try:
        protokoll.schreiben(text, quelle="start", stufe="fehler")
    except Exception:
        pass

    log = None
    try:
        from core.paths import data_dir
        log = data_dir() / "startfehler.log"
        log.write_text(text, encoding="utf-8")
    except Exception:
        pass

    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication([])       # noqa: F841
        box = QMessageBox(QMessageBox.Critical, "Reuse",
                          "Das Programm konnte nicht gestartet werden.")
        if log is not None:
            box.setInformativeText(f"Einzelheiten stehen in:\n{log}")
        box.setDetailedText(text)
        box.exec()
    except Exception:
        print(text, file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise                       # normales Beenden über sys.exit(app.exec())
    except BaseException as exc:
        _report_start_failure(exc)
        raise
