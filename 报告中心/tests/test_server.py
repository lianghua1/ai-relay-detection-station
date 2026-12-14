"""报告中心冒烟测试（只用标准库，不联网）。

跑法：
    python -m unittest discover -s tests -v
    python tests\\test_server.py

测试全部在临时目录里造数据，不碰 D:\\检测站 下的真实报告。
"""

import base64
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CENTER = os.path.dirname(HERE)
sys.path.insert(0, CENTER)

# 必须在 import server 之前定好：模块级常量会读这些环境变量。
_TMP = tempfile.mkdtemp(prefix="report-center-test-")
STATION = os.path.join(_TMP, "检测站")
LIBRARY = os.path.join(STATION, "报告库")
os.makedirs(os.path.join(LIBRARY, "02-hybrid", "demo"), exist_ok=True)
os.environ["REPORT_CENTER_STATION_ROOT"] = STATION
os.environ["REPORT_CENTER_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ.pop("REPORT_CENTER_TOKEN", None)
os.environ.pop("REPORT_CENTER_ALLOWED_HOSTS", None)
os.environ.pop("REPORT_CENTER_HOST", None)

import server  # noqa: E402  (必须先设环境变量)


DEMO_JSON = {
    "baseUrl": "https://api.example.com/v1",
    "model": "demo-model",
    "verdict": "存疑 / questionable",
    "score": 61.5,
    "totalInputTokens": 1000,
    "totalOutputTokens": 20,
}


def _write(rel, text):
    full = os.path.join(STATION, rel.replace("/", os.sep))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as handle:
        handle.write(text)
    return full


def setUpModule():
    _write("报告库/02-hybrid/demo/demo-report.json",
           json.dumps(DEMO_JSON, ensure_ascii=False, indent=2))
    _write("报告库/02-hybrid/demo/demo-report.md",
           "# 检测报告\n\n**鉴定结论**：一致\n**可信度评分**：88\n\n正文。\n")
    _write("报告库/02-hybrid/demo/broken.json", "{ 这不是合法 JSON ")


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


class TestIdAndPathSafety(unittest.TestCase):
    def test_roundtrip(self):
        rel = "报告库/02-hybrid/demo/demo-report.json"
        self.assertEqual(server.decode_id(server.encode_id(rel)), rel)

    def test_rejects_traversal_absolute_and_bad_ext(self):
        for bad in ("../etc/passwd.json", "a/../../b.json", "C:/x/y.json",
                    "/abs/y.json", "", "report.exe"):
            self.assertIsNone(server.decode_id(server.encode_id(bad)), bad)

    def test_resolve_within_root(self):
        rel = "报告库/02-hybrid/demo/demo-report.json"
        self.assertTrue(server.resolve_within_root(rel))
        self.assertIsNone(server.resolve_within_root("../outside.json"))

    def test_detail_route_rejects_garbage_id(self):
        self.assertIsNone(server.read_detail("@@@"))
        self.assertIsNone(server.read_detail(
            base64.urlsafe_b64encode(b"..\\..\\win.ini.json").decode().rstrip("=")))


class TestVerdictNormalization(unittest.TestCase):
    def test_mapping(self):
        cases = {
            None: "unknown", "": "unknown", "unknown": "unknown",
            "HIGH": "bad", "untrusted": "bad", "inconsistent": "bad", "D": "bad",
            "pass": "pass", "genuine": "pass", "A": "pass", "no drift": "pass",
            "一致": "pass", "可信 / trustworthy": "pass",
            "存疑 / questionable": "warn", "uncertain": "warn", "C": "warn",
            "通过": "pass", "正常": "pass", "合格": "pass", "低风险": "pass",
            "部分一致": "warn", "中风险": "warn",
            "高风险": "bad", "失败": "bad", "异常": "bad", "不合格": "bad",
        }
        for raw, want in cases.items():
            self.assertEqual(server.normalize_verdict(raw), want, raw)

    def test_不一致不算一致(self):
        self.assertEqual(server.normalize_verdict("不一致"), "bad")

    def test_negation_and_label_are_not_bad(self):
        cases = {
            "未发现伪造": "pass", "无伪造": "pass", "no mismatch": "pass",
            "not fake": "pass", "防伪造能力": "unknown", "伪造检测": "unknown",
        }
        for raw, want in cases.items():
            self.assertEqual(server.normalize_verdict(raw), want, raw)

    def test_conflicting_clauses_take_worst(self):
        self.assertEqual(server.normalize_verdict("未发现伪造，但存在漂移"), "bad")
        self.assertEqual(server.normalize_verdict("not fake but inconsistent"), "bad")
        self.assertEqual(server.normalize_verdict("疑似伪造"), "warn")
        self.assertEqual(server.normalize_verdict("无法确认是否伪造"), "warn")


class TestParseReport(unittest.TestCase):
    def test_json_report(self):
        rel = "报告库/02-hybrid/demo/demo-report.json"
        with open(os.path.join(STATION, rel.replace("/", os.sep)), encoding="utf-8") as f:
            item = server.parse_report(rel, f.read())
        self.assertEqual(item["project"], "demo")
        self.assertEqual(item["category"], "02-hybrid")
        self.assertEqual(item["model"], "demo-model")
        self.assertEqual(item["score"], 61.5)
        self.assertEqual(item["verdict"], "warn")
        self.assertEqual(item["verdictRaw"], "存疑 / questionable")
        self.assertIn("assessment", item)

    def test_broken_json_does_not_raise(self):
        rel = "报告库/02-hybrid/demo/broken.json"
        with open(os.path.join(STATION, rel.replace("/", os.sep)), encoding="utf-8") as f:
            item = server.parse_report(rel, f.read())
        self.assertTrue(item["id"])
        self.assertEqual(item["verdict"], "unknown")

    def test_markdown_report(self):
        rel = "报告库/02-hybrid/demo/demo-report.md"
        with open(os.path.join(STATION, rel.replace("/", os.sep)), encoding="utf-8") as f:
            item = server.parse_report(rel, f.read())
        self.assertEqual(item["format"], "md")
        self.assertEqual(item["score"], 88)


class TestPayloadCache(unittest.TestCase):
    def setUp(self):
        # 别的用例（HTTP 里请求 /api/reports）会先把缓存焐热，这里清干净再测
        server._PARSE_CACHE.clear()
        server._CACHE.update({"at": 0.0, "payload": None})

    def test_parse_cache_reused_on_force(self):
        calls = []
        origin = server.parse_report

        def counting(rel, raw):
            calls.append(rel)
            return origin(rel, raw)

        server.parse_report = counting
        try:
            server.build_payload(force=True)
            first = len(calls)
            server.build_payload(force=True)
            second = len(calls)
        finally:
            server.parse_report = origin
        self.assertGreater(first, 0)
        self.assertEqual(first, second, "二次 force 不应重新解析未变动的报告")

    def test_payload_shape(self):
        payload = server.build_payload(force=True)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["stats"]["total"], len(payload["reports"]))
        self.assertIn("scored", payload["stats"])
        for item in payload["reports"]:
            self.assertIn(item["verdict"], ("pass", "warn", "bad", "unknown"))

    def test_verdict_stats_exclude_unknown(self):
        payload = server.build_payload(force=True)
        reports = payload["reports"]
        judged = sum(1 for r in reports if r["verdict"] in ("pass", "warn", "bad"))
        unknown = sum(1 for r in reports if r["verdict"] == "unknown")
        stats = payload["stats"]
        self.assertEqual(stats["verdicts"], judged)
        self.assertEqual(stats["verdictUnknown"], unknown)
        self.assertEqual(stats["verdicts"] + stats["verdictUnknown"], stats["total"])
        self.assertEqual(sum(stats["verdictBreakdown"].values()), stats["total"])


class TestTokenGuardPaths(unittest.TestCase):
    def test_dangerous_paths_need_token_off_loopback(self):
        old_token, old_loopback = server.AUTH_TOKEN, server.LOOPBACK_ONLY
        server.AUTH_TOKEN = ""
        server.LOOPBACK_ONLY = False
        try:
            for path in sorted(server.TOKEN_GUARDED_PATHS):
                self.assertTrue(server.Handler._token_required(object(), path), path)
            self.assertFalse(server.Handler._token_required(object(), "/api/reports"))
            server.AUTH_TOKEN = "s3cret"
            self.assertTrue(server.Handler._token_required(object(), "/api/reports"),
                            "配了令牌后所有 /api 都应要求令牌")
        finally:
            server.AUTH_TOKEN, server.LOOPBACK_ONLY = old_token, old_loopback


class TestModelSupport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _write("01-fingerprint/dubias/data/unified_bank.json",
               json.dumps({"models": [{"id": "gpt-6.3-astra", "family": "gpt"}]}))
        _write("01-fingerprint/ModelTrace/static/data/unified_bank.json",
               json.dumps({"models": [{"id": "claude-4.5", "family": "claude"}]}))
        _write("01-fingerprint/meow/benchmarks/index.json",
               json.dumps({"packages": [{"name": "gpt-bench", "mode": "gpt"}]}))
        _write("02-hybrid/ccfingerprint/src/dataset.json",
               json.dumps({"identities": [{"pattern": "gpt-6", "label": "GPT-6"}]}))
        server._SUPPORT_JSON_CACHE.clear()

    def test_levels_and_defaults(self):
        data = server.model_support("openai/gpt-6.3-astra:free")
        by_id = {p["id"]: p for p in data["projects"]}
        self.assertEqual(data["normalized"], "gpt-6.3-astra")
        self.assertEqual(by_id["dubias"]["level"], "exact")
        self.assertTrue(by_id["dubias"]["default"])
        self.assertEqual(by_id["meow"]["level"], "family")
        self.assertFalse(by_id["meow"]["default"])
        self.assertEqual(by_id["ccfingerprint"]["level"], "family")
        self.assertEqual(by_id["ModelTrace"]["level"], "none")
        self.assertEqual(by_id["LLMprobe-engine"]["level"], "generic")
        self.assertTrue(by_id["LLMprobe-engine"]["default"])

    def test_empty_model_keeps_only_generic(self):
        data = server.model_support("")
        by_id = {p["id"]: p for p in data["projects"]}
        self.assertEqual(by_id["dubias"]["level"], "none")
        self.assertFalse(by_id["dubias"]["default"])
        self.assertTrue(by_id["LLMprobe-engine"]["default"])


class TestDeleteGoesToTrash(unittest.TestCase):
    def test_delete_moves_file_instead_of_erasing(self):
        rel = "报告库/02-hybrid/demo/to-delete.json"
        full = _write(rel, json.dumps({"verdict": "pass"}, ensure_ascii=False))
        report_id = server.encode_id(rel)
        res = server.delete_report(report_id)
        self.assertTrue(res["ok"], res)
        self.assertFalse(os.path.exists(full), "原文件应已移走")
        staged = []
        for root, _dirs, names in os.walk(server.TRASH_DIR):
            staged.extend(os.path.join(root, n) for n in names)
        self.assertTrue(any(name.endswith("to-delete.json") for name in staged),
                        "回收目录里应该能找到该文件")
        self.assertEqual(res["trash"], "报告库/.trash")

    def test_refuses_outside_library(self):
        rel = "02-hybrid/demo/not-in-library.json"
        _write(rel, "{}")
        res = server.delete_report(server.encode_id(rel))
        self.assertFalse(res["ok"])
        self.assertIn("报告库", res["error"])


class TestHttpLayer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _get(self, path, headers=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path))
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def test_health_ok_and_csp_present(self):
        code, headers, body = self._get("/api/health")
        self.assertEqual(code, 200)
        self.assertIn("Content-Security-Policy", headers)
        payload = json.loads(body.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertIn("cache", payload)

    def test_foreign_host_rejected(self):
        code, _headers, _body = self._get("/api/health", {"Host": "evil.example.com"})
        self.assertEqual(code, 403)

    def test_unknown_route_404(self):
        code, _headers, _body = self._get("/api/nope")
        self.assertEqual(code, 404)

    def test_token_guard(self):
        origin = server.AUTH_TOKEN
        server.AUTH_TOKEN = "s3cret"
        try:
            code, _headers, _body = self._get("/api/reports")
            self.assertEqual(code, 403, "配了令牌后无令牌应被拒")
            code, _headers, _body = self._get("/api/reports", {"X-Report-Token": "s3cret"})
            self.assertEqual(code, 200)
            code, _headers, _body = self._get("/api/reports?token=s3cret")
            self.assertEqual(code, 200)
        finally:
            server.AUTH_TOKEN = origin


if __name__ == "__main__":
    unittest.main(verbosity=2)
