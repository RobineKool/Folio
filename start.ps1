param([string]$Python = 'python')

$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
try {
    & (Join-Path $projectRoot 'setup.ps1') -Python $Python -IfNeeded
    $pythonExe = Join-Path $projectRoot '.venv\Scripts\pythonw.exe'
    Start-Process -FilePath $pythonExe -ArgumentList ('"' + (Join-Path $projectRoot 'run.py') + '"') -WorkingDirectory $projectRoot -WindowStyle Hidden
    Write-Host 'Folio is starting at http://127.0.0.1:8765/ . Use the tray menu to exit.'
} catch {
    Write-Host ('Folio could not start: ' + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
