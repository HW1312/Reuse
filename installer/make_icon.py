"""Erzeugt app.ico aus dem Marken-Symbol der App.

Kein externes Bild nötig: das Ebenen-Symbol aus ui/icons.py wird auf ein
abgerundetes dunkles Feld gezeichnet und in allen Grössen abgelegt, die
Windows für Taskleiste, Explorer und Verknüpfungen braucht.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from PySide6.QtCore import QRectF, Qt                      # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter  # noqa: E402

from ui import icons                                        # noqa: E402
from ui.theme import DARK                                   # noqa: E402

SIZES = [16, 24, 32, 48, 64, 128, 256]
OUT = HERE / "app.ico"


def render(size):
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)

    # Abgerundetes Feld in der Flächenfarbe der App
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(DARK["surface"]))
    radius = size * 0.22
    painter.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)

    # Symbol mittig, mit etwas Luft
    glyph = int(size * 0.62)
    pixmap = icons.pixmap("layers", DARK["accent"], glyph,
                          stroke_width=max(1.2, size / 14))
    pixmap.setDevicePixelRatio(1.0)
    scaled = pixmap.scaled(glyph, glyph, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    painter.drawImage((size - glyph) // 2, (size - glyph) // 2, scaled.toImage())
    painter.end()
    return image


def main():
    QGuiApplication.instance() or QGuiApplication(sys.argv)

    # Umweg über PNG-Dateien: Pillow bündelt daraus eine .ico mit allen
    # Grössen — Qt schreibt nur eine einzelne hinein.
    tmp = HERE / "_icon_tmp"
    tmp.mkdir(exist_ok=True)
    paths = []
    try:
        for size in SIZES:
            path = tmp / f"icon_{size}.png"
            render(size).save(str(path), "PNG")
            paths.append(path)

        try:
            from PIL import Image
        except ImportError:
            render(256).save(str(OUT), "ICO")
            print(f"Geschrieben (nur 256 px — Pillow fehlt): {OUT}")
            return

        Image.open(paths[-1]).save(OUT, format="ICO", sizes=[(s, s) for s in SIZES])
        print(f"Geschrieben: {OUT}  ({', '.join(str(s) for s in SIZES)} px)")
    finally:
        for path in paths:
            path.unlink(missing_ok=True)
        if tmp.exists():
            tmp.rmdir()


if __name__ == "__main__":
    main()
