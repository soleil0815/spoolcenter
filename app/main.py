"""Spool Center – web interface and API."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import socket
import ssl
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import (addir, autobackup, cluster, config, configfile, device, diagnose, discover, gpo, hostnames, ipp,
               macscript, mailer, monitor, news, oidc, privacy, snmp, tls, updates, winscript)
from .auth import SETUP_CODE_FILE, Auth, Session
from .cups import DEFAULT_KEYS, DRIVERS, Cups, CupsError, driver_for, search_drivers
from .db import Database
from .i18n import AppError, pick_lang, tr

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("spoolcenter")

CFG = config.load()
DB = Database(os.path.join(CFG.data_dir, "spoolcenter.db"))
AUTH = Auth(DB, CFG)
CUPS = Cups(CFG.cups_socket)
OIDC = oidc.Flows()
SEARCH = discover.Search()
SAVER = autobackup.Saver(sys.modules[__name__], os.environ.get("SPOOLCENTER_BACKUP")
                         or os.path.join(os.path.dirname(CFG.data_dir.rstrip("/")), "backup"))
UPDATES = updates.Checker(DB, config.VERSION, CFG.source_url)


def _sync_interval() -> int:
    try:
        return min(3600, max(2, int(os.environ.get("CLUSTER_SYNC_INTERVAL", "30"))))
    except ValueError:
        return 30


CLUSTER = cluster.ConfStore(os.path.join(CFG.data_dir, "cluster.conf"), _sync_interval())
CLUSTER_LOCK = threading.RLock()   # changes to the pairing
WAKE = threading.Event()           # wakes the redundancy worker early
NONCES = cluster.NonceCache()
SYNC = cluster.SyncStatus()
MIRROR_LOCK = threading.Lock()
STATIC = os.path.join(os.path.dirname(__file__), "static")
COOKIE = "sc_session"
OIDC_COOKIE = "sc_oidc"

# --- polling supply levels in the background ---------------------------------

_markers: dict[str, dict[str, Any]] = {}
_markers_lock = threading.Lock()
_stop = threading.Event()


# The configuration file (CONFIG_FILE), read and checked by the start script; "" = none
FILE = configfile.Applier(sys.modules[__name__], os.environ.get("SPOOLCENTER_CONFIG", ""))


def refresh_markers(names: list[str] | None = None) -> None:
    try:
        printers = CUPS.printers()
    except CupsError:
        return
    todo = [p for p in printers if (names is None or p["name"] in names)
            and p["device_uri"].startswith(("ipp://", "ipps://", "socket://"))]
    if not todo:
        return
    conf = monitor.load(DB)

    def poll(p: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
        uri = p["device_uri"]
        try:
            dev = device.poll_socket(uri) if uri.startswith("socket://") else device.poll_markers(uri)
            if dev and dev["reachable"]:
                dev = monitor.merge(dev, snmp.details(_uri_parts(uri)[1], monitor.access(conf, p["name"])), last_answer(p["name"]))
            return p["name"], dev
        except Exception:  # one odd printer must not stop the others
            log.exception("Polling %s failed", p["name"])
            return p["name"], None

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(poll, todo))
    now = int(time.time())
    for name, data in results:
        if data:
            monitor.record(DB, name, data)
    with _markers_lock:
        known = {p["name"] for p in printers}
        for name in list(_markers):
            if name not in known:
                del _markers[name]
        for name, data in results:
            if data is not None:
                _markers[name] = {**data, "updated": now}


def _poller() -> None:
    _stop.wait(5)
    while not _stop.is_set():
        try:
            refresh_markers()
        except Exception:  # the background worker must never die
            log.exception("Polling supply levels failed")
        try:
            AUTH.cleanup()
        except Exception:
            log.exception("Removing expired sessions failed")
        _stop.wait(CFG.poll_interval)


def _warm_drivers() -> None:
    try:
        CUPS.drivers()  # the first "lpinfo -m" can take a few seconds
    except CupsError:
        pass


def _complete_device_ids() -> None:
    """Once after the start: queues created by older versions may lack manufacturer / model in their
    device ID, which Windows needs to set them up (see cups.complete_device_id)."""
    for _ in range(90):
        if CUPS.alive():
            break
        if _stop.wait(2):
            return
    else:
        return
    try:
        printers = CUPS.printers()
    except CupsError:
        return
    for p in printers:
        if p["is_class"] or _stop.is_set():
            continue
        try:
            with MIRROR_LOCK:  # not while the standby server is copying queues
                if CUPS.complete_device_id(p["name"]):
                    log.info("Printer %s: manufacturer and model added to the device ID", p["name"])
        except CupsError as exc:
            log.warning("Printer %s: device ID not completed (%s)", p["name"], exc.key)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    first_start_defaults()
    monitor.apply(DB)
    write_print_conf()
    FILE.start()
    code = AUTH.ensure_setup_code()
    if code:
        log.warning("=" * 60)
        log.warning("First-time setup: setup code  %s", code)
        log.warning("Also stored in %s/%s", CFG.data_dir, SETUP_CODE_FILE)
        log.warning("=" * 60)
    threading.Thread(target=_poller, name="poller", daemon=True).start()
    threading.Thread(target=SAVER.run, args=(_stop,), name="backup", daemon=True).start()
    threading.Thread(target=MAILER.run, args=(_stop,), name="mail", daemon=True).start()
    threading.Thread(target=UPDATES.run, args=(_stop,), name="updates", daemon=True).start()
    threading.Thread(target=_warm_drivers, name="drivers", daemon=True).start()
    threading.Thread(target=_complete_device_ids, name="device-ids", daemon=True).start()
    c = CLUSTER.get()
    if c.configured:
        log.info("Redundancy: %s server, partner %s, floating address %s",
                 c.role, c.peer_display or "(none yet)", c.vip_cidr)
    threading.Thread(target=_cluster_worker, name="cluster", daemon=True).start()
    yield
    _stop.set()
    SEARCH.stop()
    WAKE.set()


app = FastAPI(title="Spool Center", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")


def lang(request: Request) -> str:
    return pick_lang(request.headers.get("x-lang"), request.headers.get("accept-language"))


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response: Response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    # Everything the interface loads is its own; other sites may neither embed nor read it
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if response.headers.get("content-type", "").startswith("text/html"):
        # only pages embed anything; files such as the PDF manual stay viewable in every browser
        response.headers["Cross-Origin-Embedder-Policy"] = "require-corp"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# Without TLS on an HTTPS port only these are answered (app/serve.py lets the connection through):
# the health check from the container itself and the printer list for the Group Policy agent
PLAIN_PATHS = {"/healthz", "/deploy/printers.json"}


@app.middleware("http")
async def plain_only_for_public_paths(request: Request, call_next):
    """A plain connection let through for one of PLAIN_PATHS must not reach anything else (keep-alive:
    later requests on the same connection)."""
    if CFG.web_https and request.url.scheme != "https" and request.url.path not in PLAIN_PATHS:
        return PlainTextResponse("Use https://\n", status_code=403)
    return await call_next(request)


@app.exception_handler(AppError)
async def app_error(request: Request, exc: AppError) -> JSONResponse:
    status = exc.status if 400 <= exc.status < 600 else 400
    return JSONResponse({"detail": exc.text(lang(request))}, status_code=status)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    fields = ", ".join(str((e.get("loc") or ["?"])[-1]) for e in exc.errors())[:200]
    return JSONResponse({"detail": tr("input_invalid", lang(request), fields=fields)}, status_code=422)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return JSONResponse({"detail": str(exc.detail)}, status_code=exc.status_code)


# --- helpers ---------------------------------------------------------------------

def client_ip(request: Request) -> str:
    if CFG.trust_proxy:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            # The proxy appends the address it sees; everything left of it comes from the client.
            return fwd.split(",")[-1].strip()[:64]
    return request.client.host if request.client else "?"


def _address_group(ip: str) -> str:
    """For the sign-in limits: an IPv6 client usually owns a whole /64, so it counts as one address."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def is_https(request: Request) -> bool:
    if CFG.trust_proxy and request.headers.get("x-forwarded-proto", "").lower() == "https":
        return True
    return request.url.scheme == "https"


def _host_only(hostheader: str) -> str:
    h = (hostheader or "").strip()
    if h.startswith("["):
        return h[1:h.find("]")] if "]" in h else ""
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def check_origin(request: Request) -> None:
    """Foreign web pages must not trigger changes (in addition to the CSRF token)."""
    origin = request.headers.get("origin") or request.headers.get("referer") or ""
    if not origin:
        return  # e.g. curl; CSRF token or JSON requirement still protect
    m = re.match(r"^https?://([^/]+)", origin)
    host = request.headers.get("x-forwarded-host") if CFG.trust_proxy else None
    host = host or request.headers.get("host", "")
    if not m or m.group(1).lower() != host.lower():
        raise AppError("foreign_origin", status=403)


def require_json(request: Request) -> None:
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise AppError("json_required", status=415)


def token_session(request: Request) -> Session | None:
    """The API token of a request, None without an Authorization header. A browser never adds that header
    by itself, so no other web page can use a token: neither origin nor CSRF token are needed."""
    header = request.headers.get("authorization", "")
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    s = AUTH.token_session(value.strip()) if scheme.lower() == "bearer" else None
    if not s:
        raise AppError("token_invalid", status=401)
    if s.read_only and request.method not in ("GET", "HEAD"):
        raise AppError("token_read_only", status=403)
    return s


def session(request: Request) -> Session:
    t = token_session(request)
    if t:
        return t
    s = AUTH.get_session(request.cookies.get(COOKIE))
    if not s:
        raise AppError("login_required", status=401)
    if request.method not in ("GET", "HEAD"):
        check_origin(request)
        if not hmac.compare_digest(request.headers.get("x-csrf-token", "").encode(), s.csrf.encode()):
            raise AppError("csrf", status=403)
    return s


def person(s: Session = Depends(session)) -> Session:
    """Somebody at the web interface: a token must not create tokens or change how people sign in."""
    if s.source == "token":
        raise AppError("token_not_here", status=403)
    return s


def writable(s: Session = Depends(session)) -> Session:
    """Configuration changes: with redundancy only on the active server."""
    c = CLUSTER.get()
    if c.configured:
        state, _ = cluster.local_state()
        if state == "standby":
            raise AppError("cluster_standby", status=409, active=c.vip)
        if state != "active":
            raise AppError("cluster_not_ready", status=409, state=state)
    return s


def config_revision() -> float:
    try:
        return float(DB.get_internal("config_revision", 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def config_changed() -> None:
    """Marks the configuration as changed, so the standby server fetches it."""
    DB.set_internal("config_revision", max(time.time(), config_revision() + 0.001))


def public_host(request: Request) -> str:
    configured = DB.get_settings().get("public_host") or ""
    if configured:
        return configured
    c = CLUSTER.get()
    if c.configured:
        return c.vip  # clients always print to the floating address
    host = _host_only(request.headers.get("host", ""))
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return host if device.HOST_RE.fullmatch(host or "") else "SERVER"


# --- pages -------------------------------------------------------------------------

def _index_html() -> str:
    """index.html with a content hash on the asset links, so browsers fetch changed files after an update."""
    digest = hashlib.sha256()
    for name in ("app.css", "i18n.js", "md.js", "app.js", "help/manual.en.md", "help/manual.de.md"):
        with open(os.path.join(STATIC, name), "rb") as f:
            digest.update(f.read())
    with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as f:
        return f.read().replace("@ASSETS@", digest.hexdigest()[:12])


INDEX_HTML = _index_html()


@app.get("/", include_in_schema=False)
def index() -> HTMLResponse:
    return HTMLResponse(INDEX_HTML, headers={"Cache-Control": "no-cache"})


@app.get("/healthz", include_in_schema=False)
def healthz() -> PlainTextResponse:
    up = CUPS.alive()
    return PlainTextResponse("ok" if up else "cups down", status_code=200 if up else 503)


# --- authentication ------------------------------------------------------------------

class SetupIn(BaseModel):
    code: str = Field(max_length=40)
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class PasswordIn(BaseModel):
    current: str = Field(max_length=256)
    new: str = Field(max_length=256)


def _set_cookie(resp: Response, request: Request, token: str) -> None:
    resp.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=is_https(request),
                    max_age=24 * 3600, path="/")


@app.get("/api/state")
def state(request: Request) -> dict[str, Any]:
    s = AUTH.get_session(request.cookies.get(COOKIE))
    return {
        "version": config.VERSION,
        # signing in with OpenID Connect works without a local admin
        "setup_required": AUTH.setup_required() and not AUTH.oidc_conf(),
        "authenticated": bool(s),
        "user": s.username if s else None,
        "source": s.source if s else None,
        "csrf": s.csrf if s else None,
        "ldap": ad_conf().login_enabled,
        "oidc": {"label": (AUTH.oidc_conf() or {}).get("label", "")} if AUTH.oidc_conf() else None,
        "license": "AGPL-3.0-or-later",
        "source_url": CFG.source_url,
        "cluster": _cluster_brief() if s else None,
        "update": UPDATES.view() if s else None,
    }


@app.post("/api/setup")
def setup(body: SetupIn, request: Request) -> JSONResponse:
    require_json(request)
    check_origin(request)
    ip = client_ip(request)
    wait = AUTH.limiter.attempt(f"ip:{ip}", "setup")   # counted before the check (parallel requests)
    if wait:
        raise AppError("too_many_attempts", status=429, seconds=wait)
    AUTH.complete_setup(body.code, body.username.strip(), body.password)
    AUTH.limiter.success(f"ip:{ip}", "setup")
    log.info("Setup completed, admin %s", body.username.strip())
    token, s = AUTH.create_session(body.username.strip(), "local")
    resp = JSONResponse({"ok": True, "csrf": s.csrf, "user": s.username})
    _set_cookie(resp, request, token)
    return resp


@app.post("/api/login")
def login(body: LoginIn, request: Request) -> JSONResponse:
    require_json(request)
    check_origin(request)
    ip = client_ip(request)
    user = body.username.strip()
    where = _address_group(ip)
    keys = (f"ip:{where}", f"user:{user.lower()}@{where}")
    brake = (f"user:{user.lower()}",)
    # both checked before either counts: a refused try must not lock the admin's own address
    wait = max(AUTH.limiter.retry_after(*keys), AUTH.user_brake.retry_after(*brake))
    if not wait:
        wait = AUTH.limiter.attempt(*keys) or AUTH.user_brake.attempt(*brake)
    if wait:
        raise AppError("too_many_attempts", status=429, seconds=wait)
    found = AUTH.authenticate(user, body.password)
    if not found:
        # No user name: people type their password into that field by mistake
        log.warning("Failed login from %s", ip)
        raise AppError("bad_login", status=401)
    AUTH.limiter.success(*keys)
    AUTH.user_brake.success(*brake)
    source, user = found
    log.info("Login %s (%s) from %s", user, source, ip)
    token, s = AUTH.create_session(user, source)
    resp = JSONResponse({"ok": True, "csrf": s.csrf, "user": s.username})
    _set_cookie(resp, request, token)
    return resp


@app.post("/api/logout")
def logout(request: Request, s: Session = Depends(session)) -> JSONResponse:
    token = request.cookies.get(COOKIE)
    if token:
        AUTH.destroy_session(token)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


@app.post("/api/password")
def change_password(body: PasswordIn, request: Request, s: Session = Depends(session)) -> dict:
    if s.source != "local":
        raise AppError("password_ad")
    FILE.free("admin")
    ip = client_ip(request)
    wait = AUTH.limiter.attempt(f"pw:{ip}")
    if wait:
        raise AppError("too_many_attempts", status=429, seconds=wait)
    AUTH.change_local_password(body.current, body.new)
    AUTH.limiter.success(f"pw:{ip}")
    AUTH.destroy_other_sessions(request.cookies.get(COOKIE, ""))
    log.info("Password changed for %s", s.username)
    return {"ok": True}


# --- OpenID Connect ------------------------------------------------------------------

def _own_url(request: Request) -> str:
    """https://name:port as the browser sees this server (the provider only accepts registered ones)."""
    host = (request.headers.get("x-forwarded-host") if CFG.trust_proxy else None) or request.headers.get("host", "")
    if not re.fullmatch(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+)(:\d{1,5})?", host):
        raise AppError("oidc_url_invalid")
    return f"{'https' if is_https(request) else 'http'}://{host}"


def _redirect_uri(request: Request) -> str:
    return _own_url(request) + "/api/oidc/callback"


# Errors the sign-in page may show after coming back from the provider (nothing else is echoed)
def _oidc_failed(key: str) -> RedirectResponse:
    r = RedirectResponse("/?signin=" + urllib.parse.quote(key), status_code=303)
    r.delete_cookie(OIDC_COOKIE, path="/api/oidc")
    return r


@app.get("/api/oidc/login", include_in_schema=False)
def oidc_login(request: Request) -> Response:
    conf = AUTH.oidc_conf()
    if not conf:
        raise AppError("not_found", status=404)
    try:
        target, browser = OIDC.start(conf, _redirect_uri(request))
    except oidc.OidcError as exc:
        log.warning("OpenID Connect: %s %s", exc, exc.detail)
        return _oidc_failed(exc.key)
    r = RedirectResponse(target, status_code=303)
    # "lax": the browser comes back from another site; the session cookie itself stays "strict"
    r.set_cookie(OIDC_COOKIE, browser, httponly=True, samesite="lax", secure=is_https(request),
                 max_age=oidc.FLOW_SECONDS, path="/api/oidc")
    return r


@app.get("/api/oidc/callback", include_in_schema=False)
def oidc_callback(request: Request, state: str = "", code: str = "", error: str = "") -> Response:
    if not AUTH.oidc_conf():
        raise AppError("not_found", status=404)
    try:
        user = OIDC.finish(state[:200], "" if error else code, request.cookies.get(OIDC_COOKIE, "")[:200])
    except oidc.OidcError as exc:
        log.warning("OpenID Connect sign-in from %s refused: %s %s", client_ip(request), exc, exc.detail)
        return _oidc_failed(exc.key)
    log.info("Login %s (oidc) from %s", user, client_ip(request))
    token, _ = AUTH.create_session(user, "oidc")
    r = RedirectResponse("/", status_code=303)
    r.delete_cookie(OIDC_COOKIE, path="/api/oidc")
    _set_cookie(r, request, token)
    return r


def _oidc_view(request: Request) -> dict[str, Any]:
    return {**oidc.public(AUTH.oidc_conf()), "redirect_uri": _redirect_uri(request), "https": is_https(request)}


@app.get("/api/oidc")
def get_oidc(request: Request, s: Session = Depends(session)) -> dict:
    return _oidc_view(request)


class OidcIn(BaseModel):
    issuer: str = Field(max_length=500)
    client_id: str = Field(max_length=255)
    client_secret: str | None = Field(default=None, max_length=1000)   # None = keep the stored one
    admin_group: str = Field(max_length=500)
    groups_claim: str = Field(default="", max_length=100)
    username_claim: str = Field(default="", max_length=100)
    scopes: str = Field(default="", max_length=500)
    label: str = Field(default="", max_length=40)
    ca_pem: str | None = Field(default=None, max_length=200_000)       # None = keep the stored one


@app.put("/api/oidc")
def put_oidc(body: OidcIn, request: Request, s: Session = Depends(person)) -> dict:
    """Stored only if the provider answers: a typo must not end in a sign-in button that goes nowhere."""
    FILE.free("oidc")
    old = AUTH.oidc_conf() or {}
    data = body.model_dump()
    if data["ca_pem"] is None:
        data["ca_pem"] = old.get("ca_pem", "")
    conf = oidc.clean(data, keep_secret=old.get("client_secret", ""))
    try:
        oidc.discover(conf)
    except oidc.OidcError as exc:
        log.warning("OpenID Connect: %s %s", exc, exc.detail)
        raise
    DB.set_internal("oidc", conf)
    log.info("%s: OpenID Connect set up (%s)", s.username, conf["issuer"])
    return _oidc_view(request)


@app.delete("/api/oidc")
def delete_oidc(request: Request, s: Session = Depends(person)) -> dict:
    FILE.free("oidc")
    DB.set_internal("oidc", None)
    log.info("%s: OpenID Connect switched off", s.username)
    return _oidc_view(request)


# --- what is new after an update --------------------------------------------------------

def _news_seen() -> dict[str, str]:
    seen = DB.get_internal("news_seen")
    return seen if isinstance(seen, dict) else {}


@app.get("/api/news")
def get_news(request: Request, s: Session = Depends(session)) -> dict:
    return news.view(_news_seen().get(s.username.lower()) or DB.get_internal("news_base"), lang(request))


@app.post("/api/news/seen")
def news_seen(s: Session = Depends(person)) -> dict:
    seen = {**_news_seen(), s.username.lower(): news.latest()}
    DB.set_internal("news_seen", dict(list(seen.items())[-500:]))
    return {"ok": True}


# --- API tokens ------------------------------------------------------------------------

class TokenIn(BaseModel):
    name: str = Field(max_length=40)
    scope: str = Field(max_length=10)
    days: int = Field(default=0, ge=0, le=3650)    # 0 = does not expire


@app.post("/api/update/check")
def update_check(s: Session = Depends(person)) -> dict:
    """ "Check now": asks right away instead of waiting for the daily look."""
    if not UPDATES.check():
        raise AppError("update_no_answer", status=502)
    return UPDATES.view()


@app.get("/api/tokens")
def list_tokens(s: Session = Depends(person)) -> dict:
    return {"tokens": AUTH.tokens()}


@app.post("/api/tokens")
def create_token(body: TokenIn, s: Session = Depends(person)) -> dict:
    token = AUTH.create_token(body.name, body.scope, body.days)
    log.info("%s: API token %s created (%s)", s.username, body.name.strip(), body.scope)
    return {"token": token}


@app.delete("/api/tokens/{tid}")
def delete_token(tid: int, s: Session = Depends(person)) -> dict:
    name = AUTH.delete_token(tid)
    log.info("%s: API token %s deleted", s.username, name)
    return {"ok": True}


# --- printers ------------------------------------------------------------------------

GENERIC_MODELS = ("Local Raw Printer", "Generic PostScript Printer")


def driver_of(p: dict[str, Any], meta: dict[str, Any] | None = None,
              installed: list[tuple[str, str]] | None = None) -> tuple[str, str]:
    """(driver, ppd) of a queue: the stored one, or – for queues without extra data (made by hand, by an
    older version, or after a failed step) – what CUPS reports as its make and model. ("", "") = unknown.
    installed: the driver list to look models up in (default: the cached one, so page views never wait
    for "lpinfo -m")."""
    meta = DB.queue_meta(p["name"]) if meta is None else meta
    if meta and meta.get("driver"):
        return meta["driver"], meta.get("ppd", "") if meta["driver"] == "model" else ""
    made = str(p.get("cups_model", p.get("model", "")) or "")
    if made == "Local Raw Printer":
        return "raw", ""
    if made == "Generic PostScript Printer":
        return "postscript", ""
    if made.endswith("IPP Everywhere") and p.get("device_uri", "").startswith("ipp"):
        return "everywhere", ""
    if made:
        for ppd, desc in installed if installed is not None else CUPS.drivers_cached():
            if desc == made:
                return "model", ppd
    return "", ""


def model_from_driver(name: str) -> str:
    """The printer's model out of a model driver's name, for printers that do not tell it themselves:
    "HP LaserJet 1320 Series, hpcups 3.23.12" → "HP LaserJet 1320 Series"."""
    name = re.split(r",| Foomatic/| - CUPS\+| \(recommended\)", name, maxsplit=1)[0]
    return " ".join(name.split())[:120]


# Defaults of each queue (duplex, colour, paper, tray) for the overview. Reading them means fetching
# the printer description from CUPS, so they are kept until the configuration changes (every change
# made here or taken from the partner server changes the revision) or for five minutes at most.
_defaults_cache: dict[str, tuple[float, float, dict[str, str]]] = {}
_defaults_lock = threading.Lock()


def queue_defaults(name: str) -> dict[str, str]:
    rev, now = config_revision(), time.time()
    with _defaults_lock:
        hit = _defaults_cache.get(name)
    if hit and hit[0] == rev and now - hit[1] < 300:
        return hit[2]
    try:
        defaults = CUPS.options(name).get("defaults") or {}
    except CupsError:
        defaults = hit[2] if hit else {}
    with _defaults_lock:
        _defaults_cache[name] = (rev, now, defaults)
    return defaults


def last_answer(name: str) -> dict[str, Any] | None:
    """What the printer itself said when it was last asked."""
    with _markers_lock:
        return _markers.get(name)


def _enrich(printers: list[dict[str, Any]], request: Request) -> list[dict[str, Any]]:
    host, only_tls = public_host(request), encrypted_only()
    with _markers_lock:
        cache = dict(_markers)
    for p in printers:
        meta = DB.queue_meta(p["name"]) or {}
        p["driver"] = driver_of(p, meta)[0]
        p["driver_name"] = p["model"]  # what CUPS reports is the driver's name
        dev = cache.get(p["name"]) or {}
        p["reasons"] = device.current_reasons(p, dev)
        if meta.get("model"):
            p["model"] = meta["model"]
        elif dev.get("model"):
            p["model"] = dev["model"]
        elif p["model"].endswith("IPP Everywhere") or p["model"] in GENERIC_MODELS or p["driver"] == "":
            p["model"] = ""  # only the driver's name is known, shown separately
        elif p["driver"] == "model":
            p["model"] = model_from_driver(p["model"])
        p["client_url"] = winscript.client_url(host, CFG.cups_port, p["name"], only_tls)
        p["managed"] = p["name"] in FILE.printers
        p["groups"] = DB.queue_groups(p["name"])
        p["device"] = cache.get(p["name"])
        p["lately"] = monitor.lately(DB, p["name"], dev)
        p["defaults"] = {} if p["driver"] == "raw" else queue_defaults(p["name"])
    return printers


def _find(name: str) -> dict[str, Any]:
    for p in CUPS.printers():
        if p["name"] == name:
            return p
    raise AppError("queue_not_found", status=404)


@app.get("/api/printers")
def list_printers(request: Request, s: Session = Depends(session)) -> dict:
    printers = CUPS.printers()
    return {"printers": _enrich(printers, request), "public_host": public_host(request),
            "cups_port": CFG.cups_port, "ad_directory": ad_conf().directory_enabled,
            "encrypted_only": encrypted_only()}


class ProbeIn(BaseModel):
    host: str = Field(max_length=255)


@app.post("/api/probe")
def probe(body: ProbeIn, s: Session = Depends(session)) -> dict:
    try:
        info = look_at(body.host)
    except device.DeviceError as exc:
        exc.status = 422
        raise
    found = suggested_driver(info)
    return {**info, "suggested": {"driver": found[0], "ppd": found[1], "name": found[2]} if found else None}


def suggested_driver(info: dict[str, Any]) -> tuple[str, str, str] | None:
    """(driver, ppd, name) for a printer that was asked with look_at; None if there is no sure answer."""
    if info["driverless"]:
        return "everywhere", "", ""
    try:
        made = driver_for(CUPS.drivers(), info["model"])
    except CupsError:
        made = None
    if made:
        return "model", made[0], made[1]
    if info["kind"] == "ipp":
        return "model", "driverless:" + info["uri"], f"{info['model'] or 'IPP'}, driverless, cups-filters"
    return None


def look_at(host: str) -> dict[str, Any]:
    """device.probe, and for a printer without IPP also model and location by SNMP."""
    info = device.probe(host)
    if info["kind"] == "socket" and info["port"] == 9100:
        # raw printing tells nothing about the printer; SNMP usually knows its model
        try:
            address = socket.getaddrinfo(info["host"], None, type=socket.SOCK_STREAM)[0][4][0]
        except OSError:
            return info
        more = snmp.identify(str(address)) or {}
        info["model"] = str(more.get("model") or "")
        info["location"] = str(more.get("location") or "")
    return info


# --- SNMP access and e-mails about the printers ---

class SnmpUserIn(BaseModel):
    user: str = Field(default="", max_length=32)
    auth: str = Field(default="", max_length=10)
    auth_password: str = Field(default="", max_length=128)
    priv: str = Field(default="", max_length=10)
    priv_password: str = Field(default="", max_length=128)


class SnmpIn(BaseModel):
    communities: list[str] = Field(max_length=20)
    users: list[SnmpUserIn] = Field(max_length=20)


class SnmpOwnIn(BaseModel):
    mode: str = Field(max_length=10)
    community: str = Field(default="", max_length=64)
    user: SnmpUserIn = Field(default_factory=SnmpUserIn)


class SnmpTestIn(BaseModel):
    host: str = Field(max_length=255)


# Communities are passwords in a way: only for people, not for API tokens
@app.get("/api/snmp")
def get_snmp(s: Session = Depends(person)) -> dict:
    return monitor.view(monitor.load(DB))


@app.put("/api/snmp")
def put_snmp(body: SnmpIn, s: Session = Depends(writable)) -> dict:
    person(s)
    conf = monitor.load(DB)
    monitor.store(DB, {**conf, **monitor.clean(body.model_dump(), conf)})
    config_changed()
    log.info("%s: SNMP settings changed", s.username)
    threading.Thread(target=refresh_markers, daemon=True).start()
    return monitor.view(monitor.load(DB))


@app.post("/api/snmp/test")
def test_snmp(body: SnmpTestIn, s: Session = Depends(person)) -> dict:
    """Asks one address with the stored settings."""
    host = device.normalize_host(body.host)
    try:
        address = str(socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)[0][4][0])
    except (OSError, UnicodeError) as exc:
        raise device.DeviceError("probe_name_unknown", host=host) from exc
    who = snmp.identify(address)
    if not who:
        raise AppError("snmp_no_answer", host=host)
    more = (snmp.details(address) if who["printer"] else None) or {}
    return {**who, "pages": more.get("pages"), "serial": more.get("serial", ""), "supplies": len(more.get("markers") or [])}


@app.get("/api/printers/{name}/snmp")
def get_printer_snmp(name: str, s: Session = Depends(person)) -> dict:
    _find(name)
    return monitor.view_own(monitor.load(DB), name)


@app.put("/api/printers/{name}/snmp")
def put_printer_snmp(name: str, body: SnmpOwnIn, s: Session = Depends(writable)) -> dict:
    person(s)
    _find(name)
    conf = monitor.load(DB)
    own = monitor.clean_own(body.model_dump(), conf["printers"].get(name))
    if own != conf["printers"].get(name):
        conf["printers"].pop(name, None)
        if own:
            conf["printers"][name] = own
        monitor.store(DB, conf)
        config_changed()
        log.info("%s: SNMP access of %s changed (%s)", s.username, name, body.mode)
        threading.Thread(target=refresh_markers, args=([name],), daemon=True).start()
    return monitor.view_own(monitor.load(DB), name)


class MailIn(BaseModel):
    host: str = Field(max_length=255)
    port: int
    security: str = Field(max_length=10)
    verify: bool = True
    username: str = Field(default="", max_length=255)
    password: str = Field(default="", max_length=255)       # empty = keep the stored one
    sender: str = Field(max_length=255)
    recipients: list[str] = Field(max_length=50)
    report: str = Field(default="off", max_length=10)
    weekday: int = 0
    hour: int = 7
    supplies: bool = False
    threshold: int = 10
    faults: bool = False
    lang: str = Field(default="en", max_length=2)


@app.get("/api/mail")
def get_mail(s: Session = Depends(person)) -> dict:
    return mailer.view(DB)


@app.put("/api/mail")
def put_mail(body: MailIn, s: Session = Depends(writable)) -> dict:
    person(s)
    old = mailer.load(DB) or {}
    conf = mailer.clean(body.model_dump(), old)
    DB.set_internal(mailer.KEY, {**conf, "rev": _next_rev(mailer.KEY)})
    MAILER.start(conf)
    config_changed()
    log.info("%s: e-mail settings changed", s.username)
    return mailer.view(DB)


@app.delete("/api/mail")
def delete_mail(s: Session = Depends(writable)) -> dict:
    person(s)
    DB.set_internal(mailer.KEY, {"rev": _next_rev(mailer.KEY)})
    DB.set_internal(mailer.STATE, {})
    config_changed()
    log.info("%s: e-mail settings removed", s.username)
    return mailer.view(DB)


@app.post("/api/mail/test")
def test_mail(s: Session = Depends(person)) -> dict:
    """Sends the report now, with the stored settings."""
    conf = mailer.load(DB)
    if not conf:
        raise AppError("mail_not_set")
    MAILER.report_now(conf)
    log.info("%s: printer report sent by hand", s.username)
    return mailer.view(DB)


def _next_rev(key: str) -> int:
    raw = DB.get_internal(key)
    return max(int(time.time()), int((raw or {}).get("rev") or 0) + 1 if isinstance(raw, dict) else 0)


def _mail_printers() -> list[dict[str, Any]]:
    with _markers_lock:
        cache = dict(_markers)
    out = []
    for p in CUPS.printers():
        if p["is_class"]:
            continue
        meta, dev = DB.queue_meta(p["name"]) or {}, cache.get(p["name"])
        out.append({"name": p["name"], "display": p["display"], "location": p["location"], "device": dev,
                    "model": meta.get("model") or (dev or {}).get("model") or "", "lately": monitor.lately(DB, p["name"], dev or {})})
    return out


def _in_charge() -> bool:
    return not CLUSTER.get().configured or cluster.local_state()[0] == "active"


def _mail_link() -> str:
    c = CLUSTER.get()
    host = DB.get_settings().get("public_host") or (c.vip if c.configured else "")
    if not host:
        return ""
    return f"{'https' if CFG.web_https else 'http'}://{f'[{host}]' if ':' in host else host}:{CFG.web_port}/"


MAILER = mailer.Mailer(DB, _mail_printers, _in_charge, _mail_link)


# --- searching the network for printers ---

class SearchIn(BaseModel):
    networks: str = Field(max_length=500)


def _printer_hosts() -> list[str]:
    out = []
    for p in CUPS.printers():
        try:
            out.append(_uri_parts(p["device_uri"])[1])
        except device.DeviceError:
            continue
    return out


@app.get("/api/search")
def search_state(s: Session = Depends(session)) -> dict:
    hosts = _printer_hosts()
    view = SEARCH.view(hosts)
    if not view["networks"]:
        last = DB.get_internal("search_networks")
        view["networks"] = last if isinstance(last, str) and last else ", ".join(
            discover.suggested(hosts))
    return view


@app.post("/api/search")
def search_start(body: SearchIn, s: Session = Depends(writable)) -> dict:
    networks = body.networks.strip()
    total = SEARCH.start(networks, _printer_hosts())
    DB.set_internal("search_networks", networks)
    log.info("%s: search for printers in %s (%d addresses)", s.username, networks, total)
    return {"ok": True, "total": total}


@app.delete("/api/search")
def search_stop(s: Session = Depends(writable)) -> dict:
    SEARCH.stop()
    return {"ok": True}


@app.get("/api/drivers")
def drivers(q: str = "", s: Session = Depends(session)) -> dict:
    return {"drivers": search_drivers(CUPS.drivers(), q[:100])}


# AD group names as Windows and the Mac know them: the pre-Windows 2000 name (sAMAccountName) without
# domain. The characters below are not allowed there; "|" also separates the names in the Mac script.
GROUP_RE = re.compile(r'^[^\\/"\[\]:;|=,+*?<>@\x00-\x1f\x7f]{1,120}$')
MAX_GROUPS = 20


def clean_groups(groups: list[str] | None) -> list[str]:
    """Checked AD group names: trimmed, empty ones dropped, the same name (any case) only once."""
    out: list[str] = []
    for raw in groups or []:
        g = str(raw).strip()
        if not g:
            continue
        if not GROUP_RE.match(g) or not g.strip(". "):
            raise AppError("group_invalid", group=g[:60])
        if g.lower() not in (x.lower() for x in out):
            out.append(g)
    if len(out) > MAX_GROUPS:
        raise AppError("group_too_many", max=MAX_GROUPS)
    return out


def _stored_groups(value: Any) -> list[str]:
    """Groups from a backup or the partner server: invalid names are left out, not fatal."""
    out: list[str] = []
    for g in value if isinstance(value, list) else []:
        if not isinstance(g, str):
            continue
        try:
            out += clean_groups([g])
        except AppError:
            continue
    return clean_groups(out[:MAX_GROUPS])


class PrinterIn(BaseModel):
    name: str = Field(max_length=63)
    display: str = Field(max_length=80)
    location: str = Field(default="", max_length=120)
    host: str = Field(max_length=255)
    kind: str = Field(pattern="^(ipp|socket)$")
    port: int = Field(ge=1, le=65535)
    path: str = Field(default="", max_length=200)
    tls: bool = False
    driver: str = Field(max_length=20)
    ppd: str = Field(default="", max_length=255)
    shared: bool = False
    model: str = Field(default="", max_length=120)
    defaults: dict[str, str] = Field(default_factory=dict)
    groups: list[str] = Field(default_factory=list, max_length=50)


def build_uri(host: str, kind: str, port: int, path: str, tls: bool) -> str:
    h = device.normalize_host(host)
    hp = f"[{h}]" if ":" in h else h
    if kind == "socket":
        return f"socket://{hp}:{port}"
    if not device.PATH_RE.match(path or "/"):
        raise device.DeviceError("path_invalid")
    return f"{'ipps' if tls else 'ipp'}://{hp}:{port}{path or '/'}"


def _clean_defaults(d: dict[str, str], driver: str = "") -> dict[str, str]:
    out = {k: v for k, v in (d or {}).items() if k in DEFAULT_KEYS and v}
    if driver and driver != "raw" and "media" not in out and CFG.paper_media:
        out["media"] = CFG.paper_media  # drivers often default to Letter
    return out


@app.post("/api/printers")
def add_printer(body: PrinterIn, s: Session = Depends(writable)) -> dict:
    if body.driver not in DRIVERS:
        raise AppError("driver_unknown")
    if FILE.exact:
        raise AppError("managed", status=409)    # the next look at the file would remove it again
    groups = clean_groups(body.groups)   # before anything is created
    uri = build_uri(body.host, body.kind, body.port, body.path, body.tls)
    ppd = body.ppd if body.driver == "model" else ""
    skipped = CUPS.add(body.name, body.display.strip(), body.location.strip(), uri, body.driver,
                       body.shared, _clean_defaults(body.defaults, body.driver), ppd)
    DB.set_queue_meta(body.name, body.driver, int(time.time()), body.model.strip()[:120], ppd)
    DB.set_queue_groups(body.name, groups)
    DB.continue_generation(body.name)
    config_changed()
    log.info("%s: queue %s created (%s, %s %s)", s.username, body.name, uri, body.driver, ppd)
    threading.Thread(target=refresh_markers, args=([body.name],), daemon=True).start()
    return {"ok": True, "skipped": skipped}


class PrinterUpdate(BaseModel):
    name: str = Field(default="", max_length=63)     # empty = keep the queue name
    display: str = Field(max_length=80)
    location: str = Field(default="", max_length=120)
    shared: bool
    defaults: dict[str, str] = Field(default_factory=dict)
    driver: str = Field(default="", max_length=20)   # empty = keep the driver
    ppd: str = Field(default="", max_length=255)
    groups: list[str] | None = Field(default=None, max_length=50)   # None = keep the AD groups
    model: str | None = Field(default=None, max_length=120)   # None = keep, empty = automatic


@app.put("/api/printers/{name}")
def update_printer(name: str, body: PrinterUpdate, s: Session = Depends(writable)) -> dict:
    current = _find(name)
    FILE.free_printer(name)
    CUPS.check_defaults(body.defaults)  # before anything changes: a bad value must not leave half a change
    groups = clean_groups(body.groups) if body.groups is not None else None
    new_name = body.name.strip() or name
    if new_name != name:
        try:
            CUPS.rename(name, new_name)
        finally:
            config_changed()
        DB.rename_queue(name, new_name)
        DB.continue_generation(new_name)
        log.info("%s: queue %s renamed to %s", s.username, name, new_name)
        name, current = new_name, _find(new_name)
        threading.Thread(target=refresh_markers, args=([name],), daemon=True).start()
    defaults = _clean_defaults(body.defaults)
    if body.driver:
        meta = DB.queue_meta(name) or {}
        ppd = body.ppd if body.driver == "model" else ""
        if body.driver != meta.get("driver") or ppd != meta.get("ppd", ""):
            CUPS.change_driver(name, body.driver, ppd, current["device_uri"])
            DB.set_queue_meta(name, body.driver, int(time.time()), None, ppd)
            DB.set_queue_generation(name, DB.queue_generation(name) + 1)  # other options on the computers
            defaults = _clean_defaults(body.defaults, body.driver)  # new driver, new defaults
            log.info("%s: driver of %s changed to %s %s", s.username, name, body.driver, ppd)
    try:
        if body.model is not None:
            meta = DB.queue_meta(name) or {}
            text = " ".join("".join(c if c.isprintable() else " " for c in body.model).split())
            if text != meta.get("model", ""):
                driver, ppd = driver_of(current, meta) if not body.driver else (meta["driver"], meta["ppd"])
                DB.set_queue_meta(name, driver, int(time.time()), text, ppd)
        if groups is not None and groups != DB.queue_groups(name):
            DB.set_queue_groups(name, groups)
            log.info("%s: AD groups of %s: %s", s.username, name, ", ".join(groups) or "(all computers)")
        skipped = CUPS.modify(name, body.display.strip(), body.location.strip(), body.shared,
                              defaults if body.driver != "raw" else {})
    finally:
        config_changed()
    log.info("%s: queue %s changed", s.username, name)
    return {"ok": True, "skipped": skipped, "name": name}


def _generation(p: dict[str, Any]) -> int:
    try:
        return min(1_000_000, max(1, int(p.get("generation") or 1)))
    except (TypeError, ValueError):
        return 1


@app.post("/api/printers/{name}/reread")
def reread_printer(name: str, s: Session = Depends(writable)) -> dict:
    """The device was swapped (same address, other model, more trays …): read its description again.

    Driverless queues ask the device again, the others get a fresh copy of their driver's
    description; defaults that still exist are kept. The printer's version goes up, so Windows
    scripts created from now on set it up anew on the computers (with its new trays and options).
    """
    current = _find(name)
    meta = DB.queue_meta(name) or {}
    driver, ppd = driver_of(current, meta)
    if not driver:
        driver = "everywhere" if current["device_uri"].startswith("ipp") else "raw"
    skipped: list[str] = []
    try:
        if driver != "raw":
            before = _safe_options(name)
            try:
                CUPS.change_driver(name, driver, ppd, current["device_uri"])
            except CupsError as exc:
                # the old description is still in place; supply levels do not depend on it
                threading.Thread(target=refresh_markers, args=([name],), daemon=True).start()
                if exc.key == "ppd_failed":
                    raise AppError("reread_failed") from exc
                raise
            skipped = CUPS.apply_defaults(name, before)
        model = None   # the new device's model, if it tells (otherwise the stored one stays)
        parsed = device.parse_device_uri(current["device_uri"])
        try:
            if parsed:  # an IPP queue: ask exactly its address, port and path
                scheme, host, port, path = parsed
                pa = device.get_attributes(host, port, path, scheme == "ipps", ["printer-make-and-model"])
                model = str(pa.get("printer-make-and-model") or "").strip()[:120] or None
            elif current["device_uri"].startswith("socket://"):
                # raw printing: many such printers also tell their model over IPP on port 631
                model = str(device.probe(_uri_parts(current["device_uri"])[1], 631).get("model") or "")[:120] or None
        except (AppError, ipp.IppError):
            pass
        DB.set_queue_meta(name, driver, int(time.time()), model, ppd)
        generation = DB.queue_generation(name) + 1
        DB.set_queue_generation(name, generation)
    finally:
        config_changed()
    log.info("%s: printer %s read again (version %d)", s.username, name, generation)
    threading.Thread(target=refresh_markers, args=([name],), daemon=True).start()
    return {"ok": True, "skipped": skipped, "generation": generation}


@app.get("/api/printers/{name}/options")
def printer_options(name: str, s: Session = Depends(session)) -> dict:
    p = _find(name)
    driver, ppd = driver_of(p)
    return {**CUPS.options(name), "driver": driver, "ppd": ppd, "driver_name": p["model"]}


class SharedIn(BaseModel):
    shared: bool


@app.post("/api/printers/{name}/shared")
def set_shared(name: str, body: SharedIn, s: Session = Depends(writable)) -> dict:
    _find(name)
    FILE.free_printer(name)
    CUPS.set_shared(name, body.shared)
    config_changed()
    log.info("%s: %s %s", s.username, name, "shared" if body.shared else "unshared")
    return {"ok": True}


@app.delete("/api/printers/{name}")
def delete_printer(name: str, s: Session = Depends(writable)) -> dict:
    _find(name)
    FILE.free_printer(name)
    CUPS.delete(name)
    DB.delete_queue(name)
    DB.remove_from_templates(name)
    config_changed()
    with _markers_lock:
        _markers.pop(name, None)
    log.info("%s: queue %s deleted", s.username, name)
    return {"ok": True}


class ActionIn(BaseModel):
    action: str = Field(max_length=20)
    target: str = Field(default="", max_length=63)


STATE_ACTIONS = ("pause", "resume", "reject", "accept")


@app.post("/api/printers/{name}/action")
def printer_action(name: str, body: ActionIn, s: Session = Depends(session)) -> dict:
    if body.action in STATE_ACTIONS:
        writable(s)
    printer = _find(name)
    result: dict[str, Any] = {"ok": True}
    if body.action == "test":
        if driver_of(printer)[0] == "raw":
            # CUPS's test page is a description for its filters: sent raw, it prints as garbage
            raise AppError("testpage_raw")
        result["job"] = CUPS.test_page(name)
    elif body.action == "refresh":
        refresh_markers([name])
    elif body.action == "move-jobs":
        _find(body.target)
        CUPS.move_jobs(name, body.target)
    else:
        CUPS.action(name, body.action)
        if body.action in STATE_ACTIONS:
            config_changed()
    log.info("%s: action %s on %s %s", s.username, body.action, name, result.get("job", ""))
    return result


# --- jobs -------------------------------------------------------------------------------

def _mask(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if DB.get_settings().get("hide_job_names"):
        for j in jobs:
            j["title"] = ""
    return jobs


def _with_hostnames(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Adds the client's host name (DNS or Bonjour) and a readable address."""
    names = hostnames.resolve_many([j["host"] for j in jobs])
    for j in jobs:
        raw = j["host"]
        j["host_name"] = names.get(raw, "")
        j["host"] = hostnames.display_address(raw)
    return jobs


@app.get("/api/jobs")
def list_jobs(which: str = "active", s: Session = Depends(session)) -> dict:
    if which not in ("active", "completed"):
        raise AppError("selection_invalid")
    jobs = _with_hostnames(CUPS.jobs("not-completed" if which == "active" else "completed"))
    return {"jobs": _mask(jobs), "titles_hidden": bool(DB.get_settings().get("hide_job_names"))}


@app.post("/api/jobs/{job_id}/action")
def job_action(job_id: int, body: ActionIn, s: Session = Depends(session)) -> dict:
    if body.action == "move":
        _find(body.target)
    CUPS.job_action(job_id, body.action, body.target)
    log.info("%s: job %d %s", s.username, job_id, body.action)
    return {"ok": True}


CSV_HEAD = {
    "en": "Job;Date;User;Host;Address;Printer;Pages;Sheets;Status;Document",
    "de": "Auftrag;Datum;Benutzer;Rechner;Adresse;Drucker;Seiten;Blatt;Status;Dokument",
}


@app.get("/api/log.csv")
def log_csv(request: Request, s: Session = Depends(session)) -> Response:
    jobs = _with_hostnames(_mask(CUPS.jobs("completed", limit=5000)))

    def cell(v: Any) -> str:
        t = str(v)
        if t[:1] in ("=", "+", "-", "@", "\t", "\r"):  # no formulas in spreadsheets
            t = "'" + t
        return '"' + t.replace('"', '""') + '"'

    lines = [CSV_HEAD[lang(request)]]
    for j in jobs:
        ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(j["completed"] or j["created"]))
        lines.append(";".join(cell(x) for x in (j["id"], ts, j["user"], j["host_name"], j["host"], j["printer"],
                                                 j["pages"], j["sheets"], j["state"], j["title"])))
    body = "﻿" + "\r\n".join(lines) + "\r\n"
    return Response(body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="print-log.csv"'})


# --- settings ---------------------------------------------------------------------------

class SettingsIn(BaseModel):
    public_host: str = Field(default="", max_length=255)
    hide_job_names: bool = True
    encrypted_only: bool | None = None    # None = keep (programs written for an older version)


def encrypted_only() -> bool:
    """None (new installations, until somebody decides) means: as soon as there is an own certificate.
    With the self-signed one Windows could not print at all."""
    value = DB.get_settings().get("encrypted_only")
    return bool(tls.CERTS and tls.CERTS.own) if value is None else value is True


def first_start_defaults() -> None:
    """New installations print encrypted by default; existing ones stay as they are."""
    if DB.one("SELECT 1 FROM settings WHERE key = 'encrypted_only'"):
        return
    fresh = AUTH.setup_required() and not DB.one("SELECT 1 FROM queues") and not DB.one("SELECT 1 FROM settings")
    DB.set_setting("encrypted_only", None if fresh else False)
    if fresh:
        DB.set_internal("news_base", news.latest())     # nothing is "new" to somebody who starts now


def write_print_conf() -> None:
    """Tells the start script, which owns the CUPS configuration, whether clients have to encrypt."""
    path = os.path.join(CFG.data_dir, "print.conf")
    text = "ENCRYPTION=required\n" if encrypted_only() else ""
    try:
        with open(path, encoding="ascii") as f:
            have = f.read()
    except OSError:
        have = ""
    if text == have:
        return
    if text:
        with open(path + ".tmp", "w", encoding="ascii") as f:
            f.write(text)
        os.replace(path + ".tmp", path)
    else:
        os.remove(path)


@app.get("/api/settings")
def get_settings(request: Request, s: Session = Depends(session)) -> dict:
    st = DB.get_settings()
    return {**st, "encrypted_only": encrypted_only(), "encrypted_auto": st.get("encrypted_only") is None,
            "detected_host": public_host(request) if not st["public_host"] else "",
            "cups_port": CFG.cups_port, "web_port": CFG.web_port, "version": config.VERSION,
            "ldap": {"enabled": ad_conf().login_enabled, "url": ", ".join(ad_conf().hosts),
                     "group": ad_conf().admin_group},
            "poll_interval": CFG.poll_interval, "source": s.source, "file": FILE.view(),
            "auto_backup": SAVER.view(),
            "own_certificate": bool(tls.CERTS and tls.CERTS.own)}


# --- Active Directory: connection (web interface or .env), OUs with printer groups, group search ---

def ad_conf() -> addir.ADConf:
    return addir.current(CFG, DB)


def _ad_view() -> dict[str, Any]:
    conf = ad_conf()
    return {**conf.public(), "usable": conf.usable, "login": conf.login_enabled,
            "directory": conf.directory_enabled, "group_ous": DB.get_settings().get("group_ous") or [],
            "kerberos_tools": bool(shutil.which("kinit") and shutil.which("ldapsearch"))}


@app.get("/api/ad")
def get_ad(s: Session = Depends(session)) -> dict:
    return _ad_view()


class AdIn(BaseModel):
    hosts: str = Field(max_length=1000)
    mode: str = Field(max_length=20)
    domain: str = Field(default="", max_length=255)
    base_dn: str = Field(default="", max_length=1000)
    verify: bool = True
    admin_group: str = Field(default="", max_length=500)
    bind_user: str = Field(default="", max_length=256)
    bind_password: str | None = Field(default=None, max_length=256)   # None = keep the stored one


def _store_ad(data: dict[str, Any] | None) -> None:
    old = DB.get_internal("ad")
    rev = int(old.get("rev", 0)) if isinstance(old, dict) else 0
    if data is None:
        DB.set_internal("ad", {"rev": rev + 1})
    else:
        DB.set_internal("ad", {**data, "rev": rev + 1})
    config_changed()


@app.put("/api/ad")
def put_ad(body: AdIn, s: Session = Depends(writable)) -> dict:
    if CFG.ldap_url:
        raise AppError("ad_env", status=409)
    FILE.free("active_directory")
    old = DB.get_internal("ad") if isinstance(DB.get_internal("ad"), dict) else {}
    data = addir.clean(body.model_dump(), keep_password=str(old.get("bind_password") or ""))
    _store_ad(data)
    log.info("%s: Active Directory settings changed (%s, %s)", s.username, data["mode"], ", ".join(data["hosts"]))
    return _ad_view()


@app.delete("/api/ad")
def delete_ad(s: Session = Depends(writable)) -> dict:
    if CFG.ldap_url:
        raise AppError("ad_env", status=409)
    FILE.free("active_directory")
    _store_ad(None)
    try:
        os.remove(os.path.join(CFG.data_dir, "ad-ca.pem"))
    except OSError:
        pass
    log.info("%s: Active Directory settings removed", s.username)
    return _ad_view()


class AdCaIn(BaseModel):
    pem: str = Field(max_length=200_000)


@app.post("/api/ad/ca")
def put_ad_ca(body: AdCaIn, s: Session = Depends(writable)) -> dict:
    """Certificate of the own certificate authority, to check the domain controllers' certificates."""
    if CFG.ldap_url:
        raise AppError("ad_env", status=409)
    FILE.free("active_directory")
    _write_ad_ca(_ca_blocks(body.pem))
    _store_ad(DB.get_internal("ad") if isinstance(DB.get_internal("ad"), dict) and DB.get_internal("ad").get("hosts") else None)
    log.info("%s: certificate authority for the Active Directory stored", s.username)
    return _ad_view()


def _ca_blocks(pem: str) -> str:
    blocks = re.findall(r"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----", pem or "")
    if not blocks or len(blocks) > 20:
        raise AppError("ad_ca_invalid")
    text = "\n".join(blocks) + "\n"
    try:
        ssl.create_default_context(cadata=text)
    except (ssl.SSLError, ValueError) as exc:
        raise AppError("ad_ca_invalid") from exc
    return text


def _write_ad_ca(text: str) -> None:
    path = os.path.join(CFG.data_dir, "ad-ca.pem")
    with open(path + ".tmp", "w", encoding="ascii") as f:
        f.write(text)
    os.chmod(path + ".tmp", 0o644)
    os.replace(path + ".tmp", path)


class AdFetchIn(BaseModel):
    hosts: str | list[str] = Field(default="", max_length=2000)
    mode: str = Field(default="", max_length=20)


@app.post("/api/ad/ca/fetch")
def fetch_ad_ca(body: AdFetchIn, s: Session = Depends(writable)) -> dict:
    """Certificates the domain controllers in the form present – shown for comparison, stored only after
    the admin confirms (POST /api/ad/ca)."""
    if CFG.ldap_url:
        raise AppError("ad_env", status=409)
    result = addir.fetch_ca(body.model_dump())
    log.info("%s: certificates of the domain controllers fetched for comparison (%s)", s.username, result["kind"])
    return result


@app.post("/api/ad/test")
def test_ad(s: Session = Depends(session)) -> dict:
    return addir.test(ad_conf())


@app.get("/api/ad/ous")
def ad_ous(parent: str = "", s: Session = Depends(session)) -> dict:
    conf = ad_conf()
    return {"parent": parent or conf.base_dn, "ous": addir.child_ous(conf, parent[:1000])}


@app.get("/api/ad/groups")
def ad_groups(q: str = "", s: Session = Depends(session)) -> dict:
    return {"groups": addir.search_groups(ad_conf(), DB.get_settings().get("group_ous") or [], q[:100])}


class GroupOusIn(BaseModel):
    ous: list[str] = Field(default_factory=list, max_length=100)


def _clean_ous(ous: list[Any], strict: bool = True) -> list[str]:
    """Checked OU list. strict=False (backup, partner server): invalid entries are left out."""
    conf = ad_conf()
    out: list[str] = []
    for dn in ous:
        try:
            if not isinstance(dn, str):
                raise AppError("ad_dn_invalid")
            dn = addir.check_dn(conf, dn) if conf.base_dn else addir.check_any_dn(dn.strip())
        except AppError:
            if strict:
                raise
            continue
        if dn and dn.lower() not in (x.lower() for x in out):
            out.append(dn)
    if len(out) > addir.MAX_OUS:
        if strict:
            raise AppError("ad_too_many_ous", max=addir.MAX_OUS)
        out = out[:addir.MAX_OUS]
    return out


@app.put("/api/ad/ous")
def put_group_ous(body: GroupOusIn, s: Session = Depends(writable)) -> dict:
    FILE.free_settings({"group_ous": _clean_ous(body.ous)})
    ous = _clean_ous(body.ous)
    DB.set_setting("group_ous", ous)
    config_changed()
    log.info("%s: OUs for printer groups: %d", s.username, len(ous))
    return {"ok": True, "ous": ous}


# --- HTTPS certificate (per server, not copied to a partner: each has its own key) ---

class TlsIn(BaseModel):
    cert: str = Field(max_length=100_000)            # base64: PEM/DER certificate, or a .pfx/.p12 file
    key: str = Field(default="", max_length=100_000)  # base64: private key; empty for .pfx/.p12
    password: str = Field(default="", max_length=200)


def _certs() -> tls.Certificates:
    if not CFG.web_https or tls.CERTS is None:
        raise AppError("tls_off", status=409)
    return tls.CERTS


@app.get("/api/tls")
def tls_status(s: Session = Depends(session)) -> dict:
    if not CFG.web_https or tls.CERTS is None:
        return {"https": False}
    return {"https": True, **tls.CERTS.info()}


@app.post("/api/tls")
def tls_install(body: TlsIn, s: Session = Depends(session)) -> dict:
    FILE.free("tls")
    info = _certs().install(body.cert, body.key, body.password)
    log.info("%s: own HTTPS certificate stored (%s, valid until %s)", s.username, info.get("subject", ""),
             info.get("not_after", ""))
    write_print_conf()     # "only encrypted" may follow the certificate
    return {"https": True, **info}


@app.delete("/api/tls")
def tls_remove(s: Session = Depends(session)) -> dict:
    FILE.free("tls")
    info = _certs().remove_own()
    log.info("%s: HTTPS back to a self-signed certificate", s.username)
    write_print_conf()
    return {"https": True, **info}


@app.put("/api/settings")
def put_settings(body: SettingsIn, s: Session = Depends(writable)) -> dict:
    host = body.public_host.strip()
    if host:
        host = device.normalize_host(host)
    only = encrypted_only() if body.encrypted_only is None else body.encrypted_only
    FILE.free_settings({"public_host": host, "hide_job_names": body.hide_job_names, "encrypted_only": only})
    DB.set_setting("public_host", host)
    DB.set_setting("hide_job_names", body.hide_job_names)
    if only != encrypted_only():
        DB.set_setting("encrypted_only", only)
        log.info("%s: printing %s", s.username, "only encrypted" if only else "also without encryption")
        write_print_conf()
    config_changed()
    log.info("%s: settings changed", s.username)
    return {"ok": True}


# --- deployment by Group Policy -------------------------------------------------------------------

@app.get("/deploy/printers.json", include_in_schema=False)
def deploy_printers() -> JSONResponse:
    """For the Group Policy agent on the computers: the shared printers (display name, location, version,
    AD groups). Read-only and without sign-in, also over plain HTTP – the same printers CUPS shows to
    anyone in the network. The printer address itself comes from the policy, not from this list."""
    out = []
    for p in CUPS.printers():
        if p["is_class"] or not p["shared"]:
            continue
        out.append({"queue": p["name"], "display": p["display"], "location": p["location"],
                    "generation": DB.queue_generation(p["name"]), "groups": DB.queue_groups(p["name"])})
    body = {"format": "spoolcenter-printers", "version": 1, "agent_version": gpo.AGENT_VERSION,
            "encrypted_only": encrypted_only(),
            "printers": sorted(out, key=lambda x: x["queue"].lower())}
    return JSONResponse(body, headers={"Cache-Control": "no-store", "Access-Control-Allow-Origin": "*"})


@app.get("/api/gpo/package")
def gpo_package(request: Request, s: Session = Depends(session)) -> Response:
    """ADMX template (with German and English texts) and the agent, as a ZIP file."""
    data = gpo.package(lang(request))
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="spoolcenter-gpo-{gpo.AGENT_VERSION}.zip"'})


# --- distribution ------------------------------------------------------------------------

class ScriptIn(BaseModel):
    title: str = Field(default="Printers", max_length=80)
    printers: list[str] = Field(max_length=200)
    default: str = Field(default="", max_length=63)
    remove_unlisted: bool = False
    tls: bool = False   # https:// (ipps) - only with a certificate the computers trust
    # computers outside a domain (Intune / MDM only): False = only printers without AD groups,
    # True = every printer of the script (the deployment tool decides who gets which script)
    outside_all: bool = False


@app.post("/api/script")
def make_script(body: ScriptIn, request: Request, s: Session = Depends(session)) -> dict:
    printers = {p["name"]: p for p in CUPS.printers()}
    host = public_host(request)
    use_tls = body.tls or encrypted_only()
    lg = lang(request)
    chosen = []
    seen: dict[str, str] = {}
    for name in dict.fromkeys(body.printers):
        p = printers.get(name)
        if not p:
            raise AppError("queue_missing", name=name)
        # Windows names the printer by its display name and compares names without case: two
        # queues with the same name would replace each other on every run
        other = seen.setdefault(p["display"].lower(), name)
        if other != name:
            raise AppError("display_duplicate", display=p["display"], first=other, second=name)
        chosen.append({"name": p["display"], "url": winscript.client_url(host, CFG.cups_port, name, use_tls),
                       "location": p["location"], "shared": p["shared"],
                       "generation": DB.queue_generation(name), "groups": DB.queue_groups(name)})
    if not chosen:
        raise AppError("pick_printer")
    result = {
        "machine": winscript.machine_script(body.title, host, chosen, body.remove_unlisted, lg, body.outside_all),
        "user": "",
        "not_shared": [c["name"] for c in chosen if not c["shared"]],
    }
    if body.default:
        if body.default not in body.printers:
            raise AppError("default_not_selected")
        result["user"] = winscript.default_printer_script(body.title, printers[body.default]["display"], lg)
    return result


@app.post("/api/macscript")
def make_mac_script(body: ScriptIn, request: Request, s: Session = Depends(session)) -> dict:
    """Shell script that sets the printers up on Macs (see macscript.py)."""
    printers = {p["name"]: p for p in CUPS.printers()}
    host = public_host(request)
    use_tls = body.tls or encrypted_only()
    chosen, raw = [], []
    for name in dict.fromkeys(body.printers):
        p = printers.get(name)
        if not p:
            raise AppError("queue_missing", name=name)
        if driver_of(p)[0] == "raw":
            # "lpadmin -m everywhere" on the Mac needs a queue that describes the printer; a raw queue
            # does not, so the script would fail on every run
            raw.append(p["display"])
            continue
        chosen.append({"queue": name, "display": p["display"], "location": p["location"], "shared": p["shared"],
                       "url": macscript.client_url(host, CFG.cups_port, name, use_tls),
                       "generation": DB.queue_generation(name), "groups": DB.queue_groups(name)})
    if not chosen:
        raise AppError("mac_raw_only" if raw else "pick_printer")
    if body.default and body.default not in body.printers:
        raise AppError("default_not_selected")
    default = body.default if any(c["queue"] == body.default for c in chosen) else ""
    return {"script": macscript.script(body.title, host, chosen, body.remove_unlisted, default, lang(request),
                                       body.outside_all),
            "not_shared": [c["display"] for c in chosen if not c["shared"]], "raw_skipped": raw}


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    printers: list[str] = Field(max_length=200)
    default: str = Field(default="", max_length=63)
    remove_unlisted: bool = False
    tls: bool = False
    outside_all: bool = False


@app.get("/api/templates")
def list_templates(s: Session = Depends(session)) -> dict:
    return {"templates": DB.templates()}


def _template_data(body: TemplateIn) -> dict:
    return {"printers": [p for p in body.printers if isinstance(p, str)][:200],
            "default": body.default, "remove_unlisted": body.remove_unlisted, "tls": body.tls,
            "outside_all": body.outside_all}


@app.post("/api/templates")
def create_template(body: TemplateIn, s: Session = Depends(writable)) -> dict:
    try:
        tid = DB.save_template(None, body.name.strip(), _template_data(body))
    except Exception as exc:
        if "UNIQUE" in str(exc):
            raise AppError("template_exists") from exc
        raise
    config_changed()
    return {"ok": True, "id": tid}


@app.put("/api/templates/{tid}")
def update_template(tid: int, body: TemplateIn, s: Session = Depends(writable)) -> dict:
    try:
        DB.save_template(tid, body.name.strip(), _template_data(body))
    except KeyError as exc:
        raise AppError("template_not_found", status=404) from exc
    except Exception as exc:
        if "UNIQUE" in str(exc):
            raise AppError("template_exists") from exc
        raise
    config_changed()
    return {"ok": True}


@app.delete("/api/templates/{tid}")
def delete_template(tid: int, s: Session = Depends(writable)) -> dict:
    if not DB.delete_template(tid):
        raise AppError("template_not_found", status=404)
    config_changed()
    return {"ok": True}


# --- backup ---------------------------------------------------------------------------------

def _safe_options(name: str) -> dict[str, str]:
    try:
        return CUPS.options(name)["defaults"]
    except CupsError:
        return {}


def config_snapshot() -> dict[str, Any]:
    """Everything an administrator configures: backup file and redundancy use the same data."""
    entries = []
    for p in CUPS.printers():
        if p["is_class"]:
            continue
        meta = DB.queue_meta(p["name"]) or {}
        try:
            installed = CUPS.drivers()
        except CupsError:
            installed = []
        driver, ppd = driver_of(p, meta, installed)
        if not driver:
            # Unknown: an IPP device describes itself; a queue without a printer description is raw. One
            # with a description we cannot name (a PPD added by hand) is NOT turned into raw – restoring or
            # mirroring it fails visibly ("unknown driver") instead of printing garbage.
            if p["device_uri"].startswith("ipp"):
                driver = "everywhere"
            elif p.get("model") == "Local Raw Printer" or not CUPS.get_ppd(p["name"]):
                driver = "raw"
            else:
                driver = "unknown"
        entries.append({
            "name": p["name"], "display": p["display"], "location": p["location"],
            "device_uri": p["device_uri"], "driver": driver,
            "ppd": ppd, "model": meta.get("model", ""),
            "shared": p["shared"], "defaults": _safe_options(p["name"]),
            "enabled": p["state"] != "stopped", "accepting": p["accepting"],
            "generation": DB.queue_generation(p["name"]),
            "groups": DB.queue_groups(p["name"]),
        })
    sheet = privacy.load(DB)
    return {
        "format": "spoolcenter-backup",
        "version": 1,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "settings": {**DB.get_settings(), "encrypted_only": encrypted_only()},
        "printers": entries,
        "templates": [{k: v for k, v in t.items() if k != "id"} for t in DB.templates()],
        "ad": _ad_snapshot(),
        **({"privacy": sheet} if sheet["updated"] else {}),
        **_access_snapshot(),
    }


def _access_snapshot() -> dict[str, Any]:
    """E-mail settings without the password; of SNMP only that it was changed (its access data are passwords)."""
    out: dict[str, Any] = {}
    mail, access = DB.get_internal(mailer.KEY), DB.get_internal(monitor.KEY)
    if isinstance(mail, dict):
        out["mail"] = {**{k: v for k, v in mail.items() if k != "password"}, "password_set": bool(mail.get("password"))}
    if isinstance(access, dict):
        out["snmp"] = {"rev": access.get("rev", 0)}
    return out


def _mirror_access(blob: Any, key: bytes | None) -> None:
    """E-mail and SNMP settings of the partner, sealed with the pairing key."""
    text = cluster.unseal(key, blob) if key and isinstance(blob, str) else None
    try:
        data = json.loads(text) if text else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return
    if isinstance(data.get("snmp"), dict) and data["snmp"] != DB.get_internal(monitor.KEY):
        DB.set_internal(monitor.KEY, data["snmp"])
        monitor.apply(DB)
    if isinstance(data.get("mail"), dict) and data["mail"] != DB.get_internal(mailer.KEY):
        DB.set_internal(mailer.KEY, data["mail"])
        conf = mailer.load(DB)
        if conf:
            MAILER.start(conf)


def _restore_mail(data: dict[str, Any], lg: str) -> dict[str, Any]:
    """From a backup, only if no e-mail is set up here. The password is not in it."""
    if mailer.load(DB):
        return {"name": "E-Mail", "ok": False, "message": tr("restore_exists", lg)}
    user = str(data.get("username") or "")
    try:
        conf = mailer.clean({**data, "username": user, "password": "x" if user else ""})
    except AppError as exc:
        return {"name": "E-Mail", "ok": False, "message": exc.text(lg)}
    conf["password"] = ""
    DB.set_internal(mailer.KEY, {**conf, "rev": _next_rev(mailer.KEY)})
    MAILER.start(conf)
    return {"name": "E-Mail", "ok": True, "message": tr("restore_mail_password" if user else "restore_created", lg)}


def _ad_snapshot() -> dict[str, Any] | None:
    """AD settings of the web interface, without the password (backup file); None: not set up here
    (or in the .env, which stays on each server)."""
    if CFG.ldap_url:
        return None
    raw = DB.get_internal("ad")
    if not isinstance(raw, dict) or not raw.get("hosts"):
        return None
    out = {k: raw.get(k) for k in ("hosts", "mode", "domain", "base_dn", "verify", "admin_group", "bind_user", "rev")}
    out["bind_password_set"] = bool(raw.get("bind_password"))
    try:
        with open(os.path.join(CFG.data_dir, "ad-ca.pem"), encoding="ascii") as f:
            out["ca_pem"] = f.read()[:200_000]
    except OSError:
        out["ca_pem"] = ""
    return out


def _mirror_ad(ad: Any, key: bytes | None) -> None:
    """Takes the partner's AD settings (the password comes sealed with the pairing key)."""
    if CFG.ldap_url:
        return    # the .env of this server wins
    path = os.path.join(CFG.data_dir, "ad-ca.pem")
    if not isinstance(ad, dict):
        if isinstance(DB.get_internal("ad"), dict) and DB.get_internal("ad").get("hosts"):
            DB.set_internal("ad", {"rev": int(ad.get("rev", 0)) if isinstance(ad, dict) else 0})
            try:
                os.remove(path)
            except OSError:
                pass
        return
    cur = DB.get_internal("ad") if isinstance(DB.get_internal("ad"), dict) else {}
    password = ""
    if key and isinstance(ad.get("bind_password_sealed"), str):
        password = cluster.unseal(key, ad["bind_password_sealed"]) or ""
    try:
        data = addir.clean({**ad, "bind_password": password})
    except AppError:
        return
    data["rev"] = ad.get("rev", 0)
    if {k: cur.get(k) for k in data} != data:
        DB.set_internal("ad", data)
    pem = str(ad.get("ca_pem") or "")
    have = ""
    try:
        with open(path, encoding="ascii") as f:
            have = f.read()
    except OSError:
        pass
    if pem != have:
        if pem.startswith("-----BEGIN CERTIFICATE-----"):
            with open(path + ".tmp", "w", encoding="ascii") as f:
                f.write(pem)
            os.replace(path + ".tmp", path)
        elif not pem:
            try:
                os.remove(path)
            except OSError:
                pass


def config_file_text(snapshot: dict[str, Any]) -> str:
    return autobackup.config_file(snapshot, AUTH.oidc_conf(), AUTH.tokens(), bool(tls.CERTS and tls.CERTS.own))


@app.get("/api/backup/config-file")
def backup_config_file(s: Session = Depends(session)) -> Response:
    """The configuration as a file that sets up a new server (CONFIG_FILE)."""
    return Response(config_file_text(config_snapshot()), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="spoolcenter.toml"', "Cache-Control": "no-store"})


class AutoBackupIn(BaseModel):
    enabled: bool


@app.put("/api/backup/auto")
def backup_auto(body: AutoBackupIn, s: Session = Depends(writable)) -> dict:
    FILE.free_settings({"auto_backup": body.enabled})
    if body.enabled != SAVER.enabled:
        DB.set_setting("auto_backup", body.enabled)
        config_changed()
        log.info("%s: automatic backup switched %s", s.username, "on" if body.enabled else "off")
    if body.enabled:
        SAVER.save()        # right away: whether the folder can be written shows now, not one day
    return SAVER.view()


@app.get("/api/backup")
def backup(s: Session = Depends(session)) -> Response:
    data = config_snapshot()
    stamp = time.strftime("%Y%m%d-%H%M")
    return Response(json.dumps(data, indent=2, ensure_ascii=False), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="spoolcenter-{stamp}.json"'})


# --- data protection sheet (record of processing activities) -----------------------------

class PrivacyIn(BaseModel):
    values: dict[str, str] = Field(default_factory=dict, max_length=len(privacy.KEYS))
    seen: dict[str, str] = Field(default_factory=dict, max_length=len(privacy.KEYS))


@app.get("/api/privacy")
def get_privacy(request: Request, s: Session = Depends(session)) -> dict:
    return privacy.view(sys.modules[__name__], lang(request))


@app.put("/api/privacy")
def put_privacy(body: PrivacyIn, request: Request, s: Session = Depends(writable)) -> dict:
    """values: only the person's own texts; seen: the digests of the automatic texts they had in front of them."""
    if any(len(v) > privacy.MAX_TEXT for v in body.values.values()):
        raise AppError("privacy_too_long", n=privacy.MAX_TEXT)
    privacy.save(DB, body.values, body.seen)
    config_changed()
    log.info("%s: data protection sheet saved", s.username)
    return privacy.view(sys.modules[__name__], lang(request))


# --- diagnostics ------------------------------------------------------------------------

_DIAG_LOCK = threading.Lock()   # one diagnosis at a time (it asks CUPS and the server itself)


def _diag_module() -> Any:
    import sys as _sys
    return _sys.modules[__name__]


@app.get("/api/diagnose")
def diagnose_findings(request: Request, s: Session = Depends(session)) -> dict[str, Any]:
    if not _DIAG_LOCK.acquire(timeout=60):
        raise AppError("diag_busy", status=429)
    try:
        report, _ = diagnose.collect(_diag_module(), web=True, with_log=True)
    finally:
        _DIAG_LOCK.release()
    return {"findings": diagnose.with_texts(report["findings"], lang(request)), "created": report["created"],
            "health": (report.get("health") or {}).get("ok") if isinstance(report.get("health"), dict) else None}


@app.get("/api/diagnose/package")
def diagnose_package(request: Request, s: Session = Depends(session)) -> Response:
    if not _DIAG_LOCK.acquire(timeout=60):
        raise AppError("diag_busy", status=429)
    try:
        data, filename = diagnose.build_zip(_diag_module(), lang(request), web=True)
    finally:
        _DIAG_LOCK.release()
    log.info("%s: diagnostic package downloaded", s.username)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"',
                             "Cache-Control": "no-store"})


class RestoreIn(BaseModel):
    format: str
    version: int
    settings: dict[str, Any] = Field(default_factory=dict)
    printers: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    templates: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    ad: dict[str, Any] | None = None
    privacy: dict[str, Any] | None = None
    mail: dict[str, Any] | None = None


def _uri_parts(uri: str) -> tuple[str, str, int, str, bool]:
    parsed = device.parse_device_uri(uri)
    if parsed:
        scheme, host, port, path = parsed
        return "ipp", host, port, path, scheme == "ipps"
    m = re.match(r"^socket://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::(\d{1,5}))?/?$", uri or "")
    if m:
        return "socket", m.group(1).strip("[]"), int(m.group(2) or 9100), "", False
    raise device.DeviceError("uri_unsupported", uri=uri[:100])


def _apply_settings(st: dict[str, Any]) -> None:
    if isinstance(st.get("hide_job_names"), bool):
        DB.set_setting("hide_job_names", st["hide_job_names"])
    if isinstance(st.get("encrypted_only"), bool) and st["encrypted_only"] != encrypted_only():
        DB.set_setting("encrypted_only", st["encrypted_only"])
        write_print_conf()
    if isinstance(st.get("auto_backup"), bool):
        DB.set_setting("auto_backup", st["auto_backup"])
    if isinstance(st.get("group_ous"), list):
        ous = _clean_ous(st["group_ous"], strict=False)
        if ous != DB.get_settings().get("group_ous"):
            DB.set_setting("group_ous", ous)
    if isinstance(st.get("public_host"), str):
        try:
            DB.set_setting("public_host", device.normalize_host(st["public_host"]) if st["public_host"] else "")
        except AppError:
            pass


@app.post("/api/restore")
def restore(body: RestoreIn, request: Request, s: Session = Depends(writable)) -> dict:
    if body.format != "spoolcenter-backup" or body.version != 1:
        raise AppError("not_a_backup")
    lg = lang(request)
    existing = {p["name"].lower() for p in CUPS.printers()}
    report = []
    try:
        for p in body.printers:
            name = str(p.get("name", ""))
            if name.lower() in existing:
                report.append({"name": name, "ok": False, "message": tr("restore_exists", lg)})
                continue
            try:
                kind, host, port, path, tls = _uri_parts(str(p.get("device_uri", "")))
                driver = str(p.get("driver", "everywhere"))
                ppd = str(p.get("ppd", "")) if driver == "model" else ""
                defaults = p.get("defaults") if isinstance(p.get("defaults"), dict) else {}
                CUPS.add(name, str(p.get("display", name)), str(p.get("location", "")),
                         build_uri(host, kind, port, path, tls), driver, bool(p.get("shared")),
                         _clean_defaults({str(k): str(v) for k, v in defaults.items()}, driver), ppd)
                DB.set_queue_meta(name, driver, int(time.time()), str(p.get("model", ""))[:120], ppd)
                DB.set_queue_generation(name, _generation(p))
                DB.set_queue_groups(name, _stored_groups(p.get("groups")))
                if p.get("enabled") is False:
                    CUPS.action(name, "pause")
                if p.get("accepting") is False:
                    CUPS.action(name, "reject")
                report.append({"name": name, "ok": True, "message": tr("restore_created", lg)})
            except AppError as exc:
                report.append({"name": name, "ok": False, "message": exc.text(lg)})
        _apply_settings(body.settings or {})
        if body.ad and body.ad.get("hosts") and not CFG.ldap_url and "active_directory" not in FILE.sections:
            name = "Active Directory"
            if ad_conf().hosts:
                report.append({"name": name, "ok": False, "message": tr("restore_exists", lg)})
            else:
                _mirror_ad({**body.ad, "rev": int(time.time())}, None)
                done = bool(ad_conf().hosts)
                key = ("restore_ad_password" if body.ad.get("bind_password_set") else "restore_created") if done else "restore_ad_bad"
                report.append({"name": name, "ok": done, "message": tr(key, lg)})
        if body.privacy and not privacy.load(DB)["updated"]:
            DB.set_internal(privacy.KEY, privacy.clean(body.privacy))
        if body.mail and body.mail.get("host"):
            report.append(_restore_mail(body.mail, lg))
        known = {t["name"].strip().lower() for t in DB.templates()}
        for t in body.templates:
            try:
                tin = TemplateIn(**t)
            except Exception:
                continue
            tname = tin.name.strip()
            if tname and tname.lower() not in known:
                DB.save_template(None, tname, _template_data(tin))
                known.add(tname.lower())  # a backup naming a template twice keeps the first
    finally:
        config_changed()  # the printers created so far count even if something above failed
        FILE.kick()       # what the configuration file sets wins over the backup
    threading.Thread(target=refresh_markers, daemon=True).start()   # status of the new queues
    log.info("%s: backup restored (%d printers)", s.username, len(body.printers))
    return {"report": report}


# --- redundancy ----------------------------------------------------------------------------------
#
# Set up here in the web interface: "make master" creates a pairing code; on the second server the
# master's address and the code are entered. data/app/cluster.conf holds the result; the entrypoint
# (root) follows it with keepalived.

class PeerRefused(Exception):
    """A partner request that is not accepted; reason = message key, also sent to the asking server."""

    def __init__(self, reason: str, status: int = 403):
        super().__init__(reason)
        self.reason = reason
        self.status = status


@app.exception_handler(PeerRefused)
async def peer_refused(request: Request, exc: PeerRefused) -> JSONResponse:
    return JSONResponse({"detail": tr("forbidden", lang(request)), "reason": exc.reason}, status_code=exc.status)


def _cluster_error(exc: cluster.ClusterError, status: int = 400) -> AppError:
    return AppError(exc.key, status=status, detail=exc.detail)


def _cluster_brief() -> dict[str, Any]:
    c = CLUSTER.get()
    if not c.configured:
        return {"configured": False, "enabled": False}
    state, detail = cluster.local_state()
    if state == "off":
        state = "starting"   # set up a moment ago; the start script has not applied it yet
    return {"configured": True, "enabled": c.enabled, "waiting": c.waiting, "state": state, "detail": detail,
            "role": c.role, "vip": c.vip, "peer": c.peer_display}


@app.get("/api/cluster")
def cluster_status(request: Request, s: Session = Depends(session)) -> dict[str, Any]:
    c = CLUSTER.get()
    server = request.scope.get("server") or ("", 0)
    base = {**_cluster_brief(), "net_admin": cluster.net_admin_available(), "node": socket.gethostname(),
            "own_ip": str(server[0] or ""), "version": config.VERSION}
    if not c.configured:
        return base
    return {**base, "vip_cidr": c.vip_cidr, "name": c.name, "sync_interval": c.sync_interval,
            "revision": config_revision(), **SYNC.as_dict()}


class ClusterMasterBody(BaseModel):
    vip: str = Field(max_length=40)
    name: str = Field(default="spoolcenter", max_length=40)


class ClusterJoinBody(BaseModel):
    address: str = Field(max_length=260)
    code: str = Field(max_length=700)


def _check_vip_here(vip_cidr: str) -> None:
    """The floating address must be a further address in this server's own network."""
    vip = vip_cidr.split("/")[0]
    try:
        own = cluster.own_ip_towards(vip)
    except OSError as exc:
        raise AppError("cluster_vip_other_net", own="?") from exc
    if own == vip:
        raise AppError("cluster_vip_own")
    if not cluster.in_vip_net(own, vip_cidr):
        raise AppError("cluster_vip_other_net", own=own)


def _first_revision() -> None:
    # The master's configuration is the one both servers use: give it a revision even if nothing has
    # been changed yet, so that the standby takes it (a revision of 0 is never taken)
    if config_revision() <= 0:
        config_changed()


def _tell_partner(c: cluster.ClusterConfig, mode: str) -> bool:
    """Best effort: tell the partner that the pairing ends ("end") or that the standby left ("left")."""
    if not c.peer_ip:
        return True
    try:
        source = cluster.own_ip_towards(c.peer_ip)
    except OSError:
        source = ""
    try:
        cluster.request(c.key, c.peer_ip, c.peer_port, "POST", "/api/cluster/leave", {"mode": mode},
                        source_ip=source, timeout=5)
    except cluster.ClusterError as exc:
        log.warning("Redundancy: could not inform the partner %s: %s", c.peer_display, exc)
        return False
    return True


@app.post("/api/cluster/master")
def cluster_make_master(body: ClusterMasterBody, s: Session = Depends(session)) -> dict[str, Any]:
    with CLUSTER_LOCK:
        if CLUSTER.get().configured:
            raise AppError("cluster_already", status=409)
        try:
            cfg = cluster.new_master(body.vip, body.name, CLUSTER.sync_interval)
        except cluster.ClusterError as exc:
            raise _cluster_error(exc) from exc
        _check_vip_here(cfg.vip_cidr)
        _first_revision()
        CLUSTER.save(cfg)
        SYNC.reset()
    log.info("%s: this server is now the redundancy master (floating address %s)", s.username, cfg.vip_cidr)
    return {"code": cluster.make_code(cfg, CFG.web_port), **_cluster_brief()}


@app.post("/api/cluster/code")
def cluster_new_code(s: Session = Depends(session)) -> dict[str, Any]:
    """A new pairing code; a standby paired with the old one is disconnected."""
    with CLUSTER_LOCK:
        c = CLUSTER.get()
        if not c.configured or c.role != "primary":
            raise AppError("cluster_not_master", status=409)
        informed = _tell_partner(c, "end")
        cfg = cluster.replace(c, key=secrets.token_bytes(32), peer_ip="", peer_port=CFG.web_port, pair_key=b"")
        CLUSTER.save(cfg)
        SYNC.reset()
    log.info("%s: new redundancy pairing code created", s.username)
    return {"code": cluster.make_code(cfg, CFG.web_port), "partner_informed": informed, **_cluster_brief()}


@app.post("/api/cluster/join")
def cluster_join(body: ClusterJoinBody, s: Session = Depends(session)) -> dict[str, Any]:
    """This server becomes the standby of the master at body.address."""
    with CLUSTER_LOCK:
        if CLUSTER.get().configured:
            raise AppError("cluster_already", status=409)
        try:
            info = cluster.parse_code(body.code)
            host, port = cluster.split_address(body.address, info["port"])
            ip = cluster.resolve_ipv4(host)
        except cluster.ClusterError as exc:
            raise _cluster_error(exc) from exc
        try:
            own = cluster.own_ip_towards(ip)
        except OSError as exc:
            raise AppError("cluster_address_unknown", detail=host) from exc
        if ip in (own, info["vip_cidr"].split("/")[0]):
            raise AppError("cluster_join_self")
        if not (cluster.in_vip_net(own, info["vip_cidr"]) and cluster.in_vip_net(ip, info["vip_cidr"])):
            raise AppError("cluster_other_net")
        nonce = cluster.new_pair_nonce()
        try:
            answer = cluster.request(info["key"], ip, port, "POST", "/api/cluster/pair",
                                     {"port": CFG.web_port, "version": config.VERSION, "nonce": nonce}, source_ip=own)
        except cluster.ClusterError as exc:
            if exc.key == "cluster_partner_unpaired":
                key = "cluster_code_wrong" if exc.detail == "cluster_signature_wrong" else "cluster_join_not_master"
                raise AppError(key, status=400) from exc
            raise _cluster_error(exc, status=502 if exc.key == "cluster_unreachable" else 400) from exc
        # The key both servers use from now on: derived from the code and both random values (a master
        # before 0.11 answers without one and keeps the code's key)
        master_nonce = str(answer.get("nonce", ""))
        key = (cluster.session_key(info["key"], nonce, master_nonce, own)
               if cluster.PAIR_NONCE_RE.match(master_nonce) else info["key"])
        cfg = cluster.ClusterConfig(True, "secondary", ip, port, key, info["vip_cidr"], info["name"],
                                    info["router_id"], CLUSTER.sync_interval)
        # Take the master's whole configuration (a revision of 0 takes it in any case)
        DB.set_internal("config_revision", 0)
        CLUSTER.save(cfg)
        SYNC.reset()
    log.info("%s: this server is now the standby of %s", s.username, cfg.peer_display)
    WAKE.set()
    return _cluster_brief()


@app.post("/api/cluster/unpair")
def cluster_unpair(s: Session = Depends(session)) -> dict[str, Any]:
    with CLUSTER_LOCK:
        c = CLUSTER.get()
        if not c.configured:
            return {"partner_informed": True, **_cluster_brief()}
        informed = _tell_partner(c, "left" if c.role == "secondary" else "end")
        CLUSTER.save(None)
        SYNC.reset()
    log.info("%s: redundancy removed on this server", s.username)
    return {"partner_informed": informed, **_cluster_brief()}


@app.post("/api/cluster/promote")
def cluster_promote(s: Session = Depends(session)) -> dict[str, Any]:
    """The standby becomes the master (e.g. the old master is gone for good); pair a new standby with the code."""
    with CLUSTER_LOCK:
        c = CLUSTER.get()
        if not c.configured or c.role != "secondary":
            raise AppError("cluster_not_standby", status=409)
        informed = _tell_partner(c, "end")
        cfg = cluster.replace(c, role="primary", peer_ip="", peer_port=CFG.web_port, key=secrets.token_bytes(32),
                              router_id=secrets.randbelow(254) + 1, pair_key=b"")
        _first_revision()
        CLUSTER.save(cfg)
        SYNC.reset()
    log.info("%s: this standby is now the redundancy master", s.username)
    return {"code": cluster.make_code(cfg, CFG.web_port), "partner_informed": informed, **_cluster_brief()}


# --- requests from the partner server (signed, see app/cluster.py) ---

async def _peer_verify(request: Request, path: str, any_address: bool = False) -> tuple[cluster.ClusterConfig, str, bytes]:
    c = CLUSTER.get()
    if not c.configured:
        raise AppError("not_found", status=404)
    # read at most 4 KiB: these requests come before any sign-in
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > 4096:
            raise PeerRefused("cluster_too_large", status=413)
    ip = request.client.host if request.client else ""
    headers = dict(request.headers)
    try:
        nonce = cluster.verify_request(c.key, None if any_address else c.peer_ip, NONCES, ip, request.method, path,
                                       headers, body)
    except cluster.ClusterError as exc:
        # Right after pairing the master still accepts the code's key for one thing: the same standby
        # asking to pair again because it lost the answer
        if not (any_address and c.pair_key and exc.key == "cluster_signature_wrong"):
            log.warning("Redundancy: request from %s refused: %s", ip, exc)
            raise PeerRefused(exc.key) from exc
        try:
            nonce = cluster.verify_request(c.pair_key, None, NONCES, ip, request.method, path, headers, body)
        except cluster.ClusterError as exc2:
            log.warning("Redundancy: request from %s refused: %s", ip, exc2)
            raise PeerRefused(exc2.key) from exc2
        return cluster.replace(c, key=c.pair_key), nonce, body
    if c.pair_key and not any_address:
        await run_in_threadpool(_session_confirmed, c)
    return c, nonce, body


def _session_confirmed(c: cluster.ClusterConfig) -> None:
    """The standby signed with the new key: the code's key is no longer needed anywhere."""
    with CLUSTER_LOCK:
        cur = CLUSTER.get()
        if cur.key == c.key and cur.pair_key:
            CLUSTER.forget_pair_key()


def _signed(key: bytes, nonce: str, data: dict[str, Any]) -> Response:
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    return Response(body, media_type="application/json",
                    headers={"X-Cluster-Signature": cluster.sign_response(key, nonce, body)})


def _peer_brief(c: cluster.ClusterConfig) -> dict[str, Any]:
    state, _ = cluster.local_state()
    return {"state": state, "version": config.VERSION, "revision": config_revision(), "role": c.role}


@app.get("/api/cluster/status", include_in_schema=False)
async def cluster_peer_status(request: Request) -> Response:
    c, nonce, _ = await _peer_verify(request, "/api/cluster/status")
    return _signed(c.key, nonce, {**_peer_brief(c), "fingerprint": cluster.fingerprint(config_snapshot())})


@app.get("/api/cluster/snapshot", include_in_schema=False)
async def cluster_peer_snapshot(request: Request) -> Response:
    c, nonce, _ = await _peer_verify(request, "/api/cluster/snapshot")
    with MIRROR_LOCK:
        brief = _peer_brief(c)
        snap = config_snapshot()
    if snap.get("ad"):
        raw = DB.get_internal("ad")
        if isinstance(raw, dict) and raw.get("bind_password"):
            snap["ad"]["bind_password_sealed"] = cluster.seal(c.key, str(raw["bind_password"]))
    snap["access_sealed"] = cluster.seal(c.key, json.dumps(
        {"snmp": DB.get_internal(monitor.KEY), "mail": DB.get_internal(mailer.KEY)}))
    return _signed(c.key, nonce, {**brief, "snapshot": snap})


@app.post("/api/cluster/pair", include_in_schema=False)
async def cluster_peer_pair(request: Request) -> Response:
    """A server that knows the pairing code becomes this master's standby."""
    c, nonce, body = await _peer_verify(request, "/api/cluster/pair", any_address=True)
    ip = request.client.host if request.client else ""
    return await run_in_threadpool(_pair, c, nonce, body, ip)   # takes CLUSTER_LOCK: not in the event loop


def _pair(c: cluster.ClusterConfig, nonce: str, body: bytes, ip: str) -> Response:
    if c.role != "primary":
        raise PeerRefused("cluster_not_master", status=409)
    try:
        data = json.loads(body or b"{}")
        port = int(data.get("port", CFG.web_port))
    except (ValueError, TypeError, AttributeError) as exc:
        raise PeerRefused("cluster_signature_missing") from exc
    if not 1 <= port <= 65535:
        raise PeerRefused("cluster_signature_missing")
    if not cluster.in_vip_net(ip, c.vip_cidr) or ip == c.vip:
        raise PeerRefused("cluster_other_net")
    standby_nonce = str(data.get("nonce", "")) if isinstance(data, dict) else ""
    answer: dict[str, Any] = {"ok": True}
    with CLUSTER_LOCK:
        cur = CLUSTER.get()
        # c.key: the key the request was signed with – the code's key (waiting, or the same standby again)
        if not ((cur.key == c.key and not cur.pair_key) or cur.pair_key == c.key):
            raise PeerRefused("cluster_signature_wrong")
        if cur.peer_ip and cur.peer_ip != ip:
            raise PeerRefused("cluster_already_paired", status=409)
        if cluster.PAIR_NONCE_RE.match(standby_nonce):
            master_nonce = cluster.new_pair_nonce()
            answer["nonce"] = master_nonce
            CLUSTER.save(cluster.replace(cur, peer_ip=ip, peer_port=port, pair_key=c.key,
                                         key=cluster.session_key(c.key, standby_nonce, master_nonce, ip)))
        else:  # a standby before 0.11 (also one that went back to it): uses the code's key itself
            CLUSTER.save(cluster.replace(cur, peer_ip=ip, peer_port=port, key=c.key, pair_key=b""))
        # The standby just proved the pairing (signed with the key, from its own address): keepalived
        # may start here right away, so that the master takes the address first
        CLUSTER.mark_ready()
        SYNC.reset()
    log.info("Redundancy: %s is now the standby of this server", ip)
    WAKE.set()
    return _signed(c.key, nonce, {**answer, **_peer_brief(c)})


@app.post("/api/cluster/leave", include_in_schema=False)
async def cluster_peer_leave(request: Request) -> Response:
    c, nonce, body = await _peer_verify(request, "/api/cluster/leave")
    try:
        mode = str(json.loads(body or b"{}").get("mode", ""))
    except (ValueError, AttributeError):
        mode = ""
    log.info("Redundancy: the partner %s ended the pairing", c.peer_ip)
    await run_in_threadpool(_drop_partner, c, "end" if mode == "end" else "left")
    return _signed(c.key, nonce, {"ok": True})


def _drop_partner(c: cluster.ClusterConfig, mode: str) -> None:
    """The partner left: a master waits for a new standby, a standby (or mode "end") removes the setup."""
    with CLUSTER_LOCK:
        cur = CLUSTER.get()
        if cur.key != c.key or cur.peer_ip != c.peer_ip:
            return  # changed in the meantime
        if mode == "end" or cur.role != "primary":
            CLUSTER.save(None)
        else:
            # Waiting again with a new key: the old code (or the old pairing's key) pairs nobody any more;
            # the admin creates a new code for the next standby
            CLUSTER.save(cluster.replace(cur, peer_ip="", peer_port=CFG.web_port, key=secrets.token_bytes(32),
                                         pair_key=b""))
        SYNC.reset()


def mirror(snap: dict[str, Any], key: bytes | None = None) -> list[dict[str, Any]]:
    """Makes the local configuration equal to the partner's (printers, settings, templates)."""
    if snap.get("format") != "spoolcenter-backup" or snap.get("version") != 1:
        raise AppError("not_a_backup")
    wanted: dict[str, dict[str, Any]] = {}
    for p in snap.get("printers") or []:
        if isinstance(p, dict) and isinstance(p.get("name"), str):
            wanted[p["name"]] = p
    report: list[dict[str, Any]] = []
    local = {p["name"]: p for p in CUPS.printers() if not p["is_class"]}
    for name in sorted(set(local) - set(wanted)):
        try:
            CUPS.delete(name)
            DB.delete_queue(name)
            with _markers_lock:
                _markers.pop(name, None)
            report.append({"name": name, "action": "deleted"})
        except AppError as exc:
            report.append({"name": name, "action": "error", "message": exc.text("en"),
                           "message_de": exc.text("de")})
    for name, p in wanted.items():
        try:
            action = _mirror_printer(name, p, local.get(name))
            if action:
                report.append({"name": name, "action": action})
        except AppError as exc:
            report.append({"name": name, "action": "error", "message": exc.text("en"),
                           "message_de": exc.text("de")})
    _apply_settings(snap.get("settings") if isinstance(snap.get("settings"), dict) else {})
    _mirror_templates([t for t in snap.get("templates") or [] if isinstance(t, dict)])
    if "ad" in snap:   # a partner of an older version sends no AD part: keep what is here
        _mirror_ad(snap.get("ad"), key)
    if isinstance(snap.get("privacy"), dict):
        DB.set_internal(privacy.KEY, privacy.clean(snap["privacy"]))
    _mirror_access(snap.get("access_sealed"), key)
    return report


def _mirror_printer(name: str, p: dict[str, Any], cur: dict[str, Any] | None) -> str:
    kind, host, port, path, tls = _uri_parts(str(p.get("device_uri", "")))
    uri = build_uri(host, kind, port, path, tls)
    driver = str(p.get("driver") or "everywhere")
    if driver not in DRIVERS:
        raise AppError("driver_unknown")
    ppd = str(p.get("ppd", "")) if driver == "model" else ""
    display, location = str(p.get("display") or name), str(p.get("location") or "")
    shared, model = bool(p.get("shared")), str(p.get("model", ""))[:120]
    raw_defaults = p.get("defaults") if isinstance(p.get("defaults"), dict) else {}
    defaults = _clean_defaults({str(k): str(v) for k, v in raw_defaults.items()})
    generation = _generation(p)
    groups = _stored_groups(p.get("groups"))   # a master without the field (older version): none
    action = ""
    if cur is None:
        CUPS.add(name, display, location, uri, driver, shared, defaults, ppd)
        DB.set_queue_meta(name, driver, int(time.time()), model, ppd)
        DB.set_queue_generation(name, generation)
        DB.set_queue_groups(name, groups)
        cur = {"state": "idle", "accepting": True}
        action = "created"
    else:
        meta = DB.queue_meta(name) or {}
        if cur["device_uri"] != uri:
            CUPS.set_device(name, uri)
            action = "changed"
        have, have_ppd = driver_of(cur, meta)
        if driver != have or ppd != have_ppd:
            CUPS.change_driver(name, driver, ppd, uri)
            action = "changed"
        elif generation > DB.queue_generation(name) and driver != "raw":
            CUPS.change_driver(name, driver, ppd, uri)   # read again on the active server: here too
            action = "changed"
        if generation != DB.queue_generation(name):
            DB.set_queue_generation(name, generation)
            action = action or "changed"
        if action or model != meta.get("model", ""):
            DB.set_queue_meta(name, driver, int(time.time()), model, ppd)
        if groups != DB.queue_groups(name):
            DB.set_queue_groups(name, groups)
            action = action or "changed"
        current_defaults = _clean_defaults(_safe_options(name)) if driver != "raw" else {}
        wanted_defaults = defaults if driver != "raw" else {}
        if (action or display != cur["display"] or location != cur["location"] or shared != cur["shared"]
                or any(current_defaults.get(k) != v for k, v in wanted_defaults.items())):
            CUPS.modify(name, display, location, shared, wanted_defaults)
            action = "changed"
    enabled, accepting = p.get("enabled", True) is not False, p.get("accepting", True) is not False
    if enabled != (cur["state"] != "stopped"):
        CUPS.action(name, "resume" if enabled else "pause")
        action = action or "changed"
    if accepting != bool(cur["accepting"]):
        CUPS.action(name, "accept" if accepting else "reject")
        action = action or "changed"
    return action


def _mirror_templates(templates: list[dict[str, Any]]) -> None:
    wanted = {}
    for t in templates:
        try:
            tin = TemplateIn(**{k: t.get(k) for k in ("name", "printers", "default", "remove_unlisted", "tls",
                                                      "outside_all")
                                if t.get(k) is not None})
        except Exception:
            continue
        wanted[tin.name] = tin
    current = {t["name"]: t for t in DB.templates()}
    for name, t in current.items():
        if name not in wanted:
            DB.delete_template(t["id"])
    for name, tin in wanted.items():
        data = _template_data(tin)
        cur = current.get(name)
        if cur is None:
            DB.save_template(None, name, data)
        elif {k: cur.get(k) for k in data} != data:
            DB.save_template(cur["id"], name, data)


def _ready(c: cluster.ClusterConfig) -> None:
    with CLUSTER_LOCK:
        if CLUSTER.get() == c and CLUSTER.mark_ready():
            log.info("Redundancy: pairing with %s confirmed, the floating address is managed together", c.peer_ip)


def cluster_sync_once(c: cluster.ClusterConfig) -> bool:
    """One round: ask the partner, mirror its configuration if this server should.

    Returns False if the partner says it is no longer paired with this server.
    """
    now = int(time.time())
    try:
        peer = cluster.fetch(c, "/api/cluster/status")
    except cluster.ClusterError as exc:
        with SYNC.lock:
            SYNC.peer_reachable, SYNC.peer_state, SYNC.last_error = False, "", str(exc)[:300]
        if exc.key == "cluster_partner_unpaired":
            return False
        _ready(c)  # partner unreachable: this server must be able to take over
        return True
    _ready(c)
    peer_state = str(peer.get("state", ""))
    try:
        peer_rev = float(peer.get("revision") or 0)
    except (TypeError, ValueError):
        peer_rev = 0.0
    with SYNC.lock:
        SYNC.peer_reachable, SYNC.peer_state, SYNC.last_contact = True, peer_state, now
        SYNC.peer_version, SYNC.peer_revision, SYNC.last_error = str(peer.get("version", ""))[:40], peer_rev, ""
    state, _ = cluster.local_state()
    heal = False
    if not cluster.should_mirror(state, config_revision(), peer_state, peer_rev):
        if state != "standby" or peer_rev != config_revision():
            return True
        with SYNC.lock:
            healed_fp, healed_at = SYNC.healed_fingerprint, SYNC.healed_at
        heal = cluster.should_heal(state, peer_state, peer_rev, str(peer.get("fingerprint", "")),
                                   cluster.fingerprint(config_snapshot()), healed_fp, healed_at, time.time())
        if not heal:
            return True
        log.warning("Redundancy: configuration differs from the active server – repairing")
    data = cluster.fetch(c, "/api/cluster/snapshot", timeout=30)
    try:
        rev = float(data.get("revision") or 0)
    except (TypeError, ValueError):
        rev = 0.0
    if not heal and not cluster.should_mirror(state, config_revision(), str(data.get("state", "")), rev):
        return True
    snapshot = data.get("snapshot") if isinstance(data.get("snapshot"), dict) else {}
    with SYNC.lock:
        SYNC.healed_fingerprint, SYNC.healed_at = cluster.fingerprint(snapshot), time.time()
    with MIRROR_LOCK:
        if CLUSTER.get().key != c.key:
            return True  # pairing changed meanwhile
        report = mirror(snapshot, c.key)
        errors = [r for r in report if r["action"] == "error"]
        if not errors:  # otherwise the next round tries again
            DB.set_internal("config_revision", rev)
    with SYNC.lock:
        SYNC.last_sync, SYNC.last_report = int(time.time()), report[:200]
        SYNC.last_error = "; ".join(f"{r['name']}: {r.get('message', '')}" for r in errors)[:300]
    if report:
        log.info("Redundancy: configuration taken from the partner (%d changes, %d errors)",
                 len(report) - len(errors), len(errors))
    threading.Thread(target=refresh_markers, daemon=True).start()
    return True


def _cluster_worker() -> None:
    """Runs always; works while this server is paired. If the partner keeps saying "not paired with you"
    for 10 minutes (it removed the pairing or got a new code while this server was off), the pairing
    ends here too. Unsigned refusals for a shorter time change nothing (see cluster.UnpairWatch)."""
    _stop.wait(3)
    watch = cluster.UnpairWatch()
    while not _stop.is_set():
        c = CLUSTER.get()
        wait = c.sync_interval
        if c.enabled:
            try:
                if cluster_sync_once(c):
                    watch.reset()
                else:
                    if not watch.count:
                        log.warning("Redundancy: the partner %s says it is not paired with this server – "
                                    "the pairing ends here if that lasts 10 minutes", c.peer_ip)
                    wait = 5
                    if watch.seen(time.monotonic()):
                        watch.reset()
                        log.warning("Redundancy: the partner %s is no longer paired with this server", c.peer_ip)
                        _drop_partner(c, "left")
            except cluster.ClusterError as exc:
                with SYNC.lock:
                    SYNC.last_error = str(exc)[:300]
            except Exception:  # the background worker must never die
                log.exception("Redundancy: synchronisation failed")
        else:
            watch.reset()
        WAKE.wait(wait)
        WAKE.clear()
