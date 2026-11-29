"""Authentication: local admin (always) and optionally Active Directory via LDAP."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import ssl
import threading
import time
from dataclasses import dataclass

from .config import Config
from .db import Database
from .i18n import AppError

log = logging.getLogger("spoolcenter.auth")

USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")
MIN_PASSWORD = 12
MAX_PASSWORD = 256
SETUP_CODE_FILE = "setup-code.txt"

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 15, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R,
                        p=_SCRYPT_P, maxmem=64 * 1024 * 1024, dklen=32)
    b = base64.b64encode
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${b(salt).decode()}${b(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p),
                            maxmem=64 * 1024 * 1024, dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk, expected)


# Checked for unknown users so the response time does not reveal anything.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def check_new_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise AppError("password_short", n=MIN_PASSWORD)
    if len(password) > MAX_PASSWORD:
        raise AppError("password_long")


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Session:
    username: str
    source: str
    csrf: str


class RateLimiter:
    """Slows down repeated failed logins per IP and per username."""

    WINDOW = 15 * 60
    MAX_FAILS = 5
    LOCK = 5 * 60

    def __init__(self) -> None:
        self._fails: dict[str, list[float]] = {}
        self._locked: dict[str, float] = {}
        self._lock = threading.Lock()

    def retry_after(self, *keys: str) -> int:
        now = time.monotonic()
        with self._lock:
            wait = 0.0
            for k in keys:
                until = self._locked.get(k, 0)
                if until > now:
                    wait = max(wait, until - now)
            return int(wait) + (1 if wait else 0)

    def fail(self, *keys: str) -> None:
        now = time.monotonic()
        with self._lock:
            for k in keys:
                lst = [t for t in self._fails.get(k, []) if now - t < self.WINDOW]
                lst.append(now)
                self._fails[k] = lst
                if len(lst) >= self.MAX_FAILS:
                    self._locked[k] = now + self.LOCK
                    self._fails[k] = []
            if len(self._fails) > 10000:  # bound memory
                self._fails.clear()

    def success(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fails.pop(k, None)
                self._locked.pop(k, None)


class Auth:
    def __init__(self, db: Database, cfg: Config):
        self.db = db
        self.cfg = cfg
        self.limiter = RateLimiter()
        self._setup_code: str | None = None

    # --- first-time setup ---
    def setup_required(self) -> bool:
        return self.db.one("SELECT 1 FROM admin WHERE id = 1") is None

    def ensure_setup_code(self) -> str | None:
        """Creates a setup code at startup as long as there is no admin.

        Without it, whoever opens the page first could make themselves admin.
        """
        if not self.setup_required():
            self._setup_code = None
            return None
        code = "-".join(secrets.token_hex(2).upper() for _ in range(3))
        self._setup_code = code
        path = os.path.join(self.cfg.data_dir, SETUP_CODE_FILE)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(code + "\n")
        except OSError:
            pass
        return code

    def complete_setup(self, code: str, username: str, password: str) -> None:
        if not self.setup_required() or not self._setup_code:
            raise AppError("setup_done")
        if not hmac.compare_digest(code.strip().upper().encode(), self._setup_code.encode()):
            raise AppError("setup_code_wrong")
        if not USERNAME_RE.match(username):
            raise AppError("username_invalid")
        check_new_password(password)
        self.db.execute("INSERT INTO admin(id, username, pw_hash, updated) VALUES(1, ?, ?, ?)",
                        (username, hash_password(password), int(time.time())))
        self._setup_code = None
        try:
            os.remove(os.path.join(self.cfg.data_dir, SETUP_CODE_FILE))
        except OSError:
            pass

    # --- login ---
    def authenticate(self, username: str, password: str) -> str | None:
        """Returns the source ("local"/"ldap") or None."""
        if not USERNAME_RE.match(username) or not password or len(password) > MAX_PASSWORD:
            verify_password("x", _DUMMY_HASH)
            return None
        row = self.db.one("SELECT username, pw_hash FROM admin WHERE id = 1")
        if row and hmac.compare_digest(row["username"].lower().encode(), username.lower().encode()):
            # The local admin is never handed to LDAP, even with a wrong password.
            return "local" if verify_password(password, row["pw_hash"]) else None
        verify_password(password, _DUMMY_HASH)
        if self.cfg.ldap_enabled and ldap_authenticate(self.cfg, username, password):
            return "ldap"
        return None

    def change_local_password(self, current: str, new: str) -> None:
        row = self.db.one("SELECT pw_hash FROM admin WHERE id = 1")
        if not row or not verify_password(current, row["pw_hash"]):
            raise AppError("password_current_wrong")
        check_new_password(new)
        self.db.execute("UPDATE admin SET pw_hash = ?, updated = ? WHERE id = 1",
                        (hash_password(new), int(time.time())))

    # --- sessions ---
    def create_session(self, username: str, source: str) -> tuple[str, Session]:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        now = int(time.time())
        self.db.execute("INSERT INTO sessions(token_hash, username, source, csrf, created, last_seen) "
                        "VALUES(?, ?, ?, ?, ?, ?)", (_sha(token), username, source, csrf, now, now))
        return token, Session(username, source, csrf)

    def get_session(self, token: str | None) -> Session | None:
        if not token or len(token) > 100:
            return None
        row = self.db.one("SELECT username, source, csrf, created, last_seen FROM sessions "
                          "WHERE token_hash = ?", (_sha(token),))
        if not row:
            return None
        now = int(time.time())
        idle = self.cfg.session_idle_hours * 3600
        if now - row["last_seen"] > idle or now - row["created"] > 24 * 3600:
            self.destroy_session(token)
            return None
        if row["source"] == "local":
            admin = self.db.one("SELECT username FROM admin WHERE id = 1")
            if not admin or admin["username"] != row["username"]:
                self.destroy_session(token)
                return None
        if now - row["last_seen"] > 60:
            self.db.execute("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (now, _sha(token)))
        return Session(row["username"], row["source"], row["csrf"])

    def destroy_session(self, token: str) -> None:
        self.db.execute("DELETE FROM sessions WHERE token_hash = ?", (_sha(token),))

    def destroy_other_sessions(self, keep_token: str, username: str) -> None:
        self.db.execute("DELETE FROM sessions WHERE username = ? AND token_hash != ?",
                        (username, _sha(keep_token)))

    def cleanup(self) -> None:
        cutoff = int(time.time()) - 24 * 3600
        self.db.execute("DELETE FROM sessions WHERE created < ?", (cutoff,))


# --- Active Directory ---------------------------------------------------------

def ldap_authenticate(cfg: Config, username: str, password: str) -> bool:
    """Binds as the user and checks membership in the admin group.

    Nested groups count as well (LDAP_MATCHING_RULE_IN_CHAIN).
    """
    if not password:
        return False  # an empty password means an anonymous bind, which always "succeeds"
    try:
        from ldap3 import NONE, SIMPLE, Connection, Server, Tls
        from ldap3.utils.conv import escape_filter_chars
    except ImportError:
        log.error("ldap3 is missing")
        return False

    url = cfg.ldap_url
    if not (url.lower().startswith("ldaps://") or cfg.ldap_starttls):
        log.error("Refusing unencrypted LDAP: use ldaps:// in LDAP_URL or set LDAP_STARTTLS=true")
        return False

    if "@" in username:
        upn = username
    elif cfg.ldap_domain:
        upn = f"{username}@{cfg.ldap_domain}"
    else:
        log.error("LDAP_DOMAIN is missing")
        return False

    tls = Tls(validate=ssl.CERT_REQUIRED if cfg.ldap_tls_verify else ssl.CERT_NONE,
              ca_certs_file=cfg.ldap_ca_file or None)
    server = Server(url, get_info=NONE, tls=tls, connect_timeout=5)
    conn = Connection(server, user=upn, password=password, authentication=SIMPLE,
                      receive_timeout=10, read_only=True, raise_exceptions=False)
    try:
        if not conn.open():
            log.warning("LDAP server not reachable")
            return False
        if cfg.ldap_starttls and not url.lower().startswith("ldaps://"):
            if not conn.start_tls():
                log.warning("StartTLS failed")
                return False
        if not conn.bind():
            return False
        flt = ("(&(objectClass=user)(userPrincipalName={})"
               "(memberOf:1.2.840.113556.1.4.1941:={}))").format(
            escape_filter_chars(upn), escape_filter_chars(cfg.ldap_admin_group))
        conn.search(cfg.ldap_base_dn, flt, attributes=["sAMAccountName"], size_limit=1)
        return len(conn.entries) == 1
    except Exception as exc:  # ldap3 raises many different exception types
        log.warning("LDAP login failed: %s", type(exc).__name__)
        return False
    finally:
        try:
            conn.unbind()
        except Exception:
            pass
