#ifndef AppVersion
  #define AppVersion "0.4.1"
#endif
#define AppName "智能书源生成器"
#define ProjectRoot SourcePath + ".."
#define ProgramDir ProjectRoot + "\build\installer-program\LegadoBookSourceGenerator"

[Setup]
AppId={{69359222-16FD-4DBC-97F7-56304CD90B81}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Legado Book Source Generator
DefaultDirName={code:DefaultInstallDir}
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
DisableProgramGroupPage=auto
AllowNoIcons=yes
SetupIconFile={#SourcePath}\app.ico
UninstallDisplayIcon={app}\LegadoBookSourceGenerator.exe
AppMutex=Local\LegadoBookSourceGenerator.Installed
CloseApplications=no
RestartApplications=no
LicenseFile={#ProjectRoot}\LICENSE
InfoAfterFile={#SourcePath}\安装版使用说明.txt
OutputDir={#ProjectRoot}\dist\installer
OutputBaseFilename=智能书源生成器-安装包-{#AppVersion}
Compression=lzma2
SolidCompression=yes
Uninstallable=yes
UsePreviousAppDir=yes
#ifdef IsolatedSmoke
; 仅用于受限执行环境的文件安装/升级/卸载测试，绝不作为分享版交付。
CreateUninstallRegKey=no
#else
CreateUninstallRegKey=CanRegisterUninstall
#endif

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式："

[Files]
Source: "{#ProgramDir}\LegadoBookSourceGenerator.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ProgramDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourcePath}\安装版使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourcePath}\卸载.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ProjectRoot}\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
#ifndef IsolatedSmoke
Name: "{group}\{#AppName}"; Filename: "{app}\LegadoBookSourceGenerator.exe"; Parameters: "--desktop"; WorkingDir: "{app}"; Check: CanUseStartMenu
Name: "{group}\使用说明"; Filename: "{app}\安装版使用说明.txt"; Check: CanUseStartMenu
Name: "{group}\卸载 {#AppName}"; Filename: "{app}\LegadoBookSourceGenerator.exe"; Parameters: "--uninstall"; WorkingDir: "{app}"; Check: CanUseStartMenu
#endif

[Run]
Filename: "{app}\LegadoBookSourceGenerator.exe"; Parameters: "--desktop"; Description: "立即打开 {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
var
  RegistryChecked, RegistryAllowed: Boolean;
  MenuChecked, MenuAllowed, DesktopChecked, DesktopAllowed: Boolean;

function WritableDirectory(const Directory: String): Boolean;
var
  Probe: String;
begin
  Result := False;
  if not ForceDirectories(Directory) then Exit;
  Probe := AddBackslash(Directory) + 'legado-write-' + GetDateTimeString('yyyymmddhhnnsszzz', #0, #0) + '.tmp';
  if not SaveStringToFile(Probe, 'ok', False) then Exit;
  Result := DeleteFile(Probe);
end;

function DefaultInstallDir(Param: String): String;
begin
  Result := ExpandConstant('{localappdata}\Programs\LegadoBookSourceGenerator');
  if WritableDirectory(Result) then Exit;
  Result := GetEnv('LEGADO_INSTALLER_SOURCE_DIR');
  if Result = '' then Result := ExtractFileDir(ExpandConstant('{srcexe}'));
  Result := AddBackslash(Result) + '智能书源生成器';
end;

function CanRegisterUninstall: Boolean;
var
  Probe: String;
begin
  if not RegistryChecked then begin
    Probe := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\LegadoProbe-' + GetDateTimeString('yyyymmddhhnnsszzz', #0, #0);
    RegistryAllowed := RegWriteStringValue(HKCU, Probe, 'WriteTest', 'ok');
    if RegistryAllowed then begin
      RegDeleteValue(HKCU, Probe, 'WriteTest');
      RegDeleteKeyIfEmpty(HKCU, Probe);
    end;
    RegistryChecked := True;
    if not RegistryAllowed then Log('Windows uninstall registration denied; preserve local uninstaller.');
  end;
  Result := RegistryAllowed;
end;

function CanUseStartMenu: Boolean;
begin
  if not MenuChecked then begin
    MenuAllowed := WritableDirectory(ExpandConstant('{group}'));
    MenuChecked := True;
    if not MenuAllowed then Log('Start menu is not writable; skip optional shortcuts.');
  end;
  Result := MenuAllowed;
end;

function CreateDesktopShortcut: Boolean;
var
  Shell, Link: Variant;
  Target: String;
begin
  Result := False;
  Target := ExpandConstant('{userdesktop}\{#AppName}.lnk');
  try
    Shell := CreateOleObject('WScript.Shell');
    Link := Shell.CreateShortcut(Target);
    Link.TargetPath := ExpandConstant('{app}\LegadoBookSourceGenerator.exe');
    Link.Arguments := '--desktop';
    Link.WorkingDirectory := ExpandConstant('{app}');
    Link.IconLocation := ExpandConstant('{app}\LegadoBookSourceGenerator.exe') + ',0';
    Link.Save;
    Result := FileExists(Target);
  except
    Log('Desktop shortcut could not be saved: ' + GetExceptionMessage);
  end;
end;

[UninstallDelete]
Type: files; Name: "{userdesktop}\{#AppName}.lnk"; Check: DesktopShortcutBelongsToThisInstall

[Code]
function DesktopShortcutBelongsToThisInstall: Boolean;
var
  Shell, Link: Variant;
  Path: String;
begin
  Result := False;
  Path := ExpandConstant('{userdesktop}\{#AppName}.lnk');
  if not FileExists(Path) then Exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Link := Shell.CreateShortcut(Path);
    Result := CompareText(Link.TargetPath, ExpandConstant('{app}\LegadoBookSourceGenerator.exe')) = 0;
  except
    Log('Could not inspect desktop shortcut; leave it unchanged.');
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Key, Launcher: String;
begin
  if CurStep = ssPostInstall then begin
    if WizardIsTaskSelected('desktopicon') then begin
      DesktopAllowed := CreateDesktopShortcut;
      DesktopChecked := True;
    end;
    if CanRegisterUninstall then begin
      Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{69359222-16FD-4DBC-97F7-56304CD90B81}_is1';
      Launcher := '"' + ExpandConstant('{app}\LegadoBookSourceGenerator.exe') + '"';
      RegWriteStringValue(HKCU, Key, 'UninstallString', Launcher + ' --uninstall');
      RegWriteStringValue(HKCU, Key, 'QuietUninstallString', Launcher + ' --silent-uninstall');
    end;
    if not CanRegisterUninstall or (MenuChecked and not MenuAllowed) or (DesktopChecked and not DesktopAllowed) then
      WizardForm.InfoAfterMemo.Lines.Add(#13#10 + '当前 Windows 权限限制了部分快捷方式或系统卸载项。程序已经安装，可以从安装目录打开；卸载时运行“卸载.bat”。');
  end;
end;
