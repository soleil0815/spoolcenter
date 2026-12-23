"""Diagnostic package: classification is complete, nothing identifying leaks, findings are right."""

from __future__ import annotations

import dataclasses
import io
import json
import logging
import os
import re
import string
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import applog, cluster, config, diagnose
from app.db import DEFAULT_SETTINGS, Database

ROOT = Path(__file__).resolve().parent.parent


# --- everything is classified ----------------------------------------------------------------------

def _env_names() -> set[str]:
    names: set[str] = set()
    for py in (ROOT / "app").glob("*.py"):
        text = py.read_text(encoding="utf-8")
        names |= set(re.findall(r'os\.environ\.get\(\s*"([A-Z][A-Z0-9_]+)"', text))
        names |= set(re.findall(r'_(?:bool|int)\(\s*"([A-Z][A-Z0-9_]+)"', text))
    for sh in list((ROOT / "docker").glob("*.sh")) + [ROOT / "docker" / "spoolcenter-diagnose"]:
        text = sh.read_text(encoding="utf-8")
        for name in set(re.findall(r"\$\{([A-Z][A-Z0-9_]+):-", text)):
            # read from the environment: never assigned, or only as NAME="${NAME:-default}"
            if (re.search(rf'^\s*{name}="\$\{{{name}:-', text, re.M)
                    or not re.search(rf"(^|[\s;]){name}=", text, re.M)):
                names.add(name)
    names |= set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", (ROOT / ".env.example").read_text(encoding="utf-8"), re.M))
    return names


def test_every_environment_variable_is_classified():
    groups = (diagnose.ENV_SHOW, diagnose.ENV_ANON, diagnose.ENV_MASK)
    assert not (groups[0] & groups[1] or groups[0] & groups[2] or groups[1] & groups[2])
    missing = _env_names() - set().union(*groups)
    assert not missing, f"classify these in app/diagnose.py: {sorted(missing)}"
    assert {"LDAP_URL", "CLUSTER_KEY", "WEB_PORT"} <= _env_names()   # the scan itself works


def test_every_setting_is_classified():
    assert set(DEFAULT_SETTINGS) == diagnose.SETTINGS_SHOW | diagnose.SETTINGS_ANON | diagnose.SETTINGS_COUNT
    assert not diagnose.SETTINGS_SHOW & diagnose.SETTINGS_ANON
    assert not (diagnose.SETTINGS_SHOW | diagnose.SETTINGS_ANON) & diagnose.SETTINGS_COUNT


def test_every_finding_has_both_texts_with_the_same_placeholders():
    source = (ROOT / "app" / "diagnose.py").read_text(encoding="utf-8")
    used = set(re.findall(r'add\("([a-z_]+)", "(?:error|warn|info)"', source)) | {"all_ok"}
    assert used <= set(diagnose.TEXTS), sorted(used - set(diagnose.TEXTS))
    fmt = string.Formatter()
    for code, (en, de) in diagnose.TEXTS.items():
        fields = [{f for _, f, _, _ in fmt.parse(t) if f} for t in (en, de)]
        assert fields[0] == fields[1], code
        assert en != de or code in ("all_ok",), code


# --- anonymization -------------------------------------------------------------------------------------

def test_anonymizer_replaces_addresses_names_and_secrets_but_keeps_printer_facts():
    a = diagnose.Anonymizer({"drucker", "sr2"})
    a.add("user", "erika.muster")
    a.add("host", "druck1.firma.example")
    cases = {
        "socket://192.0.2.50:9100": "socket://ip-1 (private):9100",
        "ipp://localhost:631/printers/DRUCKER-SR2": "ipp://localhost:631/printers/DRUCKER-SR2",
        "First-time setup: setup code  152B-C33B-33DC": "First-time setup: setup code  <redacted>",
        "SWD\\IPP\\2A013B35-76B0-3E43-6F8A-95EE2B6B3C1E": "SWD\\IPP\\2A013B35-76B0-3E43-6F8A-95EE2B6B3C1E",
        "uuid=80279b77-a347-377a-6d3c-49e84b677a1e": "uuid=80279b77-a347-377a-6d3c-49e84b677a1e",
        "drv:///hpcups.drv/hp-laserjet_professional_p1102w.ppd": "drv:///hpcups.drv/hp-laserjet_professional_p1102w.ppd",
        "app.main uvicorn.error /data/app/spoolcenter.db": "app.main uvicorn.error /data/app/spoolcenter.db",
        "Lexmark MB2236 / Generic PostScript Printer 0.7.1": "Lexmark MB2236 / Generic PostScript Printer 0.7.1",
        "code SPC1-eyJrIjoiYWJjIn0": "code <redacted>",
        "e.g. z.B. 10:06:24": "e.g. z.B. 10:06:24",
    }
    for raw, want in cases.items():
        assert a.scrub(raw) == want, raw
    out = a.scrub("admin erika.muster from erika.muster@firma.example at druck1 (10.0.0.5/24), "
                  "FIRMA\\erika, CN=Druck Admins,DC=firma,DC=example, fe80::1ff:fe23:4567:890a")
    for secret in ("erika", "muster", "firma", "druck1", "10.0.0.5", "fe80", "Druck Admins"):
        assert secret not in out.lower() if secret.islower() else secret not in out, (secret, out)
    assert "user-1" in out and "(private)" in out and "(link-local)" in out
    key = "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5bC7dE9"
    assert key not in a.scrub(f"key={key}")
    # the same value gets the same placeholder
    assert a.scrub("192.0.2.50") == a.scrub("192.0.2.50") == "ip-1 (private)"


# --- findings ------------------------------------------------------------------------------------------

def _codes(report):
    return [(f["code"], f["level"]) for f in diagnose.findings(report)]


def test_no_findings_for_a_healthy_server():
    report = {"health": {"ok": True, "tries": [{"status": 200, "ms": 20}], "script": {"exit_code": 0, "ms": 90}},
              "cups": {"alive": True, "ms": 5}, "processes": {"cupsd": 1, "web-interface": 1, "avahi": 1},
              "printers": [{"name": "a", "display": "A", "driver": "everywhere", "device_id_complete": True,
                            "state": "idle", "accepting": True, "reasons": []}],
              "jobs": {"active": 0, "waiting_over_1h": 0, "failed_7d": {}},
              "tls": {"https": True, "own": False, "days_left": 700}, "cluster": {"configured": False},
              "environment": {}, "storage": {"free": 50 * 1024 ** 3, "percent_free": 40},
              "log_stats": {"errors_24h": 0}, "database": {"quick_check": "ok"}, "templates": []}
    assert diagnose.findings(report) == []
    assert "Keine Probleme gefunden." in diagnose.summary_text({**report, "findings": []}, "de")


def test_findings_name_what_is_wrong_most_severe_first():
    report = {
        "health": {"ok": False, "tries": [{"url": "https://127.0.0.1:8631/healthz", "status": 503, "body": "cups down", "ms": 12}],
                   "script": {"exit_code": 1, "ms": 80}},
        "cups": {"alive": True, "ms": 2500}, "processes": {"cupsd": 1, "web-interface": 1, "avahi": 0, "keepalived": 0},
        "printers": [
            {"name": "sr2", "display": "SR2", "driver": "postscript", "device_id_complete": False, "state": "stopped",
             "accepting": False, "reasons": ["media-empty-error", "cups-insecure-filter-warning"]},
            {"name": "rawq", "display": "Raw", "driver": "raw", "state": "idle", "accepting": True, "reasons": []}],
        "jobs": {"active": 3, "waiting_over_1h": 2, "failed_7d": {"sr2 (aborted)": 4, "sr2 (canceled)": 1}},
        "tls": {"https": True, "own": True, "days_left": 10},
        "cluster": {"configured": True, "enabled": True, "net_admin": True, "local_state": "active",
                    "sync": {"peer_reachable": True, "peer_version": "0.7.0", "last_error": "timeout"}},
        "runtime": {"spoolcenter": "0.7.2"},
        "environment": {"CLUSTER_KEY": "<set>"}, "storage": {"free": 100 * 1024 ** 2, "percent_free": 1},
        "log_stats": {"errors_24h": 7}, "database": {"quick_check": "ok"},
        "templates": [{"name": "Lehre", "missing": ["old"]}],
    }
    codes = _codes(report)
    assert codes[0] == ("health_failed", "error")
    levels = [lvl for _, lvl in codes]
    assert levels == sorted(levels, key=diagnose.LEVELS.index)
    for want in [("cups_slow", "warn"), ("process_missing", "error"), ("device_id", "warn"), ("generic_ps", "info"),
                 ("printer_stopped", "warn"), ("printer_rejecting", "warn"), ("printer_reasons", "warn"),
                 ("raw_queue", "info"), ("jobs_waiting", "warn"), ("jobs_failed", "warn"), ("tls_expiring", "warn"),
                 ("cluster_versions", "warn"), ("cluster_sync", "warn"), ("old_env", "warn"), ("disk_low", "error"),
                 ("log_errors", "warn"), ("template_missing", "info")]:
        assert want in codes, want
    found = {f["code"]: f for f in diagnose.findings(report)}
    assert found["printer_reasons"]["params"]["reasons"] == "media-empty-error"   # harmless CUPS note left out
    toner = diagnose.findings({"printers": [{"name": "a", "display": "A", "driver": "everywhere",
                                             "device_id_complete": True, "state": "idle", "accepting": True,
                                             "reasons": ["toner-low-warning"]}]})
    assert [(f["code"], f["level"]) for f in toner] == [("printer_reasons", "info")]   # a note, not a warning
    assert found["jobs_failed"]["params"] == {"n": 4, "printers": "sr2"}
    assert "503" in found["health_failed"]["params"]["detail"]
    report["cluster"]["sync"]["peer_reachable"] = False
    assert ("cluster_peer", "error") in _codes(report)
    report["cluster"].update(net_admin=False)
    assert ("cluster_nocap", "error") in _codes(report)
    assert ("section_failed", "warn") in _codes({"printers": {"error": "CupsError: down"}})


def test_log_stats_count_the_last_24_hours():
    now = time.time()
    fmt = "%Y-%m-%d %H:%M:%S"
    recent, old = time.strftime(fmt, time.localtime(now - 60)), time.strftime(fmt, time.localtime(now - 3 * 86400))
    lines = [f"{recent},1 ERROR spoolcenter: x", f"{recent},2 WARNING spoolcenter: y",
             f"{recent} spoolcenter: ERROR: Redundancy: z", f"{old},3 ERROR spoolcenter: old", "no time"]
    assert diagnose.log_stats(lines, now) == {"errors_24h": 2, "warnings_24h": 1}


# --- the whole package ---------------------------------------------------------------------------------

SECRETS = {
    "user": "erika.muster", "password": "Geheim-Passwort-123", "host": "druck.firma.example",
    "printer_ip": "192.0.2.77", "peer": "192.0.2.249", "vip": "192.0.2.250", "location": "Büro Dr. Rosenbaum",
    "job_title": "Gehaltsabrechnung-Dezember.pdf", "job_user": "hmueller", "job_host": "PC-0001",
    "ldap_url": "ldaps://dc01.firma.example", "group": "Druck-Admins-Institut", "setup": "AB12-CD34-EF56",
}


def _fake_main(tmp_path, monkeypatch):
    data = tmp_path / "app"
    (data / "log").mkdir(parents=True)
    db = Database(str(data / "spoolcenter.db"))
    db.execute("INSERT INTO admin(id, username, pw_hash, updated) VALUES(1, ?, 'x', 0)", (SECRETS["user"],))
    db.set_setting("public_host", SECRETS["host"])
    db.set_queue_meta("DRUCKER-SR2", "postscript", 1, "Lexmark MB2236adw",
                      ppd="driverless:ipps://Lexmark-Rosenbaum._ipps._tcp.local/")
    db.save_template(None, "Lehre", {"printers": ["DRUCKER-SR2", "gone"], "default": "", "remove_unlisted": False})
    cfg = dataclasses.replace(config.load(), data_dir=str(data), web_https=True, ldap_url=SECRETS["ldap_url"],
                              ldap_domain="firma.example", ldap_base_dn="DC=firma,DC=example",
                              ldap_admin_group=SECRETS["group"])
    (data / "log" / "spoolcenter.log").write_text(
        f"2026-12-01 10:00:00,1 WARNING spoolcenter: First-time setup: setup code  {SECRETS['setup']}\n"
        f"2026-12-01 10:01:00,1 INFO spoolcenter: Setup completed, admin {SECRETS['user']}\n"
        f"2026-12-01 10:02:00,1 INFO spoolcenter: {SECRETS['user']}: queue DRUCKER-SR2 created "
        f"(socket://{SECRETS['printer_ip']}:9100, postscript)\n", encoding="utf-8")
    start_log = tmp_path / "start.log"
    start_log.write_text(f"2026-12-01 10:00:00 spoolcenter: Redundancy: partner {SECRETS['peer']}\n", encoding="utf-8")
    monkeypatch.setattr(diagnose, "START_LOG", str(start_log))
    printers = [{"name": "DRUCKER-SR2", "display": "DRUCKER SR2", "location": SECRETS["location"],
                 "device_uri": f"socket://{SECRETS['printer_ip']}:9100", "model": "Generic PostScript Printer",
                 "state": "idle", "reasons": [], "message": "", "shared": True, "accepting": True, "queued": 0,
                 "is_class": False}]
    jobs = [{"id": 5, "title": SECRETS["job_title"], "user": SECRETS["job_user"], "host": SECRETS["job_host"],
             "printer": "DRUCKER-SR2", "state": "aborted", "reasons": ["job-aborted-by-system"],
             "created": int(time.time()) - 100, "completed": int(time.time()) - 50, "kbytes": 1, "pages": 0,
             "sheets": 0, "message": f"{SECRETS['job_user']} printing {SECRETS['job_title']}"}]
    cups = SimpleNamespace(printers=lambda: [dict(p) for p in printers], alive=lambda: True,
                           jobs=lambda which="not-completed", limit=500: [] if which == "not-completed" else list(jobs))
    monkeypatch.setattr(diagnose, "_printer_attrs", lambda c, name: {
        "printer-device-id": "MFG:Generic;MDL:PostScript Printer;CMD:PS;",
        "printer-uuid": "urn:uuid:80279b77-a347-377a-6d3c-49e84b677a1e",
        "sides-supported": ["one-sided"], "media-source-supported": ["auto"], "color-supported": False})
    monkeypatch.setattr(diagnose, "health_probe", lambda port: {"ok": True, "tries": [{"status": 200, "ms": 5}]})
    monkeypatch.setattr(diagnose, "processes", lambda: {"cupsd": 1, "web-interface": 1, "avahi": 1, "keepalived": 1, "dbus": 1})
    key = b"k" * 32
    conf = cluster.ClusterConfig(configured=True, role="primary", peer_ip=SECRETS["peer"], key=key,
                                 vip_cidr=SECRETS["vip"] + "/24", name="spoolcenter", router_id=51)
    store = SimpleNamespace(get=lambda: conf, ready_path=lambda: str(tmp_path / "ready"))
    sync = cluster.SyncStatus()
    sync.peer_reachable, sync.peer_version, sync.last_error = True, config.VERSION, f"{SECRETS['peer']} timed out"
    for k in ("CLUSTER_KEY", "LDAP_URL", "LDAP_ADMIN_GROUP", "ALLOW_FROM"):
        monkeypatch.setenv(k, {"CLUSTER_KEY": "c2VjcmV0", "LDAP_URL": SECRETS["ldap_url"],
                               "LDAP_ADMIN_GROUP": SECRETS["group"], "ALLOW_FROM": "192.0.2.0/24"}[k])
    from app import tls
    certs = tls.Certificates(str(data / "tls"))
    certs.ensure()
    monkeypatch.setattr(tls, "CERTS", certs)
    return SimpleNamespace(CFG=cfg, DB=db, CUPS=cups, last_answer=lambda name: None, CLUSTER=store, SYNC=sync,
                           config_revision=lambda: 123.0, queue_defaults=lambda name: {"sides": "one-sided"})


def test_package_contains_no_identifying_data(tmp_path, monkeypatch):
    m = _fake_main(tmp_path, monkeypatch)
    data, name = diagnose.build_zip(m, "de")
    assert re.fullmatch(r"spoolcenter-diagnose-\d{8}-\d{4}\.zip", name)
    z = zipfile.ZipFile(io.BytesIO(data))
    assert sorted(z.namelist()) == ["README.txt", "diagnose.json", "log.txt", "summary.txt"]
    everything = "\n".join(z.read(n).decode("utf-8") for n in z.namelist())
    for label, secret in SECRETS.items():
        assert secret.lower() not in everything.lower(), label
    for word in ("muster", "firma", "rosenbaum", "c2vjcmv0", "kkkkkkkk"):
        assert word not in everything.lower(), word
    with open(os.path.join(m.CFG.data_dir, "tls", "server.crt"), encoding="ascii") as f:
        assert f.read().splitlines()[1] not in everything                     # no certificate contents
    report = json.loads(z.read("diagnose.json"))
    p = report["printers"][0]
    assert p["name"] == "DRUCKER-SR2" and p["display"] == "DRUCKER SR2" and p["location_set"] is True
    assert p["uuid"] == "urn:uuid:80279b77-a347-377a-6d3c-49e84b677a1e" and p["device_id_complete"] is True
    assert re.fullmatch(r"driverless:ipps://host-\d+/", p["driver_ppd"]), p["driver_ppd"]
    assert p["model"] == "Lexmark MB2236adw" and re.fullmatch(r"socket://ip-\d+ \(private\):9100", p["device_uri"])
    assert report["environment"]["CLUSTER_KEY"] == "<set>"
    assert report["cluster"]["vip_in_own_network"] in (True, False) and "(private)" in report["cluster"]["peer"]
    assert report["jobs"]["failed_7d"] == {"DRUCKER-SR2 (aborted)": 1}
    assert report["templates"][0]["missing"] == ["gone"]
    codes = {f["code"] for f in report["findings"]}
    assert {"generic_ps", "jobs_failed", "template_missing", "cluster_sync", "old_env"} <= codes
    assert all(f["text"] for f in report["findings"])
    log = z.read("log.txt").decode("utf-8")
    assert "<redacted>" in log and "queue DRUCKER-SR2 created" in log and "partner ip-" in log
    assert "Diagnosepaket" in z.read("README.txt").decode("utf-8")
    assert "[WARNUNG]" in z.read("summary.txt").decode("utf-8")


def test_a_failing_part_does_not_stop_the_package(tmp_path, monkeypatch):
    m = _fake_main(tmp_path, monkeypatch)

    def broken():
        raise OSError(f"cannot reach {SECRETS['printer_ip']}")
    m.CUPS.jobs = lambda *a, **k: broken()
    report, _ = diagnose.collect(m)
    assert report["jobs"]["error"].startswith("OSError: cannot reach ip-")
    assert ("section_failed", "warn") in [(f["code"], f["level"]) for f in report["findings"]]


# --- log file and command ----------------------------------------------------------------------------

def test_log_file_is_written_rotated_and_set_up_once(tmp_path):
    root = logging.getLogger()
    try:
        path = applog.setup(str(tmp_path))
        applog.setup(str(tmp_path))
        marked = [h for h in root.handlers if getattr(h, applog._MARK, False)]
        assert len(marked) == 1 and len([h for h in logging.getLogger("uvicorn").handlers
                                         if getattr(h, applog._MARK, False)]) == 1
        logging.getLogger("spoolcenter").warning("hello file")
        marked[0].flush()
        assert "WARNING spoolcenter: hello file" in Path(path).read_text(encoding="utf-8")
        assert oct(os.stat(tmp_path / "log").st_mode & 0o777) == "0o700"
        assert marked[0].maxBytes == applog.MAX_BYTES and marked[0].backupCount == applog.BACKUPS
    finally:
        for name in ("", "uvicorn"):
            for h in [h for h in logging.getLogger(name).handlers if getattr(h, applog._MARK, False)]:
                logging.getLogger(name).removeHandler(h)
                h.close()


def test_command_line_refuses_unknown_options_and_a_zip_on_the_terminal(monkeypatch, capsys):
    assert diagnose.main(["--bogus"]) == 2
    assert "usage: spoolcenter-diagnose" in capsys.readouterr().err

    class Terminal(io.StringIO):
        def isatty(self):
            return True
    monkeypatch.setattr("sys.stdout", Terminal())
    assert diagnose.main(["--zip", "--lang", "de"]) == 2
    assert "> spoolcenter-diagnose.zip" in capsys.readouterr().err


def test_device_id_check():
    assert diagnose.device_id_complete("MFG:Lexmark;MDL:MB2236;CMD:PS;")
    assert diagnose.device_id_complete("MANUFACTURER:HP;MODEL:LaserJet 4000;")
    assert not diagnose.device_id_complete("CMD:PS;")
    assert not diagnose.device_id_complete("MFG:Generic;MDL:;")
    assert not diagnose.device_id_complete("")


@pytest.mark.parametrize("free,level", [(100 * 1024 ** 2, "error"), (800 * 1024 ** 2, "warn"), (5 * 1024 ** 3, None)])
def test_disk_space_levels(free, level):
    found = [f for f in diagnose.findings({"storage": {"free": free, "percent_free": 50}}) if f["code"] == "disk_low"]
    assert [f["level"] for f in found] == ([level] if level else [])


def test_certificate_place_and_short_host_names_are_hidden(tmp_path, monkeypatch):
    a = diagnose.Anonymizer()
    subject = a.scrub("emailAddress=it@firma.local,CN=PS,O=Institut,L=Dresden,ST=Sachsen,C=DE")
    assert "Dresden" not in subject and "Sachsen" not in subject and "Institut" not in subject
    assert "L=dn-" in subject and "ST=dn-" in subject and subject.endswith("C=DE")
    m = _fake_main(tmp_path, monkeypatch)
    monkeypatch.setattr(diagnose.socket, "gethostname", lambda: "ps")
    monkeypatch.setattr(diagnose, "log_lines", lambda d: (
        [], ["2026-12-05 09:42:58 spoolcenter: Printing (ipps): own certificate used for PS ps.firma.local ps "]))
    z = zipfile.ZipFile(io.BytesIO(diagnose.build_zip(m, "en")[0]))
    report = json.loads(z.read("diagnose.json"))
    log = z.read("log.txt").decode("utf-8")
    assert report["runtime"]["hostname"] == "host-1"
    assert re.search(r"own certificate used for host-1 host-\d+ host-1$", log, re.M), log
    assert not re.search(r"\bps\b", log, re.I)
