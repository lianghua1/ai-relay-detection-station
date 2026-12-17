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
            # 上次更新被打断（关窗口 / 超时杀进程）会留下 .git\*.lock；git 只会报
            # "Unable to create ...: File exists" 然后退出，自己不会清理。清掉闲置锁；
            # 只处理超过 120 秒的，避免误删并发进程正在持有的锁。
            foreach ($lockName in @("shallow.lock", "index.lock", "HEAD.lock",
                                    "config.lock", "packed-refs.lock", "FETCH_HEAD.lock")) {
                $lockPath = Join-Path $target ".git\$lockName"
                if (Test-Path $lockPath) {
                    $idle = ((Get-Date) - (Get-Item $lockPath).LastWriteTime).TotalSeconds
                    if ($idle -gt 120) {
                        Remove-Item $lockPath -Force -ErrorAction SilentlyContinue
                        Write-Host "         已清理中断遗留的锁: $lockName (闲置 $([int]$idle)s)" -ForegroundColor DarkGray
                    }
                }
            }
            # 不传 --depth 1：每轮按深度 1 重新截断等于重写 shallow 边界，中断一次
            # 就会留下坏边界 + 残留锁。浅仓库增量 pull 本身只拉旧 tip 之上的提交。
            git -C $target pull --no-rebase --ff-only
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