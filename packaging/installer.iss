; Inno Setup script - builds MyFlow-Setup.exe from dist\MyFlow (made by PyInstaller).
; Build:  iscc /DAppVersion=1.0.0 /DRepoUrl=https://github.com/OWNER/myflow packaging\installer.iss

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef RepoUrl
  #define RepoUrl "https://github.com"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\MyFlow"
#endif

[Setup]
AppId={{6B3C8F7E-2C1D-4E55-9A3B-7F1E0D9C4A21}
AppName=MyFlow
AppVersion={#AppVersion}
AppVerName=MyFlow {#AppVersion}
AppPublisher=MyFlow
AppPublisherURL={#RepoUrl}
AppSupportURL={#RepoUrl}/issues
AppUpdatesURL={#RepoUrl}/releases
DefaultDirName={localappdata}\Programs\MyFlow
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir=..\installer_out
OutputBaseFilename=MyFlow-Setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\MyFlow.exe
UninstallDisplayName=MyFlow
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=no

[Tasks]
Name: "startup"; Description: "Start MyFlow automatically when I sign in to Windows"; GroupDescription: "Options:"
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Options:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[InstallDelete]
; remove files of the previous version so stale libraries never linger
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\MyFlow"; Filename: "{app}\MyFlow.exe"
Name: "{autodesktop}\MyFlow"; Filename: "{app}\MyFlow.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "MyFlow"; ValueData: """{app}\MyFlow.exe"""; Tasks: startup

[Run]
Filename: "{app}\MyFlow.exe"; Description: "Start MyFlow now"; Flags: nowait postinstall

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM MyFlow.exe"; Flags: runhidden; RunOnceId: "StopMyFlow"
Filename: "{sys}\reg.exe"; Parameters: "delete HKCU\Software\Microsoft\Windows\CurrentVersion\Run /v MyFlow /f"; Flags: runhidden; RunOnceId: "RemoveStartup"

[Code]
// Close a running MyFlow before installing/upgrading, so its files can be replaced.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM MyFlow.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(500);
  Result := '';
end;

// Offer to delete downloaded models and settings (can be several GB) on uninstall.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    if MsgBox('Also delete MyFlow''s downloaded speech models and settings?' #13#10 +
              '(' + ExpandConstant('{localappdata}\MyFlow') + ')', mbConfirmation, MB_YESNO) = IDYES then
      DelTree(ExpandConstant('{localappdata}\MyFlow'), True, True, True);
end;
