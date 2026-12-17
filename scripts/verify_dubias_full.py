# -*- coding: utf-8 -*-
"""重跑 dubias，用满 3 个样本，验证公共库能否给出可信归因。

背景：报告中心 _build_dubias 写死 --count 1 --repeat 1，导致每轮只有 1/3
有效样本，工具明示 "Confidence requires three valid samples"，只能给
partial ranking。这里临时用 count=3 直接跑，不动报告中心源码。

用法：python scripts/verify_dubias_full.py [profile]
"""
import base64
import json
import os
import subprocess
import sys

sys.path.insert(0, r"D:\检测站\scripts")
from run_model_fp import STATION, dpapi_decrypt, load_profile  # noqa: E402

CLI = os.path.join(STATION, "01-fingerprint", "dubias", "cli")
# 必须用 .exe：Python 的 shutil.which('bun') 在 Windows 上解析到 .CMD，
# subprocess 不带 shell=True 时执行 .CMD 会抛 WinError 2。
BUN = os.path.join(STATION, "_tools", "bun", "bun.exe")


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "api.a6api.vip"
    prof = load_profile(name)
    key = dpapi_decrypt(base64.b64decode(prof["key"])).decode("utf-8")
    out = os.path.join(STATION, "data", "fp", "dubias-full.json")

    argv = [
        BUN, "fpd.ts", "detect",
        "--baseurl", prof["baseUrl"],
        "--apikey", key,
        "--model", prof["model"],
        "--api", "chatcompletion",
        "--count", "3",
        "--parallel", "3",
        "--repeat", "1",
        "--json", "--output", out,
    ]
    print("[cmd]", " ".join(a if a != key else "<redacted>" for a in argv))
    r = subprocess.run(argv, cwd=CLI, text=True, encoding="utf-8",
                       errors="replace", capture_output=True, timeout=900)
    print("[exit]", r.returncode)
    if r.returncode:
        print("--- stdout tail ---")
        print(r.stdout[-2000:])
        print("--- stderr tail ---")
        print(r.stderr[-2000:])
        return r.returncode

    d = json.load(open(out, encoding="utf-8"))
    print("[request]", json.dumps(d.get("request"), ensure_ascii=False)[:400])
    print("[rounds] requested=%s completed=%s scored=%s" % (
        d.get("requested_rounds"), d.get("completed_rounds"), d.get("scored_rounds")))
    an = d.get("analysis") or {}
    print("[analysis keys]", list(an.keys())[:20])
    print("[decision]", json.dumps({k: an.get(k) for k in
          ("decision", "prediction", "prediction_name", "confidence", "probability", "method")},
          ensure_ascii=False))
    bank = d.get("bank") or {}
    print("[bank]", json.dumps({k: bank.get(k) for k in
          ("built_at", "reference_sha256")}, ensure_ascii=False))
    top = an.get("ranking") or an.get("rankings") or an.get("matches") or []
    if isinstance(top, list):
        print("[top 5]")
        for row in top[:5]:
            print("  ", json.dumps(row, ensure_ascii=False)[:260])
    return 0


if __name__ == "__main__":
    sys.exit(main())
