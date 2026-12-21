# Builds the release exe the way CI does (roadmap 30), so a build of the same commit on another Windows can be compared by sha256:
# crates fetched against Cargo.lock first, then an offline build with this computer's paths remapped and no link timestamp.
# The sum matches only with the MSVC version in the CI log (printed below); Visual Studio Installer can install that version.
# Prints the sha256 of target/release/alethite-engine.exe last.
$ErrorActionPreference = 'Stop'
# the window's folder and its env stay as they were: CARGO_ENCODED_RUSTFLAGS outranks RUSTFLAGS in a later cargo run
$oldFlags = $env:CARGO_ENCODED_RUSTFLAGS
Push-Location $PSScriptRoot
try {
    # link.exe stamps its version into the PE header and links the CRT start-up code of its own MSVC folder
    rustc -V
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    $vs = if (Test-Path $vswhere) { & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath }
    # in a Developer PowerShell cargo links with that window's MSVC, not the newest installed one
    $msvc = if ($env:VCToolsVersion) { $env:VCToolsVersion } elseif ($vs) { Get-Content (Join-Path $vs 'VC\Auxiliary\Build\Microsoft.VCToolsVersion.default.txt') -ErrorAction Ignore }
    "MSVC $(if ($msvc) { $msvc } else { 'version not found' })"
    $cargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $env:USERPROFILE '.cargo' }
    $src = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
    # the encoded form keeps a path with spaces whole; /Brepro: link.exe writes a hash, not the time, into the PE header
    $env:CARGO_ENCODED_RUSTFLAGS = @("--remap-path-prefix=$cargoHome=/cargo", "--remap-path-prefix=$src=/src", '-C', 'link-arg=/Brepro') -join [char]0x1f
    cargo fetch --locked
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    cargo build --release --locked --offline
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    (Get-FileHash target/release/alethite-engine.exe -Algorithm SHA256).Hash.ToLower()
} finally {
    $env:CARGO_ENCODED_RUSTFLAGS = $oldFlags
    Pop-Location
}
