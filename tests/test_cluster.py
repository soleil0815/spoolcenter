"""Unit tests for the redundancy (no keepalived, no CUPS needed)."""

import os
import sys
import tempfile
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("SPOOLCENTER_DATA", tempfile.mkdtemp(prefix="sc-test-"))

from app import cluster  # noqa: E402
from app.i18n import AppError  # noqa: E402

KEY = "k" * 40
ENV = {"CLUSTER_PEER": "192.0.2.12", "CLUSTER_KEY": KEY, "CLUSTER_VIP": "192.0.2.100/24",
       "CLUSTER_PEER_IP": "192.0.2.12"}


def cfg(**extra):
    return cluster.load(8631, {**ENV, **extra})


# --- configuration -------------------------------------------------------------------------------

def test_cluster_off_without_settings_and_strict_when_partly_set():
    assert not cluster.load(8631, {}).enabled
    with pytest.raises(cluster.ClusterError):
        cluster.load(8631, {"CLUSTER_PEER": "192.0.2.12"})
    with pytest.raises(cluster.ClusterError):
        cfg(CLUSTER_KEY="short")
    with pytest.raises(cluster.ClusterError):
        cfg(CLUSTER_VIP="not-an-address")
    with pytest.raises(cluster.ClusterError):
        cfg(CLUSTER_ROLE="boss")
    with pytest.raises(cluster.ClusterError):
        cfg(CLUSTER_PEER="bad host; rm -rf")
    c = cfg(CLUSTER_PEER="druck2.firma.local:8700", CLUSTER_ROLE="secondary", CLUSTER_SYNC_INTERVAL="1")
    assert (c.peer_host, c.peer_port, c.role, c.vip, c.vip_cidr) == (
        "druck2.firma.local", 8700, "secondary", "192.0.2.100", "192.0.2.100/24")
    assert c.sync_interval == 5   # lower bound


def test_local_state_file(tmp_path):
    f = tmp_path / "state"
    assert cluster.local_state(str(f)) == ("starting", "")
    f.write_text("MASTER 1700000000\n")
    assert cluster.local_state(str(f)) == ("active", "1700000000")
    f.write_text("BACKUP 1\n")
    assert cluster.local_state(str(f))[0] == "standby"
    f.write_text("CONFLICT 4a:68:d7:66:75:ab\n")
    assert cluster.local_state(str(f)) == ("conflict", "4a:68:d7:66:75:ab")
    f.write_text("STARTING 1\n")
    assert cluster.local_state(str(f))[0] == "starting"


# --- signatures ----------------------------------------------------------------------------------

def _headers(c, path, now=1_800_000_000.0, key=None):
    h = cluster.sign_request(key or c.key, "GET", path, now)
    return {k.lower(): v for k, v in h.items()}


def test_signed_request_is_accepted_once_and_only_from_the_partner():
    c = cfg()
    nonces = cluster.NonceCache()
    now = 1_800_000_000.0
    h = _headers(c, "/api/cluster/status", now)
    assert cluster.verify_request(c, nonces, "192.0.2.12", "GET", "/api/cluster/status", h, now)
    with pytest.raises(cluster.ClusterError, match="repeated"):
        cluster.verify_request(c, nonces, "192.0.2.12", "GET", "/api/cluster/status", h, now)
    h = _headers(c, "/api/cluster/status", now)
    with pytest.raises(cluster.ClusterError, match="partner"):
        cluster.verify_request(c, nonces, "192.0.2.66", "GET", "/api/cluster/status", h, now)
    with pytest.raises(cluster.ClusterError, match="signature"):   # signed for another path
        cluster.verify_request(c, nonces, "192.0.2.12", "GET", "/api/cluster/snapshot", h, now)
    with pytest.raises(cluster.ClusterError, match="old"):
        cluster.verify_request(c, nonces, "192.0.2.12", "GET", "/api/cluster/status",
                               _headers(c, "/api/cluster/status", now - 600), now)
    with pytest.raises(cluster.ClusterError, match="signature"):
        cluster.verify_request(c, nonces, "192.0.2.12", "GET", "/api/cluster/status",
                               _headers(c, "/api/cluster/status", now, key=b"x" * 40), now)
    with pytest.raises(cluster.ClusterError, match="missing"):
        cluster.verify_request(c, nonces, "192.0.2.12", "GET", "/api/cluster/status", {}, now)


def test_requests_refused_when_partner_address_unknown():
    c = cluster.load(8631, {**ENV, "CLUSTER_PEER": "druck2.firma.local", "CLUSTER_PEER_IP": ""})
    with pytest.raises(cluster.ClusterError, match="partner"):
        cluster.verify_request(c, cluster.NonceCache(), "", "GET", "/x", _headers(c, "/x"), 1_800_000_000.0)


def test_response_signature_depends_on_key_nonce_and_body():
    a = cluster.sign_response(b"k" * 40, "n" * 32, b'{"a":1}')
    assert a == cluster.sign_response(b"k" * 40, "n" * 32, b'{"a":1}')
    assert a != cluster.sign_response(b"k" * 40, "n" * 32, b'{"a":2}')
    assert a != cluster.sign_response(b"k" * 40, "m" * 32, b'{"a":1}')
    assert a != cluster.sign_response(b"j" * 40, "n" * 32, b'{"a":1}')


# --- who takes whose configuration ----------------------------------------------------------------

def test_standby_mirrors_the_active_partner():
    assert cluster.should_mirror("standby", 10.0, "active", 12.0)
    assert cluster.should_mirror("standby", 12.0, "active", 10.0)   # active wins, also after a split
    assert not cluster.should_mirror("standby", 12.0, "active", 12.0)
    assert not cluster.should_mirror("standby", 10.0, "standby", 12.0)
    assert not cluster.should_mirror("active", 10.0, "standby", 12.0)


def test_never_configured_server_never_overwrites_and_always_takes_over():
    # an empty partner (revision 0) never wipes a configured server, whatever its state
    assert not cluster.should_mirror("standby", 10.0, "active", 0.0)
    # an empty server takes the partner's configuration even while it is active
    assert cluster.should_mirror("active", 0.0, "standby", 10.0)
    assert cluster.should_mirror("starting", 0.0, "fault", 10.0)


# --- web interface --------------------------------------------------------------------------------

@pytest.fixture()
def app_main(tmp_path, monkeypatch):
    from app import main
    from app.db import Database
    monkeypatch.setattr(main, "DB", Database(str(tmp_path / "t.db")))
    return main


def test_changes_only_on_the_active_server(app_main, monkeypatch):
    main = app_main
    s = SimpleNamespace(username="admin")
    monkeypatch.setattr(main, "CLUSTER", cluster.ClusterConfig())
    assert main.writable(s) is s                       # redundancy off: always
    monkeypatch.setattr(main, "CLUSTER", cfg())
    monkeypatch.setattr(cluster, "local_state", lambda *a: ("active", ""))
    assert main.writable(s) is s
    monkeypatch.setattr(cluster, "local_state", lambda *a: ("standby", ""))
    with pytest.raises(AppError) as e:
        main.writable(s)
    assert (e.value.key, e.value.status) == ("cluster_standby", 409)
    assert "192.0.2.100" in e.value.text("de")
    for state in ("starting", "fault", "conflict"):
        monkeypatch.setattr(cluster, "local_state", lambda *a, st=state: (st, ""))
        with pytest.raises(AppError) as e:
            main.writable(s)
        assert e.value.key == "cluster_not_ready"


def test_clients_print_to_the_floating_address(app_main, monkeypatch):
    main = app_main
    req = SimpleNamespace(headers={"host": "192.0.2.11:8631"})
    monkeypatch.setattr(main, "CLUSTER", cluster.ClusterConfig())
    assert main.public_host(req) == "192.0.2.11"
    monkeypatch.setattr(main, "CLUSTER", cfg())
    assert main.public_host(req) == "192.0.2.100"
    main.DB.set_setting("public_host", "druck.firma.local")
    assert main.public_host(req) == "druck.firma.local"   # an explicit setting still wins


def test_revision_grows_with_every_change(app_main):
    main = app_main
    assert main.config_revision() == 0.0
    main.config_changed()
    first = main.config_revision()
    main.config_changed()
    assert main.config_revision() > first > 0


def test_peer_endpoints_need_signature_from_the_partner(app_main, monkeypatch):
    main = app_main
    monkeypatch.setattr(main, "CLUSTER", cfg())
    monkeypatch.setattr(main, "NONCES", cluster.NonceCache())
    path = "/api/cluster/status"
    good = SimpleNamespace(client=SimpleNamespace(host="192.0.2.12"),
                           headers=_headers(main.CLUSTER, path, __import__("time").time()))
    assert main._peer_request(good, path)
    stranger = SimpleNamespace(client=SimpleNamespace(host="192.0.2.99"),
                               headers=_headers(main.CLUSTER, path, __import__("time").time()))
    with pytest.raises(AppError) as e:
        main._peer_request(stranger, path)
    assert e.value.status == 403
    monkeypatch.setattr(main, "CLUSTER", cluster.ClusterConfig())
    with pytest.raises(AppError) as e:
        main._peer_request(good, path)
    assert e.value.status == 404


# --- mirroring ------------------------------------------------------------------------------------

class FakeCups:
    def __init__(self, printers):
        self.p = {p["name"]: p for p in printers}
        self.calls = []

    def printers(self):
        return [dict(p) for p in self.p.values()]

    def add(self, name, display, location, uri, driver, shared, defaults, ppd=""):
        self.calls.append(("add", name, uri, driver))
        self.p[name] = {"name": name, "display": display, "location": location, "device_uri": uri,
                        "shared": shared, "state": "idle", "accepting": True, "is_class": False}
        return []

    def delete(self, name):
        self.calls.append(("delete", name))
        del self.p[name]

    def set_device(self, name, uri):
        self.calls.append(("set_device", name, uri))
        self.p[name]["device_uri"] = uri

    def change_driver(self, name, driver, ppd, uri):
        self.calls.append(("change_driver", name, driver))

    def modify(self, name, display, location, shared, defaults):
        self.calls.append(("modify", name, display, location, shared))
        self.p[name].update(display=display, location=location, shared=shared)
        return []

    def options(self, name):
        return {"defaults": {}, "choices": {}}

    def action(self, name, action):
        self.calls.append(("action", name, action))
        changes = {"pause": ("state", "stopped"), "resume": ("state", "idle"),
                   "reject": ("accepting", False), "accept": ("accepting", True)}
        key, value = changes[action]
        self.p[name][key] = value


def _local(name, **kw):
    p = {"name": name, "display": name, "location": "", "device_uri": "socket://192.0.2.50:9100",
         "shared": True, "state": "idle", "accepting": True, "is_class": False}
    p.update(kw)
    return p


def _wanted(name, **kw):
    p = {"name": name, "display": name, "location": "", "device_uri": "socket://192.0.2.50:9100",
         "driver": "raw", "ppd": "", "model": "", "shared": True, "defaults": {}, "enabled": True,
         "accepting": True}
    p.update(kw)
    return p


def test_mirror_makes_the_configuration_equal(app_main, monkeypatch):
    main = app_main
    fake = FakeCups([_local("same"), _local("changed"), _local("gone")])
    monkeypatch.setattr(main, "CUPS", fake)
    for n in ("same", "changed", "gone"):
        main.DB.set_queue_meta(n, "raw", 1, "", "")
    main.DB.save_template(None, "Old", {"printers": ["gone"], "default": "", "remove_unlisted": False})
    main.DB.save_template(None, "Keep", {"printers": ["same"], "default": "", "remove_unlisted": False})
    snap = {"format": "spoolcenter-backup", "version": 1,
            "settings": {"public_host": "", "hide_job_names": False},
            "printers": [_wanted("same"),
                         _wanted("changed", display="Office", device_uri="socket://192.0.2.51:9100",
                                 enabled=False),
                         _wanted("new", display="Lab", device_uri="ipp://192.0.2.60:631/ipp/print",
                                 driver="everywhere")],
            "templates": [{"name": "Keep", "printers": ["same", "new"], "default": "new", "remove_unlisted": True},
                          {"name": "Fresh", "printers": ["new"], "default": "", "remove_unlisted": False}]}
    report = {r["name"]: r["action"] for r in main.mirror(snap)}
    assert report == {"gone": "deleted", "changed": "changed", "new": "created"}
    assert ("delete", "gone") in fake.calls
    assert ("set_device", "changed", "socket://192.0.2.51:9100") in fake.calls
    assert ("modify", "changed", "Office", "", True) in fake.calls
    assert ("action", "changed", "pause") in fake.calls
    assert ("add", "new", "ipp://192.0.2.60:631/ipp/print", "everywhere") in fake.calls
    assert not [c for c in fake.calls if c[1] == "same"]          # unchanged printer untouched
    assert main.DB.queue_meta("gone") is None and main.DB.queue_meta("new")["driver"] == "everywhere"
    t = {x["name"]: x for x in main.DB.templates()}
    assert set(t) == {"Keep", "Fresh"} and t["Keep"]["printers"] == ["same", "new"]
    assert main.DB.get_settings()["hide_job_names"] is False
    # a second round changes nothing
    fake.calls.clear()
    assert main.mirror(snap) == [] and fake.calls == []


def test_mirror_rejects_bad_data_and_keeps_going(app_main, monkeypatch):
    main = app_main
    fake = FakeCups([])
    monkeypatch.setattr(main, "CUPS", fake)
    with pytest.raises(AppError):
        main.mirror({"format": "something-else"})
    snap = {"format": "spoolcenter-backup", "version": 1, "settings": {}, "templates": [],
            "printers": [_wanted("bad", device_uri="file:///etc/passwd"),
                         _wanted("evil", driver="../../x"),
                         _wanted("ok")]}
    report = {r["name"]: r["action"] for r in main.mirror(snap)}
    assert report == {"bad": "error", "evil": "error", "ok": "created"}
    assert [c[1] for c in fake.calls if c[0] == "add"] == ["ok"]


def test_fingerprint_ignores_the_time_stamp_only():
    snap = {"format": "spoolcenter-backup", "created": "2026-01-01T00:00:00", "settings": {"a": 1},
            "printers": [{"name": "x"}], "templates": []}
    later = {**snap, "created": "2026-02-02T00:00:00"}
    assert cluster.fingerprint(snap) == cluster.fingerprint(later)
    assert cluster.fingerprint(snap) != cluster.fingerprint({**snap, "printers": []})


def test_standby_repairs_a_lost_configuration_but_not_endlessly():
    fp_a, fp_b = "a" * 64, "b" * 64
    now = 10_000.0
    # same revision, standby lost its printers (e.g. crash): repair
    assert cluster.should_heal("standby", "active", 5.0, fp_a, fp_b, "", 0.0, now)
    # equal configuration, or partner not active, or partner never configured: nothing to do
    assert not cluster.should_heal("standby", "active", 5.0, fp_a, fp_a, "", 0.0, now)
    assert not cluster.should_heal("standby", "standby", 5.0, fp_a, fp_b, "", 0.0, now)
    assert not cluster.should_heal("active", "active", 5.0, fp_a, fp_b, "", 0.0, now)
    assert not cluster.should_heal("standby", "active", 0.0, fp_a, fp_b, "", 0.0, now)
    assert not cluster.should_heal("standby", "active", 5.0, "garbage", fp_b, "", 0.0, now)
    # the same partner state was applied a moment ago (a value this server cannot take): wait
    assert not cluster.should_heal("standby", "active", 5.0, fp_a, fp_b, fp_a, now - 60, now)
    assert cluster.should_heal("standby", "active", 5.0, fp_a, fp_b, fp_a, now - cluster.HEAL_PAUSE - 1, now)
