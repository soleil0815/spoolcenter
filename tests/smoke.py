"""Smoke test against a running container (used in CI, standard library only).

    python3 tests/smoke.py https://127.0.0.1:8631 ./data
"""

import http.cookiejar
import json
import os
import socket
import ssl
import subprocess
import tempfile
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/")
DATA = sys.argv[2]
jar = http.cookiejar.CookieJar()
# the container's certificate is self-signed (a throwaway test container)
TEST_TLS = ssl._create_unverified_context()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar),
                                      urllib.request.HTTPSHandler(context=TEST_TLS))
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

step("generic PostScript queue reports manufacturer and model (Windows needs them)")
with open(os.path.join(DATA, "cups", "ppd", "ci-ps.ppd"), encoding="latin-1") as f:
    ids = [ln.strip() for ln in f if ln.startswith("*1284DeviceID")]
if ids != ['*1284DeviceID: "MFG:Generic;MDL:PostScript Printer;CMD:PS;"']:
    sys.exit(f"FAIL: device ID not completed: {ids}")

step("\"driverless possible\" is true: what the query says is what CUPS does")
for i, (without, expected) in enumerate((("", True), ("media-supported,media-default", False),
                                         ("application/pdf", None),      # PWG raster only: depends on the CUPS version
                                         ("application/pdf,pwg-raster-document-type-supported", None))):
    port, name = 8701 + i, f"ci-ipp{i}"
    sim = subprocess.Popen([sys.executable, "scripts/ipp_sim.py", "127.0.0.1", str(port), f"Test {i}", "CI", "50", without])
    try:
        for _ in range(20):
            time.sleep(0.5)
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                break
            except OSError:
                pass
        info = call("POST", "/api/probe", {"host": f"127.0.0.1:{port}"})
        if expected is not None and info["driverless"] is not expected or info["driverless"] is bool(info.get("incomplete")):
            sys.exit(f"FAIL: printer without {without!r}: driverless {info['driverless']}, {info.get('incomplete')}")
        call("POST", "/api/printers", {**base, "kind": "ipp", "port": port, "path": info["path"], "name": name, "shared": False,
                                       "display": name, "driver": "everywhere"}, expect=200 if info["driverless"] else 400)
        print(f"    without {without or 'nothing'}: driverless {info['driverless']}")
        if info["driverless"]:
            call("DELETE", f"/api/printers/{name}")
    finally:
        sim.terminate()

step("defaults, driver change, sharing, pause/resume")
opts = call("GET", "/api/printers/ci-hp/options")
if opts["defaults"].get("media") != "iso_a4_210x297mm":
    sys.exit(f"FAIL: A4 not applied: {opts['defaults']}")
call("PUT", "/api/printers/ci-ps", {"display": "CI PS", "location": "", "shared": False,
                                     "defaults": {"sides": "one-sided"}, "driver": "model", "ppd": drivers[0]["ppd"]})


def shown_model(name):
    return next(p for p in call("GET", "/api/printers")["printers"] if p["name"] == name)["model"]


# without a model from the device it comes from the driver; one entered by hand wins until it is emptied
automatic = shown_model("ci-ps")
if not automatic or "hpcups" in automatic or not drivers[0]["name"].startswith(automatic):
    sys.exit(f"FAIL: model from the driver: {automatic!r}")
edit = {"display": "CI PS", "location": "", "shared": False}
call("PUT", "/api/printers/ci-ps", {**edit, "model": "  Etagen-\nDrucker  7 "})
call("PUT", "/api/printers/ci-ps", edit)
if shown_model("ci-ps") != "Etagen- Drucker 7":
    sys.exit(f"FAIL: model by hand: {shown_model('ci-ps')!r}")
if call("GET", "/api/printers/ci-ps/options")["driver"] != "model":
    sys.exit("FAIL: the driver got lost with the model")
call("PUT", "/api/printers/ci-ps", {**edit, "model": ""})
if shown_model("ci-ps") != automatic:
    sys.exit("FAIL: an empty model is not automatic again")
call("POST", "/api/printers/ci-ps/shared", {"shared": True})
call("POST", "/api/printers/ci-ps/action", {"action": "pause"})
call("POST", "/api/printers/ci-ps/action", {"action": "resume"})

step("test page creates a job that the jobs page shows; raw queues refuse it")
job = call("POST", "/api/printers/ci-ps/action", {"action": "test"})["job"]
if not job.startswith("ci-ps-"):
    sys.exit(f"FAIL: no job id: {job!r}")
active = call("GET", "/api/jobs?which=active")["jobs"]
if not any(f"{j['printer']}-{j['id']}" == job for j in active):
    sys.exit(f"FAIL: test page {job} not on the jobs page: {active!r}")
call("POST", "/api/printers/ci-raw/action", {"action": "test"}, expect=400)   # would print as garbage

step("script, backup, delete, restore")
script = call("POST", "/api/script", {"title": "CI", "printers": ["ci-hp"], "default": "ci-hp"})
found = call("GET", "/api/search")
if found["running"] or found["found"]:
    sys.exit(f"FAIL: search before anybody started one: {found}")
call("POST", "/api/search", {"networks": "8.8.8.0/24"}, expect=400)
call("POST", "/api/search", {"networks": "192.0.2.1-3"})
for _ in range(30):
    found = call("GET", "/api/search")
    if not found["running"]:
        break
    time.sleep(1)
if found["running"] or found["done"] != 3 or found["found"]:
    sys.exit(f"FAIL: search: {found}")

if "AddByAdaptivePort" not in script["machine"] or "Invoke-CimMethod -MethodName SetDefaultPrinter" not in script["user"]:
    sys.exit("FAIL: script incomplete")
mac = call("POST", "/api/macscript", {"title": "CI", "printers": ["ci-hp"], "default": "ci-hp"})["script"]
if ("lpadmin -p" not in mac or "'SpoolCenter-ci-hp'" not in mac or "/printers/ci-hp'" not in mac
        or subprocess.run(["sh", "-n"], input=mac, text=True).returncode):
    sys.exit("FAIL: Mac script")
secure = call("POST", "/api/script", {"title": "CI", "printers": ["ci-hp"], "tls": True})
if "https://" not in secure["machine"] or "https://" in script["machine"]:
    sys.exit("FAIL: Windows script with/without IPPS")
access = call("PUT", "/api/snmp", {"communities": ["public", "other"], "users": [
    {"user": "ci", "auth": "sha256", "auth_password": "secret-ci-1", "priv": "aes", "priv_password": "secret-ci-2"}]})
assert "secret-ci" not in json.dumps(access) and access["users"][0]["priv_password_set"]
call("PUT", "/api/mail", {"host": "127.0.0.1", "port": 9, "security": "none", "sender": "a@example.com", "recipients": ["b@example.com"]})
call("POST", "/api/mail/test", expect=400)       # nothing listens there
sheet = call("GET", "/api/privacy")
assert "30" in next(f["auto"] for f in sheet["fields"] if f["key"] == "retention") and not sheet["updated"]
sheet = call("PUT", "/api/privacy", {"values": {"controller": "Example Ltd"}, "seen": {f["key"]: f["digest"] for f in sheet["fields"]}})
assert sheet["updated"] and not any(f["changed"] for f in sheet["fields"])
backup = call("GET", "/api/backup")
assert backup["privacy"]["values"] == {"controller": "Example Ltd"}
call("DELETE", "/api/printers/ci-hp")
report = call("POST", "/api/restore", backup)["report"]
if not any(r["name"] == "ci-hp" and r["ok"] for r in report):
    sys.exit(f"FAIL: restore: {report}")

step("HTTPS: http:// redirects, cookie only over HTTPS")
host = BASE.split("://", 1)[1]
raw = __import__("http.client", fromlist=["x"]).HTTPConnection(*host.split(":"), timeout=10)
raw.request("GET", "/settings?tab=1", headers={"Host": host})
r = raw.getresponse()
if r.status != 301 or r.getheader("Location") != f"https://{host}/settings?tab=1":
    sys.exit(f"FAIL: plain HTTP got {r.status} {r.getheader('Location')}")
raw.close()
# health checks of old versions ask http://127.0.0.1:PORT/healthz without TLS: answered, not redirected
raw = __import__("http.client", fromlist=["x"]).HTTPConnection(*host.split(":"), timeout=10)
raw.request("GET", "/healthz")
r = raw.getresponse()
if host.startswith("127.0.0.1:") and (r.status != 200 or r.read() != b"ok"):
    sys.exit(f"FAIL: plain /healthz from this machine got {r.status}")
raw.close()
if not all(c.secure for c in jar):
    sys.exit("FAIL: session cookie without Secure")


def served_cert():
    pem = ssl.get_server_certificate(tuple([host.split(":")[0], int(host.split(":")[1])]))
    out = subprocess.run(["openssl", "x509", "-noout", "-subject"], input=pem.encode(), capture_output=True)
    return out.stdout.decode()


info = call("GET", "/api/tls")
if not info["https"] or info["own"] or not info["self_signed"]:
    sys.exit(f"FAIL: expected a self-signed certificate: {info}")

# the own certificate also serves printing over ipps (the start script copies it for CUPS); CUPS picks
# it up after a restart, which took longer than 15 s once on the arm64 runner
cups_port = int(next(p for p in call("GET", "/api/printers")["printers"] if p["name"] == "ci-hp")["client_url"]
                .split(":")[2].split("/")[0])
first_print_cert = ssl.get_server_certificate((host.split(":")[0], cups_port))

step("HTTPS: own certificate (PEM with encrypted key, PFX, wrong key or password), used at once, back to self-signed")
work = tempfile.mkdtemp(prefix="sc-smoke-tls-")


def ossl(*args, stdin=b""):
    r = subprocess.run(["openssl", *args], cwd=work, input=stdin, capture_output=True)
    if r.returncode:
        sys.exit(f"FAIL openssl {args}: {r.stderr.decode()[:300]}")
    return r.stdout


def b64(name):
    return __import__("base64").b64encode(open(os.path.join(work, name), "rb").read()).decode()


ossl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.crt", "-days", "30",
     "-subj", "/CN=Smoke Test CA")
ossl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "srv.key", "-out", "srv.csr", "-subj", "/CN=druck.firma.local")
open(os.path.join(work, "ext"), "w").write("subjectAltName=DNS:druck.firma.local,IP:192.0.2.10\n")
ossl("x509", "-req", "-in", "srv.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial", "-out", "srv.crt",
     "-days", "30", "-extfile", "ext")
ossl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "other.key", "-out", "other.csr", "-subj", "/CN=x")
open(os.path.join(work, "chain.pem"), "wb").write(open(os.path.join(work, "srv.crt"), "rb").read()
                                                  + open(os.path.join(work, "ca.crt"), "rb").read())
ossl("pkcs12", "-export", "-in", "chain.pem", "-inkey", "srv.key", "-out", "srv.pfx", "-passout", "pass:geheim")
ossl("pkey", "-in", "srv.key", "-aes256", "-out", "srv-enc.key", "-passout", "pass:geheim")
err = call("POST", "/api/tls", {"cert": b64("srv.crt"), "key": b64("other.key")}, expect=400)
if "does not belong" not in str(err):
    sys.exit(f"FAIL: wrong key: {err}")
call("POST", "/api/tls", {"cert": b64("srv.pfx"), "key": "", "password": "falsch"}, expect=400)
call("POST", "/api/tls", {"cert": b64("srv.crt"), "key": b64("srv-enc.key"), "password": "falsch"}, expect=400)
info = call("POST", "/api/tls", {"cert": b64("chain.pem"), "key": b64("srv-enc.key"), "password": "geheim"})
if not info["own"] or "druck.firma.local" not in info["names"] or "192.0.2.10" not in info["names"]:
    sys.exit(f"FAIL: own certificate: {info}")
if "druck.firma.local" not in served_cert():
    sys.exit("FAIL: the new certificate is not used for new connections")
info = call("POST", "/api/tls", {"cert": b64("srv.pfx"), "key": "", "password": "geheim"})
if not info["own"]:
    sys.exit(f"FAIL: PFX: {info}")
def print_cert_has(name, want, wait=45):
    for _ in range(wait * 2):
        try:
            pem = ssl.get_server_certificate((host.split(":")[0], cups_port))
        except OSError:
            pem = ""
        out = subprocess.run(["openssl", "x509", "-noout", "-subject"], input=pem.encode(), capture_output=True)
        if pem and (name in out.stdout.decode()) == want:   # no answer while the files are being replaced
            return True
        time.sleep(0.5)
    return False


if not print_cert_has("druck.firma.local", True):
    sys.exit("FAIL: the own certificate is not used for printing (ipps)")
info = call("DELETE", "/api/tls")
if info["own"] or not info["self_signed"] or "druck.firma.local" in served_cert():
    sys.exit(f"FAIL: back to self-signed: {info}")
if not print_cert_has("druck.firma.local", False):
    sys.exit("FAIL: printing (ipps) still uses the removed own certificate")
for _ in range(60):
    try:
        if ssl.get_server_certificate((host.split(":")[0], cups_port)) == first_print_cert:
            break
    except OSError:
        pass
    time.sleep(0.5)
else:
    sys.exit("FAIL: the self-signed certificate for printing changed – iPhones would ask again")
key_mode = os.stat(os.path.join(DATA, "app", "tls", "server.key")).st_mode & 0o777
if key_mode != 0o600 or [f for f in os.listdir(os.path.join(DATA, "app", "tls")) if f.startswith(".upload")]:
    sys.exit(f"FAIL: key file mode {oct(key_mode)} or leftovers in data/app/tls")

step("diagnostics: findings and an anonymized package")
diag = call("GET", "/api/diagnose")
if not isinstance(diag.get("findings"), list) or diag.get("health") is not True:
    sys.exit(f"FAIL: diagnostics: {diag}")
if "raw_queue" not in {f["code"] for f in diag["findings"]} or not all(f.get("text") for f in diag["findings"]):
    sys.exit(f"FAIL: diagnostics findings: {diag['findings']}")
req = urllib.request.Request(BASE + "/api/diagnose/package", headers={"X-Lang": "de"})
with opener.open(req, timeout=120) as resp:
    package, disposition = resp.read(), resp.headers.get("Content-Disposition", "")
if "spoolcenter-diagnose-" not in disposition:
    sys.exit(f"FAIL: package file name: {disposition!r}")
import io
import zipfile
z = zipfile.ZipFile(io.BytesIO(package))
if sorted(z.namelist()) != ["README.txt", "diagnose.json", "log.txt", "summary.txt"]:
    sys.exit(f"FAIL: package contents: {z.namelist()}")
everything = "\n".join(z.read(n).decode("utf-8") for n in z.namelist())
for secret in (code, "smoke-test-password", "druck.firma.local", "192.0.2.10"):
    if secret in everything:
        sys.exit(f"FAIL: the diagnostic package contains {secret!r}")
report = json.loads(z.read("diagnose.json"))
if not report["health"]["ok"] or report["processes"]["cupsd"] != 1 or report["processes"]["web-interface"] < 1:
    sys.exit(f"FAIL: package health/processes: {report['health']} {report['processes']}")
if "Setup completed" not in z.read("log.txt").decode("utf-8"):
    sys.exit("FAIL: program log missing in the package")

step("Group Policy: printer list for the agent (also over plain HTTP, nothing else), template package")
import http.client
plain = http.client.HTTPConnection(*host.split(":"), timeout=10)
plain.request("GET", "/deploy/printers.json")
r = plain.getresponse()
listed = json.loads(r.read()) if r.status == 200 else {}
if listed.get("format") != "spoolcenter-printers" or not any(p["queue"] == "ci-hp" for p in listed.get("printers", [])):
    sys.exit(f"FAIL: plain printer list: {r.status} {listed}")
plain.request("GET", "/api/state")          # the same plain connection must not reach anything else
r = plain.getresponse()
if r.status != 403:
    sys.exit(f"FAIL: plain /api/state after the printer list: {r.status}")
plain.close()
req = urllib.request.Request(BASE + "/api/gpo/package", headers={"X-Lang": "de"})
with opener.open(req, timeout=60) as resp:
    z = zipfile.ZipFile(io.BytesIO(resp.read()))
if "PolicyDefinitions/SpoolCenter.admx" not in z.namelist() or "LIESMICH.txt" not in z.namelist():
    sys.exit(f"FAIL: Group Policy package: {z.namelist()}")

step("Active Directory: Kerberos tools in the image, settings answer without a domain")
ad = call("GET", "/api/ad")
if not ad["kerberos_tools"] or ad["usable"]:
    sys.exit(f"FAIL: /api/ad: {ad}")
call("GET", "/api/ad/groups?q=x", expect=409)

print("OK – smoke test passed")
