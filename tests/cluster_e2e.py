"""End-to-end test of the redundancy with two running Spool Center servers.

Used by CI (.github/scripts/cluster-test.sh, two containers on a Docker network) – never against real
servers. Checks: pairing in the web interface (master with code, standby joins and takes the master's
configuration; wrong code refused), configuration copied to the standby, standby is read-only, failover
when the active server stops, no taking back of the shared address when it returns, the returned server
takes over the changes made in the meantime, Bonjour only on the active server, a new pairing code
disconnects the standby, and a standby made master takes the shared address.

    python3 tests/cluster_e2e.py --a URL --b URL --vip URL --data-a DIR --data-b DIR \\
        --stop-a "shell command" --start-a "shell command" [--exec-a "docker exec NAME" --exec-b ...]
"""

from __future__ import annotations

import argparse
import base64
import json
import secrets
import shlex
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from urllib.parse import urlsplit

PASSWORD = "cluster-test-password"

# The test servers have self-signed certificates (only ever used against throwaway test containers)
TEST_TLS = ssl._create_unverified_context()


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.csrf = ""
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()),
                                                  urllib.request.HTTPSHandler(context=TEST_TLS))

    def call(self, method: str, path: str, body: object = None, timeout: float = 120) -> tuple[int, object]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("X-Lang", "en")
        if self.csrf:
            req.add_header("X-CSRF-Token", self.csrf)
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, raw

    def setup_or_login(self, data_dir: str) -> None:
        st, state = self.call("GET", "/api/state")
        if st == 200 and state.get("setup_required"):
            with open(f"{data_dir}/app/setup-code.txt", encoding="utf-8") as f:
                code = f.read().strip()
            st, res = self.call("POST", "/api/setup", {"code": code, "username": "admin", "password": PASSWORD})
        else:
            st, res = self.call("POST", "/api/login", {"username": "admin", "password": PASSWORD})
        if st != 200:
            fail(f"{self.base}: sign-in failed: {st} {res}")
        self.csrf = res["csrf"]

    def cluster(self) -> dict:
        st, res = self.call("GET", "/api/cluster", timeout=10)
        if st == 401:
            raise ConnectionError("signed out")
        if st != 200:
            raise ConnectionError(f"{st} {res}")
        return res


def fail(msg: str) -> None:
    print(f"FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def step(msg: str) -> None:
    print(f"--- {msg}", flush=True)


def wait(what: str, check, timeout: float) -> object:
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            result = check()
            if result:
                return result
        except (OSError, ConnectionError, ValueError, KeyError) as exc:
            last = exc
        time.sleep(1)
    fail(f"timed out after {timeout:.0f}s waiting for: {what} (last error: {last})")
    return None


def healthy(base: str) -> bool:
    with urllib.request.urlopen(base.rstrip("/") + "/healthz", timeout=3, context=TEST_TLS) as r:
        return r.status == 200


def printer_names(c: Client) -> set[str]:
    st, res = c.call("GET", "/api/printers")
    if st != 200:
        raise ConnectionError(f"{st} {res}")
    return {p["name"] for p in res["printers"]}


def printer(c: Client, name: str) -> dict | None:
    st, res = c.call("GET", "/api/printers")
    if st != 200:
        raise ConnectionError(f"{st} {res}")
    return next((p for p in res["printers"] if p["name"] == name), None)


def new_printer(name: str, display: str) -> dict:
    return {"name": name, "display": display, "location": "Room 1", "host": "192.0.2.123", "kind": "socket",
            "port": 9100, "path": "", "tls": False, "driver": "raw", "shared": True, "model": "",
            "defaults": {}}


def bonjour_runs(prefix: str) -> bool:
    cmd = shlex.split(prefix) + ["avahi-daemon", "-c"]
    return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode == 0


def check_bonjour(active: str, passive: str) -> None:
    """Only the active server announces the printers."""
    if not active:
        return
    wait("Bonjour on the active server", lambda: bonjour_runs(active), 20)
    wait("Bonjour off on the passive server", lambda: not bonjour_runs(passive), 20)


def foreign_code(vip_cidr: str) -> str:
    raw = json.dumps({"k": secrets.token_hex(32), "v": vip_cidr, "n": "spoolcenter", "r": 7, "p": 8631})
    return "SPC1-" + base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def node_behind(url: str, data_dirs: tuple[str, ...]) -> str:
    """The host name of the server answering at url (signs in with whichever data folder fits)."""
    for d in data_dirs:
        c = Client(url)
        try:
            c.setup_or_login(d)
            return c.cluster()["node"]
        except SystemExit:
            continue
    raise ConnectionError(f"nobody answers at {url}")


def main() -> None:
    ap = argparse.ArgumentParser()
    for opt in ("--a", "--b", "--vip", "--data-a", "--data-b", "--stop-a", "--start-a"):
        ap.add_argument(opt, required=True)
    ap.add_argument("--prefix", type=int, default=24)
    ap.add_argument("--exec-a", default="")
    ap.add_argument("--exec-b", default="")
    ap.add_argument("--interval", type=int, default=5)
    args = ap.parse_args()
    sync = 4 * args.interval + 20
    ip_a = urlsplit(args.a).hostname
    vip_cidr = f"{urlsplit(args.vip).hostname}/{args.prefix}"

    step("both servers answer, redundancy is off")
    for base in (args.a, args.b):
        wait(f"{base} healthy", lambda b=base: healthy(b), 120)
    a, b = Client(args.a), Client(args.b)
    a.setup_or_login(args.data_a)
    b.setup_or_login(args.data_b)
    if a.cluster()["configured"] or b.cluster()["configured"]:
        fail("redundancy is on before it was set up")
    if not a.cluster()["net_admin"]:
        fail("the container has no NET_ADMIN")
    node_a, node_b = a.cluster()["node"], b.cluster()["node"]

    step("A keeps its configuration, B has its own")
    for c, name in ((a, "office"), (b, "only-b")):
        st, res = c.call("POST", "/api/printers", new_printer(name, name.title()))
        if st != 200:
            fail(f"creating {name}: {st} {res}")

    step("A becomes the master: pairing code, A holds the shared address")
    st, res = a.call("POST", "/api/cluster/master", {"vip": vip_cidr, "name": "spoolcenter"})
    if st != 200 or not str(res.get("code", "")).startswith("SPC1-"):
        fail(f"making A the master: {st} {res}")
    code = res["code"]
    wait("A active (waiting for standby)", lambda: a.cluster()["state"] == "active" and a.cluster()["waiting"], 30)
    wait("shared address on A", lambda: node_behind(args.vip, (args.data_a,)) == node_a, 30)

    step("B: wrong code and wrong address are refused")
    st, res = b.call("POST", "/api/cluster/join", {"address": ip_a, "code": foreign_code(vip_cidr)})
    if st != 400 or "does not accept this code" not in str(res):
        fail(f"a foreign code was not refused properly: {st} {res}")
    st, res = b.call("POST", "/api/cluster/join", {"address": urlsplit(args.vip).hostname, "code": code})
    if st != 400:
        fail(f"the shared address was accepted as the master's address: {st} {res}")
    if b.cluster()["configured"]:
        fail("B is configured after refused joins")

    step("B pairs with A and takes A's configuration")
    st, res = b.call("POST", "/api/cluster/join", {"address": ip_a, "code": code})
    if st != 200:
        fail(f"pairing B: {st} {res}")
    wait("A active and paired", lambda: a.cluster()["state"] == "active" and a.cluster()["enabled"], 60)
    wait("B standby", lambda: b.cluster()["state"] == "standby", 60)
    wait("A's printer on B, B's own gone", lambda: printer_names(b) == {"office"}, sync)
    # while pairing, keepalived takes the address over (a few seconds without it); then A holds it
    wait("shared address on A (keepalived)", lambda: node_behind(args.vip, (args.data_a,)) == node_a, 30)
    check_bonjour(args.exec_a, args.exec_b)

    step("change the configuration on A")
    st, res = a.call("POST", "/api/printers/office/action", {"action": "pause"})
    if st != 200:
        fail(f"pausing on A: {st} {res}")
    st, res = a.call("POST", "/api/templates", {"name": "Staff", "printers": ["office"], "default": "office"})
    if st != 200:
        fail(f"template on A: {st} {res}")
    st, res = a.call("PUT", "/api/settings", {"public_host": "", "hide_job_names": False})
    if st != 200:
        fail(f"settings on A: {st} {res}")

    step("B takes over the configuration")
    wait("printer on B", lambda: (printer(b, "office") or {}).get("state") == "stopped", sync)
    p = printer(b, "office")
    if p["display"] != "Office" or p["location"] != "Room 1" or not p["shared"]:
        fail(f"printer on B differs: {p}")
    st, res = b.call("GET", "/api/templates")
    if [t["name"] for t in res["templates"]] != ["Staff"]:
        fail(f"templates on B: {res}")
    st, res = b.call("GET", "/api/settings")
    if res.get("hide_job_names") is not False:
        fail(f"settings on B: {res}")
    info = b.cluster()
    if not info["peer_reachable"] or info["last_error"]:
        fail(f"sync status on B: {info}")

    step("B refuses changes while on standby")
    st, res = b.call("POST", "/api/printers", new_printer("other", "Other"))
    if st != 409:
        fail(f"standby accepted a change: {st} {res}")
    st, res = b.call("PUT", "/api/settings", {"public_host": "", "hide_job_names": True})
    if st != 409:
        fail(f"standby accepted a settings change: {st} {res}")

    step("A stops: B takes over")
    subprocess.run(args.stop_a, shell=True, check=True)
    t0 = time.time()
    wait("B active", lambda: b.cluster()["state"] == "active", 30)
    print(f"    switch after {time.time() - t0:.1f}s", flush=True)
    v = Client(args.vip)

    def vip_on_b() -> bool:
        v.setup_or_login(args.data_b)
        return v.cluster()["node"] == node_b
    wait("floating address on B", vip_on_b, 30)
    check_bonjour(args.exec_b, args.exec_a)

    step("change the configuration on B (now active)")
    st, res = b.call("POST", "/api/printers", new_printer("lab", "Lab"))
    if st != 200:
        fail(f"creating a printer on B: {st} {res}")
    st, res = b.call("POST", "/api/printers/office/action", {"action": "resume"})
    if st != 200:
        fail(f"resuming on B: {st} {res}")

    step("A returns: stays standby, takes B's changes")
    subprocess.run(args.start_a, shell=True, check=True)
    wait("A answers again", lambda: healthy(args.a), 120)
    a = Client(args.a)
    a.setup_or_login(args.data_a)
    wait("A standby", lambda: a.cluster()["state"] == "standby", 60)
    wait("printer 'lab' on A", lambda: "lab" in printer_names(a), sync)
    wait("'office' resumed on A", lambda: (printer(a, "office") or {}).get("state") != "stopped", sync)
    if b.cluster()["state"] != "active":
        fail("B gave the floating address back (it should keep it)")
    v = Client(args.vip)
    v.setup_or_login(args.data_b)
    if v.cluster()["node"] != node_b:
        fail("the floating address moved back to A")
    st, res = a.call("DELETE", "/api/printers/lab")
    if st != 409:
        fail(f"returned standby accepted a change: {st} {res}")

    step("a new pairing code on A disconnects B; A takes the shared address alone")
    st, res = a.call("POST", "/api/cluster/code")
    if st != 200 or not res.get("partner_informed"):
        fail(f"new code on A: {st} {res}")
    code = res["code"]
    wait("B on its own", lambda: not b.cluster()["configured"], 30)
    wait("A active and waiting", lambda: a.cluster()["state"] == "active" and a.cluster()["waiting"], 60)
    wait("shared address on A", lambda: node_behind(args.vip, (args.data_a, args.data_b)) == node_a, 60)

    step("B pairs again, then becomes the master (A is told to end)")
    st, res = b.call("POST", "/api/cluster/join", {"address": ip_a, "code": code})
    if st != 200:
        fail(f"pairing B again: {st} {res}")
    wait("B standby", lambda: b.cluster()["state"] == "standby", 60)
    st, res = b.call("POST", "/api/cluster/promote")
    if st != 200 or not res.get("partner_informed") or not str(res.get("code", "")).startswith("SPC1-"):
        fail(f"making B the master: {st} {res}")
    wait("A on its own", lambda: not a.cluster()["configured"], 30)
    wait("B active and waiting", lambda: b.cluster()["state"] == "active" and b.cluster()["waiting"], 60)
    wait("shared address on B", lambda: node_behind(args.vip, (args.data_b, args.data_a)) == node_b, 60)

    print("OK – redundancy test passed")


if __name__ == "__main__":
    main()
