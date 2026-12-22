"""Small IPP client (RFC 8010/8011) without third-party libraries.

Used for two things:
  * querying printers on the network directly (model, trays, supply levels)
  * reading the local CUPS server through its Unix socket (queues, jobs)

Changes to CUPS deliberately go through the official command line tools
(lpadmin, cancel, lpmove), see cups.py.
"""

from __future__ import annotations

import http.client
import os
import pwd
import socket
import ssl
import struct
import threading
from dataclasses import dataclass, field
from typing import Any

# --- operations -----------------------------------------------------------
OP_PRINT_JOB = 0x0002
OP_GET_JOB_ATTRIBUTES = 0x0009
OP_GET_JOBS = 0x000A
OP_GET_PRINTER_ATTRIBUTES = 0x000B
CUPS_GET_PRINTERS = 0x4002

# --- group and value tags -----------------------------------------------
TAG_OPERATION = 0x01
TAG_JOB = 0x02
TAG_END = 0x03
TAG_PRINTER = 0x04
TAG_UNSUPPORTED_GROUP = 0x05

TAG_UNSUPPORTED = 0x10
TAG_UNKNOWN = 0x12
TAG_NOVALUE = 0x13
TAG_INTEGER = 0x21
TAG_BOOLEAN = 0x22
TAG_ENUM = 0x23
TAG_STRING = 0x30
TAG_DATE = 0x31
TAG_RESOLUTION = 0x32
TAG_RANGE = 0x33
TAG_BEGIN_COLLECTION = 0x34
TAG_TEXT_LANG = 0x35
TAG_NAME_LANG = 0x36
TAG_END_COLLECTION = 0x37
TAG_TEXT = 0x41
TAG_NAME = 0x42
TAG_KEYWORD = 0x44
TAG_URI = 0x45
TAG_URISCHEME = 0x46
TAG_CHARSET = 0x47
TAG_LANGUAGE = 0x48
TAG_MIMETYPE = 0x49
TAG_MEMBERNAME = 0x4A

_TEXTLIKE = {TAG_TEXT, TAG_NAME, TAG_KEYWORD, TAG_URI, TAG_URISCHEME,
             TAG_CHARSET, TAG_LANGUAGE, TAG_MIMETYPE, TAG_MEMBERNAME}

MAX_RESPONSE = 8 * 1024 * 1024  # 8 MiB is plenty for any attribute response


class IppError(Exception):
    """Connection, protocol or IPP status error."""


@dataclass
class IppResponse:
    status: int
    request_id: int
    groups: list[tuple[int, dict[str, Any]]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status < 0x0100  # successful-ok*

    def first(self, tag: int) -> dict[str, Any]:
        for gtag, attrs in self.groups:
            if gtag == tag:
                return attrs
        return {}

    def all(self, tag: int) -> list[dict[str, Any]]:
        return [attrs for gtag, attrs in self.groups if gtag == tag]


# --- encoding --------------------------------------------------------------

def _enc_value(tag: int, value: Any) -> bytes:
    if tag in (TAG_INTEGER, TAG_ENUM):
        return struct.pack(">i", int(value))
    if tag == TAG_BOOLEAN:
        return b"\x01" if value else b"\x00"
    if tag in _TEXTLIKE or tag == TAG_STRING:
        data = value if isinstance(value, bytes) else str(value).encode("utf-8")
        if len(data) > 32767:
            raise IppError("attribute value too long")
        return data
    raise IppError(f"cannot encode value tag 0x{tag:02x}")


def encode_request(op: int, request_id: int,
                   operation_attrs: list[tuple[int, str, Any]],
                   extra_groups: list[tuple[int, list[tuple[int, str, Any]]]] | None = None) -> bytes:
    """Builds an IPP 2.0 request. Values may be lists (multi-valued)."""
    out = bytearray(struct.pack(">BBHI", 2, 0, op, request_id))

    def write_group(gtag: int, attrs: list[tuple[int, str, Any]]) -> None:
        out.append(gtag)
        for vtag, name, value in attrs:
            values = value if isinstance(value, (list, tuple)) else [value]
            for i, v in enumerate(values):
                n = name.encode("ascii") if i == 0 else b""
                data = _enc_value(vtag, v)
                out.append(vtag)
                out.extend(struct.pack(">H", len(n)) + n)
                out.extend(struct.pack(">H", len(data)) + data)

    write_group(TAG_OPERATION, operation_attrs)
    for gtag, attrs in extra_groups or []:
        write_group(gtag, attrs)
    out.append(TAG_END)
    return bytes(out)


# --- decoding ------------------------------------------------------------

def _dec_value(tag: int, data: bytes) -> Any:
    if tag in (TAG_INTEGER, TAG_ENUM):
        if len(data) != 4:
            raise IppError("invalid integer length")
        return struct.unpack(">i", data)[0]
    if tag == TAG_BOOLEAN:
        return bool(data[:1] == b"\x01")
    if tag in _TEXTLIKE:
        return data.decode("utf-8", "replace")
    if tag in (TAG_TEXT_LANG, TAG_NAME_LANG):
        # 2 bytes language length, language, 2 bytes text length, text
        if len(data) < 4:
            return ""
        ll = struct.unpack(">H", data[:2])[0]
        rest = data[2 + ll:]
        if len(rest) < 2:
            raise IppError("invalid text with language")
        tl = struct.unpack(">H", rest[:2])[0]
        if 2 + tl > len(rest):
            raise IppError("invalid text with language")
        return rest[2:2 + tl].decode("utf-8", "replace")
    if tag == TAG_RANGE and len(data) == 8:
        return struct.unpack(">ii", data)
    if tag == TAG_RESOLUTION and len(data) == 9:
        x, y, u = struct.unpack(">iib", data)
        return (x, y, u)
    if tag == TAG_DATE and len(data) == 11:
        return data.hex()
    if tag in (TAG_NOVALUE, TAG_UNKNOWN, TAG_UNSUPPORTED):
        return None
    return data


class _Reader:
    def __init__(self, data: bytes):
        self.d = data
        self.p = 0

    def take(self, n: int) -> bytes:
        if self.p + n > len(self.d):
            raise IppError("response is truncated")
        b = self.d[self.p:self.p + n]
        self.p += n
        return b

    def u8(self) -> int:
        return self.take(1)[0]

    def u16(self) -> int:
        return struct.unpack(">H", self.take(2))[0]


def _read_collection(r: _Reader, depth: int) -> dict[str, Any]:
    if depth > 8:
        raise IppError("collection nested too deeply")
    result: dict[str, Any] = {}
    key: str | None = None
    while True:
        tag = r.u8()
        r.take(r.u16())  # names are always empty inside collections
        data = r.take(r.u16())
        if tag == TAG_END_COLLECTION:
            return result
        if tag == TAG_MEMBERNAME:
            key = data.decode("utf-8", "replace")
            continue
        if key is None:
            raise IppError("collection member without name")
        value = _read_collection(r, depth + 1) if tag == TAG_BEGIN_COLLECTION else _dec_value(tag, data)
        if key in result:
            if not isinstance(result[key], list):
                result[key] = [result[key]]
            result[key].append(value)
        else:
            result[key] = value


def decode_response(data: bytes) -> IppResponse:
    """Decodes a response; anything malformed raises IppError (never another exception)."""
    try:
        return _decode(data)
    except IppError:
        raise
    except (struct.error, IndexError, ValueError, TypeError, RecursionError) as exc:
        raise IppError(f"malformed response: {type(exc).__name__}") from exc


def _decode(data: bytes) -> IppResponse:
    r = _Reader(data)
    r.take(2)  # version
    status = r.u16()
    request_id = struct.unpack(">I", r.take(4))[0]
    resp = IppResponse(status, request_id)
    current: dict[str, Any] | None = None
    last: str | None = None
    while True:
        tag = r.u8()
        if tag == TAG_END:
            break
        if tag < 0x10:  # new attribute group
            current = {}
            resp.groups.append((tag, current))
            last = None
            continue
        if current is None:
            raise IppError("attribute outside a group")
        name = r.take(r.u16()).decode("utf-8", "replace")
        vlen = r.u16()
        if tag == TAG_BEGIN_COLLECTION:
            r.take(vlen)
            value: Any = _read_collection(r, 1)
        else:
            value = _dec_value(tag, r.take(vlen))
        if name:
            last = name
            current[name] = value
        elif last is not None:  # additional value of the same attribute
            prev = current[last]
            if isinstance(prev, list):
                prev.append(value)
            else:
                current[last] = [prev, value]
    return resp


def as_list(v: Any) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


# --- transport ----------------------------------------------------------------

class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._path)
        self.sock = s


def _insecure_tls_context() -> ssl.SSLContext:
    # Printers on a LAN almost always use self-signed certificates. This
    # connection is only used to READ device information; no credentials
    # are ever sent over it.
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _post(conn: http.client.HTTPConnection, path: str, body: bytes,
          headers: dict[str, str], deadline: float | None = None) -> tuple[int, bytes]:
    # The socket timeout only limits each single read: a device sending one byte a second (or
    # endless "100 Continue" lines) would keep the request open forever. The deadline closes
    # the connection when the whole request takes longer.
    timer = None
    fired = threading.Event()
    if deadline:
        def stop() -> None:
            fired.set()
            sock = conn.sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        timer = threading.Timer(deadline, stop)
        timer.daemon = True
        timer.start()
    try:
        conn.request("POST", path, body=body, headers={
            "Content-Type": "application/ipp",
            "Accept": "application/ipp",
            **headers,
        })
        resp = conn.getresponse()
        data = resp.read(MAX_RESPONSE + 1)
        if len(data) > MAX_RESPONSE:
            raise IppError("response too large")
        if fired.is_set():
            raise IppError("connection failed: timed out (too slow)")
        return resp.status, data
    except (OSError, http.client.HTTPException) as exc:
        if fired.is_set():
            raise IppError("connection failed: timed out (too slow)") from exc
        raise IppError(f"connection failed: {exc}") from exc
    finally:
        if timer:
            timer.cancel()
        conn.close()


_request_counter = 0


def _next_id() -> int:
    global _request_counter
    _request_counter = (_request_counter % 0x7FFFFFFF) + 1
    return _request_counter


def network_raw(host: str, port: int, path: str, tls: bool, op: int,
                attrs: list[tuple[int, str, Any]], timeout: float = 5.0) -> bytes:
    """IPP request to a device on the network; its answer as it came."""
    if tls:
        conn: http.client.HTTPConnection = http.client.HTTPSConnection(
            host, port, timeout=timeout, context=_insecure_tls_context())
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    body = encode_request(op, _next_id(), attrs)
    hosthdr = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    status, data = _post(conn, path, body, {"Host": hosthdr}, deadline=3 * timeout)
    if status == 426:
        raise IppError("TLS required")
    if status != 200:
        raise IppError(f"HTTP status {status}")
    return data


def network_request(host: str, port: int, path: str, tls: bool, op: int,
                    attrs: list[tuple[int, str, Any]], timeout: float = 5.0) -> IppResponse:
    return decode_response(network_raw(host, port, path, tls, op, attrs, timeout))


def local_request(socket_path: str, resource: str, op: int,
                  attrs: list[tuple[int, str, Any]],
                  extra_groups: list[tuple[int, list[tuple[int, str, Any]]]] | None = None,
                  timeout: float = 10.0) -> IppResponse:
    """IPP request to the local CUPS through its Unix socket.

    Over the local socket CUPS verifies the user itself (PeerCred, on by default – it must not be
    set in cups-files.conf: CUPS 2.4.10 refuses to start with it). As a member of the lpadmin group
    the web interface therefore also sees user names and job titles without any password stored
    anywhere.
    """
    conn = _UnixHTTPConnection(socket_path, timeout)
    body = encode_request(op, _next_id(), attrs, extra_groups)
    user = pwd.getpwuid(os.getuid()).pw_name
    status, data = _post(conn, resource, body, {
        "Host": "localhost",
        "Authorization": f"PeerCred {user}",
    })
    if status != 200:
        raise IppError(f"CUPS answered with HTTP status {status}")
    return decode_response(data)


def std_operation_attrs(printer_uri: str, user: str = "spoolcenter") -> list[tuple[int, str, Any]]:
    return [
        (TAG_CHARSET, "attributes-charset", "utf-8"),
        (TAG_LANGUAGE, "attributes-natural-language", "de"),
        (TAG_URI, "printer-uri", printer_uri),
        (TAG_NAME, "requesting-user-name", user),
    ]
