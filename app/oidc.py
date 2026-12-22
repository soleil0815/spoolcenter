"""Sign-in with OpenID Connect (Authelia, Keycloak, Entra ID …): authorization code flow with PKCE.

Only what a web interface with one role needs:
- The provider is asked over https with a checked certificate, always (own CA possible).
- The ID token comes straight from the token endpoint over that connection. OpenID Connect Core
  3.1.3.7 (6) allows relying on TLS for its origin then, so its signature is not checked again and no
  cryptography library is needed; issuer, audience, expiry and nonce are checked.
- Nobody gets in without the admin group: the settings are refused without one.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import re
import secrets
import ssl
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from .i18n import AppError

TIMEOUT = 10
MAX_ANSWER = 512 * 1024
FLOW_SECONDS = 600         # how long somebody may take at the provider
MAX_FLOWS = 2000
CLOCK_SKEW = 120
CLAIM_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,100}$")
SCOPE_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,60}$")
DEFAULTS = {"scopes": "openid profile email groups", "groups_claim": "groups", "username_claim": "preferred_username",
            "label": ""}
KEYS = ("issuer", "client_id", "client_secret", "admin_group", "groups_claim", "username_claim", "scopes", "label",
        "ca_pem")


class OidcError(AppError):
    """detail goes to the log only: it may contain text of the provider."""

    def __init__(self, key: str, detail: str = "", status: int = 400, **params: Any):
        super().__init__(key, status=status, **params)
        self.detail = detail


def _https_url(url: str) -> urllib.parse.SplitResult:
    try:
        u = urllib.parse.urlsplit(url)
        _ = u.port
    except ValueError as exc:
        raise OidcError("oidc_url_invalid") from exc
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.fragment \
            or any(c.isspace() or ord(c) < 32 for c in url):
        raise OidcError("oidc_url_invalid")
    return u


def clean(data: dict[str, Any], keep_secret: str = "") -> dict[str, str]:
    """Checked settings. client_secret None = keep the stored one, "" = a public client (PKCE only)."""
    out = {k: str(data.get(k) or "").strip() for k in KEYS}
    out["client_secret"] = keep_secret if data.get("client_secret") is None else str(data["client_secret"]).strip()
    for k, v in DEFAULTS.items():
        out[k] = out[k] or v
    u = _https_url(out["issuer"])
    if u.query or len(out["issuer"]) > 500:
        raise OidcError("oidc_url_invalid")
    if not out["client_id"] or len(out["client_id"]) > 255 or not out["client_id"].isprintable():
        raise OidcError("oidc_client_invalid")
    if len(out["client_secret"]) > 1000:
        raise OidcError("oidc_client_invalid")
    if not out["admin_group"] or len(out["admin_group"]) > 500:
        raise OidcError("oidc_group_missing")
    if not CLAIM_RE.match(out["groups_claim"]) or not CLAIM_RE.match(out["username_claim"]):
        raise OidcError("oidc_claim_invalid")
    scopes = out["scopes"].split()
    if not all(SCOPE_RE.match(s) for s in scopes) or len(scopes) > 20:
        raise OidcError("oidc_scope_invalid")
    if "openid" not in scopes:
        scopes.insert(0, "openid")
    out["scopes"] = " ".join(scopes)
    out["label"] = "".join(c for c in out["label"] if c.isprintable())[:40]
    if out["ca_pem"]:
        try:
            ssl.create_default_context(cadata=out["ca_pem"])
        except (ssl.SSLError, ValueError) as exc:
            raise OidcError("ad_ca_invalid") from exc
    return out


def public(conf: dict[str, str] | None) -> dict[str, Any]:
    """The settings for the web interface: never the secret."""
    if not conf:
        return {"enabled": False, **{k: DEFAULTS.get(k, "") for k in KEYS if k not in ("client_secret", "ca_pem")},
                "client_secret_set": False, "ca": False}
    return {"enabled": True, **{k: conf[k] for k in KEYS if k not in ("client_secret", "ca_pem")},
            "client_secret_set": bool(conf["client_secret"]), "ca": bool(conf["ca_pem"])}


# --- talking to the provider ------------------------------------------------------------------------

def _request(conf: dict[str, str], method: str, url: str, body: bytes | None = None,
             headers: dict[str, str] | None = None) -> dict[str, Any]:
    u = _https_url(url)
    ctx = ssl.create_default_context(cadata=conf["ca_pem"]) if conf["ca_pem"] else ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    conn = http.client.HTTPSConnection(u.hostname or "", u.port or 443, timeout=TIMEOUT, context=ctx)
    try:
        conn.request(method, (u.path or "/") + (f"?{u.query}" if u.query else ""), body=body,
                     headers={"Accept": "application/json", **(headers or {})})
        r = conn.getresponse()
        raw = r.read(MAX_ANSWER + 1)
        status = r.status      # redirects are not followed: the address must be the right one
    except ssl.SSLCertVerificationError as exc:
        raise OidcError("oidc_cert", str(exc.verify_message)[:200], 502) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise OidcError("oidc_unreachable", str(exc)[:200], 502, host=u.hostname) from exc
    finally:
        conn.close()
    try:
        data = json.loads(raw) if len(raw) <= MAX_ANSWER else None
    except ValueError:
        data = None
    if status != 200 or not isinstance(data, dict):
        why = str(data.get("error", "")) if isinstance(data, dict) else ""
        raise OidcError("oidc_answer", f"{u.hostname}{u.path}: HTTP {status} {why}"[:200], 502, host=u.hostname)
    return data


def discover(conf: dict[str, str]) -> dict[str, str]:
    """The provider's addresses from its discovery document."""
    d = _request(conf, "GET", conf["issuer"].rstrip("/") + "/.well-known/openid-configuration")
    if d.get("issuer") != conf["issuer"]:
        raise OidcError("oidc_issuer", f"answered as {str(d.get('issuer'))[:200]}", 502, issuer=str(d.get("issuer"))[:200])
    out = {}
    for k in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint"):
        v = str(d.get(k) or "")
        if v or k != "userinfo_endpoint":
            _https_url(v)
        out[k] = v
    methods = d.get("token_endpoint_auth_methods_supported")
    # the default of the specification is client_secret_basic
    out["auth"] = "post" if isinstance(methods, list) and "client_secret_basic" not in methods \
        and "client_secret_post" in methods else "basic"
    return out


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _claims(token: Any) -> dict[str, Any]:
    try:
        part = str(token).split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError) as exc:
        raise OidcError("oidc_token", "ID token unreadable", 502) from exc
    if not isinstance(data, dict):
        raise OidcError("oidc_token", "ID token unreadable", 502)
    return data


def check_id_token(claims: dict[str, Any], conf: dict[str, str], nonce: str, now: float) -> None:
    aud = claims.get("aud")
    aud = aud if isinstance(aud, list) else [aud]
    if claims.get("iss") != conf["issuer"]:
        raise OidcError("oidc_token", "wrong issuer", 502)
    if conf["client_id"] not in aud or (len(aud) > 1 and claims.get("azp") != conf["client_id"]) \
            or claims.get("azp") not in (None, conf["client_id"]):
        raise OidcError("oidc_token", "wrong audience", 502)
    exp, iat = claims.get("exp"), claims.get("iat")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or exp < now - CLOCK_SKEW:
        raise OidcError("oidc_token", "expired – compare the clocks of both servers", 502)
    if isinstance(iat, bool) or not isinstance(iat, (int, float)) or iat > now + CLOCK_SKEW:
        raise OidcError("oidc_token", "issued in the future – compare the clocks of both servers", 502)
    if not hmac.compare_digest(str(claims.get("nonce") or "").encode(), nonce.encode()):
        raise OidcError("oidc_token", "wrong nonce", 502)
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise OidcError("oidc_token", "no subject", 502)


def groups_of(claims: dict[str, Any], name: str) -> list[str]:
    """The groups claim: a list or one name; "realm_access.roles" reaches into nested claims."""
    value: Any = claims.get(name)
    if value is None and "." in name:
        value = claims
        for part in name.split("."):
            value = value.get(part) if isinstance(value, dict) else None
    if isinstance(value, str):
        return [value]
    return [g for g in value if isinstance(g, str)] if isinstance(value, list) else []


def _username(claims: dict[str, Any], conf: dict[str, str]) -> str:
    for key in (conf["username_claim"], "preferred_username", "email", "sub"):
        v = claims.get(key)
        if isinstance(v, str) and v.strip():
            return "".join(c for c in v.strip() if c.isprintable())[:64]
    return "?"


# --- the flow -----------------------------------------------------------------------------------------

@dataclass
class _Flow:
    browser: str          # hash of the cookie of the browser that started it
    nonce: str
    verifier: str
    redirect_uri: str
    conf: dict[str, str]
    ends: dict[str, str]
    until: float = field(default=0.0)


class Flows:
    """Sign-ins on their way through the provider (in memory: a restart only asks to start again)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._flows: dict[str, _Flow] = {}
        self._known: tuple[str, float, dict[str, str]] | None = None

    def _discover(self, conf: dict[str, str]) -> dict[str, str]:
        key = json.dumps(conf, sort_keys=True)
        with self._lock:
            known = self._known
        if known and known[0] == key and known[1] > time.monotonic():
            return known[2]
        ends = discover(conf)
        with self._lock:
            self._known = (key, time.monotonic() + 600, ends)
        return ends

    def start(self, conf: dict[str, str], redirect_uri: str) -> tuple[str, str]:
        """(address at the provider, value for the browser's cookie)"""
        ends = self._discover(conf)
        state, nonce, verifier, browser = (secrets.token_urlsafe(32) for _ in range(4))
        now = time.monotonic()
        with self._lock:
            for k in [k for k, f in self._flows.items() if f.until < now]:
                del self._flows[k]
            while len(self._flows) >= MAX_FLOWS:      # oldest first
                del self._flows[next(iter(self._flows))]
            self._flows[state] = _Flow(hashlib.sha256(browser.encode()).hexdigest(), nonce, verifier, redirect_uri,
                                       conf, ends, now + FLOW_SECONDS)
        query = urllib.parse.urlencode({
            "response_type": "code", "client_id": conf["client_id"], "redirect_uri": redirect_uri,
            "scope": conf["scopes"], "state": state, "nonce": nonce, "code_challenge_method": "S256",
            "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest())})
        target = ends["authorization_endpoint"]
        return target + ("&" if "?" in target else "?") + query, browser

    def finish(self, state: str, code: str, browser: str) -> str:
        """The name of the user who signed in; raises unless they are in the admin group."""
        with self._lock:
            flow = self._flows.pop(state, None)       # a state works once
        if not flow or flow.until < time.monotonic() or not hmac.compare_digest(
                flow.browser, hashlib.sha256(browser.encode()).hexdigest()):
            raise OidcError("oidc_state")
        if not code or len(code) > 4000:
            raise OidcError("oidc_denied")
        conf, ends = flow.conf, flow.ends
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": flow.redirect_uri,
                "code_verifier": flow.verifier}
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if conf["client_secret"] and ends["auth"] == "basic":
            pair = ":".join(urllib.parse.quote(conf[k], safe="") for k in ("client_id", "client_secret"))
            headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
        else:
            form["client_id"] = conf["client_id"]
            if conf["client_secret"]:
                form["client_secret"] = conf["client_secret"]
        answer = _request(conf, "POST", ends["token_endpoint"], urllib.parse.urlencode(form).encode(), headers)
        claims = _claims(answer.get("id_token"))
        check_id_token(claims, conf, flow.nonce, time.time())
        access = str(answer.get("access_token") or "")
        # Many providers (Authelia, for one) put the groups only into the answer of the userinfo address
        if ends["userinfo_endpoint"] and access and access.isascii() and access.isprintable():
            info = _request(conf, "GET", ends["userinfo_endpoint"], headers={"Authorization": f"Bearer {access}"})
            if info.get("sub") != claims["sub"]:
                raise OidcError("oidc_token", "userinfo of somebody else", 502)
            claims = {**claims, **{k: v for k, v in info.items() if k not in ("iss", "aud", "exp", "iat", "nonce")}}
        user = _username(claims, conf)
        wanted = conf["admin_group"].casefold()
        if wanted not in (g.casefold() for g in groups_of(claims, conf["groups_claim"])):
            raise OidcError("oidc_not_member", f"{user} is not in the admin group", 403)
        return user
