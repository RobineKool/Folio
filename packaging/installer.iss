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
DefaultGroupName=Folio 持仓簿
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
AppMutex=Local\Folio-Installed
CloseApplications=no
RestartApplications=no
DisableWelcomePage=yes
DisableDirPage=yes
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
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var Command: String;
begin
  if CurUninstallStep = usUninstall then
    if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'FolioLocalPortfolio', Command) then
      if CompareText(Command, '"' + ExpandConstant('{app}\Folio.exe') + '" --no-open') = 0 then
        RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'FolioLocalPortfolio');
end;

// No UninstallDelete: preserve %LOCALAPPDATA%\Folio\data and user-made files.
