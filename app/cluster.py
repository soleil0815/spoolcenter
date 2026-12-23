"""Redundancy: two Spool Center servers share a floating address (keepalived/VRRP).

Set up in the web interface: one server is made the master and shows a pairing code; on the second
server the master's address and the code are entered. Both then run keepalived (started by the
entrypoint, which follows data/app/cluster.conf).

The server holding the floating address ("active") is the only one where the configuration can be
changed. The other one ("standby") fetches the configuration from its partner and mirrors it.

Peer requests are signed with HMAC-SHA256 over a time stamp, a one-time value, the request and its
body (the key from the pairing code), accepted only from the partner's address (the pairing request
itself: from any address, but only with the key) and only within a short time window; answers are
signed the same way, so neither side acts on forged data.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any

STATE_FILE = os.environ.get("CLUSTER_STATE_FILE", "/run/spoolcenter/cluster.state")
CAPS_FILE = os.environ.get("CLUSTER_CAPS_FILE", "/run/spoolcenter/net_admin")
MAX_SKEW = 120            # seconds a signed request may be old (or ahead)
MAX_BODY = 8 * 1024 * 1024
# TLS to the partner: each server has its own (often self-signed) certificate, so it is not checked
# here – who is talking and what is said is proven by the HMAC signatures on every request and
# answer; TLS only keeps the configuration from being read on the way.
PEER_TLS = ssl.create_default_context()
PEER_TLS.check_hostname = False
PEER_TLS.verify_mode = ssl.CERT_NONE
# Refusals that mean "this server does not know you as its partner" (as opposed to a clock problem)
UNPAIRED_REASONS = ("cluster_off", "cluster_not_partner", "cluster_signature_wrong")
# Other refusals the partner may give (only these keys are shown; the answer is not signed)
PEER_REASONS = ("cluster_clock", "cluster_replay", "cluster_signature_missing", "cluster_not_master",
                "cluster_already_paired", "cluster_other_net")
CODE_PREFIX = "SPC1-"
NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$")
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
KEY_RE = re.compile(r"^[0-9a-f]{64}$")

# keepalived states (written by docker/cluster-notify.sh / the entrypoint) -> what the interface shows
STATES = {"MASTER": "active", "BACKUP": "standby", "FAULT": "fault", "STOP": "stopped",
          "CONFLICT": "conflict", "NOCAP": "nocap", "STARTING": "starting", "OFF": "off"}


class ClusterError(Exception):
    """Problem with redundancy; key = message key in app.i18n (shown to the user)."""

    def __init__(self, key: str, detail: str = ""):
        super().__init__(f"{key}: {detail}" if detail else key)
        self.key = key
        self.detail = detail


@dataclass(frozen=True)
class ClusterConfig:
    configured: bool = False
    role: str = ""                # primary (master) or secondary
    peer_ip: str = ""             # empty: master waiting for its standby
    peer_port: int = 8631
    key: bytes = b""
    vip_cidr: str = ""
    name: str = "spoolcenter"
    router_id: int = 51
    sync_interval: int = 30
    # Master only, right after pairing: the code's key, until the standby uses the session key (lets a
    # standby that lost the pairing answer try again). The code itself never works for a second pairing.
    pair_key: bytes = b""

    @property
    def enabled(self) -> bool:
        """Paired: keepalived runs and the configuration is synchronised."""
        return self.configured and bool(self.peer_ip)

    @property
    def waiting(self) -> bool:
        return self.configured and self.role == "primary" and not self.peer_ip

    @property
    def vip(self) -> str:
        return self.vip_cidr.split("/")[0] if self.vip_cidr else ""

    @property
    def peer_display(self) -> str:
        return f"{self.peer_ip}:{self.peer_port}" if self.peer_ip else ""


# --- the configuration file (written by the web interface, read by the entrypoint as root) ---------

def check_vip(value: str) -> str:
    """'192.168.0.250/24' (an IPv4 host address with prefix 8-30), normalised."""
    try:
        iface = ipaddress.IPv4Interface(str(value).strip())
    except ValueError as exc:
        raise ClusterError("cluster_vip_invalid") from exc
    if not 8 <= iface.network.prefixlen <= 30 or "/" not in str(value):
        raise ClusterError("cluster_vip_invalid")
    ip = iface.ip
    if (ip in (iface.network.network_address, iface.network.broadcast_address) or ip.is_loopback
            or ip.is_multicast or ip.is_link_local or ip.is_unspecified or ip.is_reserved):
        raise ClusterError("cluster_vip_invalid")
    return str(iface)


def check_name(value: str) -> str:
    name = str(value or "").strip().lower() or "spoolcenter"
    if not NAME_RE.match(name):
        raise ClusterError("cluster_name_invalid")
    return name


def parse_conf(text: str, sync_interval: int = 30) -> ClusterConfig:
    values: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    role = values.get("ROLE", "")
    if role not in ("primary", "secondary") or not KEY_RE.match(values.get("KEY", "")):
        raise ClusterError("cluster_conf_invalid")
    peer = values.get("PEER", "")
    if peer:
        try:
            peer = str(ipaddress.IPv4Address(peer))
        except ValueError as exc:
            raise ClusterError("cluster_conf_invalid") from exc
    elif role == "secondary":
        raise ClusterError("cluster_conf_invalid")
    try:
        port, rid = int(values.get("PEER_PORT", "8631")), int(values.get("ROUTER_ID", "51"))
    except ValueError as exc:
        raise ClusterError("cluster_conf_invalid") from exc
    if not (1 <= port <= 65535 and 1 <= rid <= 255):
        raise ClusterError("cluster_conf_invalid")
    return ClusterConfig(True, role, peer, port, bytes.fromhex(values["KEY"]), check_vip(values.get("VIP", "")),
                         check_name(values.get("NAME", "")), rid, sync_interval)


def render_conf(cfg: ClusterConfig) -> str:
    return ("# Spool Center redundancy – written by the web interface, do not edit\n"
            f"ROLE={cfg.role}\nPEER={cfg.peer_ip}\nPEER_PORT={cfg.peer_port}\nKEY={cfg.key.hex()}\n"
            f"VIP={cfg.vip_cidr}\nNAME={cfg.name}\nROUTER_ID={cfg.router_id}\n")


class ConfStore:
    """data/app/cluster.conf, re-read when it changes.

    The code's key of a fresh pairing (pair_key) lives in a file of its own, cluster.pairkey: the
    entrypoint follows cluster.conf and restarts keepalived when it changes, which forgetting that key
    must not do."""

    def __init__(self, path: str, sync_interval: int = 30):
        self.path = path
        self.sync_interval = sync_interval
        self._lock = threading.Lock()
        self._cache: tuple[tuple[float, float], ClusterConfig] | None = None

    @property
    def pair_path(self) -> str:
        return os.path.join(os.path.dirname(self.path), "cluster.pairkey")

    def _mtimes(self) -> tuple[float, float] | None:
        try:
            conf = os.stat(self.path).st_mtime
        except OSError:
            return None
        try:
            pair = os.stat(self.pair_path).st_mtime
        except OSError:
            pair = 0.0
        return conf, pair

    def get(self) -> ClusterConfig:
        mtimes = self._mtimes()
        if mtimes is None:
            return ClusterConfig(sync_interval=self.sync_interval)
        with self._lock:
            if self._cache and self._cache[0] == mtimes:
                return self._cache[1]
            try:
                with open(self.path, encoding="utf-8") as f:
                    cfg = parse_conf(f.read(4096), self.sync_interval)
            except (OSError, ClusterError):
                cfg = ClusterConfig(sync_interval=self.sync_interval)
            try:
                with open(self.pair_path, encoding="utf-8") as f:
                    pair = f.read(100).strip()
                if cfg.configured and KEY_RE.match(pair):
                    cfg = replace(cfg, pair_key=bytes.fromhex(pair))
            except OSError:
                pass
            self._cache = (mtimes, cfg)
            return cfg

    def _write_pair_key(self, key: bytes) -> None:
        if not key:
            try:
                os.remove(self.pair_path)
            except FileNotFoundError:
                pass
            return
        tmp = f"{self.pair_path}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(key.hex() + "\n")
        os.replace(tmp, self.pair_path)

    def forget_pair_key(self) -> None:
        """The standby uses the new key: the code's key goes – cluster.conf and cluster.ready stay."""
        with self._lock:
            self._cache = None
            self._write_pair_key(b"")

    @property
    def ready_path(self) -> str:
        return os.path.join(os.path.dirname(self.path), "cluster.ready")

    def mark_ready(self) -> bool:
        """Tells the entrypoint that keepalived may run for the current setting: the partner confirmed
        the pairing or cannot be reached (then this server must be able to take over). Until then a
        server that was unpaired while it was off cannot take the floating address from the new pair."""
        with self._lock:
            try:
                with open(self.path, "rb") as f:
                    digest = hashlib.sha256(f.read()).hexdigest()
            except OSError:
                return False
            try:
                with open(self.ready_path, encoding="utf-8") as f:
                    if f.read(100).strip() == digest:
                        return False
            except OSError:
                pass
            tmp = f"{self.ready_path}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(digest + "\n")
            os.replace(tmp, self.ready_path)
            return True

    def save(self, cfg: ClusterConfig | None) -> None:
        with self._lock:
            self._cache = None
            try:
                os.remove(self.ready_path)
            except FileNotFoundError:
                pass
            self._write_pair_key(cfg.pair_key if cfg is not None else b"")
            if cfg is None:
                try:
                    os.remove(self.path)
                except FileNotFoundError:
                    pass
                return
            tmp = f"{self.path}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(render_conf(cfg))
            os.replace(tmp, self.path)


def new_master(vip_cidr: str, name: str, sync_interval: int = 30) -> ClusterConfig:
    return ClusterConfig(True, "primary", "", 8631, secrets.token_bytes(32), check_vip(vip_cidr), check_name(name),
                         secrets.randbelow(254) + 1, sync_interval)


# --- pairing code -------------------------------------------------------------------------------

def make_code(cfg: ClusterConfig, web_port: int) -> str:
    payload = {"k": cfg.key.hex(), "v": cfg.vip_cidr, "n": cfg.name, "r": cfg.router_id, "p": web_port}
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return CODE_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def parse_code(code: str) -> dict[str, Any]:
    code = re.sub(r"\s+", "", str(code or ""))
    if not code.startswith(CODE_PREFIX) or len(code) > 600:
        raise ClusterError("cluster_code_invalid")
    body = code[len(CODE_PREFIX):]
    try:
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (binascii.Error, ValueError) as exc:
        raise ClusterError("cluster_code_invalid") from exc
    if not isinstance(data, dict) or not KEY_RE.match(str(data.get("k", ""))):
        raise ClusterError("cluster_code_invalid")
    try:
        rid, port = int(data.get("r")), int(data.get("p"))
    except (TypeError, ValueError) as exc:
        raise ClusterError("cluster_code_invalid") from exc
    if not (1 <= rid <= 255 and 1 <= port <= 65535):
        raise ClusterError("cluster_code_invalid")
    return {"key": bytes.fromhex(data["k"]), "vip_cidr": check_vip(str(data.get("v", ""))),
            "name": check_name(str(data.get("n", ""))), "router_id": rid, "port": port}


def split_address(address: str, default_port: int) -> tuple[str, int]:
    """'192.168.0.247', '192.168.0.247:8631' or 'druck1.firma.local' → (host, port)"""
    a = re.sub(r"^https?://", "", str(address or "").strip()).rstrip("/")
    host, port = a, default_port
    m = re.match(r"^(.+):(\d{1,5})$", a)
    if m:
        host, port = m.group(1), int(m.group(2))
    if not HOST_RE.match(host) or not 1 <= port <= 65535:
        raise ClusterError("cluster_address_invalid")
    return host, port


def resolve_ipv4(host: str) -> str:
    try:
        return str(ipaddress.IPv4Address(host))
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)
    except OSError as exc:
        raise ClusterError("cluster_address_unknown", host) from exc
    return infos[0][4][0]


def own_ip_towards(ip: str) -> str:
    """The address this server uses to reach ip (no packet is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((ip, 9))
        return s.getsockname()[0]


def in_vip_net(ip: str, vip_cidr: str) -> bool:
    try:
        return ipaddress.IPv4Address(ip) in ipaddress.IPv4Interface(vip_cidr).network
    except ValueError:
        return False


# --- local state ----------------------------------------------------------------------------------

def local_state(path: str | None = None) -> tuple[str, str]:
    """(state, detail): active, standby, fault, conflict, nocap, stopped, off or starting."""
    try:
        with open(path or STATE_FILE, encoding="utf-8") as f:
            raw = f.read(200).split()
    except OSError:
        return "starting", ""
    if not raw:
        return "starting", ""
    return STATES.get(raw[0].upper(), "starting"), " ".join(raw[1:])[:120]


def net_admin_available(path: str | None = None) -> bool:
    try:
        with open(path or CAPS_FILE, encoding="utf-8") as f:
            return f.read(10).strip() == "1"
    except OSError:
        return False


# --- one-time pairing ---------------------------------------------------------------------------
#
# The pairing code carries a key K. Pairing derives a new key from K and one random value of each
# server; both servers then use only that one. So a code works for exactly one pairing: whoever sees it
# later (a screenshot, a ticket) can neither pair another server nor speak for the partner.

PAIR_NONCE_RE = re.compile(r"^[0-9a-f]{64}$")


def new_pair_nonce() -> str:
    return secrets.token_hex(32)


def session_key(code_key: bytes, standby_nonce: str, master_nonce: str, standby_ip: str) -> bytes:
    return hmac.new(code_key, "\n".join(("spoolcenter-pairing", standby_nonce, master_nonce, standby_ip)).encode(),
                    hashlib.sha256).digest()


# --- signing ------------------------------------------------------------------------------------

def _mac(key: bytes, *parts: str | bytes) -> str:
    h = hmac.new(key, digestmod=hashlib.sha256)
    for p in parts:
        h.update(p.encode() if isinstance(p, str) else p)
        h.update(b"\n")
    return h.hexdigest()


def sign_request(key: bytes, method: str, path: str, body: bytes = b"", now: float | None = None) -> dict[str, str]:
    ts = str(int(now if now is not None else time.time()))
    nonce = secrets.token_hex(16)
    return {"X-Cluster-Time": ts, "X-Cluster-Nonce": nonce,
            "X-Cluster-Signature": _mac(key, "req", ts, nonce, method.upper(), path, hashlib.sha256(body).hexdigest())}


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


def verify_request(key: bytes, allowed_ip: str | None, nonces: NonceCache, client_ip: str, method: str, path: str,
                   headers: dict[str, str], body: bytes = b"", now: float | None = None) -> str:
    """Returns the request's one-time value, or raises ClusterError.

    allowed_ip: the partner's address; None = any address (only the pairing request).
    """
    now = now if now is not None else time.time()
    if not key:
        raise ClusterError("cluster_off")
    if allowed_ip is not None and (not allowed_ip or client_ip != allowed_ip):
        raise ClusterError("cluster_not_partner")
    ts, nonce, sig = (headers.get("x-cluster-time", ""), headers.get("x-cluster-nonce", ""),
                      headers.get("x-cluster-signature", ""))
    if not (ts.isdigit() and re.fullmatch(r"[0-9a-f]{32}", nonce) and re.fullmatch(r"[0-9a-f]{64}", sig)):
        raise ClusterError("cluster_signature_missing")
    if abs(now - int(ts)) > MAX_SKEW:
        raise ClusterError("cluster_clock")
    expected = _mac(key, "req", ts, nonce, method.upper(), path, hashlib.sha256(body).hexdigest())
    if not hmac.compare_digest(sig, expected):
        raise ClusterError("cluster_signature_wrong")
    if not nonces.use(nonce, now):
        raise ClusterError("cluster_replay")
    return nonce


def request(key: bytes, host: str, port: int, method: str, path: str, data: dict[str, Any] | None = None,
            source_ip: str = "", timeout: float = 10.0) -> dict[str, Any]:
    """Signed request to the partner server; returns the verified JSON answer."""
    body = json.dumps(data, separators=(",", ":")).encode() if data is not None else b""
    source = (source_ip, 0) if source_ip else None
    # HTTPS first; a partner with WEB_HTTPS=false (or an older version) speaks plain HTTP
    for secure in (True, False):
        headers = sign_request(key, method, path, body)
        conn: http.client.HTTPConnection = (
            http.client.HTTPSConnection(host, port, timeout=timeout, source_address=source, context=PEER_TLS)
            if secure else http.client.HTTPConnection(host, port, timeout=timeout, source_address=source))
        try:
            conn.request(method, path, body=body or None,
                         headers={**headers, "Accept": "application/json", "Content-Type": "application/json"})
            resp = conn.getresponse()
            raw = resp.read(MAX_BODY + 1)
            break
        except ssl.SSLError as exc:
            if not secure:
                raise ClusterError("cluster_unreachable", str(exc)[:200]) from exc
        except (OSError, http.client.HTTPException) as exc:
            raise ClusterError("cluster_unreachable", str(exc)[:200]) from exc
        finally:
            conn.close()
    if len(raw) > MAX_BODY:
        raise ClusterError("cluster_bad_answer", "too large")
    if resp.status != 200:
        detail = reason = ""
        try:
            answer = json.loads(raw)
            detail, reason = str(answer.get("detail", ""))[:200], str(answer.get("reason", ""))
        except (ValueError, AttributeError):
            pass
        # The partner is not (or no longer) paired with this server: it has no redundancy set up, another
        # key or another partner. (Unsigned, like every refusal – it can only lead to "not paired".)
        if resp.status == 404 or (resp.status == 403 and reason in UNPAIRED_REASONS):
            raise ClusterError("cluster_partner_unpaired", reason or "404")
        if resp.status in (403, 409) and reason in PEER_REASONS:
            raise ClusterError(reason)
        raise ClusterError("cluster_refused", f"{resp.status} {detail}".strip())
    sig = resp.getheader("X-Cluster-Signature") or ""
    if not hmac.compare_digest(sig, sign_response(key, headers["X-Cluster-Nonce"], raw)):
        raise ClusterError("cluster_signature_wrong")
    try:
        result = json.loads(raw)
    except ValueError as exc:
        raise ClusterError("cluster_bad_answer", "not JSON") from exc
    if not isinstance(result, dict):
        raise ClusterError("cluster_bad_answer", "not an object")
    return result


def fetch(cfg: ClusterConfig, path: str, timeout: float = 10.0) -> dict[str, Any]:
    """Signed GET to the paired partner, sent from this server's own address towards it (the partner
    accepts requests only from there; on the active server the floating address is a second address
    on the same network card)."""
    try:
        source = own_ip_towards(cfg.peer_ip)
    except OSError:
        source = ""
    return request(cfg.key, cfg.peer_ip, cfg.peer_port, "GET", path, source_ip=source, timeout=timeout)


# --- what the interface shows -------------------------------------------------------------------

class UnpairWatch:
    """Decides when "the partner says it is not paired with us" is believed.

    Such refusals are not signed (the partner may no longer have the key), so whoever can answer on
    the partner's address – a spoofed address, a man in the middle – could send them. Only an answer
    that has lasted for GRACE seconds ends the pairing here; a short disturbance changes nothing.
    """

    GRACE = 600

    def __init__(self) -> None:
        self.first = 0.0
        self.count = 0

    def seen(self, now: float) -> bool:
        if not self.count:
            self.first = now
        self.count += 1
        return self.count >= 2 and now - self.first >= self.GRACE

    def reset(self) -> None:
        self.first, self.count = 0.0, 0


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

    def reset(self) -> None:
        with self.lock:
            self.peer_reachable, self.peer_state, self.peer_version, self.peer_revision = False, "", "", 0.0
            self.last_contact = self.last_sync = 0
            self.last_error, self.last_report = "", []
            self.healed_fingerprint, self.healed_at = "", 0.0

    def as_dict(self) -> dict[str, Any]:
        with self.lock:
            return {"peer_reachable": self.peer_reachable, "peer_state": self.peer_state,
                    "peer_version": self.peer_version, "peer_revision": self.peer_revision,
                    "last_contact": self.last_contact, "last_sync": self.last_sync,
                    "last_error": self.last_error, "last_report": list(self.last_report)}


HEAL_PAUSE = 600   # seconds before the same partner state is applied again to repair differences


def seal(key: bytes, text: str) -> str:
    """Encrypts a secret for the partner (the AD service account's password): HMAC-SHA256 in counter mode
    as key stream, plus an HMAC over nonce and cipher text. The answer is signed as a whole anyway; this
    keeps the secret itself off the wire."""
    k_enc = hmac.new(key, b"spoolcenter seal enc v1", hashlib.sha256).digest()
    k_mac = hmac.new(key, b"spoolcenter seal mac v1", hashlib.sha256).digest()
    data = text.encode("utf-8")
    nonce = os.urandom(16)
    stream = b"".join(hmac.new(k_enc, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
                      for i in range((len(data) + 31) // 32))
    ct = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(k_mac, nonce + ct, hashlib.sha256).digest()
    return base64.b64encode(nonce + tag + ct).decode("ascii")


def unseal(key: bytes, blob: str) -> str | None:
    try:
        raw = base64.b64decode(blob.encode("ascii"), validate=True)
    except (binascii.Error, ValueError, AttributeError):
        return None
    if len(raw) < 48:
        return None
    nonce, tag, ct = raw[:16], raw[16:48], raw[48:]
    k_enc = hmac.new(key, b"spoolcenter seal enc v1", hashlib.sha256).digest()
    k_mac = hmac.new(key, b"spoolcenter seal mac v1", hashlib.sha256).digest()
    if not hmac.compare_digest(tag, hmac.new(k_mac, nonce + ct, hashlib.sha256).digest()):
        return None
    stream = b"".join(hmac.new(k_enc, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
                      for i in range((len(ct) + 31) // 32))
    try:
        return bytes(a ^ b for a, b in zip(ct, stream)).decode("utf-8")
    except UnicodeDecodeError:
        return None


def fingerprint(snapshot: dict[str, Any]) -> str:
    """Identifies a configuration (without the time stamp of the snapshot)."""
    core = {k: snapshot.get(k) for k in ("settings", "printers", "templates")}
    if snapshot.get("ad"):   # only when set up: a partner of an older version has no such part
        core["ad"] = {k: v for k, v in snapshot["ad"].items() if k != "bind_password_sealed"}
    for part in ("snmp", "mail"):        # secrets stay out; "rev" changes with every change
        if snapshot.get(part):
            core[part] = snapshot[part]
    if snapshot.get("privacy"):
        core["privacy"] = snapshot["privacy"]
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


__all__ = ["ClusterConfig", "ClusterError", "ConfStore", "NonceCache", "SyncStatus", "replace"]
