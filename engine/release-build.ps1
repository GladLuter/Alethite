# Builds the release exe the way CI does (roadmap 30), so a build of the same commit on another Windows can be compared by sha256:
# crates fetched against Cargo.lock first, then an offline build with this computer's paths remapped and no link timestamp.
# Prints the sha256 of target/release/alethite-engine.exe last.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$cargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $env:USERPROFILE '.cargo' }
$src = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
# the encoded form keeps a path with spaces whole; /Brepro: link.exe writes a hash, not the time, into the PE header
$env:CARGO_ENCODED_RUSTFLAGS = @("--remap-path-prefix=$cargoHome=/cargo", "--remap-path-prefix=$src=/src", '-C', 'link-arg=/Brepro') -join [char]0x1f
cargo fetch --locked
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
cargo build --release --locked --offline
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
(Get-FileHash target/release/alethite-engine.exe -Algorithm SHA256).Hash.ToLower()
