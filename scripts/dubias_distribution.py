"""连续跑 N 次 dubias，统计预测分布，判断端点是否稳定路由到同一模型。

同一端点、同一参数、同一参考库。如果多次预测摇摆到不同型号，
说明后端行为不稳定（动态路由或随机换模）。
"""
import base64
import json
import os
import subprocess
import sys

sys.path.insert(0, r"D:\检测站\scripts")
from run_model_fp import STATION, dpapi_decrypt, load_profile  # noqa: E402

CLI = os.path.join(STATION, "01-fingerprint", "dubias", "cli")
BUN = os.path.join(STATION, "_tools", "bun", "bun.exe")


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    p = load_profile("api.a6api.vip")
    key = dpapi_decrypt(base64.b64decode(p["key"])).decode("utf-8")

    for i in range(1, n + 1):
        out = os.path.join(STATION, "data", "fp", "dubias_dist_%d.json" % i)
        argv = [
            BUN, "fpd.ts", "detect",
            "--baseurl", p["baseUrl"], "--apikey", key, "--model", p["model"],
            "--api", "chatcompletion", "--count", "3", "--parallel", "3", "--repeat", "1",
            "--json", "--output", out,
        ]
        r = subprocess.run(argv, cwd=CLI, text=True, encoding="utf-8",
                           errors="replace", capture_output=True, timeout=900)
        if r.returncode:
            print("[%d] FAIL exit=%d %s" % (i, r.returncode, (r.stderr or "")[-300:]), flush=True)
            continue
        d = json.load(open(out, encoding="utf-8"))
        a = d.get("analysis") or {}
        seq = a.get("sequence") or {}
        top = (a.get("results") or [])[:3]
        print("[%d] pred=%-18s prob=%-9s used=%s  autocorr=%-9s small_step=%-8s top=%s" % (
            i, a.get("prediction_name"),
            ("%.4f" % a["probability"]) if isinstance(a.get("probability"), (int, float)) else "?",
            a.get("used_outputs"),
            ("%.4f" % seq["autocorrelation"]) if isinstance(seq.get("autocorrelation"), (int, float)) else "?",
            ("%.4f" % seq["small_step_share"]) if isinstance(seq.get("small_step_share"), (int, float)) else "?",
            ",".join("%s:%.3f" % (x.get("model"), x.get("probability") or 0) for x in top),
        ), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
