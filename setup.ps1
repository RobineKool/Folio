param([string]$Python = 'python', [switch]$IfNeeded)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scripts\source-environment.ps1')
# Serialize preparation, including a simultaneous second double-click or manual repair.
$mutex = [Threading.Mutex]::new($false, ('Local\Folio-Source-' + (Get-FolioTextHash ($PSScriptRoot.ToUpperInvariant()))))
Push-Location -LiteralPath $PSScriptRoot
try {
    try { $null = $mutex.WaitOne() } catch [Threading.AbandonedMutexException] { }
    $plan = Get-FolioSourcePlan $PSScriptRoot
    if (-not $IfNeeded) {
        $plan.Python = $plan.Npm = $plan.Build = 'manual setup requested'
    } elseif ($plan.Npm -and -not $plan.Build) {
        $plan.Build = 'frontend dependencies refreshed'
    }
    if (-not ($plan.Python -or $plan.Build)) {
        if ($plan.Migrate) { Save-FolioSourceReady $PSScriptRoot $plan.State }
        return
    }
    if ($plan.PythonMissing -or -not $IfNeeded) {
        $pythonCommand = Get-Command $Python -ErrorAction SilentlyContinue
        if (-not $pythonCommand) { throw 'Install 64-bit Python 3.12+ or pass -Python with its executable path.' }
        & $pythonCommand.Source -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) and sys.maxsize > 2**32 else 1)'
        if ($LASTEXITCODE -ne 0) { throw '64-bit Python 3.12+ is required.' }
    }
    if ($plan.Build) {
        if (-not (Get-Command node -ErrorAction SilentlyContinue) -or -not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
            throw 'Install Node.js 22.18+ (including npm) and add it to PATH.'
        }
        & node -e 'const [major,minor]=process.versions.node.split(/\./).map(Number); process.exit(major>22 || major===22 && minor>=18 ? 0 : 1)'
        if ($LASTEXITCODE -ne 0) { throw 'Node.js 22.18+ is required.' }
    }
    $readyFile = Join-Path $PSScriptRoot '.venv\folio-source-ready.json'
    if (Test-Path -LiteralPath $readyFile) { Remove-Item -LiteralPath $readyFile }
    if ($plan.PythonMissing) {
        & $pythonCommand.Source -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Failed to create Python environment.' }
    }
    if ($plan.Python) {
        Write-Host "Preparing Python dependencies: $($plan.Python)."
        & .\.venv\Scripts\python.exe -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) and sys.maxsize > 2**32 else 1)'
        if ($LASTEXITCODE -ne 0) { throw 'Existing .venv requires 64-bit Python 3.12+.' }
        & .\.venv\Scripts\python.exe -m pip --disable-pip-version-check install -r requirements.lock.txt
        if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }
        & .\.venv\Scripts\python.exe -m pip check
        if ($LASTEXITCODE -ne 0) { throw 'Python dependency validation failed.' }
    }
    if ($plan.Build) {
        Push-Location frontend
        try {
            if ($plan.Npm) {
                Write-Host "Installing frontend dependencies: $($plan.Npm)."
                & npm.cmd ci --no-fund
                if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
            }
            Write-Host "Building the frontend: $($plan.Build)."
            & npm.cmd run build
            if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
        } finally { Pop-Location }
    }
    foreach ($file in '.venv\Scripts\python.exe', '.venv\Scripts\pythonw.exe', 'frontend\dist\index.html') {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Setup output is missing: $file" }
    }
    Save-FolioSourceReady $PSScriptRoot $plan.State
    Write-Host 'Folio environment is ready.'
} finally {
    Pop-Location
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
