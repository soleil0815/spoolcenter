"""Smoke test against a running container (used in CI, standard library only).

    python3 tests/smoke.py http://127.0.0.1:8631 ./data
"""

import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/")
DATA = sys.argv[2]
jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
csrf = ""


def call(method, path, body=None, expect=200):
    headers = {"X-Lang": "en"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if csrf:
        headers["X-CSRF-Token"] = csrf
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with opener.open(req, timeout=120) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    if status != expect:
        sys.exit(f"FAIL {method} {path}: HTTP {status} {raw[:300]!r}")
    return json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode()


def step(text):
    print(f"--> {text}", flush=True)


step("waiting for the web interface")
for _ in range(60):
    try:
        if call("GET", "/healthz") == "ok":
            break
    except Exception:
        pass
    time.sleep(2)
else:
    sys.exit("FAIL: /healthz never became ok")

step("first-time setup with the setup code")
code_file = os.path.join(DATA, "app", "setup-code.txt")
for _ in range(15):
    if os.path.exists(code_file):
        break
    time.sleep(1)
code = open(code_file).read().strip()
call("POST", "/api/setup", {"code": "WRONG", "username": "admin", "password": "x" * 12}, expect=400)
res = call("POST", "/api/setup", {"code": code, "username": "admin", "password": "smoke-test-password"})
csrf = res["csrf"]

step("HP drivers are installed (hpcups)")
drivers = call("GET", "/api/drivers?q=laserjet%201320")["drivers"]
if not any("hpcups" in d["name"] for d in drivers):
    sys.exit(f"FAIL: no hpcups driver found: {drivers[:3]}")

step("create queues with PostScript, model driver and raw")
base = {"location": "CI", "host": "127.0.0.1", "kind": "socket", "port": 9100, "path": "", "tls": False,
        "shared": True, "defaults": {}}
call("POST", "/api/printers", {**base, "name": "ci-ps", "display": "CI PostScript", "driver": "postscript"})
call("POST", "/api/printers", {**base, "name": "ci-hp", "display": "CI HP", "driver": "model", "ppd": drivers[0]["ppd"]})
call("POST", "/api/printers", {**base, "name": "ci-raw", "display": "CI raw", "driver": "raw", "shared": False})
names = sorted(p["name"] for p in call("GET", "/api/printers")["printers"])
if names != ["ci-hp", "ci-ps", "ci-raw"]:
    sys.exit(f"FAIL: unexpected queues {names}")

step("defaults, driver change, sharing, pause/resume")
opts = call("GET", "/api/printers/ci-hp/options")
if opts["defaults"].get("media") != "iso_a4_210x297mm":
    sys.exit(f"FAIL: A4 not applied: {opts['defaults']}")
call("PUT", "/api/printers/ci-ps", {"display": "CI PS", "location": "", "shared": False,
                                     "defaults": {"sides": "one-sided"}, "driver": "model", "ppd": drivers[0]["ppd"]})
call("POST", "/api/printers/ci-ps/shared", {"shared": True})
call("POST", "/api/printers/ci-ps/action", {"action": "pause"})
call("POST", "/api/printers/ci-ps/action", {"action": "resume"})

step("test page creates a job")
job = call("POST", "/api/printers/ci-raw/action", {"action": "test"})["job"]
if not job.startswith("ci-raw-"):
    sys.exit(f"FAIL: no job id: {job!r}")

step("script, backup, delete, restore")
script = call("POST", "/api/script", {"title": "CI", "printers": ["ci-hp"], "default": "ci-hp"})
if "AddByAdaptivePort" not in script["machine"] or "Invoke-CimMethod -MethodName SetDefaultPrinter" not in script["user"]:
    sys.exit("FAIL: script incomplete")
backup = call("GET", "/api/backup")
call("DELETE", "/api/printers/ci-hp")
report = call("POST", "/api/restore", backup)["report"]
if not any(r["name"] == "ci-hp" and r["ok"] for r in report):
    sys.exit(f"FAIL: restore: {report}")

print("OK – smoke test passed")
