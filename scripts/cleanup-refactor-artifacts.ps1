[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PlanPath,
    [string]$RepositoryRoot = (Split-Path -Parent $PSScriptRoot),
    [Parameter(Mandatory = $true)][string]$WorktreeRoot,
    [switch]$Apply
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Full-Path([string]$Path) {
    return [IO.Path]::GetFullPath($Path).TrimEnd([IO.Path]::DirectorySeparatorChar)
}
function Is-Within([string]$Path, [string]$Parent) {
    return $Path.Equals($Parent, [StringComparison]::OrdinalIgnoreCase) -or
        $Path.StartsWith($Parent + '\', [StringComparison]::OrdinalIgnoreCase)
}
function Assert-NoReparseAncestors([string]$Path) {
    $cursor = Get-Item -LiteralPath $Path -Force
    while ($null -ne $cursor) {
        if (($cursor.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Reparse point is not allowed: $($cursor.FullName)"
        }
        if ($cursor -is [IO.FileInfo]) { $cursor = $cursor.Directory }
        else { $cursor = $cursor.Parent }
    }
}
function Snapshot-Files([string]$Directory) {
    $stack = New-Object 'System.Collections.Generic.Stack[System.IO.DirectoryInfo]'
    $stack.Push((Get-Item -LiteralPath $Directory -Force))
    while ($stack.Count -gt 0) {
        $folder = $stack.Pop()
        foreach ($item in @(Get-ChildItem -LiteralPath $folder.FullName -Force)) {
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "Reparse point inside target: $($item.FullName)"
            }
            if ($item.PSIsContainer) { $stack.Push($item) }
            else { $item }
        }
    }
}

$canonical = Full-Path $RepositoryRoot
$worktree = Full-Path $WorktreeRoot
$planAbsolute = Full-Path $PlanPath
$plan = Get-Content -LiteralPath $planAbsolute -Raw -Encoding UTF8 | ConvertFrom-Json
if ($plan.schema -ne 1 -or (Full-Path $plan.canonical_repository) -ne $canonical -or
    (Full-Path $plan.worktree_repository) -ne $worktree) { throw 'Plan repository mismatch.' }
$allowed = @((Join-Path $canonical 'outputs'), (Join-Path $canonical 'tmp'),
             (Join-Path $worktree 'outputs'), (Join-Path $worktree 'tmp'))
$allowed = @($allowed | ForEach-Object { Full-Path $_ })
if (@($plan.allowed_roots).Count -ne 4 -or
    @($plan.allowed_roots | Where-Object { (Full-Path $_) -notin $allowed }).Count -ne 0) {
    throw 'Plan may target only the four specified outputs/tmp directories.'
}
$protected = @($plan.protected_paths | ForEach-Object { Full-Path $_ })

# Validate the entire target list before any deletion. The roots themselves are never targets.
foreach ($unit in $plan.units) {
    $root = Full-Path $unit.root
    $target = Full-Path (Join-Path $root $unit.relative)
    if ($root -notin $allowed -or $target -eq $root -or -not (Is-Within $target $root)) { throw "Unsafe target: $target" }
    foreach ($keep in $protected) {
        if ((Is-Within $target $keep) -or (Is-Within $keep $target)) { throw "Protected target overlap: $target" }
    }
    if ($unit.kind -notin @('file', 'directory')) { throw 'Unknown target kind.' }
    foreach ($file in $unit.files) {
        $child = if ($unit.kind -eq 'file') { $target } else { Full-Path (Join-Path $target $file.relative) }
        if (-not (Is-Within $child $target)) { throw 'Invalid expected file path.' }
    }
}

Write-Output ('Plan: {0} units, {1} files, {2:N2} GiB' -f @($plan.units).Count, $plan.planned_files, ($plan.planned_bytes / 1GB))
foreach ($row in $plan.by_root) {
    Write-Output ('{0}: {1:N2} -> approximately {2:N2} GiB' -f $row.root, ($row.before_bytes / 1GB), ($row.estimated_after_bytes / 1GB))
}
if (-not $Apply) {
    Write-Output 'Preview only. Supply -Apply to delete only these inventoried files.'
    return
}

foreach ($repo in @($canonical, $worktree)) {
    Assert-NoReparseAncestors $repo
    $status = & git -C $repo status --porcelain --untracked-files=no
    if ($LASTEXITCODE -ne 0 -or $status) { throw "Commit tracked changes before cleanup: $repo" }
    $tracked = & git -C $repo ls-files -- tmp outputs
    if ($LASTEXITCODE -ne 0 -or $tracked) { throw "Tracked files exist under a cleanup root: $repo" }
}

# Protect processes using a specific target; never stop any process or unmount a VM disk.
$processes = @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -match '^(Folio|Folio-worker|python|pythonw|node|cargo|rustc|ISCC|chrome|msedge)\.exe$'
})
$auditPath = Join-Path (Split-Path -Parent $planAbsolute) ('deletion-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.jsonl')
$deletedBytes = [int64]0
$deletedFiles = 0
$skipped = 0
$failed = 0
$index = 0
foreach ($unit in $plan.units) {
    $index++
    $target = Full-Path (Join-Path $unit.root $unit.relative)
    $record = [ordered]@{ path = $target; state = ''; expected_bytes = [int64]$unit.bytes }
    try {
        if (-not (Test-Path -LiteralPath $target)) {
            $record.state = 'already_absent'; $skipped++
        } else {
            Assert-NoReparseAncestors $target
            foreach ($process in $processes) {
                if (($process.ExecutablePath -and (Is-Within (Full-Path $process.ExecutablePath) $target)) -or
                    ($process.CommandLine -and $process.CommandLine.IndexOf($target, [StringComparison]::OrdinalIgnoreCase) -ge 0)) {
                    throw "Active process $($process.ProcessId) protects target."
                }
            }
            $expected = @{}
            foreach ($file in $unit.files) { $expected[$file.relative.Replace('/', '\')] = $file }
            $actual = @(if ($unit.kind -eq 'file') { Get-Item -LiteralPath $target -Force } else { Snapshot-Files $target })
            if ($actual.Count -ne $expected.Count) { throw 'Target file list changed since inventory.' }
            foreach ($item in $actual) {
                $relative = if ($unit.kind -eq 'file') { '' } else { $item.FullName.Substring($target.Length + 1) }
                if (-not $expected.ContainsKey($relative)) { throw 'Unexpected file appeared.' }
                $old = $expected[$relative]
                if ($item.Length -ne [int64]$old.bytes -or $item.LastWriteTimeUtc.ToFileTimeUtc() -ne [int64]$old.filetime) {
                    throw 'File changed since inventory.'
                }
            }
            # Absolute target, root boundaries, protected paths and all children checked above.
            if ($unit.kind -eq 'directory') { Remove-Item -LiteralPath $target -Recurse -Force -ErrorAction Stop }
            else { Remove-Item -LiteralPath $target -Force -ErrorAction Stop }
            if (Test-Path -LiteralPath $target) { throw 'Target still exists after removal.' }
            $deletedBytes += [int64]$unit.bytes; $deletedFiles += $expected.Count; $record.state = 'deleted'
        }
    } catch {
        $record.state = 'skipped_or_failed'; $record['error'] = $_.Exception.Message; $failed++
    }
    $record | ConvertTo-Json -Compress | Add-Content -LiteralPath $auditPath -Encoding UTF8
    if ($index % 250 -eq 0) { Write-Output ("Processed $index / $(@($plan.units).Count) units") }
}
$result = [ordered]@{
    completed_at_utc = [DateTime]::UtcNow.ToString('o'); deleted_bytes = $deletedBytes;
    deleted_files = $deletedFiles; already_absent_units = $skipped; skipped_or_failed_units = $failed;
    audit_path = $auditPath; daily_data_targeted = $false
}
$resultPath = Join-Path (Split-Path -Parent $planAbsolute) ('result-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.json')
$result | ConvertTo-Json | Set-Content -LiteralPath $resultPath -Encoding UTF8
$result | ConvertTo-Json -Compress | Write-Output
