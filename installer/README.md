# Building the Windows installer

Goal: **one `.exe`** that anyone can double-click — no Python, Qt or anything else to install first. Python, Qt and Chromium are bundled.

## One-time setup

```powershell
winget install JRSoftware.InnoSetup
```

You need Inno Setup 6.3+ and Python 3.11–3.14 on the **build** machine only.

## Build

```powershell
.\installer\build.ps1
```

The script:

1. checks Python
2. installs `requirements.txt` and `requirements-build.txt`
3. generates `app.ico`
4. bundles the app into `dist\Reuse\` with PyInstaller
5. verifies `QtWebEngineProcess.exe` is included (the built-in browser needs it)
6. builds `installer\Output\Reuse-Setup-<version>.exe` with Inno Setup

Expect a few minutes and about 1 GB of free space during the build.

| Switch | Effect |
| --- | --- |
| `-SkipSetup` | build the program folder only, no installer |
| `-Clean` | empty `build\`, `dist\` and `installer\Output\` first |

## Output

```
dist\Reuse\                           run Reuse.exe to test locally
installer\Output\Reuse-Setup-*.exe    the file you distribute
```

- **Per-user install** (default) goes to `%LOCALAPPDATA%\Programs\Reuse` and needs no admin rights.
- **All-users install** goes to `C:\Program Files\Reuse` and asks for elevation.
- The unpacked app is about 585 MB, the installer about 200–250 MB — almost all of it is Chromium.
- Chrome itself is **not** bundled. Without it, JavaScript rendering falls back to plain HTTP; everything else works.

## Where the app writes

| | From source | Installed |
| --- | --- | --- |
| `config.json`, `extensions\` | next to the project | `%LOCALAPPDATA%\Reuse\` |
| History, downloads, Chromium profile | `%USERPROFILE%\.reuse\` | same |

Uninstalling keeps settings and the browser profile on purpose, so updates don't lose logins.

## Releasing a new version

Change `AppVersion` in [setup.iss](setup.iss). Do **not** change `AppId` — Windows uses it to recognize updates.

## Troubleshooting

- **`QtWebEngineProcess.exe` missing** — update PyInstaller (`pip install -U pyinstaller`) and build with `-Clean`.
- **App doesn't start** — the error is written to `%LOCALAPPDATA%\Reuse\startfehler.log`. For more detail, set `console=True` in [reuse.spec](reuse.spec) and run the exe from a terminal.
- **"Windows protected your PC"** — the installer is unsigned. Click *More info → Run anyway*. Only a code-signing certificate removes this.
- **Antivirus warning** — PyInstaller bundles are a common false positive; code signing helps here too.
