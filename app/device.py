"""Query printers on the network directly: model, capabilities, supply levels."""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from typing import Any

from . import everywhere, ipp
from .i18n import AppError

log = logging.getLogger("spoolcenter")

HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?"
                     r"(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*$")
PATH_RE = re.compile(r"^/[A-Za-z0-9/._~-]{0,200}\Z")

IPP_PATHS = ["/ipp/print", "/ipp", "/ipp/printer", "/printers/lp1", "/"]

PRINTER_ATTRS = [
    "printer-make-and-model", "printer-info", "printer-location", "printer-name",
    "printer-state", "printer-state-reasons", "printer-state-message",
    "printer-uuid", "printer-firmware-string-version", "printer-more-info",
    "color-supported", "sides-supported", "sides-default",
    "print-color-mode-supported", "print-color-mode-default",
    "media-source-supported", "media-supported", "media-default",
    "document-format-supported", "ipp-versions-supported", "urf-supported",
    "marker-names", "marker-types", "marker-colors", "marker-levels",
    "marker-low-levels", "marker-high-levels",
]

MARKER_ATTRS = ["printer-make-and-model", "printer-state", "printer-state-reasons", "printer-state-message",
                "marker-names", "marker-types", "marker-colors", "marker-levels",
                "marker-low-levels", "marker-high-levels",
                "printer-impressions-completed", "printer-device-id", "printer-supply"]


class DeviceError(AppError):
    pass


def normalize_host(host: str) -> str:
    host = (host or "").strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if "%" in host:
        # IPv6 zone ("fe80::1%eth0") names an interface of this server: clients cannot use it, and
        # CUPS refuses it in a device address
        raise DeviceError("host_invalid")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    if not HOST_RE.fullmatch(host):
        raise DeviceError("host_invalid")
    return host.lower()


def _port_open(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_attributes(host: str, port: int, path: str, tls: bool, attrs: list[str],
                   timeout: float = 5.0) -> dict[str, Any]:
    scheme = "ipps" if tls else "ipp"
    hostpart = f"[{host}]" if ":" in host else host
    uri = f"{scheme}://{hostpart}:{port}{path}"
    op = ipp.std_operation_attrs(uri)
    op.append((ipp.TAG_KEYWORD, "requested-attributes", attrs))
    resp = ipp.network_request(host, port, path, tls, ipp.OP_GET_PRINTER_ATTRIBUTES, op, timeout)
    if not resp.ok:
        raise ipp.IppError(f"IPP status 0x{resp.status:04x}")
    pa = resp.first(ipp.TAG_PRINTER)
    if not pa:
        raise ipp.IppError("no printer attributes received")
    return pa


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def markers(pa: dict[str, Any]) -> list[dict[str, Any]]:
    names = ipp.as_list(pa.get("marker-names"))
    types = ipp.as_list(pa.get("marker-types"))
    colors = ipp.as_list(pa.get("marker-colors"))
    levels = ipp.as_list(pa.get("marker-levels"))
    lows = ipp.as_list(pa.get("marker-low-levels"))
    out = []
    for i, name in enumerate(names[:32]):
        level = levels[i] if i < len(levels) and _is_int(levels[i]) else -1
        level = level if -3 <= level <= 100 else -1
        color = colors[i] if i < len(colors) and isinstance(colors[i], str) else ""
        # marker-colors may be "#00FFFF", "#00FFFF#FF00FF" or "none"
        color = color if re.match(r"^#[0-9A-Fa-f]{6}", color) else ""
        out.append({
            "name": str(name)[:80],
            "type": str(types[i])[:40] if i < len(types) else "",
            "color": color[:7],
            "level": level,          # -1/-2 unknown, -3 "some remaining"
            "low": lows[i] if i < len(lows) and _is_int(lows[i]) and 0 <= lows[i] <= 100 else 10,
        })
    return out


def counters(pa: dict[str, Any], found: list[dict[str, Any]]) -> dict[str, Any]:
    """Page counter, serial number and supplies counted in pages, as far as the printer tells them over IPP."""
    out: dict[str, Any] = {}
    pages = pa.get("printer-impressions-completed")
    if _is_int(pages) and pages > 0:
        out["pages"], out["pages_from"] = pages, "ipp"
    m = re.search(r"(?:^|;)\s*(?:SN|SERN|SERIALNUMBER):\s*([^;]{3,60})", str(pa.get("printer-device-id") or ""), re.I)
    out["serial"] = "".join(c for c in m.group(1) if c.isprintable()).strip() if m else ""
    # printer-supply (PWG 5100.13): "type=toner;maxcapacity=20000;level=1800;class=supplyThatIsConsumed;unit=impressions;…"
    rows = [r.decode("utf-8", "replace") if isinstance(r, bytes) else str(r) for r in ipp.as_list(pa.get("printer-supply"))]
    if len(rows) == len(found):
        for row, marker in zip(rows, found):
            field = dict(x.strip().split("=", 1) for x in row.split(";") if "=" in x)
            if field.get("unit") == "impressions" and re.fullmatch(r"\d{1,9}", field.get("level", ""), re.ASCII) \
                    and "filled" not in field.get("class", "").lower():
                marker["pages"] = int(field["level"])
    return out


def state_text(pa: dict[str, Any]) -> dict[str, Any]:
    st = pa.get("printer-state")
    reasons = [r for r in ipp.as_list(pa.get("printer-state-reasons")) if isinstance(r, str) and r != "none"]
    return {
        "state": {3: "idle", 4: "processing", 5: "stopped"}.get(st, "unknown") if _is_int(st) else "unknown",
        "reasons": reasons[:20],
        "message": str(pa.get("printer-state-message") or "")[:200],
    }


def current_reasons(queue: dict[str, Any], dev: dict[str, Any] | None) -> list[str]:
    """What the queue reports, without what is over. CUPS learns the printer's condition only while printing and
    keeps it until the next job: "toner empty" would stay although the toner was changed long ago. An idle
    printer that was asked itself knows better; only what CUPS says about the queue itself still counts then."""
    reasons = list(queue.get("reasons") or [])
    asked = bool(dev and dev.get("reachable") and dev.get("state") != "unknown")    # port 9100 tells nothing
    if not asked or queue.get("state") == "processing" or queue.get("queued"):
        return reasons
    return [r for r in reasons if r.startswith(("cups-", "paused", "moving-to-paused", "hold-new-jobs"))]


def _summary(host: str, port: int, path: str, tls: bool, pa: dict[str, Any]) -> dict[str, Any]:
    formats = [f for f in ipp.as_list(pa.get("document-format-supported")) if isinstance(f, str)]
    versions = [v for v in ipp.as_list(pa.get("ipp-versions-supported")) if isinstance(v, str)]
    driverless = ("image/pwg-raster" in formats or "image/urf" in formats
                  or "application/pdf" in formats) and any(v >= "2.0" for v in versions)
    sides = [s for s in ipp.as_list(pa.get("sides-supported")) if isinstance(s, str)]
    media = [m for m in ipp.as_list(pa.get("media-supported")) if isinstance(m, str)]
    media = [m for m in media if not m.startswith("custom_")][:60]
    hostpart = f"[{host}]" if ":" in host else host
    model = str(pa.get("printer-make-and-model") or "").strip()
    return {
        "host": host,
        "port": port,
        "path": path,
        "tls": tls,
        "kind": "ipp",
        "uri": f"{'ipps' if tls else 'ipp'}://{hostpart}:{port}{path}",
        "model": model[:120],
        "info": str(pa.get("printer-info") or "")[:120],
        "location": str(pa.get("printer-location") or "")[:120],
        "firmware": str(ipp.as_list(pa.get("printer-firmware-string-version"))[0]
                        if pa.get("printer-firmware-string-version") else "")[:80],
        "driverless": bool(driverless),
        "color": bool(pa.get("color-supported")),
        "duplex": any(s.startswith("two-sided") for s in sides),
        "sides": sides,
        "color_modes": [c for c in ipp.as_list(pa.get("print-color-mode-supported")) if isinstance(c, str)],
        "sources": [s for s in ipp.as_list(pa.get("media-source-supported")) if isinstance(s, str)][:30],
        "media": media,
        "media_default": str(pa.get("media-default") or ""),
        "formats": formats[:30],
        "markers": markers(pa),
        **state_text(pa),
    }


def split_host_port(text: str) -> tuple[str, int | None]:
    """ "192.168.1.5", "printer:8631" or "[fe80::1]:631" → (host, port)."""
    text = (text or "").strip()
    m = re.match(r"^\[([0-9A-Fa-f:.]+)\](?::(\d{1,5}))?$", text)
    if m:
        return m.group(1), int(m.group(2)) if m.group(2) else None
    if text.count(":") == 1:
        host, _, port = text.partition(":")
        if not port.isdigit() or not 1 <= int(port) <= 65535:
            raise DeviceError("port_invalid")
        return host, int(port)
    return text, None


RAW_PORTS = tuple(range(9100, 9110))   # JetDirect and print servers with several ports


def _raw_result(host: str, port: int) -> dict[str, Any]:
    hostpart = f"[{host}]" if ":" in host else host
    return {
        "host": host, "port": port, "path": "", "tls": False, "kind": "socket",
        "uri": f"socket://{hostpart}:{port}", "model": "", "info": "", "location": "",
        "firmware": "", "driverless": False, "color": False, "duplex": False,
        "sides": [], "color_modes": [], "sources": [], "media": [], "media_default": "",
        "formats": [], "markers": [], "state": "unknown", "reasons": [], "message": "",
    }


def probe(host: str, port: int | None = None) -> dict[str, Any]:
    """Finds out how a printer can be reached and reads its data.

    Nothing is ever sent to a raw port: a raw printer prints every byte it gets (an IPP request
    on such a port comes out as a page of garbage).
    """
    if port is None:
        host, port = split_host_port(host)
    host = normalize_host(host)
    try:
        socket.getaddrinfo(host, None)
    except (OSError, UnicodeError) as exc:
        raise DeviceError("probe_name_unknown", host=host) from exc
    errors: list[str] = []
    # An explicit raw port (e.g. a router's print server on 9100) is not IPP
    if port in RAW_PORTS:
        if _port_open(host, port):
            return _raw_result(host, port)
        raise DeviceError("probe_port_closed", host=host, port=port)
    p = port or 631
    if not _port_open(host, p):
        if port:
            raise DeviceError("probe_port_closed", host=host, port=p)
    else:
        for tls in (False, True):
            timed_out = False
            for path in IPP_PATHS:
                try:
                    pa = get_attributes(host, p, path, tls, PRINTER_ATTRS, timeout=5)
                except ipp.IppError as exc:
                    msg = str(exc)
                    errors.append(msg)
                    if "timed out" in msg:
                        timed_out = True  # no IPP behind this port, stop waiting
                        break
                    if "TLS required" in msg:
                        break  # go straight to TLS
                    continue
                info = _summary(host, p, path, tls, pa)
                # accepting a driverless format is not all CUPS needs: ask it, so that what is offered
                # here also works when the queue is created
                if info["driverless"] and everywhere.can(host, p, path, tls) is False:
                    info["driverless"], info["incomplete"] = False, True
                return info
            if timed_out:
                break
        if port:
            log.info("Probe of %s:%s: no IPP (%s)", host, p, "; ".join(dict.fromkeys(errors))[:300])
            raise DeviceError("probe_no_ipp", host=host, port=p)
    # No IPP: is raw printing on port 9100 possible?
    if _port_open(host, 9100):
        return _raw_result(host, 9100)
    log.info("Probe of %s: neither IPP nor port 9100 (%s)", host, "; ".join(dict.fromkeys(errors))[:300])
    raise DeviceError("probe_failed")


def parse_device_uri(uri: str) -> tuple[str, str, int, str] | None:
    """ipp(s)://host:port/path → (scheme, host, port, path)."""
    m = re.match(r"^(ipps?)://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::(\d{1,5}))?(/[^?#]*)?$", uri or "")
    if not m:
        return None
    scheme, host, port, path = m.groups()
    host = host.strip("[]")
    return scheme, host, int(port or 631), path or "/"


def poll_markers(uri: str) -> dict[str, Any] | None:
    parsed = parse_device_uri(uri)
    if not parsed:
        return None
    scheme, host, port, path = parsed
    try:
        pa = get_attributes(host, port, path, scheme == "ipps", MARKER_ATTRS, timeout=4)
    except ipp.IppError:
        return {"reachable": False, "markers": [], "state": "unknown", "reasons": [], "message": ""}
    found = markers(pa)
    return {"reachable": True, "markers": found, **counters(pa, found),
            "model": str(pa.get("printer-make-and-model") or "")[:120], **state_text(pa)}


def poll_socket(uri: str) -> dict[str, Any] | None:
    m = re.match(r"^socket://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::(\d{1,5}))?/?$", uri or "")
    if not m:
        return None
    ok = _port_open(m.group(1).strip("[]"), int(m.group(2) or 9100), timeout=3)
    return {"reachable": ok, "markers": [], "model": "", "state": "unknown", "reasons": [], "message": ""}
