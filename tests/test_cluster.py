"""Unit tests for the redundancy (no keepalived, no CUPS needed)."""

import json
import os
import re
import sys
import tempfile
import time
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("SPOOLCENTER_DATA", tempfile.mkdtemp(prefix="sc-test-"))

from app import cluster  # noqa: E402
from app.i18n import MESSAGES, AppError  # noqa: E402

KEY = bytes(range(32))


def cfg(**kw):
    base = dict(configured=True, role="primary", peer_ip="192.0.2.12", peer_port=8631, key=KEY,
                vip_cidr="192.0.2.100/24", name="spoolcenter", router_id=51)
    base.update(kw)
    return cluster.ClusterConfig(**base)


# --- the setting file -----------------------------------------------------------------------------

def test_setting_file_round_trip_and_strict_parsing():
    c = cfg(role="secondary", peer_port=8700, name="druck", router_id=7)
    back = cluster.parse_conf(cluster.render_conf(c), sync_interval=30)
    assert back == c
    assert back.enabled and not back.waiting and back.vip == "192.0.2.100"
    waiting = cluster.parse_conf(cluster.render_conf(cfg(peer_ip="")))
    assert waiting.configured and waiting.waiting and not waiting.enabled
    good = cluster.render_conf(c)
    for bad in (good.replace("ROLE=secondary", "ROLE=boss"),
                good.replace("PEER=192.0.2.12", "PEER="),                     # a standby needs its master
                good.replace("PEER=192.0.2.12", "PEER=druck1; rm -rf /"),
                good.replace(KEY.hex(), "abc"),
                good.replace("VIP=192.0.2.100/24", "VIP=192.0.2.100"),
                good.replace("VIP=192.0.2.100/24", "VIP=192.0.2.255/24"),     # broadcast
                good.replace("NAME=druck", "NAME=Druck Server"),
                good.replace("ROUTER_ID=7", "ROUTER_ID=0"),
                good.replace("PEER_PORT=8700", "PEER_PORT=x")):
        with pytest.raises(cluster.ClusterError):
            cluster.parse_conf(bad)


def test_conf_store_saves_privately_and_follows_changes(tmp_path):
    store = cluster.ConfStore(str(tmp_path / "cluster.conf"), sync_interval=7)
    assert not store.get().configured and store.get().sync_interval == 7
    store.save(cfg())
    assert store.get() == cfg(sync_interval=7)
    assert oct(os.stat(tmp_path / "cluster.conf").st_mode & 0o777) == "0o600"
    # confirmation for the entrypoint: the checksum of the file, removed with every change
    assert store.mark_ready() and not store.mark_ready()
    import hashlib
    digest = hashlib.sha256((tmp_path / "cluster.conf").read_bytes()).hexdigest()
    assert (tmp_path / "cluster.ready").read_text().strip() == digest
    store.save(cfg(peer_ip=""))
    assert not (tmp_path / "cluster.ready").exists() and store.get().waiting
    (tmp_path / "cluster.conf").write_text("garbage")
    os.utime(tmp_path / "cluster.conf", (1, 1))
    assert not store.get().configured                    # an invalid file counts as "not set up"
    store.save(None)
    assert not (tmp_path / "cluster.conf").exists() and not store.get().configured


def test_floating_address_and_name_checks():
    assert cluster.check_vip(" 192.0.2.100/24 ") == "192.0.2.100/24"
    for bad in ("192.0.2.100", "192.0.2.0/24", "127.0.0.5/8", "192.0.2.100/31", "x/24", "224.0.0.5/24"):
        with pytest.raises(cluster.ClusterError):
            cluster.check_vip(bad)
    assert cluster.check_name("") == "spoolcenter" and cluster.check_name("Druck-1") == "druck-1"
    with pytest.raises(cluster.ClusterError):
        cluster.check_name("-x")


def test_new_master_gets_random_key_and_router_id():
    a, b = cluster.new_master("192.0.2.100/24", "druck"), cluster.new_master("192.0.2.100/24", "druck")
    assert a.role == "primary" and a.waiting and len(a.key) == 32 and a.key != b.key
    assert 1 <= a.router_id <= 255


# --- pairing code ---------------------------------------------------------------------------------

def test_pairing_code_round_trip_and_validation():
    code = cluster.make_code(cfg(name="druck", router_id=9), 8700)
    assert code.startswith("SPC1-") and re.fullmatch(r"SPC1-[A-Za-z0-9_-]+", code)
    info = cluster.parse_code("  " + code[:20] + "\n" + code[20:] + " ")     # pasted with line break
    assert info == {"key": KEY, "vip_cidr": "192.0.2.100/24", "name": "druck", "router_id": 9, "port": 8700}
    for bad in ("", "SPC2-abc", "SPC1-!!!", "SPC1-" + "A" * 700,
                cluster.CODE_PREFIX + __import__("base64").urlsafe_b64encode(b'{"k":"00"}').decode()):
        with pytest.raises(cluster.ClusterError):
            cluster.parse_code(bad)


def test_master_address_input():
    assert cluster.split_address("192.0.2.11", 8631) == ("192.0.2.11", 8631)
    assert cluster.split_address("http://druck1.firma.local:8700/", 8631) == ("druck1.firma.local", 8700)
    for bad in ("", "druck1;ls", "192.0.2.11:99999", "a b"):
        with pytest.raises(cluster.ClusterError):
            cluster.split_address(bad, 8631)
    assert cluster.in_vip_net("192.0.2.11", "192.0.2.100/24")
    assert not cluster.in_vip_net("198.51.100.11", "192.0.2.100/24")


def test_local_state_file(tmp_path):
    f = tmp_path / "state"
    assert cluster.local_state(str(f)) == ("starting", "")
    f.write_text("MASTER 1700000000\n")
    assert cluster.local_state(str(f)) == ("active", "1700000000")
    f.write_text("BACKUP 1\n")
    assert cluster.local_state(str(f))[0] == "standby"
    f.write_text("CONFLICT 4a:68:d7:66:75:ab\n")
    assert cluster.local_state(str(f)) == ("conflict", "4a:68:d7:66:75:ab")
    for raw, state in (("STARTING 1", "starting"), ("NOCAP 1", "nocap"), ("OFF 1", "off")):
        f.write_text(raw)
        assert cluster.local_state(str(f))[0] == state


# --- signatures ----------------------------------------------------------------------------------

def _headers(path, now=1_800_000_000.0, key=KEY, method="GET", body=b""):
    h = cluster.sign_request(key, method, path, body, now)
    return {k.lower(): v for k, v in h.items()}


def test_signed_request_is_accepted_once_and_only_from_the_partner():
    nonces = cluster.NonceCache()
    now = 1_800_000_000.0
    p = "/api/cluster/status"

    def verify(ip, path, headers, method="GET", body=b"", allowed="192.0.2.12"):
        return cluster.verify_request(KEY, allowed, nonces, ip, method, path, headers, body, now)

    h = _headers(p, now)
    assert verify("192.0.2.12", p, h)
    with pytest.raises(cluster.ClusterError, match="replay"):
        verify("192.0.2.12", p, h)
    with pytest.raises(cluster.ClusterError, match="not_partner"):
        verify("192.0.2.66", p, _headers(p, now))
    with pytest.raises(cluster.ClusterError, match="not_partner"):       # no partner yet
        verify("192.0.2.12", p, _headers(p, now), allowed="")
    with pytest.raises(cluster.ClusterError, match="signature_wrong"):   # signed for another path
        verify("192.0.2.12", "/api/cluster/snapshot", _headers(p, now))
    with pytest.raises(cluster.ClusterError, match="clock"):
        verify("192.0.2.12", p, _headers(p, now - 600))
    with pytest.raises(cluster.ClusterError, match="signature_wrong"):
        verify("192.0.2.12", p, _headers(p, now, key=b"x" * 32))
    with pytest.raises(cluster.ClusterError, match="missing"):
        verify("192.0.2.12", p, {})
    # the body is signed too; the pairing request is accepted from any address (it needs the key)
    body = b'{"port":8631}'
    h = _headers("/api/cluster/pair", now, method="POST", body=body)
    with pytest.raises(cluster.ClusterError, match="signature_wrong"):
        verify("192.0.2.77", "/api/cluster/pair", dict(h), "POST", b'{"port":1}', allowed=None)
    assert verify("192.0.2.77", "/api/cluster/pair", h, "POST", body, allowed=None)


def test_response_signature_depends_on_key_nonce_and_body():
    a = cluster.sign_response(b"k" * 32, "n" * 32, b'{"a":1}')
    assert a == cluster.sign_response(b"k" * 32, "n" * 32, b'{"a":1}')
    assert a != cluster.sign_response(b"k" * 32, "n" * 32, b'{"a":2}')
    assert a != cluster.sign_response(b"k" * 32, "m" * 32, b'{"a":1}')
    assert a != cluster.sign_response(b"j" * 32, "n" * 32, b'{"a":1}')


def test_every_redundancy_message_is_translated():
    src = open(cluster.__file__, encoding="utf-8").read()
    keys = set(re.findall(r'ClusterError\("(cluster_[a-z_]+)"', src)) | set(cluster.PEER_REASONS)
    keys |= set(cluster.UNPAIRED_REASONS)
    main_src = open(os.path.join(os.path.dirname(cluster.__file__), "main.py"), encoding="utf-8").read()
    keys |= set(re.findall(r'AppError\("(cluster_[a-z_]+)"', main_src))
    assert keys and not sorted(k for k in keys if k not in MESSAGES)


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
    monkeypatch.setattr(main, "CLUSTER", cluster.ConfStore(str(tmp_path / "cluster.conf")))
    monkeypatch.setattr(main, "NONCES", cluster.NonceCache())
    main.SYNC.reset()
    return main


ADMIN = SimpleNamespace(username="admin")


def test_changes_only_on_the_active_server(app_main, monkeypatch):
    main = app_main
    assert main.writable(ADMIN) is ADMIN                       # redundancy off: always
    main.CLUSTER.save(cfg())
    monkeypatch.setattr(cluster, "local_state", lambda *a: ("active", ""))
    assert main.writable(ADMIN) is ADMIN
    monkeypatch.setattr(cluster, "local_state", lambda *a: ("standby", ""))
    with pytest.raises(AppError) as e:
        main.writable(ADMIN)
    assert (e.value.key, e.value.status) == ("cluster_standby", 409)
    assert "192.0.2.100" in e.value.text("de")
    for state in ("starting", "fault", "conflict", "nocap"):
        monkeypatch.setattr(cluster, "local_state", lambda *a, st=state: (st, ""))
        with pytest.raises(AppError) as e:
            main.writable(ADMIN)
        assert e.value.key == "cluster_not_ready"


def test_clients_print_to_the_floating_address(app_main):
    main = app_main
    req = SimpleNamespace(headers={"host": "192.0.2.11:8631"})
    assert main.public_host(req) == "192.0.2.11"
    main.CLUSTER.save(cfg(peer_ip=""))                          # also while the master waits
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


def test_make_master_checks_the_address_and_returns_a_code(app_main, monkeypatch):
    main = app_main
    monkeypatch.setattr(cluster, "own_ip_towards", lambda ip: "192.0.2.11")
    for vip, key in (("198.51.100.100/24", "cluster_vip_other_net"), ("192.0.2.11/24", "cluster_vip_own"),
                     ("192.0.2.100", "cluster_vip_invalid")):
        with pytest.raises(AppError) as e:
            main.cluster_make_master(main.ClusterMasterBody(vip=vip, name="druck"), ADMIN)
        assert e.value.key == key
    assert not main.CLUSTER.get().configured
    r = main.cluster_make_master(main.ClusterMasterBody(vip="192.0.2.100/24", name="druck"), ADMIN)
    info = cluster.parse_code(r["code"])
    c = main.CLUSTER.get()
    assert c.waiting and info["key"] == c.key and info["vip_cidr"] == "192.0.2.100/24" and info["name"] == "druck"
    assert main.config_revision() > 0          # the master's configuration is the one the standby takes
    with pytest.raises(AppError) as e:
        main.cluster_make_master(main.ClusterMasterBody(vip="192.0.2.100/24"), ADMIN)
    assert e.value.status == 409
    # a new code replaces the key (a standby paired with the old one is disconnected)
    r2 = main.cluster_new_code(ADMIN)
    assert cluster.parse_code(r2["code"])["key"] == main.CLUSTER.get().key != c.key


def test_join_pairs_with_the_master_and_takes_its_configuration(app_main, monkeypatch):
    main = app_main
    master = cfg(peer_ip="", router_id=9)
    code = cluster.make_code(master, 8631)
    monkeypatch.setattr(cluster, "own_ip_towards", lambda ip: "192.0.2.12")
    sent = []

    def fake_request(key, host, port, method, path, data=None, source_ip="", timeout=10.0):
        sent.append((key, host, port, method, path, data, source_ip))
        return {"ok": True}

    monkeypatch.setattr(cluster, "request", fake_request)
    main.config_changed()
    for address, key in (("192.0.2.12", "cluster_join_self"), ("192.0.2.100", "cluster_join_self"),
                         ("druck1;ls", "cluster_address_invalid")):
        with pytest.raises(AppError) as e:
            main.cluster_join(main.ClusterJoinBody(address=address, code=code), ADMIN)
        assert e.value.key == key
    with pytest.raises(AppError) as e:                    # the master must be in the same network
        main.cluster_join(main.ClusterJoinBody(address="198.51.100.11", code=code), ADMIN)
    assert e.value.key == "cluster_other_net" and not sent
    with pytest.raises(AppError) as e:
        main.cluster_join(main.ClusterJoinBody(address="192.0.2.11", code="SPC1-xyz"), ADMIN)
    assert e.value.key == "cluster_code_invalid"
    r = main.cluster_join(main.ClusterJoinBody(address="192.0.2.11:8700", code=code), ADMIN)
    assert len(sent) == 1 and cluster.PAIR_NONCE_RE.match(sent[0][5].pop("nonce"))
    assert sent == [(KEY, "192.0.2.11", 8700, "POST", "/api/cluster/pair", {"port": main.CFG.web_port,
                     "version": main.config.VERSION}, "192.0.2.12")]
    c = main.CLUSTER.get()   # a master before 0.11 answers without a value of its own: the code's key stays
    assert (c.role, c.peer_ip, c.peer_port, c.key, c.router_id) == ("secondary", "192.0.2.11", 8700, KEY, 9)
    assert r["configured"] and main.config_revision() == 0     # takes everything from the master


@pytest.mark.parametrize("detail,key", [("cluster_signature_wrong", "cluster_code_wrong"),
                                        ("404", "cluster_join_not_master")])
def test_join_explains_a_refusal(app_main, monkeypatch, detail, key):
    main = app_main
    monkeypatch.setattr(cluster, "own_ip_towards", lambda ip: "192.0.2.12")

    def refuse(*a, **kw):
        raise cluster.ClusterError("cluster_partner_unpaired", detail)

    monkeypatch.setattr(cluster, "request", refuse)
    with pytest.raises(AppError) as e:
        main.cluster_join(main.ClusterJoinBody(address="192.0.2.11", code=cluster.make_code(cfg(), 8631)), ADMIN)
    assert e.value.key == key and not main.CLUSTER.get().configured


def _peer_request(path, body=b"", ip="192.0.2.12", key=KEY, method="POST"):
    headers = _headers(path, time.time(), key=key, method=method, body=body)

    async def stream():
        for i in range(0, len(body), 1000):
            yield body[i:i + 1000]

    return SimpleNamespace(client=SimpleNamespace(host=ip), headers=headers, method=method, stream=stream)


def _run(coro):
    import asyncio
    return asyncio.run(coro)


def test_master_accepts_one_standby_with_the_key(app_main, monkeypatch):
    main = app_main
    main.CLUSTER.save(cfg(peer_ip=""))
    body = json.dumps({"port": 8700}).encode()
    # wrong key: refused with a reason the joining server can explain
    with pytest.raises(main.PeerRefused) as e:
        _run(main._peer_verify(_peer_request("/api/cluster/pair", body, key=b"x" * 32), "/api/cluster/pair", True))
    assert e.value.reason == "cluster_signature_wrong"
    # from another network: refused
    c, nonce, b = _run(main._peer_verify(_peer_request("/api/cluster/pair", body, ip="198.51.100.12"),
                                         "/api/cluster/pair", True))
    with pytest.raises(main.PeerRefused) as e:
        main._pair(c, nonce, b, "198.51.100.12")
    assert e.value.reason == "cluster_other_net"
    resp = main._pair(c, nonce, b, "192.0.2.12")
    assert resp.headers["x-cluster-signature"] == cluster.sign_response(KEY, nonce, resp.body)
    paired = main.CLUSTER.get()
    assert (paired.peer_ip, paired.peer_port) == ("192.0.2.12", 8700)
    with pytest.raises(main.PeerRefused) as e:          # a second standby with the same code
        main._pair(c, nonce, b, "192.0.2.13")
    assert e.value.reason == "cluster_already_paired"


def test_pairing_code_works_for_one_pairing_only(app_main):
    main = app_main
    main.CLUSTER.save(cfg(peer_ip=""))                       # master waiting, code key = KEY
    sn = cluster.new_pair_nonce()
    body = json.dumps({"port": 8700, "nonce": sn}).encode()

    def pair(ip="192.0.2.12", key=KEY, data=body):
        c, nonce, b = _run(main._peer_verify(_peer_request("/api/cluster/pair", data, ip=ip, key=key),
                                             "/api/cluster/pair", True))
        return main._pair(c, nonce, b, ip), nonce

    resp, nonce = pair()
    assert resp.headers["x-cluster-signature"] == cluster.sign_response(KEY, nonce, resp.body)  # signed with the code
    mn = json.loads(resp.body)["nonce"]
    session = cluster.session_key(KEY, sn, mn, "192.0.2.12")
    c = main.CLUSTER.get()
    assert c.key == session != KEY and c.pair_key == KEY and c.peer_ip == "192.0.2.12"
    # the standby lost the answer and asks again with the code: accepted, a new key
    resp2, _ = pair()
    assert main.CLUSTER.get().key == cluster.session_key(KEY, sn, json.loads(resp2.body)["nonce"], "192.0.2.12")
    with pytest.raises(main.PeerRefused) as e:               # the code from another server: refused
        pair(ip="192.0.2.13")
    assert e.value.reason == "cluster_already_paired"
    # the standby speaks with the new key: the code's key is gone for good
    p = "/api/cluster/status"
    _run(main._peer_verify(_peer_request(p, method="GET", key=main.CLUSTER.get().key), p))
    assert main.CLUSTER.get().pair_key == b""
    with pytest.raises(main.PeerRefused) as e:
        pair()
    assert e.value.reason == "cluster_signature_wrong"
    # the standby leaves: the master waits with a new key – neither the code nor the old key pairs anybody
    main._drop_partner(main.CLUSTER.get(), "left")
    waiting = main.CLUSTER.get()
    assert waiting.waiting and waiting.key not in (KEY, session)
    for key in (KEY, session):
        with pytest.raises(main.PeerRefused) as e:
            pair(ip="192.0.2.66", key=key)
        assert e.value.reason == "cluster_signature_wrong"


def test_confirming_the_pairing_keeps_cluster_conf_and_the_ready_mark(app_main):
    # The entrypoint restarts keepalived when cluster.conf changes and needs cluster.ready: forgetting the
    # code's key must touch neither (before, the confirmation removed cluster.ready right after pairing)
    main = app_main
    main.CLUSTER.save(cfg(peer_ip=""))
    body = json.dumps({"port": 8700, "nonce": cluster.new_pair_nonce()}).encode()
    c, nonce, b = _run(main._peer_verify(_peer_request("/api/cluster/pair", body), "/api/cluster/pair", True))
    main._pair(c, nonce, b, "192.0.2.12")
    with open(main.CLUSTER.path, "rb") as f:
        conf = f.read()
    assert os.path.exists(main.CLUSTER.ready_path) and main.CLUSTER.get().pair_key == KEY
    assert b"PAIR_KEY" not in conf and KEY.hex().encode() not in conf
    p = "/api/cluster/status"
    _run(main._peer_verify(_peer_request(p, method="GET", key=main.CLUSTER.get().key), p))
    with open(main.CLUSTER.path, "rb") as f:
        assert f.read() == conf
    assert os.path.exists(main.CLUSTER.ready_path) and main.CLUSTER.get().pair_key == b""


def test_same_standby_retrying_without_a_value_ends_on_the_codes_key(app_main):
    # paired with a value, then the standby (rolled back to an older version) asks again without one
    main = app_main
    main.CLUSTER.save(cfg(peer_ip=""))
    for data in ({"port": 8700, "nonce": cluster.new_pair_nonce()}, {"port": 8700}):
        body = json.dumps(data).encode()
        c, nonce, b = _run(main._peer_verify(_peer_request("/api/cluster/pair", body), "/api/cluster/pair", True))
        main._pair(c, nonce, b, "192.0.2.12")
    c = main.CLUSTER.get()
    assert c.key == KEY and c.pair_key == b""   # the key the older standby uses


def test_join_uses_the_key_derived_from_both_servers(app_main, monkeypatch):
    main = app_main
    code = cluster.make_code(cfg(peer_ip=""), 8631)
    monkeypatch.setattr(cluster, "own_ip_towards", lambda ip: "192.0.2.12")
    mn = cluster.new_pair_nonce()
    sent = []

    def fake_request(key, host, port, method, path, data=None, source_ip="", timeout=10.0):
        sent.append(data)
        return {"ok": True, "nonce": mn}
    monkeypatch.setattr(cluster, "request", fake_request)
    main.cluster_join(main.ClusterJoinBody(address="192.0.2.11", code=code), ADMIN)
    assert main.CLUSTER.get().key == cluster.session_key(KEY, sent[0]["nonce"], mn, "192.0.2.12")


def test_peer_requests_are_read_only_up_to_4_kib(app_main):
    main = app_main
    main.CLUSTER.save(cfg(peer_ip=""))
    with pytest.raises(main.PeerRefused) as e:
        _run(main._peer_verify(_peer_request("/api/cluster/pair", b"x" * 5000), "/api/cluster/pair", True))
    assert e.value.status == 413


def test_peer_endpoints_need_signature_from_the_partner(app_main):
    main = app_main
    p = "/api/cluster/status"
    with pytest.raises(AppError) as e:                   # not set up: does not exist
        _run(main._peer_verify(_peer_request(p, method="GET"), p))
    assert e.value.status == 404
    main.CLUSTER.save(cfg())
    assert _run(main._peer_verify(_peer_request(p, method="GET"), p))
    with pytest.raises(main.PeerRefused) as e:
        _run(main._peer_verify(_peer_request(p, method="GET", ip="192.0.2.99"), p))
    assert e.value.reason == "cluster_not_partner"


def test_leaving_partner_and_orphan_detection(app_main, monkeypatch):
    main = app_main
    main.CLUSTER.save(cfg())                                 # master with standby
    main._drop_partner(main.CLUSTER.get(), "left")           # the standby left: wait for a new one
    assert main.CLUSTER.get().waiting
    main.CLUSTER.save(cfg(role="secondary"))
    main._drop_partner(main.CLUSTER.get(), "left")           # the master is gone: this standby is on its own
    assert not main.CLUSTER.get().configured
    main.CLUSTER.save(cfg())
    main._drop_partner(cfg(key=b"z" * 32), "end")            # stale message (other key): ignored
    assert main.CLUSTER.get().enabled
    # the partner answers "not paired with you": no confirmation for the entrypoint
    monkeypatch.setattr(cluster, "fetch", lambda *a, **k: (_ for _ in ()).throw(
        cluster.ClusterError("cluster_partner_unpaired", "cluster_signature_wrong")))
    assert main.cluster_sync_once(main.CLUSTER.get()) is False
    assert not os.path.exists(main.CLUSTER.ready_path)
    # unreachable partner: confirmed (this server must be able to take over)
    monkeypatch.setattr(cluster, "fetch", lambda *a, **k: (_ for _ in ()).throw(
        cluster.ClusterError("cluster_unreachable", "timed out")))
    assert main.cluster_sync_once(main.CLUSTER.get()) is True
    assert os.path.exists(main.CLUSTER.ready_path)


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


def test_mirror_takes_the_ad_groups_and_the_outside_choice(app_main, monkeypatch):
    main = app_main
    fake = FakeCups([_local("lab")])
    monkeypatch.setattr(main, "CUPS", fake)
    main.DB.set_queue_meta("lab", "raw", 1, "", "")
    snap = {"format": "spoolcenter-backup", "version": 1, "settings": {},
            "printers": [_wanted("lab", groups=["GG-Labor", "bad\\name", "gg-labor"]), _wanted("new", groups=["GG-Chef"])],
            "templates": [{"name": "Lab", "printers": ["lab"], "default": "", "remove_unlisted": False,
                           "outside_all": True}]}
    report = {r["name"]: r["action"] for r in main.mirror(snap)}
    assert report == {"lab": "changed", "new": "created"}
    assert main.DB.queue_groups("lab") == ["GG-Labor"]          # invalid and double names left out
    assert main.DB.queue_groups("new") == ["GG-Chef"]
    assert {t["name"]: t for t in main.DB.templates()}["Lab"]["outside_all"] is True
    assert main.mirror(snap) == []                               # a second round changes nothing
    # a master of an older version sends no groups: the printers are for all computers again
    for p in snap["printers"]:
        p.pop("groups")
    assert {r["name"]: r["action"] for r in main.mirror(snap)} == {"lab": "changed", "new": "changed"}
    assert main.DB.queue_groups("lab") == [] and main.DB.queue_groups("new") == []


def test_mirror_takes_the_ad_settings_with_the_sealed_password(app_main, monkeypatch):
    main = app_main
    monkeypatch.setattr(main, "CUPS", FakeCups([]))
    key = b"p" * 32
    ad = {"hosts": ["dc1.firma.local"], "mode": "kerberos", "domain": "firma.local", "base_dn": "DC=firma,DC=local",
          "verify": True, "admin_group": "Druck-Admins", "bind_user": "svc", "rev": 3, "bind_password_set": True,
          "ca_pem": "", "bind_password_sealed": cluster.seal(key, "Svc-Passw0rt!")}
    snap = {"format": "spoolcenter-backup", "version": 1, "settings": {}, "printers": [], "templates": [], "ad": ad}
    main.mirror(snap, key)
    got = main.DB.get_internal("ad")
    assert got["bind_password"] == "Svc-Passw0rt!" and got["mode"] == "kerberos" and got["rev"] == 3
    own = main.config_snapshot()["ad"]
    assert "bind_password" not in own and "Svc-Passw0rt" not in str(own) and own["bind_password_set"] is True
    # a master without AD settings (removed there): removed here too; an older master sends no "ad": kept
    main.mirror({**snap, "ad": None}, key)
    assert not main.DB.get_internal("ad").get("hosts")
    main.mirror({**snap, "ad": ad}, key)
    main.mirror({k: v for k, v in snap.items() if k != "ad"}, key)
    assert main.DB.get_internal("ad").get("hosts") == ["dc1.firma.local"]
