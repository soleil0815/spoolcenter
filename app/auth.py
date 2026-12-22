"""Authentication: local admin (always) and optionally Active Directory via LDAP."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass

from . import addir
from .config import Config
from .db import Database
from .i18n import AppError

log = logging.getLogger("spoolcenter.auth")

USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")
MIN_PASSWORD = 12
MAX_PASSWORD = 256
SETUP_CODE_FILE = "setup-code.txt"
TOKEN_RE = re.compile(r"^[A-Za-z0-9_.~+/=-]{32,200}$")
TOKEN_SCOPES = ("read", "admin")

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


def check_token(name: str, scope: str) -> str:
    name = (name or "").strip()
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}$", name) or scope not in TOKEN_SCOPES:
        raise AppError("token_name_invalid")
    return name


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Session:
    username: str
    source: str
    csrf: str
    read_only: bool = False      # API token that may only read


class RateLimiter:
    """Slows down repeated failed logins per IP and per username."""

    WINDOW = 15 * 60
    MAX_FAILS = 5
    LOCK = 5 * 60
    MAX_KEYS = 10000

    def __init__(self, max_fails: int | None = None, lock: int | None = None) -> None:
        if max_fails is not None:
            self.MAX_FAILS = max_fails
        if lock is not None:
            self.LOCK = lock
        self._fails: dict[str, list[float]] = {}
        self._locked: dict[str, float] = {}
        self._lock = threading.Lock()

    def retry_after(self, *keys: str) -> int:
        now = time.monotonic()
        with self._lock:
            return self._wait(now, keys)

    def _wait(self, now: float, keys: tuple[str, ...]) -> int:
        wait = 0.0
        for k in keys:
            until = self._locked.get(k, 0)
            if until > now:
                wait = max(wait, until - now)
        return int(wait) + (1 if wait else 0)

    def attempt(self, *keys: str) -> int:
        """Checks the lock and counts the attempt in one step (seconds to wait, or 0).

        Counting before the password is checked keeps parallel requests from all passing the
        check before the first failure is recorded; success() removes the attempt again.
        """
        now = time.monotonic()
        with self._lock:
            wait = self._wait(now, keys)
            if not wait:
                self._record(now, keys)
            return wait

    def fail(self, *keys: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._record(now, keys)

    def _record(self, now: float, keys: tuple[str, ...]) -> None:
        for k in keys:
            lst = [t for t in self._fails.get(k, []) if now - t < self.WINDOW]
            lst.append(now)
            self._fails[k] = lst
            if len(lst) >= self.MAX_FAILS:
                self._locked[k] = now + self.LOCK
                self._fails[k] = []
        if len(self._fails) > self.MAX_KEYS:
            self._prune(now)

    def _prune(self, now: float) -> None:
        # Bound memory without forgetting everything: a flood of new keys (e.g. many user names)
        # must not reset the counter of the account under attack. Drop expired entries first,
        # then the keys with the fewest recent failures.
        for k in [k for k, lst in self._fails.items() if not lst or now - lst[-1] >= self.WINDOW]:
            del self._fails[k]
        for k in [k for k, until in self._locked.items() if until <= now]:
            del self._locked[k]
        if len(self._fails) > self.MAX_KEYS:
            order = sorted(self._fails, key=lambda k: (len(self._fails[k]), self._fails[k][-1]))
            for k in order[:len(self._fails) - self.MAX_KEYS // 2]:
                del self._fails[k]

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
        # Per user name over all addresses: only a brake (many attempts, short lock). A hard lock here
        # would let anybody keep the admin out with a few wrong passwords; the hard lock is per user
        # name AND address (in self.limiter).
        self.user_brake = RateLimiter(max_fails=30, lock=5 * 60)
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
        self._forget_setup_code()

    # --- login ---
    def authenticate(self, username: str, password: str) -> tuple[str, str] | None:
        """Returns (source, user name) – source "local"/"ldap", the local admin's name as stored –
        or None."""
        if not USERNAME_RE.match(username) or not password or len(password) > MAX_PASSWORD:
            verify_password("x", _DUMMY_HASH)
            return None
        row = self.db.one("SELECT username, pw_hash FROM admin WHERE id = 1")
        if row and hmac.compare_digest(row["username"].lower().encode(), username.lower().encode()):
            # The local admin is never handed to LDAP, even with a wrong password.
            return ("local", row["username"]) if verify_password(password, row["pw_hash"]) else None
        verify_password(password, _DUMMY_HASH)
        conf = addir.current(self.cfg, self.db)
        if conf.login_enabled and addir.login(conf, username, password):
            return "ldap", username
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
        if row["source"] == "ldap" and not addir.current(self.cfg, self.db).login_enabled:
            # AD sign-in switched off: its sessions end too
            self.destroy_session(token)
            return None
        if row["source"] == "oidc" and not self.oidc_conf():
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

    def destroy_other_sessions(self, keep_token: str) -> None:
        """Ends every session except the given one – also those of AD accounts."""
        self.db.execute("DELETE FROM sessions WHERE token_hash != ?", (_sha(keep_token),))

    # --- OpenID Connect (see oidc.py) ---
    def oidc_conf(self) -> dict[str, str] | None:
        conf = self.db.get_internal("oidc")
        return conf if isinstance(conf, dict) and conf.get("issuer") else None

    # --- API tokens: for programs, sent as "Authorization: Bearer …" ---
    def token_session(self, token: str) -> Session | None:
        if not TOKEN_RE.match(token or ""):
            return None
        row = self.db.one("SELECT id, name, scope, expires, last_used FROM api_tokens WHERE token_hash = ?", (_sha(token),))
        now = int(time.time())
        if not row or (row["expires"] and row["expires"] <= now):
            return None
        if now - row["last_used"] > 60:
            self.db.execute("UPDATE api_tokens SET last_used = ? WHERE id = ?", (now, row["id"]))
        return Session(f"token:{row['name']}", "token", "", row["scope"] != "admin")

    def tokens(self) -> list[dict]:
        return [{**dict(r), "from_file": bool(r["from_file"])} for r in self.db.all(
            "SELECT id, name, scope, from_file, created, expires, last_used FROM api_tokens "
            "ORDER BY name COLLATE NOCASE")]

    def create_token(self, name: str, scope: str, days: int) -> str:
        name = check_token(name, scope)
        if any(t["name"].lower() == name.lower() for t in self.tokens()):
            raise AppError("token_exists")
        token = "sc_" + secrets.token_urlsafe(32)
        now = int(time.time())
        self.db.execute("INSERT INTO api_tokens(name, token_hash, scope, created, expires) VALUES(?, ?, ?, ?, ?)",
                        (name, _sha(token), scope, now, now + days * 86400 if days else 0))
        return token

    def delete_token(self, tid: int) -> str:
        row = self.db.one("SELECT name, from_file FROM api_tokens WHERE id = ?", (tid,))
        if not row:
            raise AppError("token_not_found", status=404)
        if row["from_file"]:
            raise AppError("managed", status=409)
        self.db.execute("DELETE FROM api_tokens WHERE id = ?", (tid,))
        return row["name"]

    def file_tokens(self, wanted: list[dict]) -> bool:
        """The tokens of the configuration file: exactly these, next to those made by hand."""
        want = {check_token(t["name"], t["scope"]): (_sha(t["token"]), t["scope"]) for t in wanted}
        rows = self.db.all("SELECT id, name, token_hash, scope, from_file FROM api_tokens")
        for r in rows:
            if not r["from_file"] and (r["name"] in want or r["token_hash"] in {h for h, _ in want.values()}):
                raise AppError("token_exists")
        changed = False
        have = {r["name"]: r for r in rows if r["from_file"]}
        for name, r in have.items():
            if want.get(name) != (r["token_hash"], r["scope"]):
                self.db.execute("DELETE FROM api_tokens WHERE id = ?", (r["id"],))
                changed = True
        for name, (digest, scope) in want.items():
            if name not in have or (have[name]["token_hash"], have[name]["scope"]) != (digest, scope):
                self.db.execute("INSERT INTO api_tokens(name, token_hash, scope, from_file, created) "
                                "VALUES(?, ?, ?, 1, ?)", (name, digest, scope, int(time.time())))
                changed = True
        return changed

    def file_admin(self, username: str, password: str) -> bool:
        """The local admin of the configuration file: created or changed (its sessions end then)."""
        if not USERNAME_RE.match(username):
            raise AppError("username_invalid")
        check_new_password(password)
        row = self.db.one("SELECT username, pw_hash FROM admin WHERE id = 1")
        if row and row["username"] == username and verify_password(password, row["pw_hash"]):
            return False
        self.db.execute("INSERT INTO admin(id, username, pw_hash, updated) VALUES(1, ?, ?, ?) ON CONFLICT(id) DO "
                        "UPDATE SET username = excluded.username, pw_hash = excluded.pw_hash, updated = excluded.updated",
                        (username, hash_password(password), int(time.time())))
        self.db.execute("DELETE FROM sessions WHERE source = 'local'")
        self._forget_setup_code()
        return True

    def _forget_setup_code(self) -> None:
        self._setup_code = None
        try:
            os.remove(os.path.join(self.cfg.data_dir, SETUP_CODE_FILE))
        except OSError:
            pass

    def cleanup(self) -> None:
        cutoff = int(time.time()) - 24 * 3600
        self.db.execute("DELETE FROM sessions WHERE created < ?", (cutoff,))


# --- Active Directory ---------------------------------------------------------

def ldap_authenticate(cfg: Config, username: str, password: str) -> bool:
    """Sign-in with the AD settings of the .env (see addir: also those of the web interface)."""
    return addir.login(addir.current(cfg, None), username, password)
