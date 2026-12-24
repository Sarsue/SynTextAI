; The one-click installer, made from out\Syntext (windows\build.ps1).
;   ISCC /DVersion=2026.12.23 windows\syntext.iss      ->  out\Syntext-Setup.exe
;
; For the person who runs it only, so Windows does not ask for an administrator.
; Documents and data live in %LOCALAPPDATA%\Syntext\data, apart from the program:
; updating and uninstalling never touch them.

#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6E0B6C0E-6C39-4B0C-9B0B-5E1D6D0A7F11}
AppName=Syntext
AppVersion={#Version}
AppPublisher=Osas Inc
AppPublisherURL=https://syntextai.com
DefaultDirName={localappdata}\Programs\Syntext
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=auto
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\out
OutputBaseFilename=Syntext-Setup
SetupIconFile=..\out\Syntext\syntext.ico
UninstallDisplayIcon={app}\syntext.ico
Compression=lzma2/normal
SolidCompression=yes
LZMANumBlockThreads=4
WizardStyle=modern
CloseApplications=no

[Files]
Source: "..\out\Syntext\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
; Kept, so an update that does not start can go back (api/desktop.py, go_back).
Source: "{srcexe}"; DestDir: "{localappdata}\Syntext\installer\now"; DestName: "Syntext-Setup.exe"; Flags: external ignoreversion

[InstallDelete]
; An update replaces the program, and leaves nothing of the old one behind.
Type: files; Name: "{autoprograms}\Syntext.lnk"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\postgres"
Type: filesandordirs; Name: "{app}\api"
Type: filesandordirs; Name: "{app}\speech"
Type: filesandordirs; Name: "{app}\frontend"
Type: filesandordirs; Name: "{app}\models"

[Tasks]
Name: "signin"; Description: "Start Syntext when I sign in to this computer"

[Icons]
Name: "{userstartup}\Syntext"; Filename: "{app}\python\python.exe"; Parameters: "-m api.desktop --quiet"; WorkingDir: "{app}"; IconFilename: "{app}\syntext.ico"; Flags: runminimized; Tasks: signin
Name: "{autoprograms}\Syntext\Syntext"; Filename: "{app}\python\python.exe"; Parameters: "-m api.desktop"; WorkingDir: "{app}"; IconFilename: "{app}\syntext.ico"
Name: "{autoprograms}\Syntext\Back up Syntext"; Filename: "{app}\python\python.exe"; Parameters: "-m api.desktop backup --wait"; WorkingDir: "{app}"; IconFilename: "{app}\syntext.ico"
Name: "{autoprograms}\Syntext\Restore Syntext"; Filename: "{app}\python\python.exe"; Parameters: "-m api.desktop restore --wait"; WorkingDir: "{app}"; IconFilename: "{app}\syntext.ico"
Name: "{autoprograms}\Syntext\Syntext settings"; Filename: "{sys}\notepad.exe"; Parameters: """{localappdata}\Syntext\data\.env"""
Name: "{autoprograms}\Syntext\Syntext backups and logs"; Filename: "{localappdata}\Syntext\data"
Name: "{autodesktop}\Syntext"; Filename: "{app}\python\python.exe"; Parameters: "-m api.desktop"; WorkingDir: "{app}"; IconFilename: "{app}\syntext.ico"

[Run]
Filename: "{app}\python\python.exe"; Parameters: "-m api.desktop"; WorkingDir: "{app}"; Description: "Open Syntext"; Flags: postinstall nowait skipifsilent
Filename: "{app}\python\python.exe"; Parameters: "-m api.desktop"; WorkingDir: "{app}"; Flags: nowait; Check: OpenAfter

[UninstallRun]
Filename: "{app}\python\python.exe"; Parameters: "-m api.desktop stop"; WorkingDir: "{app}"; Flags: runhidden; RunOnceId: "StopSyntext"

[UninstallDelete]
; Python's own compiled files, made after installing.
Type: filesandordirs; Name: "{app}"
Type: filesandordirs; Name: "{localappdata}\Syntext\installer"

[Messages]
FinishedLabel=Syntext is installed. A small window stays open while it runs; close it to stop Syntext.

[Code]
function OpenAfter: Boolean;
begin
  Result := ExpandConstant('{param:OPEN|0}') = '1';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\python\python.exe')) then
    if (not Exec(ExpandConstant('{app}\python\python.exe'), '-m api.desktop stop --make-way', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code)) or (Code <> 0) then
      Result := 'Syntext is still running. Close its window, then try again.';
end;
