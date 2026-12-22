"""Just enough SNMP to ask a printer who it is: model, name and location (community "public", read only).

Asked are only devices that already have a printing port open. SNMP v2c gets everything in one packet;
old print servers only know v1, where one unknown value spoils the whole answer - so one value each.
"""

from __future__ import annotations

import secrets
import socket
import time

DEVICE_TYPE = "1.3.6.1.2.1.25.3.2.1.2.1"      # HOST-RESOURCES-MIB: what kind of device
DEVICE_DESCR = "1.3.6.1.2.1.25.3.2.1.3.1"     # its model
MARKERS = "1.3.6.1.2.1.43.10.2.1.4.1.1"       # Printer-MIB: page counter - only printers have one
SYS_NAME = "1.3.6.1.2.1.1.5.0"
SYS_LOCATION = "1.3.6.1.2.1.1.6.0"
IS_PRINTER = "1.3.6.1.2.1.25.3.1.5"
OIDS = [DEVICE_TYPE, DEVICE_DESCR, MARKERS, SYS_NAME, SYS_LOCATION]

_INT, _OCTETS, _NULL, _OID, _SEQ, _GET, _RESPONSE = 0x02, 0x04, 0x05, 0x06, 0x30, 0xA0, 0xA2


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


def request(oids: list[str], version: int, rid: int) -> bytes:
    """version as on the wire: 0 = v1, 1 = v2c."""
    binds = b"".join(_tlv(_SEQ, _oid(o) + _tlv(_NULL, b"")) for o in oids)
    pdu = _tlv(_GET, _int(rid) + _int(0) + _int(0) + _tlv(_SEQ, binds))
    return _tlv(_SEQ, _int(version) + _tlv(_OCTETS, b"public") + pdu)


def parse(data: bytes, rid: int) -> dict[str, str] | None:
    """Values of an answer; {} = answered with an error; None = not an answer to this question."""
    try:
        tag, msg, _ = _read(data, 0)
        if tag != _SEQ:
            return None
        _, _, pos = _read(msg, 0)
        _, _, pos = _read(msg, pos)
        tag, pdu, _ = _read(msg, pos)
        if tag != _RESPONSE:
            return None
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
            elif tag in (_INT, 0x41, 0x42, 0x46):       # INTEGER, Counter32, Gauge32, Counter64
                out[_decode_oid(name)] = str(int.from_bytes(value, "big"))
        return out
    except ValueError:
        return None


def _ask(sock: socket.socket, questions: list[list[str]], version: int, timeout: float) -> dict[str, str] | None:
    """Sends the questions and collects what comes back in time; None = no answer at all."""
    waiting = {}
    for oids in questions:
        rid = secrets.randbelow(0x7FFFFFFE) + 1
        waiting[rid] = True
        sock.send(request(oids, version, rid))
    out: dict[str, str] | None = None
    end = time.monotonic() + timeout
    while waiting and (left := end - time.monotonic()) > 0:
        sock.settimeout(left)
        data = sock.recv(8192)
        for rid in list(waiting):
            got = parse(data, rid)
            if got is not None:
                out = {**(out or {}), **got}
                del waiting[rid]
                break
    return out


def identify(host: str, timeout: float = 1.5, port: int = 161) -> dict[str, str | bool] | None:
    """{"printer", "model", "name", "location"} or None without an answer. "model" only for printers:
    a router with a print server would otherwise appear with the router's name."""
    values: dict[str, str] | None = None
    for version, questions in ((1, [OIDS]), (0, [[o] for o in OIDS])):
        try:
            family = socket.AF_INET6 if ":" in host else socket.AF_INET
            with socket.socket(family, socket.SOCK_DGRAM) as sock:
                sock.connect((host, port))       # only answers of this device are accepted
                values = _ask(sock, questions, version, timeout)
        except OSError:                          # includes the timeout: nothing (more) came
            values = None
        if values:
            break
    if not values:
        return None
    printer = values.get(DEVICE_TYPE) == IS_PRINTER or MARKERS in values
    return {"printer": printer, "model": values.get(DEVICE_DESCR, "") if printer else "",
            "name": values.get(SYS_NAME, ""), "location": values.get(SYS_LOCATION, "")}
