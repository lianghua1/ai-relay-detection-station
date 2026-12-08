param(
    [string]$TargetTriple = "x86_64-pc-windows-gnu"
)

$ErrorActionPreference = "Stop"
$Desktop = Split-Path -Parent $PSScriptRoot
$Center = Split-Path -Parent $Desktop
$Python = Join-Path (Split-Path -Parent $Center) "_env\Scripts\python.exe"
if (-not (Test-Path $Python)) { $Python = "python" }
$Binaries = Join-Path $Desktop "src-tauri\binaries"
$Build = Join-Path $Desktop "build\pyinstaller"

& $Python -m PyInstaller --noconfirm --clean --onefile --name report-center `
    --icon (Join-Path $Desktop "src-tauri\icons\icon.ico") `
    --add-data "$Center\index.html;." `
    --distpath $Binaries `
    --workpath $Build `
    --specpath (Join-Path $Desktop "build") `
    (Join-Path $Center "server.py")

$Exe = Join-Path $Binaries "report-center.exe"
Copy-Item $Exe (Join-Path $Binaries ("report-center-" + $TargetTriple + ".exe")) -Force
Write-Host "sidecar ready: $Exe"