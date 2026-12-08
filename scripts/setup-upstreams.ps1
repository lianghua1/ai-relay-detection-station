# 检测站 · 拉取上游检测项目
# 依据 upstreams.json 清单，从各项目官方仓库克隆（--depth 1），保持目录结构。
param(
    [string]$Root = "",
    [switch]$Update
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($Root)) {
    $Root = Split-Path -Parent $PSScriptRoot
}
$Root = (Resolve-Path $Root).Path

$ManifestPath = Join-Path $Root "upstreams.json"
if (-not (Test-Path $ManifestPath)) {
    Write-Host "[ERROR] 找不到 upstreams.json: $ManifestPath" -ForegroundColor Red
    exit 1
}

$Manifest = Get-Content $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
Write-Host ""
Write-Host "检测站 · 上游项目同步" -ForegroundColor Cyan
Write-Host "目标目录: $Root"
Write-Host ""

$cloned = 0
$skipped = 0
$updated = 0

foreach ($item in $Manifest.upstreams) {
    $name = $item.name
    $target = Join-Path $Root $item.dir

    if (Test-Path (Join-Path $target ".git")) {
        if ($Update) {
            Write-Host "[UPDATE] $name" -ForegroundColor Yellow
            git -C $target pull --depth 1 --ff-only
            if ($LASTEXITCODE -ne 0) {
                Write-Host "         更新失败，保留现有版本: $($item.dir)" -ForegroundColor DarkYellow
            } else {
                $updated++
            }
        } else {
            Write-Host "[SKIP]   $name (已存在: $($item.dir))" -ForegroundColor DarkGray
            $skipped++
        }
        continue
    }

    $parent = Split-Path -Parent $target
    New-Item -ItemType Directory -Force -Path $parent | Out-Null

    Write-Host "[CLONE]  $name -> $($item.dir)" -ForegroundColor Green
    git clone --depth 1 $item.repo $target
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR]  克隆失败: $($item.repo)" -ForegroundColor Red
        exit 1
    }

    # dubias 的 .gitattributes 可能把数据文件转成 CRLF，导致 SHA 校验失败。
    # 在 .git/info/attributes 里关闭该目录的文本转换，并从 git blob 恢复原始文件。
    if ($name -eq "dubias") {
        $attrFile = Join-Path $target ".git/info/attributes"
        $attrDir = Split-Path -Parent $attrFile
        if (-not (Test-Path $attrDir)) { New-Item -ItemType Directory -Force -Path $attrDir | Out-Null }
        Add-Content -Path $attrFile -Value "data/** -text" -Encoding ASCII
        Push-Location $target
        try {
            git checkout-index -a -f
        } finally {
            Pop-Location
        }
        Write-Host "         已处理 dubias 换行符问题 (data/** -text)" -ForegroundColor DarkGray
    }

    $cloned++
}

Write-Host ""
Write-Host "完成：新克隆 $cloned 个，跳过 $skipped 个，更新 $updated 个。" -ForegroundColor Cyan
Write-Host ""
Write-Host "后续步骤：" -ForegroundColor Cyan
Write-Host "  1. 按各项目 README 安装依赖（Python / Node / Go / Bun）"
Write-Host "  2. 双击根目录的 启动菜单.bat，选 0 进入报告中心"
Write-Host ""