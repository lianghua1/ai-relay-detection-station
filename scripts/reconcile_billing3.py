# -*- coding: utf-8 -*-
"""账单对账 v3（放大版）：用 N 次短请求把费用差额抬到账单精度之上。

判定：
  N=40，短请求真实约 5 token、上报 3463 token
  若按【虚增】计费 @$2/M : 40 x 3463 x 2e-6 = $0.277
  若按【真实】计费 @$2/M : 40 x 5    x 2e-6 = $0.0004
  两者相差约 700 倍，远超 1e-6 的账单精度 -> 可决断
"""
import base64
import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, r"D:\检测站\scripts")
from run_model_fp import dpapi_decrypt, load_profile  # noqa: E402

N = 40
WORKERS = 4


def api(url, key, payload=None, timeout=90):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def used(key, base):
    return float(api(base + "/user/balance", key).get("total_used") or 0.0)


def fire(i, key, base, model):
    try:
        resp = api(base + "/chat/completions", key, {
            "model": model,
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 1,
        })
        u = resp.get("usage") or {}
        return {"ok": True, "p": int(u.get("prompt_tokens") or 0),
                "c": int(u.get("completion_tokens") or 0)}
    except Exception as e:
        return {"ok": False, "err": "%s: %s" % (type(e).__name__, str(e)[:120])}


def main():
    prof = load_profile("api.a6api.vip")
    key = dpapi_decrypt(base64.b64decode(prof["key"])).decode("utf-8")
    base = prof["baseUrl"].rstrip("/")
    model = prof["model"]

    t0 = used(key, base)
    print("[t0] total_used = %.6f" % t0)
    print("[请求] 发 %d 次，并发 %d" % (N, WORKERS))

    started = time.time()
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        results = list(ex.map(lambda i: fire(i, key, base, model), range(N)))
    print("[耗时] %.1fs" % (time.time() - started))

    ok = [r for r in results if r["ok"]]
    bad = [r for r in results if not r["ok"]]
    sum_p = sum(r["p"] for r in ok)
    sum_c = sum(r["c"] for r in ok)
    print("[成功] %d/%d  上报 prompt 合计=%d  completion 合计=%d"
          % (len(ok), N, sum_p, sum_c))
    if bad:
        print("[失败] %d 个，示例: %s" % (len(bad), bad[0].get("err")))
    if ok:
        print("[报告] 平均每次 prompt_tokens = %.1f（真实约 5）" % (sum_p / len(ok)))

    # 等账单落账
    t1 = t0
    for i in range(15):
        time.sleep(4)
        t1 = used(key, base)
        if round(t1 - t0, 6) > 0:
            print("[到账] 第 %d 次轮询出现差额（等 %.0fs）" % (i + 1, (i + 1) * 4))
            break
    delta = round(t1 - t0, 6)
    print("[t1] total_used = %.6f   delta = $%.6f" % (t1, delta))

    real_p = 5 * len(ok)
    print("\n[判定]")
    print("  上报 token 合计 : %d" % sum_p)
    print("  真实 token 合计 : ~%d" % real_p)
    if sum_p:
        print("  按上报折算单价 : $%.4f / 1M" % (delta / sum_p * 1e6))
    if real_p:
        print("  按真实折算单价 : $%.4f / 1M" % (delta / real_p * 1e6))
    print("  预期：按虚增计费约 $0.28，按真实计费约 $0.0004")
    # 判据：真实 chat 单价必然落在 $0.2~$30 / 1M 这个区间。
    # 哪个口径折算出的单价落在这个区间，就是它实际采用的计费口径。
    p_reported = delta / sum_p * 1e6 if sum_p else 0
    p_real = delta / real_p * 1e6 if real_p else 0
    if 0.2 <= p_real <= 30 and p_reported < 0.2:
        verdict = "按真实 token 计费 —— 虚增未计入扣费"
    elif 0.2 <= p_reported <= 30 and p_real > 30:
        verdict = "按上报 token 计费 —— 虚增已计入扣费"
    else:
        verdict = "无法判定（两种折算单价都不在 $0.2~$30/1M 区间）"
    print("  结论：%s" % verdict)

    json.dump({"n": N, "ok": len(ok), "sum_p": sum_p, "sum_c": sum_c,
               "t0": t0, "t1": t1, "delta": delta, "verdict": verdict,
               "bad": bad[:3]},
              open(r"D:\检测站\data\fp\recon3.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
