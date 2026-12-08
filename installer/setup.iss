; Inno-Setup-Skript für Reuse
; Erzeugt aus dem PyInstaller-Ordner ein einzelnes Setup zum Weitergeben.
; Übersetzen mit:  ISCC.exe installer\setup.iss
; (oder einfach installer\build.ps1 laufen lassen — das macht beides)

#define AppName        "Reuse"
#define AppVersion     "1.1.0"
#define AppPublisher   "Reuse"
#define AppExe         "Reuse.exe"

[Setup]
AppId={{8E4C1A62-2F3B-4E27-9C31-6D5A0F7B41C9}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppComments=Media scraper, lead research and built-in browser
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
OutputDir=Output
OutputBaseFilename=Reuse-Setup-{#AppVersion}
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; ZIP-Archive entpacken (yt-dlp, ffmpeg) braucht die volle Fassung.
ArchiveExtraction=full

; --- Die Seiten des Assistenten -------------------------------------------
; Willkommen -> Lizenz -> Zielordner -> Zusatzaufgaben -> Zusammenfassung
; -> Fortschritt -> Fertig.  WizardStyle=modern blendet die Willkommensseite
; sonst aus; hier ist sie ausdrücklich erwünscht.
DisableWelcomePage=no
ShowLanguageDialog=no
LicenseFile=LICENSE.txt
DisableDirPage=no
DisableReadyPage=no
DisableFinishedPage=no
; Startmenü-Ordner nicht extra abfragen — eine Frage weniger.
DisableProgramGroupPage=yes

; Rund 600 MB entpackt. Ohne Angabe schätzt Windows das falsch.
ExtraDiskSpaceRequired=0
DirExistsWarning=auto

; „Nur für mich" oder „für alle Benutzer" fragt Inno selbst, bevor das
; Assistenten-Fenster überhaupt existiert — und das ist kein Schönheitsfehler,
; sondern der einzige Zeitpunkt, an dem Windows die Entscheidung zulässt:
; ob ein Vorgang erhöhte Rechte bekommt, steht beim Start fest und kann
; nachträglich nicht geändert werden.
;
; Ein Versuch, das aus einer eigenen Assistenten-Seite heraus per Neustart zu
; lösen, scheitert reproduzierbar mit Fehler 5 (Zugriff verweigert).
;
; Nebeneffekt, der vorher fehlte: startet jemand das Setup per Rechtsklick als
; Administrator, erkennt Inno das und überspringt die Frage.
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog commandline

; Eigenschaften der Setup-Datei selbst (Rechtsklick -> Eigenschaften)
VersionInfoVersion={#AppVersion}.0
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Setup
VersionInfoProductName={#AppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

; Nur Englisch — wie die App selbst.

; Die beiden Helfer sind freiwillig; der Assistent lädt sie standardmässig mit.
; Gebraucht werden sie nur für Videos, die als Stream ausgeliefert werden —
; Bilder und GIFs kommen ohne aus. Wer sie hier weglässt, bekommt sie im
; Programm angeboten, sobald sie zum ersten Mal nötig sind, und findet sie
; jederzeit unter Einstellungen → Helfer.
[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "ytdlp"; Description: "yt-dlp  (download ~24 MB) — videos from streaming sites"; GroupDescription: "Download optional helpers (can also be added later under Settings → Helpers):"
Name: "ffmpeg"; Description: "ffmpeg  (download ~140 MB) — merges streams, video thumbnails"; GroupDescription: "Download optional helpers (can also be added later under Settings → Helpers):"

[InstallDelete]
; Bis Version 1.0.0 hiess die App „Web Scraper Studio" und die Exe
; WebScraperStudio.exe. Die AppId ist dieselbe geblieben, ein Update landet
; also im alten Ordner — die alte Exe muss dort weg, sonst bleibt ein zweiter,
; nach dem Update kaputter Starteintrag liegen.
Type: files; Name: "{app}\WebScraperStudio.exe"

[Files]
Source: "..\dist\Reuse\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Nutzungsbedingungen zum Nachlesen mitinstallieren
Source: "LICENSE.txt"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Die Helfer schon — anders als Einstellungen und Verlauf sind sie kein
; Besitz des Nutzers, sondern zwei zugekaufte Werkzeuge, und sie belegen
; zusammen bis zu 236 MB. Sie beim Deinstallieren liegenzulassen wäre eine
; unangenehme Überraschung. Neu geholt sind sie in Sekunden.
Type: filesandordirs; Name: "{localappdata}\{#AppName}\helfer"

; Hinweis: Einstellungen (%LOCALAPPDATA%\Reuse) und Browserprofil
; (%USERPROFILE%\.reuse) bleiben beim Deinstallieren absichtlich
; stehen, damit ein Update keine Logins und keinen Verlauf wegwirft. Wer alles
; loswerden will, löscht die beiden Ordner von Hand.

; --- Helfer herunterladen ----------------------------------------------------
; Statt yt-dlp und ffmpeg ins Setup zu packen (das wären ~170 MB mehr für alle,
; auch für die, die sie nie brauchen), lädt der Assistent sie nach dem Klick
; auf „Install" frisch von ihren offiziellen Quellen — dieselben Adressen, die
; auch core/helfer.py benutzt. Scheitert ein Download, geht die Installation
; trotzdem weiter: die App bietet den Helfer später selbst an.
[Code]
var
  DownloadPage: TDownloadWizardPage;
  HatYtdlp, HatFfmpeg: Boolean;

function OnDownloadProgress(const Url, FileName: String; const Progress, ProgressMax: Int64): Boolean;
begin
  Result := True;
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage('Downloading helpers',
    'Fetching the optional helpers from their official sources …', @OnDownloadProgress);
  DownloadPage.ShowBaseNameInsteadOfUrl := True;
end;

function Holen(const Url, Datei, Name: String): Boolean;
begin
  DownloadPage.Clear;
  DownloadPage.Add(Url, Datei, '');
  try
    DownloadPage.Download;
    Result := True;
  except
    Result := False;
    Log('Download of ' + Name + ' failed: ' + GetExceptionMessage);
    if not DownloadPage.AbortedByUser then
      SuppressibleMsgBox(Name + ' could not be downloaded:' + #13#10 + GetExceptionMessage + #13#10#13#10 +
        'Reuse will be installed without it. You can add it later under Settings → Helpers.',
        mbInformation, MB_OK, IDOK);
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpReady) and (WizardIsTaskSelected('ytdlp') or WizardIsTaskSelected('ffmpeg')) then
  begin
    DownloadPage.Show;
    try
      if WizardIsTaskSelected('ytdlp') then
        HatYtdlp := Holen('https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_win.zip',
                          'yt-dlp_win.zip', 'yt-dlp');
      if WizardIsTaskSelected('ffmpeg') then
        HatFfmpeg := Holen('https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-lgpl.zip',
                           'ffmpeg.zip', 'ffmpeg');
    finally
      DownloadPage.Hide;
    end;
  end;
end;

{ ffmpeg liegt im Archiv in einem Unterordner, dessen Name sich ändern kann:
  den ersten Ordner suchen, der bin\ffmpeg.exe enthält. }
function FfmpegBin(const Wurzel: String): String;
var
  Fund: TFindRec;
begin
  Result := '';
  if FindFirst(Wurzel + '\*', Fund) then
  try
    repeat
      if (Fund.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0) and (Fund.Name <> '.') and (Fund.Name <> '..')
         and FileExists(Wurzel + '\' + Fund.Name + '\bin\ffmpeg.exe') then
      begin
        Result := Wurzel + '\' + Fund.Name;
        Exit;
      end;
    until not FindNext(Fund);
  finally
    FindClose(Fund);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Helfer, Tmp, Quelle: String;
begin
  if CurStep <> ssPostInstall then Exit;
  Helfer := ExpandConstant('{localappdata}\{#AppName}\helfer');
  Tmp := ExpandConstant('{tmp}');
  ForceDirectories(Helfer);

  if HatYtdlp then
  try
    DelTree(Helfer + '\yt-dlp', True, True, True);
    ExtractArchive(Tmp + '\yt-dlp_win.zip', Helfer + '\yt-dlp', '', True, nil);
    if not FileExists(Helfer + '\yt-dlp\yt-dlp.exe') then
      Log('yt-dlp: yt-dlp.exe missing after extraction');
  except
    Log('yt-dlp extraction failed: ' + GetExceptionMessage);
  end;

  if HatFfmpeg then
  try
    ExtractArchive(Tmp + '\ffmpeg.zip', Tmp + '\ffmpeg', '', True, nil);
    Quelle := FfmpegBin(Tmp + '\ffmpeg');
    if Quelle = '' then
      Log('ffmpeg: bin\ffmpeg.exe not found in archive')
    else
    begin
      FileCopy(Quelle + '\bin\ffmpeg.exe', Helfer + '\ffmpeg.exe', False);
      FileCopy(Quelle + '\bin\ffprobe.exe', Helfer + '\ffprobe.exe', False);
      FileCopy(Quelle + '\LICENSE.txt', Helfer + '\ffmpeg-LICENSE.txt', False);
    end;
  except
    Log('ffmpeg extraction failed: ' + GetExceptionMessage);
  end;
end;
