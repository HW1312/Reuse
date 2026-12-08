"""Ein Vorschaltglied für Proxys, die Zugangsdaten verlangen.

Chrome nimmt Zugangsdaten in `--proxy-server` nicht entgegen. Es fragt sie in
einem Dialog ab — den ein headless Browser nie zeigt, und den auch ein
sichtbarer niemand beantwortet, wenn der Scan über Nacht läuft. Der offizielle
Ausweg, eine Erweiterung mit `webRequestAuthProvider`, hat sich als unzuverlässig
erwiesen: der Dienst dahinter läuft zum Zeitpunkt der Rückfrage oft noch nicht,
und die Seite bleibt leer.

Hier steht deshalb das, was immer funktioniert: ein winziger Proxy auf
`127.0.0.1`, der die Anmeldung übernimmt und ansonsten nur durchreicht. Chrome
bekommt eine Adresse ohne Zugangsdaten, das Vorschaltglied setzt sie ein.

Es ist bewusst kein vollwertiger Proxy. Es liest von jeder Verbindung genau so
viel, wie nötig ist, um die Anmeldung einzusetzen — danach schaufelt es nur noch
Bytes. Zwei Fälle gibt es:

  * **CONNECT** (alles über HTTPS). Der Kopf besteht aus einer Zeile und
    Kopfzeilen; danach ist die Leitung ein Tunnel, dessen Inhalt verschlüsselt
    und für uns bedeutungslos ist.
  * **Klartext-HTTP.** Dieselbe Behandlung: Kopf ergänzen, Rest durchreichen.
    Folgeanfragen auf derselben Verbindung gehen ohne weiteres Zutun durch, weil
    der Upstream die Verbindung nach der ersten Anmeldung als angemeldet führt.
"""

import base64
import socket
import threading

# Wie lange auf den Kopf einer neuen Verbindung gewartet wird. Er kommt in
# Millisekunden oder gar nicht — wer hier trödelt, ist kein Browser.
KOPF_FRIST = 20

# Der Kopf einer Anfrage ist ein paar hundert Bytes gross. Wer mehr schickt,
# ohne eine Leerzeile zu setzen, bekommt die Verbindung zugemacht: das ist kein
# Proxy-Verkehr, und ohne Grenze wäre es ein offenes Fass.
KOPF_GRENZE = 64 * 1024

SCHAUFEL = 64 * 1024


class ProxyRelay:
    """Lauscht auf 127.0.0.1 und reicht an einen Proxy mit Zugangsdaten weiter.

    `adresse` ist das, was Chrome als `--proxy-server` bekommt.
    """

    def __init__(self, proxy, log=None):
        self.proxy = proxy
        self.log = log or (lambda *a, **k: None)
        self._server = None
        self._thread = None
        self._laeuft = False
        self.port = 0
        roh = f"{proxy.username}:{proxy.password}".encode("utf-8")
        self._anmeldung = b"Proxy-Authorization: Basic " + base64.b64encode(roh)

    @property
    def adresse(self):
        return f"http://127.0.0.1:{self.port}"

    def start(self):
        """Aufmachen. Gibt die Adresse zurück, unter der zu erreichen ist."""
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # Port 0: das Betriebssystem sucht einen freien. Einen festen zu
        # vergeben hiesse, mit jedem anderen Programm darum zu streiten — und
        # mehrere Render-Browser brauchen ohnehin je einen eigenen.
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(64)
        self.port = self._server.getsockname()[1]
        self._laeuft = True
        self._thread = threading.Thread(target=self._annehmen, daemon=True)
        self._thread.start()
        return self.adresse

    def stop(self):
        self._laeuft = False
        try:
            self._server.close()
        except Exception:
            pass

    # -- innen ---------------------------------------------------------

    def _annehmen(self):
        while self._laeuft:
            try:
                klient, _ = self._server.accept()
            except OSError:
                return                    # zugemacht, regulär
            threading.Thread(target=self._bedienen, args=(klient,),
                             daemon=True).start()

    def _bedienen(self, klient):
        oben = None
        try:
            kopf, rest = self._kopf_lesen(klient)
            if not kopf:
                return
            oben = socket.create_connection((self.proxy.host, self.proxy.port),
                                            timeout=KOPF_FRIST)
            oben.sendall(self._anmelden(kopf) + rest)
            # Ab hier ist der Inhalt für uns bedeutungslos — bei CONNECT sogar
            # verschlüsselt. Beide Richtungen laufen, bis eine Seite zumacht.
            self._schaufeln(klient, oben)
        except (OSError, ValueError):
            pass
        finally:
            for s in (klient, oben):
                try:
                    if s is not None:
                        s.close()
                except Exception:
                    pass

    @staticmethod
    def _kopf_lesen(sock):
        """Bis zur Leerzeile lesen. Gibt `(kopf, ueberhang)` zurück."""
        sock.settimeout(KOPF_FRIST)
        puffer = b""
        while b"\r\n\r\n" not in puffer:
            if len(puffer) > KOPF_GRENZE:
                return b"", b""
            brocken = sock.recv(SCHAUFEL)
            if not brocken:
                return b"", b""
            puffer += brocken
        kopf, _, rest = puffer.partition(b"\r\n\r\n")
        return kopf, rest

    def _anmelden(self, kopf):
        """Die Anmeldung in den Kopf setzen — vorhandene ersetzen."""
        zeilen = [z for z in kopf.split(b"\r\n")
                  if not z.lower().startswith(b"proxy-authorization:")]
        zeilen.insert(1, self._anmeldung)
        return b"\r\n".join(zeilen) + b"\r\n\r\n"

    @staticmethod
    def _schaufeln(a, b):
        """Beide Richtungen verbinden, bis eine Seite zumacht."""
        def einbahn(von, nach):
            try:
                von.settimeout(None)
                while True:
                    brocken = von.recv(SCHAUFEL)
                    if not brocken:
                        break
                    nach.sendall(brocken)
            except OSError:
                pass
            finally:
                # Die Gegenrichtung darf ihre letzten Bytes noch loswerden,
                # deshalb nur die eine Richtung dichtmachen.
                try:
                    nach.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

        hin = threading.Thread(target=einbahn, args=(a, b), daemon=True)
        hin.start()
        einbahn(b, a)
        hin.join(timeout=5)
