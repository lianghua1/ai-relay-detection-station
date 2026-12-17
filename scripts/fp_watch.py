# -*- coding: utf-8 -*-
"""model-fp 基线漂移监控。

  python scripts/fp_watch.py init  [profile]   采一份基线存入 data/fp/baselines/
  python scripts/fp_watch.py check [profile]   现场采指纹并与基线比对，漂移则退出码 1

接 cron 只需调 check。基线文件按 <profile>-<时间戳>.json 命名，重复 init 保历史，
基线指针放在 baselines/<profile>.latest 里。

init 必须跑 model-fp 的全部指纹组：verify 子命令内部固定用 probes.GROUP_ORDER
现场重采，没有 --groups 参数。若 init 只采部分组，compare 会把缺的组标成
"数据缺失"并降权，相似度看起来仍然高但 confidence 被无谓拉低，报告不可比。
"""
import base64
import json
import os
import subprocess
import sys

sys.path.insert(0, r"D:\检测站\scripts")
from run_model_fp import PY, STATION, dpapi_decrypt, load_profile  # noqa: E402

FP_DIR = os.path.join(STATION, "01-fingerprint", "model-fp")
SCRIPTS = os.path.join(FP_DIR, "scripts", "model_fp.py")
BASE_DIR = os.path.join(STATION, "data", "fp", "baselines")
# 与 verify 内部用的 probes.GROUP_ORDER 保持一致，别在 init 时偷跑部分组。
GROUPS = None  # None = model-fp 默认的全部组
DEFAULT_THRESHOLD = 0.85


def _run(argv, timeout=900):
    r = subprocess.run(argv, cwd=FP_DIR, text=True, encoding="utf-8",
                       errors="replace", capture_output=True, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _key(prof):
    if prof.get("enc") == "dpapi":
        return dpapi_decrypt(base64.b64decode(prof["key"])).decode("utf-8")
    return base64.b64decode(prof["key"]).decode("utf-8")


def _targets(prof):
    os.makedirs(BASE_DIR, exist_ok=True)
    return (os.path.join(BASE_DIR, "%s.json" % prof["name"]),
            os.path.join(BASE_DIR, "%s.latest" % prof["name"]))


def cmd_init(prof):
    _, latest = _targets(prof)
    stamp = __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M%S")
    out = os.path.join(BASE_DIR, "%s-%s.json" % (prof["name"], stamp))
    cmd = [PY, SCRIPTS, "probe", "--base-url", prof["baseUrl"], "--model", prof["model"],
           "--api-key", _key(prof), "--label", "relay"]
    if GROUPS:
        cmd += ["--groups", GROUPS]
    cmd += ["--out", out]
    code, txt = _run(cmd)
    if code != 0 or not os.path.exists(out):
        print("[失败] 基线未生成:\n%s" % txt[-1500:])
        return 1
    with open(latest, "w", encoding="utf-8") as f:
        f.write(out)
    print("[基线] %s" % out)
    print(txt[-800:])
    return 0


def cmd_check(prof):
    _, latest = _targets(prof)
    if not os.path.exists(latest):
        print("[错误] 还没有基线，先跑: python scripts/fp_watch.py init %s" % prof["name"])
        return 2
    baseline = open(latest, encoding="utf-8").read().strip()
    if not os.path.exists(baseline):
        print("[错误] 基线文件丢失: %s" % baseline)
        return 2

    code, txt = _run([PY, SCRIPTS, "verify", "--base-url", prof["baseUrl"],
                      "--model", prof["model"], "--api-key", _key(prof),
                      "--baseline", baseline, "--threshold", str(DEFAULT_THRESHOLD)])
    print(txt[-2500:])
    print("\n[基线] %s" % os.path.basename(baseline))
    if code == 0:
        print("[结论] 与基线一致，未发现漂移")
    elif code == 1:
        print("[结论] 漂移告警：相似度低于 %.2f 或关键指纹变化" % DEFAULT_THRESHOLD)
    else:
        print("[结论] 检测本身出错（退出码 %d），不代表漂移" % code)
    return code


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    action = args[0] if args else "check"
    name = args[1] if len(args) > 1 else "api.a6api.vip"
    prof = load_profile(name)
    if action == "init":
        return cmd_init(prof)
    if action == "check":
        return cmd_check(prof)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
