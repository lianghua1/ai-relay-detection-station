# -*- coding: utf-8 -*-
"""真实账单对账：发一个极短请求，比对「报的 token」与「实际扣费」。

判定逻辑：
  隐含单价 = 扣费差额 / 报的 prompt_tokens
  若隐含单价与 chat 模型公开单价同量级 -> 虚增的 token 真的被计费
  若 扣费差额 / 真实 token 才等于公开单价 -> 虚增只是显示，未计费
"""
import base64
import json
import sys
import time
import urllib.request

sys.path.insert(0, r"D:\检测站\scripts")
from run_model_fp import dpapi_decrypt, load_profile  # noqa: E402


def api(url, key, payload=None, timeout=60):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def used(key, base):
    b = api(base + "/user/balance", key)
    return float(b.get("total_used") or 0.0), b


def main():
    prof = load_profile("api.a6api.vip")
    key = dpapi_decrypt(base64.b64decode(prof["key"])).decode("utf-8")
    base = prof["baseUrl"].rstrip("/")
    model = prof["model"]

    t0, before = used(key, base)
    print("[t0] total_used = %.6f  balance = %.6f" % (t0, float(before.get("balance") or 0)))

    # 极短请求：真实 prompt 约 5 token
    resp = api(base + "/chat/completions", key, {
        "model": model,
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 1,
    })
    u = resp.get("usage") or {}
    print("[请求] prompt_tokens=%s completion_tokens=%s total_tokens=%s"
          % (u.get("prompt_tokens"), u.get("completion_tokens"), u.get("total_tokens")))
    print("[响应] finish_reason=%s content=%r"
          % ((resp.get("choices") or [{}])[0].get("finish_reason"),
             ((resp.get("choices") or [{}])[0].get("message") or {}).get("content")))

    # 账单有延迟，轮询等它落账
    t1 = t0
    for i in range(10):
        time.sleep(3)
        t1, after = used(key, base)
        if round(t1 - t0, 6) > 0:
            print("[到账] 第 %d 次轮询出现差额" % (i + 1))
            break

    delta = round(t1 - t0, 6)
    print("[t1] total_used = %.6f   delta = %.6f USD" % (t1, delta))

    p = int(u.get("prompt_tokens") or 0)
    c = int(u.get("completion_tokens") or 0)
    real_p = 5
    if delta > 0 and p:
        print("\n[判定]")
        print("  报的 prompt_tokens      : %d" % p)
        print("  真实 prompt 约          : %d" % real_p)
        print("  虚增                    : %d  (x%.0f)" % (p - real_p, p / max(real_p, 1)))
        print("  实际扣费                : $%.6f" % delta)
        print("  按【报的 token】折单价  : $%.4f / 1M" % (delta / p * 1e6))
        print("  按【真实 token】折单价  : $%.4f / 1M" % (delta / real_p * 1e6))
    else:
        print("\n[判定] 账单差额 <= 0，可能未落账或该请求未计费（balance 精度 %.6f）"
              % float(after.get("balance") or 0))
        json.dump({"t0": t0, "t1": t1, "before": before, "after": after,
                   "usage": u}, open(r"D:\检测站\data\fp\recon.json", "w",
                                     encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
