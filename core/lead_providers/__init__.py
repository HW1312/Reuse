"""Lead-Quellen als austauschbare Provider.

Eine Quelle hinzufügen heisst: ein Modul anlegen, eine Klasse mit
`@registrieren` versehen, und sie unten importieren. Es gibt keine Stelle, an
der Länder oder Portale aufgezählt werden.
"""

from .basis import (Provider, Rohtreffer, SperrErkannt, Suchauftrag, alle,
                    fuer_land, laender_text, registrieren, slug)
from .sammler import LeadSammler

# Der Import **ist** die Registrierung — deshalb steht er unten und nicht oben:
# die Module importieren aus `.basis`, nie aus diesem `__init__`, und damit
# bleibt es zirkelfrei. Bitte nicht entfernen, auch wenn ein Linter die Namen
# für ungenutzt hält: ohne diese Zeile ist die Registry leer und die
# Lead-Suche läuft stumm ins Nichts.
from . import at, ch, de, google_places, osm, web    # noqa: E402,F401

__all__ = ["Provider", "Rohtreffer", "SperrErkannt", "Suchauftrag", "LeadSammler",
           "alle", "fuer_land", "laender_text", "registrieren", "slug"]
