#!/usr/bin/env bash
# GitHub Codespaces 在线体验环境初始化：
# 只安装两个轻量检测项目（ccfingerprint、relaycheck），其余项目请在本地安装。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "[1/3] 检查 Python 报告中心"
python -m py_compile 报告中心/server.py

clone_if_missing() {
    local dir="$1" repo="$2" name="$3"
    if [ -d "$dir/.git" ]; then
        echo "  - $name 已存在，跳过"
    else
        echo "  - 克隆 $name"
        mkdir -p "$(dirname "$dir")"
        git clone --depth 1 "$repo" "$dir"
    fi
}

echo "[2/3] 拉取在线体验支持的轻量检测项目"
clone_if_missing "02-hybrid/ccfingerprint" "https://github.com/HoneyMeta/ccfingerprint.git" "ccfingerprint"
clone_if_missing "05-others/relaycheck" "https://github.com/YanYunCY/relaycheck.git" "relaycheck"

echo "[3/3] 安装 ccfingerprint 的运行依赖（commander）"
if [ -f "02-hybrid/ccfingerprint/package.json" ]; then
    (cd "02-hybrid/ccfingerprint" && npm install --omit=dev --no-audit --no-fund) || {
        echo "[警告] ccfingerprint 依赖安装失败，在线检测将只支持 relaycheck" >&2
    }
fi

echo ""
echo "在线体验环境就绪："
echo "  - ccfingerprint：可真实检测（需填写你的 API Key）"
echo "  - relaycheck：可真实检测（需填写你的 API Key）"
echo "  - 其余项目：请在本地安装（scripts/setup-upstreams.ps1）"
echo ""