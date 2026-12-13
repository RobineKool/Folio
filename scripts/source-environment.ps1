# Local receipts for the source launcher. Hash bytes directly on Windows PowerShell 5.1 and PowerShell 7.
function Get-FolioTextHash([string]$Text) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text))).Replace('-', '')
    } finally { $sha.Dispose() }
}

function Get-FolioSourcePlan([string]$ProjectRoot) {
    $marker = Join-Path $ProjectRoot '.venv\folio-source-ready.json'
    $saved = $null
    if (Test-Path -LiteralPath $marker -PathType Leaf) {
        try { $saved = Get-Content -LiteralPath $marker -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop }
        catch { Write-Host 'The local setup record could not be read.' }
    }
    $frontend = Join-Path $ProjectRoot 'frontend'
    $inputs = @((Get-Item -LiteralPath (Join-Path $ProjectRoot 'requirements.lock.txt')))
    $inputs += @(Get-ChildItem -LiteralPath $frontend -File | Where-Object {
        $_.Extension -in @('.json', '.ts', '.js', '.mjs', '.html', '.css')
    })
    $inputs += @(Get-ChildItem -LiteralPath (Join-Path $frontend 'src') -File -Recurse)
    $hashes = @{}
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        foreach ($file in $inputs) {
            $name = $file.FullName.Substring($ProjectRoot.Length).Replace('\', '/')
            $stream = [IO.File]::OpenRead($file.FullName)
            try { $digest = $sha.ComputeHash($stream) } finally { $stream.Dispose() }
            $hashes[$name] = [BitConverter]::ToString($digest).Replace('-', '')
        }
    } finally { $sha.Dispose() }

    [string[]]$names = $hashes.Keys
    [Array]::Sort($names, [StringComparer]::Ordinal)
    $webInputs = foreach ($name in $names) {
        if ($name.StartsWith('/frontend/')) { $name + ':' + $hashes[$name] }
    }
    $state = @{
        schema = 2
        python = $hashes['/requirements.lock.txt']
        npm = Get-FolioTextHash ($hashes['/frontend/package.json'] + ':' + $hashes['/frontend/package-lock.json'])
        frontend = Get-FolioTextHash ($webInputs -join "`n")
    }
    $migrate = $false
    if ($saved.schema -eq 1) {
        # Validate the old receipt using the same sort as the original launcher.
        $legacy = foreach ($file in $inputs | Sort-Object FullName) {
            $name = $file.FullName.Substring($ProjectRoot.Length).Replace('\', '/')
            $name + ':' + $hashes[$name]
        }
        if ($saved.fingerprint -eq (Get-FolioTextHash ($legacy -join "`n"))) {
            $saved = $state
            $migrate = $true
        }
    }
    if ($saved.schema -ne 2) { $saved = $null }
    $pythonMissing = -not ((Test-Path -LiteralPath (Join-Path $ProjectRoot '.venv\Scripts\python.exe') -PathType Leaf) -and
                           (Test-Path -LiteralPath (Join-Path $ProjectRoot '.venv\Scripts\pythonw.exe') -PathType Leaf))
    $buildMissing = -not (Test-Path -LiteralPath (Join-Path $frontend 'dist\index.html') -PathType Leaf)
    $build = $buildMissing -or $saved.frontend -ne $state.frontend
    # A compiled frontend runs without node_modules. Check build tools only when a build is needed.
    $npmMissing = $build -and -not ((Test-Path -LiteralPath (Join-Path $frontend 'node_modules\.bin\tsc.cmd') -PathType Leaf) -and
                                    (Test-Path -LiteralPath (Join-Path $frontend 'node_modules\.bin\vite.cmd') -PathType Leaf))
    $plan = [pscustomobject]@{
        State = $state; Migrate = $migrate; PythonMissing = $pythonMissing
        Python = $null; Npm = $null; Build = $null
    }
    if (!$saved) {
        $plan.Python = $plan.Npm = $plan.Build = 'no matching setup record'
    } else {
        if ($saved.python -ne $state.python) { $plan.Python = 'requirements.lock.txt changed' }
        if ($saved.npm -ne $state.npm) { $plan.Npm = 'frontend package files changed' }
        if ($build) { $plan.Build = 'frontend inputs changed' }
    }
    if ($pythonMissing) { $plan.Python = 'local interpreter missing' }
    if ($npmMissing -and !$plan.Npm) { $plan.Npm = 'build tools missing from node_modules' }
    if ($buildMissing) { $plan.Build = 'dist/index.html missing' }
    return $plan
}

function Save-FolioSourceReady([string]$ProjectRoot, $State) {
    $path = Join-Path $ProjectRoot '.venv\folio-source-ready.json'
    $temp = $path + '.tmp'
    [IO.File]::WriteAllText($temp, ($State | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $temp -Destination $path -Force
}
