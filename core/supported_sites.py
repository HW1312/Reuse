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
    Seite("500px", "500px.com", "Images",
          hinweis="Turn on JS rendering"),
    Seite("Burst", "burst.shopify.com", "Images"),
    Seite("Flickr", "flickr.com", "Images",
          hinweis="Turn on JS rendering"),
    Seite("Openverse", "openverse.org", "Images, Audio",
          hinweis="Turn on JS rendering"),
    Seite("Pexels", "pexels.com", "Images, Videos",
          hinweis="Turn on JS rendering"),
    Seite("Pixabay", "pixabay.com", "Images, Videos",
          hinweis="Turn on JS rendering"),
    Seite("SmugMug", "smugmug.com", "Images",
          hinweis="Turn on JS rendering"),
    Seite("StockSnap", "stocksnap.io", "Images"),
    Seite("Unsplash", "unsplash.com", "Images"),
    # Bezahlarchive stehen bewusst mit dabei: dass dort nur Vorschauen mit
    # Wasserzeichen liegen, ist genau die Auskunft, die man vorher braucht.
    Seite("Getty Images", "gettyimages.com", "Images",
          hinweis="Watermarked previews only"),
    Seite("Shutterstock", "shutterstock.com", "Images, Videos",
          hinweis="Watermarked previews only"),

    # -- Kunst und Illustration -------------------------------------------
    Seite("ArtStation", "artstation.com", "Images",
          hinweis="Turn on JS rendering"),
    Seite("Behance", "behance.net", "Images",
          hinweis="Turn on JS rendering"),
    Seite("DeviantArt", "deviantart.com", "Images",
          hinweis="Turn on JS rendering"),
    Seite("Dribbble", "dribbble.com", "Images, GIFs",
          hinweis="Turn on JS rendering"),
    Seite("FurAffinity", "furaffinity.net", "Images",
          hinweis="Signed in, otherwise most of it stays hidden"),
    Seite("Inkbunny", "inkbunny.net", "Images", nsfw=True,
          hinweis="Signed in"),
    Seite("Newgrounds", "newgrounds.com", "Images, Videos"),
    Seite("Pixiv", "pixiv.net", "Images, GIFs",
          hinweis="Signed in; turn on JS rendering"),
    Seite("Toyhouse", "toyhou.se", "Images"),
    Seite("Weasyl", "weasyl.com", "Images"),

    # -- Hintergrundbilder -------------------------------------------------
    Seite("Alphacoders", "wall.alphacoders.com", "Images"),
    Seite("Wallhaven", "wallhaven.cc", "Images",
          hinweis="Thumbnails are resolved to full resolution"),
    Seite("WallpaperCave", "wallpapercave.com", "Images"),
    Seite("WallpaperFlare", "wallpaperflare.com", "Images"),
    Seite("Zerochan", "zerochan.net", "Images"),

    # -- Bildablagen und Dateihoster ---------------------------------------
    Seite("Catbox", "catbox.moe", "Images, GIFs, Videos"),
    Seite("Gofile", "gofile.io", "Images, Videos",
          hinweis="Turn on JS rendering, the file list loads later"),
    Seite("Gyazo", "gyazo.com", "Images, GIFs"),
    Seite("ImageBam", "imagebam.com", "Images", nsfw=True,
          hinweis="Scan the gallery view, not the overview"),
    Seite("ImageVenue", "imagevenue.com", "Images", nsfw=True),
    Seite("ImgBB", "ibb.co", "Images, GIFs"),
    Seite("ImgBox", "imgbox.com", "Images"),
    Seite("Imgur", "imgur.com", "Images, GIFs, Videos"),
    Seite("Pixhost", "pixhost.to", "Images", nsfw=True),
    Seite("Postimages", "postimg.cc", "Images, GIFs"),

    # -- Suchmaschinen ------------------------------------------------------
    # Alle vier liefern auf der Trefferseite nur Vorschauen; die volle Datei
    # liegt auf der Quellseite. Der Scraper löst auf, was er auflösen kann.
    Seite("Bing Images", "bing.com/images", "Images",
          hinweis="JS rendering and several scroll rounds"),
    Seite("DuckDuckGo Images", "duckduckgo.com", "Images",
          hinweis="JS rendering and several scroll rounds"),
    Seite("Google Images", "google.com/imghp", "Images",
          hinweis="JS rendering; the results page only provides previews"),
    Seite("Yandex Images", "yandex.com/images", "Images",
          hinweis="JS rendering; the results page only provides previews"),

    # -- Communities und Foren ---------------------------------------------
    Seite("4chan", "boards.4chan.org", "Images, GIFs, Videos",
          hinweis="Thread pages deliver everything at once, no rendering needed"),
    Seite("9GAG", "9gag.com", "Images, GIFs, Videos",
          hinweis="Turn on JS rendering, the feed loads more as you go"),
    Seite("iFunny", "ifunny.co", "Images, GIFs, Videos",
          hinweis="Turn on JS rendering"),
    Seite("Lemmy", "lemmy.world", "Images, GIFs, Videos",
          hinweis="Applies to every Lemmy instance, not just this one"),
    Seite("Reddit", "reddit.com", "Images, GIFs, Videos",
          hinweis="the old view (old.reddit.com) delivers more at once"),
    Seite("Tumblr", "tumblr.com", "Images, GIFs, Videos"),

    # -- Soziale Netze -------------------------------------------------------
    # Bewusst mit deutlichem Hinweis statt gar nicht: dass es nicht ohne
    # Anmeldung geht, ist eine Auskunft — „steht nicht auf der Liste" wäre
    # keine, und man probierte es doch.
    Seite("Bluesky", "bsky.app", "Images, Videos",
          hinweis="JS rendering; public profiles work without signing in"),
    Seite("Facebook", "facebook.com", "Images, Videos",
          hinweis="Signed in only — sign in with the built-in browser, then scan"),
    Seite("Instagram", "instagram.com", "Images, Videos",
          hinweis="Signed in only — sign in with the built-in browser, then scan"),
    Seite("Mastodon", "mastodon.social", "Images, GIFs, Videos",
          hinweis="Applies to every Mastodon instance, not just this one"),
    Seite("Telegram", "t.me", "Images, Videos",
          hinweis="Public channels in preview view only (t.me/s/…)"),
    Seite("Threads", "threads.net", "Images, Videos",
          hinweis="JS rendering; signed in delivers much more"),
    Seite("VK", "vk.com", "Images, Videos",
          hinweis="JS rendering; signed in delivers much more"),
    Seite("Weibo", "weibo.com", "Images, Videos",
          hinweis="Signed in only"),
    Seite("X (Twitter)", "x.com", "Images, GIFs, Videos",
          hinweis="Signed in only; GIFs arrive as MP4"),

    # -- Wikis und Nachschlagewerke -----------------------------------------
    Seite("Fandom", "fandom.com", "Images, Videos",
          hinweis="Preview sizes are resolved to the original"),
    Seite("Wikimedia Commons", "commons.wikimedia.org", "Images, Videos"),
    Seite("Wikipedia", "wikipedia.org", "Images",
          hinweis="Applies to all language editions"),

    # -- GIFs und Meme --------------------------------------------------------
    Seite("Giphy", "giphy.com", "GIFs, Videos",
          hinweis="Delivers MP4 instead of GIF — ends up under the video filter"),
    Seite("Imgflip", "imgflip.com", "Images, GIFs"),
    Seite("Know Your Meme", "knowyourmeme.com", "Images, GIFs, Videos"),
    Seite("Tenor", "tenor.com", "GIFs, Videos",
          hinweis="JS rendering; delivers MP4 instead of GIF"),

    # -- Video -----------------------------------------------------------------
    # Fast alles hier kommt als Stream in Bruchstücken. Ohne yt-dlp und ffmpeg
    # bleibt davon nichts Abspielbares übrig — die beiden holt die App auf
    # Nachfrage (Einstellungen → Helfer).
    Seite("Archive.org", "archive.org", "Images, Videos, Audio"),
    Seite("Bilibili", "bilibili.com", "Videos",
          hinweis="Stream (DASH) — needs yt-dlp and ffmpeg"),
    Seite("BitChute", "bitchute.com", "Videos"),
    Seite("Dailymotion", "dailymotion.com", "Videos",
          hinweis="Stream (HLS) — needs yt-dlp and ffmpeg"),
    Seite("Kick", "kick.com", "Videos",
          hinweis="Recordings and clips only — stream, needs yt-dlp"),
    Seite("Niconico", "nicovideo.jp", "Videos",
          hinweis="Signed in; stream — needs yt-dlp and ffmpeg"),
    Seite("Odysee", "odysee.com", "Videos"),
    Seite("PeerTube", "joinpeertube.org", "Videos",
          hinweis="Applies to every PeerTube instance, not just this one"),
    Seite("Rumble", "rumble.com", "Videos"),
    Seite("Streamable", "streamable.com", "Videos"),
    Seite("TikTok", "tiktok.com", "Videos",
          hinweis="JS rendering; single posts work more reliably than profiles"),
    Seite("Twitch", "twitch.tv", "Videos",
          hinweis="Clips and recordings only — stream, needs yt-dlp"),
    Seite("Vimeo", "vimeo.com", "Videos",
          hinweis="Stream (HLS/DASH) — needs yt-dlp and ffmpeg"),
    Seite("YouTube", "youtube.com", "Videos",
          hinweis="Stream (DASH) — needs yt-dlp and ffmpeg"),

    # -- Anime, Manga und Booru -------------------------------------------------
    # Booru-Seiten sind für einen Scraper das dankbarste, was es gibt: fertiges
    # HTML, volle Auflösung direkt verlinkt, kein JavaScript nötig.
    Seite("Danbooru", "danbooru.donmai.us", "Images", nsfw=True),
    Seite("e621", "e621.net", "Images, GIFs, Videos", nsfw=True),
    Seite("E-Hentai", "e-hentai.org", "Images", nsfw=True),
    Seite("Gelbooru", "gelbooru.com", "Images, GIFs", nsfw=True),
    Seite("Konachan", "konachan.com", "Images", nsfw=True),
    Seite("MangaDex", "mangadex.org", "Images",
          hinweis="JS rendering; scan the reader view, not the overview"),
    Seite("nhentai", "nhentai.net", "Images", nsfw=True,
          hinweis="The gallery page only provides previews — scan the reader view"),
    Seite("Paheal", "rule34.paheal.net", "Images, GIFs, Videos", nsfw=True),
    Seite("Realbooru", "realbooru.com", "Images, GIFs, Videos", nsfw=True),
    Seite("Rule34", "rule34.xxx", "Images, GIFs, Videos", nsfw=True),
    Seite("Safebooru", "safebooru.org", "Images, GIFs"),
    Seite("Sankaku", "chan.sankakucomplex.com", "Images, GIFs, Videos", nsfw=True,
          hinweis="Signed in, otherwise most of it stays hidden"),
    Seite("TBIB", "tbib.org", "Images, GIFs", nsfw=True),
    Seite("Xbooru", "xbooru.com", "Images, GIFs", nsfw=True),
    Seite("Yande.re", "yande.re", "Images", nsfw=True),

    # -- Erwachsene ---------------------------------------------------------------
    # Die grossen Tubes schützen ihre Dateien gegen fremde Einbettung. Was in
    # der Liste steht, lässt sich trotzdem holen — nur nicht in der Vorschau
    # abspielen; dafür gibt es „Herunterladen und lokal abspielen".
    Seite("Beeg", "beeg.com", "Videos", nsfw=True),
    Seite("Eporner", "eporner.com", "Images, GIFs, Videos", nsfw=True),
    Seite("Erome", "erome.com", "Images, GIFs, Videos", nsfw=True),
    Seite("GotPorn", "gotporn.com", "Videos", nsfw=True),
    Seite("Hardgif", "hardgif.com", "GIFs, Videos", nsfw=True),
    Seite("HClips", "hclips.com", "Videos", nsfw=True),
    Seite("HQporner", "hqporner.com", "Videos", nsfw=True,
          hinweis="Stream (HLS) — needs yt-dlp and ffmpeg"),
    Seite("ImageFap", "imagefap.com", "Images", nsfw=True,
          hinweis="Scan the gallery view, not the overview"),
    Seite("Lobstertube", "lobstertube.com", "Videos", nsfw=True),
    Seite("Motherless", "motherless.com", "Images, GIFs, Videos", nsfw=True),
    Seite("Noodlemagazine", "noodlemagazine.com", "Videos", nsfw=True,
          hinweis="Stream (HLS) — needs yt-dlp and ffmpeg"),
    Seite("Pornhub", "pornhub.com", "Videos", nsfw=True,
          hinweis="Hotlink protection — “Download and play locally”"),
    Seite("PornTrex", "porntrex.com", "Videos", nsfw=True),
    Seite("RedTube", "redtube.com", "Videos", nsfw=True,
          hinweis="Hotlink protection — “Download and play locally”"),
    Seite("Redgifs", "redgifs.com", "GIFs, Videos", nsfw=True,
          hinweis="Hotlink protection"),
    Seite("SpankBang", "spankbang.com", "Videos", nsfw=True,
          hinweis="Stream (HLS) — needs yt-dlp and ffmpeg"),
    Seite("SxyPrn", "sxyprn.com", "Videos", nsfw=True),
    Seite("ThisVid", "thisvid.com", "Videos", nsfw=True),
    Seite("TNAFlix", "tnaflix.com", "Videos", nsfw=True),
    Seite("Tokyo-Hot", "tokyo-hot.com", "Images, Videos", nsfw=True),
    Seite("Tube8", "tube8.com", "Videos", nsfw=True,
          hinweis="Hotlink protection — “Download and play locally”"),
    Seite("Txxx", "txxx.com", "Videos", nsfw=True),
    Seite("Upornia", "upornia.com", "Videos", nsfw=True),
    Seite("xHamster", "xhamster.com", "Videos", nsfw=True,
          hinweis="Hotlink protection — “Download and play locally”"),
    Seite("XNXX", "xnxx.com", "Videos", nsfw=True,
          hinweis="Hotlink protection"),
    Seite("XVideos", "xvideos.com", "Videos", nsfw=True,
          hinweis="Hotlink protection"),
    Seite("xxxdan", "xxxdan.com", "Images, GIFs, Videos", nsfw=True),
    Seite("YouPorn", "youporn.com", "Videos", nsfw=True,
          hinweis="Hotlink protection — “Download and play locally”"),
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
