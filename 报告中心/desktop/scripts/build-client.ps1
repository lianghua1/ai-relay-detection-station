$ErrorActionPreference = "Stop"

$Desktop = Split-Path -Parent $PSScriptRoot
$Llvm = Join-Path $Desktop "build\llvm\llvm-mingw-20261202-ucrt-x86_64"

if (-not (Test-Path (Join-Path $Llvm "bin\clang.exe"))) {
    throw "llvm-mingw not found: $Llvm"
}

$env:PATH = (Join-Path $Llvm "bin") + ";" + $env:PATH
$env:RUSTUP_TOOLCHAIN = "stable-x86_64-pc-windows-gnu"
$env:CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER = (Join-Path $Llvm "bin\clang.exe")
$env:CARGO_HTTP_PROXY = "http://127.0.0.1:7897"
$env:HTTPS_PROXY = "http://127.0.0.1:7897"
$env:HTTP_PROXY = "http://127.0.0.1:7897"

& (Join-Path $PSScriptRoot "build-sidecar.ps1") -TargetTriple "x86_64-pc-windows-gnu"

Push-Location $Desktop
try {
    & node "node_modules\@tauri-apps\cli\tauri.js" build --target x86_64-pc-windows-gnu
    if ($LASTEXITCODE -ne 0) { throw "tauri build failed: $LASTEXITCODE" }
}
finally {
    Pop-Location
}

$Installer = Join-Path $Desktop "src-tauri\target\x86_64-pc-windows-gnu\release\bundle\nsis\检测站报告中心_1.0.0_x64-setup.exe"
Write-Host "installer ready: $Installer"