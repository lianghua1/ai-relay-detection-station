# -*- coding: utf-8 -*-
"""账单对账 v2：用一个已知长度的长 prompt，区分两种计费口径。

  A 口径（虚增未计费）：扣费 ~= 真实长度 × 单价
  B 口径（虚增计费）  ：扣费 ~= (真实长度 + 3463) × 单价

两次请求做斜率法：短请求 + 长请求，用费用差 ÷ token 差消掉未知单价。
"""
import base64
import json
import sys
import time
import urllib.request

sys.path.insert(0, r"D:\检测站\scripts")
from run_model_fp import dpapi_decrypt, load_profile  # noqa: E402

FILLER = ("The quick brown fox jumps over the lazy dog while the engineer reviews "
          "protocol semantics and billing behaviour of the relay endpoint. ") * 30


def api(url, key, payload=None, timeout=120):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def used(key, base):
    return float(api(base + "/user/balance", key).get("total_used") or 0.0)


def settle(key, base, t0, tries=12):
    t = t0
    for _ in range(tries):
        time.sleep(3)
        t = used(key, base)
        if round(t - t0, 6) > 0:
            break
    return t


def one(label, content, key, base, model, max_tokens=1):
    t0 = used(key, base)
    resp = api(base + "/chat/completions", key, {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": max_tokens,
    })
    u = resp.get("usage") or {}
    t1 = settle(key, base, t0)
    d = round(t1 - t0, 6)
    print("[%s] 字符=%-5d 报 prompt=%-6s 报 completion=%-3s 扣费=$%.6f"
          % (label, len(content), u.get("prompt_tokens"), u.get("completion_tokens"), d))
    return {"label": label, "chars": len(content),
            "reported_prompt": u.get("prompt_tokens"), "delta": d}


def main():
    prof = load_profile("api.a6api.vip")
    key = dpapi_decrypt(base64.b64decode(prof["key"])).decode("utf-8")
    base = prof["baseUrl"].rstrip("/")
    model = prof["model"]

    a = one("短", "hi", key, base, model)
    b = one("长", FILLER, key, base, model)

    print("\n[分析]")
    da, db = a["delta"], b["delta"]
    pa, pb = a["reported_prompt"], b["reported_prompt"]
    if da and db and pb and pa:
        cost_per_tok_reported = (db - da) / (pb - pa)
        print("  报的 token 差      : %d" % (pb - pa))
        print("  费用差             : $%.6f" % (db - da))
        print("  按【报的 token 差】折单价 : $%.4f / 1M" % (cost_per_tok_reported * 1e6))
        base_tok = 3463
        real_a, real_b = 5, len(FILLER) // 4  # 英文约 4 字符/token
        print("  真实 token 差(估)  : %d" % (real_b - real_a))
        print("  按【真实 token 差】折单价 : $%.4f / 1M"
              % ((db - da) / max(real_b - real_a, 1) * 1e6))
        print("\n  说明：只有『报的差』与『真实差』接近时，斜率才对不上。")
        print("        若两行单价都落在 $1~$4/1M 区间，说明虚增的 %d token 未计费。" % base_tok)
    json.dump([a, b], open(r"D:\检测站\data\fp\recon2.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
