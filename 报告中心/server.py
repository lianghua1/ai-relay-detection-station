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
  GET  /api/detect/support   按模型查各上游项目的参考样本支持情况（?model=...）
  GET  /api/detect/status    最近检测会话与当前状态（?id=...）
  POST /api/detect/start     发起检测（baseUrl/apiKey/model/protocol/mode/claimedModel/projects）
  POST /api/detect/cancel    停止某个检测会话（{"id": ...}）
  GET  /api/profiles         常用 Key 存档
  POST /api/profiles/save|delete|touch
  POST /api/models           拉取站点模型列表（{"baseUrl", "apiKey"}）
  POST /api/translate        把报告正文翻译成中文（默认 Google 免费机翻，失败回退大模型；
                             可选 {"engine": "llm"|"google"}，及 "baseUrl"/"apiKey"/"model"）
  GET  /api/upstreams        上游项目本地版本（?remote=1 顺带检查远端，&force=1 跳过缓存）
  POST /api/upstreams/update 对已安装的上游项目执行 git pull（{"names": [...]}，缺省更新全部）
  POST /api/open-url         用系统默认浏览器打开外链（{"url": "https://..."}）
"""

import base64
import copy
import ctypes
import fnmatch
import hashlib
import hmac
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
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from _t2s_data import T2S_CHARS, T2S_PHRASES


def to_simplified(text):
    """繁体转简体展示：先替换词组，再逐字映射；只影响返回值，不改文件。"""
    s = str(text or "")
    if not s:
        return s
    for trad, simp in T2S_PHRASES:
        if trad in s:
            s = s.replace(trad, simp)
    return "".join(T2S_CHARS.get(ch, ch) for ch in s)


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


def resource_file(rel):
    """打包后优先读 _MEIPASS；临时目录被清理时回退到 exe 同目录。"""
    candidates = [os.path.join(RESOURCE_DIR, rel)] if FROZEN else []
    candidates.append(os.path.join(APP_DIR, rel))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[-1]
STATION_ROOT = os.path.abspath(
    _arg_value("--station-root")
    or os.environ.get("REPORT_CENTER_STATION_ROOT")
    or os.path.dirname(HERE)
)
LIBRARY_DIR = os.path.join(STATION_ROOT, "报告库")
PORT = int(os.environ.get("REPORT_CENTER_PORT", "8795"))
HOST = os.environ.get("REPORT_CENTER_HOST", "127.0.0.1")
CHECK_HOST = "127.0.0.1" if HOST in ("0.0.0.0", "::") else HOST
# 只接受本机 Host / Origin 的请求，防 DNS rebinding 与跨站盲发。
# 反向代理部署时用 REPORT_CENTER_ALLOWED_HOSTS 显式加入域名（逗号分隔）。
ALLOWED_HOSTS = [h.strip().lower() for h in os.environ.get(
    "REPORT_CENTER_ALLOWED_HOSTS", "127.0.0.1,localhost,::1").split(",") if h.strip()]
MAX_BODY = 10 * 1024 * 1024

# 只监听回环地址时，Host/Origin 校验就足够；一旦用 REPORT_CENTER_HOST=0.0.0.0
# 或反代暴露出去，这几个端点等于对外开了「任意出网请求 + 任意 git pull + 删文件」，
# 必须带令牌（REPORT_CENTER_TOKEN）才让调。
LOOPBACK_ONLY = CHECK_HOST in ("127.0.0.1", "localhost", "::1")
AUTH_TOKEN = (os.environ.get("REPORT_CENTER_TOKEN") or "").strip()
TOKEN_GUARDED_PATHS = frozenset({
    "/api/models", "/api/translate", "/api/detect/start", "/api/upstreams/update",
    "/api/reports/delete", "/api/reports/meta", "/api/open",
})

# 单文件前端，样式与脚本都是内联的；报告正文经 esc/mdInline 转义后再插入。
# 这里禁掉一切外部来源，作为转义之外的第二道防线。
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "connect-src 'self'; font-src 'self' data:; object-src 'none'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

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
# 整表重建串行化：并发 force 刷新时只让一个线程真正扫描 + 解析，其余直接复用结果。
# （之前扫描/解析全在 _LOCK 外，两个刷新叠在一起会双倍吃 CPU）
_REBUILD_LOCK = threading.Lock()
# 单份报告的解析结果按 (mtime, size) 复用：报告内容没变就不重复 parse + assess。
# 这是刷新耗时的大头（76 份 / 1.6MB 原先要 1.4–2.4s）。
_PARSE_CACHE = {}
_PARSE_CACHE_MAX = 4000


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


def _md_label_re(label):
    """匹配「**结论**：值」「- 结论: 值」「> 结论 ：值」等写法。

    报告里的标签普遍是加粗的（`**鉴定结论**：一致`），旧写法只认裸标签，
    导致这些 Markdown 报告的结论/评分被当成缺失——评分覆盖率因此一直偏低。
    """
    return re.compile(
        r"^[\s\-*>|]*(?:\*\*|__)?\s*" + re.escape(label) + r"\s*(?:\*\*|__)?\s*[:：]\s*(.+?)\s*$",
        re.I)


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
                m = _md_label_re(lab).match(s)
                if m:
                    verdict = re.sub(r"(\*\*|__)", "", m.group(1)).strip()
                    break
            if verdict and len(verdict) > 24:
                verdict = verdict.split()[0]

        if score is None:
            for lab in _MD_SCORE_LABELS:
                val = None
                if cells and len(cells) >= 2 and cells[0].lower() == lab.lower():
                    val = cells[1]
                else:
                    m = _md_label_re(lab).match(s)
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


# --------------------------------------------------------------- 结论归一化
#
# 各检测工具的输出字段结构完全不同：有的给 verdict，有的只有 risk_level，
# 有的（ccfingerprint）判定只写在配套的 Markdown 里。这里把每份报告翻译成
# 同一套「结论卡」结构，前端只认这一种结构，不再自己猜字段：
#
#   {level, label, headline, findings[], probability?, score?, riskLevel?, checks?, notes[]}
#
# level：bad=有问题 / warn=存疑 / ok=未见异常 / unknown=无法判定 / na=不适用
#
# 三条原则：
#   1. 只翻译报告自己的结论与字段，不臆造；
#   2. 没有概率字段就明确写「未提供」，绝不拿匹配分/评分冒充概率；
#   3. 问题清单尽量带原文证据，方便点开报告复核。

ASSESS_LABELS = {"bad": "有问题", "warn": "存疑", "ok": "未见异常", "unknown": "无法判定", "na": "不适用"}


def _clip(text, limit=240):
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    return s[:limit] + ("…" if len(s) > limit else "")


def _get(data, key):
    value = data
    for part in key.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _first_num(data, keys):
    for key in keys:
        v = _get(data, key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
            return float(v)
    return None


def _finding(sev, title, detail=None, evidence=None):
    item = {"severity": sev if sev in ("bad", "warn", "info") else "info",
            "title": _clip(title, 260)}
    if detail:
        item["detail"] = _clip(detail, 600)
    if evidence is not None and str(evidence).strip():
        item["evidence"] = _clip(evidence, 400)
    return item


def _assess(level, headline, findings=None, probability=None, score=None, score_max=None,
            risk_level=None, checks=None, notes=None, basis=None):
    out = {"level": level if level in ASSESS_LABELS else "unknown",
           "label": ASSESS_LABELS.get(level, "无法判定"),
           "headline": _clip(headline, 420)}
    if findings:
        cleaned = [f for f in findings if f and f.get("title")]
        if cleaned:
            rank = {"bad": 0, "warn": 1, "info": 2}
            cleaned.sort(key=lambda f: rank.get(f.get("severity"), 3))
            out["findings"] = cleaned
    if probability:
        out["probability"] = probability
    if score is not None:
        out["score"] = score
    if score_max is not None:
        out["scoreMax"] = score_max
    if risk_level:
        out["riskLevel"] = str(risk_level)
    if checks:
        out["checks"] = checks
    if notes:
        out["notes"] = [n for n in notes if n]
    if basis:
        out["basis"] = basis
    return out


def _probability(value, label, hint=None):
    """把工具给的 0-1 或 0-100 概率统一成 0-1；不是数字就返回 None。"""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value != value:
        return None
    v = float(value)
    if 0 <= v <= 1:
        pct = v
    elif 1 < v <= 100:
        pct = v / 100.0
    else:
        return None
    out = {"value": round(pct, 4), "label": label}
    if hint:
        out["hint"] = hint
    return out


_BAD_EXACT = {"d", "f", "fail", "failed", "failure", "error", "critical", "high"}
_BAD_PARTS = ("mismatch", "inconsistent", "fake", "spoofed", "tampered", "broken", "invalid",
              "blocked", "untrusted", "rejected", "不一致", "不匹配", "掺假", "伪造", "降级",
              "不可信", "失败", "不可靠", "冒充")
_WARN_EXACT = {"c", "warn", "warning", "medium", "moderate", "marginal", "partial", "uncertain",
               "questionable", "suspect", "suspicious", "risky", "amber", "yellow",
               "uncalibrated", "inconclusive", "degraded", "unstable"}
_WARN_PARTS = ("存疑", "部分", "警告", "未校准")
_OK_EXACT = {"a", "b", "pass", "passed", "ok", "okay", "success", "succeeded", "good",
             "trusted", "trustworthy", "genuine", "consistent", "match", "matched", "clean",
             "normal", "healthy", "identical", "verified", "low", "none", "no drift", "no_drift"}
_OK_PARTS = ("一致", "可信", "通过", "正常", "未发现", "未见")


def _status_level(value):
    """把各种工具的状态词归一成 bad/warn/ok/unknown。"""
    s = str(value or "").strip().lower()
    if not s:
        return ""
    if s in _BAD_EXACT or any(part in s for part in _BAD_PARTS):
        return "bad"
    if s in _WARN_EXACT or any(part in s for part in _WARN_PARTS):
        return "warn"
    if s in _OK_EXACT or any(part in s for part in _OK_PARTS):
        return "ok"
    return "unknown"


def _assess_dubias(raw, data, ext, item):
    analysis = data.get("analysis") if isinstance(data.get("analysis"), dict) else {}
    if not analysis:
        if "scored_rounds" in data:
            rounds = data.get("requested_rounds")
            return _assess("unknown", "本轮没有产生可评分的回答（0/%s 轮完成评分），无法判定。" % (rounds if rounds is not None else "?"),
                           [_finding("warn", "采集未完成", "报告没有 analysis 结果，可能请求失败或回答无效")],
                           basis="scored_rounds=0")
        return None
    decision = str(analysis.get("decision") or "").lower()
    evidence = analysis.get("evidence") if isinstance(analysis.get("evidence"), dict) else {}
    claimed = pick(data, ["request.model", "model", "claimed_model"]) or item.get("model")
    pred = analysis.get("prediction_name") or analysis.get("prediction") or ""
    prob = _probability(analysis.get("probability"), "模型匹配概率", "参考库闭集内的相对概率，不含库外模型")
    used = analysis.get("used_outputs")
    findings = []
    if decision == "not_model":
        level = "bad"
        headline = "回答不像语言模型：疑似程序生成、排序或打乱后的数字，无法按模型指纹判定。"
        findings.append(_finding("bad", evidence.get("label") or "不像语言模型回答", evidence.get("reason")))
    elif decision == "unscorable":
        level = "unknown"
        headline = "有效样本不足，无法给出身份判定。"
        findings.append(_finding("warn", evidence.get("label") or "样本不足", evidence.get("reason")))
    elif decision == "partial":
        level = "warn"
        who = ("，候选第一为 %s" % pred) if pred else ""
        headline = "样本不足（%s/3 条有效回答）%s；只能给出候选排名，置信度不可用。" % (
            used if used is not None else "?", who)
        findings.append(_finding("warn", "部分样本排名", evidence.get("reason")))
    elif pred:
        same = bool(claimed) and str(pred).strip().lower() == str(claimed).strip().lower()
        if claimed and not same:
            level = "bad"
            headline = "指纹更像 %s，与宣称的 %s 不符。" % (pred, claimed)
            findings.append(_finding("bad", "模型身份不匹配", "报告排名第一为 %s" % pred,
                                      ("概率 %.1f%%" % (prob["value"] * 100)) if prob else None))
        elif prob and str(analysis.get("probability_status") or "").lower() == "reference_calibrated":
            level = "ok"
            headline = "指纹与宣称模型 %s 一致（库内匹配概率 %.1f%%）。" % (claimed or pred, prob["value"] * 100)
        else:
            level = "warn"
            headline = "排名第一为 %s，但置信度不可用，不能确认身份。" % pred
            findings.append(_finding("warn", "置信度不可用", evidence.get("reason")))
    else:
        level = "unknown"
        headline = "报告没有给出可用的身份判定。"
    notes = []
    if used is not None:
        notes.append("有效样本 %s/3" % used)
    return _assess(level, headline, findings, prob, notes=notes,
                   basis="analysis.decision=%s · probability_status=%s" % (
                       decision or "-", analysis.get("probability_status") or "-"))


_MEOW_REASON_ZH = {
    "samples_incomplete": "有效样本不完整（未达到计划的 60%）",
    "samples_exceed_plan": "采样数超过计划",
    "baseline_cell_missing": "基准库缺少对应单元",
    "uncalibrated": "基准未校准，无法给出可信判定",
    "unknown_claimed_model": "宣称模型不在基准库中",
    "multiple_thresholds": "多个模型同时超过阈值，无法唯一归因",
    "no_threshold": "没有模型达到判定阈值",
    "no_weighted_family": "没有可加权的模型族群",
}


def _assess_meow(raw, data, ext, item):
    fp = data.get("fingerprint") if isinstance(data.get("fingerprint"), dict) else {}
    if not fp:
        return None
    verdict = str(fp.get("verdict") or "").lower()
    reasons = [str(x) for x in (fp.get("reasons") or []) if str(x).strip()]
    claimed = fp.get("claimed_model") or data.get("claimed_model") or item.get("model")
    pred = fp.get("model")
    findings = [_finding("warn", _MEOW_REASON_ZH.get(reason, reason)) for reason in reasons]
    if verdict == "match":
        level = "ok" if not reasons else "warn"
        headline = "回答分布与宣称模型 %s 的基准一致%s。" % (
            claimed or pred or "", ("，但有 %d 项提示需要留意" % len(reasons)) if reasons else "")
    elif verdict == "mismatch":
        level = "bad"
        headline = "回答分布更像 %s，与宣称的 %s 不符。" % (pred or "其他模型", claimed or "模型")
        findings.insert(0, _finding("bad", "模型身份不匹配", "判定模型：%s；宣称：%s" % (pred or "-", claimed or "-")))
    elif verdict == "insufficient":
        level = "warn" if reasons else "unknown"
        headline = "样本不足或基准不可用，无法给出可信的身份判定。"
    else:
        level = "unknown"
        headline = "报告没有给出可用的身份判定。"
    notes = []
    if fp.get("valid_samples") is not None and fp.get("planned_samples"):
        notes.append("有效样本 %s/%s" % (fp.get("valid_samples"), fp.get("planned_samples")))
    return _assess(level, headline, findings, None, notes=notes,
                   basis="fingerprint.verdict=%s" % (verdict or "-"))


def _assess_modeltrace(raw, data, ext, item):
    if "decision" not in data and "prediction_name" not in data:
        return None
    decision = str(data.get("decision") or "").lower()
    pred = data.get("prediction_name") or data.get("prediction") or ""
    prob = _probability(data.get("probability"), "模型匹配概率", "绝对概率，包含库外未知来源概率")
    fam_prob = _probability(data.get("family_probability"), "家族匹配概率", "所属模型家族的绝对概率")
    reject = data.get("reject_reason_zh") or data.get("reject_reason")
    claimed = pick(data, ["claimed_model", "model", "requested_model"]) or item.get("model")
    findings = []
    if decision == "accept":
        if claimed and pred and str(pred).lower() != str(claimed).lower():
            level = "bad"
            headline = "归因结果更像 %s，与宣称的 %s 不符。" % (pred, claimed)
            findings.append(_finding("bad", "模型身份不匹配", "归因接受为 %s" % pred))
        else:
            level = "ok"
            headline = "归因接受：更像 %s%s。" % (pred or "未知模型",
                                                 ("（匹配概率 %.1f%%）" % (prob["value"] * 100)) if prob else "")
    elif decision == "reject":
        level = "warn"
        headline = "拒绝归因：%s" % (reject or "证据不足，无法确认身份")
        findings.append(_finding("warn", "归因被拒绝", reject))
    else:
        level = "unknown"
        headline = "报告没有给出可用的归因结论。"
    return _assess(level, headline, findings, prob or fam_prob,
                   basis="decision=%s" % (decision or "-"))


def _assess_llmprobe(raw, data, ext, item):
    ia = data.get("identityAssessment") if isinstance(data.get("identityAssessment"), dict) else {}
    if not ia:
        # 早期报告没有 identityAssessment：只能看探针执行情况与顶层 verdict。
        results = data.get("results") if isinstance(data.get("results"), list) else []
        errors = sum(1 for r in results if isinstance(r, dict) and str(r.get("status")) == "error")
        top_verdict = str(data.get("verdict") or "")
        score = _first_num(data, ["score"])
        score_max = _first_num(data, ["scoreMax", "score_max"])
        if top_verdict:
            return _assess(_status_level(top_verdict) or "unknown",
                           "报告结论：%s" % top_verdict, None,
                           score=score, score_max=score_max, basis="顶层 verdict")
        if results and errors >= max(1, len(results) // 2):
            return _assess("unknown", "检测未完成：%d/%d 项探针失败，无法判定。" % (errors, len(results)),
                           [_finding("warn", "探针大面积失败", "多数探针没有拿到有效回答，报告不足以支撑身份结论")],
                           basis="results 错误率")
        if score is None:
            return None
        notes = ["能力评分 %g/%g" % (score, score_max)] if score_max else []
        return _assess("unknown", "报告没有身份评估，只有能力评分，无法确认模型身份。",
                       notes=notes, score=score, score_max=score_max, basis="缺少 identityAssessment")
    status = str(ia.get("status") or "").lower()
    conf = _probability(ia.get("confidence"), "身份判定置信度", "工具对「与宣称模型一致」这一判断的置信度")
    flags = [str(x) for x in (ia.get("riskFlags") or []) if str(x).strip()]
    findings = []
    for flag in flags:
        sev = "bad" if re.search(r"token\s*膨|inflation|hidden system prompt|注入|injection", flag, re.I) else "warn"
        findings.append(_finding(sev, flag))
    score = _first_num(data, ["score"])
    score_max = _first_num(data, ["scoreMax", "score_max"])
    if status == "match":
        level = "ok" if not findings else "warn"
        headline = "身份评估与宣称模型一致" + ("，但发现 %d 项风险信号。" % len(findings) if findings else "。")
    elif status in ("mismatch", "different", "fail", "failed"):
        level = "bad"
        headline = "身份评估与宣称模型不一致。"
    else:
        level = "unknown"
        headline = "身份评估未给出可用结论。"
    notes = []
    if score is not None and score_max:
        notes.append("能力评分 %g/%g（%.0f%%）" % (score, score_max, score / score_max * 100))
    return _assess(level, headline, findings, conf, score=score, score_max=score_max,
                   notes=notes, basis="identityAssessment.status=%s · riskFlags %d 条" % (status or "-", len(flags)))


def _parse_ccfp_md(text):
    """从 ccfingerprint 的 Markdown 报告里抠出最终结论表与疑点清单。"""
    score = score_max = None
    verdict = None
    ability = None
    flags = []
    m = re.search(r"可信度评分[^\|\n]*\|\s*(\d+(?:\.\d+)?)\s*/\s*(\d+)", text)
    if m:
        score, score_max = float(m.group(1)), float(m.group(2))
    m = re.search(r"鉴定结论[^\|\n]*\|\s*([^\|\n]+)", text)
    if m:
        verdict = m.group(1).strip()
    m = re.search(r"能力通过率[：:]\s*\**\s*(\d+)%\**\s*[—\-–]+\s*([^\n]+)", text)
    if m:
        ability = (int(m.group(1)), m.group(2).strip())
    m = re.search(r"##[^\n]*疑点[^\n]*\n([\s\S]*?)(?=\n##\s|\Z)", text)
    if m:
        for line in m.group(1).splitlines():
            s = line.strip()
            if re.match(r"^[-*+]\s+", s):
                item = re.sub(r"^[-*+]\s+", "", s).strip()
                if item:
                    flags.append(item)
    return verdict, score, score_max, ability, flags


def _ccfp_sibling_md(rel):
    if not rel.lower().endswith(".json"):
        return ""
    stem = rel[:-5]
    for cand in (stem + ".md", stem + ".markdown"):
        full = resolve_within_root(cand)
        if full:
            try:
                with open(full, "r", encoding="utf-8", errors="replace") as handle:
                    return handle.read(MAX_FILE)
            except Exception:
                return ""
    return ""


def _assess_ccfingerprint(raw, data, ext, item):
    text = raw if ext in (".md", ".markdown") else _ccfp_sibling_md(item.get("file") or "")
    verdict = score = score_max = ability = None
    flags = []
    if text:
        verdict, score, score_max, ability, flags = _parse_ccfp_md(text)
    findings = [_finding("warn", f) for f in flags[:8]]
    if ability and ability[0] < 75:
        findings.append(_finding("warn", "能力通过率 %d%%" % ability[0], ability[1]))
    if verdict:
        level = _status_level(verdict)
        if level == "":
            level = "unknown"
        if level == "bad" and "存疑" in verdict:
            level = "warn"
        if level == "ok" and score is not None and score_max and score / score_max < 0.7:
            level = "warn"
        headline = "鉴定结论：%s%s" % (verdict, ("（可信度评分 %g/%g）" % (score, score_max)) if score is not None else "")
    elif score is not None and score_max:
        pct = score / score_max * 100
        level = "ok" if pct >= 75 else ("warn" if pct >= 50 else "bad")
        headline = "可信度评分 %g/%g。" % (score, score_max)
    elif ext == ".json":
        top_verdict = pick(data, ["verdict", "conclusion", "result"])
        top_score = _first_num(data, ["score"])
        if top_verdict or top_score is not None:
            level = _status_level(top_verdict) or (
                "ok" if top_score is not None and top_score >= 75 else
                ("warn" if top_score is not None and top_score >= 50 else "bad"))
            headline = "报告结论：%s" % (top_verdict or ("评分 %g" % top_score))
            return _assess(level, headline, findings, None, score=top_score,
                           score_max=100 if top_score is not None else None, basis="JSON 顶层结论")
        level = "unknown"
        headline = "原始作答 JSON 不含判定结论" + ("；同批次 Markdown 报告也没有读到。" if not text else "。")
    else:
        level = "unknown"
        headline = "报告没有提供明确结论。"
    return _assess(level, headline, findings, None, score=score, score_max=score_max,
                   basis="ccfingerprint 最终结论" if verdict else "JSON 原始作答")


def _assess_ccfp_iq(raw, data, ext, item):
    """ccfp iq：随机出题的能力/降智报告（kind=iq）。

    这是少数不靠「模型自报」也不靠固定题库的硬指标：每次按随机种子现场出题、
    答案由本地脚本判分；同时核对 reasoning_tokens、长上下文埋针和隐藏注入 token。
    """
    if not isinstance(data, dict) or str(data.get("kind") or "") != "iq":
        return None
    verdict = str(data.get("verdict") or "").lower()
    score = _first_num(data, ["score"])
    level = {"untrustworthy": "bad", "questionable": "warn",
             "trustworthy": "ok"}.get(verdict) or _status_level(verdict) or "unknown"

    findings = []
    has_hidden_prompt = False
    for flag_item in data.get("flags") or []:
        if isinstance(flag_item, dict):
            message = flag_item.get("message") or ""
            strong = bool(flag_item.get("strong"))
            note = bool(flag_item.get("note"))
            kind = str(flag_item.get("kind") or "")
        else:
            message, strong, note, kind = str(flag_item), False, False, ""
        if not message:
            continue
        hidden = kind.startswith("hidden-prompt")
        if hidden:
            has_hidden_prompt = True
        # 附加 prompt 不等于模型掺假：可能是 Codex/agent 通道自带；只有 strong
        # （同内容双通道能力显著不同）才升级。单独由 channel-probe 判通道类型。
        severity = "bad" if strong else ("warn" if hidden else ("info" if note else "warn"))
        findings.append(_finding(severity, message))
    if has_hidden_prompt:
        findings.append(_finding(
            "info", "附加 prompt 需先区分 Codex 通道与未知注入",
            "Codex/agent 上游会自带约 3k+ token 的 system prompt；这不等于模型替换。"
            "请配合 channel-probe 查看通道类型。"))

    pass_rate = data.get("pass_rate") if isinstance(data.get("pass_rate"), dict) else {}
    reasoning = data.get("reasoning") if isinstance(data.get("reasoning"), dict) else {}
    context = data.get("context") if isinstance(data.get("context"), dict) else {}
    round_scores = data.get("rounds") if isinstance(data.get("rounds"), list) else []
    notes = []
    if pass_rate:
        def _pct(value):
            return "%d%%" % round(float(value) * 100) if isinstance(value, (int, float)) else "-"
        notes.append("通过率：简单 %s / 中等 %s / 困难 %s" % (
            _pct(pass_rate.get("easy")), _pct(pass_rate.get("medium")), _pct(pass_rate.get("hard"))))
    if round_scores:
        notes.append("各轮得分：%s" % " / ".join(str(r) for r in round_scores))
    if reasoning.get("reported"):
        median_reasoning = reasoning.get("median_hard", reasoning.get("median"))
        notes.append("难题 reasoning_tokens 中位数：%s" % median_reasoning)
    if context.get("tokens"):
        found = context.get("found") if isinstance(context.get("found"), dict) else {}
        hit = sum(1 for ok in found.values() if ok)
        notes.append("长上下文 %s token，埋针命中 %d/%d" % (context.get("tokens"), hit, len(found) or 3))
    public = _public_model_spec(data.get("model"))
    official = public.get("official") if isinstance(public, dict) else None
    if isinstance(official, dict):
        notes.append("官方公开规格：上下文 %s / 最大输入 %s / 最大输出 %s / 知识截止 %s" % (
            format(int(official.get("context_window") or 0), ","),
            format(int(official.get("max_input_tokens") or 0), ","),
            format(int(official.get("max_output_tokens") or 0), ","),
            official.get("knowledge_cutoff") or "-"))

    label = data.get("label") or "未判定"
    headline = ("%s（能力得分 %g/100）" % (label, score)) if score is not None else str(label)
    if findings:
        headline += "；" + findings[0]["title"]
    return _assess(level, headline, findings, score=score,
                   score_max=100 if score is not None else None,
                   notes=notes, basis="ccfp iq 随机题 + 本地判分")


def _assess_mmlu_pro(raw, data, ext, item):
    """MMLU-Pro 公开题库报告：准确率 vs 公开基线。"""
    if not isinstance(data, dict) or data.get("benchmark") != "mmlu-pro":
        return None
    if data.get("error"):
        return _assess("unknown", "MMLU-Pro 未完成：%s" % data.get("error"),
                       [_finding("warn", "检测执行错误", str(data.get("error"))[:400])],
                       basis="public-bench error")
    accuracy = _first_num(data, ["accuracy"])
    baseline = _first_num(data, ["expected_baseline"])
    if accuracy is None:
        return _assess("unknown", "MMLU-Pro 没有产生可评分的答案，无法判断能力。",
                       basis="accuracy missing")
    findings = []
    for flag in data.get("flags") or []:
        if not isinstance(flag, dict):
            continue
        message = flag.get("message") or ""
        if not message:
            continue
        level_name = str(flag.get("level") or "").lower()
        findings.append(_finding("bad" if level_name == "red" else ("warn" if level_name == "yellow" else "info"),
                                 message))
    # 阈值跟着公开基线走：低于基线 8 分提示复测，低于 15 分视为能力明显不符。
    expected = baseline if baseline is not None else 0.894
    bad_below = max(0.55, expected - 0.15)
    warn_below = max(0.65, expected - 0.08)
    level = "bad" if accuracy < bad_below else ("warn" if accuracy < warn_below else "ok")
    headline = "MMLU-Pro %s 题准确率 %.1f%%" % (data.get("valid_count") or data.get("sample_size") or "?",
                                              accuracy * 100)
    if baseline:
        headline += "（公开参照基线 %.1f%%）" % (baseline * 100)
    notes = [
        "题目来源：%s" % (data.get("source") or "MMLU-Pro"),
        "样本：%s 题，有效 %s 题" % (data.get("sample_size"), data.get("valid_count")),
    ]
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    if usage.get("total_tokens"):
        notes.append("本次消耗 %s tokens" % format(int(usage["total_tokens"]), ","))
    prompt_tokens = []
    for item_row in data.get("items") or []:
        value = (item_row.get("usage") or {}).get("prompt_tokens")
        if isinstance(value, (int, float)):
            prompt_tokens.append(int(value))
    if prompt_tokens and min(prompt_tokens) < 50 and max(prompt_tokens) >= 1500:
        notes.append("本批请求混有直连和 Codex/大前缀通道，准确率只能作参考；"
                     "建议先跑 channel-probe 固定直连后再复测。")
    elif prompt_tokens and sum(prompt_tokens) / len(prompt_tokens) >= 1500:
        notes.append("本批请求普遍带大前缀（可能是 Codex 通道），不能直接当作裸模型能力。")
    if data.get("baseline_note"):
        notes.append(str(data["baseline_note"]))
    return _assess(level, headline, findings, score=round(accuracy * 100, 1), score_max=100,
                   notes=notes, basis="MMLU-Pro 公开题库 + 本地判分")


def _assess_channel_probe(raw, data, ext, item):
    """通道画像：Codex 包装不是模型掺假，只标成通道/透明度问题。"""
    if not isinstance(data, dict) or data.get("benchmark") != "channel-probe":
        return None
    if data.get("error"):
        return _assess("unknown", "通道画像未完成：%s" % data.get("error"),
                       [_finding("warn", "执行错误", str(data.get("error"))[:400])],
                       basis="channel-probe error")
    verdict = str(data.get("verdict") or "").lower()
    distribution = data.get("distribution") if isinstance(data.get("distribution"), dict) else {}
    total = sum(int(x) for x in distribution.values() if isinstance(x, (int, float))) or 1
    codex = int(distribution.get("codex") or 0)
    direct = int(distribution.get("direct") or 0)
    light = int(distribution.get("light") or 0)
    findings = []
    for flag in data.get("flags") or []:
        if isinstance(flag, dict) and flag.get("message"):
            findings.append(_finding("warn" if str(flag.get("level")).lower() == "yellow" else "info",
                                     flag["message"]))
    if verdict == "direct" and direct == total:
        level = "ok"
        headline = "直连 API：%d 次请求均无隐藏 system prompt" % total
    elif codex:
        level = "warn"
        headline = "Codex 通道包装：%d/%d 次请求带 Codex system prompt（不是模型替换）" % (codex, total)
    else:
        level = "warn"
        headline = "非直连通道：直连 %d / 轻量 %d / Codex %d / 失败 %d" % (
            direct, light, codex, int(distribution.get("error") or 0))
    notes = [
        "分类依据：极小 prompt 的 prompt_tokens；≤50 直连，50–1500 轻量，≥1500 Codex。",
        "Codex system prompt 是上游 agent 自带的指令，不等于中转伪造模型；但它会改变行为、消耗 input token。",
    ]
    first_sentence = str(data.get("first_sentence") or "").strip()
    if first_sentence:
        notes.append("系统提示首句：%s" % first_sentence[:300])
    if distribution:
        notes.append("样本分布：%s" % json.dumps(distribution, ensure_ascii=False))
    return _assess(level, headline, findings, notes=notes, basis="channel-probe 通道画像")


_MODEL_FP_BASELINE_OK = 64      # chat 输入的正常常数开销（system+role 一般 3~20）


def _assess_model_fp(raw, data, ext, item):
    """把 model-fp 的指纹 JSON 归一化成结论。

    核心判据：同一内容换不同长度发出去，tokenizer 组得到的是「绝对计数」和
    「相对基线归一后的差值」两套数。差值正常 => 分词是对的；基线异常高 =>
    每个请求都被前置了等量内容。两者同时成立，就是常数注入的铁证。
    """
    if not isinstance(data, dict):
        return None
    if data.get("error"):
        return _assess("unknown", "指纹采集未完成：%s" % data["error"], basis="model-fp")
    if str(data.get("schema") or "") != "model-fp/1":
        return None

    groups = data.get("groups") if isinstance(data.get("groups"), dict) else {}
    findings = []
    checks = {}

    tok = groups.get("tokenizer") if isinstance(groups.get("tokenizer"), dict) else {}
    counts = tok.get("counts") or {}
    vector = tok.get("vector") or {}
    if counts:
        baseline = min(counts.values())
        spread = (max(vector.values()) - min(vector.values())) if vector else 0
        checks["tokenizer 基线"] = baseline
        checks["分词差值"] = spread
        if baseline > _MODEL_FP_BASELINE_OK and spread <= 12:
            findings.append(_finding(
                "bad",
                "每个请求混入约 %d token 未知内容" % baseline,
                "换不同长度的内容发同一端点，计数差与真实分词完全对得上（差值仅 %d），"
                "但绝对基线恒定在 %d。分词没错，是每个请求都被无条件前置了一段等量内容，"
                "而且它进了 usage。" % (spread, baseline),
                evidence="counts=" + json.dumps(dict(list(counts.items())[:4]), ensure_ascii=False)))
        elif baseline > _MODEL_FP_BASELINE_OK:
            findings.append(_finding(
                "warn", "prompt token 常数开销偏高（%d）" % baseline,
                "基线高于正常 chat 开销，但差值也不稳定（%d），可能是分词差异或缓存计数。" % spread))
        else:
            checks["tokenizer"] = "正常（基线 %d）" % baseline

    fs = groups.get("first_step") if isinstance(groups.get("first_step"), dict) else {}
    if fs:
        supported = fs.get("logprobs_supported")
        keys = ((fs.get("structure") or {}).get("keys") or [])
        if supported and not keys:
            findings.append(_finding(
                "warn", "logprobs 被接受但概率未返回",
                "请求里带了 logprobs，响应里没有概率结构。说明字段级指纹（按概率分布比对）"
                "在这个端点上做不了——参数被收下，数据被吞掉。"))
            checks["logprobs"] = "接受但不返回"
        elif supported and keys:
            checks["logprobs"] = "可用（%s）" % ", ".join(str(k) for k in keys[:4])

    det = groups.get("determinism") if isinstance(groups.get("determinism"), dict) else {}
    if det.get("identical") is False:
        findings.append(_finding(
            "warn", "相同请求返回不同结果",
            "固定 seed / 温度 0 下两次输出不一致，可能存在多后端轮询或负载分流。"))
        checks["确定性"] = "不一致"
    elif det.get("identical") is True:
        checks["确定性"] = "一致"

    models = groups.get("metadata.models") if isinstance(groups.get("metadata.models"), dict) else {}
    model_count = (models.get("data") or {}).get("count")
    if isinstance(model_count, int):
        checks["模型目录"] = "%d 个" % model_count

    cost = data.get("cost") if isinstance(data.get("cost"), dict) else {}
    if cost.get("prompt_tokens"):
        checks["本轮消耗"] = "%s 请求 / %s prompt token" % (
            cost.get("requests"), cost.get("prompt_tokens"))

    bad = sum(1 for f in findings if f.get("severity") == "bad")
    warn = sum(1 for f in findings if f.get("severity") == "warn")
    if bad:
        level, headline = "bad", "用量层发现 %d 项硬异常" % bad
    elif warn:
        level, headline = "warn", "指纹已采，%d 项可疑" % warn
    else:
        level, headline = "ok", "指纹已采，无异常信号"

    return _assess(level, headline, findings=findings, checks=checks,
                   basis="model-fp 行为指纹（非真伪判定）")


def _assess_veridrop(raw, data, ext, item):
    if ext in (".md", ".markdown") and not data:
        # 项目源码里自带的月报/说明文档，不是针对某个目标的单次检测。
        if re.search(r"月报|排名|leaderboard|公开报告", raw[:2000], re.I):
            return _assess("na", "行业月报/说明文档，不是针对某个中转站的单次检测，不适用结论判定。",
                           basis="veridrop 文档")
        return None
    if "verdict" not in data and "total_score" not in data:
        return None
    verdict = str(data.get("verdict") or "").lower()
    score = _first_num(data, ["total_score", "score"])
    score_max = _first_num(data, ["score_max", "scoreMax"]) or (100.0 if score is not None else None)
    summary = data.get("summary") or ""
    run_error = data.get("run_error")
    results = data.get("results") if isinstance(data.get("results"), list) else []
    findings = []
    bad = warn = ok = 0
    for r in results:
        if not isinstance(r, dict):
            continue
        st = str(r.get("status") or "").lower()
        title = r.get("display_name") or r.get("name") or "检测项"
        if st in ("fail", "error"):
            bad += 1
            detail = r.get("error")
            details = r.get("details") if isinstance(r.get("details"), dict) else {}
            issues = details.get("issues") or []
            if not detail and issues:
                parts = []
                for x in issues[:3]:
                    if isinstance(x, dict):
                        parts.append(str(x.get("message") or x.get("issue") or x.get("reason") or ""))
                    else:
                        parts.append(str(x))
                detail = "; ".join(p for p in parts if p)
            findings.append(_finding("bad", title, detail))
        elif st == "warn":
            warn += 1
            findings.append(_finding("warn", title, r.get("error")))
        elif st == "pass":
            ok += 1
    if run_error:
        level = "unknown"
        headline = "检测未完成：%s" % run_error
        findings.insert(0, _finding("warn", "检测执行错误", run_error))
    elif verdict == "passed":
        level = "ok"
        headline = "协议对账通过" + ("（%s）" % summary if summary else "") + (("，评分 %.0f" % score) if score is not None else "")
    elif verdict == "marginal":
        level = "warn"
        headline = "基本合格但存在可疑项" + (("，评分 %.0f" % score) if score is not None else "")
    elif verdict == "failed":
        level = "bad"
        headline = "协议对账未通过" + (("，评分 %.0f" % score) if score is not None else "")
    elif verdict in ("a", "b", "c", "d", "f"):
        level = "ok" if verdict in ("a", "b") else ("warn" if verdict == "c" else "bad")
        headline = "评级 %s" % verdict.upper()
    else:
        level = "unknown"
        headline = "报告没有给出明确的协议对账结论。"
    return _assess(level, headline, findings, None, score=score, score_max=score_max,
                   checks={"total": len(results), "bad": bad, "warn": warn, "ok": ok},
                   basis="verdict=%s" % (verdict or "-"))


def _assess_casbin(raw, data, ext, item):
    if "grade" not in data and "ok" not in data and "checks" not in data:
        return None
    grade = str(data.get("grade") or "").upper()
    score = _first_num(data, ["score"])
    ok = data.get("ok")
    error = data.get("error")
    checks_raw = data.get("checks") if isinstance(data.get("checks"), list) else []
    findings = []
    for c in checks_raw:
        if not isinstance(c, dict):
            continue
        level = str(c.get("level") or "").lower()
        if level in ("warn", "alert", "fail", "bad"):
            facts = c.get("facts") or []
            findings.append(_finding("warn" if level == "warn" else "bad",
                                     c.get("title") or c.get("key") or "检测项",
                                     "; ".join(str(x) for x in facts[:3]) if facts else None))
    if isinstance(data.get("findings"), list):
        for f in data["findings"][:10]:
            if isinstance(f, str):
                findings.append(_finding("warn", f))
    if ok is False or grade in ("", "UNKNOWN"):
        level = "unknown"
        headline = "检测未完成" + ("：%s" % error if error else "") + "（无法对模型真伪下结论）"
        if error:
            findings.insert(0, _finding("warn", "检测执行错误", error))
    elif grade in ("A", "B"):
        level = "ok"
        headline = "真实性评级 %s" % grade
    elif grade == "C":
        level = "warn"
        headline = "真实性评级 C（存在可疑项）"
    elif grade in ("D", "F"):
        level = "bad"
        headline = "真实性评级 %s（问题较多）" % grade
    elif score is not None:
        level = "ok" if score >= 75 else ("warn" if score >= 60 else "bad")
        headline = "真实性评分 %.1f" % score
    else:
        level = "unknown"
        headline = "报告没有给出评级。"
    if level == "unknown":
        score = None  # 检测没跑完时的 0 分不是评价，别当成差评展示
    return _assess(level, headline, findings, None, score=score,
                   score_max=100 if score is not None else None, basis="grade=%s" % (grade or "-"))


_PUBLIC_BASELINES_PATH = os.path.join(STATION_ROOT, "data", "fp", "public-baselines.json")
_PUBLIC_BASELINES = None


def _public_model_spec(model):
    """读公开模型规格（上下文/最大输入/知识截止等），用于和黑盒实测值对照。"""
    global _PUBLIC_BASELINES
    if _PUBLIC_BASELINES is None:
        try:
            with open(_PUBLIC_BASELINES_PATH, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            _PUBLIC_BASELINES = payload.get("models") if isinstance(payload, dict) else {}
        except Exception:
            _PUBLIC_BASELINES = {}
    if not isinstance(_PUBLIC_BASELINES, dict):
        return None
    key = str(model or "").strip().lower()
    if not key:
        return None
    for name, spec in _PUBLIC_BASELINES.items():
        if str(name).strip().lower() == key and isinstance(spec, dict):
            return spec
    return None


def _assess_audit(raw, data, ext, item):
    if ext in (".md", ".markdown") and not data:
        m = re.search(r"风险评级\**\s*[：:]\s*([^\n]+)", raw)
        risk_text = m.group(1).strip() if m else ""
        cm = re.search(r"##\s*结论\s*\n+([\s\S]*?)(?=\n##\s|\Z)", raw)
        conclusion = _clip(cm.group(1), 500) if cm else ""
        level = "warn" if re.search(r"中|medium|moderate", risk_text, re.I) else (
            "bad" if re.search(r"高|high|critical", risk_text, re.I) else (
                "ok" if re.search(r"低|low|none", risk_text, re.I) else "unknown"))
        return _assess(level, ("风险评级 %s" % risk_text if risk_text else conclusion) or "报告没有给出明确结论",
                       [_finding("warn", "结论", conclusion)] if conclusion else None,
                       risk_level=risk_text or None, basis="Markdown 结论段")
    if "risk_level" not in data and "flags" not in data:
        return None
    risk = str(data.get("risk_level") or "").upper()
    flags = data.get("flags") if isinstance(data.get("flags"), list) else []
    coverage = data.get("coverage") if isinstance(data.get("coverage"), dict) else {}
    red, yellow, green = [], [], []
    for f in flags:
        if not isinstance(f, dict):
            continue
        msg = f.get("message") or f.get("title") or ""
        lv = str(f.get("level") or "").lower()
        if lv == "red":
            red.append(msg)
        elif lv == "yellow":
            yellow.append(msg)
        elif lv == "green":
            green.append(msg)
    findings = []
    surplus_red = []
    for msg in red[:8]:
        if re.search(r"input surplus|输入.*(多|超|盈余)", msg, re.I):
            surplus_red.append(msg)
            findings.append(_finding("warn", msg))
        else:
            findings.append(_finding("bad", msg))
    for msg in yellow[:12]:
        findings.append(_finding("warn", msg))
    for step in (coverage.get("crashed_steps") or []):
        findings.append(_finding("bad", "检测步骤崩溃：%s" % step))
    for step in (coverage.get("skipped_steps") or []):
        findings.append(_finding("warn", "检测步骤被跳过：%s" % step))
    for step in (coverage.get("risk_matrix_inconclusive_steps") or []):
        findings.append(_finding("warn", "风险矩阵不确定：%s" % step))
    level = "bad" if risk in ("CRITICAL", "HIGH") else (
        "warn" if risk == "MEDIUM" else ("ok" if risk in ("LOW", "NONE", "INFO") else "unknown"))
    headline = "风险等级 %s" % (risk or "未知")
    if surplus_red:
        findings.append(_finding(
            "info", "输入 token 前缀异常需先区分 Codex 通道",
            "约 3k–4k token 的固定前缀与 Codex agent 的 system prompt 相符；"
            "仅凭这一项不能判模型掺假，请配合 channel-probe 看通道类型。"))
        if red and len(surplus_red) == len(red):
            level = "warn"
            headline += "（仅 token 前缀异常，疑似 Codex 通道；不是模型替换）"

    # 公开规格对照：工具只测到 100K 字符时，不能证明官方 1M 级上下文；
    # 100K 字符就漏针本身也值得单独提示，但不能把「工具测试上限」误当成模型上限。
    public = _public_model_spec(item.get("model") or data.get("model"))
    official = public.get("official") if isinstance(public, dict) else None
    official_max_input = official.get("max_input_tokens") if isinstance(official, dict) else None
    context_upper_chars = None
    for msg in red + yellow:
        match = re.search(
            r"Context boundary:\s*([\d.]+)\s*K?\s*~\s*([\d.]+)\s*K?\s*chars[^\n]*max passed:\s*~?([\d,]+)\s*tokens",
            msg, re.I)
        if match:
            context_upper_chars = int(float(match.group(2)) * 1000)
            break
    if context_upper_chars and official_max_input:
        official_max_chars_floor = int(official_max_input) * 2  # 保守按 2 字符/token 估算
        if context_upper_chars < official_max_chars_floor:
            findings.append(_finding(
                "warn", "长上下文验证未覆盖官方公开规格",
                "本次只测到约 %s 字符，官方最大输入 %s tokens（粗估至少 %s 字符）；"
                "测试覆盖率约 %.0f%%，不能证明长上下文能力。" % (
                    format(context_upper_chars, ","), format(int(official_max_input), ","),
                    format(official_max_chars_floor, ","),
                    context_upper_chars / float(official_max_chars_floor) * 100),
                "source: %s" % (official.get("source") or "public model docs")))
            headline += "；长上下文只验到约 %s 字符（官方最大输入 %s tokens）" % (
                format(context_upper_chars, ","), format(int(official_max_input), ","))

    if red or yellow:
        headline += "：%d 项严重、%d 项警告" % (len(red), len(yellow))
        primary_red = next((msg for msg in red if msg not in surplus_red), red[0] if red else "")
        if primary_red:
            headline += "；" + primary_red
    return _assess(level, headline, findings, None, risk_level=risk or None,
                   checks={"total": len(flags), "bad": len(red), "warn": len(yellow), "ok": len(green)},
                   basis="risk_level=%s · flags %d 条" % (risk or "-", len(flags)))


def _assess_julius(raw, data, ext, item):
    platform = data.get("platform")
    if platform or data.get("matched_probes") is not None:
        notes = []
        if data.get("matched_probes") is not None:
            notes.append("匹配探针 %s 个" % data.get("matched_probes"))
        return _assess("na", "仅基础设施指纹：%s（不构成模型真伪结论）" % (platform or "未知平台"),
                       notes=notes, basis="julius 上游识别")
    if data.get("stdout") or data.get("exitCode") is not None:
        text = str(data.get("stdout") or "").strip()
        first = text.splitlines()[0][:200] if text else ""
        failed = bool(data.get("exitCode")) or bool(re.search(r"error|timeout|失败|超时", text, re.I))
        if failed:
            return _assess("unknown", "上游识别未完成：%s" % (first or "无输出"),
                           [_finding("warn", "检测执行错误", first)], basis="julius stdout")
        return _assess("na", "已执行上游识别，但结果未提供平台信息（不构成模型真伪结论）",
                       notes=[first] if first else None, basis="julius stdout")
    return None


# stealthprint 报告代码块里的英文 reason 固定句式 -> 中文。带数字的用分组保留原值。
# 命中不了的句子回退英文原文，避免吞掉以后新增的 reason。
_STEALTH_REASON_ZH = [
    (re.compile(r"^single letters differ by (\d+) tokens$", re.I),
     "单字母串计数相差 %s 个 token"),
    (re.compile(r"^concatenation is off by (\d+) tokens$", re.I),
     "拼接计数偏差 %s 个 token"),
    (re.compile(r"^identical request returned a different count$", re.I),
     "相同请求返回了不同的计数"),
    (re.compile(r"^L1 and vision counts cannot identify or exclude a model on this endpoint$", re.I),
     "L1 与 vision 计数无法在该端点识别或排除具体模型"),
]


def _stealth_reason_zh(s):
    s = str(s or "").strip()
    for pat, tpl in _STEALTH_REASON_ZH:
        m = pat.match(s)
        if m:
            return tpl % m.groups() if m.groups() else tpl
    return s


def _assess_stealthprint(raw, data, ext, item):
    if ext in (".md", ".markdown", ".txt"):
        m = re.search(r"count integrity:\s*(trusted|untrusted)([^\n]*)", raw, re.I)
        if not m:
            return None
        status = m.group(1).lower()
        tail = m.group(2).strip()
        block = re.search(r"```([\s\S]*?)```", raw)
        reasons = []
        if block:
            for line in block.group(1).splitlines():
                s = line.strip()
                if s and not s.lower().startswith("count integrity"):
                    reasons.append(_stealth_reason_zh(s))
        findings = [_finding("warn" if status == "trusted" else "bad", s) for s in reasons[:6]]
        if status == "trusted":
            return _assess("ok", "usage 计数可信：重复请求的计数差值稳定，未发现编造迹象。",
                           findings[:1], notes=[tail] if tail else None, basis="count integrity: trusted")
        return _assess("bad", "usage 计数不可信：重复请求的计数差值不一致，疑似编造或改写计费。" +
                       (" " + tail if tail else ""), findings, basis="count integrity: untrusted")
    if isinstance(data, dict) and ("scores" in data and "best" in data):
        return _assess("na", "评测数据集（逐模型批量对比），不是针对单个目标的检测报告，不适用结论判定。",
                       notes=["模型：%s" % data.get("model") if data.get("model") else None,
                              "最佳匹配 tokenizer：%s" % data.get("best")],
                       basis="stealthprint eval 数据集")
    if isinstance(data, dict) and ("verdict" in data or "score" in data):
        v = str(data.get("verdict") or "")
        score = _first_num(data, ["score"])
        return _assess(_status_level(v) or "unknown", "计费计数结论：%s" % v, None,
                       score=score, score_max=100 if score is not None else None)
    return None


def _assess_relaycheck(raw, data, ext, item):
    if "verdict" not in data and "headline" not in data:
        return None
    verdict = str(data.get("verdict") or "").lower()
    headline = data.get("headline")
    if isinstance(headline, dict):
        headline = headline.get("zh") or headline.get("en") or ""
    findings = []
    groups = data.get("groups") if isinstance(data.get("groups"), list) else []
    total = bad = warn = ok = 0
    for g in groups:
        if not isinstance(g, dict):
            continue
        for r in g.get("results") or []:
            if not isinstance(r, dict):
                continue
            total += 1
            st = str(r.get("status") or "").lower()
            title = r.get("title")
            if isinstance(title, dict):
                title = title.get("zh") or title.get("en") or ""
            detail = r.get("detail")
            if isinstance(detail, dict):
                detail = detail.get("zh") or detail.get("en") or ""
            if st in ("fail", "error"):
                bad += 1
                findings.append(_finding("bad", title or r.get("id") or "检测项", detail))
            elif st == "warn":
                warn += 1
                findings.append(_finding("warn", title or r.get("id") or "检测项", detail))
            elif st in ("pass", "ok"):
                ok += 1
    injected = _first_num(data, ["injectedTokens"])
    if injected and injected > 0:
        findings.insert(0, _finding("bad", "隐藏 input token：每请求多计 %g 个 token" % injected,
                                    "本地估算与实际计费不一致"))
    if verdict in ("inconsistent", "fail", "failed"):
        level = "bad"
    elif verdict in ("warn", "warning", "partial"):
        level = "warn"
    elif verdict in ("pass", "passed", "ok"):
        level = "ok"
    else:
        level = _status_level(verdict) or "unknown"
    notes = []
    if data.get("calibrated") is False:
        notes.append("统计指纹未校准（无参考指纹），p 值不可用")
    return _assess(level, headline or ("综合结论：%s" % verdict), findings, None,
                   checks={"total": total, "bad": bad, "warn": warn, "ok": ok},
                   notes=notes, basis="verdict=%s · %d 个组" % (verdict or "-", len(groups)))


def _assess_mpk(raw, data, ext, item):
    if data.get("adapter") != "api-catalog-probe":
        return None
    status = data.get("httpStatus")
    findings = []
    if (isinstance(status, int) and status >= 400) or status == 0:
        findings.append(_finding("warn", "模型目录拉取失败", "HTTP %s" % status))
        level = "warn"
        headline = "模型目录拉取失败（HTTP %s），无法提供溯源参考。" % status
    else:
        level = "na"
        headline = "不适用：仅拉取模型目录（HTTP %s），不判定模型真伪。" % status
    count = None
    if isinstance(data.get("catalog"), dict):
        arr = data["catalog"].get("data")
        if isinstance(arr, list):
            count = len(arr)
    return _assess(level, headline, findings,
                   notes=[("目录模型数：%d" % count) if count is not None else None],
                   basis="adapter=api-catalog-probe")


def _assess_summary(raw, data, ext, item):
    if data.get("adapter") != "batch-summary":
        return None
    jobs = data.get("jobs") if isinstance(data.get("jobs"), list) else []
    failed = [j for j in jobs if isinstance(j, dict) and str(j.get("status")) not in ("ok", "done", "success")]
    findings = [_finding("warn", "检测执行失败：%s" % j.get("project"), _clip(j.get("summary"), 220)) for j in failed]
    if failed:
        level = "warn"
        headline = "本轮全检汇总：%d/%d 项完成，%d 项执行失败（失败为执行问题，不代表模型有问题）。" % (
            len(jobs) - len(failed), len(jobs), len(failed))
    else:
        level = "na"
        headline = "本轮全检汇总：%d/%d 项完成。" % (len(jobs), len(jobs))
    return _assess(level, headline, findings,
                   checks={"total": len(jobs), "ok": len(jobs) - len(failed), "bad": len(failed)},
                   basis="adapter=batch-summary")


def _assess_generic(raw, data, ext, item):
    if not isinstance(data, dict) or not data:
        return None
    verdict = item.get("verdict")
    score = _first_num(data, ["score", "total_score", "authenticity_score", "grade_score"])
    level = _status_level(verdict) or ""
    if not level:
        if score is not None:
            level = "ok" if score >= 75 else ("warn" if score >= 55 else "bad")
        else:
            level = "unknown"
    headline = verdict or (("评分 %g" % score) if score is not None else "报告没有提供明确的整体结论。")
    findings = []
    for key in ("flags", "riskFlags", "findings", "issues", "warnings"):
        arr = data.get(key)
        if not isinstance(arr, list):
            continue
        for x in arr[:10]:
            if isinstance(x, str):
                findings.append(_finding("warn", x))
            elif isinstance(x, dict):
                msg = x.get("message") or x.get("title") or x.get("description") or x.get("reason")
                if msg:
                    lv = _status_level(x.get("level"))
                    findings.append(_finding(lv if lv in ("bad", "warn") else "warn", msg))
    return _assess(level, headline, findings, None, score=score,
                   score_max=100 if score is not None else None)


_ASSESSORS = {
    "dubias": _assess_dubias,
    "meow": _assess_meow,
    "ModelTrace": _assess_modeltrace,
    "LLMprobe-engine": _assess_llmprobe,
    "ccfingerprint": _assess_ccfingerprint,
    "ccfp-iq": _assess_ccfp_iq,
    "mmlu-pro": _assess_mmlu_pro,
    "channel-probe": _assess_channel_probe,
    "veridrop": _assess_veridrop,
    "model-fp": _assess_model_fp,
    "casbin-gateway": _assess_casbin,
    "api-relay-audit": _assess_audit,
    "julius": _assess_julius,
    "stealthprint": _assess_stealthprint,
    "relaycheck": _assess_relaycheck,
    "model-provenance-kit": _assess_mpk,
    "llm-relay-assessment": _assess_summary,
}


def assess_report(rel, raw, data, ext, item):
    """生成统一的结论卡数据；无法判断时返回 None，前端回退到原文/指标视图。"""
    project = str(item.get("project") or "")
    fn = _ASSESSORS.get(project)
    if fn is not None:
        try:
            result = fn(raw, data if isinstance(data, dict) else {}, ext, item)
            if result:
                return result
        except Exception:
            pass
    try:
        return _assess_generic(raw, data if isinstance(data, dict) else {}, ext, item)
    except Exception:
        return None


_VERDICT_NONE = re.compile(
    r"^(?:unknown|none|n/?a|null|-|—|未判定|无结论|无法判定|待判定|不适用)$", re.I)
# 「防伪造能力」「伪造检测」是维度名，不是结论；不能因为含「伪造」就算 bad。
_VERDICT_LABEL = re.compile(
    r"防伪造|反伪造|抗伪造|伪造检测|伪造识别|"
    r"anti[\s_-]?fake|fake[\s_-]?(?:detect|identif|resist)", re.I)
# 否定句优先于 bad：「未发现伪造」「no mismatch」是 pass，不是 bad。
_VERDICT_NEG_BAD = re.compile(
    r"(?:未|没有|无|未见|并未|not|no|non|without)\s*"
    r"(?:发现|检测到|检出|看到|存在|evidence\s+of|signs?\s+of)?\s*"
    r"(?:伪造|掺假|造假|篡改|异常|漂移|不一致|mismatch|fake|drift|tamper|inconsisten)",
    re.I)
# 「疑似伪造」「无法确认是否伪造」只能算存疑，不能算实锤。
_VERDICT_MAYBE_BAD = re.compile(
    r"(?:疑似|可能|存疑|可疑|无法(?:确认|判断|确定)|suspect|possible|likely|potential)\s*"
    r".{0,8}(?:伪造|掺假|造假|篡改|异常|漂移|不一致|mismatch|fake|drift|tamper|inconsisten)",
    re.I)
_VERDICT_BAD = re.compile(
    r"fail|fake|untrusted|mismatch|inconsisten|"
    r"掺假|造假|伪造|篡改|不可信|不通过|未通过|不合格|不一致|异常|失败|漂移|降级|"
    r"downgrade|degrad|tamper|^high$|high[\s_-]?risk|高风险|critical|^[def]$", re.I)
_VERDICT_WARN = re.compile(
    r"questionable|suspect|uncertain|partial|存疑|可疑|待定|待确认|疑似|"
    r"部分(?:一致|匹配|通过|可信)|中(?:等)?风险|存在风险|^c$", re.I)
_VERDICT_PASS = re.compile(
    r"^pass$|^ok$|genuine|trusted|trustworthy|verified|consistent|match|"
    r"no[\s_-]?drift|identified|authentic|真实|可信|一致|通过|正常|合格|"
    r"低风险|无风险|^low$|^[ab]$", re.I)


def _verdict_clause(clause):
    """判一个子句。子句级判断是为了避免「未发现伪造」被当成「伪造」。"""
    text = clause.strip(" \t\r\n.。;；:：,，、/|()（）[]【】\"'")
    if not text or _VERDICT_LABEL.search(text) or _VERDICT_NONE.search(text):
        return None
    if _VERDICT_MAYBE_BAD.search(text):
        return "warn"
    if _VERDICT_NEG_BAD.search(text):
        return "pass"
    if _VERDICT_BAD.search(text):
        return "bad"
    if _VERDICT_WARN.search(text):
        return "warn"
    if _VERDICT_PASS.search(text):
        return "pass"
    return None


def normalize_verdict(value):
    """把各家报告五花八门的结论字段归一成 pass / warn / bad / unknown。

    实测同一批报告里出现过 16 种写法（HIGH、A、B、pass、untrusted、
    「存疑 / questionable」、「可信 / trustworthy」…），前端筛选取的是归一值，
    原始字符串留在 verdictRaw 里给界面显示，不丢信息。

    先按分隔符拆子句再判，避免整串子串匹配的经典误判：
    「未发现伪造」不能因为含「伪造」就 bad，「防伪造能力」这种维度名也不能。
    多子句冲突时取最坏结果（bad > warn > pass）。
    """
    if value is None:
        return "unknown"
    text = re.sub(r"\s+", " ", str(value)).strip()
    if not text:
        return "unknown"
    if _VERDICT_NONE.fullmatch(text):
        return "unknown"
    parts = [p for p in re.split(
        r"[;,，；、/|]+|\s+(?:but|however)\s+|但|不过", text, flags=re.I) if p.strip()]
    levels = {_verdict_clause(p) for p in parts}
    levels.discard(None)
    for level in ("bad", "warn", "pass"):
        if level in levels:
            return level
    return "unknown"


def parse_report(rel, raw):
    # 繁体报告统一转简体后再解析，只影响展示，不改报告文件本身
    raw = to_simplified(raw)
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

    result = {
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
        "verdict": normalize_verdict(verdict),
        "verdictRaw": (str(verdict).strip() if verdict is not None else None),
        "score": score,
        "summary": summary,
        "sample": bool(re.search(r"示例|sample|example|fixture", rel.rsplit("/", 1)[-1], re.I)),
        "extra": extra,
    }
    try:
        result["assessment"] = assess_report(rel, raw, data, ext, result)
    except Exception:
        result["assessment"] = None
    return result


def _cached_parse(rel, full, sig):
    """按 (mtime, size) 复用解析结果；文件没变就不重跑 parse_report + assess_report。

    返回的 dict 只读复用，调用方必须在副本上写 mtime/note/flag，绝不能原地改缓存。
    """
    entry = _PARSE_CACHE.get(rel)
    if entry and entry.get("sig") == sig:
        return entry["item"]
    with open(full, "r", encoding="utf-8", errors="replace") as handle:
        raw = handle.read(MAX_FILE)
    item = parse_report(rel, raw)
    if len(_PARSE_CACHE) >= _PARSE_CACHE_MAX:
        _PARSE_CACHE.clear()
    _PARSE_CACHE[rel] = {"sig": sig, "item": item}
    return item


def _prune_parse_cache(alive):
    """删掉已经不存在（或被移入回收站）的文件的缓存条目。

    不能只在「缓存比存活文件多」时才清：删一份又加一份时数量相等，
    旧条目会一直留着，白占内存。
    """
    for rel in [r for r in _PARSE_CACHE if r not in alive]:
        _PARSE_CACHE.pop(rel, None)


def build_payload(force=False):
    started = time.time()
    with _LOCK:
        if not force and _CACHE["payload"] and started - _CACHE["at"] < _CACHE_TTL:
            return _CACHE["payload"]

    with _REBUILD_LOCK:
        # 双检：等待期间别的线程已经重建过，直接用它的结果，不再扫描第二遍
        with _LOCK:
            if _CACHE["payload"] and _CACHE["at"] >= started:
                return _CACHE["payload"]

        files = scan_files()
        alive = set(files)
        meta_map = load_report_meta()
        reports = []
        errors = []
        for rel in files:
            full = os.path.join(STATION_ROOT, rel.replace("/", os.sep))
            try:
                stat = os.stat(full)
                sig = (int(stat.st_mtime), stat.st_size)
                base = _cached_parse(rel, full, sig)
                # 浅拷贝即可：嵌套字段（assessment/extra）只读，且每次响应都会重新 json 序列化
                item = dict(base)
                item["mtime"] = time.strftime("%Y-%m-%dT%H:%M:%S",
                                              time.localtime(stat.st_mtime))
                meta = meta_map.get(rel) or {}
                item["note"] = meta.get("note") or ""
                item["flag"] = meta.get("flag") or ""
                reports.append(item)
            except Exception as exc:
                errors.append({"file": rel, "message": "%s: %s" % (type(exc).__name__, exc)})

        _prune_parse_cache(alive)
        reports.sort(key=lambda r: r["mtime"], reverse=True)
        projects = sorted({r["project"] for r in reports})
        # verdict 字段恒为 pass/warn/bad/unknown；unknown 不是「已判定」，
        # 不能拿 truthy 直接计数（旧口径会把 33 份无结论报告算成已判定）。
        verdict_counts = {"pass": 0, "warn": 0, "bad": 0, "unknown": 0}
        for item in reports:
            level = item.get("verdict")
            verdict_counts[level if level in verdict_counts else "unknown"] += 1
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
                "scored": sum(1 for r in reports if r.get("score") is not None),
                "verdicts": verdict_counts["pass"] + verdict_counts["warn"] + verdict_counts["bad"],
                "verdictUnknown": verdict_counts["unknown"],
                "verdictBreakdown": verdict_counts,
            },
            "reports": reports,
            "errors": errors,
        }
        with _LOCK:
            _CACHE["at"] = time.time()
            _CACHE["payload"] = payload
        return payload


def cache_stats():
    with _LOCK:
        age = (time.time() - _CACHE["at"]) if _CACHE["payload"] else None
    return {"parsed": len(_PARSE_CACHE), "ageSec": None if age is None else round(age, 1)}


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
    item = parse_report(rel, to_simplified(raw))
    if item.get("assessment"):
        item["assessment"] = translate_assessment(item["assessment"])
    item["mtime"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(os.path.getmtime(full)))
    meta = load_report_meta().get(rel) or {}
    item["note"] = meta.get("note") or ""
    item["flag"] = meta.get("flag") or ""
    item["raw"] = to_simplified(raw)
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
    # 日志前缀里可能先出现 "["（如 Node 的 [UNDICI-EHPA] 警告），不能只取最先出现的
    # 起始符；依次尝试每个候选起点，直到抠出一段能解析的完整 JSON。
    for start in sorted({i for i in (text.find("{"), text.find("[")) if i >= 0}):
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
            "--json", "--output", out, "--count", "3", "--parallel", "3", "--repeat", "1"]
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


def _run_model_fp(ctx, out_path, node, py, timeout, should_cancel, register_proc):
    """model-fp：34 个极小请求采多组指纹。

    只跑 metadata / tokenizer / first_step / protocol / determinism 五组。
    3463 token 那种常数偏移在 tokenizer 组一次就现形；continuation 对多数
    中转直接 skip、identity 是自报不可信。七组全跑一次要 115s / 8.7 万
    prompt token，这里砍掉的都是性价比最低的。
    """
    cwd = os.path.join(STATION_ROOT, "01-fingerprint", "model-fp")
    argv = [py, os.path.join(cwd, "scripts", "model_fp.py"), "probe",
            "--base-url", ctx["base"], "--api-key", ctx["key"],
            "--model", ctx["model"], "--label", "relay",
            "--groups", "metadata,tokenizer,first_step,protocol,determinism",
            "--out", out_path]
    code, output = _run_capture(argv, cwd, timeout=timeout,
                                should_cancel=should_cancel,
                                register_proc=register_proc)
    if os.path.exists(out_path) and os.path.getsize(out_path) > 2:
        return "指纹已采：tokenizer 偏移 + 协议形状 + 确定性"
    _write_json(out_path, {"schema": "model-fp/1", "error": "probe 未产出指纹",
                           "exitCode": code, "stdout": output[-4000:]})
    return "指纹采集失败，已保留原始输出"


def _run_ccfp_iq(ctx, out_path, node, py, timeout, should_cancel, register_proc):
    """ccfp iq：每次随机出题的降智/能力检测。

    与固定的 probe 题库不同，iq 用随机种子现场生成三档难度题，答案只在本地判分：
    背题、缓存答案、提前录好的“标准答案”都无效。标准档 23 题 × 3 轮，外加
    32k token 长上下文埋针；同时核对 reasoning_tokens 和隐藏注入 token。
    """
    cwd = os.path.join(STATION_ROOT, "02-hybrid", "ccfingerprint")
    level = _mode_of(ctx)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    raw_dir = os.path.join(STATION_ROOT, "data", "fp")
    os.makedirs(raw_dir, exist_ok=True)
    # 官方基线：把官方 API 用同一命令跑出的原始报告（含 seed/level）放到这个路径，
    # 之后每次检测自动复用同 seed + --baseline，对比得分/难题通过率/推理 token。
    baseline_path = os.path.join(raw_dir, "ccfp-iq-baseline-%s.json" % _safe_slug(ctx["model"]))
    baseline_seed = None
    if os.path.isfile(baseline_path):
        try:
            with open(baseline_path, "r", encoding="utf-8", errors="replace") as handle:
                baseline_data = json.load(handle)
            if str(baseline_data.get("kind") or "") == "iq":
                baseline_seed = baseline_data.get("seed")
                if baseline_data.get("level") in ("quick", "standard", "full"):
                    level = baseline_data["level"]
        except Exception:
            baseline_seed = None
    rounds = {"quick": "2", "standard": "3", "full": "3"}.get(level, "3")
    raw_path = os.path.join(raw_dir, "ccfp-iq-%s-raw.json" % stamp)
    md_path = os.path.join(raw_dir, "ccfp-iq-%s.md" % stamp)
    history_path = os.path.join(raw_dir, "ccfp-iq-history.jsonl")
    argv = [node, "bin/ccfp.js", "iq",
            "--base-url", ctx["base"], "--model", ctx["model"],
            "--api-key-env", "CCFP_API_KEY", "--level", level,
            "--rounds", rounds, "--report", raw_path, "--output", md_path,
            "--history", history_path, "--lang", "zh", "--json"]
    if baseline_seed is not None:
        argv += ["--seed", str(baseline_seed), "--baseline", baseline_path]
    if level in ("standard", "full"):
        argv.append("--long-output")
    if _protocol_of(ctx) in ("openai", "anthropic"):
        argv += ["--api", _protocol_of(ctx)]
    code, output = _run_capture(argv, cwd, env_extra={"CCFP_API_KEY": ctx["key"]},
                                timeout=timeout, should_cancel=should_cancel,
                                register_proc=register_proc)
    verdict = _parse_json_loose(output)
    if isinstance(verdict, dict) and verdict.get("kind") == "iq":
        _write_json(out_path, verdict)
        label = verdict.get("label") or verdict.get("verdict") or "-"
        return "随机题能力检测完成：%s（%s/100）" % (label, verdict.get("score", "-"))
    _write_json(out_path, {"kind": "iq", "error": "ccfp iq 未产出判定",
                           "exitCode": code, "stdout": output[-4000:]})
    return "随机题检测失败，已保留原始输出"


def _run_mmlu_pro(ctx, out_path, node, py, timeout, should_cancel, register_proc):
    """MMLU-Pro 公开题库：随机抽题、打乱选项、本地判分。"""
    cwd = os.path.join(STATION_ROOT, "02-hybrid", "public-bench")
    count = {"quick": "20", "standard": "60", "full": "150"}.get(_mode_of(ctx), "60")
    seed = str(time.time_ns() % 2147483647)
    argv = [py, os.path.join(cwd, "bench.py"), "mmlu-pro",
            "--base-url", ctx["base"], "--api-key", ctx["key"],
            "--model", ctx["model"], "--protocol",
            "anthropic" if _protocol_of(ctx) == "anthropic" else "openai",
            "--count", count, "--seed", seed, "--concurrency", "4",
            "--output", out_path]
    if str(ctx["model"]).lower().startswith("gpt-6"):
        argv += ["--reasoning-effort", "high"]
    code, output = _run_capture(argv, cwd, timeout=timeout,
                                should_cancel=should_cancel,
                                register_proc=register_proc)
    if os.path.exists(out_path) and os.path.getsize(out_path) > 2:
        try:
            with open(out_path, "r", encoding="utf-8", errors="replace") as handle:
                report = json.load(handle)
            return "MMLU-Pro %s 题：正确 %s/%s（%.1f%%）" % (
                report.get("sample_size", "?"), report.get("correct", "?"),
                report.get("valid_count", "?"), (report.get("accuracy") or 0) * 100)
        except Exception:
            pass
    _write_json(out_path, {"schema": "public-bench/1", "benchmark": "mmlu-pro",
                           "error": "MMLU-Pro 未产出报告", "exitCode": code,
                           "stdout": output[-4000:]})
    return "MMLU-Pro 检测失败，已保留原始输出"


def _run_channel_probe(ctx, out_path, node, py, timeout, should_cancel, register_proc):
    """通道画像：判断同一模型名实际命中直连 / 轻量中转 / Codex 通道。"""
    cwd = os.path.join(STATION_ROOT, "04-audit", "channel-probe")
    argv = [py, os.path.join(cwd, "channel_probe.py"),
            "--base-url", ctx["base"], "--api-key", ctx["key"],
            "--model", ctx["model"], "--samples", "6", "--output", out_path]
    code, output = _run_capture(argv, cwd, timeout=timeout,
                                should_cancel=should_cancel,
                                register_proc=register_proc)
    if os.path.exists(out_path) and os.path.getsize(out_path) > 2:
        try:
            with open(out_path, "r", encoding="utf-8", errors="replace") as handle:
                report = json.load(handle)
            return "通道画像：%s（%s）" % (report.get("label") or "-",
                                        report.get("distribution") or {})
        except Exception:
            pass
    _write_json(out_path, {"schema": "channel-probe/1", "benchmark": "channel-probe",
                           "error": "通道画像未产出报告", "exitCode": code,
                           "stdout": output[-4000:]})
    return "通道画像失败，已保留原始输出"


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
        # 13 个项目并发跑时，这个 Python 服务光 import numpy/scipy 就要 30s+；
        # 原来的 90s 启动窗口在负载下会误杀。ModelTrace 单独启动实测 36s。
        deadline = time.time() + 240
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
        # meow 本机独立启动实测约 9s，但并发检测时要加载基准包；给足启动窗口。
        deadline = time.time() + 240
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
    {"id": "model-fp", "group": "身份指纹", "cost": "低", "ext": ".json",
     "cwd": "01-fingerprint/model-fp", "category": "01-fingerprint",
     "runner": _run_model_fp, "timeout": 900,
     "about": "常数 token 偏移 / logprobs 是否返回 / 协议怪癖 / 确定性"},
    {"id": "LLMprobe-engine", "group": "身份指纹", "cost": "高", "ext": ".json",
     "cwd": "02-hybrid/LLMprobe-engine", "category": "02-hybrid",
     "build": _build_llmprobe, "capture": False, "timeout": 3600,
     "about": "96 个探针跑四层能力，判同族降级"},
    {"id": "ccfingerprint", "group": "身份指纹", "cost": "中", "ext": ".json",
     "cwd": "02-hybrid/ccfingerprint", "category": "02-hybrid",
     "build": _build_ccfp, "capture": False, "extraMd": True, "timeout": 900,
     "about": "问模型自己是谁：上下文长度、知识截止、能力通过率"},
    {"id": "ccfp-iq", "group": "身份指纹", "cost": "中", "ext": ".json",
     "cwd": "02-hybrid/ccfingerprint", "category": "02-hybrid",
     "runner": _run_ccfp_iq, "timeout": 1800,
     "about": "随机出题降智检测：每次新题 + 本地判分 + 长上下文 + 多轮"},
    {"id": "mmlu-pro", "group": "能力题库", "cost": "高", "ext": ".json",
     "cwd": "02-hybrid/public-bench", "category": "02-hybrid",
     "runner": _run_mmlu_pro, "timeout": 1800,
     "about": "MMLU-Pro 公开题库随机抽题，打乱选项后本地判分"},
    {"id": "channel-probe", "group": "通道审计", "cost": "低", "ext": ".json",
     "cwd": "04-audit/channel-probe", "category": "04-audit",
     "runner": _run_channel_probe, "timeout": 600,
     "about": "识别直连 / 轻量中转 / Codex 通道，区分通道包装与模型掺假"},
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

# ---------------------------------------------------------------- 型号支持判定
# 目的：发起检测时不再默认全选，而是先看各上游项目本地参考库里有没有当前型号。
# exact  = 库内有这个型号的参考样本，可以单独归因
# family = 只有同族参考（比如只有 GPT / GPT-6.1），能跑但不能当该型号的实锤
# generic = 不依赖型号库的协议 / 审计 / 计费 / 适配项目，任何模型都能跑
# none   = 本地库既没有该型号，也没有同族参考
_SUPPORT_LOCK = threading.Lock()
_SUPPORT_JSON_CACHE = {}
_SUPPORT_GENERIC = {
    "LLMprobe-engine", "veridrop", "casbin-gateway", "api-relay-audit",
    "julius", "stealthprint", "relaycheck", "model-provenance-kit",
    "llm-relay-assessment", "model-fp", "ccfp-iq", "mmlu-pro", "channel-probe",
}
SUPPORT_PATHS = {
    "dubias": os.path.join(STATION_ROOT, "01-fingerprint", "dubias", "data", "unified_bank.json"),
    "ModelTrace": os.path.join(STATION_ROOT, "01-fingerprint", "ModelTrace", "static", "data", "unified_bank.json"),
    "ccfingerprint": os.path.join(STATION_ROOT, "02-hybrid", "ccfingerprint", "src", "dataset.json"),
    "meow": os.path.join(STATION_ROOT, "01-fingerprint", "meow", "benchmarks", "index.json"),
}


def _load_json_cached(path):
    """按 mtime + size 缓存 JSON，避免每次换模型都重读 19MB 的 dubias 库。"""
    path = os.path.abspath(path)
    try:
        stat = os.stat(path)
    except OSError:
        return None
    with _SUPPORT_LOCK:
        hit = _SUPPORT_JSON_CACHE.get(path)
        if hit and hit[0] == stat.st_mtime_ns and hit[1] == stat.st_size:
            return hit[2]
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    with _SUPPORT_LOCK:
        _SUPPORT_JSON_CACHE[path] = (stat.st_mtime_ns, stat.st_size, data)
    return data


def _norm_model(value):
    """把中转站常见写法归一：openai/gpt-6.3-astra:free -> gpt-6.3-astra。"""
    text = str(value or "").strip().lower()
    if not text:
        return ""
    text = text.rsplit("/", 1)[-1]
    text = text.split(":", 1)[0]
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    text = re.sub(r"-\d{8}$", "", text)
    text = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", text)
    return text


def _family_of(norm):
    for fam in ("gpt", "claude", "gemini", "grok", "glm", "qwen",
                "deepseek", "kimi", "doubao", "minimax", "llama", "mistral"):
        if norm.startswith(fam):
            return fam
    return ""


def _bank_index(path):
    data = _load_json_cached(path)
    ids, families = set(), set()
    if not isinstance(data, dict):
        return ids, families
    for item in data.get("models") or []:
        if isinstance(item, dict):
            mid = item.get("id") or item.get("model_id") or item.get("display_name")
            fam = item.get("family") or item.get("family_name")
        else:
            mid, fam = item, ""
        mid = _norm_model(mid)
        if mid:
            ids.add(mid)
        fam = str(fam or "").strip().lower()
        if not fam and mid:
            fam = _family_of(mid)
        if fam:
            families.add(fam)
    return ids, families


def _bank_support(path, norm, title):
    if not norm:
        return "none", "未填模型，无法比对参考库", False
    ids, families = _bank_index(path)
    if norm in ids:
        return "exact", "%s 库内有该型号参考样本" % title, True
    fam = _family_of(norm)
    if fam and fam in families:
        return "family", "%s 库内只有 %s 同族参考，没有该型号样本" % (title, fam.upper()), False
    return "none", "%s 库内没有该型号或同族参考" % title, False


def _meow_support(norm):
    if not norm:
        return "none", "未填模型，无法比对基准包", False
    data = _load_json_cached(SUPPORT_PATHS["meow"])
    families = set()
    if isinstance(data, dict):
        for pkg in data.get("packages") or []:
            mode = str((pkg or {}).get("mode") or "").strip().lower()
            if mode:
                families.add(mode)
            name = str((pkg or {}).get("name") or "")
            low = name.lower()
            for fam in ("gpt", "claude", "gemini"):
                if fam in low:
                    families.add(fam)
    fam = _family_of(norm)
    if fam and fam in families:
        return "family", "meow 只有 %s 家族基准包，没有该型号专用基准" % fam.upper(), False
    return "none", "meow 没有该型号或同族基准包", False


def _ccfp_support(norm):
    if not norm:
        return "none", "未填模型，无法比对身份规则", False
    data = _load_json_cached(SUPPORT_PATHS["ccfingerprint"])
    if isinstance(data, dict):
        for item in data.get("identities") or []:
            if not isinstance(item, dict):
                continue
            pattern = item.get("pattern")
            if not pattern:
                continue
            try:
                if re.search(pattern, norm, re.I):
                    label = item.get("label") or pattern
                    return "family", "ccfingerprint 身份规则只覆盖 %s，没有该型号专用基线" % label, False
            except re.error:
                continue
    fam = _family_of(norm)
    if fam:
        return "family", "ccfingerprint 只有 %s 家族身份规则，没有该型号专用基线" % fam.upper(), False
    return "none", "ccfingerprint 没有该型号或同族身份规则", False


def _project_support(project_id, norm):
    if project_id == "dubias":
        return _bank_support(SUPPORT_PATHS["dubias"], norm, "dubias")
    if project_id == "ModelTrace":
        return _bank_support(SUPPORT_PATHS["ModelTrace"], norm, "ModelTrace")
    if project_id == "meow":
        return _meow_support(norm)
    if project_id == "ccfingerprint":
        return _ccfp_support(norm)
    if project_id in _SUPPORT_GENERIC:
        return "generic", "不依赖型号库，任意模型都能跑", True
    return "none", "没有该项目的支持规则", False


def model_support(model):
    norm = _norm_model(model)
    projects = []
    for project in DETECT_PROJECTS:
        level, reason, default = _project_support(project["id"], norm)
        projects.append({
            "id": project["id"],
            "level": level,
            "supported": level in ("exact", "family", "generic"),
            "default": default,
            "reason": reason,
        })
    return {"model": str(model or "").strip(), "normalized": norm, "projects": projects}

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

    with _UPD_START_LOCK:
        if _UPSTREAMS_UPDATING.locked():
            return {"ok": False, "error": "正在更新上游项目，请等更新完成再发起检测"}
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
                idle = [k for k, v in _DETECTS.items()
                        if v.get("status") != "running" and k != sid]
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


# --------------------------------------------------------------- 翻译（免费 Google 优先）
#
# 默认走 Google 网页翻译的 gtx 端点（沉浸式翻译同款），无需 Key、按段并发，
# 通常 1-3 秒返回。网络不通或接口报错时，回退到用户配置的大模型端点。

_GTX_ENDPOINT = "https://translate.googleapis.com/translate_a/single"
_GTX_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
_CODE_FENCE = re.compile(r"(```[\s\S]*?```)")
_CODE_TOKEN = "@@@%d@@@"


def _gtx_translate_once(text, target="zh-CN"):
    """翻译单个分段，返回译文字符串。"""
    query = urlencode({"client": "gtx", "sl": "auto", "tl": target, "dt": "t", "q": text})
    req = urllib.request.Request(_GTX_ENDPOINT + "?" + query, headers={
        "User-Agent": _GTX_UA, "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    segments = data[0] if isinstance(data, list) and data and isinstance(data[0], list) else []
    return "".join(str(s[0]) for s in segments if s and s[0])


def _split_translate_chunks(text, limit=3800):
    """按行切段：尽量不拆行，超长行才硬切。用 keepends 保证拼接逐字还原。"""
    lines = text.splitlines(keepends=True)
    if not lines:
        return []
    chunks, cur, size = [], [], 0
    for line in lines:
        length = len(line)
        if cur and size + length > limit:
            chunks.append("".join(cur)); cur, size = [], 0
        cur.append(line); size += length
        if length >= limit:
            chunks.append("".join(cur)); cur, size = [], 0
    if cur:
        chunks.append("".join(cur))
    return chunks


def _mask_code_blocks(text):
    blocks = []
    def repl(match):
        blocks.append(match.group(0))
        return _CODE_TOKEN % (len(blocks) - 1)
    return _CODE_FENCE.sub(repl, text), blocks


def translate_report_google(text, target="zh-CN"):
    """Google 免费机翻：分段并发 + 代码块保护。"""
    text = str(text or "")
    if len(text) > 70000:
        text = text[:70000] + "\n\n[正文超过 70000 字，已截断]"
    if not text.strip():
        return {"ok": False, "error": "没有可翻译的正文"}
    masked, blocks = _mask_code_blocks(text)
    chunks = _split_translate_chunks(masked)
    results = [None] * len(chunks)
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {pool.submit(_gtx_translate_once, chunk, target): i
                   for i, chunk in enumerate(chunks)}
        for future in futures:
            results[futures[future]] = future.result()
    out = "".join(results)
    for i, block in enumerate(blocks):
        token = _CODE_TOKEN % i
        out = re.sub(re.escape(token), lambda _m: block, out, flags=re.I)
        # 端点偶尔会把符号转成全角，做一次容错修复
        out = re.sub(r"＠＠＠\s*%d\s*＠＠＠" % i, lambda _m: block, out, flags=re.I)
    return {"ok": True, "translated": out.strip(), "engine": "google", "target": target}


def translate_report(text, base_url="", api_key="", model="", engine="google"):
    """翻译正文。默认免费 Google 机翻；失败时回退到用户配置的大模型端点。"""
    text = str(text or "")
    if not text.strip():
        return {"ok": False, "error": "没有可翻译的正文"}
    if (engine or "google").lower() in ("google", "auto", "free"):
        try:
            result = translate_report_google(text)
            if result.get("ok") and result.get("translated"):
                return result
        except Exception:
            pass  # 免费端点不通，走下面的大模型兜底
    result = translate_report_llm(text, base_url, api_key, model)
    if result.get("ok"):
        result["engine"] = "llm"
    return result


def translate_report_llm(text, base_url="", api_key="", model=""):
    """用用户已配置的 OpenAI 兼容端点把报告正文翻译成中文（兜底用）。"""
    text = str(text or "")
    if not text.strip():
        return {"ok": False, "error": "没有可翻译的正文"}
    if len(text) > 24000:
        text = text[:24000] + "\n\n[正文超过 24000 字，已截断]"
    if not base_url or not api_key:
        profile = next((p for p in list_profiles() if not p.get("broken")), None)
        if not profile:
            return {"ok": False, "error": "没有可用的 API 配置：请先在「发起检测」里保存一个常用 Key"}
        base_url = base_url or profile.get("baseUrl") or ""
        api_key = api_key or profile.get("apiKey") or ""
        model = model or profile.get("model") or ""
    base_url = base_url.strip().rstrip("/")
    if not base_url or not api_key:
        return {"ok": False, "error": "缺少 Base URL 或 API Key"}
    if not re.match(r"^https?://", base_url, re.I):
        return {"ok": False, "error": "Base URL 要以 http:// 或 https:// 开头"}
    model = model.strip() or "gpt-4o-mini"
    urls = [base_url + "/chat/completions"]
    if not base_url.lower().endswith("/v1"):
        urls.append(base_url + "/v1/chat/completions")
    system = (
        "你是技术报告翻译器。把用户提供的英文报告完整翻译成中文（简体中文）。"
        "要求：保留原有的 Markdown 标题、列表、表格和代码块结构；"
        "保留模型名、项目名、URL、文件路径、JSON 键名、数字和英文专有名词原样；"
        "只翻译自然语言描述部分，不要总结、不要补充、不要解释。只输出译文。"
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": text},
        ],
        "temperature": 0.2,
    }
    last_exc = None
    for url in urls:
        request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "station-report-center/1.0",
        }, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                result = json.loads(response.read().decode("utf-8", "replace"))
            choices = result.get("choices") if isinstance(result, dict) else None
            message = (choices[0].get("message") or {}) if choices else {}
            translated = str(message.get("content") or "").strip()
            if translated:
                return {"ok": True, "translated": translated,
                        "model": model, "endpoint": url}
            last_exc = ValueError("翻译接口返回了空内容")
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in (400, 401, 403, 404):
                break
        except Exception as exc:
            last_exc = exc
    return {"ok": False, "error": _friendly_net_error(last_exc) if last_exc else "翻译失败"}


# --------------------------------------------------------------- 结构化字段翻译
#
# 部分检测项目（如 api-relay-audit）输出的 assessment 字段是英文。
# 打开报告详情时把这些动态文本批量翻成中文，让结构化视图直接显示中文。
# 用内存缓存（按文本 hash），同一份报告重复打开不重复请求；翻译失败则原样返回。

_ASSESS_ZH_CACHE = {}
_ASSESS_ZH_LOCK = threading.Lock()
_ASSESS_SEP = "@@@%d@@@"


def _looks_english(text):
    """粗略判断是否需要翻译：含足量英文字母且中文很少。

    排除 technical 串（key=value、纯标识符、路径、URL、带编号的 flag 等），
    这些翻了反而破坏可读性。
    """
    s = str(text or "")
    if not s.strip():
        return False
    if "://" in s or s.lstrip().startswith(("/", "\\")):
        return False
    letters = sum(1 for c in s if "a" <= c.lower() <= "z")
    han = sum(1 for c in s if "\u4e00" <= c <= "\u9fff")
    if letters < 4 or letters <= han:
        return False
    # 纯 key=value 串（无空格）不翻
    if " " not in s and "=" in s:
        return False
    return True


def _batch_translate_short(texts, target="zh-CN"):
    """把多段短文本拼成一次请求翻译，按分隔符切分还原。返回等长列表。"""
    texts = [str(t or "") for t in texts]
    if not texts:
        return []
    parts = []
    for i, t in enumerate(texts):
        if i:
            parts.append(_ASSESS_SEP % (i - 1))
        parts.append(t)
    joined = "\n".join(parts)
    translated = _gtx_translate_once(joined, target)
    # 按 @@@N@@@ 切分；端点偶尔把符号转全角，一并兼容
    translated = re.sub(r"＠＠＠(\d+)＠＠＠", r"@@@\1@@@", translated)
    chunks = re.split(r"@@@\d+@@@", translated)
    if len(chunks) == len(texts):
        return [c.strip() for c in chunks]
    # 切分失败（分隔符被翻掉/吞掉）：整段作为第一条，其余退回原文
    result = [(translated or "").strip()]
    result.extend(texts[1:])
    return result[:len(texts)]


def _translate_text_cached(text, target="zh-CN"):
    """翻译单段文本并缓存；不可译或失败时原样返回。"""
    if not _looks_english(text):
        return text
    key = hashlib.md5((target + "\x00" + str(text)).encode("utf-8")).hexdigest()
    with _ASSESS_ZH_LOCK:
        cached = _ASSESS_ZH_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        out = _batch_translate_short([text], target)[0]
        out = out or text
    except Exception:
        out = text
    with _ASSESS_ZH_LOCK:
        _ASSESS_ZH_CACHE[key] = out
    return out


def translate_assessment(assessment):
    """把 assessment 里的英文动态字段翻成中文，返回新对象（不改原对象）。

    所有待译字段合并成一次 Google 请求，避免逐字段请求导致打开报告变慢。
    每个字段按内容 hash 缓存，重复打开同一份报告零请求。
    """
    if not assessment:
        return assessment
    a = copy.deepcopy(assessment)
    slots = []  # (取值的 setter, 原文本)
    def add(container, key):
        val = container.get(key)
        if _looks_english(val):
            slots.append((container, key, val))

    add(a, "headline")
    add(a, "basis")
    for n in a.get("notes") or []:
        if _looks_english(n):
            slots.append((None, n, n))  # notes 是字符串列表，特殊处理
    for f in a.get("findings") or []:
        for key in ("title", "detail", "evidence"):
            if _looks_english(f.get(key)):
                slots.append((f, key, f[key]))
    if not slots:
        return a

    # 按 hash 分批：缓存命中的直接填，未命中的收集起来一次翻译
    pending = []
    pending_keys = []
    for container, key, val in slots:
        h = hashlib.md5(("zh-CN" + "\x00" + str(val)).encode("utf-8")).hexdigest()
        with _ASSESS_ZH_LOCK:
            cached = _ASSESS_ZH_CACHE.get(h)
        if cached is not None:
            if container is None:
                pass  # notes 的缓存回写见下
            else:
                container[key] = cached
        else:
            pending.append(val)
            pending_keys.append((container, key, h, val))

    translated = []
    if pending:
        try:
            translated = _batch_translate_short(pending)
        except Exception:
            translated = []
    for i, (container, key, h, val) in enumerate(pending_keys):
        out = (translated[i] if i < len(translated) else "") or val
        with _ASSESS_ZH_LOCK:
            _ASSESS_ZH_CACHE[h] = out
        if container is not None:
            container[key] = out

    # notes：重建列表，命中缓存的也替换
    if a.get("notes"):
        a["notes"] = [_ASSESS_ZH_CACHE.get(
            hashlib.md5(("zh-CN" + "\x00" + str(n)).encode("utf-8")).hexdigest(), n)
            for n in a["notes"]]
    return a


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
            out.append({"id": report_id, "rel": rel, "raw": to_simplified(raw)})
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


TRASH_DIR = os.path.join(LIBRARY_DIR, ".trash")
_TRASH_REL = "报告库/.trash"


def _trash_file(full):
    """把文件移进 报告库/.trash/<时间戳>/，保留库内相对路径，便于手工恢复。

    页面上的「删除」不再物理抹掉报告——报告是检测证据，误点一次不该找不回来。
    .trash 以点开头，scan_files 本来就跳过，不会重新出现在列表里。
    """
    root = os.path.realpath(LIBRARY_DIR)
    real = os.path.realpath(full)
    if not real.startswith(root + os.sep):
        return None
    stage = os.path.join(TRASH_DIR, time.strftime("%Y%m%d-%H%M%S"))
    dest = os.path.join(stage, os.path.relpath(real, root))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.exists(dest):
        base, ext = os.path.splitext(dest)
        dest = "%s-%d%s" % (base, int(time.time() * 1000) % 1000, ext)
    shutil.move(real, dest)
    return dest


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
                moved = _trash_file(partner)
                if moved:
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
    return {"ok": True, "removed": removed, "trash": _TRASH_REL,
            "hint": "已移入 %s（可手工恢复）" % _TRASH_REL}


# ------------------------------------------------------- 上游项目检查 / 更新
#
# 报告中心按 upstreams.json 比对本地 HEAD 与远端 HEAD；更新只对已安装项目做
# `git pull --ff-only`（不额外指定深度，浅仓库按原边界增量拉取）。不在网页里
# 克隆缺失项目（留给 setup 脚本，避免在 Python 里重复各项目的初始化细节，
# 例如 dubias 的换行符处理）。

UPSTREAMS_PATH = os.path.join(STATION_ROOT, "upstreams.json")
_UPSTREAMS_LOCAL_CACHE = {"at": 0.0, "sign": None, "items": None}
_UPSTREAMS_REMOTE_CACHE = {"at": 0.0, "items": None}
_UPSTREAMS_LOCAL_TTL = 8.0
_UPSTREAMS_REMOTE_TTL = 60.0
_UPSTREAMS_LOCK = threading.Lock()
_UPSTREAMS_UPDATING = threading.Lock()
# 让「开始检测」与「开始更新上游」互斥，避免一边拉源码一边跑检测。
_UPD_START_LOCK = threading.Lock()
# 所有上游仓库都是公开 HTTPS；禁止 git 弹凭据窗口，避免自动更新时卡住。
_GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
# 浅克隆只有 tip，git 会把「远端新增提交」误判成分叉。命中这些提示时先补深再快进。
_SHALLOW_UPDATE_HINT = re.compile(
    r"not possible to fast-forward|diverging branches|forced update|unrelated histories|shallow",
    re.I,
)
# 本机代理偶尔会在并发检查时断一下 TLS；对明确的网络错误重试一次，不把瞬时抖动报成故障。
_GIT_NET_HINT = re.compile(
    r"tls connect error|failed to connect|could not resolve|connection was reset|"
    r"early eof|rpc failed|remote end hung up|unable to access|operation timed out",
    re.I,
)
# 依赖清单变化后，仅拉源码不会更新 node_modules / Python 依赖；界面需要提示重装。
_SETUP_FILE_HINT = re.compile(
    r"(^|/)(package(-lock)?\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|"
    r"requirements[^/]*\.txt|pyproject\.toml|setup\.py|Pipfile|poetry\.lock|"
    r"go\.mod|go\.sum|Cargo\.toml|Cargo\.lock)$",
    re.I,
)
# 更新被打断（Ctrl+C、断电、超时杀进程）会留下 .git/shallow.lock 之类的锁文件。
# git 只会报 `Unable to create ...: File exists` 并直接退出，既不会自愈，也不会
# 落进上面的 shallow 提示分支（那段兜底的 deepen/unshallow 同样要抢这把锁，只会重复失败）。
_STALE_LOCK_HINT = re.compile(
    r"unable to create '[^']*\.lock'|another git process|\.lock'?:? file exists|"
    r"lock file already exists|index\.lock",
    re.I,
)
# 只清理 git 自己会在仓库根写的那几个锁，不碰 objects/ 里的临时文件。
_STALE_LOCK_FILES = ("shallow.lock", "index.lock", "HEAD.lock", "config.lock",
                     "packed-refs.lock", "FETCH_HEAD.lock", "ORIG_HEAD.lock")
# 预检阈值：锁闲置超过这个时间才认为是被遗弃的，避免误删并发进程正持有的锁。
_STALE_LOCK_TTL = 120.0
# git 已经明确报锁冲突后再清时的阈值，放宽到 10 秒，只拦真正刚创建的锁。
_STALE_LOCK_RETRY_TTL = 10.0


def _clear_stale_locks(target, ttl=_STALE_LOCK_TTL):
    """删除闲置超过 ttl 秒的 git 锁文件，返回清掉的锁名列表。"""
    git_dir = os.path.join(target, ".git")
    if not os.path.isdir(git_dir):
        return []
    now = time.time()
    cleared = []
    for name in _STALE_LOCK_FILES:
        path = os.path.join(git_dir, name)
        try:
            if now - os.path.getmtime(path) < ttl:
                continue
            os.remove(path)
            cleared.append(name)
        except OSError:
            continue
    return cleared


def _upstream_dir(rel):
    """把清单里的相对目录限制在检测站根目录内，防止清单被改后误动站外目录。"""
    raw = str(rel or "").replace("\\", "/")
    if not raw or "\0" in raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return None
    parts = [p for p in raw.split("/") if p]
    if not parts or ".." in parts:
        return None
    root = os.path.realpath(STATION_ROOT)
    full = os.path.realpath(os.path.join(root, *parts))
    if full == root or not full.startswith(root + os.sep):
        return None
    return full


def _upstream_binary_path(target, rel):
    """构建产物路径必须在项目目录内。"""
    raw = str(rel or "").replace("\\", "/")
    if not raw or "\0" in raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return None
    parts = [p for p in raw.split("/") if p]
    if not parts or ".." in parts:
        return None
    root = os.path.realpath(target)
    full = os.path.realpath(os.path.join(root, *parts))
    if not full.startswith(root + os.sep):
        return None
    return full


def _manifest_items():
    """读取 upstreams.json；缺失（如 Docker 只读演示）时返回 None。"""
    try:
        with open(UPSTREAMS_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return None
    raw = data.get("upstreams") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return None
    items = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        rel = str(entry.get("dir") or "")
        name = str(entry.get("name") or "").strip()
        repo = str(entry.get("repo") or "").strip()
        if not _upstream_dir(rel) or not name or not repo:
            continue
        items.append({
            "name": name,
            "dir": rel.replace("\\", "/").strip("/"),
            "repo": repo,
            "license": str(entry.get("license") or ""),
            "role": str(entry.get("role") or ""),
            "build": str(entry.get("build") or ""),
            "binary": str(entry.get("binary") or ""),
            "about": str(entry.get("about") or ""),
        })
    return items or None


def _upstream_local(item):
    target = _upstream_dir(item["dir"])
    info = dict(item)
    info.update({
        "installed": False, "git": False, "head": None, "headFull": None,
        "date": None, "subject": None, "headTs": None, "dirty": False, "error": None,
        "needsRebuild": False, "buildReason": None, "buildCommand": item.get("build") or None,
    })
    if not target or not os.path.isdir(target):
        return info
    if not os.path.isdir(os.path.join(target, ".git")):
        info["error"] = "目录不是 git 克隆，无法自动更新"
        return info
    info["installed"] = True
    git = shutil.which("git")
    if not git:
        info["error"] = "本机未找到 git"
        return info
    info["git"] = True
    try:
        code, text = _run_capture([git, "log", "-1", "--format=%H%n%cI%n%s%n%ct"],
                                  cwd=target, timeout=8, env_extra=_GIT_ENV)
        if code != 0:
            info["error"] = _tail(text, 260) or "读取 git 版本失败"
            return info
        lines = text.strip().splitlines()
        if len(lines) >= 1:
            info["headFull"] = lines[0].strip()
            info["head"] = info["headFull"][:8]
        if len(lines) >= 2:
            info["date"] = lines[1].strip()
        if len(lines) >= 3:
            info["subject"] = lines[2].strip()
        if len(lines) >= 4:
            try:
                info["headTs"] = float(lines[3].strip())
            except ValueError:
                pass
        code, text = _run_capture([git, "status", "--porcelain", "--untracked-files=no"],
                                  cwd=target, timeout=8, env_extra=_GIT_ENV)
        if code == 0:
            info["dirty"] = bool(text.strip())
        if item.get("build"):
            # Go 二进制 / TS dist 不在上游仓库里跟踪，拉源码不会更新它们；
            # 用构建产物 mtime 与 HEAD 提交时间比，提示「需重新构建」。
            binary = _upstream_binary_path(target, item.get("binary"))
            if not binary or not os.path.isfile(binary):
                info["needsRebuild"] = True
                info["buildReason"] = "构建产物不存在"
            elif info.get("headTs") and os.path.getmtime(binary) + 1 < info["headTs"]:
                info["needsRebuild"] = True
                info["buildReason"] = "构建产物早于最新源码"
    except Exception as exc:
        info["error"] = "%s: %s" % (type(exc).__name__, exc)
    return info


def _upstream_remote(item):
    """只取远端默认分支的 HEAD，不下载对象，比完整 fetch 轻很多。"""
    info = dict(item)
    info.update({"remoteSha": None, "remoteRef": None, "remoteError": None})
    git = shutil.which("git")
    if not git:
        info["remoteError"] = "本机未找到 git"
        return info
    try:
        code, text = _run_capture([git, "ls-remote", "--symref", item["repo"], "HEAD"],
                                  cwd=STATION_ROOT, timeout=18, env_extra=_GIT_ENV)
        if code != 0 and _GIT_NET_HINT.search(text or ""):
            time.sleep(0.8)
            code, text = _run_capture([git, "ls-remote", "--symref", item["repo"], "HEAD"],
                                      cwd=STATION_ROOT, timeout=18, env_extra=_GIT_ENV)
    except Exception as exc:
        info["remoteError"] = "%s: %s" % (type(exc).__name__, exc)
        return info
    if code != 0:
        info["remoteError"] = _tail(text, 260) or "git ls-remote 失败"
        return info
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("ref: "):
            bits = line.split()
            if len(bits) >= 2:
                info["remoteRef"] = bits[1]
        elif "\t" in line:
            sha = line.split("\t", 1)[0].strip()
            if re.fullmatch(r"[0-9a-fA-F]{40}", sha):
                info["remoteSha"] = sha.lower()
    if not info["remoteSha"]:
        info["remoteError"] = _tail(text, 260) or "未找到远端 HEAD"
    return info


def _upstreams_local_items():
    items = _manifest_items()
    if not items:
        return []
    try:
        sign = os.path.getmtime(UPSTREAMS_PATH)
    except OSError:
        sign = None
    now = time.time()
    with _UPSTREAMS_LOCK:
        if (_UPSTREAMS_LOCAL_CACHE["items"] is not None
                and _UPSTREAMS_LOCAL_CACHE["sign"] == sign
                and now - _UPSTREAMS_LOCAL_CACHE["at"] < _UPSTREAMS_LOCAL_TTL):
            return [dict(x) for x in _UPSTREAMS_LOCAL_CACHE["items"]]
    with ThreadPoolExecutor(max_workers=4) as pool:
        local = list(pool.map(_upstream_local, items))
    with _UPSTREAMS_LOCK:
        _UPSTREAMS_LOCAL_CACHE.update({"at": time.time(), "sign": sign, "items": local})
    return [dict(x) for x in local]


def upstreams_status(remote=False, force=False):
    items = _manifest_items()
    git = shutil.which("git")
    if items is None:
        return {
            "ok": True, "manifest": False, "git": bool(git), "checked": False,
            "items": [], "summary": {"total": 0, "installed": 0,
                                     "outdated": None, "errors": 0},
            "checkedAt": None,
        }
    local = _upstreams_local_items()
    if remote:
        remote_map = {}
        now = time.time()
        with _UPSTREAMS_LOCK:
            cached = None
            if (not force and _UPSTREAMS_REMOTE_CACHE["items"] is not None
                    and now - _UPSTREAMS_REMOTE_CACHE["at"] < _UPSTREAMS_REMOTE_TTL):
                cached = [dict(x) for x in _UPSTREAMS_REMOTE_CACHE["items"]]
        if cached is not None:
            remote_map = {x["name"]: x for x in cached}
        else:
            with ThreadPoolExecutor(max_workers=4) as pool:
                checked = list(pool.map(_upstream_remote, items))
            remote_map = {x["name"]: x for x in checked}
            with _UPSTREAMS_LOCK:
                _UPSTREAMS_REMOTE_CACHE.update({"at": time.time(), "items": checked})
        merged = []
        for item in local:
            entry = dict(item)
            info = remote_map.get(item["name"]) or {}
            entry["remoteSha"] = info.get("remoteSha")
            entry["remoteRef"] = info.get("remoteRef")
            entry["remoteError"] = info.get("remoteError")
            entry["updateAvailable"] = None
            if entry.get("installed") and entry.get("headFull") and entry.get("remoteSha"):
                entry["updateAvailable"] = entry["headFull"] != entry["remoteSha"]
            merged.append(entry)
        local = merged
    installed = sum(1 for x in local if x.get("installed"))
    outdated = None
    if remote:
        outdated = sum(1 for x in local if x.get("updateAvailable") is True)
    errors = sum(1 for x in local if x.get("error") or x.get("remoteError"))
    return {
        "ok": True, "manifest": True, "git": bool(git), "checked": bool(remote),
        "items": local,
        "summary": {"total": len(local), "installed": installed,
                    "outdated": outdated, "errors": errors},
        "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S") if remote else None,
    }


def _detect_is_running():
    with _DETECT_LOCK:
        return any(st.get("status") == "running" for st in _DETECTS.values())


def _upstream_changed_files(git, target, before, after):
    if not before or not after or before == after:
        return []
    try:
        code, text = _run_capture([git, "diff", "--name-only", before, after],
                                  cwd=target, timeout=15, env_extra=_GIT_ENV)
        if code == 0:
            return [line.strip() for line in text.splitlines() if line.strip()]
    except Exception:
        pass
    return []


def _upstream_update_one(item):
    git = shutil.which("git")
    target = _upstream_dir(item["dir"])
    result = {
        "name": item["name"], "dir": item["dir"], "status": "failed",
        "before": None, "beforeShort": None, "after": None, "afterShort": None,
        "afterDate": None, "afterSubject": None, "error": None,
        "needsRebuild": False, "buildReason": None, "buildCommand": None,
        "needsSetup": False, "setupFiles": [], "changedFiles": [],
    }
    if not target or not os.path.isdir(target):
        result["status"] = "missing"
        result["error"] = "目录不存在"
        return result
    if not os.path.isdir(os.path.join(target, ".git")):
        result["error"] = "目录不是 git 克隆"
        return result
    if not git:
        result["error"] = "本机未找到 git"
        return result
    before = _upstream_local(item)
    result["before"] = before.get("headFull")
    result["beforeShort"] = before.get("head")
    if before.get("error"):
        result["error"] = before["error"]
        return result
    # 先把历史中断遗留的锁清掉，否则下面任何一条 git 命令都会在第一步 fatal。
    _clear_stale_locks(target)
    try:
        # 这里刻意不传 --depth 1：每次都把仓库按深度 1 重新截断，等于每轮都重写
        # .git/shallow 边界，一旦中断就留下锁 + 假分叉。浅仓库增量 fetch 本身只
        # 拉旧 tip 之上的新提交，边界保持不变。
        code, text = _run_capture([git, "pull", "--no-rebase", "--ff-only"],
                                  cwd=target, timeout=180, env_extra=_GIT_ENV)
        if code != 0 and _STALE_LOCK_HINT.search(text or ""):
            # 锁在预检之后才冒出来（上一轮进程的句柄刚释放）：清掉再重试一次。
            if _clear_stale_locks(target, ttl=_STALE_LOCK_RETRY_TTL):
                code, text = _run_capture([git, "pull", "--no-rebase", "--ff-only"],
                                          cwd=target, timeout=180, env_extra=_GIT_ENV)
        if code != 0 and _GIT_NET_HINT.search(text or "") and not _SHALLOW_UPDATE_HINT.search(text or ""):
            time.sleep(1.0)
            code, text = _run_capture([git, "pull", "--no-rebase", "--ff-only"],
                                      cwd=target, timeout=180, env_extra=_GIT_ENV)
        if code != 0 and _SHALLOW_UPDATE_HINT.search(text or "") \
                and not _STALE_LOCK_HINT.search(text or ""):
            # 先补深 100 个提交；历史缺口更大时再解除 shallow，之后用普通
            # `git pull --ff-only` 重试，仍然只快进、不产生合并提交。
            code_s, out_s = _run_capture([git, "rev-parse", "--is-shallow-repository"],
                                         cwd=target, timeout=8, env_extra=_GIT_ENV)
            shallow = (out_s.strip().lower() == "true") if code_s == 0 else True
            retry = False
            if shallow:
                sub_code, sub_out = _run_capture([git, "fetch", "--deepen=100", "origin"],
                                                 cwd=target, timeout=240, env_extra=_GIT_ENV)
                if sub_code == 0:
                    retry = True
                else:
                    text = (text + " | " + sub_out)[-1200:]
            else:
                retry = True
            if retry:
                code, text = _run_capture([git, "pull", "--no-rebase", "--ff-only"],
                                          cwd=target, timeout=180, env_extra=_GIT_ENV)
            if code != 0 and shallow and _SHALLOW_UPDATE_HINT.search(text or "") \
                    and not _STALE_LOCK_HINT.search(text or ""):
                sub_code, sub_out = _run_capture([git, "fetch", "--unshallow", "origin"],
                                                 cwd=target, timeout=300, env_extra=_GIT_ENV)
                if sub_code == 0:
                    code, text = _run_capture([git, "pull", "--no-rebase", "--ff-only"],
                                              cwd=target, timeout=180, env_extra=_GIT_ENV)
                else:
                    text = (text + " | " + sub_out)[-1200:]
    except subprocess.TimeoutExpired:
        result["status"] = "timeout"
        result["error"] = "更新超时（拉取时间过长）"
        return result
    except Exception as exc:
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
        return result
    after = _upstream_local(item)
    result["after"] = after.get("headFull")
    result["afterShort"] = after.get("head")
    result["afterDate"] = after.get("date")
    result["afterSubject"] = after.get("subject")
    if code != 0:
        if re.search(r"would be overwritten|local changes|uncommitted changes|"
                     r"unstaged changes|please commit your changes|please stash|"
                     r"本地修改|会被合并覆盖|未提交", text or "", re.I):
            # 本地有未提交改动（常见于 npm install 改了 package-lock.json）：
            # git 会安全地拒绝快进，这里归为「跳过」，不当作网络/工具故障。
            result["status"] = "skipped"
            result["error"] = "本地有改动，已跳过自动拉取；解决后可在「上游」里手动更新"
        else:
            result["error"] = _tail(text, 320) or "git pull 失败"
        return result
    if result["before"] and result["after"] and result["before"] != result["after"]:
        result["status"] = "updated"
    else:
        result["status"] = "latest"
    result["needsRebuild"] = bool(after.get("needsRebuild"))
    result["buildReason"] = after.get("buildReason")
    result["buildCommand"] = item.get("build") or None
    if result["status"] == "updated":
        changed = _upstream_changed_files(git, target, result["before"], result["after"])
        if changed:
            result["changedFiles"] = changed[:12]
            setup_files = [p for p in changed if _SETUP_FILE_HINT.search(p)]
            if setup_files:
                result["needsSetup"] = True
                result["setupFiles"] = setup_files[:8]
    return result


def update_upstreams(payload=None):
    """对已安装的上游项目做只快进拉取；检测运行期间拒绝，避免改到正在执行的代码。"""
    git = shutil.which("git")
    if not git:
        return {"ok": False, "error": "本机未找到 git，请先安装 Git"}
    items = _manifest_items()
    if items is None:
        return {"ok": False, "error": "未找到 upstreams.json 或清单为空"}
    body = payload if isinstance(payload, dict) else {}
    names = body.get("names")
    selected = items
    if isinstance(names, list) and names:
        wanted = {str(x) for x in names}
        selected = [x for x in items if x["name"] in wanted]
    if not selected:
        return {"ok": False, "error": "没有匹配的上游项目"}
    with _UPD_START_LOCK:
        if _detect_is_running():
            return {"ok": False, "error": "有检测任务正在运行，结束后再更新上游"}
        if not _UPSTREAMS_UPDATING.acquire(blocking=False):
            return {"ok": False, "error": "已有上游更新任务在进行，请稍候"}
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(_upstream_update_one, selected))
    finally:
        _UPSTREAMS_UPDATING.release()
    with _UPSTREAMS_LOCK:
        _UPSTREAMS_LOCAL_CACHE.update({"at": 0.0, "items": None})
        _UPSTREAMS_REMOTE_CACHE.update({"at": 0.0, "items": None})
    summary = {
        "total": len(results),
        "updated": sum(1 for x in results if x.get("status") == "updated"),
        "latest": sum(1 for x in results if x.get("status") == "latest"),
        "skipped": sum(1 for x in results if x.get("status") == "skipped"),
        "rebuild": sum(1 for x in results if x.get("needsRebuild") or x.get("needsSetup")),
        "failed": sum(1 for x in results
                      if x.get("status") not in ("updated", "latest", "skipped")),
    }
    for res in results:
        if res.get("status") == "updated":
            print("[upstreams] 已更新 %s: %s -> %s" % (
                res.get("name"), res.get("beforeShort"), res.get("afterShort")))
            if res.get("needsRebuild"):
                print("[upstreams] 需重新构建 %s: %s" % (
                    res.get("name"), res.get("buildCommand") or ""))
            if res.get("needsSetup"):
                print("[upstreams] 依赖清单有变 %s: %s" % (
                    res.get("name"), ", ".join(res.get("setupFiles") or [])))
        elif res.get("status") == "skipped":
            print("[upstreams] 已跳过 %s（本地有改动）" % res.get("name"))
        elif res.get("status") != "latest":
            print("[upstreams] 更新失败 %s: %s" % (res.get("name"), res.get("error")))
    return {"ok": True, "items": results, "summary": summary,
            "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S")}


class Handler(BaseHTTPRequestHandler):
    server_version = "StationReports/1.0"

    def _security_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)

    def _json(self, payload, code=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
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
        self._security_headers()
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

    def _token_required(self, path):
        """非回环部署时，危险端点必须带令牌；配了令牌则所有 /api 都要带。"""
        if not path.startswith("/api/"):
            return False
        if AUTH_TOKEN:
            return True
        return (not LOOPBACK_ONLY) and path in TOKEN_GUARDED_PATHS

    def _token_ok(self, parsed):
        if not self._token_required(parsed.path):
            return True
        supplied = (self.headers.get("X-Report-Token")
                    or (parse_qs(parsed.query).get("token") or [""])[0])
        return bool(AUTH_TOKEN) and hmac.compare_digest(str(supplied), AUTH_TOKEN)

    def _reject_unauthorized(self, parsed):
        if self._token_ok(parsed):
            return False
        if AUTH_TOKEN:
            msg = "缺少或错误的访问令牌（X-Report-Token）"
        else:
            msg = "非本机部署：该接口需要先设置 REPORT_CENTER_TOKEN 才能调用"
        self._json({"ok": False, "error": msg}, 403)
        return True

    def do_GET(self):
        if self._reject_foreign():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        if self._reject_unauthorized(parsed):
            return
        if path in ("/", "/index.html"):
            index = resource_file("index.html")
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
            return self._json({"ok": True, "port": PORT, "root": STATION_ROOT,
                               "loopbackOnly": LOOPBACK_ONLY,
                               "tokenRequired": bool(AUTH_TOKEN),
                               "cache": cache_stats()})
        if path == "/api/detect/projects":
            return self._json({"ok": True, "projects": [
                {"id": p["id"], "group": p["group"], "cost": p["cost"], "about": p["about"]}
                for p in DETECT_PROJECTS
            ]})
        if path == "/api/detect/support":
            model = (parse_qs(parsed.query).get("model") or [""])[0]
            return self._json({"ok": True, **model_support(model)})
        if path == "/api/detect/status":
            sid = (parse_qs(parsed.query).get("id") or [""])[0]
            return self._json({"ok": True, "state": detect_snapshot(sid or None),
                               "sessions": detect_sessions()})
        if path == "/api/profiles":
            try:
                return self._json({"ok": True, "profiles": list_profiles()})
            except Exception as exc:
                return self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)
        if path == "/api/upstreams":
            qs = parse_qs(parsed.query)
            remote = (qs.get("remote") or ["0"])[0] == "1"
            force = (qs.get("force") or ["0"])[0] == "1"
            try:
                return self._json(upstreams_status(remote=remote, force=force))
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
        if self._reject_unauthorized(parsed):
            return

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

        if path == "/api/translate":
            body = self._read_body()
            try:
                return self._json(translate_report(
                    body.get("text"), body.get("baseUrl"),
                    body.get("apiKey"), body.get("model"),
                    body.get("engine") or "google"))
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

        if path == "/api/upstreams/update":
            try:
                return self._json(update_upstreams(self._read_body()))
            except Exception as exc:
                return self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)

        if path == "/api/open-url":
            body = self._read_body()
            target = str(body.get("url") or "").strip()
            if len(target) > 2048 or not re.match(r"^https?://[^\s\x00-\x1f]+$", target, re.I):
                return self._json({"ok": False, "error": "链接格式不支持"}, 400)
            try:
                webbrowser.open(target)
                return self._json({"ok": True})
            except Exception as exc:
                return self._json({"ok": False, "error": str(exc)}, 500)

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
                # 参数化调用：路径不再经 cmd 解析，文件名里就算有怪字符也不会变形
                subprocess.run(["explorer", "/select," + os.path.normpath(full)],
                               check=False, timeout=10)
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
    if not LOOPBACK_ONLY:
        if AUTH_TOKEN:
            print("非本机监听 %s：/api 需带访问令牌（X-Report-Token 或 ?token=）" % HOST)
        else:
            print("!" * 66)
            print("[警告] 正在监听 %s（非回环地址），但没有设置 REPORT_CENTER_TOKEN。" % HOST)
            print("       发起检测 / 更新上游 / 删除报告 / 拉模型列表 这些接口已拒绝外部调用；")
            print("       只读接口仍然开放。要完整放开，请设置 REPORT_CENTER_TOKEN 后重启。")
            print("!" * 66)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
