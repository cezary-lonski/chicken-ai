#define AppVer "0.7.0-beta"
[Setup]
AppId={{8E3B1C0A-5D7F-4B7E-9A55-C41C4E1C0A01}
AppName=Chicken AI
AppVersion={#AppVer}
AppPublisher=cezary-lonski
DefaultDirName={code:DefDir}
DisableDirPage=no
DefaultGroupName=Chicken AI
PrivilegesRequired=lowest
OutputDir=installer_out
OutputBaseFilename=ChickenAI-Setup
SetupIconFile=assets\chicken.ico
UninstallDisplayIcon={app}\ChickenAI.exe
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
RestartApplications=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "polish"; MessagesFile: "compiler:Languages\Polish.isl"

[Files]
; ChickenAI.exe powstaje z: pyinstaller ChickenAI.spec (plik jednoplikowy w dist\)
Source: "dist\ChickenAI.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "install-studio.ps1"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Chicken AI"; Filename: "{app}\ChickenAI.exe"
Name: "{group}\Zainstaluj lub napraw studio graficzne"; Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\install-studio.ps1"" -StudioDir ""{code:StudioDir}"" -Pause"
Name: "{autodesktop}\Chicken AI"; Filename: "{app}\ChickenAI.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Utwórz skrót na pulpicie"
Name: "studio"; Description: "Zainstaluj studio graficzne (ComfyUI + modele do obrazków, filmów, głosu i muzyki; ok. 9 GB pobierania, 20-60 min)"
Name: "studiovideo"; Description: "Dodatkowo nowe modele filmowe LTX-Video i Wan 2.1 (ok. 12 GB więcej)"; Flags: unchecked; Tasks: studio

[Run]
; studio instaluje się PRZED uruchomieniem aplikacji; skrypt można puścić ponownie (dociąga braki)
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\install-studio.ps1"" -StudioDir ""{code:StudioDir}"" -Pause"; StatusMsg: "Instaluję studio graficzne (to potrwa, postęp w oknie konsoli)..."; Tasks: studio; Flags: waituntilterminated
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\install-studio.ps1"" -StudioDir ""{code:StudioDir}"" -Video -Pause"; StatusMsg: "Dociągam modele filmowe LTX-Video i Wan..."; Tasks: studiovideo; Flags: waituntilterminated
Filename: "{app}\ChickenAI.exe"; Description: "Uruchom Chicken AI"; Flags: nowait postinstall skipifsilent

[Dirs]
Name: "{code:StudioDir}"

[Code]
function FirstDataDrive(): String;
var L: Integer;
begin
  Result := ExpandConstant('{sd}');
  for L := Ord('D') to Ord('Z') do
    if DirExists(Chr(L) + ':' + Chr(92)) then begin
      Result := Chr(L) + ':';
      Exit;
    end;
end;

function DefDir(Param: String): String;
begin
  Result := FirstDataDrive() + '\ChickenAI';
end;

// studio zawsze w <dysk>\ChickenAI\Studio - tam, gdzie aplikacja go szuka
function StudioDir(Param: String): String;
begin
  Result := ExtractFileDrive(ExpandConstant('{app}')) + '\ChickenAI\Studio';
end;
