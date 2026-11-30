"""Spool Center – web interface and API."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import cluster, config, device, hostnames, winscript
from .auth import SETUP_CODE_FILE, Auth, Session
from .cups import DEFAULT_KEYS, DRIVERS, Cups, CupsError, search_drivers
from .db import Database
from .i18n import AppError, pick_lang, tr

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("spoolcenter")

CFG = config.load()
DB = Database(os.path.join(CFG.data_dir, "spoolcenter.db"))
AUTH = Auth(DB, CFG)
CUPS = Cups(CFG.cups_socket)
CLUSTER = cluster.load(CFG.web_port)
NONCES = cluster.NonceCache()
SYNC = cluster.SyncStatus()
MIRROR_LOCK = threading.Lock()
STATIC = os.path.join(os.path.dirname(__file__), "static")
COOKIE = "sc_session"

# --- polling supply levels in the background ---------------------------------

_markers: dict[str, dict[str, Any]] = {}
_markers_lock = threading.Lock()
_stop = threading.Event()


def refresh_markers(names: list[str] | None = None) -> None:
    try:
        printers = CUPS.printers()
    except CupsError:
        return
    todo = [p for p in printers if (names is None or p["name"] in names)
            and p["device_uri"].startswith(("ipp://", "ipps://", "socket://"))]
    if not todo:
        return

    def poll(p: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
        uri = p["device_uri"]
        return p["name"], device.poll_socket(uri) if uri.startswith("socket://") else device.poll_markers(uri)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(poll, todo))
    now = int(time.time())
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
            AUTH.cleanup()
        except Exception:  # the background worker must never die
            log.exception("Polling supply levels failed")
        _stop.wait(CFG.poll_interval)


def _warm_drivers() -> None:
    try:
        CUPS.drivers()  # the first "lpinfo -m" can take a few seconds
    except CupsError:
        pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    code = AUTH.ensure_setup_code()
    if code:
        log.warning("=" * 60)
        log.warning("First-time setup: setup code  %s", code)
        log.warning("Also stored in %s/%s", CFG.data_dir, SETUP_CODE_FILE)
        log.warning("=" * 60)
    threading.Thread(target=_poller, name="poller", daemon=True).start()
    threading.Thread(target=_warm_drivers, name="drivers", daemon=True).start()
    if CLUSTER.enabled:
        log.info("Redundancy on: %s server, partner %s, floating address %s",
                 CLUSTER.role, CLUSTER.peer_display, CLUSTER.vip_cidr)
        threading.Thread(target=_cluster_worker, name="cluster", daemon=True).start()
    yield
    _stop.set()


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
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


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
            return fwd.split(",")[0].strip()[:64]
    return request.client.host if request.client else "?"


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


def session(request: Request) -> Session:
    s = AUTH.get_session(request.cookies.get(COOKIE))
    if not s:
        raise AppError("login_required", status=401)
    if request.method not in ("GET", "HEAD"):
        check_origin(request)
        if not hmac.compare_digest(request.headers.get("x-csrf-token", "").encode(), s.csrf.encode()):
            raise AppError("csrf", status=403)
    return s


def writable(s: Session = Depends(session)) -> Session:
    """Configuration changes: with redundancy only on the active server."""
    if CLUSTER.enabled:
        state, _ = cluster.local_state()
        if state == "standby":
            raise AppError("cluster_standby", status=409, active=CLUSTER.vip)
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
    if CLUSTER.enabled:
        return CLUSTER.vip  # clients always print to the floating address
    host = _host_only(request.headers.get("host", ""))
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return host if device.HOST_RE.match(host or "") else "SERVER"


# --- pages -------------------------------------------------------------------------

def _index_html() -> str:
    """index.html with a content hash on the asset links, so browsers fetch changed files after an update."""
    digest = hashlib.sha256()
    for name in ("app.css", "i18n.js", "app.js"):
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
        "setup_required": AUTH.setup_required(),
        "authenticated": bool(s),
        "user": s.username if s else None,
        "source": s.source if s else None,
        "csrf": s.csrf if s else None,
        "ldap": CFG.ldap_enabled,
        "license": "AGPL-3.0-or-later",
        "source_url": CFG.source_url,
        "cluster": _cluster_brief() if s else None,
    }


@app.post("/api/setup")
def setup(body: SetupIn, request: Request) -> JSONResponse:
    require_json(request)
    check_origin(request)
    ip = client_ip(request)
    wait = AUTH.limiter.retry_after(f"ip:{ip}", "setup")
    if wait:
        raise AppError("too_many_attempts", status=429, seconds=wait)
    try:
        AUTH.complete_setup(body.code, body.username.strip(), body.password)
    except AppError:
        AUTH.limiter.fail(f"ip:{ip}", "setup")
        raise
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
    keys = (f"ip:{ip}", f"user:{user.lower()}")
    wait = AUTH.limiter.retry_after(*keys)
    if wait:
        raise AppError("too_many_attempts", status=429, seconds=wait)
    source = AUTH.authenticate(user, body.password)
    if not source:
        AUTH.limiter.fail(*keys)
        log.warning("Failed login for %r from %s", user[:64], ip)
        raise AppError("bad_login", status=401)
    AUTH.limiter.success(*keys)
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
    ip = client_ip(request)
    wait = AUTH.limiter.retry_after(f"pw:{ip}")
    if wait:
        raise AppError("too_many_attempts", status=429, seconds=wait)
    try:
        AUTH.change_local_password(body.current, body.new)
    except AppError:
        AUTH.limiter.fail(f"pw:{ip}")
        raise
    AUTH.destroy_other_sessions(request.cookies.get(COOKIE, ""), s.username)
    log.info("Password changed for %s", s.username)
    return {"ok": True}


# --- printers ------------------------------------------------------------------------

GENERIC_MODELS = ("Local Raw Printer", "Generic PostScript Printer")


def _enrich(printers: list[dict[str, Any]], request: Request) -> list[dict[str, Any]]:
    host = public_host(request)
    with _markers_lock:
        cache = dict(_markers)
    for p in printers:
        meta = DB.queue_meta(p["name"]) or {}
        p["driver"] = meta.get("driver", "")
        p["driver_name"] = p["model"]  # what CUPS reports is the driver's name
        dev = cache.get(p["name"]) or {}
        if meta.get("model"):
            p["model"] = meta["model"]
        elif dev.get("model"):
            p["model"] = dev["model"]
        elif (p["model"].endswith("IPP Everywhere") or p["model"] in GENERIC_MODELS
              or p["driver"] in ("model", "")):
            p["model"] = ""  # only the driver's name is known, shown separately
        p["client_url"] = winscript.client_url(host, CFG.cups_port, p["name"])
        p["device"] = cache.get(p["name"])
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
            "cups_port": CFG.cups_port}


class ProbeIn(BaseModel):
    host: str = Field(max_length=255)


@app.post("/api/probe")
def probe(body: ProbeIn, s: Session = Depends(session)) -> dict:
    try:
        return device.probe(body.host)
    except device.DeviceError as exc:
        exc.status = 422
        raise


@app.get("/api/drivers")
def drivers(q: str = "", s: Session = Depends(session)) -> dict:
    return {"drivers": search_drivers(CUPS.drivers(), q[:100])}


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
    uri = build_uri(body.host, body.kind, body.port, body.path, body.tls)
    ppd = body.ppd if body.driver == "model" else ""
    skipped = CUPS.add(body.name, body.display.strip(), body.location.strip(), uri, body.driver,
                       body.shared, _clean_defaults(body.defaults, body.driver), ppd)
    DB.set_queue_meta(body.name, body.driver, int(time.time()), body.model.strip()[:120], ppd)
    config_changed()
    log.info("%s: queue %s created (%s, %s %s)", s.username, body.name, uri, body.driver, ppd)
    threading.Thread(target=refresh_markers, args=([body.name],), daemon=True).start()
    return {"ok": True, "skipped": skipped}


class PrinterUpdate(BaseModel):
    display: str = Field(max_length=80)
    location: str = Field(default="", max_length=120)
    shared: bool
    defaults: dict[str, str] = Field(default_factory=dict)
    driver: str = Field(default="", max_length=20)   # empty = keep the driver
    ppd: str = Field(default="", max_length=255)


@app.put("/api/printers/{name}")
def update_printer(name: str, body: PrinterUpdate, s: Session = Depends(writable)) -> dict:
    current = _find(name)
    defaults = _clean_defaults(body.defaults)
    if body.driver:
        meta = DB.queue_meta(name) or {}
        ppd = body.ppd if body.driver == "model" else ""
        if body.driver != meta.get("driver") or ppd != meta.get("ppd", ""):
            CUPS.change_driver(name, body.driver, ppd, current["device_uri"])
            DB.set_queue_meta(name, body.driver, int(time.time()), None, ppd)
            defaults = _clean_defaults(body.defaults, body.driver)  # new driver, new defaults
            log.info("%s: driver of %s changed to %s %s", s.username, name, body.driver, ppd)
    try:
        skipped = CUPS.modify(name, body.display.strip(), body.location.strip(), body.shared,
                              defaults if body.driver != "raw" else {})
    finally:
        config_changed()
    log.info("%s: queue %s changed", s.username, name)
    return {"ok": True, "skipped": skipped}


@app.get("/api/printers/{name}/options")
def printer_options(name: str, s: Session = Depends(session)) -> dict:
    p = _find(name)
    meta = DB.queue_meta(name) or {}
    return {**CUPS.options(name), "driver": meta.get("driver", ""), "ppd": meta.get("ppd", ""),
            "driver_name": p["model"]}


class SharedIn(BaseModel):
    shared: bool


@app.post("/api/printers/{name}/shared")
def set_shared(name: str, body: SharedIn, s: Session = Depends(writable)) -> dict:
    _find(name)
    CUPS.set_shared(name, body.shared)
    config_changed()
    log.info("%s: %s %s", s.username, name, "shared" if body.shared else "unshared")
    return {"ok": True}


@app.delete("/api/printers/{name}")
def delete_printer(name: str, s: Session = Depends(writable)) -> dict:
    _find(name)
    CUPS.delete(name)
    DB.delete_queue(name)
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
    _find(name)
    result: dict[str, Any] = {"ok": True}
    if body.action == "test":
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


@app.get("/api/settings")
def get_settings(request: Request, s: Session = Depends(session)) -> dict:
    st = DB.get_settings()
    return {**st, "detected_host": public_host(request) if not st["public_host"] else "",
            "cups_port": CFG.cups_port, "web_port": CFG.web_port, "version": config.VERSION,
            "ldap": {"enabled": CFG.ldap_enabled, "url": CFG.ldap_url, "group": CFG.ldap_admin_group},
            "poll_interval": CFG.poll_interval, "source": s.source}


@app.put("/api/settings")
def put_settings(body: SettingsIn, s: Session = Depends(writable)) -> dict:
    host = body.public_host.strip()
    if host:
        host = device.normalize_host(host)
    DB.set_setting("public_host", host)
    DB.set_setting("hide_job_names", body.hide_job_names)
    config_changed()
    log.info("%s: settings changed", s.username)
    return {"ok": True}


# --- distribution ------------------------------------------------------------------------

class ScriptIn(BaseModel):
    title: str = Field(default="Printers", max_length=80)
    printers: list[str] = Field(max_length=200)
    default: str = Field(default="", max_length=63)
    remove_unlisted: bool = False


@app.post("/api/script")
def make_script(body: ScriptIn, request: Request, s: Session = Depends(session)) -> dict:
    printers = {p["name"]: p for p in CUPS.printers()}
    host = public_host(request)
    lg = lang(request)
    chosen = []
    for name in body.printers:
        p = printers.get(name)
        if not p:
            raise AppError("queue_missing", name=name)
        chosen.append({"name": p["display"], "url": winscript.client_url(host, CFG.cups_port, name),
                       "location": p["location"], "shared": p["shared"]})
    if not chosen:
        raise AppError("pick_printer")
    result = {
        "machine": winscript.machine_script(body.title, host, chosen, body.remove_unlisted, lg),
        "user": "",
        "not_shared": [c["name"] for c in chosen if not c["shared"]],
    }
    if body.default:
        if body.default not in body.printers:
            raise AppError("default_not_selected")
        result["user"] = winscript.default_printer_script(body.title, printers[body.default]["display"], lg)
    return result


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    printers: list[str] = Field(max_length=200)
    default: str = Field(default="", max_length=63)
    remove_unlisted: bool = False


@app.get("/api/templates")
def list_templates(s: Session = Depends(session)) -> dict:
    return {"templates": DB.templates()}


def _template_data(body: TemplateIn) -> dict:
    return {"printers": [p for p in body.printers if isinstance(p, str)][:200],
            "default": body.default, "remove_unlisted": body.remove_unlisted}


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
        entries.append({
            "name": p["name"], "display": p["display"], "location": p["location"],
            "device_uri": p["device_uri"], "driver": meta.get("driver") or "everywhere",
            "ppd": meta.get("ppd", ""), "model": meta.get("model", ""),
            "shared": p["shared"], "defaults": _safe_options(p["name"]),
            "enabled": p["state"] != "stopped", "accepting": p["accepting"],
        })
    return {
        "format": "spoolcenter-backup",
        "version": 1,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "settings": DB.get_settings(),
        "printers": entries,
        "templates": [{k: v for k, v in t.items() if k != "id"} for t in DB.templates()],
    }


@app.get("/api/backup")
def backup(s: Session = Depends(session)) -> Response:
    data = config_snapshot()
    stamp = time.strftime("%Y%m%d-%H%M")
    return Response(json.dumps(data, indent=2, ensure_ascii=False), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="spoolcenter-{stamp}.json"'})


class RestoreIn(BaseModel):
    format: str
    version: int
    settings: dict[str, Any] = Field(default_factory=dict)
    printers: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    templates: list[dict[str, Any]] = Field(default_factory=list, max_length=500)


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
            if p.get("enabled") is False:
                CUPS.action(name, "pause")
            if p.get("accepting") is False:
                CUPS.action(name, "reject")
            report.append({"name": name, "ok": True, "message": tr("restore_created", lg)})
        except AppError as exc:
            report.append({"name": name, "ok": False, "message": exc.text(lg)})
    _apply_settings(body.settings or {})
    known = {t["name"] for t in DB.templates()}
    for t in body.templates:
        try:
            tin = TemplateIn(**t)
        except Exception:
            continue
        if tin.name not in known:
            DB.save_template(None, tin.name, _template_data(tin))
    config_changed()
    log.info("%s: backup restored (%d printers)", s.username, len(body.printers))
    return {"report": report}


# --- redundancy ----------------------------------------------------------------------------------

def _cluster_brief() -> dict[str, Any]:
    if not CLUSTER.enabled:
        return {"enabled": False}
    state, detail = cluster.local_state()
    return {"enabled": True, "state": state, "detail": detail, "role": CLUSTER.role, "vip": CLUSTER.vip,
            "peer": CLUSTER.peer_display}


@app.get("/api/cluster")
def cluster_status(s: Session = Depends(session)) -> dict[str, Any]:
    if not CLUSTER.enabled:
        return {"enabled": False}
    return {**_cluster_brief(), "vip_cidr": CLUSTER.vip_cidr, "name": CLUSTER.name, "node": socket.gethostname(),
            "sync_interval": CLUSTER.sync_interval, "revision": config_revision(), "version": config.VERSION,
            **SYNC.as_dict()}


def _peer_request(request: Request, path: str) -> str:
    if not CLUSTER.enabled:
        raise AppError("not_found", status=404)
    ip = request.client.host if request.client else ""
    try:
        return cluster.verify_request(CLUSTER, NONCES, ip, "GET", path, dict(request.headers))
    except cluster.ClusterError as exc:
        log.warning("Redundancy: request from %s refused: %s", ip, exc)
        raise AppError("forbidden", status=403) from exc


def _signed(nonce: str, data: dict[str, Any]) -> Response:
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    return Response(body, media_type="application/json",
                    headers={"X-Cluster-Signature": cluster.sign_response(CLUSTER.key, nonce, body)})


def _peer_brief() -> dict[str, Any]:
    state, _ = cluster.local_state()
    return {"state": state, "version": config.VERSION, "revision": config_revision(), "role": CLUSTER.role}


@app.get("/api/cluster/status", include_in_schema=False)
def cluster_peer_status(request: Request) -> Response:
    nonce = _peer_request(request, "/api/cluster/status")
    return _signed(nonce, {**_peer_brief(), "fingerprint": cluster.fingerprint(config_snapshot())})


@app.get("/api/cluster/snapshot", include_in_schema=False)
def cluster_peer_snapshot(request: Request) -> Response:
    nonce = _peer_request(request, "/api/cluster/snapshot")
    with MIRROR_LOCK:
        brief = _peer_brief()
        snap = config_snapshot()
    return _signed(nonce, {**brief, "snapshot": snap})


def mirror(snap: dict[str, Any]) -> list[dict[str, Any]]:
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
            report.append({"name": name, "action": "error", "message": exc.text("en")})
    for name, p in wanted.items():
        try:
            action = _mirror_printer(name, p, local.get(name))
            if action:
                report.append({"name": name, "action": action})
        except AppError as exc:
            report.append({"name": name, "action": "error", "message": exc.text("en")})
    _apply_settings(snap.get("settings") if isinstance(snap.get("settings"), dict) else {})
    _mirror_templates([t for t in snap.get("templates") or [] if isinstance(t, dict)])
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
    action = ""
    if cur is None:
        CUPS.add(name, display, location, uri, driver, shared, defaults, ppd)
        DB.set_queue_meta(name, driver, int(time.time()), model, ppd)
        cur = {"state": "idle", "accepting": True}
        action = "created"
    else:
        meta = DB.queue_meta(name) or {}
        if cur["device_uri"] != uri:
            CUPS.set_device(name, uri)
            action = "changed"
        if driver != (meta.get("driver") or "everywhere") or ppd != meta.get("ppd", ""):
            CUPS.change_driver(name, driver, ppd, uri)
            action = "changed"
        if action or model != meta.get("model", ""):
            DB.set_queue_meta(name, driver, int(time.time()), model, ppd)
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
            tin = TemplateIn(**{k: t.get(k) for k in ("name", "printers", "default", "remove_unlisted")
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


def cluster_sync_once() -> None:
    """One round: ask the partner, mirror its configuration if this server should."""
    now = int(time.time())
    try:
        peer = cluster.fetch(CLUSTER, "/api/cluster/status")
    except cluster.ClusterError as exc:
        with SYNC.lock:
            SYNC.peer_reachable, SYNC.peer_state, SYNC.last_error = False, "", str(exc)[:300]
        return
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
            return
        with SYNC.lock:
            healed_fp, healed_at = SYNC.healed_fingerprint, SYNC.healed_at
        heal = cluster.should_heal(state, peer_state, peer_rev, str(peer.get("fingerprint", "")),
                                   cluster.fingerprint(config_snapshot()), healed_fp, healed_at, time.time())
        if not heal:
            return
        log.warning("Redundancy: configuration differs from the active server – repairing")
    data = cluster.fetch(CLUSTER, "/api/cluster/snapshot", timeout=30)
    try:
        rev = float(data.get("revision") or 0)
    except (TypeError, ValueError):
        rev = 0.0
    if not heal and not cluster.should_mirror(state, config_revision(), str(data.get("state", "")), rev):
        return
    snapshot = data.get("snapshot") if isinstance(data.get("snapshot"), dict) else {}
    with SYNC.lock:
        SYNC.healed_fingerprint, SYNC.healed_at = cluster.fingerprint(snapshot), time.time()
    with MIRROR_LOCK:
        report = mirror(snapshot)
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


def _cluster_worker() -> None:
    _stop.wait(3)
    while not _stop.is_set():
        try:
            cluster_sync_once()
        except cluster.ClusterError as exc:
            with SYNC.lock:
                SYNC.last_error = str(exc)[:300]
        except Exception:  # the background worker must never die
            log.exception("Redundancy: synchronisation failed")
        _stop.wait(CLUSTER.sync_interval)
