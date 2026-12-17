#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检测站 · 报告中心 MCP —— 薄客户端，转发本地报告中心只读接口。

零第三方依赖；只读：不发起检测、不删改。默认 127.0.0.1:8795；连不上时
自动拉起本地 server.py 并重试，避免端点错配导致工具"时好时坏"。
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE = os.environ.get("REPORT_CENTER_URL", "http://127.0.0.1:8795").rstrip("/")
BATCH_RE = re.compile(r"(\d{8}-\d{6})")
ICON = {"bad": "🔴", "warn": "🟠", "ok": "✅", "na": "⚪"}
ORDER = {"bad": 0, "warn": 1, "ok": 2, "na": 3}

_STARTED = False  # 本次 MCP 进程内是否已尝试拉起服务


def _port_from_base():
    try:
        return urllib.parse.urlparse(BASE).port or 8795
    except Exception:
        return 8795


def _ensure_server():
    """检测不到报告中心时，自动以后台进程拉起 server.py（幂等，最多一次）。"""
    global _STARTED
    if _STARTED:
        return
    _STARTED = True
    try:
        urllib.request.urlopen(BASE + "/api/health", timeout=2).read()
        return  # 已经在跑
    except Exception:
        pass
    here = os.path.dirname(os.path.abspath(__file__))
    py = os.path.join(os.path.dirname(here), "_env", "Scripts", "python.exe")
    if not os.path.isfile(py):
        py = sys.executable
    server = os.path.join(here, "server.py")
    if not os.path.isfile(server):
        return
    env = os.environ.copy()
    env["REPORT_CENTER_PORT"] = str(_port_from_base())
    env["PYTHONIOENCODING"] = "utf-8"
    log = os.path.join(os.path.dirname(here), "data", "report-center.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    try:
        out = open(log, "ab")
        subprocess.Popen(
            [py, "-u", server, "--no-browser"],
            env=env, stdout=out, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            close_fds=True,
        )
    except Exception:
        return
    # 等服务起来，最多 ~8 秒
    for _ in range(16):
        time.sleep(0.5)
        try:
            urllib.request.urlopen(BASE + "/api/health", timeout=1).read()
            return
        except Exception:
            continue


def api(path):
    _ensure_server()
    try:
        with urllib.request.urlopen(BASE + path, timeout=25) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.URLError as e:
        raise RuntimeError(f"无法连接报告中心 {BASE}（已尝试自动拉起），请手动运行 报告中心/启动.bat（{e.reason}）")


def batch_of(name):
    m = BATCH_RE.search(name)
    return m.group(1) if m else ""


def all_reports():
    return api("/api/reports?force=1").get("reports") or []


def latest_text():
    reps = all_reports()
    if not reps:
        return "报告中心暂无报告。"
    key = max(batch_of(r["file"]) for r in reps)
    batch = sorted(
        (r for r in reps if batch_of(r["file"]) == key),
        key=lambda r: ORDER.get((r.get("assessment") or {}).get("level"), 9),
    )
    out = [f"# 最新一轮检测 · {key}", f"本批 {len(batch)} 份 / 库内共 {len(reps)} 份"]
    try:
        t = (api("/api/detect/status").get("state") or {}).get("target") or {}
        if t.get("model"):
            out.append(
                f"检测对象：{t.get('baseUrl', '')} · {t.get('model')}"
                f"（{t.get('mode', '')} / {t.get('protocol', '')}）"
            )
    except Exception:
        pass
    out.append("")
    for r in batch:
        a = r.get("assessment") or {}
        lvl = a.get("level", "na")
        proj = r["file"].split("/")[-2] if "/" in r["file"] else r["file"]
        hl = (a.get("headline") or r.get("summary") or "").strip().replace("\n", " ")
        out.append(f"{ICON.get(lvl, '⚪')} [{lvl}] {proj} — {hl}")
        for f in a.get("findings") or []:
            if f.get("severity") == "bad":
                out.append(f"    · 关键：{f.get('title')}")
    out.append("")
    out.append("深挖某份原文：调用 get_report_detail(project=上面的项目名)。")
    return "\n".join(out)


def detail_text(project, batch=None, max_chars=12000):
    reps = all_reports()
    if not reps:
        return "报告中心暂无报告。"
    key = batch or max(batch_of(r["file"]) for r in reps)
    pool = [r for r in reps if batch_of(r["file"]) == key]
    hit = next((r for r in pool if project and project in r["file"]), None)
    if not hit:
        names = "、".join(sorted({r["file"].split("/")[-2] for r in pool}))
        raise ValueError(f"批次 {key} 内找不到含「{project}」的报告。可选：{names}")
    d = api("/api/reports/detail?id=" + urllib.parse.quote(hit["id"]))
    body = d.get("raw") or json.dumps(d.get("assessment") or d, ensure_ascii=False, indent=2)
    if len(body) > max_chars:
        body = body[:max_chars] + f"\n…（已截断，原文共 {len(body)} 字符）"
    a = d.get("assessment") or {}
    head = f"# {d.get('title') or hit['file']}\n文件：{hit['file']}\n判定：{a.get('label', '')} {d.get('verdict', '')}\n"
    return head + "\n" + body


TOOLS = [
    {
        "name": "get_latest_report",
        "description": "获取 AI 中转检测站最新一轮检测的汇总：目标站点/模型，以及各项目按严重度排序的结论与关键发现。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_report_detail",
        "description": "读取最新一轮中某份检测报告的原始内容（按项目名定位，如 dubias、casbin-gateway）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "项目名或文件名片段，如 casbin-gateway"},
                "batch": {"type": "string", "description": "可选，批次号 YYYYMMDD-HHMMSS，缺省为最新批次"},
            },
            "required": ["project"],
        },
    },
]


def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(req):
    mid, method = req.get("id"), req.get("method")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "report-center", "version": "1.0.0"},
        }}
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        p = req.get("params") or {}
        args = p.get("arguments") or {}
        try:
            if p.get("name") == "get_latest_report":
                text = latest_text()
            elif p.get("name") == "get_report_detail":
                text = detail_text(args.get("project", ""), args.get("batch"))
            else:
                raise ValueError(f"未知工具：{p.get('name')}")
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": text}], "isError": False}}
        except Exception as e:
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": f"⚠️ {e}"}], "isError": True}}
    if mid is not None:
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return None


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        resp = handle(req)
        if resp:
            send(resp)


if __name__ == "__main__":
    main()
