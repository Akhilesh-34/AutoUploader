[Setup]
AppName=AutoUploader
AppVersion=1.0.0
DefaultDirName={autopf}\AutoUploader
DefaultGroupName=AutoUploader
OutputBaseFilename=AutoUploaderSetup
Compression=lzma
SolidCompression=yes
PrivilegesRequired=lowest
SetupIconFile=..\assets\icon.ico

[Files]
Source: "..\dist\AutoUploader\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\AutoUploader"; Filename: "{app}\AutoUploader.exe"; IconFilename: "{app}\AutoUploader.exe"
Name: "{autodesktop}\AutoUploader"; Filename: "{app}\AutoUploader.exe"; IconFilename: "{app}\AutoUploader.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\AutoUploader.exe"; Description: "Launch AutoUploader"; Flags: nowait postinstall skipifsilent
