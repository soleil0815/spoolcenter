"""Active Directory: sign-in of admins, OUs and AD groups for printers.

Where the settings come from: the web interface (Settings → Active Directory), or – as before 0.13 –
the .env (LDAP_URL …). If LDAP_URL is set in the .env, the .env wins and the web interface shows the
values read-only.

Three kinds of connection, all encrypted – passwords never cross the network in clear text:

* ldaps   – LDAP over TLS (port 636); the domain controllers need a certificate.
* starttls – LDAP on port 389, switched to TLS; also needs a certificate.
* kerberos – LDAP on port 389 with Kerberos, signed and sealed (SASL GSSAPI, at least 56-bit
  encryption, like Windows itself does it). No certificate needed; the domain controllers must be
  given by their full names (dc1.company.local), and the clocks must agree (Kerberos allows 5
  minutes). Runs kinit and ldapsearch (MIT Kerberos, OpenLDAP with Cyrus SASL): the Python LDAP
  library has no Kerberos encryption.

The service account (an ordinary domain account, it only reads) lets the web interface offer OUs
and groups also when the admin signs in locally.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import tempfile
from dataclasses import dataclass, field, replace
from typing import Any

from .config import Config
from .i18n import AppError

log = logging.getLogger("spoolcenter")
MAX_OUS = 30          # OUs that can be chosen for printer groups
MAX_RESULTS = 50      # groups in one answer
MODES = ("ldaps", "starttls", "kerberos")
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]{0,62})(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}))*$|^\[?[0-9A-Fa-f:.]+\]?$")
DOMAIN_RE = re.compile(r"^[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})+$")
CHAIN = "1.2.840.113556.1.4.1941"   # LDAP_MATCHING_RULE_IN_CHAIN: nested groups count


@dataclass
class ADConf:
    source: str = ""                  # "env", "ui" or "" (not set up)
    hosts: list[str] = field(default_factory=list)
    mode: str = "ldaps"
    domain: str = ""
    base_dn: str = ""
    verify: bool = True
    ca_file: str = ""
    admin_group: str = ""             # DN or name; empty: no sign-in with AD accounts
    bind_user: str = ""
    bind_password: str = ""

    @property
    def usable(self) -> bool:
        return bool(self.hosts and self.base_dn and self.mode in MODES
                    and (self.domain or self.mode != "kerberos"))

    @property
    def login_enabled(self) -> bool:
        return self.usable and bool(self.admin_group)

    @property
    def directory_enabled(self) -> bool:
        return self.usable and bool(self.bind_user and self.bind_password)

    def public(self) -> dict[str, Any]:
        """For the web interface: everything but the password."""
        return {"source": self.source, "hosts": self.hosts, "mode": self.mode, "domain": self.domain,
                "base_dn": self.base_dn, "verify": self.verify, "ca": bool(self.ca_file),
                "admin_group": self.admin_group, "bind_user": self.bind_user,
                "bind_password_set": bool(self.bind_password)}


def _from_env(cfg: Config) -> ADConf:
    urls = [u for u in re.split(r"[\s,]+", cfg.ldap_url) if u]
    hosts, mode = [], "ldaps"
    for u in urls:
        m = re.match(r"^(ldaps?)://([^/:]+|\[[^\]]+\])(?::(\d+))?/?$", u, re.I)
        if not m:
            continue
        hosts.append(m.group(2) + (f":{m.group(3)}" if m.group(3) else ""))
        mode = "ldaps" if m.group(1).lower() == "ldaps" else ("kerberos" if cfg.ldap_kerberos else
                                                              "starttls" if cfg.ldap_starttls else "plain")
    return ADConf(source="env", hosts=hosts, mode=mode, domain=cfg.ldap_domain, base_dn=cfg.ldap_base_dn,
                  verify=cfg.ldap_tls_verify, ca_file=cfg.ldap_ca_file, admin_group=cfg.ldap_admin_group,
                  bind_user=cfg.ldap_bind_user, bind_password=cfg.ldap_bind_password)


def current(cfg: Config, db: Any) -> ADConf:
    """The settings in effect: .env if LDAP_URL is set there, otherwise the web interface."""
    if cfg.ldap_url:
        return _from_env(cfg)
    raw = db.get_internal("ad") if db is not None else None
    if not isinstance(raw, dict) or not raw.get("hosts"):
        return ADConf()
    ca = os.path.join(cfg.data_dir, "ad-ca.pem")
    return ADConf(source="ui", hosts=[str(h) for h in raw.get("hosts") or []][:10],
                  mode=str(raw.get("mode") or "ldaps"), domain=str(raw.get("domain") or ""),
                  base_dn=str(raw.get("base_dn") or ""), verify=raw.get("verify") is not False,
                  ca_file=ca if os.path.isfile(ca) else "", admin_group=str(raw.get("admin_group") or ""),
                  bind_user=str(raw.get("bind_user") or ""), bind_password=str(raw.get("bind_password") or ""))


def clean(data: dict[str, Any], keep_password: str = "") -> dict[str, Any]:
    """Checked settings from the web interface (or the partner server). Raises AppError."""
    hosts = [h.strip() for h in re.split(r"[\s,;]+", str(data.get("hosts") or "")) if h.strip()] \
        if not isinstance(data.get("hosts"), list) else [str(h).strip() for h in data["hosts"] if str(h).strip()]
    if not hosts or len(hosts) > 10:
        raise AppError("ad_hosts_invalid")
    for h in hosts:
        host, _, port = h.rpartition(":") if h.count(":") == 1 else (h, "", "")
        if not HOST_RE.match(host) or (port and not (port.isdigit() and 0 < int(port) < 65536)):
            raise AppError("ad_hosts_invalid")
    mode = str(data.get("mode") or "")
    if mode not in MODES:
        raise AppError("ad_mode_invalid")
    domain = str(data.get("domain") or "").strip().lower()
    if domain and not DOMAIN_RE.match(domain):
        raise AppError("ad_domain_invalid")
    if mode == "kerberos":
        if not domain:
            raise AppError("ad_domain_invalid")
        if any(re.match(r"^\[?[0-9A-Fa-f:.]+\]?(:\d+)?$", h) or "." not in h for h in hosts):
            raise AppError("ad_kerberos_names")      # Kerberos needs the full names of the DCs
    base = str(data.get("base_dn") or "").strip() or \
        ",".join(f"DC={p}" for p in domain.split(".") if p)
    check_any_dn(base)
    user = str(data.get("bind_user") or "").strip()[:256]
    password = data.get("bind_password")
    password = keep_password if password is None else str(password)[:256]
    if not user:
        password = ""
    return {"hosts": hosts, "mode": mode, "domain": domain, "base_dn": base,
            "verify": data.get("verify") is not False, "admin_group": str(data.get("admin_group") or "").strip()[:500],
            "bind_user": user, "bind_password": password}


def check_any_dn(dn: str) -> str:
    from ldap3.utils.dn import parse_dn
    try:
        if not dn or len(dn) > 1000:
            raise ValueError
        parse_dn(dn)
    except Exception as exc:
        raise AppError("ad_dn_invalid") from exc
    return dn


def check_dn(conf: ADConf, dn: str) -> str:
    """A DN inside the domain (the base DN) – everything else is refused."""
    dn = check_any_dn((dn or "").strip())
    base = conf.base_dn.strip().lower()
    if not (dn.lower() == base or dn.lower().endswith("," + base)):
        raise AppError("ad_dn_invalid")
    return dn


def _upn(conf: ADConf, user: str) -> str:
    if "@" in user or "=" in user or "\\" in user:
        return user
    return f"{user}@{conf.domain}" if conf.domain else user


# --- connections ----------------------------------------------------------------------------------

class _Ldap3:
    """ldaps / starttls with the ldap3 library."""

    def __init__(self, conf: ADConf, user: str, password: str):
        from ldap3 import FIRST, NONE, SIMPLE, Connection, Server, ServerPool, Tls
        if conf.mode not in ("ldaps", "starttls"):
            raise AppError("ad_unencrypted")
        tls = Tls(validate=ssl.CERT_REQUIRED if conf.verify else ssl.CERT_NONE, ca_certs_file=conf.ca_file or None)
        servers = []
        for h in conf.hosts:
            host, _, port = h.rpartition(":") if h.count(":") == 1 else (h, "", "")
            servers.append(Server(host.strip("[]"), port=int(port) if port else (636 if conf.mode == "ldaps" else 389),
                                  use_ssl=conf.mode == "ldaps", get_info=NONE, tls=tls, connect_timeout=5))
        pool = ServerPool(servers, FIRST, active=1, exhaust=True)
        self.conn = Connection(pool, user=_upn(conf, user), password=password, authentication=SIMPLE,
                               receive_timeout=10, read_only=True, raise_exceptions=False)
        self.conf = conf

    def __enter__(self) -> "_Ldap3":
        try:
            self.conn.open()          # returns nothing; a failure raises or leaves the connection closed
            if self.conn.closed:
                raise AppError("ad_unreachable")
            if self.conf.mode == "starttls" and not self.conn.start_tls():
                raise AppError("ad_unreachable")
            if not self.conn.bind():
                raise AppError("ad_bind_failed")
        except AppError:
            self.close()
            raise
        except Exception as exc:          # ldap3 raises many different exception types
            self.close()
            if "CERTIFICATE_VERIFY_FAILED" in str(exc):
                log.warning("AD: the certificate of the domain controller is not trusted")
                raise AppError("ad_tls_untrusted") from exc
            log.warning("AD not reachable: %s", type(exc).__name__)
            raise AppError("ad_unreachable") from exc
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        try:
            self.conn.unbind()
        except Exception:
            pass

    def search(self, base: str, flt: str, attrs: list[str], one_level: bool = False,
               limit: int = 500) -> list[dict[str, Any]]:
        from ldap3 import LEVEL, SUBTREE
        try:
            self.conn.search(base, flt, search_scope=LEVEL if one_level else SUBTREE, attributes=attrs,
                             size_limit=limit)
            return [{"dn": e.entry_dn, **{k: [str(v) for v in vals] for k, vals in
                                          e.entry_attributes_as_dict.items()}} for e in self.conn.entries]
        except Exception as exc:
            log.warning("AD search failed: %s", type(exc).__name__)
            raise AppError("ad_unreachable") from exc


class _Kerberos:
    """LDAP with Kerberos, signed and sealed: kinit + ldapsearch (see the module text)."""

    def __init__(self, conf: ADConf, user: str, password: str):
        self.conf, self.user, self.password = conf, user, password
        self.dir = ""

    def _env(self) -> dict[str, str]:
        return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C", "KRB5_CONFIG": os.path.join(self.dir, "krb5.conf"),
                "KRB5CCNAME": "FILE:" + os.path.join(self.dir, "cc"), "LDAPNOINIT": "1", "HOME": self.dir}

    def __enter__(self) -> "_Kerberos":
        if not (shutil.which("kinit") and shutil.which("ldapsearch")):
            raise AppError("ad_kerberos_missing")
        realm = self.conf.domain.upper()
        self.dir = tempfile.mkdtemp(prefix="sc-krb-")        # 0700, only this process
        kdcs = "".join(f"        kdc = {h.rpartition(':')[0] if h.count(':') == 1 else h}\n" for h in self.conf.hosts)
        with open(os.path.join(self.dir, "krb5.conf"), "w", encoding="ascii") as f:
            f.write(f"[libdefaults]\n    default_realm = {realm}\n    dns_lookup_kdc = false\n    dns_lookup_realm = false\n"
                    f"    rdns = false\n    udp_preference_limit = 1\n\n[realms]\n    {realm} = {{\n{kdcs}    }}\n")
        user = self.user.split("\\")[-1]                     # DOMAIN\\name → name
        principal = user if "@" in user else f"{user}@{realm}"
        if "@" in principal:
            name, _, dom = principal.rpartition("@")
            principal = f"{name}@{dom.upper()}"
        try:
            r = subprocess.run(["kinit", "--", principal], input=self.password + "\n", capture_output=True,
                               text=True, env=self._env(), timeout=20)
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.close()
            raise AppError("ad_unreachable") from exc
        if r.returncode != 0:
            msg = (r.stderr or "").strip().splitlines()[-1:] or [""]
            self.close()
            if re.search(r"Password incorrect|Preauthentication failed|not found in Kerberos database|revoked", msg[0]):
                raise AppError("ad_bind_failed")
            if "Clock skew" in msg[0]:
                raise AppError("ad_clock_skew")
            log.warning("AD (Kerberos): %s", msg[0][:200])
            raise AppError("ad_unreachable")
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        if self.dir:
            shutil.rmtree(self.dir, ignore_errors=True)
            self.dir = ""

    def search(self, base: str, flt: str, attrs: list[str], one_level: bool = False,
               limit: int = 500) -> list[dict[str, Any]]:
        uris = " ".join(f"ldap://{h}" for h in self.conf.hosts)
        cmd = ["ldapsearch", "-LLL", "-Q", "-N", "-Y", "GSSAPI", "-O", "minssf=56", "-o", "ldif-wrap=no",
               "-o", "nettimeout=5", "-l", "10", "-z", str(limit), "-H", uris, "-b", base,
               "-s", "one" if one_level else "sub", "--", flt] + attrs
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, env=self._env(), timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AppError("ad_unreachable") from exc
        if r.returncode not in (0, 4, 32):    # 4 = size limit reached, 32 = no such object
            log.warning("AD (Kerberos) search: %s", (r.stderr or "").strip()[:200])
            raise AppError("ad_unreachable")
        return parse_ldif(r.stdout)


def parse_ldif(text: str) -> list[dict[str, Any]]:
    """Entries of ldapsearch -LLL -o ldif-wrap=no: {"dn": ..., attribute: [values]} (names as written)."""
    out: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in text.splitlines():
        if not line.strip():
            cur = None
            continue
        if line.startswith("#") or ":" not in line:
            continue
        name, _, value = line.partition(":")
        if value.startswith(":"):
            try:
                value = base64.b64decode(value[1:].strip()).decode("utf-8", "replace")
            except ValueError:
                value = ""
        else:
            value = value[1:] if value.startswith(" ") else value
        if name == "dn":
            cur = {"dn": value}
            out.append(cur)
        elif cur is not None:
            cur.setdefault(name, []).append(value)
    return out


def connect(conf: ADConf, user: str = "", password: str = "") -> Any:
    """A connection as the service account (default) or as the given user."""
    if not conf.usable:
        raise AppError("ad_not_configured", status=409)
    if not user:
        if not conf.directory_enabled:
            raise AppError("ad_not_configured", status=409)
        user, password = conf.bind_user, conf.bind_password
    if conf.mode == "kerberos":
        return _Kerberos(conf, user, password)
    if conf.mode not in ("ldaps", "starttls"):
        log.error("Refusing unencrypted LDAP: use ldaps://, LDAP_STARTTLS=true or LDAP_KERBEROS=true")
        raise AppError("ad_unencrypted")
    return _Ldap3(conf, user, password)


def _first(entry: dict[str, Any], name: str) -> str:
    for k, v in entry.items():
        if k.lower() == name.lower() and v:
            return str(v[0])
    return ""


def _escape(value: str) -> str:
    from ldap3.utils.conv import escape_filter_chars
    return escape_filter_chars(value)


# --- what the program does with it ---------------------------------------------------------------

def login(conf: ADConf, username: str, password: str) -> bool:
    """The user's password is right and the user is in the admin group (nested groups count)."""
    if not password or not conf.login_enabled:
        return False   # an empty password would be an anonymous bind, which always "succeeds"
    sam = username.split("@", 1)[0].split("\\")[-1]
    try:
        with connect(conf, username, password) as c:
            group = conf.admin_group
            if "=" not in group:      # a name: look the group up first
                found = c.search(conf.base_dn, f"(&(objectCategory=group)(sAMAccountName={_escape(group)}))",
                                 ["sAMAccountName"], limit=1)
                if not found:
                    log.warning("AD: admin group %s not found", group[:100])
                    return False
                group = found[0]["dn"]
            # "name", "name@domain" or "DOMAIN\\name": the account itself, whichever way it was written
            who = f"(|(sAMAccountName={_escape(sam)})(userPrincipalName={_escape(_upn(conf, username))}))"
            flt = f"(&(objectClass=user){who}(memberOf:{CHAIN}:={_escape(group)}))"
            return len(c.search(conf.base_dn, flt, ["sAMAccountName"], limit=1)) == 1
    except AppError as exc:
        if exc.key not in ("ad_bind_failed",):
            log.warning("AD sign-in not possible: %s", exc.key)
        return False


def child_ous(conf: ADConf, parent: str) -> list[dict[str, str]]:
    """OUs and containers directly below parent, sorted by name."""
    parent = check_dn(conf, parent or conf.base_dn)
    with connect(conf) as c:
        entries = c.search(parent, "(|(objectClass=organizationalUnit)(&(objectClass=container)"
                                   "(!(isCriticalSystemObject=TRUE))))", ["name", "description"], one_level=True)
    out = [{"dn": e["dn"], "name": _first(e, "name") or e["dn"].split(",", 1)[0].split("=", 1)[-1],
            "description": _first(e, "description")} for e in entries]
    return sorted(out, key=lambda x: x["name"].lower())


def search_groups(conf: ADConf, bases: list[str], query: str) -> list[dict[str, str]]:
    """Groups whose name or description contains query, in the chosen OUs (subtree) – or in the whole
    domain when none is chosen. Result: name (pre-Windows 2000 name), description, where (the OU)."""
    q = _escape((query or "").strip()[:100])
    flt = "(objectCategory=group)" if not q else \
        f"(&(objectCategory=group)(|(sAMAccountName=*{q}*)(cn=*{q}*)(description=*{q}*)))"
    found: dict[str, dict[str, str]] = {}
    with connect(conf) as c:
        for base in [check_dn(conf, b) for b in bases] or [conf.base_dn]:
            for e in c.search(base, flt, ["sAMAccountName", "description"], limit=MAX_RESULTS):
                name = _first(e, "sAMAccountName")
                if name and name.lower() not in found:
                    found[name.lower()] = {"name": name, "description": _first(e, "description"),
                                           "where": e["dn"].split(",", 1)[1] if "," in e["dn"] else ""}
            if len(found) >= MAX_RESULTS:
                break
    return sorted(found.values(), key=lambda x: x["name"].lower())[:MAX_RESULTS]


def test(conf: ADConf) -> dict[str, Any]:
    """For the button "Test connection": service account, base DN, admin group."""
    out: dict[str, Any] = {"ok": False}
    with connect(conf) as c:
        out["base"] = bool(c.search(conf.base_dn, "(objectClass=domain)", ["dc"], one_level=False, limit=1)) or \
            bool(c.search(conf.base_dn, "(objectClass=*)", ["objectClass"], one_level=True, limit=1))
        if conf.admin_group:
            g = conf.admin_group
            flt = f"(&(objectCategory=group)(distinguishedName={_escape(g)}))" if "=" in g else \
                f"(&(objectCategory=group)(sAMAccountName={_escape(g)}))"
            out["admin_group"] = bool(c.search(conf.base_dn, flt, ["sAMAccountName"], limit=1))
    out["ok"] = out["base"] and out.get("admin_group", True)
    return out


def merged(conf: ADConf, **changes: Any) -> ADConf:
    return replace(conf, **changes)


def dumps_public(conf: ADConf) -> str:
    return json.dumps(conf.public())


# --- certificate of the domain controllers ------------------------------------------------------------
# "Fetch from the domain controller": a TLS handshake without checking, to see which certificates the
# domain controllers present. Nothing is trusted here – the admin compares the fingerprint and confirms,
# and only then the certificate is stored (POST /api/ad/ca). Anyone in the network could pretend to be a
# domain controller; the comparison is what makes it safe.

_STARTTLS = bytes.fromhex("301d02010177188016") + b"1.3.6.1.4.1.1466.20037"   # ExtendedRequest StartTLS, id 1
_AIA_RE = re.compile(r"CA Issuers - URI:(https?://\S+)")
MAX_AIA = 3               # issuers fetched over the address in a certificate (AIA), per server


def _read_ldap_message(sock: Any) -> bytes:
    head = _recv(sock, 2)
    if head[0] != 0x30:
        raise AppError("ad_unreachable")
    size = head[1]
    if size & 0x80:
        n = size & 0x7F
        if not 0 < n <= 3:
            raise AppError("ad_unreachable")
        size = int.from_bytes(_recv(sock, n), "big")
    if size > 65536:
        raise AppError("ad_unreachable")
    return _recv(sock, size)


def _recv(sock: Any, n: int) -> bytes:
    data = b""
    while len(data) < n:
        part = sock.recv(n - len(data))
        if not part:
            raise AppError("ad_unreachable")
        data += part
    return data


def _starttls(sock: Any) -> None:
    sock.sendall(_STARTTLS)
    body = _read_ldap_message(sock)
    i = body.find(b"\x78")                          # ExtendedResponse
    if i < 0:
        raise AppError("ad_unreachable")
    j = i + 2 + ((body[i + 1] & 0x7F) if body[i + 1] & 0x80 else 0)
    if body[j:j + 2] != b"\x0a\x01" or body[j + 2:j + 3] != b"\x00":   # resultCode success
        raise AppError("ad_starttls_refused")


def _handshake(host: str, port: int, starttls: bool, cadata: str | None = None) -> list[bytes]:
    """Certificates the server presents (DER, server certificate first). With cadata: checked against it
    as the sign-in does it (Python's default checks; the name is compared separately)."""
    import socket
    if cadata is None:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    else:
        ctx = ssl.create_default_context(cadata=cadata)
        ctx.check_hostname = False
    name = host.strip("[]")
    with socket.create_connection((name, port), timeout=5) as raw:
        raw.settimeout(5)
        if starttls:
            _starttls(raw)
        sni = None if re.fullmatch(r"[0-9.]+|[0-9A-Fa-f:]+", name) else name
        with ctx.wrap_socket(raw, server_hostname=sni) as t:
            return [bytes(c) for c in t.get_unverified_chain()]


def _colon(digest: bytes) -> str:
    return ":".join(f"{b:02X}" for b in digest)


def _cert_info(der: bytes, folder: str) -> dict[str, Any]:
    import hashlib
    from . import tls
    path = os.path.join(folder, hashlib.sha256(der).hexdigest()[:16] + ".pem")
    pem = ssl.DER_cert_to_PEM_cert(der)
    with open(path, "w", encoding="ascii") as f:
        f.write(pem)
    info = tls.inspect(path).as_dict()
    aia = ""
    try:
        out = subprocess.run(["openssl", "x509", "-in", path, "-noout", "-ext", "authorityInfoAccess"],
                             capture_output=True, timeout=10, check=False).stdout.decode("utf-8", "replace")
        m = _AIA_RE.search(out)
        aia = m.group(1) if m else ""
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {"subject": info["subject"], "issuer": info["issuer"], "names": info["names"],
            "not_after": info["not_after"], "expires": info["expires"], "self_signed": info["self_signed"],
            "sha256": _colon(hashlib.sha256(der).digest()), "sha1": _colon(hashlib.sha1(der).digest()),
            "pem": pem, "aia": aia}


def _fetch_issuer(url: str) -> bytes | None:
    """The issuing certificate from the address in a certificate (DER or PEM); None if not available."""
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args: Any, **kwargs: Any) -> None:    # stay on the address in the certificate
            return None

    try:
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(url, timeout=5) as r:       # http(s) only, see _AIA_RE
            data = r.read(200_001)
    except Exception:          # any network or HTTP error: no issuer
        return None
    if len(data) > 200_000:
        return None
    if b"-----BEGIN CERTIFICATE-----" in data:
        try:
            return ssl.PEM_cert_to_DER_cert(data.decode("ascii", "replace").split("-----END CERTIFICATE-----")[0]
                                            + "-----END CERTIFICATE-----")
        except ValueError:
            return None
    return data if data[:1] == b"\x30" else None


def _name_ok(host: str, names: list[str], subject: str) -> bool:
    host = host.strip("[]").lower()
    cands = [n.lower() for n in names]
    m = re.search(r"CN=([^,]+)", subject)
    if not cands and m:
        cands = [m.group(1).lower()]
    for n in cands:
        if n == host or (n.startswith("*.") and "." in host and host.split(".", 1)[1] == n[2:]):
            return True
    return False


def fetch_ca(data: dict[str, Any]) -> dict[str, Any]:
    """Which certificate to trust for the domain controllers given in the form (not yet saved).

    Prefers the root of the certificate authority (from the handshake or the issuer address in the
    certificate) – it stays valid when the domain controllers renew their certificates. If there is no
    root, or the root does not pass Python's checks (e.g. Samba's own CA without the extensions),
    the domain controllers' own certificates are offered. Whatever is offered has been checked with a
    real handshake against every reachable domain controller."""
    if str(data.get("mode") or "") not in ("ldaps", "starttls"):
        raise AppError("ad_ca_kerberos")
    # only the addresses and the kind of connection matter here; the other fields are checked on saving
    conf = clean({"hosts": data.get("hosts"), "mode": data.get("mode"), "base_dn": "DC=example"}, "")
    starttls = conf["mode"] == "starttls"
    servers: list[dict[str, Any]] = []
    unreachable: list[str] = []
    with tempfile.TemporaryDirectory() as folder:
        for h in conf["hosts"]:
            host, _, port = h.rpartition(":") if h.count(":") == 1 else (h, "", "")
            port_n = int(port) if port else (389 if starttls else 636)
            try:
                chain = _handshake(host, port_n, starttls)
            except AppError as exc:
                if exc.key == "ad_starttls_refused":
                    raise
                unreachable.append(h)
                continue
            except (OSError, ssl.SSLError, ValueError):
                unreachable.append(h)
                continue
            if not chain:
                unreachable.append(h)
                continue
            infos = [_cert_info(c, folder) for c in chain[:10]]
            # up the chain over the issuer address until a root, at most MAX_AIA steps
            top = infos[-1]
            for _ in range(MAX_AIA):
                if top["self_signed"] or not top["aia"]:
                    break
                der = _fetch_issuer(top["aia"])
                if not der:
                    break
                top = _cert_info(der, folder)
                infos.append(top)
            servers.append({"host": h, "host_only": host, "port": port_n, "infos": infos,
                            "root": top if top["self_signed"] else None})
        if not servers:
            raise AppError("ad_unreachable")

        def works(pem: str) -> bool:
            for s in servers:
                try:
                    _handshake(s["host_only"], s["port"], starttls, cadata=pem)
                except (OSError, ssl.SSLError, ValueError, AppError):
                    return False
            return True

        roots = {s["root"]["sha256"]: s["root"] for s in servers if s["root"]}
        kind, certs = "", []
        if len(roots) == 1 and all(s["root"] for s in servers):
            root = next(iter(roots.values()))
            if works(root["pem"]):
                kind, certs = "root", [root]
        if not kind:
            own = {s["infos"][0]["sha256"]: s["infos"][0] for s in servers}
            if works("".join(c["pem"] for c in own.values())):
                kind, certs = "server", list(own.values())
        if not kind:
            raise AppError("ad_ca_fetch_failed")
    return {
        "kind": kind,
        "pem": "".join(c["pem"] for c in certs),
        "certs": [{k: c[k] for k in ("subject", "issuer", "not_after", "expires", "sha256", "sha1")} for c in certs],
        "servers": [{"host": s["host"], "subject": s["infos"][0]["subject"], "names": s["infos"][0]["names"],
                     "name_ok": _name_ok(s["host_only"], s["infos"][0]["names"], s["infos"][0]["subject"])}
                    for s in servers],
        "unreachable": unreachable,
    }
