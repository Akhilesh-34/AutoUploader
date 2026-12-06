[Setup]
AppName=AutoUploader
AppVersion=1.0.0
AppPublisher=AutoUploader
DefaultDirName={autopf}\AutoUploader
DefaultGroupName=AutoUploader
OutputBaseFilename=AutoUploaderSetup
Compression=lzma
SolidCompression=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\AutoUploader.exe

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\AutoUploader\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\AutoUploader"; Filename: "{app}\AutoUploader.exe"; IconFilename: "{app}\AutoUploader.exe"
Name: "{autodesktop}\AutoUploader"; Filename: "{app}\AutoUploader.exe"; IconFilename: "{app}\AutoUploader.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\AutoUploader.exe"; Description: "Launch AutoUploader"; Flags: nowait postinstall skipifsilent
