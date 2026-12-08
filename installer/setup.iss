; Inno-Setup-Skript für Reuse
; Erzeugt aus dem PyInstaller-Ordner ein einzelnes Setup zum Weitergeben.
; Übersetzen mit:  ISCC.exe installer\setup.iss
; (oder einfach installer\build.ps1 laufen lassen — das macht beides)

#define AppName        "Reuse"
#define AppVersion     "1.0.0"
#define AppPublisher   "Reuse"
#define AppExe         "Reuse.exe"

[Setup]
AppId={{8E4C1A62-2F3B-4E27-9C31-6D5A0F7B41C9}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppComments=Medien-Scraper, Lead-Recherche und eingebauter Browser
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

; --- Die Seiten des Assistenten -------------------------------------------
; Willkommen -> Lizenz -> Zielordner -> Zusatzaufgaben -> Zusammenfassung
; -> Fortschritt -> Fertig.  WizardStyle=modern blendet die Willkommensseite
; sonst aus; hier ist sie ausdrücklich erwünscht.
DisableWelcomePage=no
ShowLanguageDialog=auto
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
VersionInfoVersion=1.0.0.0
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Setup
VersionInfoProductName={#AppName}

[Languages]
Name: "deutsch"; MessagesFile: "compiler:Languages\German.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

; „auto" heisst: die Sprachauswahl erscheint nur, wenn Windows keine der
; angebotenen Sprachen spricht. Auf einem deutschen System startet der
; Assistent sonst direkt auf Deutsch — eine Klickfrage weniger.

; Die beiden Helfer sind freiwillig und standardmässig aus („unchecked").
; Gebraucht werden sie nur für Videos, die als Stream ausgeliefert werden —
; Bilder und GIFs kommen ohne aus. Wer sie hier weglässt, bekommt sie im
; Programm angeboten, sobald sie zum ersten Mal nötig sind, und findet sie
; jederzeit unter Einstellungen → Helfer.
[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "ytdlp"; Description: "yt-dlp mitinstallieren  (17 MB) — lädt Videos von Streamingseiten"; GroupDescription: "Optionale Helfer:"; Flags: unchecked
Name: "ffmpeg"; Description: "ffmpeg mitinstallieren  (219 MB) — setzt Streams zusammen"; GroupDescription: "Optionale Helfer:"; Flags: unchecked

[InstallDelete]
; Bis Version 1.0.0 hiess die App „Web Scraper Studio" und die Exe
; WebScraperStudio.exe. Die AppId ist dieselbe geblieben, ein Update landet
; also im alten Ordner — die alte Exe muss dort weg, sonst bleibt ein zweiter,
; nach dem Update kaputter Starteintrag liegen.
Type: files; Name: "{app}\WebScraperStudio.exe"

[Files]
Source: "..\dist\Reuse\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Nutzungsbedingungen zum Nachlesen mitinstallieren
Source: "LICENSE.txt"; DestDir: "{app}"; DestName: "Nutzungsbedingungen.txt"; Flags: ignoreversion

; Ziel ist der Datenordner, nicht der Programmordner: dort sucht die App ihre
; Helfer (siehe core/helfer.py), und dorthin darf sie auch selbst schreiben,
; wenn sie später eine neuere Fassung holt.
;
; `skipifsourcedoesntexist` ist Absicht: ohne dieses Flag liesse sich der
; Installer gar nicht mehr bauen, solange die Dateien nicht daneben liegen.
; Wer sie mitliefern will, legt sie vorher nach `installer\helfer\` — sonst
; entsteht schlicht ein Installer ohne sie, und die Häkchen laufen ins Leere.
; yt-dlp als Ordner (`yt-dlp_win.zip`, entpackt nach `installer\helfer\yt-dlp\`),
; nicht als Einzeldatei: die entpackt sich bei jedem Aufruf neu und braucht
; dafür rund zwei Sekunden — siehe core/helfer.py.
Source: "helfer\yt-dlp\*";   DestDir: "{localappdata}\{#AppName}\helfer\yt-dlp"; Tasks: ytdlp;  Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "helfer\ffmpeg.exe";  DestDir: "{localappdata}\{#AppName}\helfer"; Tasks: ffmpeg; Flags: ignoreversion skipifsourcedoesntexist
Source: "helfer\ffprobe.exe"; DestDir: "{localappdata}\{#AppName}\helfer"; Tasks: ffmpeg; Flags: ignoreversion skipifsourcedoesntexist
; Lizenztext von ffmpeg — gehört zu den Bauten und wandert mit ihnen.
Source: "helfer\ffmpeg-LICENSE.txt"; DestDir: "{localappdata}\{#AppName}\helfer"; Tasks: ffmpeg; Flags: ignoreversion skipifsourcedoesntexist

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
