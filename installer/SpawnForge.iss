#define AppName "SpawnForge"
#define AppVersion "0.1.0"

[Setup]
AppId={{9A94859C-BC6C-4D26-9DBE-95AB915C87A0}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=SpawnForge
DefaultDirName={autopf}\SpawnForge
DefaultGroupName=SpawnForge
UninstallDisplayIcon={app}\SpawnForge.exe
OutputDir=..\dist
OutputBaseFilename=SpawnForge-Setup-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
DisableProgramGroupPage=yes
Uninstallable=yes

[Files]
Source: "..\dist\SpawnForge\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\SpawnForge"; Filename: "{app}\SpawnForge.exe"
Name: "{autodesktop}\SpawnForge"; Filename: "{app}\SpawnForge.exe"

[Run]
Filename: "{app}\SpawnForge.exe"; Description: "Launch SpawnForge"; Flags: postinstall skipifsilent
