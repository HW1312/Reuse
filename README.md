<div align="center">

<img src="docs/logo.png" width="96" alt="Reuse logo">

# Reuse

**Find, preview and download media from any website — plus business lead research and a full browser, in one desktop app.**

[![License: MIT](https://img.shields.io/badge/license-MIT-4c8dff.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.11%2B-3776ab.svg?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/platform-Windows-0078d6.svg?logo=windows&logoColor=white)
![Qt](https://img.shields.io/badge/UI-PySide6%20%2B%20QtWebEngine-41cd52.svg?logo=qt&logoColor=white)

[Website](https://reuse-xi.vercel.app/) · [Getting started](#getting-started) · [Features](#features) · [Contributing](#contributing)

<img src="docs/screenshots/media-tiles.png" width="880" alt="Reuse — tile view with previews">

</div>

---

## Why Reuse?

Most download tools stop at what's in the page source. Reuse renders pages like a real browser, follows players, embeds and streams, and shows you **everything it found** — with previews, resolutions and sizes — before a single byte is downloaded. Pick what you want, and it downloads at full line speed.

## Features

### 🖼️ Media scanner
- **Finds images, GIFs and videos** in HTML, JSON, lazy-loaded galleries, `<iframe>` players and network traffic
- **JavaScript rendering** with headless Chrome, auto-scroll and "load more" handling
- **Crawls sub-pages** to any depth, with smart de-duplication of URLs
- **Best quality only** — collapses size variants and keeps the largest file
- **Bot-protection aware** — detects Cloudflare & co. and retries in a real browser when needed
- **List and tile view** with thumbnails (video stills via ffmpeg), resolution & size filters
- **URL history** — see which pages you scanned and what you downloaded from them

### ⬇️ Downloader
- **Segmented downloads** — large files load over several connections (3× faster on per-connection throttled servers)
- **Smallest files first**, resume after interruption, cancel single files
- **HLS/DASH streams** via yt-dlp with parallel fragments
- **Duplicate detection** by content hash — the same file is never stored twice

### 🧭 Built-in browser
- Chromium-based browser with tabs, history, downloads and per-site proxy routing
- Ad & tracker blocker, userscript support
- Send any page to the scanner with one click

### 📇 Lead research
- Find businesses by industry and location (CH, DE, AT presets, OpenStreetMap, optional Google Places)
- Enriches results from company websites (email, phone, socials) and scores them
- Search history with "only new companies"

### 🔌 More
- **MCP server** — let Claude Code and other MCP clients use the app's browser and scanner
- **Proxy pool** with rotation and health checks
- Dark and light theme

## Screenshots

<table>
<tr>
<td width="50%"><img src="docs/screenshots/media-list.png" alt="List view"><p align="center"><sub>List view with preview, size of the selection and sorting</sub></p></td>
<td width="50%"><img src="docs/screenshots/downloads.png" alt="Download window"><p align="center"><sub>Download window — per-file progress, cancel and retry</sub></p></td>
</tr>
</table>

## Getting started

### Run from source

```bash
git clone https://github.com/HW1312/Reuse.git
cd Reuse
pip install -r requirements.txt
python main.py
```

**Optional helpers** — the app works without them and offers to fetch them when needed:

| Helper | Used for |
| --- | --- |
| Google Chrome | JavaScript rendering of dynamic pages |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Streams and video pages |
| [ffmpeg](https://ffmpeg.org/) | Merging streams, video thumbnails |
| [curl_cffi](https://github.com/lexiforest/curl_cffi) | Browser-like HTTP fingerprint (in `requirements.txt`) |

### Build a Windows installer

```powershell
pip install -r requirements-build.txt
winget install JRSoftware.InnoSetup
.\installer\build.ps1
```

The result is a single `Reuse-Setup-x.y.z.exe` that bundles Python, Qt and Chromium — no admin rights or prior installs needed. See [installer/README.md](installer/README.md).

## Usage

1. Paste a URL on the **Media** page and press **Scan**.
2. Filter by type or resolution, switch between list and tiles, preview anything.
3. Select what you want — click tiles, or hold <kbd>Shift</kbd> and drag across them.
4. Press **Download**.

| Shortcut | Action |
| --- | --- |
| <kbd>Ctrl</kbd>+<kbd>1</kbd> … <kbd>4</kbd> | Media · Leads · Browser · MCP |
| <kbd>Ctrl</kbd>+<kbd>,</kbd> | Settings |
| <kbd>Ctrl</kbd>+<kbd>B</kbd> | Collapse sidebar |
| <kbd>Ctrl</kbd>+<kbd>P</kbd> | Proxy window |
| <kbd>Space</kbd> | Toggle selected rows |

## Project structure

```
main.py          Entry point
core/            Scraping, downloading, caches, proxies — no UI code
ui/              PySide6 interface: pages, browser, windows, theme
extensions/      Bundled userscripts for the built-in browser
installer/       PyInstaller spec and Inno Setup script
```

Settings and caches are written next to the project when run from source, or to `%LOCALAPPDATA%\Reuse` when installed. None of them are part of this repository.

## Notes

- The user interface and code comments are currently in **German**. Translations are welcome.
- Windows is the primary platform; other systems may work from source but are untested.

## Responsible use

Reuse is a tool. Respect the terms of service of the sites you use it on, copyright, and the privacy of others. Only download content you are allowed to download.

## Contributing

Issues and pull requests are welcome. Please describe what you changed and how you tested it.

## License

[MIT](LICENSE) © HW1312
