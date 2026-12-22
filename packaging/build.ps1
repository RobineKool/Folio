param(
    [string]$Python = 'python',
    [Parameter(Mandatory=$true)][string]$Iscc,
    [string]$WorkDir,
    [string]$OutputDir,
    [string]$UpdateSigningKey
)
$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
if (-not $WorkDir) { $WorkDir = Join-Path $repository ('tmp\installer-' + (Get-Date -Format 'yyyyMMdd-HHmmss')) }
if (-not $OutputDir) { $OutputDir = Join-Path $repository 'outputs\release' }
$WorkDir = [IO.Path]::GetFullPath($WorkDir)
$OutputDir = [IO.Path]::GetFullPath($OutputDir)
if (Test-Path -LiteralPath $WorkDir) { throw 'WorkDir must be a new directory; existing build output is never deleted.' }
if (-not (Test-Path -LiteralPath $Iscc -PathType Leaf)) { throw 'Pass the path to the official Inno Setup 7 ISCC.exe compiler.' }
New-Item -ItemType Directory -Path $WorkDir -Force | Out-Null
New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
& $Python -c "import sys,platform; assert sys.version_info[:2] == (3,14) and sys.version_info >= (3,14,10) and platform.machine() == 'AMD64', 'Build with patched Python 3.14 x64 (3.14.10 or newer)'"
if ($LASTEXITCODE -ne 0) { throw 'Unsupported build Python.' }
& $Python -X utf8 (Join-Path $repository 'scripts\check-public-source.py')
if ($LASTEXITCODE -ne 0) { throw 'Source distribution privacy or documentation check failed.' }
& $Python -m venv (Join-Path $WorkDir 'venv')
if ($LASTEXITCODE -ne 0) { throw 'Cannot create build environment.' }
$buildPython = Join-Path $WorkDir 'venv\Scripts\python.exe'
& $buildPython -m pip install -r (Join-Path $repository 'requirements.lock.txt') -r (Join-Path $PSScriptRoot 'build-requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Build dependency installation failed.' }
Push-Location (Join-Path $repository 'frontend')
try {
    & npm.cmd ci --no-fund
    if ($LASTEXITCODE -ne 0) { throw 'npm ci failed.' }
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
} finally { Pop-Location }
$stage = Join-Path $WorkDir 'stage'
& $buildPython -X utf8 (Join-Path $PSScriptRoot 'prepare.py') --stage $stage
if ($LASTEXITCODE -ne 0) { throw 'Clean staging failed.' }
$previousStage = $env:FOLIO_BUILD_STAGE
try {
    $env:FOLIO_BUILD_STAGE = $stage
    & $buildPython -m PyInstaller --noconfirm --workpath (Join-Path $WorkDir 'pyinstaller') --distpath (Join-Path $WorkDir 'dist') (Join-Path $PSScriptRoot 'folio.spec')
    if ($LASTEXITCODE -ne 0) { throw 'Application bundling failed.' }
} finally { $env:FOLIO_BUILD_STAGE = $previousStage }
$bundle = Join-Path $WorkDir 'dist\Folio'
& (Join-Path $bundle 'Folio-worker.exe') --self-test
if ($LASTEXITCODE -ne 0) { throw 'The bundled application failed its offline self-test.' }
$version = (Get-Content -Raw -LiteralPath (Join-Path $repository 'frontend\package.json') | ConvertFrom-Json).version
$fileVersion = (Get-Item -LiteralPath (Join-Path $bundle 'Folio.exe')).VersionInfo.FileVersion
& $Iscc "/DAppVersion=$version" "/DFileVersion=$fileVersion" "/DBundleDir=$bundle" "/DRetiredAssets=$stage\retired-assets.iss" "/DReleaseDir=$OutputDir" (Join-Path $PSScriptRoot 'installer.iss')
if ($LASTEXITCODE -ne 0) { throw 'Installer compilation failed.' }
$installer = Join-Path $OutputDir "Folio-$version-windows-x64-setup.exe"
$digest = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText((Join-Path $OutputDir 'SHA256SUMS.txt'), "$digest  $([IO.Path]::GetFileName($installer))`n", [Text.UTF8Encoding]::new($false))
if ($UpdateSigningKey) {
    & $buildPython (Join-Path $PSScriptRoot 'sign_update.py') $installer --key $UpdateSigningKey
    if ($LASTEXITCODE -ne 0) { throw 'Update signing failed.' }
} else {
    Write-Warning 'Unsigned build. Automatic update clients require the matching .exe.sig file.'
}
Write-Host "Built $installer"
