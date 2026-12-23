"""SNMP access and versions, page counters, and the e-mails about the printers."""

from __future__ import annotations

import json
import shutil
import smtplib
import socket
import subprocess
import time
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app import cluster, device, mailer, monitor, snmp
from app.db import Database
from app.i18n import AppError

V3 = {"user": "ops", "auth": "sha256", "auth_password": "auth-secret", "priv": "aes", "priv_password": "priv-secret"}


@pytest.fixture()
def db(tmp_path):
    yield Database(str(tmp_path / "t.db"))
    snmp.use(snmp.PUBLIC)


# --- SNMP ---

@pytest.mark.parametrize("auth", ["", "md5", "sha1", "sha256", "sha512"])
@pytest.mark.parametrize("priv", ["", "des", "aes"])
def test_v3_messages(auth, priv):
    if priv and not auth:
        return
    user, engine = {**V3, "auth": auth, "priv": priv}, b"\x80\x00\x01\x02\x03\x04\x05"
    pdu = snmp._get([snmp.SERIAL], 77)
    msg = snmp._v3_message(user, engine, 5, 1000, pdu, 4711)
    assert snmp._v3_open(msg, user, 4711) == (0xA0, pdu[2:], engine, 5, 1000)
    assert (b"\x06" in msg and snmp._oid(snmp.SERIAL) in msg) != bool(priv)          # encrypted means unreadable
    with pytest.raises(ValueError):
        snmp._v3_open(msg, user, 4712)                                               # the answer to another question
    if auth:
        with pytest.raises(ValueError):
            snmp._v3_open(msg, {**user, "auth_password": "wrong-secret"}, 4711)
        with pytest.raises(ValueError):
            snmp._v3_open(msg[:-1] + bytes([msg[-1] ^ 1]), user, 4711)               # changed on the way
        plain = snmp._v3_message({**user, "auth": "", "priv": ""}, engine, 5, 1000, pdu, 4711)
        with pytest.raises(ValueError):
            snmp._v3_open(plain, user, 4711)                                         # not signed at all


def test_key_from_rfc_3414():
    engine = bytes.fromhex("000000000000000000000002")
    assert snmp._key("md5", "maplesyrup", engine).hex() == "526f5eed9fcce26f8964c2930787d82b"
    assert snmp._key("sha1", "maplesyrup", engine).hex() == "6695febc9288e36282235fc7151f128497b38f3f"


@pytest.mark.skipif(not shutil.which("snmpd"), reason="needs net-snmp")
def test_against_net_snmp(tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    conf = tmp_path / "snmpd.conf"
    rows = {(4, 1): "integer 3", (5, 1): "integer 3", (6, 1): "octet_str \"Black Toner\"", (7, 1): "integer 7", (8, 1): "integer 20000",
            (9, 1): "integer 1800", (4, 2): "integer 4", (5, 2): "integer 4", (6, 2): "octet_str \"Waste Toner\"", (7, 2): "integer 19",
            (8, 2): "integer -2", (9, 2): "integer -3"}
    conf.write_text(f"agentaddress udp:127.0.0.1:{port}\nrocommunity own 127.0.0.1\n"
                    "createUser ops SHA-256 auth-secret AES priv-secret\nrouser ops priv\n"
                    f"override .{snmp.DEVICE_TYPE} object_id .{snmp.IS_PRINTER}\noverride .{snmp.MARKERS} counter 517234\n"
                    f"override .{snmp.SERIAL} octet_str \"508123\"\n" +
                    "".join(f"override .{snmp.SUPPLY.format(col=c, i=i)} {v}\n" for (c, i), v in rows.items()))
    proc = subprocess.Popen(["snmpd", "-f", "-C", "-c", str(conf), "-Lf", str(tmp_path / "log"), "-p", str(tmp_path / "pid")],
                            env={"SNMP_PERSISTENT_DIR": str(tmp_path), "PATH": "/usr/sbin:/usr/bin:/bin"})
    try:
        for _ in range(50):
            if snmp.details("127.0.0.1", [{"community": "own"}], 0.3, port):
                break
            time.sleep(0.1)
        want = {"pages": 517234, "serial": "508123", "markers": [
            {"name": "Black Toner", "type": "toner", "color": "#000000", "level": 9, "low": 10, "pages": 1800},
            {"name": "Waste Toner", "type": "waste-toner", "color": "", "level": -3, "low": 10}]}
        for creds in ([V3], [{"community": "public"}, {"community": "own"}], [{"community": "public"}, {**V3, "user": "no"}, V3]):
            snmp._good.clear()
            assert snmp.details("127.0.0.1", creds, 0.5, port) == want
        for creds in ([{**V3, "priv_password": "wrong-secret"}], [{**V3, "priv": ""}], []):
            snmp._good.clear()
            assert snmp.details("127.0.0.1", creds, 0.3, port) is None
    finally:
        proc.kill()
        proc.wait()


def test_access_settings(db):
    conf = monitor.load(db)
    assert conf["communities"] == ["public"] and monitor.access(conf, "q") is None
    data = monitor.clean({"communities": [" public ", "own", "own", ""], "users": [V3]}, conf)
    assert data["communities"] == ["public", "own"]
    monitor.store(db, {**conf, **data})
    assert snmp._defaults == [{"community": "public"}, {"community": "own"}, V3]
    conf = monitor.load(db)
    assert "secret" not in json.dumps(monitor.view(conf))
    kept = monitor.clean({"communities": [], "users": [{**V3, "auth_password": "", "priv_password": ""}]}, conf)
    assert kept["users"] == [V3]                                                     # empty = keep the stored passwords
    for bad, key in (({"communities": list("abcdef")}, "snmp_too_many"), ({"users": [{**V3, "auth_password": "short"}]}, "snmp_password_short"),
                     ({"users": [{**V3, "user": "new", "auth_password": ""}]}, "snmp_password_short"), ({"users": [V3, V3]}, "snmp_user_twice"),
                     ({"users": [{**V3, "auth": ""}]}, "snmp_priv_needs_auth"), ({"communities": ["a\nb"]}, "snmp_invalid")):
        with pytest.raises(AppError) as e:
            monitor.clean(bad, conf)
        assert e.value.key == key


def test_access_of_one_printer_follows_its_name(db):
    conf = monitor.load(db)
    conf["printers"] = {"a": monitor.clean_own({"mode": "community", "community": "x"}), "b": monitor.clean_own({"mode": "off"}),
                        "c": monitor.clean_own({"mode": "v3", "user": V3})}
    monitor.store(db, conf)
    assert [monitor.access(conf, n) for n in "abcd"] == [[{"community": "x"}], [], [V3], None]
    monitor.record(db, "a", {"pages": 5, "pages_from": "snmp"})
    db.set_queue_meta("a", "raw", 1)
    db.rename_queue("a", "z")
    db.delete_queue("b")
    assert set(monitor.load(db)["printers"]) == {"z", "c"} and db.one("SELECT name FROM pages")["name"] == "z"


# --- merging and counting ---

def test_ipp_counters():
    found = [{"name": "Black"}, {"name": "Waste"}]
    got = device.counters({"printer-impressions-completed": 42, "printer-device-id": "MFG:X;MDL:Y;SN:AB12;", "printer-supply": [
        b"type=toner;maxcapacity=2000;level=1500;class=supplyThatIsConsumed;unit=impressions;",
        b"type=wasteToner;level=10;class=receptacleThatIsFilled;unit=impressions;"]}, found)
    assert got == {"pages": 42, "pages_from": "ipp", "serial": "AB12"} and found == [{"name": "Black", "pages": 1500}, {"name": "Waste"}]
    assert device.counters({}, []) == {"serial": ""}


def test_merge():
    dev = {"reachable": True, "pages": 10, "pages_from": "ipp", "markers": [{"name": "Black Cartridge", "level": 50}]}
    more = {"pages": 900, "serial": "S1", "markers": [{"name": "Black Toner", "level": 51, "pages": 700}]}
    got = monitor.merge(dev, more)
    assert (got["pages"], got["pages_from"], got["serial"], got["markers"]) == (900, "snmp", "S1", [{"name": "Black Cartridge", "level": 50, "pages": 700}])
    assert monitor.merge({"reachable": True, "markers": []}, more)["markers"] == more["markers"]                  # port 9100
    far = {**more, "markers": [{"name": "Other", "level": 5, "pages": 1}]}
    assert "pages" not in monitor.merge(dev, far)["markers"][0]
    assert monitor.merge(dev, None)["pages"] == 10
    lost = got
    for _ in range(3):
        lost = monitor.merge(dev, None, lost)
        assert lost["pages"] == 900                                                 # a few lost packets change nothing
    assert monitor.merge(dev, None, lost)["pages"] == 10


def test_pages_of_the_last_days(db):
    day = date(2026, 12, 1)

    def at(offset, pages):
        dev = {"pages": pages, "pages_from": "snmp"}
        monitor.record(db, "q", dev, day + timedelta(days=offset))
        return monitor.lately(db, "q", dev, day + timedelta(days=offset))
    assert at(0, 1000) is None and at(0, 1010) is None
    assert at(1, 1050) == {"pages": 50, "days": 1} and at(20, 3000) == {"pages": 2000, "days": 20}
    assert at(40, 5000) == {"pages": 2000, "days": 20}                              # the printer was off in between
    assert at(41, 7) is None and at(43, 27) == {"pages": 20, "days": 2}             # another device
    assert monitor.lately(db, "q", {}) is None


# --- e-mail ---

def conf(**more):
    return mailer.clean({"host": "mail.example.com", "port": 587, "security": "starttls", "sender": "spool@example.com",
                         "recipients": ["ticket@example.com"], **more})


def printer(name="q", level=50, reasons=(), updated=100, **more):
    return {"name": name, "display": name.upper(), "location": "2nd <floor>", "model": "M", "lately": {"pages": 1234, "days": 30}, "device": {
        "reachable": True, "updated": updated, "reasons": list(reasons), "pages": 517234, "serial": "S1",
        "markers": [{"name": "Black", "type": "toner", "level": level, "pages": 900}, {"name": "Waste", "type": "waste-toner", "level": 1}], **more}}


@pytest.mark.parametrize("bad, key", [
    ({"host": "a b"}, "mail_host_invalid"), ({"sender": "x"}, "mail_address_invalid"), ({"recipients": []}, "mail_recipients"),
    ({"recipients": ["a@example.com\nBcc: x@example.com"]}, "mail_address_invalid"), ({"recipients": [f"u{i}@example.com" for i in range(11)]}, "mail_recipients"),
    ({"username": "u"}, "mail_password_missing"), ({"username": "u", "password": "p", "security": "none"}, "mail_password_plain"),
    ({"hour": 24}, "mail_invalid"), ({"port": 0}, "port_invalid")])
def test_mail_settings_are_checked(bad, key):
    with pytest.raises(AppError) as e:
        conf(**bad)
    assert e.value.key == key


def test_stored_password_goes_only_where_it_was_meant_for():
    old = conf(username="u", password="p")
    data = {k: v for k, v in old.items() if k != "password"}
    assert mailer.clean({**data, "recipients": ["other@example.com"]}, old)["password"] == "p"
    for change in ({"host": "evil.example.com"}, {"username": "v"}, {"verify": False}, {"security": "tls"}, {"port": 25}):
        with pytest.raises(AppError) as e:
            mailer.clean({**data, **change}, old)
        assert e.value.key == "mail_password_again"


def test_when_a_report_is_due():
    now = datetime(2026, 12, 23, 9, 30)                                              # a Wednesday
    assert mailer.slot(conf(), now) is None
    assert mailer.slot(conf(report="daily", hour=7), now) == datetime(2026, 12, 23, 7)
    assert mailer.slot(conf(report="daily", hour=10), now) == datetime(2026, 12, 22, 10)
    assert mailer.slot(conf(report="weekly", weekday=0), now) == datetime(2026, 12, 21, 7)
    assert mailer.slot(conf(report="weekly", weekday=2, hour=10), now) == datetime(2026, 12, 16, 10)
    assert mailer.slot(conf(report="monthly"), now) == datetime(2026, 12, 1, 7)
    assert mailer.slot(conf(report="monthly", hour=10), datetime(2027, 1, 1, 9)) == datetime(2026, 12, 1, 10)


def test_report():
    subject, text, page = mailer.report([printer(level=9), {"name": "x", "display": "X", "device": {"reachable": False}}], conf(lang="de"), "https://s/")
    assert "2 Drucker, 1 mit wenig Material, 1 mit Auffälligkeiten" in text and "517.234 Seiten insgesamt" in text
    assert "! Black: 9 %, etwa 900 Seiten" in text and "! Waste" not in text and "nicht erreichbar" in text
    assert "2nd &lt;floor&gt;" in page and "<floor>" not in page and "Druckerbericht" in subject


def test_low_supplies_are_told_once():
    c, waiting = conf(supplies=True), {}
    tell, still = mailer.news([printer(level=10)], c, {}, waiting)
    assert tell == {"q": {"supply:Black": "Black: 10 %, about 900 pages"}} and still == {}
    told = {"q": ["supply:Black"]}
    assert mailer.news([printer(level=5)], c, told, waiting) == ({}, told)
    assert mailer.news([printer(level=14)], c, told, waiting) == ({}, told)          # the level swings a little
    assert mailer.news([{**printer(), "device": {"reachable": False}}], c, told, waiting) == ({}, told)   # switched off
    assert mailer.news([printer(level=100)], c, told, waiting) == ({}, {})           # changed: from now on it counts again


def test_faults_must_last():
    c, waiting = conf(faults=True, lang="de"), {}
    jam = lambda at: [printer(level=1, reasons=["media-jam-error"], updated=at)]
    assert mailer.news(jam(100), c, {}, waiting)[0] == {} and mailer.news(jam(100), c, {}, waiting)[0] == {}
    assert mailer.news(jam(400), c, {}, waiting)[0] == {"q": {"fault:media-jam": "Papierstau"}}
    assert mailer.news([printer(updated=700)], c, {"q": ["fault:media-jam"]}, waiting) == ({}, {})
    assert mailer.news(jam(1000), c, {}, waiting)[0] == {}                           # a new one starts anew


class FakeServer:
    sent: list = []
    fail: Exception | None = None

    def __init__(self, *_a, **_k):
        if self.fail:
            raise self.fail

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def starttls(self, context):
        self.tls = True

    def login(self, *_a):
        assert self.tls

    def send_message(self, msg, sender, to):
        self.sent.append(msg)
        return {}


def test_mailer(db, monkeypatch):
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeServer)
    monkeypatch.setattr(FakeServer, "sent", [])
    active, printers = [True], [printer(level=5), printer("r", level=90)]
    m = mailer.Mailer(db, lambda: printers, lambda: active[0], lambda: "")
    m.tick()                                                                         # not set up: nothing happens
    c = conf(supplies=True, report="daily", hour=datetime.now().hour, username="u", password="p")
    db.set_internal(mailer.KEY, c)
    m.start(c)
    active[0] = False
    m.tick()
    assert not FakeServer.sent                                                       # the standby server is quiet
    active[0] = True
    m.tick()
    m.tick()
    assert [x["Subject"] for x in FakeServer.sent] == ["[Spool Center] Q: Black: 5 %, about 900 pages"]
    assert FakeServer.sent[0]["Auto-Submitted"] == "auto-generated"
    state = db.get_internal(mailer.STATE)
    db.set_internal(mailer.STATE, {**state, "slot": "2026-01-01T07:00:00"})          # a report is due
    m.tick()
    m.tick()
    assert len(FakeServer.sent) == 2 and "Printer report" in FakeServer.sent[1]["Subject"]
    # a failure is shown, tried again later, and nothing is lost
    printers[1] = printer("r", level=3)
    monkeypatch.setattr(FakeServer, "fail", ConnectionRefusedError("refused"))
    m.tick()
    assert "refused" in mailer.view(db)["error"] and "password" not in mailer.view(db)
    monkeypatch.setattr(FakeServer, "fail", None)
    m.tick()
    assert len(FakeServer.sent) == 2
    m._retry = 0
    m.tick()
    assert "R: Black" in FakeServer.sent[2]["Subject"] and not mailer.view(db)["error"]


def test_many_at_once_are_one_mail(db, monkeypatch):
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeServer)
    monkeypatch.setattr(FakeServer, "sent", [])
    db.set_internal(mailer.KEY, conf(supplies=True))
    m = mailer.Mailer(db, lambda: [printer(f"p{i}", level=1) for i in range(11)], lambda: True, lambda: "")
    m.tick()
    m.tick()
    assert [x["Subject"] for x in FakeServer.sent] == ["[Spool Center] Messages from 11 printers"]


def test_send_errors(monkeypatch):
    for exc, key in ((smtplib.SMTPAuthenticationError(535, b"no"), "mail_login"), (TimeoutError("timed out"), "mail_unreachable"),
                     (smtplib.SMTPNotSupportedError("STARTTLS"), "mail_tls"), (smtplib.SMTPRecipientsRefused({}), "mail_refused")):
        monkeypatch.setattr(mailer.smtplib, "SMTP", FakeServer)
        monkeypatch.setattr(FakeServer, "fail", exc)
        with pytest.raises(AppError) as e:
            mailer.send(conf(), "s", "t")
        assert e.value.key == key


# --- backup and redundancy ---

def test_secrets_in_backup_and_mirror(db, tmp_path, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "DB", db)
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(printers=lambda: [], drivers=lambda: []))
    monkeypatch.setattr(main, "CLUSTER", cluster.ConfStore(str(tmp_path / "cluster.conf")))
    monkeypatch.setattr(main, "MAILER", mailer.Mailer(db, lambda: [], lambda: True, lambda: ""))
    assert not {"mail", "snmp"} & set(main.config_snapshot())                       # untouched installations stay as they were
    before = cluster.fingerprint(main.config_snapshot())
    c = conf(username="u", password="mail-secret")
    db.set_internal(mailer.KEY, {**c, "rev": 5})
    monitor.store(db, {"communities": ["hidden-one"], "users": [V3], "printers": {}, "rev": 0})
    snap = main.config_snapshot()
    assert cluster.fingerprint(snap) != before
    assert not any(x in json.dumps(snap) for x in ("secret", "hidden-one")) and snap["mail"]["password_set"]
    key = b"k" * 32
    blob = cluster.seal(key, json.dumps({"snmp": db.get_internal("snmp"), "mail": db.get_internal("mail")}))
    want = db.get_internal("snmp"), db.get_internal("mail")
    db.execute("DELETE FROM internal")
    main._mirror_access(blob, b"x" * 32)                                             # not from the partner
    main._mirror_access(None, key)
    assert db.get_internal("mail") is None
    main._mirror_access(blob, key)
    assert (db.get_internal("snmp"), db.get_internal("mail")) == want and snmp._defaults[0] == {"community": "hidden-one"}
    assert cluster.fingerprint(main.config_snapshot()) == cluster.fingerprint(snap)
    db.execute("DELETE FROM internal")
    assert "again" in main._restore_mail(snap["mail"], "en")["message"]
    assert mailer.load(db)["recipients"] == ["ticket@example.com"] and mailer.load(db)["password"] == ""
    assert not main._restore_mail(snap["mail"], "en")["ok"]                          # what is here stays
