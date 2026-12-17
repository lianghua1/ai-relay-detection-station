$ErrorActionPreference = "Stop"

$Desktop = Split-Path -Parent $PSScriptRoot
$Llvm = Join-Path $Desktop "build\llvm\llvm-mingw-20261202-ucrt-x86_64"

if (-not (Test-Path (Join-Path $Llvm "bin\clang.exe"))) {
    throw "llvm-mingw not found: $Llvm"
}

$env:PATH = (Join-Path $Llvm "bin") + ";" + $env:PATH
$env:RUSTUP_TOOLCHAIN = "stable-x86_64-pc-windows-gnu"
$env:CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER = (Join-Path $Llvm "bin\clang.exe")

# 代理：原来写死 7897，端口一变 cargo 就断网。优先沿用当前环境，其次探测 7897，都没有就不设。
$Proxy = $env:HTTPS_PROXY
if (-not $Proxy) {
    $probe = New-Object System.Net.Sockets.TcpClient
    try {
        $probe.Connect("127.0.0.1", 7897)
        if ($probe.Connected) { $Proxy = "http://127.0.0.1:7897" }
    }
    catch { }
    finally { $probe.Close() }
}
if ($Proxy) {
    $env:CARGO_HTTP_PROXY = $Proxy
    $env:HTTPS_PROXY = $Proxy
    $env:HTTP_PROXY = $Proxy
}
else {
    Write-Host "no proxy detected, cargo will connect directly"
}

# PyInstaller 的读取线程会打一条 GBK 解码 traceback 到 stderr（UnicodeDecodeError），
# 在 $ErrorActionPreference="Stop" 下会被当成终止错误直接中断构建。这里降级为 Continue 并按退出码判断。
$ErrorActionPreference = "Continue"
& (Join-Path $PSScriptRoot "build-sidecar.ps1") -TargetTriple "x86_64-pc-windows-gnu"
if ($LASTEXITCODE -ne 0) { throw "sidecar build failed: $LASTEXITCODE" }
$ErrorActionPreference = "Stop"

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