#ifndef Payload
  #error Run packaging/build_windows.py
#endif
#define Version "0.1.0"
[Setup]
AppId={{2308E1C0-61D7-46DD-BE49-A9552E07F928}
AppName=Jarvis Desktop
AppVersion={#Version}
AppPublisher=Francesco Gruner
AppPublisherURL=https://github.com/francescogruner/jarvis-desktop
AppSupportURL=https://github.com/francescogruner/jarvis-desktop/issues
AppUpdatesURL=https://github.com/francescogruner/jarvis-desktop/releases
DefaultDirName={localappdata}\Programs\Jarvis Desktop
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyMemo=yes
DisableWelcomePage=yes
ShowLanguageDialog=no
UninstallDisplayIcon={app}\jarvis.ico
SetupIconFile=jarvis.ico
WizardStyle=modern
OutputBaseFilename=Jarvis-Desktop-Setup-x64
Compression=lzma2/normal
SolidCompression=yes
CloseApplications=no
RestartApplications=no
VersionInfoVersion={#Version}.0
VersionInfoDescription=Jarvis Desktop for Windows x64
VersionInfoCopyright=Copyright (c) 2026 Francesco Gruner

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "it"; MessagesFile: "compiler:Languages\Italian.isl"

[Messages]
en.ReadyLabel1=Install Jarvis Desktop for this Windows account.
en.ReadyLabel2a=Includes Python and the Windows bridge. Try the PC check immediately. AI tasks require a separate model. Close any running copy before updating.
it.ReadyLabel1=Installa Jarvis Desktop per questo account Windows.
it.ReadyLabel2a=Include Python e il ponte Windows. Puoi provare subito il controllo del PC. Per usare l'IA serve un modello separato. Chiudi Jarvis prima di aggiornare.

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Jarvis Desktop"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-I -B ""{app}\launch.pyw"""; WorkingDir: "{app}"; IconFilename: "{app}\jarvis.ico"
Name: "{userdesktop}\Jarvis Desktop"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-I -B ""{app}\launch.pyw"""; WorkingDir: "{app}"; IconFilename: "{app}\jarvis.ico"; Check: not WizardSilent

[Run]
Filename: "{app}\runtime\pythonw.exe"; Parameters: "-I -B ""{app}\launch.pyw"""; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,Jarvis Desktop}"; Flags: postinstall nowait skipifsilent
