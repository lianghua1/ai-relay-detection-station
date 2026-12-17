# -*- coding: utf-8 -*-
"""按报告中心的 profile 跑 model-fp probe，key 只在内存里传递，不落盘、不打印。

用法:
    python run_model_fp.py <profile-id|名> [--out 路径]
"""
import base64
import ctypes
import json
import os
import subprocess
import sys
from ctypes import wintypes

STATION = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MCP_DIR = os.path.join(STATION, "报告中心")
FP_DIR = os.path.join(STATION, "01-fingerprint", "model-fp")
PY = os.path.join(STATION, "_env", "Scripts", "python.exe")


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _blob_in(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), buf


def dpapi_decrypt(data):
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    blob_p = ctypes.POINTER(_BLOB)
    fn = crypt32.CryptUnprotectData
    fn.argtypes = [blob_p, ctypes.POINTER(wintypes.LPWSTR), blob_p,
                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, blob_p]
    fn.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    src, keep = _blob_in(data)
    out = _BLOB()
    ok = fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out))
    del keep
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def load_profile(want):
    path = os.path.join(MCP_DIR, "profiles.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    for p in data.get("profiles", []):
        if want in (p.get("id"), p.get("name")):
            return p
    raise SystemExit("找不到 profile: %s（可选: %s）" % (
        want, ", ".join(p.get("name", "?") for p in data.get("profiles", []))))


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    prof = load_profile(sys.argv[1])
    key = dpapi_decrypt(base64.b64decode(prof["key"])).decode("utf-8") \
        if prof.get("enc") == "dpapi" else base64.b64decode(prof["key"]).decode("utf-8")

    out = os.path.join(STATION, "data", "fp", "relay-%s.json" % prof.get("model", "model"))
    for i, a in enumerate(sys.argv):
        if a == "--out" and i + 1 < len(sys.argv):
            out = sys.argv[i + 1]
    os.makedirs(os.path.dirname(out), exist_ok=True)

    cmd = [PY, os.path.join(FP_DIR, "scripts", "model_fp.py"), "probe",
           "--base-url", prof["baseUrl"], "--model", prof["model"],
           "--api-key", key, "--label", "relay", "--out", out]
    r = subprocess.run(cmd, cwd=FP_DIR, text=True, encoding="utf-8",
                       errors="replace", capture_output=True)
    sys.stdout.write(r.stdout or "")
    if r.stderr:
        sys.stderr.write(r.stderr)
    print("[exit] %d  [fingerprint] %s" % (r.returncode, out))


if __name__ == "__main__":
    main()
