# 检测站 · 更新上游检测项目（git pull --depth 1）
param(
    [string]$Root = ""
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($Root)) {
    $Root = Split-Path -Parent $PSScriptRoot
}
$Root = (Resolve-Path $Root).Path

Write-Host ""
Write-Host "检测站 · 更新上游项目" -ForegroundColor Cyan
Write-Host ""

& (Join-Path $PSScriptRoot "setup-upstreams.ps1") -Root $Root -Update