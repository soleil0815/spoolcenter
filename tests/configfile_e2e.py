"""Spool Center set up only from a configuration file (never against a real server).

    configfile_e2e.py prepare DIR PORT    writes the file and its secrets (some readable by root only)
    configfile_e2e.py run DIR PORT        checks a server started with it on https://127.0.0.1:8631
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import subprocess
import sys
import time
import tomllib

DIR, PORT = sys.argv[2], int(sys.argv[3])
FILE = os.path.join(DIR, "spoolcenter.toml")
TOKEN, READ = "a" * 40, "r" * 40
TESTWORD = "configfile-test-1234"   # of a throwaway container
TOML = """
version = 1
remove_unlisted_printers = true

[settings]
public_host = "druck.firma.local"
encrypted_only = %(only)s
auto_backup = true

[admin]
username = "chef"
password_file = "%(dir)s/admin"

[tls]
cert_file = "%(dir)s/tls.crt"
key_file = "%(dir)s/tls.key"

[[tokens]]
name = "e2e"
scope = "admin"
token_file = "%(dir)s/token"

[[tokens]]
name = "monitor"
scope = "read"
token_file = "%(dir)s/read"
"""
PRINTER = """
[[printers]]
name = "%s"
display = "%s"
uri = "socket://192.0.2.50:9100"
driver = "postscript"
location = "EG"
groups = ["GG-Druck"]
defaults = { sides = "two-sided-long-edge" }
"""


def write(printers, only=False, extra=""):
    inside = os.environ.get("CONFIG_DIR_INSIDE", "/config")
    with open(FILE + ".new", "w", encoding="utf-8") as f:
        f.write(TOML % {"dir": inside, "only": "true" if only else "false"} + extra + "".join(PRINTER % p for p in printers))
    os.replace(FILE + ".new", FILE)


def secret(name, text, mode=0o600):
    path = os.path.join(DIR, name)
    with open(path, "w") as f:
        f.write(text + "\n")
    os.chmod(path, mode)


if sys.argv[1] == "prepare":
    secret("admin", TESTWORD)
    secret("token", TOKEN)
    secret("read", READ)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", os.path.join(DIR, "tls.key"),
                    "-out", os.path.join(DIR, "tls.crt"), "-days", "2", "-subj", "/CN=druck.firma.local",
                    "-addext", "subjectAltName=DNS:druck.firma.local"], check=True, capture_output=True)
    write([("buero", "Büro"), ("lager", "Lager")])
    sys.exit(0)

CTX = ssl.create_default_context(cafile=os.path.join(DIR, "tls.crt"))   # the certificate of the file, nothing else


class Local(http.client.HTTPSConnection):
    def connect(self):
        self.sock = self._context.wrap_socket(socket.create_connection(("127.0.0.1", 8631), 30),
                                              server_hostname="druck.firma.local")


def call(method, path, body=None, token=TOKEN, headers=None):
    c = Local("druck.firma.local", 8631, context=CTX, timeout=60)
    h = {"Authorization": f"Bearer {token}"} if token else {}
    c.request(method, path, json.dumps(body) if body is not None else None,
              {**h, "Content-Type": "application/json", **(headers or {})})
    r = c.getresponse()
    raw = r.read()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw.decode("utf-8", "replace")


def wait(what, fn, seconds=90):
    last = None
    for _ in range(seconds):
        try:
            last = fn()
            if last:
                return last
        except OSError as exc:
            last = exc
        time.sleep(1)
    sys.exit(f"FAIL: {what}: {last!r}")


def fail(cond, text):
    if cond:
        sys.exit(f"FAIL: {text}")


def printers():
    status, data = call("GET", "/api/printers")
    return {p["name"]: p for p in data["printers"]} if status == 200 else {}


def file_state():
    return call("GET", "/api/settings")[1]["file"]


def print_status():
    """What the printing port answers to an unencrypted request from the network (not from localhost)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("192.0.2.1", 9))
    own = s.getsockname()[0]
    s.close()
    c = http.client.HTTPConnection(own, PORT, timeout=20)
    c.request("GET", "/printers/buero.ppd")
    return c.getresponse().status


print("--> set up completely from the file, nobody clicked")
got = wait("printers of the file", lambda: len(printers()) == 2 and printers())
p = got["buero"]
fail(p["display"] != "Büro" or p["groups"] != ["GG-Druck"] or not p["managed"] or not p["shared"], p)
fail(p["defaults"].get("sides") != "two-sided-long-edge", p["defaults"])
fail(file_state()["errors"], file_state())
state = call("GET", "/api/state", token=None)[1]
fail(state["setup_required"], state)
status, data = call("POST", "/api/login", {"username": "chef", "password": TESTWORD}, token=None)
fail(status != 200, f"admin of the file: {status} {data}")

print("--> what comes from the file is locked, a read token only reads")
for method, path, body in (("DELETE", "/api/printers/buero", None), ("POST", "/api/printers/buero/shared", {"shared": False}),
                           ("DELETE", "/api/tls", None),
                           ("PUT", "/api/settings", {"public_host": "x", "hide_job_names": True})):
    status, data = call(method, path, body)
    fail(status != 409, f"{method} {path}: {status} {data}")
fail(call("GET", "/api/printers", token=READ)[0] != 200, "read token cannot read")
fail(call("POST", "/api/printers/buero/action", {"action": "pause"}, token=READ)[0] != 403, "read token can change")
fail(call("GET", "/api/tokens")[0] != 403, "a token sees the tokens")
fail(call("GET", "/api/printers", token="x" * 40)[0] != 401, "unknown token accepted")
fail(call("GET", "/api/printers", token=None)[0] != 401, "no sign-in needed")
fail(call("POST", "/api/printers/buero/action", {"action": "pause"})[0] != 200, "pause")

print("--> only encrypted: the printing port refuses plain connections, and back")
fail(print_status() != 200, "plain printing refused by default")
write([("buero", "Büro"), ("lager", "Lager")], only=True)
wait("426 on the printing port", lambda: print_status() == 426)
p = printers()["buero"]
fail(not p["client_url"].startswith("https://druck.firma.local:"), p["client_url"])
fail(p["state"] != "stopped", "applying the file resumed a printer somebody paused")
c = ssl.create_default_context()
c.minimum_version = ssl.TLSVersion.TLSv1_2
c.check_hostname, c.verify_mode = False, ssl.CERT_NONE
with c.wrap_socket(socket.create_connection(("127.0.0.1", PORT), 20)) as s:
    s.sendall(b"GET /printers/buero.ppd HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
    fail(b" 200 " not in s.recv(100), "encrypted request refused")
script = call("POST", "/api/script", {"title": "x", "printers": ["buero"]})[1]["machine"]
fail("https://druck.firma.local" not in script, "script without https")
write([("buero", "Büro"), ("lager", "Lager")])
wait("plain printing again", lambda: print_status() == 200)

print("--> a mistake changes nothing and is shown")
write([("buero", "Neu")], extra="\ntypo = 1\n")
wait("error shown", lambda: any("typo" in e for e in file_state()["errors"]))
fail(printers()["buero"]["display"] != "Büro" or len(printers()) != 2, "a wrong file was used")

print("--> changed, removed and unlisted printers, a rotated token")
secret("token", "b" * 40)
write([("buero", "Neu")])
TOKEN = "b" * 40
call.__defaults__ = (None, TOKEN, None)
got = wait("new state", lambda: call("GET", "/api/printers")[0] == 200 and list(printers()) == ["buero"] and printers())
fail(got["buero"]["display"] != "Neu" or file_state()["errors"], got)
fail(call("GET", "/api/printers", token="a" * 40)[0] != 401, "the old token still works")

print("--> only an address: driver found, the same printer again is not asked, an unknown one is reported")
sims = [subprocess.Popen([sys.executable, "scripts/ipp_sim.py", "127.0.0.1", str(8711 + i), "Lexmark MB2236adw", "Flur", "50", without])
        for i, without in enumerate(("", "application/pdf", "media-supported,media-default"))]
try:
    for sim in range(3):
        wait("simulator", lambda: socket.create_connection(("127.0.0.1", 8711 + sim), 1).close() or True)
    auto = "".join(f'\n[[printers]]\nname = "auto{i}"\naddress = "127.0.0.1:{8711 + i}"\n' for i in range(3))
    off = '\n[[printers]]\nname = "aus"\naddress = "127.0.0.1:8719"\n'
    write([("buero", "Neu")], extra=auto + off)
    got = wait("printers by address", lambda: len(printers()) == 4 and printers())
    opts = {n: call("GET", f"/api/printers/{n}/options")[1] for n in ("auto0", "auto1", "auto2")}
    fail(opts["auto0"]["driver"] != "everywhere", opts["auto0"])
    for n in ("auto1", "auto2"):
        # PWG raster only (auto1): whether that is enough for "everywhere" depends on the version of CUPS
        fail(not (n == "auto1" and opts[n]["driver"] == "everywhere") and (opts[n]["driver"] != "model" or not opts[n]["ppd"].startswith("driverless:ipp://127.0.0.1:")), (n, opts[n]["driver"], opts[n]["ppd"]))
    fail(got["auto1"]["model"] != "Lexmark MB2236adw" or got["auto1"]["location"] != "Flur", got["auto1"])
    wait("printer that is off reported", lambda: any('"aus"' in e for e in file_state()["errors"]))
finally:
    for sim in sims:
        sim.terminate()
write([("buero", "Neu")], extra=auto)                 # the printers are off now, but set up already
wait("no errors", lambda: not file_state()["errors"])
fail(len(printers()) != 4, printers().keys())

print("--> saved by itself, and the saved file describes the same printers")
saved = wait("automatic backup", lambda: (lambda b: b["enabled"] and b["saved"] and not b["error"] and b)(
    call("GET", "/api/settings")[1]["auto_backup"]))
status, text = call("GET", "/api/backup/config-file")
fail(status != 200 or TESTWORD in text or TOKEN in text or "PRIVATE KEY" in text, "secret in the file, or none")
fail({p["name"] for p in tomllib.loads(text)["printers"]} != set(printers()), text)
print("OK – configuration file")
