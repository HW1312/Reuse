"""HTML-Seiten, die die App selbst rendert.

Diese Seiten laufen im eingebauten Browser — Karte, Medien-Vorschau, Startseite
und Lead-Report. Jede Seite bekommt die aktuelle Theme-Palette übergeben, damit
sie sich nicht vom Rest der App abhebt.
"""

import html as html_mod
import json
from urllib.parse import quote_plus, urlparse

from core import format_rating

# Basis-URL für die Kartenseite: gibt der Seite einen echten https-Origin,
# damit Leaflet-CDN und die Nominatim-Abfrage sauber funktionieren.
MAP_BASE_URL = "https://www.openstreetmap.org/"


def _base_css(c):
    return f"""
*, *::before, *::after {{ box-sizing: border-box; }}
html, body {{ margin: 0; padding: 0; height: 100%; }}
body {{
  background: {c['bg']};
  color: {c['text']};
  font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
  font-size: 14px;
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}}
a {{ color: {c['accent']}; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
.wrap {{ max-width: 1080px; margin: 0 auto; padding: 40px 28px 56px; }}
.eyebrow {{
  font-size: 11px; font-weight: 700; letter-spacing: 1.4px;
  text-transform: uppercase; color: {c['text_dim']}; margin: 0 0 8px;
}}
h1 {{ font-size: 26px; font-weight: 700; margin: 0 0 6px; letter-spacing: -0.2px; }}
h2 {{ font-size: 15px; font-weight: 600; margin: 34px 0 12px; }}
.sub {{ color: {c['text_muted']}; margin: 0 0 28px; }}
.card {{
  background: {c['surface']}; border: 1px solid {c['border']};
  border-radius: 12px; padding: 18px 20px;
}}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 12px; }}
.tile {{
  display: block; background: {c['surface']}; border: 1px solid {c['border']};
  border-radius: 12px; padding: 16px 18px; text-decoration: none; color: inherit;
  transition: border-color .15s ease, transform .15s ease, background .15s ease;
}}
.tile:hover {{ border-color: {c['accent']}; background: {c['surface_hover']}; text-decoration: none; transform: translateY(-1px); }}
.tile .t {{ font-weight: 600; font-size: 14px; margin-bottom: 3px; }}
.tile .d {{ color: {c['text_muted']}; font-size: 12.5px; }}
.kbd {{
  display: inline-block; background: {c['bg_sunken']}; border: 1px solid {c['border_strong']};
  border-bottom-width: 2px; border-radius: 5px; padding: 1px 6px;
  font-family: ui-monospace, "Cascadia Mono", monospace; font-size: 11.5px; color: {c['text_muted']};
}}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
th {{
  text-align: left; padding: 10px 12px; font-size: 10.5px; letter-spacing: .7px;
  text-transform: uppercase; color: {c['text_dim']};
  border-bottom: 1px solid {c['border_strong']};
}}
td {{ padding: 11px 12px; border-bottom: 1px solid {c['border']}; vertical-align: top; }}
tr:hover td {{ background: {c['surface_hover']}; }}
.muted {{ color: {c['text_dim']}; }}
.pill {{
  display: inline-block; background: {c['accent_soft']}; color: {c['accent']};
  border-radius: 999px; padding: 2px 10px; font-size: 11px; font-weight: 700;
  white-space: nowrap;
}}
.pill-muted {{ background: {c['bg_sunken']}; color: {c['text_dim']}; }}
"""


def _doc(title, c, body, head_extra=""):
    return f"""<!DOCTYPE html>
<html lang="de"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html_mod.escape(title)}</title>
{head_extra}
<style>{_base_css(c)}</style>
</head><body>{body}</body></html>"""


# ----------------------------------------------------------------------
# Startseite des eingebauten Browsers
# ----------------------------------------------------------------------

QUICK_LINKS = [
    ("https://duckduckgo.com", "DuckDuckGo", "Websuche ohne Tracking"),
    ("https://www.local.ch", "local.ch", "Schweizer Firmenverzeichnis"),
    ("https://www.search.ch/tel", "search.ch", "Telefonbuch Schweiz"),
    ("https://www.gelbeseiten.de", "Gelbe Seiten", "Firmenverzeichnis Deutschland"),
    ("https://www.openstreetmap.org", "OpenStreetMap", "Karten & Adressen"),
    ("https://www.google.com/maps", "Google Maps", "Standorte & Routen"),
]


def start_page(c, status=None):
    """Startbildschirm des Browsers — Suchfeld, Schutz-Status, Schnellzugriff.

    `status` kommt aus `BrowserPanel.home_status()`: Blocker, Do-Not-Track,
    Proxy und die eingestellte Suchmaschine. Ohne Status erscheint die Seite
    schlicht ohne die Chips — sie bricht nicht.
    """
    s = status or {}
    suchvorlage = s.get("suchvorlage") or "https://duckduckgo.com/?q={}"
    try:
        such_host = urlparse(suchvorlage.format("")).netloc or "duckduckgo.com"
    except Exception:
        such_host = "duckduckgo.com"

    tiles = "".join(
        f'<a class="tile" href="{url}"><div class="t">{html_mod.escape(name)}</div>'
        f'<div class="d">{html_mod.escape(desc)}</div></a>'
        for url, name, desc in QUICK_LINKS
    )

    chips = []
    if "blocker_an" in s:
        if s.get("blocker_an"):
            regeln = f"{s.get('regeln', 0):,}".replace(",", "'")
            chips.append(("ok", f"Blocker aktiv · {regeln} Regeln"))
        else:
            chips.append(("warn", "Blocker ausgeschaltet"))
        chips.append(("ok", "Do-Not-Track wird gesendet") if s.get("dnt", True)
                     else ("warn", "Do-Not-Track aus"))
        chips.append(("ok", f"Proxy · {s['proxy']}") if s.get("proxy")
                     else ("neutral", "Direkte Verbindung"))
    chips_html = "".join(
        f'<span class="chip {tone}"><span class="dot"></span>{html_mod.escape(text)}</span>'
        for tone, text in chips
    )
    trust_html = f'<div class="trust">{chips_html}</div>' if chips_html else ""

    body = f"""
<style>
  .shell {{
    min-height: 100%; max-width: 880px; margin: 0 auto;
    padding: 24px 32px 28px; display: flex; flex-direction: column;
  }}
  .topline {{
    display: flex; justify-content: space-between; align-items: center;
    font-size: 10.5px; font-weight: 700; letter-spacing: 1.8px;
    text-transform: uppercase; color: {c['text_dim']};
  }}
  .topline .safe {{ display: flex; gap: 7px; align-items: center; }}
  .topline .safe::before {{
    content: ''; width: 7px; height: 7px; border-radius: 50%;
    background: {c['success']};
  }}
  .hero {{
    flex: 1; display: flex; flex-direction: column; align-items: center;
    justify-content: center; text-align: center; padding: 44px 0 28px;
  }}
  .sigil {{ margin-bottom: 16px; }}
  .hero h1 {{
    font-size: 31px; letter-spacing: -0.4px; margin: 0 0 8px;
    background: linear-gradient(92deg, {c['text']} 0%, {c['accent']} 55%, #8b5cf6 100%);
    -webkit-background-clip: text; background-clip: text; color: transparent;
  }}
  .hero .sub {{ margin: 0 0 26px; max-width: 470px; }}
  .omni {{
    width: 100%; max-width: 640px; height: 56px;
    display: flex; align-items: center; gap: 10px;
    background: {c['surface']}; border: 1px solid {c['border_strong']};
    border-radius: 999px; padding: 0 8px 0 20px;
    transition: border-color .15s ease, box-shadow .2s ease;
  }}
  .omni:hover {{
    border-color: {c['accent']};
    box-shadow: 0 0 0 3px {c['accent']}1f;
  }}
  .omni:focus-within {{
    border-color: {c['accent']};
    box-shadow: 0 0 0 4px {c['accent']}26;
  }}
  .omni svg {{ flex: none; opacity: .7; }}
  .omni input {{
    flex: 1; min-width: 0; background: transparent; border: none; outline: none;
    color: {c['text']}; font-size: 15px; font-family: inherit;
  }}
  .omni input::placeholder {{ color: {c['text_dim']}; }}
  .omni button {{
    flex: none; height: 40px; padding: 0 20px; border: none; border-radius: 999px;
    background: {c['accent']}; color: {c['accent_fg']}; font-weight: 700;
    font-size: 13px; font-family: inherit; cursor: pointer;
  }}
  .omni button:hover {{ background: {c['accent_hover']}; }}
  .engine {{ margin-top: 12px; font-size: 11.5px; color: {c['text_dim']}; }}
  .trust {{ display: flex; flex-wrap: wrap; gap: 8px; justify-content: center; margin-top: 22px; }}
  .chip {{
    display: inline-flex; align-items: center; gap: 8px;
    font-size: 11.5px; font-weight: 600; color: {c['text_muted']};
    background: {c['surface']}; border: 1px solid {c['border']};
    border-radius: 999px; padding: 6px 13px;
  }}
  .chip .dot {{ width: 7px; height: 7px; border-radius: 50%; flex: none; }}
  .chip.ok .dot {{ background: {c['success']}; }}
  .chip.warn .dot {{ background: {c['warning']}; }}
  .chip.neutral .dot {{ background: {c['text_dim']}; }}
  .bereich .label {{
    font-size: 10px; font-weight: 700; letter-spacing: 1.6px;
    text-transform: uppercase; color: {c['text_dim']}; margin: 0 0 10px;
  }}
  .keys {{
    margin-top: 22px; padding-top: 14px; border-top: 1px solid {c['border']};
    display: flex; flex-wrap: wrap; gap: 6px 22px;
    font-size: 11.5px; color: {c['text_dim']};
  }}
  .keys span {{ white-space: nowrap; }}
</style>
<div class="shell">
  <div class="topline">
    <span>Reuse · Browser</span>
    <span class="safe">Privat &amp; lokal</span>
  </div>
  <div class="hero">
    <svg class="sigil" width="58" height="64" viewBox="0 0 24 26" fill="none">
      <defs>
        <linearGradient id="sg" x1="0" y1="0" x2="24" y2="26" gradientUnits="userSpaceOnUse">
          <stop offset="0" stop-color="{c['accent']}"/>
          <stop offset="1" stop-color="#8b5cf6"/>
        </linearGradient>
      </defs>
      <path d="M12 1 21 4.6v6.2c0 5.7-3.8 10.1-9 11.9-5.2-1.8-9-6.2-9-11.9V4.6L12 1z"
            stroke="url(#sg)" stroke-width="1.6" stroke-linejoin="round"/>
      <path d="M8.4 12.4l2.5 2.6 4.7-5" stroke="url(#sg)" stroke-width="1.8"
            stroke-linecap="round" stroke-linejoin="round"/>
    </svg>
    <h1>Privat. Lokal. Ohne Spuren.</h1>
    <p class="sub">Links einfügen oder direkt suchen — alles öffnet sich hier in
       der App, mit Blocker und Proxy an Bord. Nichts verlässt deinen Rechner.</p>
    <form class="omni" id="omni" autocomplete="off">
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none"
           stroke="{c['text_muted']}" stroke-width="2" stroke-linecap="round">
        <circle cx="11" cy="11" r="7"/><path d="m20 20-3.6-3.6"/>
      </svg>
      <input id="q" spellcheck="false"
             placeholder="Link einfügen oder privat suchen …">
      <button type="submit">Los</button>
    </form>
    <div class="engine">Suche läuft über {html_mod.escape(such_host)} — ohne Tracking</div>
    {trust_html}
  </div>
  <div class="bereich">
    <p class="label">Schnellzugriff</p>
    <div class="grid">{tiles}</div>
  </div>
  <div class="keys">
    <span><span class="kbd">Strg</span>+<span class="kbd">T</span> neuer Tab</span>
    <span><span class="kbd">Strg</span>+<span class="kbd">W</span> Tab schliessen</span>
    <span><span class="kbd">Strg</span>+<span class="kbd">L</span> Adressleiste</span>
    <span><span class="kbd">Alt</span>+<span class="kbd">←</span> zurück</span>
    <span><span class="kbd">F5</span> neu laden</span>
    <span><span class="kbd">Strg</span>+<span class="kbd">+/−</span> Zoom</span>
  </div>
</div>
<script>
const VORLAGE = {json.dumps(suchvorlage)};
const feld = document.getElementById('q');
document.getElementById('omni').addEventListener('submit', function (e) {{
  e.preventDefault();
  const t = (feld.value || '').trim();
  if (t) window.location.href = zieladresse(t);
}});
// Spiegel von normalize_url in ui/browser.py: Adresse bleibt Adresse,
// alles andere geht als Suche an die eingestellte Maschine.
function zieladresse(t) {{
  if (/^(https?|file|about|data|qrc):/i.test(t)) return t;
  if (/^(localhost|127\\.0\\.0\\.1)/.test(t)) return 'http://' + t;
  if (t.indexOf('.') > 0 && t.indexOf(' ') === -1 && !t.endsWith('.')) return 'https://' + t;
  return VORLAGE.replace('{{}}', encodeURIComponent(t));
}}
</script>"""
    return _doc("Start", c, body)


# ----------------------------------------------------------------------
# Interaktive Karte (Leaflet + Nominatim)
# ----------------------------------------------------------------------

def map_page(lead, c, compact=False):
    """Echte, interaktive Karte mit Marker — geokodiert die Lead-Adresse.

    `compact=True` für die eingebettete Variante im Inspector: dort wären
    Kopfzeile und Popup nur eine Wiederholung der Daten daneben.
    """
    name = lead.get("name", "")
    address = lead.get("address", "-")
    location = lead.get("location", "")
    phone = lead.get("phone", "-")
    email = lead.get("email", "-")
    website = lead.get("website", "-")
    rating = format_rating(lead.get("rating"), lead.get("rating_count"))
    rating_source = lead.get("rating_source") or ""

    primary_query = address if address and address != "-" else f"{name} {location}".strip()
    fallback_query = f"{name} {location}".strip() or location
    city_query = location or ""

    tile_url = (
        "https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png"
        if c["name"] == "dark"
        else "https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png"
    )

    payload = json.dumps({
        "queries": [q for q in (primary_query, fallback_query, city_query) if q],
        "name": name,
        "address": address if address != "-" else "",
        "phone": phone if phone != "-" else "",
        "email": email if email != "-" else "",
        "website": website if website != "-" else "",
        "rating": rating,
        "tileUrl": tile_url,
        "compact": compact,
    })

    head = """
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
"""

    contact_bits = " · ".join(
        html_mod.escape(x) for x in (address, phone, email) if x and x != "-"
    ) or "Keine Kontaktdaten hinterlegt"

    if lead.get("rating") is None:
        rating_pill = '<span class="pill pill-muted">keine Bewertung</span>'
    else:
        title = f' title="Quelle: {html_mod.escape(rating_source)}"' if rating_source else ""
        rating_pill = f'<span class="pill"{title}>★ {html_mod.escape(rating)}</span>'

    header_html = "" if compact else f"""<header>
  <div>
    <div class="name">{html_mod.escape(name)}</div>
    <div class="meta">{contact_bits}</div>
  </div>
  {rating_pill}
</header>"""

    body = f"""
<style>
  body {{ display: flex; flex-direction: column; overflow: hidden; }}
  header {{
    padding: 14px 20px; background: {c['surface']};
    border-bottom: 1px solid {c['border']}; display: flex;
    align-items: center; justify-content: space-between; gap: 16px; flex: none;
  }}
  header .name {{ font-size: 16px; font-weight: 700; }}
  header .meta {{ font-size: 12.5px; color: {c['text_muted']}; margin-top: 2px; }}
  #map {{ flex: 1; width: 100%; background: {c['bg_sunken']}; }}
  .leaflet-container {{ background: {c['bg_sunken']}; font-family: inherit; }}
  .leaflet-popup-content-wrapper {{
    background: {c['surface']}; color: {c['text']};
    border: 1px solid {c['border_strong']}; border-radius: 10px; box-shadow: none;
  }}
  .leaflet-popup-tip {{ background: {c['surface']}; border: 1px solid {c['border_strong']}; }}
  .leaflet-popup-content {{ margin: 12px 14px; font-size: 13px; }}
  .leaflet-bar a {{
    background: {c['surface']}; color: {c['text']}; border-color: {c['border_strong']};
  }}
  .leaflet-bar a:hover {{ background: {c['surface_hover']}; }}
  .leaflet-control-attribution {{
    background: {c['surface']}cc !important; color: {c['text_dim']} !important; font-size: 10px;
  }}
  .leaflet-control-attribution a {{ color: {c['text_muted']} !important; }}
  #note {{
    position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%);
    background: {c['surface']}; border: 1px solid {c['border_strong']};
    border-radius: 10px; padding: 14px 18px; font-size: 13px; color: {c['text_muted']};
    z-index: 500; text-align: center; max-width: 380px;
  }}
  .marker-dot {{
    width: 18px; height: 18px; border-radius: 50%;
    background: {c['accent']}; border: 3px solid #fff;
    box-shadow: 0 0 0 4px {c['accent']}55;
  }}
</style>
{header_html}
<div id="map"></div>
<div id="note">Standort wird gesucht …</div>
<script>
const DATA = {payload};

const map = L.map('map', {{ zoomControl: true, attributionControl: true }})
             .setView([46.8, 8.23], 7);
L.tileLayer(DATA.tileUrl, {{
  maxZoom: 19, subdomains: 'abcd',
  attribution: '&copy; OpenStreetMap &middot; &copy; CARTO'
}}).addTo(map);

const note = document.getElementById('note');

function popupHtml() {{
  const rows = [];
  if (DATA.address) rows.push(DATA.address);
  if (DATA.phone)   rows.push('Tel. ' + DATA.phone);
  if (DATA.email)   rows.push(DATA.email);
  if (DATA.website) rows.push('<a href="' + DATA.website + '">' + DATA.website + '</a>');
  return '<b>' + DATA.name + '</b><br>' + rows.join('<br>');
}}

async function geocode(q) {{
  const url = 'https://nominatim.openstreetmap.org/search?format=jsonv2&limit=1&q=' +
              encodeURIComponent(q);
  const res = await fetch(url, {{ headers: {{ 'Accept': 'application/json' }} }});
  if (!res.ok) return null;
  const arr = await res.json();
  return (arr && arr.length) ? arr[0] : null;
}}

(async () => {{
  for (const q of DATA.queries) {{
    try {{
      const hit = await geocode(q);
      if (hit) {{
        const lat = parseFloat(hit.lat), lon = parseFloat(hit.lon);
        map.setView([lat, lon], 17);
        const marker = L.marker([lat, lon], {{
          icon: L.divIcon({{ className: '', html: '<div class="marker-dot"></div>', iconSize: [18, 18] }})
        }}).addTo(map).bindPopup(popupHtml());
        // Im Inspector stehen die Daten schon daneben — Popup nur auf Klick.
        if (!DATA.compact) marker.openPopup();
        note.style.display = 'none';
        return;
      }}
    }} catch (e) {{ /* nächste Anfrage probieren */ }}
  }}
  note.textContent = 'Für diese Adresse wurde kein Kartenpunkt gefunden. ' +
                     'Die Karte lässt sich trotzdem frei bewegen.';
}})();
</script>"""
    return _doc(f"Karte — {name}", c, body, head)


# ----------------------------------------------------------------------
# Medien-Vorschau (Bild, GIF, Video)
# ----------------------------------------------------------------------

def media_page(item, c):
    url = item.get("url", "")
    media_type = item.get("type", "image")
    filename = item.get("filename", "")
    esc_url = html_mod.escape(url, quote=True)

    if media_type == "video":
        stage = f"""
<video controls autoplay playsinline style="max-width:100%;max-height:100%;border-radius:10px;background:#000">
  <source src="{esc_url}">
</video>
<p class="muted" style="margin-top:14px;font-size:12px;max-width:520px;text-align:center">
  Bleibt das Bild schwarz, fehlt dem eingebauten Chromium der Codec (typisch bei
  H.264/MP4). Der Player auf der Medien-Seite spielt diese Dateien trotzdem —
  er läuft über Qt Multimedia statt über Chromium.
</p>"""
    else:
        stage = f"""
<img src="{esc_url}" alt="{html_mod.escape(filename)}"
     style="max-width:100%;max-height:100%;border-radius:10px;
            background-image:
              linear-gradient(45deg, {c['border']} 25%, transparent 25%),
              linear-gradient(-45deg, {c['border']} 25%, transparent 25%),
              linear-gradient(45deg, transparent 75%, {c['border']} 75%),
              linear-gradient(-45deg, transparent 75%, {c['border']} 75%);
            background-size:18px 18px;
            background-position:0 0, 0 9px, 9px -9px, -9px 0;">"""

    body = f"""
<style>
  body {{ display:flex; flex-direction:column; overflow:hidden; }}
  header {{ padding:12px 20px; background:{c['surface']}; border-bottom:1px solid {c['border']}; flex:none; }}
  header .fn {{ font-weight:600; font-size:14px; }}
  header .u  {{ font-size:11.5px; color:{c['text_dim']}; word-break:break-all; margin-top:2px; }}
  main {{ flex:1; display:flex; flex-direction:column; align-items:center; justify-content:center; padding:24px; overflow:auto; }}
</style>
<header>
  <div class="fn">{html_mod.escape(filename)}</div>
  <div class="u">{html_mod.escape(url)}</div>
</header>
<main>{stage}</main>"""
    return _doc(filename or "Medien-Vorschau", c, body)


# ----------------------------------------------------------------------
# Lead-Report als HTML-Seite
# ----------------------------------------------------------------------

def leads_report(leads, query, location, c):
    if not leads:
        rows = ('<tr><td colspan="7" class="muted" style="padding:26px;text-align:center">'
                'Keine Leads vorhanden.</td></tr>')
    else:
        rows = ""
        for i, l in enumerate(leads, 1):
            def cell(v):
                return html_mod.escape(str(v)) if v and v != "-" else '<span class="muted">—</span>'

            web = l.get("website", "-")
            web_cell = (f'<a href="{html_mod.escape(web, quote=True)}">'
                        f'{html_mod.escape(web[:44])}</a>') if web and web != "-" else '<span class="muted">—</span>'
            maps = l.get("maps_url", "")
            maps_cell = f'<a href="{html_mod.escape(maps, quote=True)}">Karte</a>' if maps else ""

            if l.get("rating") is None:
                rating_cell = '<span class="muted">—</span>'
            else:
                src = html_mod.escape(l.get("rating_source") or "")
                rating_cell = (f'<span title="Quelle: {src}"><b>★ '
                               f'{html_mod.escape(format_rating(l.get("rating"), l.get("rating_count")))}'
                               f'</b></span>')

            rows += f"""<tr>
  <td class="muted">{i}</td>
  <td><b>{html_mod.escape(l.get('name',''))}</b><br><span class="muted" style="font-size:11.5px">{cell(l.get('address'))}</span></td>
  <td style="white-space:nowrap">{rating_cell}</td>
  <td>{cell(l.get('phone'))}</td>
  <td>{cell(l.get('email'))}</td>
  <td>{web_cell}</td>
  <td>{maps_cell}</td>
</tr>"""

    rated = len([l for l in leads if l.get("rating") is not None])
    body = f"""
<div class="wrap">
  <p class="eyebrow">Lead-Report</p>
  <h1>{html_mod.escape(query or 'Ergebnisse')}</h1>
  <p class="sub">{html_mod.escape(location or '')} · {len(leads)} Unternehmen ·
     <span class="pill">{len([l for l in leads if l.get('email','-') != '-'])} mit E-Mail</span>
     <span class="pill">{rated} mit Bewertung</span></p>
  <div class="card" style="padding:0;overflow:hidden">
    <table>
      <thead><tr><th style="width:38px">#</th><th>Firma / Adresse</th><th>Bewertung</th>
                 <th>Telefon</th><th>E-Mail</th><th>Webseite</th>
                 <th style="width:64px">Standort</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
  </div>
  <p class="sub" style="margin-top:18px;font-size:12px">
    Bewertungen stammen direkt aus der jeweiligen Quellseite (schema.org bzw. das
    Markup des Verzeichnisses). Wo nichts hinterlegt ist, steht „—" — es wird
    kein Wert geschätzt.</p>
</div>"""
    return _doc("Lead-Report", c, body)


def maps_search_url(lead):
    """Google-Maps-Suche für einen Lead (wird im eingebauten Browser geöffnet)."""
    term = lead.get("address") if lead.get("address", "-") != "-" else \
        f"{lead.get('name','')} {lead.get('location','')}"
    return "https://www.google.com/maps/search/?api=1&query=" + quote_plus(term.strip())
