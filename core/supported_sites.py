"""Welche Seiten der Medien-Scraper abdeckt.

Wichtige Einordnung, damit die Liste richtig gelesen wird: der Scraper hat
**keine** Weichen für einzelne Seiten. Er liest `<img>`, `<picture>`,
`<video>`, `<source>`, die üblichen `data-…`-Attribute und Medienadressen aus
eingebettetem JSON — das funktioniert auf sehr viel mehr Seiten als hier
stehen. Diese Liste ist deshalb kein Regelwerk im Code, sondern eine gepflegte
Auskunft: *hier wurde nachgesehen, und so verhält es sich*.

Eine Seite ergänzen heisst: einen Eintrag anhängen. Sonst nichts.

Felder:
  name    Anzeigename
  domain  Hauptdomain, auch das Suchfeld sucht darin
  medien  was dort erfahrungsgemäss herauskommt
  nsfw    hinter dem Schalter „NSFW anzeigen" versteckt
  hinweis Besonderheit — leer, wenn es keine gibt
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Seite:
    name: str
    domain: str
    medien: str
    nsfw: bool = False
    hinweis: str = ""


# Nach Namen sortiert wird erst in der Oberfläche — hier zählt Lesbarkeit.
# Gruppiert nach Art der Seite, damit beim Ergänzen sichtbar bleibt, wo etwas
# fehlt: eine Liste mit zwölf Videoportalen und einer Bilderseite wäre keine
# Auskunft über den Scraper, sondern über die Vorlieben dessen, der sie führt.
SEITEN = [
    # -- Fotografie und freie Bilder --------------------------------------
    Seite("500px", "500px.com", "Bilder",
          hinweis="JS-Rendering einschalten"),
    Seite("Burst", "burst.shopify.com", "Bilder"),
    Seite("Flickr", "flickr.com", "Bilder",
          hinweis="JS-Rendering einschalten"),
    Seite("Openverse", "openverse.org", "Bilder, Audio",
          hinweis="JS-Rendering einschalten"),
    Seite("Pexels", "pexels.com", "Bilder, Videos",
          hinweis="JS-Rendering einschalten"),
    Seite("Pixabay", "pixabay.com", "Bilder, Videos",
          hinweis="JS-Rendering einschalten"),
    Seite("SmugMug", "smugmug.com", "Bilder",
          hinweis="JS-Rendering einschalten"),
    Seite("StockSnap", "stocksnap.io", "Bilder"),
    Seite("Unsplash", "unsplash.com", "Bilder"),
    # Bezahlarchive stehen bewusst mit dabei: dass dort nur Vorschauen mit
    # Wasserzeichen liegen, ist genau die Auskunft, die man vorher braucht.
    Seite("Getty Images", "gettyimages.com", "Bilder",
          hinweis="Nur Vorschauen mit Wasserzeichen"),
    Seite("Shutterstock", "shutterstock.com", "Bilder, Videos",
          hinweis="Nur Vorschauen mit Wasserzeichen"),

    # -- Kunst und Illustration -------------------------------------------
    Seite("ArtStation", "artstation.com", "Bilder",
          hinweis="JS-Rendering einschalten"),
    Seite("Behance", "behance.net", "Bilder",
          hinweis="JS-Rendering einschalten"),
    Seite("DeviantArt", "deviantart.com", "Bilder",
          hinweis="JS-Rendering einschalten"),
    Seite("Dribbble", "dribbble.com", "Bilder, GIFs",
          hinweis="JS-Rendering einschalten"),
    Seite("FurAffinity", "furaffinity.net", "Bilder",
          hinweis="Angemeldet, sonst bleibt der Grossteil verborgen"),
    Seite("Inkbunny", "inkbunny.net", "Bilder", nsfw=True,
          hinweis="Angemeldet"),
    Seite("Newgrounds", "newgrounds.com", "Bilder, Videos"),
    Seite("Pixiv", "pixiv.net", "Bilder, GIFs",
          hinweis="Angemeldet; JS-Rendering einschalten"),
    Seite("Toyhouse", "toyhou.se", "Bilder"),
    Seite("Weasyl", "weasyl.com", "Bilder"),

    # -- Hintergrundbilder -------------------------------------------------
    Seite("Alphacoders", "wall.alphacoders.com", "Bilder"),
    Seite("Wallhaven", "wallhaven.cc", "Bilder",
          hinweis="Vorschaubilder werden auf die volle Auflösung aufgelöst"),
    Seite("WallpaperCave", "wallpapercave.com", "Bilder"),
    Seite("WallpaperFlare", "wallpaperflare.com", "Bilder"),
    Seite("Zerochan", "zerochan.net", "Bilder"),

    # -- Bildablagen und Dateihoster ---------------------------------------
    Seite("Catbox", "catbox.moe", "Bilder, GIFs, Videos"),
    Seite("Gofile", "gofile.io", "Bilder, Videos",
          hinweis="JS-Rendering einschalten, die Dateiliste kommt nach"),
    Seite("Gyazo", "gyazo.com", "Bilder, GIFs"),
    Seite("ImageBam", "imagebam.com", "Bilder", nsfw=True,
          hinweis="Galerieansicht scannen, nicht die Übersicht"),
    Seite("ImageVenue", "imagevenue.com", "Bilder", nsfw=True),
    Seite("ImgBB", "ibb.co", "Bilder, GIFs"),
    Seite("ImgBox", "imgbox.com", "Bilder"),
    Seite("Imgur", "imgur.com", "Bilder, GIFs, Videos"),
    Seite("Pixhost", "pixhost.to", "Bilder", nsfw=True),
    Seite("Postimages", "postimg.cc", "Bilder, GIFs"),

    # -- Suchmaschinen ------------------------------------------------------
    # Alle vier liefern auf der Trefferseite nur Vorschauen; die volle Datei
    # liegt auf der Quellseite. Der Scraper löst auf, was er auflösen kann.
    Seite("Bing Bilder", "bing.com/images", "Bilder",
          hinweis="JS-Rendering und mehrere Scroll-Runden"),
    Seite("DuckDuckGo Bilder", "duckduckgo.com", "Bilder",
          hinweis="JS-Rendering und mehrere Scroll-Runden"),
    Seite("Google Bilder", "google.com/imghp", "Bilder",
          hinweis="JS-Rendering; die Trefferseite liefert nur Vorschauen"),
    Seite("Yandex Bilder", "yandex.com/images", "Bilder",
          hinweis="JS-Rendering; die Trefferseite liefert nur Vorschauen"),

    # -- Communities und Foren ---------------------------------------------
    Seite("4chan", "boards.4chan.org", "Bilder, GIFs, Videos",
          hinweis="Thread-Seiten liefern alles auf einmal, ohne Rendering"),
    Seite("9GAG", "9gag.com", "Bilder, GIFs, Videos",
          hinweis="JS-Rendering einschalten, der Feed lädt nach"),
    Seite("iFunny", "ifunny.co", "Bilder, GIFs, Videos",
          hinweis="JS-Rendering einschalten"),
    Seite("Lemmy", "lemmy.world", "Bilder, GIFs, Videos",
          hinweis="Gilt für jede Lemmy-Instanz, nicht nur diese"),
    Seite("Reddit", "reddit.com", "Bilder, GIFs, Videos",
          hinweis="alte Ansicht (old.reddit.com) liefert mehr auf einmal"),
    Seite("Tumblr", "tumblr.com", "Bilder, GIFs, Videos"),

    # -- Soziale Netze -------------------------------------------------------
    # Bewusst mit deutlichem Hinweis statt gar nicht: dass es nicht ohne
    # Anmeldung geht, ist eine Auskunft — „steht nicht auf der Liste" wäre
    # keine, und man probierte es doch.
    Seite("Bluesky", "bsky.app", "Bilder, Videos",
          hinweis="JS-Rendering; öffentliche Profile gehen ohne Anmeldung"),
    Seite("Facebook", "facebook.com", "Bilder, Videos",
          hinweis="Nur angemeldet — im eingebauten Browser anmelden, dann scannen"),
    Seite("Instagram", "instagram.com", "Bilder, Videos",
          hinweis="Nur angemeldet — im eingebauten Browser anmelden, dann scannen"),
    Seite("Mastodon", "mastodon.social", "Bilder, GIFs, Videos",
          hinweis="Gilt für jede Mastodon-Instanz, nicht nur diese"),
    Seite("Telegram", "t.me", "Bilder, Videos",
          hinweis="Nur öffentliche Kanäle in der Vorschauansicht (t.me/s/…)"),
    Seite("Threads", "threads.net", "Bilder, Videos",
          hinweis="JS-Rendering; angemeldet liefert deutlich mehr"),
    Seite("VK", "vk.com", "Bilder, Videos",
          hinweis="JS-Rendering; angemeldet liefert deutlich mehr"),
    Seite("Weibo", "weibo.com", "Bilder, Videos",
          hinweis="Nur angemeldet"),
    Seite("X (Twitter)", "x.com", "Bilder, GIFs, Videos",
          hinweis="Nur angemeldet; GIFs kommen als MP4"),

    # -- Wikis und Nachschlagewerke -----------------------------------------
    Seite("Fandom", "fandom.com", "Bilder, Videos",
          hinweis="Vorschaugrössen werden auf das Original aufgelöst"),
    Seite("Wikimedia Commons", "commons.wikimedia.org", "Bilder, Videos"),
    Seite("Wikipedia", "wikipedia.org", "Bilder",
          hinweis="Gilt für alle Sprachfassungen"),

    # -- GIFs und Meme --------------------------------------------------------
    Seite("Giphy", "giphy.com", "GIFs, Videos",
          hinweis="Liefert MP4 statt GIF — landet im Videofilter"),
    Seite("Imgflip", "imgflip.com", "Bilder, GIFs"),
    Seite("Know Your Meme", "knowyourmeme.com", "Bilder, GIFs, Videos"),
    Seite("Tenor", "tenor.com", "GIFs, Videos",
          hinweis="JS-Rendering; liefert MP4 statt GIF"),

    # -- Video -----------------------------------------------------------------
    # Fast alles hier kommt als Stream in Bruchstücken. Ohne yt-dlp und ffmpeg
    # bleibt davon nichts Abspielbares übrig — die beiden holt die App auf
    # Nachfrage (Einstellungen → Helfer).
    Seite("Archive.org", "archive.org", "Bilder, Videos, Audio"),
    Seite("Bilibili", "bilibili.com", "Videos",
          hinweis="Stream (DASH) — braucht yt-dlp und ffmpeg"),
    Seite("BitChute", "bitchute.com", "Videos"),
    Seite("Dailymotion", "dailymotion.com", "Videos",
          hinweis="Stream (HLS) — braucht yt-dlp und ffmpeg"),
    Seite("Kick", "kick.com", "Videos",
          hinweis="Nur Aufzeichnungen und Clips — Stream, braucht yt-dlp"),
    Seite("Niconico", "nicovideo.jp", "Videos",
          hinweis="Angemeldet; Stream — braucht yt-dlp und ffmpeg"),
    Seite("Odysee", "odysee.com", "Videos"),
    Seite("PeerTube", "joinpeertube.org", "Videos",
          hinweis="Gilt für jede PeerTube-Instanz, nicht nur diese"),
    Seite("Rumble", "rumble.com", "Videos"),
    Seite("Streamable", "streamable.com", "Videos"),
    Seite("TikTok", "tiktok.com", "Videos",
          hinweis="JS-Rendering; einzelne Beiträge gehen zuverlässiger als Profile"),
    Seite("Twitch", "twitch.tv", "Videos",
          hinweis="Nur Clips und Aufzeichnungen — Stream, braucht yt-dlp"),
    Seite("Vimeo", "vimeo.com", "Videos",
          hinweis="Stream (HLS/DASH) — braucht yt-dlp und ffmpeg"),
    Seite("YouTube", "youtube.com", "Videos",
          hinweis="Stream (DASH) — braucht yt-dlp und ffmpeg"),

    # -- Anime, Manga und Booru -------------------------------------------------
    # Booru-Seiten sind für einen Scraper das dankbarste, was es gibt: fertiges
    # HTML, volle Auflösung direkt verlinkt, kein JavaScript nötig.
    Seite("Danbooru", "danbooru.donmai.us", "Bilder", nsfw=True),
    Seite("e621", "e621.net", "Bilder, GIFs, Videos", nsfw=True),
    Seite("E-Hentai", "e-hentai.org", "Bilder", nsfw=True),
    Seite("Gelbooru", "gelbooru.com", "Bilder, GIFs", nsfw=True),
    Seite("Konachan", "konachan.com", "Bilder", nsfw=True),
    Seite("MangaDex", "mangadex.org", "Bilder",
          hinweis="JS-Rendering; die Leseansicht scannen, nicht die Übersicht"),
    Seite("nhentai", "nhentai.net", "Bilder", nsfw=True,
          hinweis="Galerieseite liefert nur Vorschauen — die Leseansicht scannen"),
    Seite("Paheal", "rule34.paheal.net", "Bilder, GIFs, Videos", nsfw=True),
    Seite("Realbooru", "realbooru.com", "Bilder, GIFs, Videos", nsfw=True),
    Seite("Rule34", "rule34.xxx", "Bilder, GIFs, Videos", nsfw=True),
    Seite("Safebooru", "safebooru.org", "Bilder, GIFs"),
    Seite("Sankaku", "chan.sankakucomplex.com", "Bilder, GIFs, Videos", nsfw=True,
          hinweis="Angemeldet, sonst bleibt der Grossteil verborgen"),
    Seite("TBIB", "tbib.org", "Bilder, GIFs", nsfw=True),
    Seite("Xbooru", "xbooru.com", "Bilder, GIFs", nsfw=True),
    Seite("Yande.re", "yande.re", "Bilder", nsfw=True),

    # -- Erwachsene ---------------------------------------------------------------
    # Die grossen Tubes schützen ihre Dateien gegen fremde Einbettung. Was in
    # der Liste steht, lässt sich trotzdem holen — nur nicht in der Vorschau
    # abspielen; dafür gibt es „Herunterladen und lokal abspielen".
    Seite("Beeg", "beeg.com", "Videos", nsfw=True),
    Seite("Eporner", "eporner.com", "Bilder, GIFs, Videos", nsfw=True),
    Seite("Erome", "erome.com", "Bilder, GIFs, Videos", nsfw=True),
    Seite("GotPorn", "gotporn.com", "Videos", nsfw=True),
    Seite("Hardgif", "hardgif.com", "GIFs, Videos", nsfw=True),
    Seite("HClips", "hclips.com", "Videos", nsfw=True),
    Seite("HQporner", "hqporner.com", "Videos", nsfw=True,
          hinweis="Stream (HLS) — braucht yt-dlp und ffmpeg"),
    Seite("ImageFap", "imagefap.com", "Bilder", nsfw=True,
          hinweis="Galerieansicht scannen, nicht die Übersicht"),
    Seite("Lobstertube", "lobstertube.com", "Videos", nsfw=True),
    Seite("Motherless", "motherless.com", "Bilder, GIFs, Videos", nsfw=True),
    Seite("Noodlemagazine", "noodlemagazine.com", "Videos", nsfw=True,
          hinweis="Stream (HLS) — braucht yt-dlp und ffmpeg"),
    Seite("Pornhub", "pornhub.com", "Videos", nsfw=True,
          hinweis="Hotlink-Schutz — „Herunterladen und lokal abspielen“"),
    Seite("PornTrex", "porntrex.com", "Videos", nsfw=True),
    Seite("RedTube", "redtube.com", "Videos", nsfw=True,
          hinweis="Hotlink-Schutz — „Herunterladen und lokal abspielen“"),
    Seite("Redgifs", "redgifs.com", "GIFs, Videos", nsfw=True,
          hinweis="Hotlink-Schutz"),
    Seite("SpankBang", "spankbang.com", "Videos", nsfw=True,
          hinweis="Stream (HLS) — braucht yt-dlp und ffmpeg"),
    Seite("SxyPrn", "sxyprn.com", "Videos", nsfw=True),
    Seite("ThisVid", "thisvid.com", "Videos", nsfw=True),
    Seite("TNAFlix", "tnaflix.com", "Videos", nsfw=True),
    Seite("Tokyo-Hot", "tokyo-hot.com", "Bilder, Videos", nsfw=True),
    Seite("Tube8", "tube8.com", "Videos", nsfw=True,
          hinweis="Hotlink-Schutz — „Herunterladen und lokal abspielen“"),
    Seite("Txxx", "txxx.com", "Videos", nsfw=True),
    Seite("Upornia", "upornia.com", "Videos", nsfw=True),
    Seite("xHamster", "xhamster.com", "Videos", nsfw=True,
          hinweis="Hotlink-Schutz — „Herunterladen und lokal abspielen“"),
    Seite("XNXX", "xnxx.com", "Videos", nsfw=True,
          hinweis="Hotlink-Schutz"),
    Seite("XVideos", "xvideos.com", "Videos", nsfw=True,
          hinweis="Hotlink-Schutz"),
    Seite("xxxdan", "xxxdan.com", "Bilder, GIFs, Videos", nsfw=True),
    Seite("YouPorn", "youporn.com", "Videos", nsfw=True,
          hinweis="Hotlink-Schutz — „Herunterladen und lokal abspielen“"),
]


def alphabetisch(seiten=None):
    """Nach Anfangsbuchstaben gruppiert: [(buchstabe, [Seite, …]), …].

    Ziffern und Sonderzeichen laufen unter „#" — sonst stünde „9GAG" unter
    einer eigenen Überschrift zwischen den Buchstaben.
    """
    gruppen = {}
    for seite in sorted(seiten if seiten is not None else SEITEN,
                        key=lambda s: s.name.lower()):
        erster = seite.name[0].upper() if seite.name else "#"
        if not erster.isalpha():
            erster = "#"
        gruppen.setdefault(erster, []).append(seite)
    return [(b, gruppen[b]) for b in sorted(gruppen, key=lambda b: (b != "#", b))]


def suchen(text, nsfw_zeigen=True, seiten=None):
    """Seiten, die zur Suche passen — Name, Domain, Medien und Hinweis zählen.

    Der Hinweis zählt mit, seit die Liste dreistellig ist: „stream", „yt-dlp"
    oder „angemeldet" sind mit hundert Einträgen die nützlichere Frage als ein
    Name, den man ohnehin schon kennt. Wer nach einem Namen sucht, findet ihn
    weiterhin — der breitere Fang nimmt nichts weg.
    """
    treffer = [s for s in (seiten if seiten is not None else SEITEN)
               if nsfw_zeigen or not s.nsfw]
    text = (text or "").strip().lower()
    if not text:
        return treffer
    # Wer „https://www.reddit.com/r/…" einfügt, meint reddit.com. Nur bei einer
    # eingefügten Adresse abschneiden: „bing.com/images" ist ein Suchbegriff,
    # und der soll seinen Pfad behalten.
    adresse = text.startswith(("https://", "http://", "www."))
    for vorsatz in ("https://", "http://", "www."):
        if text.startswith(vorsatz):
            text = text[len(vorsatz):]
    if adresse:
        text = text.split("/")[0] or text
    return [s for s in treffer
            if text in s.name.lower() or text in s.domain.lower()
            or text in s.medien.lower() or text in s.hinweis.lower()]


def kennzahlen():
    nsfw = sum(1 for s in SEITEN if s.nsfw)
    return {"gesamt": len(SEITEN), "nsfw": nsfw, "sfw": len(SEITEN) - nsfw}
