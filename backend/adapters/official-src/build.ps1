param([string]$Cargo = 'cargo')

$ErrorActionPreference = 'Stop'
$sourceRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..\..')).Path
$cargoDirectory = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $env:USERPROFILE '.cargo' }
$rustupDirectory = if ($env:RUSTUP_HOME) { $env:RUSTUP_HOME } else { Join-Path $env:USERPROFILE '.rustup' }
$previousFlags = $env:CARGO_ENCODED_RUSTFLAGS
try {
    # Unit-separated arguments support paths containing spaces, unlike RUSTFLAGS.
    $pathFlags = @(
        "--remap-path-prefix=$sourceRoot=/folio",
        "--remap-path-prefix=$cargoDirectory=/cargo",
        "--remap-path-prefix=$rustupDirectory=/rustup",
        "--remap-path-prefix=$env:USERPROFILE=/user"
    )
    $prefix = if ($previousFlags) { $previousFlags + [char]31 } else { '' }
    $env:CARGO_ENCODED_RUSTFLAGS = $prefix + ($pathFlags -join [char]31)
    & $Cargo build --locked --manifest-path (Join-Path $PSScriptRoot 'Cargo.toml') --target wasm32-unknown-unknown --release
    if ($LASTEXITCODE -ne 0) { throw 'Wasm build failed.' }
} finally {
    $env:CARGO_ENCODED_RUSTFLAGS = $previousFlags
}
