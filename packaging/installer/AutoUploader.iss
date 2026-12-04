[Setup]
AppName=AutoUploader
AppVersion=1.0.0
AppPublisher=AutoUploader
AppComments=YouTube Shorts Watermarking and Publishing Tool
DefaultDirName={autopf}\AutoUploader
DefaultGroupName=AutoUploader
OutputBaseFilename=AutoUploaderSetup
Compression=lzma
SolidCompression=yes
PrivilegesRequired=lowest

[Files]
Source: "..\dist\AutoUploader\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\AutoUploader"; Filename: "{app}\AutoUploader.exe"
Name: "{autodesktop}\AutoUploader"; Filename: "{app}\AutoUploader.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Additional icons:"

[Run]
Filename: "{app}\AutoUploader.exe"; Description: "Launch AutoUploader"; Flags: nowait postinstall skipifsilent
