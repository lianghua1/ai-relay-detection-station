"""走报告中心正式接口重跑 dubias，验证 --count 3 写回后每轮出正式置信度。

与 verify_dubias_full.py 的区别：那个直接调 CLI，这个是走 HTTP /api/detect/start，
用的是服务实际加载的 _build_dubias 参数。
"""
import base64
import json
import sys
import time
import urllib.request

sys.path.insert(0, r"D:\检测站\scripts")
from run_model_fp import dpapi_decrypt, load_profile  # noqa: E402

API = "http://127.0.0.1:8790"


def post(path, payload):
    req = urllib.request.Request(
        API + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def get(path):
    with urllib.request.urlopen(API + path, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    p = load_profile("api.a6api.vip")
    key = dpapi_decrypt(base64.b64decode(p["key"])).decode("utf-8")

    started = post("/api/detect/start", {
        "baseUrl": p["baseUrl"],
        "apiKey": key,
        "model": p["model"],
        "protocol": "openai",
        "mode": "standard",
        "claimedModel": p["model"],
        "projects": ["dubias"],
    })
    if not started.get("ok"):
        print("[启动失败]", started)
        return 1

    sessions = started.get("sessions") or []
    sid = sessions[0]["id"] if sessions else started.get("id")
    print("[已启动] sid =", sid)

    deadline = time.time() + 600
    last = ""
    while time.time() < deadline:
        st = get("/api/detect/status")
        cur = None
        for s in st.get("sessions") or []:
            if s.get("id") == sid:
                cur = s
                break
        if cur is None:
            print("[警告] 会话消失")
            return 2
        line = "%s | %s" % (cur.get("status"), cur.get("progress"))
        if line != last:
            print("  ", line)
            last = line
        if cur.get("status") in ("done", "cancelled", "error"):
            print("[结束]", cur.get("status"))
            break
        time.sleep(5)
    else:
        print("[超时]")
        return 3

    stamp = "%s-%s" % (sid[:8], sid[8:]) if len(sid) >= 14 else sid
    reps = get("/api/reports?force=1")
    batch = [r for r in reps.get("reports", [])
             if sid in r.get("file", "") or stamp in r.get("file", "")]
    print("[本批报告]", len(batch))
    for r in batch:
        a = r.get("assessment") or {}
        print("  level =", a.get("level"), "| headline =", a.get("headline"))
        print("  probability =", json.dumps(a.get("probability"), ensure_ascii=False))
        print("  notes =", json.dumps(a.get("notes"), ensure_ascii=False))
        print("  basis =", a.get("basis"))
    return 0 if batch else 4


if __name__ == "__main__":
    sys.exit(main())
