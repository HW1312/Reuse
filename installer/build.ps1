# Baut Reuse zu einem weitergebbaren Setup.
#
# Diese Datei ist UTF-8 MIT BOM gespeichert. Ohne BOM liest Windows
# PowerShell 5.1 sie als ANSI, und die Umlaute zerlegen den Parser.
#
#   .\installer\build.ps1              vollständig (Programm + Setup)
#   .\installer\build.ps1 -SkipSetup   nur den Programmordner
#   .\installer\build.ps1 -Clean       vorher build/ und dist/ wegräumen
#
# Ergebnis:
#   dist\Reuse\                      lauffähiger Ordner (zum Testen)
#   installer\Output\...Setup...exe  das, was der Kollege bekommt

[CmdletBinding()]
param(
    [switch]$SkipSetup,
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Schritt($text) { Write-Host "`n=== $text ===" -ForegroundColor Cyan }
function Hinweis($text) { Write-Host "  $text" -ForegroundColor DarkGray }

# --- 1. Python prüfen -------------------------------------------------------
Schritt "Python prüfen"
$py = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $py) { throw "Python nicht gefunden. Von python.org installieren und 'Add to PATH' anhaken." }
$version = & python -c "import sys; print('%d.%d' % sys.version_info[:2])"
Hinweis "Python $version — $($py.Source)"

# --- 2. Abhängigkeiten ------------------------------------------------------
Schritt "Abhängigkeiten installieren"
& python -m pip install --disable-pip-version-check -q -r requirements.txt
& python -m pip install --disable-pip-version-check -q -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw "pip ist fehlgeschlagen." }
Hinweis "Laufzeit- und Build-Pakete sind aktuell"

# --- 3. Aufräumen -----------------------------------------------------------
if ($Clean) {
    Schritt "Aufräumen"
    foreach ($dir in @("build", "dist", "installer\Output")) {
        if (Test-Path $dir) { Remove-Item $dir -Recurse -Force; Hinweis "entfernt: $dir" }
    }
}

# --- 4. Symbol --------------------------------------------------------------
Schritt "Programmsymbol erzeugen"
& python installer\make_icon.py
if ($LASTEXITCODE -ne 0) { throw "Symbol konnte nicht erzeugt werden." }

# --- 5. Programm packen -----------------------------------------------------
Schritt "Programm packen (PyInstaller)"
Hinweis "Das dauert einige Minuten und braucht rund 1 GB Platz."
& python -m PyInstaller --noconfirm --clean installer\reuse.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller ist fehlgeschlagen." }

$exe = "dist\Reuse\Reuse.exe"
if (-not (Test-Path $exe)) { throw "Erwartete Datei fehlt: $exe" }
$groesse = [math]::Round(((Get-ChildItem dist\Reuse -Recurse |
            Measure-Object -Property Length -Sum).Sum / 1MB), 0)
Hinweis "Fertig: dist\Reuse  ($groesse MB)"

# QtWebEngine ohne seinen Hilfsprozess startet nicht — hier lieber jetzt merken
# als beim Kollegen.
$helfer = Get-ChildItem dist\Reuse -Recurse -Filter QtWebEngineProcess.exe -ErrorAction SilentlyContinue
if (-not $helfer) { throw "QtWebEngineProcess.exe fehlt im Build — der Browser würde nicht starten." }
Hinweis "QtWebEngineProcess.exe ist dabei"

if ($SkipSetup) {
    Write-Host "`nFertig (ohne Setup). Zum Testen: $exe" -ForegroundColor Green
    exit 0
}

# --- 6. Setup bauen ---------------------------------------------------------
Schritt "Setup bauen (Inno Setup)"
$iscc = $null
foreach ($kandidat in @(
        # winget installiert ohne Adminrechte hierhin — zuerst nachsehen
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 5\ISCC.exe")) {
    if (Test-Path $kandidat) { $iscc = $kandidat; break }
}
if (-not $iscc) {
    # Kein "?." hier — das kennt Windows PowerShell 5.1 nicht.
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { $iscc = $cmd.Source }
}

if (-not $iscc) {
    Write-Host "`nInno Setup ist nicht installiert." -ForegroundColor Yellow
    Write-Host "  Installieren mit:  winget install JRSoftware.InnoSetup" -ForegroundColor Yellow
    Write-Host "  Danach dieses Skript erneut starten." -ForegroundColor Yellow
    Write-Host "`nDer Programmordner steht bereits bereit: dist\Reuse" -ForegroundColor Green
    exit 0
}

Hinweis $iscc
& $iscc installer\setup.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup ist fehlgeschlagen." }

$setup = Get-ChildItem installer\Output\*.exe | Sort-Object LastWriteTime | Select-Object -Last 1
$mb = [math]::Round($setup.Length / 1MB, 0)
Write-Host "`nFertig: $($setup.FullName)  ($mb MB)" -ForegroundColor Green
Write-Host "Diese eine Datei genügt — der Kollege braucht kein Python und kein Qt." -ForegroundColor Green
