"""Just enough SNMP to ask a printer who it is (model, name, location) and how it is (counter, supplies). Read only.

Asked are only devices that already have a printing port open. SNMP v2c gets everything in one packet;
old print servers only know v1, where one unknown value spoils the whole answer - so one value each.
SNMP v3 (RFC 3414) signs and, if wanted, encrypts; its cryptography comes from the "cryptography" package.

Credentials are dicts: {"community": "public"} or {"user", "auth", "auth_password", "priv", "priv_password"}.
"""

from __future__ import annotations

import functools
import hashlib
import hmac
import secrets
import socket
import threading
import time
from typing import Any

DEVICE_TYPE = "1.3.6.1.2.1.25.3.2.1.2.1"      # HOST-RESOURCES-MIB: what kind of device
DEVICE_DESCR = "1.3.6.1.2.1.25.3.2.1.3.1"     # its model
MARKERS = "1.3.6.1.2.1.43.10.2.1.4.1.1"       # Printer-MIB: page counter - only printers have one
SYS_NAME = "1.3.6.1.2.1.1.5.0"
SYS_LOCATION = "1.3.6.1.2.1.1.6.0"
IS_PRINTER = "1.3.6.1.2.1.25.3.1.5"
OIDS = [DEVICE_TYPE, DEVICE_DESCR, MARKERS, SYS_NAME, SYS_LOCATION]
SERIAL = "1.3.6.1.2.1.43.5.1.1.17.1"
SUPPLY = "1.3.6.1.2.1.43.11.1.1.{col}.1.{i}"   # Printer-MIB, one row per cartridge, drum …
SUPPLY_COLUMNS = {"class": 4, "type": 5, "name": 6, "unit": 7, "max": 8, "level": 9}
SUPPLIES, SUPPLIES_V1 = 12, 4                  # rows asked for; v1 needs a packet for every value

_INT, _OCTETS, _NULL, _OID, _SEQ, _GET, _RESPONSE, _REPORT = 0x02, 0x04, 0x05, 0x06, 0x30, 0xA0, 0xA2, 0xA8

PUBLIC: list[dict[str, str]] = [{"community": "public"}]
_defaults: list[dict[str, str]] = PUBLIC
AUTH = {"md5": (hashlib.md5, 12), "sha1": (hashlib.sha1, 12), "sha256": (hashlib.sha256, 24), "sha512": (hashlib.sha512, 48)}
PRIV = ("aes", "des")


def use(credentials: list[dict[str, str]]) -> None:
    """The credentials for every device without its own; [] = SNMP is switched off."""
    global _defaults
    _defaults = list(credentials)
    _good.clear()


def _tlv(tag: int, body: bytes) -> bytes:
    n = len(body)
    if n < 128:
        return bytes([tag, n]) + body
    size = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([tag, 0x80 | len(size)]) + size + body


def _int(n: int) -> bytes:
    return _tlv(_INT, n.to_bytes(n.bit_length() // 8 + 1, "big"))


def _oid(text: str) -> bytes:
    parts = [int(x) for x in text.split(".")]
    out = bytearray([parts[0] * 40 + parts[1]])
    for p in parts[2:]:
        chunk = [p & 0x7F]
        while p := p >> 7:
            chunk.append(0x80 | (p & 0x7F))
        out += bytes(reversed(chunk))
    return _tlv(_OID, bytes(out))


def _read(data: bytes, pos: int) -> tuple[int, bytes, int]:
    """One element → (tag, content, position behind it); ValueError if it is cut off."""
    if pos + 2 > len(data):
        raise ValueError("short")
    tag, size = data[pos], data[pos + 1]
    pos += 2
    if size & 0x80:
        n = size & 0x7F
        if not 1 <= n <= 3 or pos + n > len(data):
            raise ValueError("length")
        size = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    if pos + size > len(data):
        raise ValueError("short")
    return tag, data[pos:pos + size], pos + size


def _decode_oid(body: bytes) -> str:
    if not body:
        return ""
    parts, n = [min(body[0] // 40, 2)], 0
    parts.append(body[0] - 40 * parts[0])
    for b in body[1:]:
        n = (n << 7) | (b & 0x7F)
        if not b & 0x80:
            parts.append(n)
            n = 0
    return ".".join(map(str, parts))


def _text(body: bytes) -> str:
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        text = body.decode("latin-1")
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:120]


def _get(oids: list[str], rid: int) -> bytes:
    binds = b"".join(_tlv(_SEQ, _oid(o) + _tlv(_NULL, b"")) for o in oids)
    return _tlv(_GET, _int(rid) + _int(0) + _int(0) + _tlv(_SEQ, binds))


def request(oids: list[str], version: int, rid: int, community: str = "public") -> bytes:
    """version as on the wire: 0 = v1, 1 = v2c."""
    return _tlv(_SEQ, _int(version) + _tlv(_OCTETS, community.encode("utf-8")) + _get(oids, rid))


def _values(pdu: bytes, rid: int) -> dict[str, str] | None:
    _, got, pos = _read(pdu, 0)
    if int.from_bytes(got, "big") != rid:
        return None
    _, status, pos = _read(pdu, pos)
    _, _, pos = _read(pdu, pos)
    if any(status):
        return {}
    _, binds, _ = _read(pdu, pos)
    out: dict[str, str] = {}
    pos = 0
    while pos < len(binds):
        _, bind, pos = _read(binds, pos)
        _, name, at = _read(bind, 0)
        tag, value, _ = _read(bind, at)
        if tag == _OCTETS:
            out[_decode_oid(name)] = _text(value)
        elif tag == _OID:
            out[_decode_oid(name)] = _decode_oid(value)
        elif tag == _INT:                               # signed: -2 and -3 have a meaning for supplies
            out[_decode_oid(name)] = str(int.from_bytes(value, "big", signed=True))
        elif tag in (0x41, 0x42, 0x46):                 # Counter32, Gauge32, Counter64
            out[_decode_oid(name)] = str(int.from_bytes(value, "big"))
    return out


def parse(data: bytes, rid: int) -> dict[str, str] | None:
    """Values of an answer; {} = answered with an error; None = not an answer to this question."""
    try:
        tag, msg, _ = _read(data, 0)
        if tag != _SEQ:
            return None
        _, _, pos = _read(msg, 0)
        _, _, pos = _read(msg, pos)
        tag, pdu, _ = _read(msg, pos)
        return _values(pdu, rid) if tag == _RESPONSE else None
    except ValueError:
        return None


def _collect(sock: socket.socket, waiting: dict[int, Any], timeout: float) -> list[tuple[Any, dict[str, str]]]:
    """Answers to the questions sent; ends early when all are there."""
    out = []
    end = time.monotonic() + timeout
    while waiting and (left := end - time.monotonic()) > 0:
        sock.settimeout(left)
        try:
            data = sock.recv(65535)
        except OSError:                          # includes the timeout: nothing (more) comes
            break
        for rid in list(waiting):
            got = parse(data, rid)
            if got is not None:
                out.append((waiting.pop(rid), got))
                break
    return out


def _socket(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((host, port))               # only answers of this device are accepted
    except OSError:
        sock.close()
        raise
    return sock


def _rid() -> int:
    return secrets.randbelow(0x7FFFFFFE) + 1


def _community(sock: socket.socket, version: int, communities: list[str], questions: list[list[str]],
               timeout: float) -> tuple[str, dict[str, str]] | None:
    """Which community answers (all are tried at once), and the values."""
    waiting: dict[int, Any] = {}
    for c in communities:
        rid = _rid()
        waiting[rid] = c
        sock.send(request([SYS_NAME] if len(communities) > 1 else questions[0], version, rid, c))
    if len(communities) > 1:
        # A wrong community is not answered: do not wait for the others once one is right
        end = time.monotonic() + timeout
        found = None
        while found is None and waiting and (left := end - time.monotonic()) > 0:
            sock.settimeout(left)
            try:
                data = sock.recv(65535)
            except OSError:
                break
            found = next((waiting[rid] for rid in waiting if parse(data, rid) is not None), None)
        return _community(sock, version, [found], questions, timeout) if found is not None else None
    for q in questions[1:]:
        rid = _rid()
        waiting[rid] = communities[0]
        sock.send(request(q, version, rid, communities[0]))
    values: dict[str, str] = {}
    answers = _collect(sock, waiting, timeout)
    for _, got in answers:
        values.update(got)
    return (communities[0], values) if answers else None


# --- SNMP v3 ---

@functools.lru_cache(maxsize=64)
def _key(auth: str, password: str, engine: bytes) -> bytes:
    """Password to key, bound to the device (RFC 3414, A.2)."""
    make = AUTH[auth][0]
    pw = password.encode("utf-8")
    ku = make((pw * (1048576 // len(pw) + 1))[:1048576]).digest()
    return make(ku + engine + ku).digest()


def _cipher(priv: str, key: bytes, boots: int, uptime: int, salt: bytes) -> Any:
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    if priv == "aes":
        iv = boots.to_bytes(4, "big") + uptime.to_bytes(4, "big") + salt
        try:
            from cryptography.hazmat.decrepit.ciphers.modes import CFB
        except ImportError:
            CFB = modes.CFB
        return Cipher(algorithms.AES(key[:16]), CFB(iv))
    iv = bytes(a ^ b for a, b in zip(key[8:16], salt))
    return Cipher(TripleDES(key[:8] * 3), modes.CBC(iv))       # three equal keys: plain DES


def _v3_message(user: dict[str, str], engine: bytes, boots: int, uptime: int, pdu: bytes, mid: int) -> bytes:
    name = user["user"].encode("utf-8") if engine else b""
    auth, priv = (user.get("auth") or "", user.get("priv") or "") if engine else ("", "")
    scoped = _tlv(_SEQ, _tlv(_OCTETS, engine) + _tlv(_OCTETS, b"") + pdu)
    salt = b""
    if priv:
        salt = secrets.token_bytes(8)
        if priv == "des":
            scoped += b"\0" * (-len(scoped) % 8)
        enc = _cipher(priv, _key(auth, user["priv_password"], engine), boots, uptime, salt).encryptor()
        scoped = _tlv(_OCTETS, enc.update(scoped) + enc.finalize())
    size = AUTH[auth][1] if auth else 0
    flags = bytes([0x04 | (1 if auth else 0) | (2 if priv else 0)])
    head = _int(3) + _tlv(_SEQ, _int(mid) + _int(65507) + _tlv(_OCTETS, flags) + _int(3))
    before = _tlv(_OCTETS, engine) + _int(boots) + _int(uptime) + _tlv(_OCTETS, name)
    params = _tlv(_SEQ, before + _tlv(_OCTETS, b"\0" * size) + _tlv(_OCTETS, salt))
    message = _tlv(_SEQ, head + _tlv(_OCTETS, params) + scoped)
    if not auth:
        return message
    mac = hmac.new(_key(auth, user["auth_password"], engine), message, AUTH[auth][0]).digest()[:size]
    at = len(message) - len(scoped) - len(_tlv(_OCTETS, salt)) - size
    return message[:at] + mac + message[at + size:]


def _v3_open(data: bytes, user: dict[str, str] | None, mid: int) -> tuple[int, bytes, bytes, int, int]:
    """(kind of answer, its content, engine, boots, time). Without a user only for the first contact; otherwise an
    answer that is not signed and encrypted as agreed raises ValueError."""
    tag, msg, _ = _read(data, 0)
    _, version, pos = _read(msg, 0)
    if tag != _SEQ or version != b"\x03":
        raise ValueError("version")
    _, head, pos = _read(msg, pos)
    _, got, at = _read(head, 0)
    _, _, at = _read(head, at)
    _, flags, _ = _read(head, at)
    if int.from_bytes(got, "big") != mid or len(flags) != 1:
        raise ValueError("other message")
    _, usm, pos = _read(msg, pos)
    _, params, _ = _read(usm, 0)
    _, engine, at = _read(params, 0)
    _, boots_raw, at = _read(params, at)
    _, time_raw, at = _read(params, at)
    _, name, at = _read(params, at)
    _, mac, at = _read(params, at)
    mac_end = len(data) - (len(msg) - pos) - (len(params) - at)
    _, salt, _ = _read(params, at)
    boots, uptime = int.from_bytes(boots_raw, "big"), int.from_bytes(time_raw, "big")
    if not 0 <= boots < 1 << 31 or not 0 <= uptime < 1 << 31 or len(engine) > 32:
        raise ValueError("engine")
    if user and user.get("auth"):
        make, size = AUTH[user["auth"]]
        zeroed = data[:mac_end - size] + b"\0" * size + data[mac_end:]
        want = hmac.new(_key(user["auth"], user["auth_password"], engine), zeroed, make).digest()[:size]
        if not flags[0] & 1 or len(mac) != size or not hmac.compare_digest(mac, want):
            raise ValueError("signature")
    tag, scoped, end = _read(msg, pos)
    if user and user.get("priv"):
        if not flags[0] & 2 or tag != _OCTETS or len(salt) != 8 or (user["priv"] == "des" and len(scoped) % 8):
            raise ValueError("not encrypted")
        dec = _cipher(user["priv"], _key(user["auth"], user["priv_password"], engine), boots, uptime, salt).decryptor()
        tag, scoped, _ = _read(dec.update(scoped) + dec.finalize(), 0)
    if tag != _SEQ:
        raise ValueError("content")
    _, _, at = _read(scoped, 0)
    _, _, at = _read(scoped, at)
    kind, pdu, _ = _read(scoped, at)
    return kind, pdu, engine, boots, uptime


def _v3_send(sock: socket.socket, message: bytes, user: dict[str, str] | None, mid: int,
             timeout: float) -> tuple[int, bytes, bytes, int, int] | None:
    sock.send(message)
    end = time.monotonic() + timeout
    while (left := end - time.monotonic()) > 0:
        sock.settimeout(left)
        try:
            data = sock.recv(65535)
        except OSError:
            return None
        try:
            return _v3_open(data, user, mid)
        except ValueError:
            # e.g. "unknown user" or "wrong password": such a report is not signed, so it is not an answer
            try:
                if user and _v3_open(data, None, mid)[0] == _REPORT:
                    return None
            except ValueError:
                pass
    return None


def _v3(sock: socket.socket, users: list[dict[str, str]], questions: list[list[str]],
        timeout: float) -> tuple[dict[str, str], dict[str, str]] | None:
    mid = _rid()
    first = _v3_send(sock, _v3_message({"user": ""}, b"", 0, 0, _get([], _rid()), mid), None, mid, timeout)
    if not first or first[0] != _REPORT or not 5 <= len(first[2]) <= 32:
        return None                              # no SNMP v3 here
    engine, boots, uptime, since = first[2], first[3], first[4], time.monotonic()
    for user in users:
        values: dict[str, str] | None = None
        for q in questions:
            for _ in range(2):                   # again after a signed report "clock differs"
                rid, mid = _rid(), _rid()
                now = uptime + int(time.monotonic() - since)
                got = _v3_send(sock, _v3_message(user, engine, boots, now, _get(q, rid), mid), user, mid, timeout)
                if got and got[0] == _REPORT and user.get("auth"):
                    boots, uptime, since = got[3], got[4], time.monotonic()
                    continue
                break
            if not got or got[0] != _RESPONSE or got[2] != engine:
                break
            try:
                part = _values(got[1], rid)
            except ValueError:
                part = None
            if part is not None:
                values = {**(values or {}), **part}
        if values is not None:
            return user, values
    return None


_good: dict[str, tuple[int, dict[str, str]]] = {}      # what a device answered to last time
_good_lock = threading.Lock()


def ask(host: str, oids: list[str], credentials: list[dict[str, str]] | None = None, timeout: float = 1.5,
        port: int = 161, v1: list[str] | None = None) -> dict[str, str] | None:
    """Values by OID; None without an answer. v1: fewer values for devices that know only SNMP v1."""
    creds = _defaults if credentials is None else credentials
    if not creds:
        return None
    many = [oids[i:i + 20] for i in range(0, len(oids), 20)]
    single = [[o] for o in (v1 or oids)]
    names = [c["community"] for c in creds if "community" in c]
    users = [c for c in creds if "user" in c]
    where = f"{host} {port}"
    with _good_lock:
        known = _good.get(where)
    if known and known[1] not in creds:
        known = None
    try:
        with _socket(host, port) as sock:
            tries: list[tuple[int, list[dict[str, str]]]] = [(known[0], [known[1]])] if known else []
            tries += [(1, [{"community": n} for n in names]), (3, users), (0, [{"community": n} for n in names])]
            for version, some in tries:
                if not some:
                    continue
                if version == 3:
                    got = _v3(sock, some, many, timeout)
                    cred, values = got if got else ({}, None)
                else:
                    hit = _community(sock, version, [c["community"] for c in some], many if version else single, timeout)
                    cred, values = ({"community": hit[0]}, hit[1]) if hit else ({}, None)
                if values:
                    with _good_lock:
                        if len(_good) > 5000:
                            _good.clear()
                        _good[where] = (version, cred)
                    return values
    except OSError:
        pass
    with _good_lock:
        _good.pop(where, None)
    return None


def identify(host: str, timeout: float = 1.5, port: int = 161,
             credentials: list[dict[str, str]] | None = None) -> dict[str, str | bool] | None:
    """{"printer", "model", "name", "location"} or None without an answer. "model" only for printers:
    a router with a print server would otherwise appear with the router's name."""
    values = ask(host, OIDS, credentials, timeout, port)
    if not values:
        return None
    printer = values.get(DEVICE_TYPE) == IS_PRINTER or MARKERS in values
    return {"printer": printer, "model": values.get(DEVICE_DESCR, "") if printer else "",
            "name": values.get(SYS_NAME, ""), "location": values.get(SYS_LOCATION, "")}


_TYPES = {"3": "toner", "4": "waste-toner", "5": "ink", "6": "ink-cartridge", "7": "ink-ribbon", "8": "waste-ink", "9": "opc",
          "10": "developer", "15": "fuser", "16": "corona-wire", "18": "cleaner-unit", "20": "transfer-unit", "21": "toner-cartridge"}
_COLOURS = [("black", "#000000"), ("schwarz", "#000000"), ("cyan", "#00FFFF"), ("magenta", "#FF00FF"), ("yellow", "#FFFF00"),
            ("gelb", "#FFFF00")]
_IMPRESSIONS, _PERCENT = "7", "19"


def _number(text: str | None) -> int | None:
    try:
        return int(text or "")
    except ValueError:
        return None


def details(host: str, credentials: list[dict[str, str]] | None = None, timeout: float = 1.5,
            port: int = 161) -> dict[str, Any] | None:
    """{"pages", "serial", "markers"} of a printer; None without an answer or if it is no printer. A marker has
    "pages" only if the device counts its supplies in pages."""
    def rows(n: int) -> list[str]:
        return [SUPPLY.format(col=c, i=i) for i in range(1, n + 1) for c in SUPPLY_COLUMNS.values()]
    base = [DEVICE_TYPE, MARKERS, SERIAL]
    v = ask(host, base + rows(SUPPLIES), credentials, timeout, port, v1=base + rows(SUPPLIES_V1))
    if not v or (v.get(DEVICE_TYPE) != IS_PRINTER and MARKERS not in v):
        return None
    markers = []
    for i in range(1, SUPPLIES + 1):
        row = {k: v.get(SUPPLY.format(col=c, i=i)) for k, c in SUPPLY_COLUMNS.items()}
        level, most = _number(row["level"]), _number(row["max"])
        if not row["name"] or level is None:
            continue
        if level == -3:
            percent = -3                                     # "there is some left"
        elif level < 0:
            percent = -1
        elif most and most > 0:
            percent = min(100, round(level * 100 / most))
        else:
            percent = level if row["unit"] == _PERCENT and level <= 100 else -1
        name = str(row["name"])[:80]
        kind = _TYPES.get(str(row["type"]), "other")
        filled = row["class"] == "4"                         # a container that fills up, e.g. waste toner
        marker: dict[str, Any] = {
            "name": name, "type": kind if not filled or "waste" in kind else "waste-" + kind,
            "color": next((c for word, c in _COLOURS if word in name.lower()), ""), "level": percent, "low": 10}
        if row["unit"] == _IMPRESSIONS and level >= 0 and not filled:
            marker["pages"] = level
        markers.append(marker)
    pages = _number(v.get(MARKERS))
    return {"pages": pages if pages is not None and pages >= 0 else None, "serial": v.get(SERIAL, "")[:60], "markers": markers}
