; Inno Setup Script para Melomaniac
; Compilar con: iscc /DMyAppVersion=5.14.1 scripts/windows/installer.iss

#ifndef MyAppVersion
#define MyAppVersion "5.14.1"
#endif

#define MyAppName "Melomaniac"
#define MyAppPublisher "Melomaniac"
#define MyAppURL "https://github.com/Brimx/Melomaniac"
#define MyAppExeName "Melomaniac.exe"
; Debe coincidir con WINDOWS_APP_ID en core/config.py
#define MyAppUserModelID "Brimx.Melomaniac"
; Layout versionado preparado por scripts/stage_layout.py
#define MySourceDir "..\..\dist-release\layout-windows\Melomaniac"

[Setup]
AppId={{C641BE73-0498-4B2E-A15C-4BCE2FE7DAA0}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
SetupIconFile=..\..\resources\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
LicenseFile=..\..\LICENSE
; Instalación recomendada por usuario sin exigir permisos de administrador
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
AppMutex=MelomaniacAppMutex
CloseApplications=yes
RestartApplications=no
OutputDir=..\..\dist-release
OutputBaseFilename=Melomaniac-v{#MyAppVersion}-windows-x64-Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#MySourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; AppUserModelID: "{#MyAppUserModelID}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; AppUserModelID: "{#MyAppUserModelID}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall
