#define AppName "TDrive"
#define AppVersion "1.0.0"
#define AppExe "TDrive.exe"

[Setup]
AppId={{6B3E2A41-9C1D-4F7B-A8E2-5D0C7F31B9A4}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=TDrive-Setup
SetupIconFile=tdrive.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\TDrive\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "vendor\winfsp.msi"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedsWinFsp

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "msiexec.exe"; Parameters: "/i ""{tmp}\winfsp.msi"" /qn /norestart"; StatusMsg: "Installing the drive component (WinFsp)..."; Check: NeedsWinFsp; Flags: waituntilterminated runhidden
Filename: "{app}\{#AppExe}"; Description: "Open TDrive now"; Flags: nowait postinstall skipifsilent

[Code]
function NeedsWinFsp: Boolean;
begin
  Result := not RegKeyExists(HKLM32, 'SOFTWARE\WinFsp');
end;
