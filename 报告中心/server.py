"""检测站 · 报告中心

扫描 D:\\检测站 下所有项目产出的检测报告，用一个网页统一展示。
零第三方依赖，只用 Python 标准库。

接口：
  GET  /                     报告中心页面
  GET  /api/reports          扫描并返回全部报告摘要
  GET  /api/reports/detail   单份报告原文（?id=...）
  POST /api/reports/batch    批量取原文（{"ids": [...]}）
  POST /api/reports/meta     保存报告备注 / 标记（{"id", "note", "flag"}）
  POST /api/reports/delete   删除报告库内的报告（{"id": ...}）
  POST /api/open             在资源管理器中定位报告文件（{"id": "..."}）
  GET  /api/detect/projects  可网页发起的检测项目清单
  GET  /api/detect/status    最近检测会话与当前状态（?id=...）
  POST /api/detect/start     发起检测（baseUrl/apiKey/model/protocol/mode/claimedModel/projects）
  POST /api/detect/cancel    停止某个检测会话（{"id": ...}）
  GET  /api/profiles         常用 Key 存档
  POST /api/profiles/save|delete|touch
  POST /api/models           拉取站点模型列表（{"baseUrl", "apiKey"}）
"""

import base64
import ctypes
import fnmatch
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

def _arg_value(name):
    for index, arg in enumerate(sys.argv):
        if arg == name and index + 1 < len(sys.argv):
            return sys.argv[index + 1]
        if arg.startswith(name + "="):
            return arg.split("=", 1)[1]
    return None


FROZEN = getattr(sys, "frozen", False)
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else os.path.dirname(os.path.abspath(__file__))
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR) if FROZEN else APP_DIR
HERE = APP_DIR
STATION_ROOT = os.path.abspath(
    _arg_value("--station-root")
    or os.environ.get("REPORT_CENTER_STATION_ROOT")
    or os.path.dirname(HERE)
)
LIBRARY_DIR = os.path.join(STATION_ROOT, "报告库")
PORT = int(os.environ.get("REPORT_CENTER_PORT", "8790"))
HOST = os.environ.get("REPORT_CENTER_HOST", "127.0.0.1")
CHECK_HOST = "127.0.0.1" if HOST in ("0.0.0.0", "::") else HOST
# 只接受本机 Host / Origin 的请求，防 DNS rebinding 与跨站盲发。
# 反向代理部署时用 REPORT_CENTER_ALLOWED_HOSTS 显式加入域名（逗号分隔）。
ALLOWED_HOSTS = [h.strip().lower() for h in os.environ.get(
    "REPORT_CENTER_ALLOWED_HOSTS", "127.0.0.1,localhost,::1").split(",") if h.strip()]
MAX_BODY = 10 * 1024 * 1024

SKIP_DIRS = {
    "node_modules", "_env", "_tools", ".git", ".bun", "dist", "build", ".cache",
    "web", "docs", "data", "holdout", "sdk", "cli", "shared", "worker", "api",
    "assets", "__pycache__", ".venv", "venv", "site-packages", "coverage", ".next",
    "报告中心",
}
REPORT_EXT = {".json", ".jsonl", ".md", ".markdown", ".txt", ".html", ".htm"}
HINT = re.compile(r"(^|[-_.])(report|检测报告|检测结果|结论)([-_.]|$)", re.I)
RDIR = re.compile(r"(^|/)(reports?|meow_runs|results?|报告库)(/|$)", re.I)
NOISE = re.compile(r"technical|readme|changelog|contributing|license|notice|seed|fixture\.example", re.I)
MAX_DEPTH = 7
MAX_FILE = 4 * 1024 * 1024

_CACHE = {"at": 0.0, "payload": None}
_CACHE_TTL = 8.0
_LOCK = threading.Lock()


def to_posix(p):
    return p.replace(os.sep, "/")


def encode_id(rel):
    return base64.urlsafe_b64encode(rel.encode("utf-8")).decode("ascii").rstrip("=")


def decode_id(value):
    try:
        pad = "=" * (-len(value) % 4)
        rel = base64.urlsafe_b64decode(value + pad).decode("utf-8")
    except Exception:
        return None
    if not rel or ".." in rel or "\0" in rel:
        return None
    # 绝对路径：os.path.join 会把 STATION_ROOT 丢掉，必须直接拒
    if rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel):
        return None
    if os.path.splitext(rel)[1].lower() not in REPORT_EXT:
        return None
    return rel


def resolve_within_root(rel):
    """把相对路径安全映射到磁盘，任何跳出检测站根目录的结果一律拒绝。"""
    if not rel:
        return None
    root = os.path.realpath(STATION_ROOT)
    full = os.path.realpath(os.path.join(root, rel.replace("/", os.sep)))
    if full != root and not full.startswith(root + os.sep):
        return None
    if not os.path.isfile(full):
        return None
    return full


def pick(data, keys):
    """按顺序取第一个非空字段，支持 "target.model" 这种嵌套路径。"""
    for key in keys:
        value = data
        if "." in key:
            for part in key.split("."):
                value = value.get(part) if isinstance(value, dict) else None
                if value is None:
                    break
        else:
            value = data.get(key) if isinstance(data, dict) else None
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
    return None


def html_to_text(html):
    text = re.sub(r"<(script|style)[\s\S]*?</\1>", " ", html, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    for src, dst in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">")):
        text = text.replace(src, dst)
    return re.sub(r"\s+", " ", text).strip()


def first_heading(text):
    match = re.search(r"^#\s+(.+)$", text, re.M)
    if match:
        return match.group(1).strip()
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "---", "|", ">")):
            return line[:120]
    return "未命名报告"


def summarize(text, limit=300):
    clean = re.sub(r"```[\s\S]*?```", " ", text)  # 代码块整体丢弃，结论已单独提取
    clean = re.sub(r"^#+\s*.*$", " ", clean, flags=re.M)
    clean = re.sub(r"^\|.*$", " ", clean, flags=re.M)
    clean = re.sub(r"^>.*$", " ", clean, flags=re.M)
    # 跳过 **字段**：值 这类元数据行，否则摘要全是「检测时间/目标/模型」
    clean = re.sub(r"^\s*\*\*[^*]+\*\*\s*[:：].*$", " ", clean, flags=re.M)
    clean = re.sub(r"^\s*[-*]\s*\*\*[^*]+\*\*\s*[:：].*$", " ", clean, flags=re.M)
    clean = re.sub(r"\*\*(.+?)\*\*", r"\1", clean)  # 去掉粗体标记，保留文字
    clean = clean.replace("`", "")
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:limit] + ("…" if len(clean) > limit else "")


def scan_files():
    found = []
    for dirpath, dirnames, filenames in os.walk(STATION_ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        depth = dirpath[len(STATION_ROOT):].count(os.sep)
        if depth > MAX_DEPTH:
            dirnames[:] = []
            continue
        for name in filenames:
            ext = os.path.splitext(name)[1].lower()
            if ext not in REPORT_EXT:
                continue
            full = os.path.join(dirpath, name)
            rel = to_posix(os.path.relpath(full, STATION_ROOT))
            if NOISE.search(rel):
                continue
            in_library = rel.startswith("报告库/")
            if not (HINT.search(name) or RDIR.search(rel) or in_library):
                continue
            try:
                if os.path.getsize(full) > MAX_FILE:
                    continue
            except OSError:
                continue
            found.append(rel)
    found.sort()
    return found


_MD_VERDICT_LABELS = ("鉴定结论", "结论", "判定", "verdict", "count integrity")
_MD_SCORE_LABELS = ("可信度评分", "评分", "总分", "score")


_MD_ENDPOINT_LABELS = ("目标", "端点", "base url", "baseurl", "endpoint", "api url", "url")
_MD_MODEL_LABELS = ("请求模型", "模型", "model", "model id")


def extract_md_target(text):
    """从 markdown 报告里找「这次测的是谁」：目标地址和请求模型。"""
    endpoint = None
    model = None

    def grab(cells, line, labels):
        if cells and len(cells) >= 2:
            for lab in labels:
                if cells[0].lower() == lab:
                    return cells[1]
        for lab in labels:
            m = re.match(r"^[-*>_\s]*\*{0,2}" + re.escape(lab) + r"\*{0,2}\s*[:：]\s*(.+)$", line, re.I)
            if m:
                return m.group(1).strip().strip("`*_ ")
        return None

    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        cells = []
        if s.startswith("|") and s.count("|") >= 2:
            cells = [c.strip() for c in s.strip("|").split("|")]
        if endpoint is None:
            value = grab(cells, s, _MD_ENDPOINT_LABELS)
            if value and re.search(r"https?://|^[\w.-]+\.[a-z]{2,}(/|$)", value, re.I):
                endpoint = value
        if model is None:
            value = grab(cells, s, _MD_MODEL_LABELS)
            if value and len(value) <= 80:
                model = value
        if endpoint and model:
            break
    return endpoint, model


def extract_md_meta(text):
    """从 markdown 报告里抠结论和评分：支持表格行 |键|值| 和 键: 值 两种写法。"""
    verdict = None
    score = None
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        cells = []
        if s.startswith("|") and s.count("|") >= 2:
            cells = [c.strip() for c in s.strip("|").split("|")]

        if verdict is None:
            for lab in _MD_VERDICT_LABELS:
                if cells and len(cells) >= 2 and cells[0].lower() == lab.lower():
                    verdict = cells[1] or None
                    break
                m = re.match(r"^[-*>\s]*" + re.escape(lab) + r"\s*[:：]\s*(.+)$", s, re.I)
                if m:
                    verdict = m.group(1).strip()
                    break
            if verdict and len(verdict) > 24:
                verdict = verdict.split()[0]

        if score is None:
            for lab in _MD_SCORE_LABELS:
                val = None
                if cells and len(cells) >= 2 and cells[0].lower() == lab.lower():
                    val = cells[1]
                else:
                    m = re.match(r"^[-*>\s]*" + re.escape(lab) + r"\s*[:：]\s*(.+)$", s, re.I)
                    if m:
                        val = m.group(1)
                if val:
                    m2 = re.search(r"(\d+(?:\.\d+)?)", val)
                    if m2:
                        score = float(m2.group(1))
                        break

        if verdict is not None and score is not None:
            break
    return verdict, score


def parse_report(rel, raw):
    ext = os.path.splitext(rel)[1].lower()
    data = {}
    text = raw
    extra = {}
    if ext == ".json":
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                data = parsed
            text = json.dumps(parsed, ensure_ascii=False, indent=2)
        except Exception:
            pass
    elif ext == ".jsonl":
        lines = [line for line in raw.splitlines() if line.strip()]
        models = []
        for line in lines[:200]:
            try:
                item = json.loads(line)
            except Exception:
                continue
            if isinstance(item, dict):
                if not data:
                    data = item
                model = item.get("model")
                if model and str(model) not in models:
                    models.append(str(model))
        extra["lines"] = len(lines)
        if models:
            extra["models"] = models[:12]
        text = "JSONL · %d 条记录%s" % (
            len(lines),
            ("，模型：" + "、".join(models[:6])) if models else "",
        )
    elif ext in (".html", ".htm"):
        text = html_to_text(raw)

    parts = rel.split("/")
    in_library = parts[0] == "报告库"
    if in_library:
        category = parts[1] if len(parts) > 1 else "手动归档"
        project = parts[2] if len(parts) > 2 else "手动归档"
    else:
        category = parts[0] if len(parts) > 1 else "未分类"
        project = parts[1] if len(parts) > 2 else parts[0]

    verdict = pick(data, ["verdict", "grade", "risk", "rating", "conclusion", "result",
                          "status", "label", "authenticity_grade", "risk_level",
                          "riskLevel", "judgement", "judgment",
                          "identityAssessment.status"])
    score_raw = pick(data, ["score", "total_score", "authenticity_score", "grade_score"])
    try:
        score = float(score_raw) if score_raw is not None else None
    except ValueError:
        score = None

    if ext in (".md", ".markdown", ".txt") and (verdict is None or score is None):
        md_verdict, md_score = extract_md_meta(raw)
        if verdict is None:
            verdict = md_verdict
        if score is None:
            score = md_score

    title = pick(data, ["title", "name", "model_name"])
    if not title:
        stem = os.path.splitext(os.path.basename(rel))[0]
        if ext == ".jsonl":
            title = stem + " · " + str(extra.get("lines", 0)) + " 条记录"
        elif ext in (".json", ".jsonl"):
            # JSON 没有标题字段时不能用 first_heading，否则会把 "{" 当标题
            model = pick(data, ["model", "claimed_model", "requested_model", "model_id", "modelId",
                                "target.model"])
            host = pick(data, ["base_url", "baseUrl", "url", "endpoint", "target",
                               "target.baseUrl"])
            if host and isinstance(host, str):
                host = re.sub(r"^https?://", "", host).split("/")[0]
            bits = [b for b in (model, host) if b]
            title = " · ".join(bits) if bits else stem
        else:
            title = first_heading(text) or stem

    model_val = pick(data, ["model", "claimed_model", "requested_model", "model_id",
                            "claimedModel", "target_model", "modelId", "target.model",
                            "request.model", "request.modelId"])
    endpoint_val = pick(data, ["base_url", "baseUrl", "url", "endpoint", "api_url",
                               "provider", "target", "target.baseUrl", "target.host",
                               "request.baseUrl", "request.base_url", "request.url"])

    if ext in (".md", ".markdown", ".txt") and (model_val is None or endpoint_val is None):
        md_endpoint, md_model = extract_md_target(raw)
        if endpoint_val is None:
            endpoint_val = md_endpoint
        if model_val is None:
            model_val = md_model

    summary = pick(data, ["note", "summary", "description", "conclusion_text"])
    if not summary and isinstance(data, dict):
        # JSON 报告没有 summary 字段时，别把原始 JSON 当摘要贴上去
        bits = []
        headline = data.get("headline")
        if isinstance(headline, dict):
            headline = headline.get("zh") or headline.get("en")
        if isinstance(headline, str) and headline.strip():
            bits.append(headline.strip())
        flags = data.get("flags")
        if isinstance(flags, list):
            for item in flags:
                if not isinstance(item, dict):
                    continue
                if str(item.get("level", "")).lower() in ("red", "critical", "high", "fail"):
                    msg = item.get("message")
                    if isinstance(msg, str) and msg.strip():
                        bits.append(msg.strip())
                        break
        if bits:
            summary = " · ".join(bits)
    if not summary and ext == ".json" and isinstance(data, dict):
        bits = []
        if model_val:
            bits.append("模型 " + model_val)
        if endpoint_val:
            bits.append(re.sub(r"^https?://", "", str(endpoint_val)).split("/")[0])
        if score is not None:
            bits.append("评分 " + ("%g" % score))
        if data.get("totalInputTokens") is not None:
            bits.append("用量 %s in / %s out" % (data.get("totalInputTokens"),
                                                 data.get("totalOutputTokens")))
        if bits:
            summary = " · ".join(bits)
    if not summary and ext == ".jsonl":
        bits = []
        if extra.get("lines"):
            bits.append("%d 条记录" % extra["lines"])
        if model_val:
            bits.append("模型 " + model_val)
        if bits:
            summary = " · ".join(bits)
    if not summary and ext not in (".json", ".jsonl"):
        summary = summarize(text)

    return {
        "id": encode_id(rel),
        "file": rel,
        "filename": os.path.basename(rel),
        "project": project,
        "category": category,
        "format": ext.lstrip("."),
        "size": len(raw.encode("utf-8")),
        "title": title,
        "model": model_val,
        "endpoint": endpoint_val,
        "verdict": verdict,
        "score": score,
        "summary": summary,
        "sample": bool(re.search(r"示例|sample|example|fixture", rel.rsplit("/", 1)[-1], re.I)),
        "extra": extra,
    }


def build_payload(force=False):
    now = time.time()
    with _LOCK:
        if not force and _CACHE["payload"] and now - _CACHE["at"] < _CACHE_TTL:
            return _CACHE["payload"]

    files = scan_files()
    meta_map = load_report_meta()
    reports = []
    errors = []
    for rel in files:
        full = os.path.join(STATION_ROOT, rel.replace("/", os.sep))
        try:
            with open(full, "r", encoding="utf-8", errors="replace") as handle:
                raw = handle.read(MAX_FILE)
            item = parse_report(rel, raw)
            item["mtime"] = time.strftime("%Y-%m-%dT%H:%M:%S",
                                          time.localtime(os.path.getmtime(full)))
            meta = meta_map.get(rel) or {}
            item["note"] = meta.get("note") or ""
            item["flag"] = meta.get("flag") or ""
            reports.append(item)
        except Exception as exc:
            errors.append({"file": rel, "message": "%s: %s" % (type(exc).__name__, exc)})

    reports.sort(key=lambda r: r["mtime"], reverse=True)
    projects = sorted({r["project"] for r in reports})
    payload = {
        "ok": True,
        "root": STATION_ROOT,
        "library": LIBRARY_DIR,
        "scannedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "stats": {
            "total": len(reports),
            "real": sum(1 for r in reports if not r["sample"]),
            "sample": sum(1 for r in reports if r["sample"]),
            "projects": len(projects),
        },
        "reports": reports,
        "errors": errors,
    }
    with _LOCK:
        _CACHE["at"] = now
        _CACHE["payload"] = payload
    return payload


def invalidate_cache():
    """检测跑完立刻让列表过期，前端下一次请求就能看到新报告。"""
    with _LOCK:
        _CACHE["at"] = 0.0
        _CACHE["payload"] = None


def read_detail(report_id):
    rel = decode_id(report_id)
    if not rel:
        return None
    full = resolve_within_root(rel)
    if not full:
        return None
    with open(full, "r", encoding="utf-8", errors="replace") as handle:
        raw = handle.read(MAX_FILE)
    item = parse_report(rel, raw)
    item["mtime"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(os.path.getmtime(full)))
    meta = load_report_meta().get(rel) or {}
    item["note"] = meta.get("note") or ""
    item["flag"] = meta.get("flag") or ""
    item["raw"] = raw
    return item


# --------------------------------------------------------------- 检测执行器
#
# 从网页填 Base URL / Key / 模型，串行调用各项目的 CLI，报告直接落进报告库。
# Key 只在内存里：支持环境变量的走环境变量，不支持的才进 argv（本机单用户）。

NODE_CANDIDATES = [
    r"C:\Program Files\nodejs\node.exe",
    r"C:\Program Files (x86)\nodejs\node.exe",
]
PYTHON_CANDIDATES = [
    os.path.join(STATION_ROOT, "_env", "Scripts", "python.exe"),
]


def find_node():
    found = shutil.which("node")
    if found:
        return found
    for path in NODE_CANDIDATES:
        if os.path.isfile(path):
            return path
    return None


def find_python():
    for path in PYTHON_CANDIDATES:
        if os.path.isfile(path):
            return path
    return shutil.which("python") or sys.executable


def find_bun():
    path = os.path.join(STATION_ROOT, "_tools", "bun", "bun.exe")
    if os.path.isfile(path):
        return path
    return shutil.which("bun")


def _safe_slug(text, limit=38):
    slug = re.sub(r"[^0-9A-Za-z._-]+", "-", str(text or "")).strip("-")
    return (slug or "target")[:limit]


def _host_of(base):
    try:
        return urlparse(base if "://" in base else "http://" + base).netloc or "target"
    except Exception:
        return "target"


def _free_port(base):
    """给需要本地起服务的适配器找一个空闲端口。"""
    for port in range(int(base), int(base) + 200):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.2)
        try:
            sock.bind((HOST, port))
            return port
        except OSError:
            continue
        finally:
            try:
                sock.close()
            except OSError:
                pass
    return int(base)


def _parse_json_loose(text):
    """工具常在 JSON 前后打日志，从输出里抠第一个完整 JSON。"""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        return None
    start = min(starts)
    for end in range(len(text), start, -1):
        if text[end - 1] not in "}]":
            continue
        try:
            return json.loads(text[start:end])
        except Exception:
            continue
    return None


def _http_json(url, method="GET", body=None, headers=None, timeout=10):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _node_flags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run_capture(argv, cwd, env_extra=None, timeout=600, should_cancel=None, register_proc=None):
    """跑一个捕获 stdout 的命令；支持取消（由调用方注册进程句柄）。"""
    env = dict(os.environ)
    env.update(env_extra or {})
    env["PYTHONIOENCODING"] = "utf-8"
    env["NODE_USE_ENV_PROXY"] = "1"
    proc = subprocess.Popen(
        argv, cwd=cwd, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
        creationflags=_node_flags(),
    )
    if register_proc:
        register_proc(proc)

    chunks = []

    def _drain_stdout():
        try:
            stream = proc.stdout
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        except Exception:
            pass

    reader = threading.Thread(target=_drain_stdout, name="report-center-stdout", daemon=True)
    reader.start()
    try:
        began = time.time()
        while True:
            if should_cancel and should_cancel():
                proc.kill()
                reader.join(timeout=5)
                raise RuntimeError("已手动停止")
            if proc.poll() is not None:
                reader.join(timeout=5)
                return proc.returncode, "".join(chunks)
            if time.time() - began > timeout:
                proc.kill()
                reader.join(timeout=5)
                raise subprocess.TimeoutExpired(argv, timeout)
            time.sleep(0.2)
    finally:
        if register_proc:
            register_proc(None)


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def _protocol_of(ctx):
    proto = str(ctx.get("protocol") or "auto").lower()
    return proto if proto in ("auto", "openai", "anthropic") else "auto"


def _mode_of(ctx):
    mode = str(ctx.get("mode") or "standard").lower()
    return mode if mode in ("quick", "standard", "full") else "standard"


def _build_relaycheck(ctx, out, node, py):
    samples = {"quick": "8", "full": "24"}.get(_mode_of(ctx), "12")
    argv = [node, "dist/cli.js", ctx["base"], "--model", ctx["model"],
            "--json", out, "--lang", "zh", "--samples", samples,
            "--concurrency", "3", "--timeout", "60"]
    if _protocol_of(ctx) in ("openai", "anthropic"):
        argv += ["--api", _protocol_of(ctx)]
    return argv, {"RELAY_KEY": ctx["key"]}


def _build_audit(ctx, out, node, py):
    argv = [py, "audit.py", "--key-env", "AUDIT_KEY", "--url", ctx["base"],
            "--model", ctx["model"], "--format", "json", "--output", out,
            "--timeout", "60"]
    if _mode_of(ctx) == "quick":
        argv.append("--fast-context")
    return argv, {"AUDIT_KEY": ctx["key"]}


def _build_ccfp(ctx, out, node, py):
    stem = out[:-5] if out.lower().endswith(".json") else out
    argv = [node, "bin/ccfp.js", "probe", "--base-url", ctx["base"],
            "--model", ctx["model"], "--api-key-env", "CCFP_API_KEY",
            "--report", out, "--output", stem + ".md", "--lang", "zh",
            "--concurrency", "3", "--timeout", "60"]
    if _protocol_of(ctx) in ("openai", "anthropic"):
        argv += ["--api", _protocol_of(ctx)]
    if _mode_of(ctx) == "quick":
        argv.append("--quick")
    return argv, {"CCFP_API_KEY": ctx["key"]}


def _build_llmprobe(ctx, out, node, py):
    # 该工具只支持 --api-key，key 会出现在进程命令行里
    return ([node, "dist/cli.js", "run", "--base-url", ctx["base"],
             "--api-key", ctx["key"], "--model", ctx["model"],
             "--claimed-model", ctx.get("claimed") or ctx["model"],
             "--output", out, "--timeout", "60000", "--quiet"],
            {})


def _build_stealthprint(ctx, out, node, py):
    # 只往 stdout 打，由执行器捕获后落盘
    return ([py, "-m", "stealthprint.cli", "--base-url", ctx["base"],
             "--model", ctx["model"], "--api-key", ctx["key"], "--lang", "zh",
             "count-check"],
            {})


def _build_dubias(ctx, out, node, py):
    bun = find_bun()
    argv = [bun, "fpd.ts", "detect", "--baseurl", ctx["base"],
            "--apikey", ctx["key"], "--model", ctx["model"],
            "--json", "--output", out, "--count", "1", "--parallel", "1", "--repeat", "1"]
    if _protocol_of(ctx) == "openai":
        argv += ["--api", "chatcompletion"]
    elif _protocol_of(ctx) == "anthropic":
        argv += ["--api", "message"]
    return argv, {}


def _build_veridrop(ctx, out, node, py):
    argv = [py, "-m", "relay_detector.cli", "detect", "--base-url", ctx["base"],
            "--api-key", ctx["key"], "--model", ctx["model"],
            "--mode", _mode_of(ctx), "--output", out]
    if _protocol_of(ctx) in ("openai", "anthropic"):
        argv += ["--protocol", _protocol_of(ctx)]
    return argv, {}


def _run_casbin(ctx, out_path, node, py, timeout, should_cancel, register_proc):
    cwd = os.path.join(STATION_ROOT, "03-protocol", "casbin-gateway")
    argv = [os.path.join(cwd, "gateway-probe.exe"), ctx["base"],
            "-key", ctx["key"], "-model", ctx["model"],
            "-protocol", "anthropic" if _protocol_of(ctx) == "anthropic" else "openai",
            "-json", "-no-card", "-lang", "zh"]
    code, output = _run_capture(argv, cwd, timeout=timeout,
                                should_cancel=should_cancel, register_proc=register_proc)
    report = _parse_json_loose(output) or {"stdout": output[-4000:], "exitCode": code}
    _write_json(out_path, report)
    return "A–F 评级已生成"


def _run_julius(ctx, out_path, node, py, timeout, should_cancel, register_proc):
    cwd = os.path.join(STATION_ROOT, "04-audit", "julius")
    argv = [os.path.join(cwd, "julius.exe"), "probe", ctx["base"],
            "-H", "Authorization: Bearer " + ctx["key"],
            "-o", "json", "--no-color", "-q"]
    code, output = _run_capture(argv, cwd, timeout=timeout,
                                should_cancel=should_cancel, register_proc=register_proc)
    report = _parse_json_loose(output) or {"stdout": output[-4000:], "exitCode": code}
    _write_json(out_path, report)
    return "基础设施指纹（非模型真伪判定）"


def _run_modeltrace(ctx, out_path, node, py, timeout, should_cancel, register_proc):
    cwd = os.path.join(STATION_ROOT, "01-fingerprint", "ModelTrace")
    port = _free_port(18760)
    boot = (
        "import webbrowser\n"
        "webbrowser.open = lambda *a, **k: True\n"
        "from app import app\n"
        "app.run(host='127.0.0.1', port=%d, debug=False, threaded=True)\n" % port
    )
    proc = subprocess.Popen([py, "-c", boot], cwd=cwd,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=_node_flags())
    if register_proc:
        register_proc(proc)
    try:
        base = "http://127.0.0.1:%d" % port
        deadline = time.time() + 90
        ready = False
        while time.time() < deadline:
            if should_cancel and should_cancel():
                raise RuntimeError("已手动停止")
            if proc.poll() is not None:
                raise RuntimeError("ModelTrace 服务提前退出")
            try:
                _http_json(base + "/api/challenges", timeout=2)
                ready = True
                break
            except Exception:
                time.sleep(1)
        if not ready:
            raise RuntimeError("ModelTrace 服务启动超时")
        report = _http_json(base + "/api/test/auto", method="POST", body={
            "base_url": ctx["base"], "api_key": ctx["key"], "api_model": ctx["model"],
        }, timeout=min(int(timeout), 900))
        _write_json(out_path, report)
        return "行为归因测试完成"
    finally:
        try:
            proc.kill()
        except Exception:
            pass
        if register_proc:
            register_proc(None)


def _run_meow(ctx, out_path, node, py, timeout, should_cancel, register_proc):
    cwd = os.path.join(STATION_ROOT, "01-fingerprint", "meow")
    port = _free_port(18700)
    data_root = os.path.join(STATION_ROOT, "_env", "meow-batch",
                             "run-" + time.strftime("%Y%m%d-%H%M%S"))
    proc = subprocess.Popen([py, "-m", "gpt56_vnext", "--port", str(port),
                             "--data-root", data_root], cwd=cwd,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=_node_flags())
    if register_proc:
        register_proc(proc)
    try:
        base = "http://127.0.0.1:%d" % port
        token = ""
        deadline = time.time() + 90
        while time.time() < deadline:
            if should_cancel and should_cancel():
                raise RuntimeError("已手动停止")
            if proc.poll() is not None:
                raise RuntimeError("meow 服务提前退出")
            try:
                info = _http_json(base + "/api/bootstrap", timeout=2)
                token = str(info.get("token") or "")
                if token:
                    break
            except Exception:
                pass
            time.sleep(1)
        if not token:
            raise RuntimeError("meow 服务启动超时")
        headers = {"Host": "127.0.0.1:%d" % port, "X-Meow-Token": token}
        snapshot = _http_json(base + "/api/snapshot", headers=headers, timeout=10)
        packages = snapshot.get("packages") or []
        package = next((p for p in packages if p.get("tiers")), None)
        if not package:
            raise RuntimeError("meow 无可用基准包")
        tiers = list((package.get("tiers") or {}).keys())
        mode = _mode_of(ctx)
        if mode == "quick":
            tier = "low"
        elif mode == "full" and "high" in tiers:
            tier = "high"
        elif "medium" in tiers:
            tier = "medium"
        else:
            tier = tiers[0] if tiers else "low"
        started = _http_json(base + "/api/run/start", method="POST", body={
            "package_id": package.get("id"),
            "package_version": package.get("version"),
            "tier": tier,
            "base_url": ctx["base"],
            "key": ctx["key"],
            "claimed_model": ctx.get("claimed") or ctx["model"],
            "request_model": ctx["model"],
            "runtime": {"workers": 2},
        }, headers=headers, timeout=30)
        session_id = str(started.get("session_id") or "")
        if not session_id:
            raise RuntimeError("meow 未返回 session_id")
        report = None
        deadline = time.time() + max(120, int(timeout) - 30)
        while time.time() < deadline:
            if should_cancel and should_cancel():
                raise RuntimeError("已手动停止")
            try:
                report = _http_json(base + "/api/report/" + session_id, headers=headers, timeout=5)
                status = str(report.get("operational_status") or "")
                if status and status not in ("prepared", "running", "stopping"):
                    break
            except Exception:
                pass
            time.sleep(2)
        if not report:
            raise RuntimeError("meow 检测超时")
        _write_json(out_path, report)
        return "分布比对完成"
    finally:
        try:
            proc.kill()
        except Exception:
            pass
        if register_proc:
            register_proc(None)


def _run_mpk(ctx, out_path, node, py, timeout, should_cancel, register_proc):
    base = ctx["base"].rstrip("/")
    candidates = [base + "/models"]
    if not base.lower().endswith("/v1"):
        candidates.append(base + "/v1/models")
    catalog = None
    status = 0
    for url in candidates:
        if should_cancel and should_cancel():
            raise RuntimeError("已手动停止")
        request = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + ctx["key"],
            "Accept": "application/json",
        })
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                status = getattr(response, "status", 200)
                catalog = json.loads(response.read().decode("utf-8", "replace"))
                break
        except urllib.error.HTTPError as exc:
            status = exc.code
        except Exception:
            pass
    _write_json(out_path, {
        "adapter": "api-catalog-probe",
        "note": "原工具分析本地权重，不支持 API Key；本适配器用同一 Key 拉取模型目录，仅作溯源参考，不能判定掺假。",
        "baseUrl": ctx["base"], "model": ctx["model"],
        "httpStatus": status, "catalog": catalog,
    })
    return "模型目录探测 HTTP %s（非掺假判定）" % status


def _run_llm_summary(ctx, out_path, node, py, timeout, should_cancel, register_proc):
    _write_json(out_path, {
        "adapter": "batch-summary",
        "note": "原仓库是研究/测评报告，无检测 CLI；本适配器在本轮全检结束后生成汇总报告。",
        "baseUrl": ctx["base"], "model": ctx["model"],
        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
    })
    return "等待汇总"


DETECT_PROJECTS = [
    {"id": "dubias", "group": "身份指纹", "cost": "中", "ext": ".json",
     "cwd": "01-fingerprint/dubias/cli", "category": "01-fingerprint",
     "build": _build_dubias, "capture": False, "timeout": 900,
     "about": "整数分布指纹 + tokenizer 探测"},
    {"id": "ModelTrace", "group": "身份指纹", "cost": "中", "ext": ".json",
     "cwd": "01-fingerprint/ModelTrace", "category": "01-fingerprint",
     "runner": _run_modeltrace, "timeout": 1200,
     "about": "三次长整数挑战，多视角归因"},
    {"id": "meow", "group": "身份指纹", "cost": "高", "ext": ".json",
     "cwd": "01-fingerprint/meow", "category": "01-fingerprint",
     "runner": _run_meow, "timeout": 1800,
     "about": "短问题回答分布 vs 维护者基准"},
    {"id": "LLMprobe-engine", "group": "身份指纹", "cost": "高", "ext": ".json",
     "cwd": "02-hybrid/LLMprobe-engine", "category": "02-hybrid",
     "build": _build_llmprobe, "capture": False, "timeout": 3600,
     "about": "96 个探针跑四层能力，判同族降级"},
    {"id": "ccfingerprint", "group": "身份指纹", "cost": "中", "ext": ".json",
     "cwd": "02-hybrid/ccfingerprint", "category": "02-hybrid",
     "build": _build_ccfp, "capture": False, "extraMd": True, "timeout": 900,
     "about": "问模型自己是谁：上下文长度、知识截止、能力通过率"},
    {"id": "veridrop", "group": "协议对账", "cost": "中", "ext": ".json",
     "cwd": "03-protocol/veridrop", "category": "03-protocol",
     "build": _build_veridrop, "capture": False, "timeout": 1200,
     "about": "字段 / SSE / 思维签名对账官方基线"},
    {"id": "casbin-gateway", "group": "协议对账", "cost": "低", "ext": ".json",
     "cwd": "03-protocol/casbin-gateway", "category": "03-protocol",
     "runner": _run_casbin, "timeout": 600,
     "about": "A–F 真实性评级 + 计费一致性"},
    {"id": "api-relay-audit", "group": "链路审计", "cost": "中", "ext": ".json",
     "cwd": "04-audit/api-relay-audit", "category": "04-audit",
     "build": _build_audit, "capture": False, "timeout": 1800,
     "about": "14 步审计：SSE 流完整性、用量改写、错误泄漏"},
    {"id": "julius", "group": "链路审计·适配", "cost": "低", "ext": ".json",
     "cwd": "04-audit/julius", "category": "04-audit",
     "runner": _run_julius, "timeout": 300,
     "about": "基础设施指纹（非模型真伪判定）"},
    {"id": "stealthprint", "group": "计费校验", "cost": "低", "ext": ".md",
     "cwd": "05-others/stealthprint", "category": "05-others",
     "build": _build_stealthprint, "capture": True, "timeout": 900,
     "about": "usage 计数是否编造：重复请求差值 + 本地 tokenizer 残差"},
    {"id": "relaycheck", "group": "协议对账", "cost": "中", "ext": ".json",
     "cwd": "05-others/relaycheck", "category": "05-others",
     "build": _build_relaycheck, "capture": False, "timeout": 900,
     "about": "协议保真：max_tokens、stop_reason、计费是否对得上"},
    {"id": "model-provenance-kit", "group": "其它·适配", "cost": "低", "ext": ".json",
     "cwd": "05-others/model-provenance-kit", "category": "05-others",
     "runner": _run_mpk, "timeout": 120,
     "about": "模型目录快照（非掺假判定）"},
    {"id": "llm-relay-assessment", "group": "其它·适配", "cost": "无", "ext": ".json",
     "cwd": "05-others/llm-relay-assessment", "category": "05-others",
     "runner": _run_llm_summary, "timeout": 60,
     "about": "本轮全检汇总（非检测）"},
]
DETECT_BY_ID = {p["id"]: p for p in DETECT_PROJECTS}

_DETECTS = {}
_DETECT_LATEST = {"id": None}
_MAX_SESSIONS = 20
_DETECT_LOCK = threading.Lock()
_DETECT_PROCS = {}
_DETECT_CANCEL = {}


def detect_snapshot(session_id=None):
    with _DETECT_LOCK:
        sid = session_id or _DETECT_LATEST["id"]
        state = _DETECTS.get(sid) if sid else None
        if state is None:
            state = {"id": None, "status": "idle", "target": {}, "jobs": [],
                     "startedAt": None, "finishedAt": None, "error": None}
        snap = json.loads(json.dumps(state, ensure_ascii=False))
    now = time.time()
    for job in snap.get("jobs") or []:
        if job.get("status") == "running" and job.get("startedAtTs"):
            job["elapsedMs"] = int((now - float(job["startedAtTs"])) * 1000)
    return snap


def detect_sessions():
    now = time.time()
    out = []
    with _DETECT_LOCK:
        items = sorted(_DETECTS.values(), key=lambda s: str(s.get("id")), reverse=True)
        for st in items[:_MAX_SESSIONS]:
            jobs = []
            for j in st.get("jobs") or []:
                job = {k: j.get(k) for k in ("project", "group", "status", "summary",
                                             "durationMs", "reportFile")}
                if job.get("status") == "running" and j.get("startedAtTs"):
                    job["elapsedMs"] = int((now - float(j["startedAtTs"])) * 1000)
                jobs.append(job)
            out.append({
                "id": st.get("id"),
                "status": st.get("status"),
                "target": st.get("target") or {},
                "startedAt": st.get("startedAt"),
                "finishedAt": st.get("finishedAt"),
                "running": sum(1 for j in jobs if j.get("status") == "running"),
                "ok": sum(1 for j in jobs if j.get("status") == "ok"),
                "failed": sum(1 for j in jobs if j.get("status") == "failed"),
                "total": len(jobs),
                "jobs": jobs,
            })
    return out


def _detect_patch(session_id, **changes):
    with _DETECT_LOCK:
        st = _DETECTS.get(session_id)
        if st:
            st.update(changes)


def _detect_job_update(session_id, index, **changes):
    with _DETECT_LOCK:
        st = _DETECTS.get(session_id)
        if st and 0 <= index < len(st["jobs"]):
            st["jobs"][index].update(changes)


def _detect_cancelled(session_id):
    with _DETECT_LOCK:
        flag = _DETECT_CANCEL.get(session_id)
        return bool(flag and flag.get("flag"))


def _register_detect_proc(session_id, index, proc):
    with _DETECT_LOCK:
        bucket = _DETECT_PROCS.setdefault(session_id, {})
        if proc is None:
            bucket.pop(index, None)
        else:
            bucket[index] = proc


def _tail(text, limit=400):
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    return clean[-limit:] if len(clean) > limit else clean


DETECT_RETRY_HINTS = (
    "ECONNRESET", "ECONNREFUSED", "ECONNABORTED", "ETIMEDOUT", "EPIPE",
    "fetch failed", "socket hang up", "connection reset", "network error",
)


def _retryable_output(text):
    low = (text or "").lower()
    return any(hint.lower() in low for hint in DETECT_RETRY_HINTS)


def _run_job(session_id, index, project_id, ctx, node, py, slug):
    """跑单个检测项目；网络类失败自动重试一次。"""
    if _detect_cancelled(session_id):
        _detect_job_update(session_id, index, status="cancelled", summary="已取消")
        return
    spec = DETECT_BY_ID.get(project_id)
    if not spec:
        _detect_job_update(session_id, index, status="failed", summary="未知项目")
        return

    out_dir = os.path.join(LIBRARY_DIR, spec["category"], spec["id"])
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, slug + spec["ext"])
    work_dir = os.path.join(STATION_ROOT, spec["cwd"].replace("/", os.sep))

    began = time.time()
    _detect_job_update(session_id, index, status="running",
                       startedAt=time.strftime("%Y-%m-%dT%H:%M:%S"),
                       startedAtTs=began, summary="")

    if spec.get("runner"):
        try:
            summary = spec["runner"](
                ctx, out_path, node, py, int(spec.get("timeout") or 900),
                lambda: _detect_cancelled(session_id),
                lambda proc: _register_detect_proc(session_id, index, proc),
            )
            if not os.path.isfile(out_path) or os.path.getsize(out_path) <= 0:
                raise RuntimeError("没有产出报告文件")
            rel = os.path.relpath(out_path, STATION_ROOT).replace("\\", "/")
            _detect_job_update(session_id, index, status="ok",
                               durationMs=int((time.time() - began) * 1000),
                               reportFile=rel, summary=summary or "已生成报告")
        except subprocess.TimeoutExpired:
            _detect_job_update(session_id, index, status="failed",
                               summary="超时 %d 分钟" % max(1, int(spec.get("timeout") or 900) // 60),
                               durationMs=int((time.time() - began) * 1000))
        except Exception as exc:
            _detect_job_update(session_id, index, status="failed",
                               summary=str(exc)[:240],
                               durationMs=int((time.time() - began) * 1000))
        return

    try:
        argv, extra_env = spec["build"](ctx, out_path, node, py)
    except Exception as exc:
        _detect_job_update(session_id, index, status="failed",
                           summary="命令构造失败: %s" % exc, durationMs=0)
        return

    if not os.path.isdir(work_dir):
        _detect_job_update(session_id, index, status="failed",
                           summary="目录不存在: %s" % spec["cwd"], durationMs=0)
        return
    if not argv[0] or not os.path.isfile(argv[0]) and not shutil.which(argv[0]):
        _detect_job_update(session_id, index, status="failed",
                           summary="找不到解释器: %s" % argv[0], durationMs=0)
        return

    attempts = 2
    output = ""
    returncode = 0
    for attempt in range(1, attempts + 1):
        if _detect_cancelled(session_id):
            _detect_job_update(session_id, index, status="cancelled",
                               durationMs=int((time.time() - began) * 1000), summary="已手动停止")
            return
        if attempt > 1:
            _detect_job_update(session_id, index,
                               summary="网络异常，重试中（第 %d/%d 次）" % (attempt, attempts))
            for _ in range(30):
                if _detect_cancelled(session_id):
                    break
                time.sleep(0.1)
            if _detect_cancelled(session_id):
                _detect_job_update(session_id, index, status="cancelled",
                                   durationMs=int((time.time() - began) * 1000), summary="已手动停止")
                return

        env = dict(os.environ)
        env.update(extra_env)
        env["PYTHONIOENCODING"] = "utf-8"
        env["NODE_USE_ENV_PROXY"] = "1"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                argv, cwd=work_dir, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=flags,
            )
        except Exception as exc:
            _detect_job_update(session_id, index, status="failed", summary="启动失败: %s" % exc,
                               durationMs=int((time.time() - began) * 1000))
            return

        with _DETECT_LOCK:
            _DETECT_PROCS.setdefault(session_id, {})[index] = proc
        timeout = int(spec.get("timeout") or 900)
        try:
            output, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            output, _ = proc.communicate()
            _detect_job_update(session_id, index, status="failed",
                               summary="超时 %d 分钟" % max(1, timeout // 60),
                               durationMs=int((time.time() - began) * 1000))
            with _DETECT_LOCK:
                _DETECT_PROCS.get(session_id, {}).pop(index, None)
            return
        finally:
            with _DETECT_LOCK:
                _DETECT_PROCS.get(session_id, {}).pop(index, None)

        returncode = proc.returncode
        if _detect_cancelled(session_id):
            break
        if returncode != 0 and attempt < attempts and _retryable_output(output):
            continue
        break

    elapsed = int((time.time() - began) * 1000)
    if _detect_cancelled(session_id):
        _detect_job_update(session_id, index, status="cancelled", durationMs=elapsed, summary="已手动停止")
        return

    if spec["capture"]:
        text = (output or "").strip()
        if text:
            try:
                header = "# %s · %s\n\n**目标**：%s\n**模型**：%s\n**工具**：%s\n\n```\n%s\n```\n" % (
                    spec["id"], spec["about"], ctx["base"], ctx["model"], spec["id"], text)
                with open(out_path, "w", encoding="utf-8") as handle:
                    handle.write(header)
            except Exception as exc:
                _detect_job_update(session_id, index, status="failed",
                                   summary="写报告失败: %s" % exc, durationMs=elapsed)
                return
        if returncode < 2 and text:
            # stealthprint 退出码 1 = 检出问题（untrusted），不是执行失败
            rel = os.path.relpath(out_path, STATION_ROOT).replace("\\", "/")
            _detect_job_update(session_id, index, status="ok", durationMs=elapsed, reportFile=rel,
                               summary="已生成 %s" % os.path.basename(out_path))
        else:
            _detect_job_update(session_id, index, status="failed", durationMs=elapsed,
                               summary="退出码 %d：%s" % (returncode, _tail(output, 240) or "无输出"))
        return

    if not os.path.isfile(out_path):
        summary = ("退出码 %d：%s" % (returncode, _tail(output, 240) or "无输出")) if returncode != 0 else "没有产出报告文件"
        _detect_job_update(session_id, index, status="failed", durationMs=elapsed, summary=summary)
        return
    valid = os.path.getsize(out_path) > 0
    if valid and out_path.lower().endswith(".json"):
        try:
            with open(out_path, "r", encoding="utf-8", errors="replace") as handle:
                json.load(handle)
        except Exception:
            valid = False
    if not valid:
        _detect_job_update(session_id, index, status="failed", durationMs=elapsed,
                           summary="报告文件为空或损坏（退出码 %d）" % returncode)
        return

    if spec.get("extraMd"):
        # 工具自己写的 markdown 里没有目标信息，补一段溯源，否则目标视图认不出它测的是谁
        md_path = os.path.splitext(out_path)[0] + ".md"
        if os.path.isfile(md_path):
            try:
                with open(md_path, "r", encoding="utf-8", errors="replace") as handle:
                    existing = handle.read()
                if "**目标**" not in existing:
                    with open(md_path, "w", encoding="utf-8") as handle:
                        handle.write("**目标**：%s\n**模型**：%s\n\n%s" % (
                            ctx["base"], ctx["model"], existing))
            except Exception:
                pass

    rel = os.path.relpath(out_path, STATION_ROOT).replace("\\", "/")
    note = ("（退出码 %d 为检测结论）" % returncode) if returncode != 0 else ""
    _detect_job_update(session_id, index, status="ok", durationMs=elapsed, reportFile=rel,
                       summary="已生成 %s%s" % (os.path.basename(out_path), note))


def _finalize_summary(session_id):
    """llm-relay-assessment 是适配项：等其它项目跑完，把本轮结果汇总写进它的报告。"""
    with _DETECT_LOCK:
        st = _DETECTS.get(session_id)
        if not st:
            return
        target = dict(st.get("target") or {})
        jobs = [dict(j) for j in (st.get("jobs") or [])]
    index = next((i for i, j in enumerate(jobs)
                  if j.get("project") == "llm-relay-assessment"), None)
    if index is None:
        return
    rel = jobs[index].get("reportFile")
    if not rel:
        return
    full = os.path.join(STATION_ROOT, rel.replace("/", os.sep))
    if not os.path.isfile(full):
        return
    summary_jobs = []
    for job in jobs:
        if job.get("project") == "llm-relay-assessment":
            continue
        summary_jobs.append({
            "project": job.get("project"),
            "status": job.get("status"),
            "summary": job.get("summary"),
            "durationMs": job.get("durationMs"),
            "reportFile": job.get("reportFile"),
        })
    payload = {
        "adapter": "batch-summary",
        "note": "原仓库是研究/测评报告，无检测 CLI；本适配器在本轮全检结束后生成汇总报告。",
        "target": target,
        "jobs": summary_jobs,
        "finishedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    try:
        _write_json(full, payload)
        ok = sum(1 for j in summary_jobs if j["status"] == "ok")
        failed = sum(1 for j in summary_jobs if j["status"] == "failed")
        _detect_job_update(session_id, index,
                           summary="汇总 %d 项：成功 %d，失败 %d" % (len(summary_jobs), ok, failed))
    except Exception:
        pass


def run_detect(cfg, session_id):
    """并发跑选中的项目：每个项目一个线程，状态实时更新，前端轮询读。"""
    node = find_node()
    py = find_python()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    slug = "%s-%s-%s" % (_safe_slug(_host_of(cfg["baseUrl"])), _safe_slug(cfg["model"]), stamp)
    ctx = {
        "base": cfg["baseUrl"].rstrip("/"),
        "key": cfg["apiKey"],
        "model": cfg["model"],
        "protocol": cfg.get("protocol") or "auto",
        "mode": cfg.get("mode") or "standard",
        "claimed": cfg.get("claimed") or cfg["model"],
    }
    threads = []
    for index, project_id in enumerate(cfg["projects"]):
        th = threading.Thread(target=_run_job,
                              args=(session_id, index, project_id, ctx, node, py, slug),
                              daemon=True)
        th.start()
        threads.append(th)
    for th in threads:
        th.join()

    _finalize_summary(session_id)
    with _DETECT_LOCK:
        cancelled = _DETECT_CANCEL.get(session_id, {}).get("flag", False)
    _detect_patch(session_id,
                  status="cancelled" if cancelled else "done",
                  finishedAt=time.strftime("%Y-%m-%dT%H:%M:%S"))
    with _DETECT_LOCK:
        _DETECT_CANCEL.pop(session_id, None)
        _DETECT_PROCS.pop(session_id, None)
    invalidate_cache()


def start_detect(body):
    base_url = str(body.get("baseUrl") or "").strip()
    api_key = str(body.get("apiKey") or "").strip()
    model = str(body.get("model") or "").strip()
    protocol = str(body.get("protocol") or "auto").lower()
    mode = str(body.get("mode") or "standard").lower()
    claimed = str(body.get("claimedModel") or "").strip() or model
    if protocol not in ("auto", "openai", "anthropic"):
        protocol = "auto"
    if mode not in ("quick", "standard", "full"):
        mode = "standard"
    projects = [str(p) for p in (body.get("projects") or []) if str(p) in DETECT_BY_ID]
    if not base_url or not api_key or not model:
        return {"ok": False, "error": "Base URL / API Key / 模型 三项都要填"}
    if not re.match(r"^https?://", base_url, re.I):
        return {"ok": False, "error": "Base URL 要以 http:// 或 https:// 开头"}
    if not projects:
        return {"ok": False, "error": "至少选一个检测项目"}

    with _DETECT_LOCK:
        sid = time.strftime("%Y%m%d%H%M%S")
        if sid in _DETECTS:
            sid = "%s-%d" % (sid, int(time.time() * 1000) % 1000)
        _DETECTS[sid] = {
            "id": sid,
            "status": "running",
            "target": {"baseUrl": base_url, "model": model,
                       "host": _host_of(base_url),
                       "protocol": protocol, "mode": mode,
                       "claimedModel": claimed},
            "jobs": [{
                "project": pid,
                "group": DETECT_BY_ID[pid]["group"],
                "about": DETECT_BY_ID[pid]["about"],
                "status": "pending",
                "summary": "",
                "durationMs": None,
                "reportFile": None,
            } for pid in projects],
            "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "finishedAt": None,
            "error": None,
        }
        _DETECT_LATEST["id"] = sid
        _DETECT_CANCEL[sid] = {"flag": False}
        _DETECT_PROCS[sid] = {}
        if len(_DETECTS) > _MAX_SESSIONS:
            idle = [k for k, v in _DETECTS.items() if v.get("status") != "running" and k != sid]
            for k in sorted(idle)[:len(_DETECTS) - _MAX_SESSIONS]:
                _DETECTS.pop(k, None)

    cfg = {"baseUrl": base_url, "apiKey": api_key, "model": model,
           "protocol": protocol, "mode": mode, "claimed": claimed,
           "projects": projects}
    threading.Thread(target=run_detect, args=(cfg, sid), daemon=True).start()
    return {"ok": True, "state": detect_snapshot(sid), "sessions": detect_sessions()}


def cancel_detect(body=None):
    body = body or {}
    sid = str(body.get("id") or "").strip() or _DETECT_LATEST["id"]
    with _DETECT_LOCK:
        st = _DETECTS.get(sid)
        if not st or st.get("status") != "running":
            return {"ok": False, "error": "该检测不在运行"}
        _DETECT_CANCEL.setdefault(sid, {})["flag"] = True
        procs = list((_DETECT_PROCS.get(sid) or {}).values())
    for proc in procs:
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
    return {"ok": True}


def _friendly_net_error(exc):
    text = "%s" % exc
    name = type(exc).__name__
    if "SSL" in text or "ssl" in name or "CERTIFICATE" in text.upper():
        return "TLS 握手失败（网络波动或该站限制），已重试仍失败，可直接手填模型 ID"
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return "Key 无效或没有权限（HTTP %d）" % exc.code
        if exc.code == 404:
            return "该地址没有 /models 接口，直接手填模型 ID"
        return "接口返回 HTTP %d" % exc.code
    if "timed out" in text.lower() or "timeout" in text.lower():
        return "请求超时，检查网络或代理"
    if "Name or service not known" in text or "getaddrinfo" in text:
        return "域名解析失败，检查 Base URL 是否写对"
    if "Connection refused" in text or "refused" in text.lower():
        return "连接被拒绝，检查地址和端口"
    return "%s: %s" % (name, text[:160])


def fetch_models(base_url, api_key, timeout=25):
    """拉 {base}/models。有的中转站挂 /v1 有的不挂，两种都试；每个地址重试一次。"""
    base = base_url.strip().rstrip("/")
    urls = [base + "/models"]
    if not base.lower().endswith("/v1"):
        urls.append(base + "/v1/models")
    last_exc = None
    for url in urls:
        for attempt in (0, 1):
            request = urllib.request.Request(url, headers={
                "Authorization": "Bearer " + api_key,
                "Accept": "application/json",
                "User-Agent": "station-report-center/1.0",
            })
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    payload = json.loads(response.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as exc:
                last_exc = exc
                if exc.code in (401, 403, 404):
                    break  # 鉴权/路径问题，重试无意义
                continue
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    time.sleep(0.8)
                continue

            items = payload.get("data") if isinstance(payload, dict) else payload
            models = []
            for item in items or []:
                if isinstance(item, dict):
                    mid = item.get("id") or item.get("name")
                else:
                    mid = item
                if mid:
                    models.append(str(mid))
            if models:
                return {"ok": True, "models": sorted(set(models)), "endpoint": url}
            last_exc = ValueError("接口返回了空列表")
            break
    return {"ok": False, "error": _friendly_net_error(last_exc) if last_exc else "没有拿到模型列表"}


# --------------------------------------------------------------- 常用 Key 存档
#
# key 落盘前用 Windows DPAPI（CryptProtectData）加密，绑定当前 Windows 账户：
# 文件被拷到别的机器、或被同机其他用户读取，都解不开。DPAPI 调用失败时退化为
# base64（只是混淆），并把 enc 标成 b64，前端会显示提示。

def _resolve_profile_path():
    data_dir = _arg_value("--data-dir") or os.environ.get("REPORT_CENTER_DATA_DIR")
    if not data_dir:
        if FROZEN:
            candidate = os.path.join(STATION_ROOT, "报告中心")
            data_dir = candidate if os.path.isdir(candidate) else os.path.join(
                os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "ReportCenter")
        else:
            data_dir = HERE
    try:
        os.makedirs(data_dir, exist_ok=True)
    except OSError:
        data_dir = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "ReportCenter")
        os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "profiles.json")


PROFILE_PATH = _resolve_profile_path()
_PROFILE_LOCK = threading.Lock()
_MAX_PROFILES = 30


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _blob_in(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), buf


def _dpapi(data, protect):
    """protect=True 加密，False 解密。失败抛异常，由调用方降级。"""
    if os.name != "nt":
        raise OSError("DPAPI 只在 Windows 上可用")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    blob_p = ctypes.POINTER(_BLOB)
    # argtypes 必须显式声明，否则 64 位指针会被截断成 int
    if protect:
        fn = crypt32.CryptProtectData
        fn.argtypes = [blob_p, wintypes.LPCWSTR, blob_p, ctypes.c_void_p,
                       ctypes.c_void_p, wintypes.DWORD, blob_p]
    else:
        fn = crypt32.CryptUnprotectData
        fn.argtypes = [blob_p, ctypes.POINTER(wintypes.LPWSTR), blob_p, ctypes.c_void_p,
                       ctypes.c_void_p, wintypes.DWORD, blob_p]
    fn.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    src, keep = _blob_in(data)
    out = _BLOB()
    # 解密时第 2 个参数是「描述字符串的输出指针」，只能传 None
    desc = "report-center" if protect else None
    ok = fn(ctypes.byref(src), desc, None, None, None, 0, ctypes.byref(out))
    del keep
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def seal_key(key):
    try:
        return base64.b64encode(_dpapi(key.encode("utf-8"), True)).decode("ascii"), "dpapi"
    except Exception:
        return base64.b64encode(key.encode("utf-8")).decode("ascii"), "b64"


def unseal_key(sealed, enc):
    raw = base64.b64decode(sealed or "")
    if enc == "dpapi":
        return _dpapi(raw, False).decode("utf-8")
    return raw.decode("utf-8")


def mask_key(key):
    if not key:
        return ""
    if len(key) <= 10:
        return key[:2] + "…" + key[-2:]
    return key[:6] + "…" + key[-4:]


def load_profiles():
    if not os.path.isfile(PROFILE_PATH):
        return []
    try:
        with open(PROFILE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return []
    items = data.get("profiles") if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


def write_profiles(items):
    tmp = PROFILE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump({"version": 1, "profiles": items}, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, PROFILE_PATH)


def list_profiles():
    """给前端的列表：带完整 key（本机 localhost，选中时要直接填进输入框），
    但前端渲染只显示 mask。enc=b64 的会带上 warning 标记。"""
    out = []
    for item in load_profiles():
        try:
            key = unseal_key(item.get("key"), item.get("enc"))
        except Exception:
            key = ""
        out.append({
            "id": item.get("id"),
            "name": item.get("name") or _host_of(item.get("baseUrl") or ""),
            "baseUrl": item.get("baseUrl") or "",
            "apiKey": key,
            "masked": mask_key(key),
            "model": item.get("model") or "",
            "models": item.get("models") or [],
            "enc": item.get("enc"),
            "createdAt": item.get("createdAt"),
            "lastUsed": item.get("lastUsed"),
            "broken": not key,
        })
    out.sort(key=lambda p: (p.get("lastUsed") or p.get("createdAt") or ""), reverse=True)
    return out


def save_profile(body):
    if os.name != "nt" and not os.environ.get("REPORT_CENTER_ALLOW_INSECURE_PROFILES"):
        return {"ok": False, "error": "当前平台不支持 DPAPI 加密存储，出于安全考虑不保存 Key 存档，请直接填写 Key 使用。"}
    base_url = str(body.get("baseUrl") or "").strip().rstrip("/")
    api_key = str(body.get("apiKey") or "").strip()
    if not base_url or not api_key:
        return {"ok": False, "error": "Base URL 和 API Key 都要有才能保存"}
    name = str(body.get("name") or "").strip() or _host_of(base_url)
    model = str(body.get("model") or "").strip()
    models = [str(m) for m in (body.get("models") or [])][:400]
    pid = str(body.get("id") or "").strip()

    with _PROFILE_LOCK:
        items = load_profiles()
        target = None
        for item in items:
            if pid and item.get("id") == pid:
                target = item
                break
        if target is None:
            for item in items:
                if (item.get("baseUrl") or "").rstrip("/") == base_url:
                    target = item
                    break
        sealed, enc = seal_key(api_key)
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        if target is None:
            if len(items) >= _MAX_PROFILES:
                return {"ok": False, "error": "最多存 %d 个，先删几个" % _MAX_PROFILES}
            target = {"id": "p%d" % int(time.time() * 1000), "createdAt": now}
            items.append(target)
        target.update({
            "name": name, "baseUrl": base_url, "key": sealed, "enc": enc,
            "model": model or target.get("model") or "",
            "models": models or target.get("models") or [],
            "lastUsed": now,
        })
        write_profiles(items)
        return {"ok": True, "id": target["id"], "profiles": list_profiles()}


def delete_profile(body):
    pid = str(body.get("id") or "").strip()
    with _PROFILE_LOCK:
        items = load_profiles()
        left = [i for i in items if i.get("id") != pid]
        if len(left) == len(items):
            return {"ok": False, "error": "没找到这个存档"}
        write_profiles(left)
    return {"ok": True, "profiles": list_profiles()}


def touch_profile(body):
    pid = str(body.get("id") or "").strip()
    if not pid:
        return {"ok": True}
    model = str(body.get("model") or "").strip()
    with _PROFILE_LOCK:
        items = load_profiles()
        for item in items:
            if item.get("id") == pid:
                item["lastUsed"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                if model:
                    item["model"] = model
                write_profiles(items)
                break
    return {"ok": True}


def read_raws(ids):
    """批量读原文，给前端做跨报告统计。单次上限 80 份 / 32MB。"""
    out = []
    total = 0
    for report_id in ids[:80]:
        rel = decode_id(str(report_id))
        if not rel:
            continue
        full = resolve_within_root(rel)
        if not full:
            continue
        try:
            size = os.path.getsize(full)
            if total + size > 32 * 1024 * 1024:
                break
            with open(full, "r", encoding="utf-8", errors="replace") as handle:
                raw = handle.read(MAX_FILE)
            total += size
            out.append({"id": report_id, "rel": rel, "raw": raw})
        except Exception:
            continue
    return {"ok": True, "items": out, "bytes": total}


# --------------------------------------------------------------- 报告备注 / 标记 / 删除
#
# 备注和标记按「报告相对路径」存成一个独立的 report-meta.json，不写进报告原文；
# 报告文件被删除时同步清掉它的 meta。删除只允许发生在报告库内，防止误删项目源码。

META_PATH = os.path.join(os.path.dirname(PROFILE_PATH), "report-meta.json")
_META_LOCK = threading.Lock()
META_FLAGS = ("", "reviewed", "ignore")


def load_report_meta():
    if not os.path.isfile(META_PATH):
        return {}
    try:
        with open(META_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def write_report_meta(items):
    tmp = META_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(items, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, META_PATH)


def update_report_meta(report_id, body):
    rel = decode_id(str(report_id or ""))
    if not rel:
        return {"ok": False, "error": "报告 id 无效"}
    note = str(body.get("note") or "").strip()[:2000]
    flag = str(body.get("flag") or "").strip()
    if flag not in META_FLAGS:
        flag = ""
    with _META_LOCK:
        items = load_report_meta()
        cur = items.get(rel) or {}
        if note:
            cur["note"] = note
        else:
            cur.pop("note", None)
        if flag:
            cur["flag"] = flag
        else:
            cur.pop("flag", None)
        cur["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        if cur.get("note") or cur.get("flag"):
            items[rel] = cur
            meta = dict(cur)
        else:
            items.pop(rel, None)
            meta = {}
        write_report_meta(items)
    invalidate_cache()
    return {"ok": True, "meta": meta}


def delete_report(report_id):
    rel = decode_id(str(report_id or ""))
    if not rel:
        return {"ok": False, "error": "报告 id 无效"}
    full = resolve_within_root(rel)
    if not full:
        return {"ok": False, "error": "文件不存在"}
    root = os.path.realpath(LIBRARY_DIR)
    if not full.startswith(root + os.sep):
        return {"ok": False, "error": "只能删除报告库内的报告"}
    stem = os.path.splitext(full)[0]
    removed = []
    for ext in (".json", ".jsonl", ".md", ".markdown", ".html", ".htm", ".txt"):
        partner = stem + ext
        if os.path.isfile(partner):
            try:
                os.remove(partner)
                removed.append(to_posix(os.path.relpath(partner, STATION_ROOT)))
            except OSError:
                pass
    with _META_LOCK:
        items = load_report_meta()
        if items.pop(rel, None) is not None:
            write_report_meta(items)
    invalidate_cache()
    if not removed:
        return {"ok": False, "error": "没有删除任何文件"}
    return {"ok": True, "removed": removed}


class Handler(BaseHTTPRequestHandler):
    server_version = "StationReports/1.0"

    def _json(self, payload, code=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _html(self, path):
        with open(path, "r", encoding="utf-8") as handle:
            body = handle.read().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def log_message(self, fmt, *args):
        pass

    @staticmethod
    def _host_name(value):
        value = (value or "").strip().lower()
        if value.startswith("["):
            end = value.find("]")
            return value[1:end] if end != -1 else value
        if ":" in value:
            name, _, port = value.rpartition(":")
            if port.isdigit():
                return name
        return value

    def _request_origin_ok(self):
        """Host / Origin / Sec-Fetch-Site 校验：只接受本机同源请求。

        ALLOWED_HOSTS 支持通配符（如 *.app.github.dev，供 Codespaces 端口转发使用）。
        """
        if "*" in ALLOWED_HOSTS:
            return True

        def allowed(host):
            return any(fnmatch.fnmatch(host, pattern) for pattern in ALLOWED_HOSTS)

        if not allowed(self._host_name(self.headers.get("Host"))):
            return False
        origin = self.headers.get("Origin")
        if origin:
            try:
                origin_host = (urlparse(origin).hostname or "").lower()
            except Exception:
                return False
            if not allowed(origin_host):
                return False
        site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        if site and site not in ("same-origin", "none"):
            return False
        return True

    def _reject_foreign(self):
        if self._request_origin_ok():
            return False
        self._json({"ok": False, "error": "forbidden"}, 403)
        return True

    def do_GET(self):
        if self._reject_foreign():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            index = os.path.join(RESOURCE_DIR, "index.html")
            if os.path.isfile(index):
                return self._html(index)
            return self._json({"ok": False, "error": "index.html 缺失"}, 500)
        if path == "/api/reports":
            try:
                force = (parse_qs(parsed.query).get("force") or ["0"])[0] == "1"
                return self._json(build_payload(force=force))
            except Exception as exc:
                return self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)
        if path == "/api/reports/detail":
            report_id = (parse_qs(parsed.query).get("id") or [""])[0]
            detail = read_detail(report_id)
            if detail is None:
                return self._json({"ok": False, "error": "报告不存在或参数无效"}, 404)
            return self._json({"ok": True, **detail})
        if path == "/api/health":
            return self._json({"ok": True, "port": PORT, "root": STATION_ROOT})
        if path == "/api/detect/projects":
            return self._json({"ok": True, "projects": [
                {"id": p["id"], "group": p["group"], "cost": p["cost"], "about": p["about"]}
                for p in DETECT_PROJECTS
            ]})
        if path == "/api/detect/status":
            sid = (parse_qs(parsed.query).get("id") or [""])[0]
            return self._json({"ok": True, "state": detect_snapshot(sid or None),
                               "sessions": detect_sessions()})
        if path == "/api/profiles":
            try:
                return self._json({"ok": True, "profiles": list_profiles()})
            except Exception as exc:
                return self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)
        return self._json({"ok": False, "error": "not found"}, 404)

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:
            return {}

    def do_POST(self):
        if self._reject_foreign():
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if length > 0 and ctype != "application/json":
            return self._json({"ok": False, "error": "unsupported media type"}, 415)
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/models":
            body = self._read_body()
            base_url = str(body.get("baseUrl") or "").strip()
            api_key = str(body.get("apiKey") or "").strip()
            if not base_url or not api_key:
                return self._json({"ok": False, "error": "先填 Base URL 和 API Key"}, 400)
            try:
                return self._json(fetch_models(base_url, api_key))
            except Exception as exc:
                return self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)

        if path == "/api/detect/start":
            try:
                return self._json(start_detect(self._read_body()))
            except Exception as exc:
                return self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)

        if path == "/api/detect/cancel":
            return self._json(cancel_detect(self._read_body()))

        if path == "/api/reports/batch":
            body = self._read_body()
            ids = body.get("ids") if isinstance(body.get("ids"), list) else []
            try:
                return self._json(read_raws(ids))
            except Exception as exc:
                return self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)

        if path == "/api/reports/meta":
            body = self._read_body()
            try:
                return self._json(update_report_meta(body.get("id"), body))
            except Exception as exc:
                return self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)

        if path == "/api/reports/delete":
            body = self._read_body()
            try:
                return self._json(delete_report(body.get("id")))
            except Exception as exc:
                return self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)

        if path == "/api/profiles/save":
            return self._json(save_profile(self._read_body()))
        if path == "/api/profiles/delete":
            return self._json(delete_profile(self._read_body()))
        if path == "/api/profiles/touch":
            return self._json(touch_profile(self._read_body()))

        if path != "/api/open":
            return self._json({"ok": False, "error": "not found"}, 404)
        body = self._read_body()
        rel = decode_id(str(body.get("id") or ""))
        if not rel:
            return self._json({"ok": False, "error": "参数无效"}, 400)
        full = resolve_within_root(rel)
        if not full:
            return self._json({"ok": False, "error": "文件不存在"}, 404)
        try:
            if os.name == "nt":
                os.system('explorer /select,"%s"' % full.replace("/", "\\"))
            return self._json({"ok": True})
        except Exception as exc:
            return self._json({"ok": False, "error": str(exc)}, 500)


_MUTEX_HANDLE = None
_ERROR_ALREADY_EXISTS = 183


def acquire_single_instance():
    """Windows 命名互斥体，原子地保证只有一个报告中心进程。

    ctypes 必须显式声明 argtypes：否则 Python str 会按 ANSI 传给 W 函数，
    UTF-16 名称错位，互斥体形同虚设（实测会起两个实例抢同一端口）。
    """
    global _MUTEX_HANDLE
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (AttributeError, OSError):
        return True  # 非 Windows 平台跳过
    kernel32.CreateMutexW.argtypes = [
        ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR
    ]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    name = "Local\\ReportCenter_%d" % PORT
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, name)
    err = ctypes.get_last_error()
    if not handle:
        return True
    if err == _ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _MUTEX_HANDLE = handle
    return True


def port_in_use():
    """已有人在本机监听该端口，说明报告中心已经跑起来了。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.4)
    try:
        sock.connect((CHECK_HOST, PORT))
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def main():
    url = "http://%s:%d/" % (CHECK_HOST, PORT)
    if not acquire_single_instance() or port_in_use():
        # 单实例：不再起第二个进程，直接把已运行的页面打开
        print("报告中心已在运行: %s" % url)
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        return
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as exc:
        print("端口 %d 绑定失败: %s" % (PORT, exc))
        print("如果页面打不开，先关掉占用该端口的进程再重试。")
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        return
    if "--no-browser" not in sys.argv:
        threading.Timer(0.9, lambda: webbrowser.open(url)).start()
    print("检测站 · 报告中心: %s" % url)
    print("扫描根目录: %s" % STATION_ROOT)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
