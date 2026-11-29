"""Turns the client addresses CUPS stores for jobs into readable host names.

CUPS writes the address of the client in job-originating-host-name, for
link-local IPv6 in its own form "[v1.fe80::1c45:...+eth0]". Macs and iPhones
usually print over exactly such addresses (Bonjour). Names are looked up with
the system resolver – DNS and, through nss-mdns in the image, Bonjour (.local)
for link-local addresses – with a short time limit and a cache, so the job
list never waits long.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait

_CUPS_V6 = re.compile(r"^\[v1\.([0-9A-Fa-f:.]+)(?:\+([A-Za-z0-9_.-]{1,32}))?\]$")
_TTL_OK = 3600
_TTL_FAIL = 600
_MAX_CACHE = 2048

_cache: dict[str, tuple[float, str]] = {}
_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="hostnames")


def normalize(raw: str) -> tuple[str, int]:
    """CUPS address → (plain address, IPv6 scope id). Non-addresses stay as they are."""
    raw = (raw or "").strip()
    m = _CUPS_V6.match(raw)
    if m:
        scope = 0
        if m.group(2):
            try:
                scope = socket.if_nametoindex(m.group(2))
            except OSError:
                scope = 0
        return m.group(1), scope
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    return raw, 0


def display_address(raw: str) -> str:
    """Readable form of the address: fe80::1%eth0 instead of [v1.fe80::1+eth0]."""
    m = _CUPS_V6.match((raw or "").strip())
    if m:
        return m.group(1) + (f"%{m.group(2)}" if m.group(2) else "")
    return raw


def _lookup(addr: str, scope: int) -> str:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        # already a name (e.g. "localhost", or CUPS with HostNameLookups)
        return addr if re.match(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$", addr) else ""
    if ip.is_loopback:
        return "localhost"
    try:
        if ip.version == 6:
            name, _ = socket.getnameinfo((addr, 0, 0, scope), socket.NI_NAMEREQD)
        else:
            name, _ = socket.getnameinfo((addr, 0), socket.NI_NAMEREQD)
    except (OSError, UnicodeError):
        return ""
    name = name.strip().rstrip(".")
    return name if re.match(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$", name) else ""


def _cached(key: str) -> str | None:
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
    return None


def _store(key: str, name: str) -> None:
    with _lock:
        if len(_cache) > _MAX_CACHE:
            _cache.clear()
        _cache[key] = (time.monotonic() + (_TTL_OK if name else _TTL_FAIL), name)


def resolve_many(raws: list[str], timeout: float = 2.0) -> dict[str, str]:
    """Raw CUPS host strings → host name ("" if unknown). Waits at most `timeout` seconds;
    lookups that take longer finish in the background and are used next time."""
    result: dict[str, str] = {}
    todo = {}
    for raw in set(r for r in raws if r):
        hit = _cached(raw)
        if hit is not None:
            result[raw] = hit
            continue
        addr, scope = normalize(raw)

        def job(raw=raw, addr=addr, scope=scope) -> None:
            _store(raw, _lookup(addr, scope))

        todo[raw] = _pool.submit(job)
    if todo:
        wait(list(todo.values()), timeout=timeout)
        for raw in todo:
            hit = _cached(raw)
            result[raw] = hit if hit is not None else ""
    return result
