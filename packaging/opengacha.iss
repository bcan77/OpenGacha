#ifndef MyAppVersion
  #define MyAppVersion "2.7.0"
#endif
#ifndef MyStageDir
  #define MyStageDir "..\build\win64\payload"
#endif
#ifndef MyOutDir
  #define MyOutDir "..\dist"
#endif
#ifndef MyIconFile
  #define MyIconFile "..\build\win64\opengacha.ico"
#endif
#ifndef MyVerInfo
  #define MyVerInfo MyAppVersion + ".0"
#endif

[Setup]
AppId={{8E9B7D4A-3B5F-4A9E-9F2C-1D4E6F8A0B2C}
AppName=OpenGacha
AppVersion={#MyAppVersion}
AppVerName=OpenGacha {#MyAppVersion}
VersionInfoVersion={#MyVerInfo}
VersionInfoCompany=bcan77
VersionInfoDescription=OpenGacha - Multi-Game Asset Launcher & Studio
VersionInfoProductName=OpenGacha
AppPublisher=bcan77
AppPublisherURL=https://bcan77.github.io/OpenGacha/
AppSupportURL=https://github.com/bcan77/OpenGacha/issues
AppUpdatesURL=https://github.com/bcan77/OpenGacha/releases
DefaultDirName={autopf}\OpenGacha
DefaultGroupName=OpenGacha
DisableProgramGroupPage=yes
LicenseFile={#MyStageDir}\LICENSE
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#MyOutDir}
OutputBaseFilename=OpenGacha-{#MyAppVersion}-x86_64
SetupIconFile={#MyIconFile}
UninstallDisplayIcon={app}\OpenGacha.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#MyStageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\OpenGacha"; Filename: "{app}\OpenGacha.exe"
Name: "{autodesktop}\OpenGacha"; Filename: "{app}\OpenGacha.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\OpenGacha.exe"; Description: "{cm:LaunchProgram,OpenGacha}"; Flags: nowait postinstall skipifsilent
