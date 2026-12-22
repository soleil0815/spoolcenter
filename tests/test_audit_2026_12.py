"""Regression tests for the findings of the code audit 2026-12 (each fails on the state before the fix)."""

import dataclasses
import logging
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
os.environ.setdefault("SPOOLCENTER_DATA", tempfile.mkdtemp(prefix="sc-test-"))

from app import cluster, device, ipp, winscript  # noqa: E402
from app.cups import Cups, CupsError  # noqa: E402
from app.i18n import AppError  # noqa: E402


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


# --- CUPS policy ----------------------------------------------------------------------------------

def test_set_printer_attributes_is_administration_only_from_this_machine():
    # Stock CUPS leaves Set-Printer-Attributes to <Limit All>: anybody allowed to print could change
    # a queue's description and location – and write extra lines into printers.conf with a newline.
    conf = _read("docker/cupsd.conf.in")
    blocks = re.findall(r"<Limit ([^>]*)>(.*?)</Limit>", conf, re.S)
    admin = [body for ops, body in blocks if "Set-Printer-Attributes" in ops.split()]
    assert len(admin) == 1
    assert "Require user @SYSTEM" in admin[0] and "Deny all" in admin[0] and "Allow localhost" in admin[0]


def test_cups_files_conf_has_no_peercred_line():
    # reported: "PeerCred" in cups-files.conf made CUPS 2.4.10 refuse to start
    lines = [ln.strip() for ln in _read("docker/cups-files.conf.in").splitlines()]
    assert not any(ln.startswith("PeerCred") for ln in lines)


# --- creating a queue -----------------------------------------------------------------------------

class _FakeCups(Cups):
    def __init__(self, fail_defaults=False):
        super().__init__("/tmp/none.sock")
        self.queues, self.calls, self.fail_defaults = [], [], fail_defaults

    def printers(self):
        return [{"name": q} for q in self.queues]

    def _model_arg(self, driver, ppd, uri):
        return "drv:///sample.drv/generic.ppd"

    def _complete_device_id_quietly(self, name):
        pass

    def get_ppd(self, name):
        return "*PPD-Adobe: \"4.3\"\n"

    def _run(self, args, timeout=30):
        self.calls.append(list(args))
        if args[:2] == ["lpadmin", "-p"] and "-v" in args:
            self.queues.append(args[2])
        if args[:2] == ["lpadmin", "-x"]:
            self.queues.remove(args[2])
        if self.fail_defaults and args[:2] == ["lpadmin", "-p"] and "-v" not in args:
            raise CupsError("tool_failed", raw="lpadmin: bad option")
        return ""


def test_invalid_default_is_refused_before_a_queue_exists():
    c = _FakeCups()
    with pytest.raises(CupsError) as e:   # was a TypeError (500) after the queue had been created
        c.add("buero", "Büro", "", "socket://192.0.2.10:9100", "postscript", True, {"sides": "one sided"})
    assert e.value.key == "value_invalid" and "sides" in e.value.text("en")
    assert c.calls == [] and c.queues == []


def test_queue_is_removed_when_setting_its_defaults_fails(monkeypatch):
    from app import cups as cups_mod
    monkeypatch.setattr(cups_mod, "ppd_default_args", lambda choices, wanted: (["-o", "Duplex=None"], []))
    c = _FakeCups(fail_defaults=True)
    with pytest.raises(CupsError):
        c.add("buero", "Büro", "", "socket://192.0.2.10:9100", "postscript", True, {"sides": "one-sided"})
    assert c.queues == []   # no half-created queue without its extra data


# --- sign-in and sessions -------------------------------------------------------------------------

def _auth(tmp_path, **cfg_changes):
    from app.auth import Auth
    from app.config import load
    from app.db import Database
    cfg = dataclasses.replace(load(), **cfg_changes)
    return Auth(Database(str(tmp_path / "t.db")), cfg)


def test_sign_in_with_other_case_keeps_the_session(tmp_path):
    auth = _auth(tmp_path)
    auth.complete_setup(auth.ensure_setup_code(), "Admin", "x" * 12)
    source, user = auth.authenticate("ADMIN", "x" * 12)
    assert (source, user) == ("local", "Admin")
    token, _ = auth.create_session(user, source)
    assert auth.get_session(token) is not None   # was signed out at once (name compared exactly)


def test_ad_sessions_end_when_ad_sign_in_is_off(tmp_path):
    auth = _auth(tmp_path)
    assert not auth.cfg.ldap_enabled
    token, _ = auth.create_session("m.muster", "ldap")
    assert auth.get_session(token) is None


def test_password_change_ends_ad_sessions_too(tmp_path):
    auth = _auth(tmp_path, ldap_url="ldaps://dc.firma.local", ldap_base_dn="DC=firma,DC=local",
                 ldap_admin_group="CN=Druck,DC=firma,DC=local", ldap_domain="firma.local")
    assert auth.cfg.ldap_enabled
    auth.complete_setup(auth.ensure_setup_code(), "admin", "x" * 12)
    mine, _ = auth.create_session("admin", "local")
    other_ad, _ = auth.create_session("m.muster", "ldap")
    auth.destroy_other_sessions(mine)
    assert auth.get_session(mine) is not None and auth.get_session(other_ad) is None


def test_parallel_sign_ins_are_counted_before_the_password_check():
    from app.auth import RateLimiter
    rl = RateLimiter()
    # five requests that all start before any of them has failed: the sixth must wait
    assert [rl.attempt("user:admin") for _ in range(5)] == [0, 0, 0, 0, 0]
    assert rl.attempt("user:admin") > 0
    rl2 = RateLimiter()
    rl2.attempt("user:a")
    rl2.success("user:a")   # a successful sign-in takes its attempt back
    assert all(rl2.attempt("user:a") == 0 for _ in range(4))


def test_many_other_keys_do_not_reset_the_counter_under_attack():
    from app.auth import RateLimiter
    rl = RateLimiter()
    for _ in range(4):
        rl.fail("user:admin")
    for i in range(RateLimiter.MAX_KEYS + 5):  # e.g. one spoofed address per request
        rl.fail(f"ip:198.51.100.{i}")
    rl.fail("user:admin")
    assert rl.retry_after("user:admin") > 0   # was wiped by clear()


def _request(headers, client="192.0.2.1"):
    from starlette.requests import Request
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "method": "POST", "path": "/api/login", "headers": raw,
                    "client": (client, 50000), "scheme": "https", "server": ("druck.firma.local", 8631),
                    "query_string": b""})


def test_forwarded_client_address_is_the_one_the_proxy_added(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "CFG", dataclasses.replace(main.CFG, trust_proxy=True))
    # the client sent "198.51.100.7" itself; the proxy appended the address it really saw
    req = _request({"X-Forwarded-For": "198.51.100.7, 192.0.2.44"}, client="127.0.0.1")
    assert main.client_ip(req) == "192.0.2.44"


def test_failed_sign_in_does_not_log_what_was_typed_as_user_name(tmp_path, monkeypatch, caplog):
    from app import main
    from app.db import Database
    from app.auth import Auth
    db = Database(str(tmp_path / "t.db"))
    monkeypatch.setattr(main, "AUTH", Auth(db, main.CFG))
    req = _request({"Content-Type": "application/json", "Host": "druck.firma.local:8631",
                    "Origin": "https://druck.firma.local:8631"})
    with caplog.at_level(logging.INFO, logger="spoolcenter"), pytest.raises(AppError):
        main.login(main.LoginIn(username="Sommer2026!Geheim", password="x" * 12), req)
    assert "Failed login" in caplog.text and "Sommer2026" not in caplog.text


def test_diagnostics_know_user_names_from_sign_in_lines():
    hit = __import__("app.diagnose", fromlist=["_LOG_USER"])._LOG_USER.search(
        "2026-12-01 08:00:00,000 INFO spoolcenter: Login m.muster (ldap) from 192.0.2.30")
    assert hit and "m.muster" in hit.groups()


# --- restore --------------------------------------------------------------------------------------

def test_restore_with_a_template_named_twice_keeps_the_first(tmp_path, monkeypatch):
    from app import main
    from app.db import Database
    db = Database(str(tmp_path / "t.db"))
    monkeypatch.setattr(main, "DB", db)
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(printers=lambda: []))
    changed = []
    monkeypatch.setattr(main, "config_changed", lambda: changed.append(1))
    body = main.RestoreIn(format="spoolcenter-backup", version=1, printers=[], settings={}, templates=[
        {"name": "Büro", "printers": ["a"]}, {"name": "Büro", "printers": ["b"]}, {"name": " büro ", "printers": []}])
    res = main.restore(body, _request({}), SimpleNamespace(username="admin"))   # was a 500 (UNIQUE)
    assert res == {"report": []} and changed
    assert [(t["name"], t["printers"]) for t in db.templates()] == [("Büro", ["a"])]


# --- device queries -------------------------------------------------------------------------------

def _ipp_response(attr_tag, name, value):
    import struct
    n = name.encode()
    return (struct.pack(">BBHI", 2, 0, 0, 1) + bytes([ipp.TAG_PRINTER]) + bytes([attr_tag])
            + struct.pack(">H", len(n)) + n + struct.pack(">H", len(value)) + value + bytes([ipp.TAG_END]))


def test_broken_text_with_language_is_an_ipp_error():
    data = _ipp_response(ipp.TAG_TEXT_LANG, "printer-info", b"\xff\xffabcd")
    with pytest.raises(ipp.IppError):   # was struct.error, which stopped the supply poll for all printers
        ipp.decode_response(data)


def test_odd_device_values_are_shown_as_unknown():
    assert device.state_text({"printer-state": [3, 4]})["state"] == "unknown"   # was TypeError
    m = device.markers({"marker-names": ["Black", "Cyan"], "marker-levels": [True, 2147483647]})
    assert [x["level"] for x in m] == [-1, -1]


def test_slow_device_is_given_up_after_the_deadline():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def drip():
        conn, _ = srv.accept()
        conn.recv(65536)
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/ipp\r\nContent-Length: 1000\r\n\r\n")
        while not stop.is_set():   # one byte every 0.2 s: each read is quick, the whole never ends
            try:
                conn.sendall(b"\x02")
            except OSError:
                break
            time.sleep(0.2)
        conn.close()
    threading.Thread(target=drip, daemon=True).start()
    start = time.monotonic()
    try:
        with pytest.raises(ipp.IppError):
            ipp.network_request("127.0.0.1", port, "/ipp/print", False, ipp.OP_GET_PRINTER_ATTRIBUTES,
                                ipp.std_operation_attrs(f"ipp://127.0.0.1:{port}/ipp/print"), timeout=0.5)
        assert time.monotonic() - start < 5
    finally:
        stop.set()
        srv.close()


def test_one_failing_printer_does_not_stop_the_supply_poll(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(printers=lambda: [
        {"name": "bad", "device_uri": "ipp://192.0.2.1/ipp/print"},
        {"name": "good", "device_uri": "ipp://192.0.2.2/ipp/print"}]))

    def poll(uri):
        if "192.0.2.1" in uri:
            raise RuntimeError("odd answer")
        return {"reachable": True, "markers": [], "state": "idle", "reasons": [], "message": ""}
    monkeypatch.setattr(main.device, "poll_markers", poll)
    main._markers.clear()
    main.refresh_markers()
    assert "good" in main._markers and "bad" not in main._markers


def test_read_again_asks_the_queue_address_with_its_port(monkeypatch):
    from app import main
    asked = []
    monkeypatch.setattr(main, "_find", lambda name: {"name": name, "device_uri": "ipps://192.0.2.20:8443/ipp/print"})
    monkeypatch.setattr(main, "DB", SimpleNamespace(
        queue_meta=lambda n: {"driver": "everywhere"}, set_queue_meta=lambda *a: None,
        queue_generation=lambda n: 1, set_queue_generation=lambda n, g: None))
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(change_driver=lambda *a: None, apply_defaults=lambda *a: []))
    monkeypatch.setattr(main, "_safe_options", lambda name: {})
    monkeypatch.setattr(main, "config_changed", lambda: None)
    monkeypatch.setattr(main.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: None))

    def get_attributes(host, port, path, tls, attrs, timeout=5.0):
        asked.append((host, port, path, tls))
        return {"printer-make-and-model": "Example Laser"}
    monkeypatch.setattr(main.device, "get_attributes", get_attributes)
    monkeypatch.setattr(main.device, "probe", lambda *a, **k: pytest.fail("probe ignores the port"))
    main.reread_printer("lab", SimpleNamespace(username="admin"))
    assert asked == [("192.0.2.20", 8443, "/ipp/print", True)]


# --- Windows scripts ------------------------------------------------------------------------------

def test_script_survives_being_saved_without_bom():
    # Windows PowerShell 5.1 reads a file without BOM as Windows-1252: the UTF-8 bytes of "ł" contain
    # 0x82, which turns into "‚" – a single quote for PowerShell, ending the string early.
    s = winscript.machine_script("Biuro", "192.0.2.5", [
        {"name": "Drukarnia Główna", "url": "http://192.0.2.5:631/printers/a", "location": "Piętro ‘1’"}], True)
    code = re.sub(r"<#.*?#>", "", s, flags=re.S)   # block comment with the title and usage
    code = "\n".join(ln for ln in code.splitlines() if not ln.lstrip().startswith("#"))
    as_1252 = code.encode("utf-8").decode("cp1252", errors="replace")
    assert not any(q in as_1252 for q in "‚‘’‛")
    assert "('' + 'Drukarnia G' + [char]0x0142 + [char]0x00F3 + 'wna')" in s
    assert all(ord(ch) < 128 for ch in code)   # the same printer name with and without BOM
    assert winscript.ps_quote("Buero") == "'Buero'"


def test_script_takes_over_its_printers_after_an_address_change():
    s = winscript.machine_script("Office", "druck.firma.local", [{"name": "A", "url": "http://druck.firma.local:631/printers/A"}], True)
    assert "$AnyMarker = 'Spool Center * | *'" in s
    assert '$Ours = "$($Known[$p.Name])" -like $AnyMarker' in s
    # removing unlisted printers stays limited to this server's own entries
    assert '-not ("$($Known[$OldName])" -like "$Marker | *")' in s


def test_script_refuses_two_queues_with_the_same_display_name(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(printers=lambda: [
        {"name": "kopierer-a", "display": "Kopierer", "location": "Haus A", "shared": True},
        {"name": "kopierer-b", "display": "kopierer", "location": "Haus B", "shared": True}]))
    monkeypatch.setattr(main, "DB", SimpleNamespace(queue_generation=lambda n: 1, queue_groups=lambda n: [], get_settings=lambda: {}))
    monkeypatch.setattr(main, "public_host", lambda request: "druck.firma.local")
    req = _request({})
    with pytest.raises(AppError) as e:
        main.make_script(main.ScriptIn(printers=["kopierer-a", "kopierer-b"]), req, SimpleNamespace(username="admin"))
    assert e.value.key == "display_duplicate"
    res = main.make_script(main.ScriptIn(printers=["kopierer-a", "kopierer-a"]), req, SimpleNamespace(username="admin"))
    assert res["machine"].count("Url = 'http://druck.firma.local") == 1


# --- redundancy -----------------------------------------------------------------------------------

def test_unsigned_not_paired_answers_end_the_pairing_only_after_10_minutes():
    w = cluster.UnpairWatch()
    assert not w.seen(1000.0) and not w.seen(1005.0)   # was: two answers 5 s apart were enough
    assert not w.seen(1000.0 + cluster.UnpairWatch.GRACE - 1)
    assert w.seen(1000.0 + cluster.UnpairWatch.GRACE)
    w.reset()
    assert not w.seen(5000.0)


# --- security update ------------------------------------------------------------------------------

def test_package_list_fails_without_python_packages(tmp_path):
    fake = tmp_path / "docker"
    # an image whose Python list comes out empty (as with "pip list" after pip was removed)
    fake.write_text("#!/bin/sh\necho 'deb cups 2.4.10'\n")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    r = subprocess.run(["sh", os.path.join(ROOT, ".github/scripts/pkglist.sh"), "img"],
                       capture_output=True, text=True, env=env)
    assert r.returncode != 0 and "no Python packages" in r.stderr
    assert "importlib.metadata" in _read(".github/scripts/pkglist.sh")


# --- web interface --------------------------------------------------------------------------------

def test_phone_layout_keeps_sign_out_and_scrolls_tables_inside():
    css = _read("app/static/app.css")
    narrow = css[css.index("@media (max-width: 900px)"):]
    narrow = narrow[:narrow.index("\n}\n")]
    assert ".side .who { display: none" not in narrow and ".side .spacer, .side .who" not in narrow
    assert ".main { min-width: 0; }" in css


def test_messages_from_a_closing_dialog_stay_visible():
    js = _read("app/static/app.js")
    assert 'd.querySelectorAll(".dtoasts .toast").forEach(el => box.append(el))' in js
    assert 'aria-live' not in _read("app/static/index.html").split('<div id="app"')[1].split(">")[0]


def test_responses_carry_cross_origin_isolation_headers():
    src = _read("app/main.py")
    assert 'response.headers["Cross-Origin-Resource-Policy"] = "same-origin"' in src
    assert 'response.headers["Cross-Origin-Embedder-Policy"] = "require-corp"' in src
    # only on pages: the PDF manual must open in every browser's own viewer
    assert 'if response.headers.get("content-type", "").startswith("text/html"):' in src



def test_bad_default_changes_nothing_when_editing(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "_find", lambda name: {"name": name, "device_uri": "socket://192.0.2.10:9100"})

    class NoCups(Cups):
        def __init__(self):
            super().__init__("/tmp/none.sock")

        def rename(self, *a):
            pytest.fail("renamed before the values were checked")

        def modify(self, *a, **k):
            pytest.fail("changed before the values were checked")
    monkeypatch.setattr(main, "CUPS", NoCups())
    body = main.PrinterUpdate(name="neu", display="Büro", location="EG", shared=True, defaults={"sides": "BAD VALUE"})
    with pytest.raises(CupsError) as e:
        main.update_printer("alt", body, SimpleNamespace(username="admin"))
    assert e.value.key == "value_invalid"


def test_diagnostics_hide_names_typed_on_failed_sign_ins_of_older_versions():
    from app import diagnose
    line = "2026-11-30 08:00:00,000 WARNING spoolcenter: Failed login for 'Winter2026!' from 192.0.2.30"
    assert "_OLD_FAILED.sub" in _read("app/diagnose.py")
    assert diagnose._OLD_FAILED.sub("Failed login from", line).endswith("Failed login from 192.0.2.30")


def test_setup_and_password_change_count_attempts_before_checking():
    src = _read("app/main.py")
    assert 'AUTH.limiter.attempt(f"ip:{ip}", "setup")' in src and 'AUTH.limiter.attempt(f"pw:{ip}")' in src
    assert "limiter.fail(" not in src   # counting happens in attempt(); retry_after() only looks


# --- suggestions accepted after the audit report ---------------------------------------------------

def test_every_message_gets_the_values_its_text_needs():
    # "cups_error" got the IPP code as status= (the HTTP status of the answer): the text then showed
    # "0x{status:04x}" literally. Every raise must pass all placeholders of both languages.
    import ast
    import string
    from app.i18n import MESSAGES
    problems = []
    for fname in sorted(os.listdir(os.path.join(ROOT, "app"))):
        if not fname.endswith(".py"):
            continue
        tree = ast.parse(_read(f"app/{fname}"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str) and node.args[0].value in MESSAGES):
                continue
            func = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if not func.endswith("Error") or any(k.arg in (None, "raw") for k in node.keywords):
                continue
            given = {k.arg for k in node.keywords} - {"status", "raw"}
            if func == "ClusterError" and len(node.args) > 1:
                given.add("detail")   # ClusterError(key, detail) – turned into AppError(key, detail=…)
            for text in MESSAGES[node.args[0].value]:
                need = {f.split(".")[0].split("[")[0] for _, f, _, _ in string.Formatter().parse(text) if f}
                if need - given:
                    problems.append(f"{fname}:{node.lineno} {node.args[0].value} lacks {sorted(need - given)}")
    assert not problems


def test_cups_refusal_shows_its_message(monkeypatch):
    from app import cups as cups_mod
    c = Cups("/tmp/none.sock")
    resp = ipp.IppResponse(0x0401, 1)
    resp.groups.append((ipp.TAG_OPERATION, {"status-message": "Forbidden"}))
    monkeypatch.setattr(cups_mod.ipp, "local_request", lambda *a, **k: resp)
    with pytest.raises(CupsError) as e:
        c.printers()
    assert e.value.text("en") == "CUPS refused: Forbidden" and e.value.status == 400
    resp.groups[0] = (ipp.TAG_OPERATION, {})
    with pytest.raises(CupsError) as e:
        c.printers()
    assert "0x0401" in e.value.text("de") and "{" not in e.value.text("de")


def test_admin_is_not_locked_out_by_wrong_passwords_from_elsewhere(tmp_path, monkeypatch):
    from app import main
    from app.auth import Auth
    from app.db import Database
    auth = Auth(Database(str(tmp_path / "t.db")), main.CFG)
    auth.complete_setup(auth.ensure_setup_code(), "admin", "richtig-langes-passwort")
    monkeypatch.setattr(main, "AUTH", auth)

    def login(password, ip):
        req = _request({"Content-Type": "application/json"}, client=ip)
        return main.login(main.LoginIn(username="admin", password=password), req)
    for _ in range(5):   # someone else guesses
        with pytest.raises(AppError):
            login("falsch-falsch-falsch", "192.0.2.66")
    with pytest.raises(AppError) as e:
        login("falsch-falsch-falsch", "192.0.2.66")
    assert e.value.status == 429                                  # the guesser is locked
    assert login("richtig-langes-passwort", "192.0.2.10").status_code == 200   # the admin is not


def test_many_guesses_for_one_name_are_still_slowed_down(tmp_path):
    a = _auth(tmp_path)
    for _ in range(30):
        assert a.user_brake.attempt("user:admin") == 0
    assert 0 < a.user_brake.attempt("user:admin") <= 301


def test_refused_tries_do_not_lock_the_admins_own_address(tmp_path, monkeypatch):
    from app import main
    from app.auth import Auth
    from app.db import Database
    auth = Auth(Database(str(tmp_path / "t.db")), main.CFG)
    auth.complete_setup(auth.ensure_setup_code(), "admin", "richtig-langes-passwort")
    monkeypatch.setattr(main, "AUTH", auth)
    for _ in range(30):                       # guesses from elsewhere switch the brake on
        auth.user_brake.attempt("user:admin")
    for _ in range(6):                        # the admin tries while it is on: refused, not counted
        with pytest.raises(AppError) as e:
            main.login(main.LoginIn(username="admin", password="richtig-langes-passwort"),
                       _request({"Content-Type": "application/json"}, client="192.0.2.10"))
        assert e.value.status == 429
    assert auth.limiter.retry_after("ip:192.0.2.10") == 0


def test_ipv6_clients_count_per_64():
    from app import main
    assert main._address_group("2001:db8:1:2::a") == main._address_group("2001:db8:1:2:ffff::1") == "2001:db8:1:2::/64"
    assert main._address_group("::ffff:192.0.2.7") == "192.0.2.7" and main._address_group("192.0.2.7") == "192.0.2.7"


def test_two_creates_with_the_same_name_cannot_both_succeed():
    class Slow(_FakeCups):
        def _run(self, args, timeout=30):
            if args[:2] == ["lpadmin", "-p"] and "-v" in args:
                time.sleep(0.2)   # "everywhere" asks the printer – takes a moment
            return super()._run(args, timeout)
    c = Slow()
    results = []

    def add():
        try:
            c.add("buero", "Büro", "", "socket://192.0.2.10:9100", "raw", True, {})
            results.append("ok")
        except CupsError as exc:
            results.append(exc.key)
    threads = [threading.Thread(target=add) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["ok", "queue_exists"] and c.queues == ["buero"]


def test_driver_of_a_queue_without_extra_data_comes_from_cups(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(drivers_cached=lambda: [("drv:///hpcups.drv/hp-laserjet_1320.ppd",
                                                                              "HP LaserJet 1320 Series, hpcups 3.23.12")]))
    q = {"name": "x", "device_uri": "socket://192.0.2.5:9100"}
    assert main.driver_of({**q, "model": "Generic PostScript Printer"}, {}) == ("postscript", "")
    assert main.driver_of({**q, "model": "Local Raw Printer"}, {}) == ("raw", "")
    assert main.driver_of({**q, "model": "HP LaserJet 1320 Series, hpcups 3.23.12"}, {}) == \
        ("model", "drv:///hpcups.drv/hp-laserjet_1320.ppd")
    assert main.driver_of({**q, "device_uri": "ipp://192.0.2.5/ipp/print", "model": "Lab - IPP Everywhere"}, {}) == \
        ("everywhere", "")
    assert main.driver_of({**q, "model": "Something else"}, {}) == ("", "")
    assert main.driver_of({**q, "model": "Local Raw Printer"}, {"driver": "model", "ppd": "p.ppd"}) == ("model", "p.ppd")


def test_backup_keeps_the_driver_of_a_queue_without_extra_data(tmp_path, monkeypatch):
    from app import main
    from app.db import Database
    monkeypatch.setattr(main, "DB", Database(str(tmp_path / "t.db")))
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(printers=lambda: [
        {"name": "flur", "display": "Flur", "location": "", "device_uri": "socket://192.0.2.5:9100",
         "model": "Generic PostScript Printer", "shared": True, "state": "idle", "accepting": True,
         "is_class": False}], drivers=lambda: []))
    monkeypatch.setattr(main, "_safe_options", lambda name: {})
    snap = main.config_snapshot()
    assert snap["printers"][0]["driver"] == "postscript"   # was "everywhere": restore then failed


def test_backup_does_not_turn_an_unknown_driver_into_raw(tmp_path, monkeypatch):
    from app import main
    from app.db import Database
    monkeypatch.setattr(main, "DB", Database(str(tmp_path / "t.db")))
    queue = {"name": "hand", "display": "Hand", "location": "", "device_uri": "socket://192.0.2.5:9100",
             "model": "Vendor Laser 9000", "shared": True, "state": "idle", "accepting": True, "is_class": False}
    monkeypatch.setattr(main, "_safe_options", lambda name: {})
    for ppd, expected in (("*PPD-Adobe: \"4.3\"\n", "unknown"), (None, "raw")):
        monkeypatch.setattr(main, "CUPS", SimpleNamespace(printers=lambda: [queue], drivers=lambda: [],
                                                          get_ppd=lambda name, ppd=ppd: ppd))
        assert main.config_snapshot()["printers"][0]["driver"] == expected
    with pytest.raises(AppError) as e:   # mirrored or restored: a visible error, not a raw queue
        main._mirror_printer("hand", {"device_uri": "socket://192.0.2.5:9100", "driver": "unknown"}, None)
    assert e.value.key == "driver_unknown"


def test_test_page_is_refused_for_raw_queues(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "_find", lambda name: {"name": name, "device_uri": "socket://192.0.2.5:9100",
                                                     "model": "Local Raw Printer"})
    monkeypatch.setattr(main, "DB", SimpleNamespace(queue_meta=lambda n: {"driver": "raw"}))
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(test_page=lambda n: pytest.fail("sent to a raw queue")))
    with pytest.raises(AppError) as e:
        main.printer_action("flur", main.ActionIn(action="test"), SimpleNamespace(username="admin"))
    assert e.value.key == "testpage_raw"


def test_mac_script_leaves_out_raw_queues(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(printers=lambda: [
        {"name": "raw", "display": "Raw", "location": "", "shared": True, "device_uri": "socket://192.0.2.5:9100",
         "model": "Local Raw Printer"},
        {"name": "lab", "display": "Lab", "location": "", "shared": True, "device_uri": "ipp://192.0.2.6/ipp/print",
         "model": "Lab - IPP Everywhere"}]))
    monkeypatch.setattr(main, "DB", SimpleNamespace(queue_generation=lambda n: 1, queue_groups=lambda n: [], queue_meta=lambda n: None,
                                                    get_settings=lambda: {}))
    monkeypatch.setattr(main, "public_host", lambda request: "druck.firma.local")
    res = main.make_mac_script(main.ScriptIn(printers=["raw", "lab"], default="raw"), _request({}),
                               SimpleNamespace(username="admin"))
    assert res["raw_skipped"] == ["Raw"] and "printers/raw" not in res["script"] and "printers/lab" in res["script"]
    with pytest.raises(AppError) as e:
        main.make_mac_script(main.ScriptIn(printers=["raw"]), _request({}), SimpleNamespace(username="admin"))
    assert e.value.key == "mac_raw_only"


def test_mac_names_that_would_collide_get_a_checksum():
    from app import macscript
    names = macscript.mac_names(["Floor.1", "Floor_1", "lab"])
    assert names["Floor.1"] != names["Floor_1"] and names["lab"] == "SpoolCenter-lab"
    assert names["Floor_1"] == "SpoolCenter-Floor_1"
    # the same in every script, whatever else it contains
    assert macscript.mac_names(["Floor.1"])["Floor.1"] == names["Floor.1"]


def test_two_sided_default_marks_the_duplex_unit_installed():
    from app.cups import duplexer_args
    ppd = ("*UIConstraints: *Duplex *Option1 False\n*OpenUI *Option1/Duplexer: Boolean\n*DefaultOption1: False\n"
           "*Option1 False/Not Installed: \"\"\n*Option1 True/Installed: \"\"\n")
    assert duplexer_args(ppd, ["-o", "Duplex=DuplexNoTumble"]) == ["-o", "Option1=True"]
    assert duplexer_args(ppd, ["-o", "Duplex=None"]) == []
    assert duplexer_args("*PPD-Adobe: \"4.3\"\n", ["-o", "Duplex=DuplexNoTumble"]) == []


def test_deleted_queue_leaves_templates_and_its_version_counts_on(tmp_path):
    from app.db import Database
    db = Database(str(tmp_path / "t.db"))
    db.set_queue_generation("flur", 3)
    db.save_template(None, "EG", {"printers": ["flur", "lab"], "default": "flur"})
    db.delete_queue("flur")
    db.remove_from_templates("flur")
    t = db.templates()[0]
    assert t["printers"] == ["lab"] and t["default"] == ""
    db.set_queue_meta("flur", "raw", 1)
    db.continue_generation("flur")
    assert db.queue_generation("flur") == 4   # was 1: clients kept the old printer's setup


def test_rename_onto_a_leftover_row_works(tmp_path):
    from app.db import Database
    db = Database(str(tmp_path / "t.db"))
    db.set_queue_meta("alt", "postscript", 1)
    db.set_queue_meta("neu", "model", 1, "Stale", "old.ppd")   # queue removed outside Spool Center
    db.rename_queue("alt", "neu")                              # was IntegrityError (500)
    assert db.queue_meta("neu")["driver"] == "postscript" and db.queue_meta("alt") is None


def test_probe_sends_nothing_to_raw_ports_and_names_the_port(monkeypatch):
    monkeypatch.setattr(device.socket, "getaddrinfo", lambda *a, **k: [("x",)])
    monkeypatch.setattr(device, "get_attributes", lambda *a, **k: pytest.fail("IPP sent to a raw port"))
    monkeypatch.setattr(device, "_port_open", lambda host, port, timeout=2.0: True)
    assert device.probe("192.0.2.5", 9104)["kind"] == "socket"
    monkeypatch.setattr(device, "_port_open", lambda host, port, timeout=2.0: False)
    with pytest.raises(AppError) as e:
        device.probe("192.0.2.5", 8799)
    assert e.value.key == "probe_port_closed" and "8799" in e.value.text("de")


def test_probe_tells_an_unknown_name(monkeypatch):
    def nx(*a, **k):
        raise socket.gaierror("Name or service not known")
    monkeypatch.setattr(device.socket, "getaddrinfo", nx)
    with pytest.raises(AppError) as e:
        device.probe("drucker.firma.invalid")
    assert e.value.key == "probe_name_unknown" and "drucker.firma.invalid" in e.value.text("en")


def test_zone_ids_and_trailing_newlines_are_refused():
    for bad in ("fe80::1%eth0", "[fe80::1%x y]"):
        with pytest.raises(AppError):
            device.normalize_host(bad)
    assert not device.PATH_RE.match("/ipp\n")


def test_release_pushes_the_tag_before_the_images():
    for wf in (".github/workflows/ci.yml", ".github/workflows/security-update.yml"):
        text = _read(wf)
        assert "git push --atomic origin" in text
        assert text.index("git push --atomic origin") < text.index("sh .github/scripts/publish.sh"), wf


def test_bonjour_host_warns_about_root_on_the_host_bus():
    assert "root" in _read(".env.example").split("BONJOUR=true")[0].split("host  =")[1]
    assert "root on the host's system D-Bus" in _read("README.md")
    assert "root am" in _read("README.de.md")


def test_restart_of_rename_keeps_jobs_and_cups_texts_are_translated():
    js = _read("app/static/app.js")
    i18n = _read("app/static/i18n.js")
    keys = set(re.findall(r'"(cm\.[a-z_]+)"', js))
    assert keys and all(i18n.count(f'"{k}"') == 2 for k in keys)   # en and de
    assert 'confirmBox(t("jobs.cancel_t")' in js


def test_menu_and_tabs_work_with_the_keyboard():
    js = _read("app/static/app.js")
    assert '"aria-expanded": "false"' in js and "ArrowDown" in js and "closeMenus(true)" in js
    assert '"aria-controls": panelId' in js and '"aria-labelledby": titleId' in js
    css = _read("app/static/app.css")
    assert "--control:" in css and "@media (pointer: coarse)" in css


def test_host_9100_is_raw_at_once():
    # reported: querying host:9100 waited almost a minute (IPP was tried on the raw port first)
    calls = []
    orig = (device.socket.getaddrinfo, device.get_attributes, device._port_open)
    try:
        device.socket.getaddrinfo = lambda *a, **k: [("x",)]
        device.get_attributes = lambda *a, **k: calls.append("ipp")
        device._port_open = lambda host, port, timeout=2.0: calls.append(port) or True
        start = time.monotonic()
        assert device.probe("192.0.2.5:9100")["kind"] == "socket"
        assert calls == [9100] and time.monotonic() - start < 1
    finally:
        device.socket.getaddrinfo, device.get_attributes, device._port_open = orig


def test_failed_move_during_rename_leaves_the_old_queue_accepting():
    import test_units as tu
    c = tu._RenameCups([tu._queue("flur", queued=1)])
    real = c._run

    def run(args, timeout=30):
        if args[0] == "lpmove":
            raise CupsError("tool_failed", tool="lpmove")
        return real(args, timeout)
    c._run = run
    with pytest.raises(CupsError):
        c.rename("flur", "flur-eg")
    assert ["cupsaccept", "flur"] in c.calls


def test_renamed_queue_counts_on_from_a_deleted_one(tmp_path):
    from app.db import Database
    db = Database(str(tmp_path / "t.db"))
    db.set_queue_generation("alt", 5)
    db.delete_queue("alt")
    db.set_queue_meta("neu", "raw", 1)
    db.rename_queue("neu", "alt")
    db.continue_generation("alt")
    assert db.queue_generation("alt") == 6


def test_auto_refresh_redraws_and_gives_the_focus_back():
    js = _read("app/static/app.js")
    assert "redrawKeepingFocus(list, part.map(printerView.list ? printerRow : printerCard))" in js
    assert "redrawKeepingFocus(body, data.jobs.map(" in js
    assert '"data-fk": "menu:" + p.name' in js


def test_release_steps_can_be_run_again():
    for wf in (".github/workflows/ci.yml", ".github/workflows/security-update.yml"):
        text = _read(wf)
        assert "was pushed by an earlier attempt" in text and "gh release view" in text, wf
