; Kiro IP Guard - Windows installer (Inno Setup 6.x, Unicode)
; Build: scripts\windows\build-installer.ps1  or  release.bat
; This file is UTF-8 with BOM so the Chinese texts below compile correctly.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef NumericVersion
  #define NumericVersion "0.0.0"
#endif
#ifndef SourceExe
  #define SourceExe "..\dist\KiroIPGuard.exe"
#endif
#ifndef OutputDir
  #define OutputDir "..\release"
#endif

#define AppName "Kiro IP Guard"
#define AppExeName "KiroIPGuard.exe"
#define AppPublisher "Apollo.Liu"
#define AppURL "https://github.com/liu294100/kiro-ip-guard"
#define RunKey "Software\Microsoft\Windows\CurrentVersion\Run"
#define RunValue "KiroIPGuard"

[Setup]
AppId={{6D7C2B1E-3F4A-4C8D-9E5B-4B1A2C3D5E6F}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} v{#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
VersionInfoVersion={#NumericVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup
; Per-user install: no administrator rights, the folder stays writable for self-update.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=KiroIPGuard-Windows-x64-Setup-v{#AppVersion}
SetupIconFile=..\assets\kiro-ip-guard.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
#if Ver >= EncodeVer(6, 6, 0)
WizardStyle=modern dark
#else
WizardStyle=modern
#endif
WizardImageFile=..\assets\installer\wizard.bmp,..\assets\installer\wizard@2x.bmp
WizardSmallImageFile=..\assets\installer\wizard-small.bmp,..\assets\installer\wizard-small@2x.bmp
Compression=lzma2/ultra64
SolidCompression=yes
CloseApplications=force
RestartApplications=no
ShowLanguageDialog=no
LanguageDetectionMethod=uilanguage

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[CustomMessages]
english.GroupStartup=Startup:
chinesesimplified.GroupStartup=启动选项：
english.TaskAutostart=Start automatically when I sign in (stays silently in the system tray)
chinesesimplified.TaskAutostart=开机自动启动（登录 Windows 后静默驻留系统托盘）
english.LaunchNow=Open Kiro IP Guard now
chinesesimplified.LaunchNow=立即打开 Kiro IP Guard
english.SettingsShortcut=Kiro IP Guard Settings
chinesesimplified.SettingsShortcut=Kiro IP Guard 设置
english.RemoveUserData=Also delete the configuration, logs and GeoIP database?%n%n%1
chinesesimplified.RemoveUserData=是否同时删除配置文件、日志和 GeoIP 数据库？%n%n%1

[Tasks]
Name: "autostart"; Description: "{cm:TaskAutostart}"; GroupDescription: "{cm:GroupStartup}"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceExe}"; DestDir: "{app}"; DestName: "{#AppExeName}"; Flags: ignoreversion
Source: "..\README_zh.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; AppUserModelID: "Kiro.IPGuard"
Name: "{autoprograms}\{cm:SettingsShortcut}"; Filename: "{app}\{#AppExeName}"; Parameters: "--settings"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon; AppUserModelID: "Kiro.IPGuard"

[Registry]
; Same entry the app writes from Settings -> Startup: silent tray start at login.
Root: HKCU; Subkey: "{#RunKey}"; ValueType: string; ValueName: "{#RunValue}"; ValueData: """{app}\{#AppExeName}"" --autostart"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
; First start after install: opens the menu window and puts the guard in the tray.
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchNow}"; Flags: nowait postinstall skipifsilent
; Silent upgrade started by the app's updater (/restartapp=1): start the new version quietly in the tray.
Filename: "{app}\{#AppExeName}"; Parameters: "--after-update"; Flags: nowait; Check: ShouldRestartApp

[Code]
function ShouldRestartApp(): Boolean;
begin
  Result := ExpandConstant('{param:restartapp|0}') = '1';
end;

procedure StopRunningApp();
var
  ResultCode: Integer;
begin
  { no /T: the updater that started this Setup.exe is its parent, and the tree must not include Setup itself }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#AppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(500);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopRunningApp();
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    { the Startup-folder script of older portable versions is replaced by the Run key }
    DeleteFile(ExpandConstant('{userstartup}\KiroIPGuard.cmd'));
    if not WizardIsTaskSelected('autostart') then
      RegDeleteValue(HKEY_CURRENT_USER, '{#RunKey}', '{#RunValue}');
  end;
end;

function InitializeUninstall(): Boolean;
begin
  StopRunningApp();
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    RegDeleteValue(HKEY_CURRENT_USER, '{#RunKey}', '{#RunValue}');
    DeleteFile(ExpandConstant('{userstartup}\KiroIPGuard.cmd'));
    DataDir := ExpandConstant('{userappdata}\KiroIPGuard');
    if DirExists(DataDir) and (not UninstallSilent()) then
      if MsgBox(FmtMessage(CustomMessage('RemoveUserData'), [DataDir]), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
