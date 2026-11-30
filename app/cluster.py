"""Redundancy: two Spool Center servers share a floating address (keepalived/VRRP).

The active server (the one holding the floating address) is the only one where the configuration
can be changed. The standby server fetches the configuration from its partner and mirrors it.

Peer requests are signed with HMAC-SHA256 over a time stamp, a one-time value and the request
(CLUSTER_KEY, identical on both servers), accepted only from the partner's address and only within
a short time window; responses are signed the same way, so neither side acts on forged data.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

STATE_FILE = os.environ.get("CLUSTER_STATE_FILE", "/run/spoolcenter/cluster.state")
MAX_SKEW = 120            # seconds a signed request may be old (or ahead)
MAX_BODY = 8 * 1024 * 1024
NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$")
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")

# keepalived states (written by docker/cluster-notify.sh) -> what the interface shows
STATES = {"MASTER": "active", "BACKUP": "standby", "FAULT": "fault", "STOP": "stopped",
          "CONFLICT": "conflict"}


class ClusterError(Exception):
    pass


@dataclass(frozen=True)
class ClusterConfig:
    enabled: bool = False
    peer_host: str = ""
    peer_port: int = 8631
    peer_ip: str = ""
    own_ip: str = ""              # source address towards the partner (set by the entrypoint)
    key: bytes = b""
    vip: str = ""                 # address only, without prefix
    vip_cidr: str = ""
    role: str = "primary"
    name: str = "spoolcenter"
    sync_interval: int = 30

    @property
    def peer_display(self) -> str:
        return f"{self.peer_host}:{self.peer_port}"


def load(web_port: int, env: dict[str, str] | None = None) -> ClusterConfig:
    """Reads CLUSTER_* (checked once more by docker/entrypoint.sh before anything starts)."""
    e = os.environ if env is None else env
    peer = e.get("CLUSTER_PEER", "").strip()
    key = e.get("CLUSTER_KEY", "").strip()
    vip = e.get("CLUSTER_VIP", "").strip()
    if not (peer or key or vip):
        return ClusterConfig()
    if not (peer and key and vip):
        raise ClusterError("CLUSTER_PEER, CLUSTER_KEY and CLUSTER_VIP must be set together")
    if len(key) < 32:
        raise ClusterError("CLUSTER_KEY must be at least 32 characters long")
    host, port = peer, web_port
    m = re.match(r"^(.+):(\d{1,5})$", peer)
    if m:
        host, port = m.group(1), int(m.group(2))
    if not HOST_RE.match(host) or not 1 <= port <= 65535:
        raise ClusterError("CLUSTER_PEER must be a host name or IPv4 address, optionally with :port")
    try:
        iface = ipaddress.IPv4Interface(vip if "/" in vip else vip + "/24")
    except ValueError as exc:
        raise ClusterError("CLUSTER_VIP must be an IPv4 address with prefix, e.g. 192.168.0.250/24") from exc
    role = e.get("CLUSTER_ROLE", "primary").strip().lower() or "primary"
    if role not in ("primary", "secondary"):
        raise ClusterError("CLUSTER_ROLE must be primary or secondary")
    name = e.get("CLUSTER_NAME", "spoolcenter").strip().lower() or "spoolcenter"
    if not NAME_RE.match(name):
        raise ClusterError("CLUSTER_NAME: 1-40 characters a-z, 0-9 and -")
    try:
        interval = max(5, min(3600, int(e.get("CLUSTER_SYNC_INTERVAL", "30"))))
    except ValueError:
        interval = 30
    peer_ip = e.get("CLUSTER_PEER_IP", "").strip()   # resolved by the entrypoint
    if not peer_ip:
        try:
            peer_ip = str(ipaddress.IPv4Address(host))
        except ValueError:
            peer_ip = ""
    own_ip = e.get("CLUSTER_OWN_IP", "").strip()
    return ClusterConfig(True, host, port, peer_ip, own_ip, key.encode(), str(iface.ip), str(iface), role, name,
                         interval)


def local_state(path: str = STATE_FILE) -> tuple[str, str]:
    """(state, detail): active, standby, fault, conflict, stopped or starting."""
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read(200).split()
    except OSError:
        return "starting", ""
    if not raw:
        return "starting", ""
    return STATES.get(raw[0].upper(), "starting"), " ".join(raw[1:])[:120]


# --- signing ------------------------------------------------------------------------------------

def _mac(key: bytes, *parts: str | bytes) -> str:
    h = hmac.new(key, digestmod=hashlib.sha256)
    for p in parts:
        h.update(p.encode() if isinstance(p, str) else p)
        h.update(b"\n")
    return h.hexdigest()


def sign_request(key: bytes, method: str, path: str, now: float | None = None) -> dict[str, str]:
    ts = str(int(now if now is not None else time.time()))
    nonce = secrets.token_hex(16)
    return {"X-Cluster-Time": ts, "X-Cluster-Nonce": nonce,
            "X-Cluster-Signature": _mac(key, "req", ts, nonce, method.upper(), path)}


def sign_response(key: bytes, req_nonce: str, body: bytes) -> str:
    return _mac(key, "resp", req_nonce, body)


class NonceCache:
    """Remembers used one-time values for as long as a request would be accepted."""

    def __init__(self) -> None:
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def use(self, nonce: str, now: float) -> bool:
        with self._lock:
            for n, t in list(self._seen.items()):
                if now - t > 2 * MAX_SKEW:
                    del self._seen[n]
            if nonce in self._seen or len(self._seen) > 10000:
                return False
            self._seen[nonce] = now
            return True


def verify_request(cfg: ClusterConfig, nonces: NonceCache, client_ip: str, method: str, path: str,
                   headers: dict[str, str], now: float | None = None) -> str:
    """Returns the request's one-time value, or raises ClusterError."""
    now = now if now is not None else time.time()
    if not cfg.enabled:
        raise ClusterError("redundancy is off")
    if not cfg.peer_ip or client_ip != cfg.peer_ip:
        raise ClusterError("request not from the partner server")
    ts, nonce, sig = (headers.get("x-cluster-time", ""), headers.get("x-cluster-nonce", ""),
                      headers.get("x-cluster-signature", ""))
    if not (ts.isdigit() and re.fullmatch(r"[0-9a-f]{32}", nonce) and re.fullmatch(r"[0-9a-f]{64}", sig)):
        raise ClusterError("signature missing")
    if abs(now - int(ts)) > MAX_SKEW:
        raise ClusterError("time stamp too old or clocks differ by more than two minutes")
    if not hmac.compare_digest(sig, _mac(cfg.key, "req", ts, nonce, method.upper(), path)):
        raise ClusterError("wrong signature (CLUSTER_KEY differs?)")
    if not nonces.use(nonce, now):
        raise ClusterError("request repeated")
    return nonce


def fetch(cfg: ClusterConfig, path: str, timeout: float = 10.0) -> dict[str, Any]:
    """Signed GET to the partner server; returns the verified JSON answer."""
    headers = sign_request(cfg.key, "GET", path)
    # Connect to the resolved address from this server's own address: the partner accepts requests
    # only from there (on the active server the floating address is a second address on the same card)
    conn = http.client.HTTPConnection(cfg.peer_ip or cfg.peer_host, cfg.peer_port, timeout=timeout,
                                      source_address=(cfg.own_ip, 0) if cfg.own_ip else None)
    try:
        conn.request("GET", path, headers={**headers, "Accept": "application/json"})
        resp = conn.getresponse()
        body = resp.read(MAX_BODY + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise ClusterError(f"partner not reachable: {exc}") from exc
    finally:
        conn.close()
    if len(body) > MAX_BODY:
        raise ClusterError("answer too large")
    if resp.status != 200:
        detail = ""
        try:
            detail = str(json.loads(body).get("detail", ""))[:200]
        except (ValueError, AttributeError):
            pass
        raise ClusterError(f"partner answered {resp.status} {detail}".strip())
    sig = resp.getheader("X-Cluster-Signature") or ""
    if not hmac.compare_digest(sig, sign_response(cfg.key, headers["X-Cluster-Nonce"], body)):
        raise ClusterError("answer not signed correctly (CLUSTER_KEY differs?)")
    try:
        data = json.loads(body)
    except ValueError as exc:
        raise ClusterError("answer is not JSON") from exc
    if not isinstance(data, dict):
        raise ClusterError("answer is not an object")
    return data


# --- what the interface shows -------------------------------------------------------------------

@dataclass
class SyncStatus:
    peer_reachable: bool = False
    peer_state: str = ""
    peer_version: str = ""
    peer_revision: float = 0.0
    last_contact: int = 0
    last_sync: int = 0
    last_error: str = ""
    last_report: list[dict[str, Any]] = field(default_factory=list)
    healed_fingerprint: str = ""
    healed_at: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def as_dict(self) -> dict[str, Any]:
        with self.lock:
            return {"peer_reachable": self.peer_reachable, "peer_state": self.peer_state,
                    "peer_version": self.peer_version, "peer_revision": self.peer_revision,
                    "last_contact": self.last_contact, "last_sync": self.last_sync,
                    "last_error": self.last_error, "last_report": list(self.last_report)}


HEAL_PAUSE = 600   # seconds before the same partner state is applied again to repair differences


def fingerprint(snapshot: dict[str, Any]) -> str:
    """Identifies a configuration (without the time stamp of the snapshot)."""
    core = {k: snapshot.get(k) for k in ("settings", "printers", "templates")}
    return hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def should_heal(local: str, peer_state: str, peer_revision: float, peer_fp: str, local_fp: str,
                healed_fp: str, healed_at: float, now: float) -> bool:
    """Same revision, but the standby's configuration differs (e.g. lost in a crash): repair it.

    The same partner configuration is applied at most every HEAL_PAUSE seconds, so a value that
    cannot be set on this server does not lead to endless rounds.
    """
    if local != "standby" or peer_state != "active" or peer_revision <= 0:
        return False
    if not re.fullmatch(r"[0-9a-f]{64}", peer_fp or "") or peer_fp == local_fp:
        return False
    return not (peer_fp == healed_fp and now - healed_at < HEAL_PAUSE)


def should_mirror(local: str, local_revision: float, peer_state: str, peer_revision: float) -> bool:
    """The standby server takes the active server's configuration.

    Never from a partner that has never been configured (revision 0): a freshly installed, empty
    server that happens to become active first must not wipe the configured one. The other way
    round, a server that has never been configured takes the partner's configuration in any state,
    so it does not stay empty while it holds the floating address.
    """
    if peer_revision <= 0 or peer_revision == local_revision:
        return False
    if local_revision <= 0:
        return True
    return local != "active" and peer_state == "active"
