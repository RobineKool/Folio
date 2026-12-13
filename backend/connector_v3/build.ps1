param([string]$Cargo = 'cargo', [string]$Project = (Join-Path $PSScriptRoot 'examples/paged'))
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath $Project).Path
$sourceRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$cargoDirectory = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $env:USERPROFILE '.cargo' }
$rustupDirectory = if ($env:RUSTUP_HOME) { $env:RUSTUP_HOME } else { Join-Path $env:USERPROFILE '.rustup' }
$previousFlags = $env:CARGO_ENCODED_RUSTFLAGS
try {
    # rustc uses the last matching prefix. Map nested worktrees and registries last.
    $prefixes = @{}
    $prefixes[$env:USERPROFILE] = '/user'
    $prefixes[$sourceRoot] = '/folio'
    $prefixes[[IO.Path]::GetFullPath($cargoDirectory)] = '/cargo'
    $prefixes[[IO.Path]::GetFullPath($rustupDirectory)] = '/rustup'
    $flags = foreach ($entry in $prefixes.GetEnumerator() | Sort-Object { $_.Key.Length }) {
        "--remap-path-prefix=$($entry.Key)=$($entry.Value)"
    }
    $env:CARGO_ENCODED_RUSTFLAGS = ((@($previousFlags) + $flags | Where-Object { $_ }) -join [char]31)
    & $Cargo build --locked --manifest-path (Join-Path $projectRoot 'Cargo.toml') --target wasm32-unknown-unknown --release
    if ($LASTEXITCODE -ne 0) { throw 'Connector build failed.' }
    Copy-Item -LiteralPath (Join-Path $projectRoot 'target/wasm32-unknown-unknown/release/folio_connector_example.wasm') -Destination (Join-Path $projectRoot 'connector.wasm')
} finally {
    $env:CARGO_ENCODED_RUSTFLAGS = $previousFlags
}
