"""Looks for printers in the server's own network and in other networks (e.g. one only for printers).

Every address is only asked on the two ports Spool Center prints to: 631 (IPP) and 9100 (raw). Only a
device with one of them open is asked who it is - by IPP, otherwise by SNMP. Nothing is ever sent to
port 9100: a printer would print it. Private networks and the server's own ones only: searching
through foreign addresses on the internet is nobody's business.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import device, hostnames, snmp
from .i18n import AppError
from .tls import IP_TOOL

log = logging.getLogger("spoolcenter")

PORTS = (631, 9100)
MAX_ADDRESSES = 4096        # a /20
WORKERS = 64
TIMEOUT = 1.5
SHARED = ipaddress.ip_network("100.64.0.0/10")

Net = ipaddress.IPv4Network


def _ip(*args: str) -> str:
    try:
        return subprocess.run(["ip", *args], capture_output=True, text=True, timeout=5, check=False,
                              executable=IP_TOOL).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def parse_own(addrs: str, links: str) -> tuple[list[ipaddress.IPv4Interface], list[ipaddress.IPv4Interface]]:
    """("ip -4 -o addr", "ip -o link") → (all addresses of this server, those of real networks)."""
    names = set(re.findall(r"^\d+: ([^:@\s]+)", links, re.M))
    # "eth0@if12" is one end of a virtual cable: the inside of a container network, whose addresses are
    # not the office's. With the host network the bridge is visible too, then such a name is a real card.
    inside = set() if names & {"docker0", "podman0"} else set(re.findall(r"^\d+: ([^:@\s]+)@if\d+", links, re.M))
    every, real = [], []
    for name, text in re.findall(r"^\d+: (\S+)\s+inet ([0-9.]+/\d+)", addrs, re.M):
        iface = ipaddress.ip_interface(text)
        every.append(iface)
        if name not in inside and not re.match(r"docker|br-|veth|virbr|podman|cni|lxc|tun|wg", name) \
                and iface.network.prefixlen < 31:
            real.append(iface)
    return every, real


def own() -> tuple[list[ipaddress.IPv4Interface], list[ipaddress.IPv4Interface]]:
    return parse_own(_ip("-4", "-o", "addr", "show", "scope", "global"), _ip("-o", "link", "show"))


def suggested(printer_hosts: list[str]) -> list[str]:
    """Networks worth searching: the server's own ones and those in which printers are already set up."""
    nets: list[Net] = []
    around = [i.network if i.network.prefixlen >= 22 else ipaddress.ip_network(f"{i.ip}/24", strict=False)
              for i in own()[1]]
    for host in printer_hosts:
        try:
            ip = ipaddress.IPv4Address(host)
        except ValueError:
            continue
        if ip.is_private and not ip.is_loopback:
            around.append(ipaddress.ip_network(f"{ip}/24", strict=False))
    for net in around:
        if not any(net.subnet_of(n) for n in nets):
            nets.append(net)
    return [str(n) for n in nets[:8]]


def parse_targets(text: str, own_nets: list[Net]) -> list[str]:
    """ "192.168.20.0/24, 192.168.30.10-50, 10.0.0.7" → addresses, each once."""
    seen: dict[int, None] = {}
    for part in re.split(r"[\s,;]+", re.sub(r"\s*-\s*", "-", text.strip())):
        if not part:
            continue
        try:
            m = re.fullmatch(r"([0-9.]+)-([0-9.]+)", part)
            if m:
                first = ipaddress.IPv4Address(m.group(1))
                end = m.group(2) if "." in m.group(2) else str(first).rsplit(".", 1)[0] + "." + m.group(2)
                last = ipaddress.IPv4Address(end)
                if last < first:
                    raise ValueError
                lo, hi = int(first), int(last)
            else:
                # "192.168.20.0" without a size: the usual one
                net = ipaddress.IPv4Network(part if "/" in part or not part.endswith(".0") else part + "/24",
                                            strict=False)
                lo, hi = int(net.network_address), int(net.broadcast_address)
                if net.prefixlen < 31:
                    lo, hi = lo + 1, hi - 1
        except ValueError:
            raise AppError("search_net_invalid", net=part[:60]) from None
        if hi - lo + 1 + len(seen) > MAX_ADDRESSES:
            raise AppError("search_too_big", max=MAX_ADDRESSES)
        ends = [ipaddress.IPv4Address(lo), ipaddress.IPv4Address(hi)]
        if not (all(_private(a) for a in ends) and _same_block(*ends)) \
                and not any(ends[0] in n and ends[1] in n for n in own_nets):
            raise AppError("search_net_foreign", net=part[:60])
        seen.update(dict.fromkeys(range(lo, hi + 1)))
    if not seen:
        raise AppError("search_net_missing")
    return [str(ipaddress.IPv4Address(n)) for n in seen]


def _private(a: ipaddress.IPv4Address) -> bool:
    return (a.is_private or a in SHARED) and not (a.is_loopback or a.is_link_local or a.is_multicast
                                                  or a.is_unspecified or a.is_reserved)


def _same_block(a: ipaddress.IPv4Address, b: ipaddress.IPv4Address) -> bool:
    """Both ends private is not enough for a range across the borders of a private block."""
    return all(_private(ipaddress.IPv4Address(n)) for n in range(int(a), int(b) + 1, 256))


def _open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT):
            return True
    except OSError:
        return False


def look_at(host: str) -> dict[str, Any] | None:
    """What a device is, or None if it is no printer."""
    ports = [p for p in PORTS if _open(host, p)]
    if not ports:
        return None
    try:
        info = device.probe(host)
    except AppError:
        return None         # e.g. a computer with CUPS: port 631, but no printer behind it
    more = snmp.identify(host) or {}
    return {
        "host": host, "kind": info["kind"], "port": info["port"],
        "model": info["model"] or str(more.get("model") or ""),
        "location": info["location"] or str(more.get("location") or ""),
        "name": str(more.get("name") or ""),
        "driverless": info["driverless"], "color": info["color"], "duplex": info["duplex"],
        # port 9100 alone proves nothing: monitoring programs use it as well
        "sure": info["kind"] == "ipp" or bool(more.get("printer")),
    }


class Search:
    """One search at a time, in the background; the result stays until the next one."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.running = False
        self.networks = ""
        self.total = self.done = 0
        self.finished = 0.0
        self.stopped = False
        self.found: dict[str, dict[str, Any]] = {}
        self.names: dict[str, list[str]] = {}
        self.targets: frozenset[str] = frozenset()

    def start(self, networks: str, printers: list[str]) -> int:
        """printers: the addresses (or names) of those already set up; they are not searched again."""
        every, _ = own()
        targets = parse_targets(networks, [i.network for i in every])
        mine = {str(i.ip) for i in every}
        targets = [t for t in targets if t not in mine]
        with self._lock:
            if self.running:
                raise AppError("search_running", status=409)
            self.running, self.stopped = True, False
            self.networks, self.total, self.done, self.found = networks, len(targets), 0, {}
            self.targets = frozenset(targets)
            self._stop.clear()
        threading.Thread(target=self._run, args=(targets, printers), name="search", daemon=True).start()
        return len(targets)

    def stop(self) -> None:
        with self._lock:
            if self.running:
                self.stopped = True
                self._stop.set()

    def _addresses(self, host: str) -> list[str]:
        return self.names.get(host) or [host]

    def _one(self, host: str, skip: bool) -> None:
        if self._stop.is_set():
            return
        if skip:
            with self._lock:
                self.done += 1
            return
        hit = None
        try:
            hit = look_at(host)
            if hit:
                name = hostnames.resolve_many([host]).get(host) or ""
                hit["name"] = name if name and name != host else hit["name"]
        except Exception:           # one odd device must not end the search
            log.exception("Search: %s", host)
        with self._lock:
            self.done += 1
            if hit:
                self.found[host] = hit

    def _run(self, targets: list[str], printers: list[str]) -> None:
        begin = time.monotonic()
        try:
            for name in dict.fromkeys(printers):
                if ":" in name or not re.search(r"[A-Za-z]", name):
                    continue
                try:
                    self.names[name] = sorted({str(a[4][0]) for a in socket.getaddrinfo(name, None, socket.AF_INET)})
                except (OSError, UnicodeError):
                    self.names[name] = []
            known = {ip for p in printers for ip in self._addresses(p)}
            with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="search") as pool:
                list(pool.map(lambda t: self._one(t, t in known), targets))
        finally:
            with self._lock:
                self.running, self.finished = False, time.time()
            log.info("Search for printers: %d of %d addresses, %d found, %.0f s", self.done, self.total,
                     len(self.found), time.monotonic() - begin)

    def view(self, printers: list[str]) -> dict[str, Any]:
        """printers: as in start(), but now - what has been set up since then is no longer listed."""
        known = {ip for p in printers for ip in self._addresses(p)}
        with self._lock:
            out = {"running": self.running, "stopped": self.stopped, "networks": self.networks,
                   "total": self.total, "done": self.done, "finished": int(self.finished),
                   "known": len(known & self.targets)}
            found = [dict(f) for f in self.found.values() if f["host"] not in known]
        found.sort(key=lambda f: (not f["sure"], int(ipaddress.IPv4Address(f["host"]))))
        return {**out, "found": found}
