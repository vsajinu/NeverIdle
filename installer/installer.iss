; NeverIdle installer (Inno Setup 6). Built by build.ps1 - don't run this by hand
; unless build\dist\NeverIdle already holds a fresh PyInstaller build.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppName "NeverIdle"
#define AppExe "NeverIdle.exe"
#define AppSrc ".."

[Setup]
; Never change AppId: Windows uses it to recognise upgrades of the same app.
AppId={{3E9E82CE-8852-4E40-8BB3-6B938DB80A15}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=vsajinu
AppPublisherURL=https://github.com/vsajinu/NeverIdle
AppSupportURL=https://github.com/vsajinu/NeverIdle/issues
AppUpdatesURL=https://github.com/vsajinu/NeverIdle/releases
; Per-user install: no admin prompt, installs to %LOCALAPPDATA%\Programs\NeverIdle
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Asks to close NeverIdle first when installing over / uninstalling a running copy
AppMutex=NeverIdle.SingleInstance
CloseApplications=yes
LicenseFile={#AppSrc}\LICENSE
SetupIconFile={#AppSrc}\desktop\logo.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
OutputDir=output
OutputBaseFilename=NeverIdle-Setup-{#AppVersion}
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start NeverIdle when I log in to &Windows"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "build\dist\NeverIdle\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; AppUserModelID matches APP_ID in the app, so pins and the running window share one taskbar icon
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "NeverIdle.App"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "NeverIdle.App"; Tasks: desktopicon

[Registry]
; Same value the app's "Start With Windows" setting uses, so the two stay in step
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#AppName}"; ValueData: """{app}\{#AppExe}"" --minimized"; Tasks: startup

[Run]
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: IsAppUpdate
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName} now"; Flags: nowait postinstall skipifsilent

[Code]
function IsAppUpdate: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:UPDATE|0}') = '1');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    { the app may have turned "Start With Windows" on by itself }
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#AppName}');
  end;
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\NeverIdle');
    if DirExists(DataDir) and not UninstallSilent() then
      if MsgBox('Also delete your NeverIdle data?' + #13#10#13#10 +
                'This removes your saved accounts (cookies), statistics and activity history from this PC. ' +
                'Choose No to keep them for a future install.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
