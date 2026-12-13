[CmdletBinding()]
param([string]$ToolsRoot = $env:FOLIO_TOOLS_ROOT)

# Return paths only. No PATH/profile changes, installation or program execution.
$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
$roots = @()
if ($ToolsRoot) { $roots += [IO.Path]::GetFullPath($ToolsRoot) }
$roots += (Join-Path $repository 'tmp')
# A linked worktree can share tools with its canonical repository.
$commonDirectory = & git -C $repository rev-parse --path-format=absolute --git-common-dir 2>$null
if ($LASTEXITCODE -eq 0 -and $commonDirectory) {
    $roots += (Join-Path (Split-Path -Parent $commonDirectory) 'tmp')
}

function Find-Tool([string]$RelativePath) {
    foreach ($root in $roots | Select-Object -Unique) {
        $candidate = Join-Path $root $RelativePath
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return [IO.Path]::GetFullPath($candidate)
        }
    }
    return $null
}

$python = Find-Tool 'python\python.exe'
$cargo = Find-Tool 'connector-toolchain\cargo\bin\cargo.exe'
$rustup = Find-Tool 'connector-toolchain\cargo\bin\rustup.exe'
$gitleaks = Find-Tool 'gitleaks\gitleaks.exe'
$cargoHome = if ($cargo) { Split-Path -Parent (Split-Path -Parent $cargo) } else { $null }
$rustupHome = if ($cargoHome) { Join-Path (Split-Path -Parent $cargoHome) 'rustup' } else { $null }

[PSCustomObject]@{
    Python = $python
    Cargo = $cargo
    Rustup = $rustup
    CargoHome = $cargoHome
    RustupHome = $rustupHome
    Gitleaks = $gitleaks
    Guide = Join-Path $repository 'docs\maintenance\public-release.md'
}
