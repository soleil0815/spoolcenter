"""Searching networks for printers: which addresses, which ports, what is recognised – and SNMP."""

from __future__ import annotations

import ipaddress
import socket
import threading
import time

import pytest

from app import discover, snmp
from app.i18n import AppError

OWN = [ipaddress.ip_network("141.30.5.0/24")]      # a public network that belongs to the server


@pytest.mark.parametrize("text, n, first, last", [
    ("192.168.20.0/24", 254, "192.168.20.1", "192.168.20.254"),
    ("192.168.20.0", 254, "192.168.20.1", "192.168.20.254"),
    ("192.168.20.77/24", 254, "192.168.20.1", "192.168.20.254"),
    ("192.168.20.10-12", 3, "192.168.20.10", "192.168.20.12"),
    ("192.168.20.250 - 192.168.21.5", 12, "192.168.20.250", "192.168.21.5"),
    ("10.0.0.7", 1, "10.0.0.7", "10.0.0.7"),
    ("10.0.0.7, 10.0.0.7;10.0.0.6-8", 3, "10.0.0.7", "10.0.0.8"),
    ("172.16.0.0/20", 4094, "172.16.0.1", "172.16.15.254"),
    ("141.30.5.0/24", 254, "141.30.5.1", "141.30.5.254"),
])
def test_targets(text, n, first, last):
    got = discover.parse_targets(text, OWN)
    assert (len(got), got[0], got[-1]) == (n, first, last)


@pytest.mark.parametrize("text, key", [
    ("", "search_net_missing"), (" , ", "search_net_missing"), ("printer1", "search_net_invalid"),
    ("192.168.20.300", "search_net_invalid"), ("192.168.20.9-3", "search_net_invalid"),
    ("fd00::/64", "search_net_invalid"), ("192.168.20.0/24;rm", "search_net_invalid"),
    ("8.8.8.0/24", "search_net_foreign"), ("141.30.6.0/24", "search_net_foreign"),
    ("127.0.0.1", "search_net_foreign"), ("169.254.169.254", "search_net_foreign"),
    ("0.0.0.0/0", "search_too_big"), ("172.31.255.250-172.32.0.5", "search_net_foreign"),
    ("192.167.255.0-192.168.0.9", "search_net_foreign"),
    ("10.0.0.0/8", "search_too_big"), ("172.16.0.0/20, 10.0.0.1-9", "search_too_big"),
])
def test_refused_targets(text, key):
    with pytest.raises(AppError) as err:
        discover.parse_targets(text, OWN)
    assert err.value.key == key


ADDRS = """2: eth0    inet 192.168.20.5/24 brd 192.168.20.255 scope global eth0\\       valid_lft forever
3: docker0    inet 172.17.0.1/16 scope global docker0\\       valid_lft forever
4: br-ab12    inet 172.18.0.1/16 scope global br-ab12\\       valid_lft forever
"""


def test_own_networks(monkeypatch):
    every, real = discover.parse_own(ADDRS, "2: eth0: <UP>\n3: docker0: <UP>\n4: br-ab12: <UP>\n9: veth1@if8: <UP>\n")
    assert len(every) == 3 and [str(i.network) for i in real] == ["192.168.20.0/24"]
    # an LXC container's network card with the host network of Docker inside
    assert len(discover.parse_own(ADDRS, "2: eth0@if12: <UP>\n3: docker0: <UP>\n")[1]) == 1
    # without the host network: the container's own network is not worth searching
    inner = "2: eth0    inet 172.17.0.2/16 brd 172.17.255.255 scope global eth0\n"
    assert discover.parse_own(inner, "1: lo: <UP>\n2: eth0@if12: <UP>\n")[1] == []
    monkeypatch.setattr(discover, "own", lambda: ([], [ipaddress.ip_interface("10.1.2.3/16")]))
    assert discover.suggested(["192.168.20.9", "192.168.20.10", "printer.firma.local", "10.1.2.9"]) == \
        ["10.1.2.0/24", "192.168.20.0/24"]


# --- SNMP -------------------------------------------------------------------------------------

def answer(data: bytes, values: dict[str, tuple[int, bytes]], v1_only: bool = False) -> bytes | None:
    """A small SNMP agent: takes a request apart and answers it."""
    _, msg, _ = snmp._read(data, 0)
    _, version, pos = snmp._read(msg, 0)
    if v1_only and version != b"\0":
        return None
    _, community, pos = snmp._read(msg, pos)
    assert community == b"public"
    _, pdu, _ = snmp._read(msg, pos)
    _, rid, pos = snmp._read(pdu, 0)
    _, _, pos = snmp._read(pdu, pos)
    _, _, pos = snmp._read(pdu, pos)
    _, binds, _ = snmp._read(pdu, pos)
    out, pos, error = b"", 0, 0
    while pos < len(binds):
        _, bind, pos = snmp._read(binds, pos)
        _, name, _ = snmp._read(bind, 0)
        hit = values.get(snmp._decode_oid(name))
        if hit is None and version == b"\0":
            error = 2                                         # noSuchName spoils the whole answer
        tag, body = hit or (0x81, b"")
        out += snmp._tlv(0x30, snmp._tlv(6, name) + snmp._tlv(tag, body))
    pdu = snmp._tlv(0xA2, snmp._tlv(2, rid) + snmp._int(error) + snmp._int(error) + snmp._tlv(0x30, out))
    return snmp._tlv(0x30, snmp._tlv(2, version) + snmp._tlv(4, community) + pdu)


@pytest.fixture()
def agent():
    socks = []

    def start(values, v1_only=False, raw=None) -> int:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        socks.append(sock)

        def serve():
            while True:
                try:
                    data, peer = sock.recvfrom(4096)
                    out = raw if raw is not None else answer(data, values, v1_only)
                    if out is not None:
                        sock.sendto(out, peer)
                except OSError:
                    return
        threading.Thread(target=serve, daemon=True).start()
        return sock.getsockname()[1]
    yield start
    for s in socks:
        s.close()


PRINTER = {snmp.DEVICE_TYPE: (6, snmp._oid(snmp.IS_PRINTER)[2:]), snmp.DEVICE_DESCR: (4, b"hp LaserJet 1320 series\0"),
           snmp.SYS_LOCATION: (4, "Büro 2".encode())}


@pytest.mark.parametrize("v1_only", [False, True])
def test_snmp_printer(agent, v1_only):
    got = snmp.identify("127.0.0.1", 0.4, agent(PRINTER, v1_only))
    assert got == {"printer": True, "model": "hp LaserJet 1320 series", "name": "", "location": "Büro 2"}


def test_snmp_other_device_and_nonsense(agent):
    router = {snmp.DEVICE_DESCR: (4, b"Intel CPU"), snmp.SYS_NAME: (4, b"router")}
    assert snmp.identify("127.0.0.1", 0.4, agent(router)) == \
        {"printer": False, "model": "", "name": "router", "location": ""}
    for raw in (b"", b"\x30", b"\x30\x84\xff\xff\xff\xff", b"\xff" * 300, snmp.request(snmp.OIDS, 1, 5)):
        assert snmp.identify("127.0.0.1", 0.1, agent({}, raw=raw)) is None
    assert snmp.identify("127.0.0.1", 0.1, 1) is None                       # nobody there


def test_snmp_request_as_net_snmp_writes_it():
    # snmpget -v2c -c public HOST 1.3.6.1.2.1.1.5.0 with request id 1
    assert snmp.request([snmp.SYS_NAME], 1, 1).hex() == \
        "302602010104067075626c6963a019020101020100020100300e300c06082b060102010105000500"


# --- the search itself --------------------------------------------------------------------------

def wait(s: discover.Search) -> None:
    for _ in range(200):
        if not s.running:
            return
        time.sleep(0.02)
    raise AssertionError("search does not end")


def test_search_leaves_out_what_is_already_set_up(monkeypatch):
    asked: list[tuple[str, int]] = []
    ipp_printer = {"kind": "ipp", "port": 631, "model": "Kyocera TASKalfa", "location": "", "driverless": True,
                   "color": True, "duplex": True}
    raw = {**ipp_printer, "kind": "socket", "port": 9100, "model": "", "driverless": False, "color": False}
    devices = {"192.168.20.10": ({631, 9100}, ipp_printer), "192.168.20.11": ({9100}, raw),
               "192.168.20.12": ({9100}, raw), "192.168.20.13": ({631}, None), "192.168.20.14": ({631}, ipp_printer),
               "192.168.20.15": ({631}, ipp_printer)}

    def is_open(host, port):
        asked.append((host, port))
        return port in devices.get(host, ((), None))[0]

    def probe(host):
        info = devices[host][1]
        if info is None:
            raise AppError("probe_failed")
        return info
    monkeypatch.setattr(discover, "own", lambda: ([ipaddress.ip_interface("192.168.20.5/24")], []))
    monkeypatch.setattr(discover, "_open", is_open)
    monkeypatch.setattr(discover.device, "probe", probe)
    monkeypatch.setattr(discover.hostnames, "resolve_many", lambda hosts: {h: "" for h in hosts})
    monkeypatch.setattr(discover.snmp, "identify", lambda h: {"printer": True, "model": "HP 1320", "name": "np1",
                                                              "location": "Labor"} if h.endswith((".11", ".10")) else None)
    monkeypatch.setattr(discover.socket, "getaddrinfo", lambda *a: [(0, 0, 0, "", ("192.168.20.15", 0))])
    s = discover.Search()
    have = ["192.168.20.14", "drucker1.firma.local", "192.168.99.1"]        # by address, by name, elsewhere
    assert s.start("192.168.20.0/24", have) == 253                           # without the server itself
    wait(s)
    v = s.view(have)
    assert [(f["host"], f["model"], f["sure"]) for f in v["found"]] == [
        ("192.168.20.10", "Kyocera TASKalfa", True), ("192.168.20.11", "HP 1320", True), ("192.168.20.12", "", False)]
    assert v["found"][0]["location"] == "Labor" and v["done"] == v["total"] == 253 and v["known"] == 2
    assert {p for _, p in asked} == {631, 9100}                              # no other port, ever
    assert not {h for h, _ in asked} & {"192.168.20.14", "192.168.20.15", "192.168.20.5"}
    later = s.view([*have, "192.168.20.11"])                                 # set up meanwhile
    assert [f["host"] for f in later["found"]] == ["192.168.20.10", "192.168.20.12"] and later["known"] == 3


def test_one_search_at_a_time_and_stop(monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(discover, "own", lambda: ([], []))
    monkeypatch.setattr(discover, "_open", lambda h, p: gate.wait(5) and False)
    s = discover.Search()
    s.start("10.0.0.0/24", [])
    with pytest.raises(AppError) as err:
        s.start("10.0.1.0/24", [])
    assert err.value.key == "search_running" and err.value.status == 409
    s.stop()
    gate.set()
    wait(s)
    v = s.view([])
    assert v["stopped"] and v["done"] < v["total"] and v["networks"] == "10.0.0.0/24"
