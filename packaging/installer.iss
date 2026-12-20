; Current-user installation. User data is deliberately outside {app}.
#ifndef AppVersion
  #error AppVersion is required
#endif
#ifndef FileVersion
  #error FileVersion is required
#endif
#ifndef BundleDir
  #error BundleDir is required
#endif
#ifndef ReleaseDir
  #error ReleaseDir is required
#endif

[Setup]
AppId=Folio.LocalPortfolio.Windows
AppName=Folio 持仓簿
AppVersion={#AppVersion}
AppPublisher=Folio Contributors
DefaultDirName={localappdata}\Programs\Folio
UsePreviousAppDir=yes
AppendDefaultDirName=yes
DefaultGroupName=Folio 持仓簿
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
AppMutex=Local\Folio-Installed
CloseApplications=no
RestartApplications=no
DisableWelcomePage=yes
DisableDirPage=no
DisableProgramGroupPage=yes
WizardStyle=modern
UninstallDisplayIcon={app}\Folio.exe
SetupIconFile={#BundleDir}\..\..\stage\folio.ico
OutputDir={#ReleaseDir}
OutputBaseFilename=Folio-{#AppVersion}-windows-x64-setup
Compression=lzma2
SolidCompression=yes
VersionInfoCompany=Folio Contributors
VersionInfoDescription=Folio local portfolio installer
VersionInfoVersion={#FileVersion}
VersionInfoProductTextVersion={#AppVersion}

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
chinesesimplified.DirDataNote=说明：无论程序安装在何处，持仓数据均独立保存在 %1；覆盖升级和卸载不会删除数据。
english.DirDataNote=Note: Regardless of the application folder, your portfolio data stays in %1 and is preserved across upgrades and uninstalls.
chinesesimplified.DirRootError=请不要直接安装到磁盘根目录，请选择一个子文件夹（例如 D:\Folio）。
english.DirRootError=Please do not install directly into a drive root. Choose a subfolder (for example, D:\Folio).
chinesesimplified.DirDataConflictError=不能选择用户数据目录（%1）作为程序安装路径，请保持程序目录与用户数据目录分离。
english.DirDataConflictError=The user data directory (%1) cannot be used as the application installation folder. Please keep the application folder separate from user data.
chinesesimplified.DirNoWriteError=当前安装包为当前用户级安装（无需管理员权限），没有权限写入所选目录：%n%1%n%n请选择当前用户有写入权限的目录（例如 D:\Folio 或默认目录）。
english.DirNoWriteError=This per-user installer runs without administrator privileges and cannot write to the selected folder:%n%1%n%nPlease choose a folder writable by the current user (for example, D:\Folio or the default location).
chinesesimplified.DirMoveConfirm=检测到此前已安装于：%n%1%n%n更改安装路径不会自动删除旧目录中的程序文件（用户数据仍保留在 %2）。如需彻底迁移程序目录，建议先在 Windows“已安装的应用”中卸载旧版，再安装到新路径。%n%n是否仍要继续安装到新路径？
english.DirMoveConfirm=A previous installation was found at:%n%1%n%nChanging the installation folder will not remove the old program files automatically (your user data remains in %2). For a clean move, uninstall the previous version first and then install to the new folder.%n%nContinue installing to the new folder anyway?

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式 / Create a desktop shortcut"; Flags: unchecked

[InstallDelete]
; Retired, content-hashed files from earlier Windows builds.
Type: files; Name: "{app}\_internal\frontend\dist\assets\APTV-BVfe3t1H.svg"
Type: files; Name: "{app}\_internal\frontend\dist\assets\BinanceNetwork-CK5k1g4z.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\BinanceNetwork-Cs6-bKUe.css"
Type: files; Name: "{app}\_internal\frontend\dist\assets\BinanceNetwork-CsyarjIH.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\BinanceNetwork-FNY6O3sK.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\BinanceNetwork-yr_JcQCk.css"
Type: files; Name: "{app}\_internal\frontend\dist\assets\BinanceNetwork-qMRMIIOf.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\CDNS-CRolOLL8.webp"
Type: files; Name: "{app}\_internal\frontend\dist\assets\CHD-CBEYToBK.webp"
Type: files; Name: "{app}\_internal\frontend\dist\assets\CRH-CGzmuQhO.svg"
Type: files; Name: "{app}\_internal\frontend\dist\assets\DLTR-B_2to5P-.svg"
Type: files; Name: "{app}\_internal\frontend\dist\assets\DOC-BkHtAa7V.svg"
Type: files; Name: "{app}\_internal\frontend\dist\assets\DVN-hELJdHxz.webp"
Type: files; Name: "{app}\_internal\frontend\dist\assets\FE-DM1V4XyG.webp"
Type: files; Name: "{app}\_internal\frontend\dist\assets\NTES-BX4miCxx.webp"
Type: files; Name: "{app}\_internal\frontend\dist\assets\SLF-B9lZfPDL.svg"
Type: files; Name: "{app}\_internal\frontend\dist\assets\VYLR-CzVB7qKR.svg"
Type: files; Name: "{app}\_internal\frontend\dist\assets\WMB-B9XlpkGL.webp"
Type: files; Name: "{app}\_internal\frontend\dist\assets\index-D4u3c3H1.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\index-DX-Vo5Ks.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\index-DqOVrpx7.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\index-c3kfrazH.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-B7anhg-4.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-BBzORdIJ.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-Be3twxGc.css"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-CO1y2AOP.css"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-CdM75Xz3.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-ChpVhYvv.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-DP78Ru63.css"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-BbL9Seuk.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-BQ37itQo.css"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-BJm2_THt.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-BW2ltCSS.css"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-CSaxjk6Q.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-D9V17X36.js"

Type: files; Name: "{app}\_internal\frontend\dist\assets\index-eTpvbTP5.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-BDQErtco.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-ClQqcfgT.css"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-Ct7lUX-L.js"

; Superseded 0.5.2 RC.8 files.
Type: files; Name: "{app}\_internal\frontend\dist\assets\HoldingTideCanvas-C1SipQWI.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\WaveTransition-x0saDsgU.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\index-27viKwL4.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-DWNF7Odd.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-c9MNgTru.js"

; Superseded 0.5.3 files.
Type: files; Name: "{app}\_internal\frontend\dist\assets\HoldingTideCanvas-BU521aI_.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\WaveTransition-Bq3F0Hef.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\index-DGyEazkg.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-0OvkPSah.css"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-DJSHry6z.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-FJD6cTX6.js"

; Superseded files from the earlier 0.5.4 build.
Type: files; Name: "{app}\_internal\frontend\dist\assets\BinanceNetwork-CYhrCnpb.css"
Type: files; Name: "{app}\_internal\frontend\dist\assets\BinanceNetwork-D8Yyg3Za.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\HoldingTideCanvas-BUa-sDJj.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\index-a2ZwoIHT.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-B57i_EPe.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-dc3gw1Bu.js"
Type: files; Name: "{app}\_internal\frontend\dist\assets\main-DWl3IY4Q.css"
Type: files; Name: "{app}\_internal\frontend\dist\assets\WaveTransition-D6A3YWd1.js"

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Folio 持仓簿"; Filename: "{app}\Folio.exe"
Name: "{group}\使用说明"; Filename: "{app}\_internal\READ-ME.txt"
Name: "{userdesktop}\Folio 持仓簿"; Filename: "{app}\Folio.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Folio.exe"; Description: "打开持仓簿 / Open Folio"; Flags: nowait postinstall skipifsilent

[Code]
const
  RunKeyPath = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunValueName = 'FolioLocalPortfolio';
  UninstallKeyPath = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\Folio.LocalPortfolio.Windows_is1';

var
  PreviousAppDir: String;

function NormalizePath(const Path: String): String;
var
  S: String;
begin
  S := Trim(Path);
  StringChangeEx(S, '/', '\', True);
  while (Length(S) > 3) and (S[Length(S)] = '\') do
    Delete(S, Length(S), 1);
  Result := RemoveBackslashUnlessRoot(S);
end;

function IsSameOrSubPath(const Candidate, Base: String): Boolean;
var
  NormCandidate, NormBase, BasePrefix: String;
begin
  NormCandidate := NormalizePath(Candidate);
  NormBase := NormalizePath(Base);
  BasePrefix := AddBackslash(NormBase);
  Result := (CompareText(NormCandidate, NormBase) = 0) or
    (CompareText(Copy(NormCandidate, 1, Length(BasePrefix)), BasePrefix) = 0);
end;

function EffectiveDataDir(): String;
var
  OverrideDir: String;
begin
  OverrideDir := Trim(GetEnv('FOLIO_DATA_DIR'));
  if OverrideDir <> '' then
    Result := NormalizePath(OverrideDir)
  else
    Result := NormalizePath(ExpandConstant('{localappdata}\Folio\data'));
end;

function FindExistingAncestor(const Path: String): String;
var
  Current, Parent: String;
begin
  Current := NormalizePath(Path);
  while (Current <> '') and (not DirExists(Current)) do
  begin
    Parent := NormalizePath(ExtractFileDir(Current));
    if CompareText(Parent, Current) = 0 then
    begin
      Result := '';
      Exit;
    end;
    Current := Parent;
  end;
  Result := Current;
end;

function CanWriteToTarget(const TargetDir: String): Boolean;
var
  Ancestor, ProbePath, ProbeFile: String;
  Attempt: Integer;
begin
  Result := False;
  if FileExists(TargetDir) then
    Exit;
  Ancestor := FindExistingAncestor(TargetDir);
  if Ancestor = '' then
  begin
    Result := True;
    Exit;
  end;

  if CompareText(Ancestor, TargetDir) = 0 then
  begin
    for Attempt := 0 to 9 do
    begin
      ProbeFile := AddBackslash(TargetDir) + '.folio-write-test-' + IntToStr(Attempt) + '.tmp';
      if not FileExists(ProbeFile) then
      begin
        if SaveStringToFile(ProbeFile, '', False) then
        begin
          DeleteFile(ProbeFile);
          Result := True;
        end;
        Exit;
      end;
    end;
  end
  else
  begin
    for Attempt := 0 to 9 do
    begin
      ProbePath := AddBackslash(Ancestor) + '.folio-write-test-' + IntToStr(Attempt) + '.tmp';
      if (not DirExists(ProbePath)) and (not FileExists(ProbePath)) then
      begin
        if CreateDir(ProbePath) then
        begin
          ProbeFile := AddBackslash(ProbePath) + 'probe.tmp';
          if SaveStringToFile(ProbeFile, '', False) then
          begin
            DeleteFile(ProbeFile);
            Result := True;
          end;
          RemoveDir(ProbePath);
        end;
        Exit;
      end;
    end;
  end;
end;

function ValidateInstallDir(const RawDir: String; var ErrorMsg: String): Boolean;
var
  Dir, Drive, DataRoot, DefaultDataDir, ActiveDataDir: String;
begin
  Result := True;
  ErrorMsg := '';
  Dir := NormalizePath(RawDir);
  if Dir = '' then
    Exit;

  Drive := ExtractFileDrive(Dir);
  if (Drive <> '') and ((CompareText(Dir, Drive) = 0) or (CompareText(Dir, Drive + '\') = 0)) then
  begin
    ErrorMsg := CustomMessage('DirRootError');
    Result := False;
    Exit;
  end;

  DataRoot := NormalizePath(ExpandConstant('{localappdata}\Folio'));
  DefaultDataDir := NormalizePath(ExpandConstant('{localappdata}\Folio\data'));
  ActiveDataDir := EffectiveDataDir();

  if (CompareText(Dir, DataRoot) = 0) or IsSameOrSubPath(Dir, DefaultDataDir) then
  begin
    ErrorMsg := FmtMessage(CustomMessage('DirDataConflictError'), [DefaultDataDir]);
    Result := False;
    Exit;
  end;

  if (CompareText(ActiveDataDir, DefaultDataDir) <> 0) and IsSameOrSubPath(Dir, ActiveDataDir) then
  begin
    ErrorMsg := FmtMessage(CustomMessage('DirDataConflictError'), [ActiveDataDir]);
    Result := False;
    Exit;
  end;

  if not CanWriteToTarget(Dir) then
  begin
    ErrorMsg := FmtMessage(CustomMessage('DirNoWriteError'), [Dir]);
    Result := False;
    Exit;
  end;
end;

function InitializeSetup(): Boolean;
begin
  PreviousAppDir := '';
  if not RegQueryStringValue(HKCU, UninstallKeyPath, 'Inno Setup: App Path', PreviousAppDir) then
    RegQueryStringValue(HKCU, UninstallKeyPath, 'InstallLocation', PreviousAppDir);
  PreviousAppDir := NormalizePath(PreviousAppDir);
  Result := True;
end;

procedure InitializeWizard();
var
  DataNoteLabel: TNewStaticText;
  TopPos, AvailableHeight: Integer;
begin
  TopPos := WizardForm.DirEdit.Top + WizardForm.DirEdit.Height + ScaleY(12);
  AvailableHeight := WizardForm.DiskSpaceLabel.Top - TopPos - ScaleY(8);
  if AvailableHeight > ScaleY(24) then
  begin
    DataNoteLabel := TNewStaticText.Create(WizardForm);
    DataNoteLabel.Parent := WizardForm.SelectDirPage;
    DataNoteLabel.Left := WizardForm.DirEdit.Left;
    DataNoteLabel.Top := TopPos;
    DataNoteLabel.Width := WizardForm.DirBrowseButton.Left + WizardForm.DirBrowseButton.Width - WizardForm.DirEdit.Left;
    DataNoteLabel.Height := AvailableHeight;
    DataNoteLabel.AutoSize := False;
    DataNoteLabel.WordWrap := True;
    DataNoteLabel.Anchors := [akLeft, akTop, akRight];
    DataNoteLabel.Caption := FmtMessage(CustomMessage('DirDataNote'), [EffectiveDataDir()]);
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  ErrorMsg, SelectedDir: String;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    SelectedDir := NormalizePath(WizardDirValue);
    if not ValidateInstallDir(SelectedDir, ErrorMsg) then
    begin
      if not WizardSilent then
        MsgBox(ErrorMsg, mbError, MB_OK);
      Result := False;
      Exit;
    end;

    if (PreviousAppDir <> '') and (CompareText(SelectedDir, PreviousAppDir) <> 0) and
       FileExists(AddBackslash(PreviousAppDir) + 'Folio.exe') then
    begin
      if (not WizardSilent) and
         (MsgBox(FmtMessage(CustomMessage('DirMoveConfirm'), [PreviousAppDir, EffectiveDataDir()]),
           mbConfirmation, MB_YESNO or MB_DEFBUTTON2) <> IDYES) then
      begin
        Result := False;
        Exit;
      end;
    end;
  end;
end;

function OpenProcess(Access: Cardinal; Inherit: Boolean; Id: Cardinal): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(Handle: THandle; Timeout: Cardinal): Cardinal;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

function WaitForFolioExit(): Boolean;
var
  ParentId: Integer;
  ParentHandle: THandle;
begin
  Result := True;
  ParentId := StrToIntDef(ExpandConstant('{param:FolioParent|0}'), 0);
  if ParentId <= 0 then Exit;
  ParentHandle := OpenProcess($00100000, False, ParentId);
  if ParentHandle = 0 then Exit;
  try
    Result := WaitForSingleObject(ParentHandle, 60000) = 0;
  finally
    CloseHandle(ParentHandle);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ErrorMsg: String;
begin
  Result := '';
  if not WaitForFolioExit() then
    Result := 'Folio is still running.'
  else if not ValidateInstallDir(ExpandConstant('{app}'), ErrorMsg) then
    Result := ErrorMsg;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Command, OldCommand, NewCommand: String;
begin
  if (CurStep = ssPostInstall) and (PreviousAppDir <> '') then
  begin
    if CompareText(PreviousAppDir, NormalizePath(ExpandConstant('{app}'))) <> 0 then
    begin
      if RegQueryStringValue(HKCU, RunKeyPath, RunValueName, Command) then
      begin
        OldCommand := '"' + AddBackslash(PreviousAppDir) + 'Folio.exe" --no-open';
        NewCommand := '"' + ExpandConstant('{app}\Folio.exe') + '" --no-open';
        if CompareText(Command, OldCommand) = 0 then
          RegWriteStringValue(HKCU, RunKeyPath, RunValueName, NewCommand);
      end;
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Command: String;
begin
  if CurUninstallStep = usUninstall then
    if RegQueryStringValue(HKCU, RunKeyPath, RunValueName, Command) then
      if CompareText(Command, '"' + ExpandConstant('{app}\Folio.exe') + '" --no-open') = 0 then
        RegDeleteValue(HKCU, RunKeyPath, RunValueName);
end;

// No UninstallDelete: preserve %LOCALAPPDATA%\Folio\data and user-made files.
