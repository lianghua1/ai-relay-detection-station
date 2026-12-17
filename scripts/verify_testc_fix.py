"""重跑 api-relay-audit，验证 Test C 误报修复在真实链路上生效。

只跑单一项目，避免整轮 10 项的长耗时。通过 HTTP 走报告中心正式链路
（而不是直接调函数），确保用的是服务实际加载的代码。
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
        "projects": ["api-relay-audit"],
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

    # 取该会话产出的报告。
    # 注意：sid 是 YYYYMMDDHHMMSS，报告文件名用 YYYYMMDD-HHMMSS，格式不同，
    # 直接 `sid in file` 永远匹配不到（复核时踩过这个坑）。
    stamp = "%s-%s" % (sid[:8], sid[8:]) if len(sid) >= 14 else sid
    reps = get("/api/reports?force=1")
    batch = [r for r in reps.get("reports", [])
             if sid in r.get("file", "") or stamp in r.get("file", "")]
    print("[本批报告]", len(batch))
    for r in batch:
        a = r.get("assessment") or {}
        print("  项目=", r.get("project") or r.get("file", "").split("/")[-1])
        print("  level=", a.get("level"), "| verdict=", r.get("verdict"), "| score=", r.get("score"))
        for f in a.get("findings") or []:
            print("    FIND", f.get("severity"), "|", str(f.get("title"))[:70],
                  "|", str(f.get("detail"))[:110])
    return 0


if __name__ == "__main__":
    sys.exit(main())
