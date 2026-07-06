; EchoTrans installer (Inno Setup 6)
; Build:  iscc packaging\EchoTrans.iss   (after PyInstaller made dist\EchoTrans)

#define AppName "EchoTrans"
#define AppVersion "0.1.0"
#define AppExe "EchoTrans.exe"

[Setup]
AppId={{7E1A9C52-ECHO-TRANS-LOCA-LDICTATION01}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=EchoTrans (open source)
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
OutputDir=..\website\dist
OutputBaseFilename=EchoTrans-Setup
Compression=lzma2/max
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern
DisableProgramGroupPage=yes

[Files]
Source: "..\dist\EchoTrans\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{userstartup}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: startup

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start EchoTrans when Windows starts"; GroupDescription: "Startup:"; Flags: unchecked

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName} now (first run downloads the speech models)"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; per-user data (models/history/config) lives in %LOCALAPPDATA%\EchoTrans and is
; intentionally KEPT on uninstall — it may contain the user's dictation history.
Type: filesandordirs; Name: "{app}"
