"""HTTPS for the web interface: certificate and key under data/app/tls.

Without an own certificate, Spool Center creates a self-signed one (renewed by itself before it
expires). An own certificate – PEM or DER with a key, or a PKCS#12 file (.pfx/.p12) – can be stored
in the web interface. The running server keeps one TLS context (see app/serve.py); storing a
certificate loads it into that context, so new connections use it at once.

Certificates are inspected and converted with the openssl program; private keys only ever touch
the tls folder (0700), never /tmp.
"""

from __future__ import annotations

import base64
import binascii
import calendar
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any

from .i18n import AppError

OPENSSL = shutil.which("openssl") or "/usr/bin/openssl"
IP_TOOL = shutil.which("ip") or "/usr/sbin/ip"
SELF_SIGNED_DAYS = 825            # what browsers accept at most for a server certificate
RENEW_BEFORE = 30 * 86400         # a self-signed certificate is renewed 30 days before it expires
MAX_UPLOAD = 64 * 1024
CERTS: "Certificates | None" = None   # set by app/serve.py when HTTPS is on


class TlsError(AppError):
    def __init__(self, key: str, status: int = 400, **params: Any):
        super().__init__(key, status=status, **params)


def _openssl(args: list[str], stdin: bytes = b"", timeout: int = 30) -> bytes:
    try:
        r = subprocess.run(args, input=stdin, capture_output=True, timeout=timeout, check=False,
                           executable=OPENSSL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TlsError("tls_tool_failed", status=500) from exc
    if r.returncode != 0:
        raise TlsError("tls_tool_failed", status=400)
    return r.stdout


@dataclass
class CertInfo:
    subject: str
    issuer: str
    names: list[str]
    not_before: str
    not_after: str
    expires: int
    fingerprint: str
    self_signed: bool

    def as_dict(self) -> dict[str, Any]:
        return {"subject": self.subject, "issuer": self.issuer, "names": self.names,
                "not_before": self.not_before, "not_after": self.not_after, "expires": self.expires,
                "fingerprint": self.fingerprint, "self_signed": self.self_signed}


def _parse_time(value: str) -> int:
    """'Mar  3 12:00:00 2029 GMT' → Unix time"""
    try:
        return calendar.timegm(time.strptime(value.replace(" GMT", "").strip(), "%b %d %H:%M:%S %Y"))
    except ValueError:
        return 0


def inspect(cert_file: str) -> CertInfo:
    out = _openssl(["openssl", "x509", "-in", cert_file, "-noout", "-nameopt", "RFC2253", "-subject", "-issuer",
                    "-startdate", "-enddate", "-fingerprint", "-sha256", "-ext", "subjectAltName"]).decode(
                        "utf-8", "replace")
    fields: dict[str, str] = {}
    names: list[str] = []
    lines = out.splitlines()
    for i, line in enumerate(lines):
        if "=" in line and not line.startswith(" "):
            k, v = line.split("=", 1)
            fields[k.strip().lower()] = v.strip()
        if "Subject Alternative Name" in line and i + 1 < len(lines):
            for part in lines[i + 1].split(","):
                part = part.strip()
                if ":" in part:
                    names.append(part.split(":", 1)[1].strip())
    subject, issuer = fields.get("subject", ""), fields.get("issuer", "")
    fp = fields.get("sha256 fingerprint", "")
    return CertInfo(subject, issuer, names[:50], fields.get("notbefore", ""), fields.get("notafter", ""),
                    _parse_time(fields.get("notafter", "")), fp, subject == issuer)


def _own_addresses() -> tuple[str, list[str]]:
    host = socket.gethostname()
    ips: list[str] = []
    try:
        ips = [a for a in socket.gethostbyname_ex(host)[2] if not a.startswith("127.")]
    except OSError:
        pass
    # every global IPv4 address of the server (host network: the addresses clients use)
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"], capture_output=True,
                             text=True, timeout=5, check=False, executable=IP_TOOL).stdout
        for ip in re.findall(r"\sinet ([0-9.]+)/", out):
            if ip not in ips:
                ips.append(ip)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return host, ips[:20]


def pem_blocks(data: bytes, kinds: tuple[bytes, ...]) -> list[bytes]:
    """PEM blocks of the given kinds (e.g. b"CERTIFICATE"), found in one pass (no backtracking
    regular expression on uploaded data)."""
    blocks: list[bytes] = []
    pos = 0
    while True:
        start = data.find(b"-----BEGIN ", pos)
        if start < 0:
            return blocks
        head_end = data.find(b"-----", start + 11)
        if head_end < 0:
            return blocks
        kind = data[start + 11:head_end]
        end_marker = b"-----END " + kind + b"-----"
        end = data.find(end_marker, head_end + 5)
        if end < 0:
            return blocks
        if kind in kinds:
            blocks.append(data[start:end + len(end_marker)])
        pos = end + len(end_marker)


class Certificates:
    def __init__(self, folder: str):
        self.dir = folder
        self.cert = os.path.join(folder, "server.crt")
        self.key = os.path.join(folder, "server.key")
        self.own_marker = os.path.join(folder, "own")
        self.lock = threading.Lock()
        self.context: ssl.SSLContext | None = None

    # --- files ---

    def _prepare(self) -> None:
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        os.chmod(self.dir, 0o700)

    def _tmp(self, suffix: str) -> str:
        return os.path.join(self.dir, f".upload-{secrets.token_hex(8)}{suffix}")

    def _write(self, path: str, data: bytes, mode: int) -> None:
        tmp = path + ".new"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)

    @property
    def own(self) -> bool:
        return os.path.exists(self.own_marker)

    # --- self-signed ---

    def ensure(self) -> None:
        """A certificate exists; a self-signed one is renewed in time (an own one never is)."""
        with self.lock:
            self._prepare()
            if os.path.exists(self.cert) and os.path.exists(self.key):
                if self.own:
                    return
                try:
                    if inspect(self.cert).expires - time.time() > RENEW_BEFORE:
                        return
                except AppError:
                    pass
            self._self_signed()

    def _self_signed(self) -> None:
        host, ips = _own_addresses()
        safe_host = re.sub(r"[^A-Za-z0-9.-]", "", host)[:63] or "spoolcenter"
        san = [f"DNS:{safe_host}"]
        if "." not in safe_host:
            san.append(f"DNS:{safe_host}.local")
        san += [f"IP:{ip}" for ip in ips if re.fullmatch(r"[0-9.]+", ip)]
        key_tmp, cert_tmp = self._tmp(".key"), self._tmp(".crt")
        try:
            _openssl(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                      "-keyout", key_tmp, "-out", cert_tmp, "-days", str(SELF_SIGNED_DAYS),
                      "-subj", f"/CN={safe_host}/O=Spool Center",
                      "-addext", "subjectAltName=" + ",".join(san),
                      "-addext", "basicConstraints=critical,CA:FALSE",
                      "-addext", "keyUsage=critical,digitalSignature",
                      "-addext", "extendedKeyUsage=serverAuth"])
            os.chmod(key_tmp, 0o600)
            os.chmod(cert_tmp, 0o644)
            os.replace(key_tmp, self.key)
            os.replace(cert_tmp, self.cert)
        finally:
            for f in (key_tmp, cert_tmp):
                if os.path.exists(f):
                    os.remove(f)
        if os.path.exists(self.own_marker):
            os.remove(self.own_marker)

    # --- the server's context ---

    def make_context(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(self.cert, self.key)
        self.context = ctx
        return ctx

    def reload(self) -> None:
        """New connections use the stored certificate from now on. A fresh context: loading into the
        old one would keep the previous certificate next to the new one if their key types differ
        (one RSA and one EC certificate per context), and clients might still get the old one."""
        if self.context is not None:
            self.make_context()

    def info(self) -> dict[str, Any]:
        try:
            data = inspect(self.cert).as_dict()
        except AppError:
            data = {}
        return {"own": self.own, **data}

    # --- own certificate ---

    def install(self, cert_b64: str, key_b64: str, password: str) -> dict[str, Any]:
        try:
            cert = base64.b64decode(cert_b64 or "", validate=True)
            key = base64.b64decode(key_b64 or "", validate=True)
        except (binascii.Error, ValueError) as exc:
            raise TlsError("tls_unreadable") from exc
        if not cert or len(cert) > MAX_UPLOAD or len(key) > MAX_UPLOAD or len(password) > 200:
            raise TlsError("tls_unreadable")
        pw = (password or "").encode() + b"\n"
        with self.lock:
            self._prepare()
            work = [self._tmp(s) for s in (".in", ".key.in", ".crt", ".key")]
            src, key_src, cert_out, key_out = work
            try:
                self._write(src, cert, 0o600)
                if not key:
                    # PKCS#12 (.pfx/.p12): certificate chain and key in one file; old files need -legacy
                    try:
                        bundle = _openssl(["openssl", "pkcs12", "-in", src, "-nodes", "-passin", "stdin"], pw)
                    except AppError:
                        try:
                            bundle = _openssl(["openssl", "pkcs12", "-in", src, "-nodes", "-legacy",
                                               "-passin", "stdin"], pw)
                        except AppError as exc:
                            raise TlsError("tls_pfx_failed") from exc
                    certs = pem_blocks(bundle, (b"CERTIFICATE",))
                    keys = pem_blocks(bundle, (b"PRIVATE KEY", b"RSA PRIVATE KEY", b"EC PRIVATE KEY"))
                    if not certs or not keys:
                        raise TlsError("tls_pfx_failed")
                    self._write(key_src, keys[0], 0o600)
                    # the leaf (the one belonging to the key) is found below; keep all as chain
                    chain = certs
                else:
                    self._write(key_src, key, 0o600)
                    if b"-----BEGIN CERTIFICATE-----" in cert:
                        chain = pem_blocks(cert, (b"CERTIFICATE",))
                    else:   # DER (.cer)
                        try:
                            chain = [_openssl(["openssl", "x509", "-inform", "DER", "-in", src])]
                        except AppError as exc:
                            raise TlsError("tls_cert_unreadable") from exc
                    if not chain:
                        raise TlsError("tls_cert_unreadable")
                # key: PEM or DER, perhaps protected by the password → plain PEM
                try:
                    plain_key = _openssl(["openssl", "pkey", "-in", key_src, "-passin", "stdin"], pw)
                except AppError as exc:
                    raise TlsError("tls_key_unreadable") from exc
                self._write(key_out, plain_key, 0o600)
                # the certificate belonging to the key goes first, the rest is the chain
                leaf = None
                for c in chain:
                    self._write(cert_out, c + b"\n", 0o600)
                    probe = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
                    try:
                        probe.load_cert_chain(cert_out, key_out)
                    except ssl.SSLError:
                        continue
                    leaf = c
                    break
                if leaf is None:
                    raise TlsError("tls_key_mismatch")
                rest = [c for c in chain if c is not leaf]
                self._write(cert_out, b"\n".join([leaf, *rest]) + b"\n", 0o600)
                try:
                    _openssl(["openssl", "x509", "-in", cert_out, "-noout", "-checkend", "0"])
                except AppError as exc:
                    raise TlsError("tls_expired") from exc
                info = inspect(cert_out)
                os.chmod(cert_out, 0o644)
                os.replace(key_out, self.key)
                os.replace(cert_out, self.cert)
                self._write(self.own_marker, b"own\n", 0o600)
            finally:
                for f in work:
                    if os.path.exists(f):
                        os.remove(f)
        self.reload()
        return {"own": True, **info.as_dict()}

    def remove_own(self) -> dict[str, Any]:
        """Back to a self-signed certificate."""
        with self.lock:
            self._prepare()
            self._self_signed()
        self.reload()
        return self.info()
