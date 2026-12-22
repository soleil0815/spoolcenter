"""Setting Spool Center up from a file (CONFIG_FILE, TOML or JSON) instead of clicking.

Two halves, because the file and the secrets it points to usually belong to root:

- resolve(): the start script (root) reads and checks the file and the files named in it, and writes
  everything into one JSON file only the web interface's user can read. Unknown names are errors: a
  typo must not silently leave something out.
- Applier: the web interface makes the configuration equal to it – at the start and whenever the file
  or one of its secrets changes. What the file does not mention stays as it is and stays editable; what
  it does mention is read-only in the web interface.

An invalid file changes nothing: printing goes on with the last valid configuration, the errors are in
the log and in the web interface.

    python3 -m app.configfile check FILE              (spoolcenter-config-check in the container)
    python3 -m app.configfile resolve FILE OUT DEPS   (start script)
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from typing import Any

log = logging.getLogger("spoolcenter.file")

MAX_FILE = 1024 * 1024
MAX_SECRET = 200_000
MAX_PRINTERS = 2000
TEXT, FLAG, LIST = "text", "true or false", "a list of texts"

# section → name → (type, required). "…_file" names are replaced by the content of the file they name.
SETTINGS = {"public_host": (TEXT, False), "hide_job_names": (FLAG, False), "encrypted_only": (FLAG, False),
            "auto_backup": (FLAG, False), "group_ous": (LIST, False)}
SECTIONS: dict[str, dict[str, tuple[str, bool]]] = {
    "settings": SETTINGS,
    "admin": {"username": (TEXT, True), "password_file": (TEXT, True)},
    "tls": {"cert_file": (TEXT, True), "key_file": (TEXT, True)},
    "active_directory": {"hosts": (LIST, True), "mode": (TEXT, True), "domain": (TEXT, False), "base_dn": (TEXT, False),
                         "verify": (FLAG, False), "admin_group": (TEXT, False), "bind_user": (TEXT, False),
                         "bind_password_file": (TEXT, False), "ca_file": (TEXT, False)},
    "oidc": {"issuer": (TEXT, True), "client_id": (TEXT, True), "client_secret_file": (TEXT, False),
             "admin_group": (TEXT, True), "groups_claim": (TEXT, False), "username_claim": (TEXT, False),
             "scopes": (TEXT, False), "label": (TEXT, False), "ca_file": (TEXT, False)},
}
LISTS: dict[str, dict[str, tuple[str, bool]]] = {
    "tokens": {"name": (TEXT, True), "scope": (TEXT, True), "token_file": (TEXT, True)},
    "printers": {"name": (TEXT, True), "address": (TEXT, False), "uri": (TEXT, False), "display": (TEXT, False), "location": (TEXT, False),
                 "driver": (TEXT, False), "ppd": (TEXT, False), "model": (TEXT, False), "shared": (FLAG, False),
                 "groups": (LIST, False), "defaults": ("a table", False)},
}
TOP = {"version", "remove_unlisted_printers", *SECTIONS, *LISTS}


def _read(path: str, limit: int) -> bytes:
    if not path.startswith("/"):
        raise ValueError("an absolute path is needed")
    if not os.path.isfile(path):       # also no pipe or device, which could block the start
        raise ValueError("file not found")
    with open(path, "rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("file too large")
    return data


def _is(value: Any, kind: str) -> bool:
    if kind == TEXT:
        return isinstance(value, str)
    if kind == FLAG:
        return isinstance(value, bool)
    if kind == LIST:
        return isinstance(value, list) and all(isinstance(x, str) for x in value)
    return isinstance(value, dict) and all(isinstance(x, str) for x in value.values())


def resolve(path: str) -> dict[str, Any]:
    """{"errors": [...], "config": {...}, "files": [...]} – config only if there are no errors."""
    errors: list[str] = []
    files = [path]
    try:
        raw = _read(path, MAX_FILE).decode("utf-8-sig")
        data = json.loads(raw) if path.lower().endswith(".json") else tomllib.loads(raw)
    except (OSError, ValueError) as exc:      # includes TOML and JSON errors with line and column
        return {"errors": [f"{path}: {getattr(exc, 'strerror', None) or exc}"], "config": {}, "files": files}
    if not isinstance(data, dict):
        return {"errors": [f"{path}: a table is expected"], "config": {}, "files": files}

    def entry(where: str, value: Any, fields: dict[str, tuple[str, bool]]) -> dict[str, Any]:
        if not isinstance(value, dict):
            errors.append(f"{where}: a table is expected")
            return {}
        out: dict[str, Any] = {}
        for k in value:
            if k not in fields:
                errors.append(f"{where}: unknown name \"{str(k)[:60]}\" (known: {', '.join(fields)})")
        for k, (kind, needed) in fields.items():
            if k not in value:
                if needed:
                    errors.append(f"{where}: \"{k}\" is missing")
                continue
            v = value[k]
            if not _is(v, kind):
                errors.append(f"{where}: \"{k}\" must be {kind}")
            elif k.endswith("_file"):
                files.append(v)
                try:
                    out[k[:-5]] = _read(v, MAX_SECRET).decode("utf-8").strip()
                    if not out[k[:-5]]:
                        errors.append(f"{where}: {v} is empty")
                except (OSError, ValueError) as exc:
                    why = "not a text file" if isinstance(exc, UnicodeDecodeError) else \
                        getattr(exc, "strerror", None) or exc
                    errors.append(f"{where}: \"{k}\" = {v[:200]}: {why}")
            else:
                out[k] = v
        return out

    for k in data:
        if k not in TOP:
            errors.append(f"unknown name \"{str(k)[:60]}\" (known: {', '.join(sorted(TOP))})")
    if data.get("version") != 1 or isinstance(data.get("version"), bool):
        errors.append("\"version = 1\" is missing at the top")
    config: dict[str, Any] = {k: entry(f"[{k}]", data[k], f) for k, f in SECTIONS.items() if k in data}
    for k, fields in LISTS.items():
        if k not in data:
            continue
        if not isinstance(data[k], list) or len(data[k]) > MAX_PRINTERS:
            errors.append(f"{k}: a list is expected")
            continue
        config[k] = []
        seen: set[str] = set()
        for i, item in enumerate(data[k], 1):
            name = item.get("name") if isinstance(item, dict) else None
            where = f"{k} \"{name[:63]}\"" if isinstance(name, str) else f"{k} no. {i}"
            config[k].append(entry(where, item, fields))
            if isinstance(name, str):
                if name.lower() in seen:
                    errors.append(f"{where}: listed twice")
                seen.add(name.lower())
    exact = data.get("remove_unlisted_printers", False)
    if not isinstance(exact, bool):
        errors.append("\"remove_unlisted_printers\" must be true or false")
    elif exact and "printers" not in data:
        # would delete every printer; an intended empty list has to be written down (printers = [])
        errors.append("\"remove_unlisted_printers\" needs \"printers\"")
    config["exact"] = exact is True
    errors += _values(config)
    return {"errors": errors, "config": {} if errors else config, "files": files}


def _values(c: dict[str, Any]) -> list[str]:
    """What can be said about the values without the running server."""
    from . import addir, device, oidc
    from .auth import TOKEN_RE, USERNAME_RE, check_new_password, check_token
    from .cups import DEFAULT_KEYS, DRIVERS, NAME_RE, PPD_NAME_RE, Cups
    from .i18n import AppError
    out: list[str] = []

    def check(where: str, fn: Any) -> None:
        try:
            fn()
        except AppError as exc:
            out.append(f"{where}: {exc.text('en')}")
        except (KeyError, TypeError):
            pass     # something is missing or of the wrong type: reported already

    st = c.get("settings", {})
    if st.get("public_host"):
        check("[settings] public_host", lambda: device.normalize_host(st["public_host"]))
    for dn in st.get("group_ous", []):
        check("[settings] group_ous", lambda dn=dn: addir.check_any_dn(dn))
    a = c.get("admin", {})
    if a.get("username") and not USERNAME_RE.match(a["username"]):
        out.append("[admin]: " + AppError("username_invalid").text("en"))
    if a.get("password"):
        check("[admin] password_file", lambda: check_new_password(a["password"]))
    if c.get("active_directory", {}).get("hosts") is not None and "mode" in c["active_directory"]:
        check("[active_directory]", lambda: addir.clean(c["active_directory"]))
    if all(c.get("oidc", {}).get(k) for k in ("issuer", "client_id", "admin_group")):
        check("[oidc]", lambda: oidc.clean({**c["oidc"], "ca_pem": c["oidc"].get("ca", ""),
                                             "client_secret": c["oidc"].get("client_secret", "")}))
    for t in c.get("tokens", []):
        if "name" in t and "scope" in t:
            check(f"tokens \"{t['name'][:40]}\"", lambda t=t: check_token(t["name"], t["scope"]))
        if t.get("token") and not TOKEN_RE.match(t["token"]):
            out.append(f"tokens \"{t.get('name', '?')[:40]}\": the token needs 32 to 200 letters, digits or _.~+/=-")
    for p in c.get("printers", []):
        if "name" not in p:
            continue
        where = f"printers \"{p['name'][:63]}\""
        if not NAME_RE.match(p["name"]):
            out.append(f"{where}: " + AppError("queue_name_invalid").text("en"))
        check(where, lambda p=p: Cups.validate("x", p.get("display") or p["name"], p.get("location", "")))
        if ("address" in p) == ("uri" in p):
            out.append(f"{where}: either \"address\" (Spool Center finds out the rest) or \"uri\" is needed")
            continue
        if "address" in p:
            if "driver" in p or "ppd" in p:
                out.append(f"{where}: with \"address\" the driver is found automatically; to choose it, give \"uri\"")
            check(where, lambda p=p: device.normalize_host(device.split_host_port(p["address"])[0]))
            check(where, lambda p=p: Cups.check_defaults(p.get("defaults")))
            continue
        uri = p.get("uri", "")
        if uri and not re.match(r"^(ipps?|socket)://", uri):
            out.append(f"{where}: \"uri\" must start with ipp://, ipps:// or socket://")
        driver = driver_of(p)
        if driver not in DRIVERS:
            out.append(f"{where}: \"driver\" must be one of {', '.join(DRIVERS)}")
        elif uri.startswith("socket://") and "driver" not in p:
            out.append(f"{where}: a socket:// printer needs \"driver\" (model, postscript or raw)")
        elif (driver == "model") != bool(p.get("ppd")):
            out.append(f"{where}: \"driver\" = \"model\" and \"ppd\" belong together")
        elif p.get("ppd") and not PPD_NAME_RE.match(p["ppd"]):
            out.append(f"{where}: \"ppd\" is not a driver name")
        for k in p.get("defaults", {}):
            if k not in DEFAULT_KEYS:
                out.append(f"{where}: unknown default \"{k[:60]}\" (known: {', '.join(DEFAULT_KEYS)})")
        check(where, lambda p=p: Cups.check_defaults(p.get("defaults")))
    return out


def driver_of(p: dict[str, Any]) -> str:
    return p.get("driver") or "everywhere"


# --- making the configuration equal to the file --------------------------------------------------------

class Applier:
    """m: the application module (app.main), which owns database, CUPS and the helpers used here."""

    RETRY = 60

    def __init__(self, m: Any, path: str):
        self.m, self.path = m, path
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.sections: dict[str, Any] = {}      # what the last valid file sets
        self.printers: set[str] = set()
        self.exact = False
        self.errors: list[str] = []
        self.applied = 0

    # --- questions of the web interface ---
    def view(self) -> dict[str, Any] | None:
        if not self.path:
            return None
        return {"sections": sorted(self.sections), "settings": sorted(self.sections.get("settings") or []),
                "printers": len(self.printers), "exact": self.exact, "errors": self.errors[:50], "applied": self.applied}

    def free(self, section: str) -> None:
        if section in self.sections:
            raise self.m.AppError("managed", status=409)

    def free_printer(self, name: str) -> None:
        if name in self.printers:
            raise self.m.AppError("managed", status=409)

    def free_settings(self, wanted: dict[str, Any]) -> None:
        st = self.m.DB.get_settings()
        for k in self.sections.get("settings") or []:
            if k in wanted and wanted[k] != st.get(k):
                raise self.m.AppError("managed", status=409)

    # --- work ---
    def start(self) -> None:
        if not self.path:
            self._remember({})
            # tokens of a file that is no longer used must not stay valid
            if self.m.AUTH.file_tokens([]):
                log.info("Configuration file no longer used: its API tokens are removed")
            return
        known = self.m.DB.get_internal("file_managed")
        if isinstance(known, dict):
            self._take(known)
        threading.Thread(target=self._run, name="config-file", daemon=True).start()

    def kick(self) -> None:
        """Something else changed the configuration (a restored backup): compare again."""
        self.wake.set()

    def _take(self, managed: dict[str, Any]) -> None:
        self.sections = dict(managed.get("sections") or {})
        self.printers = set(managed.get("printers") or [])
        self.exact = bool(managed.get("exact"))

    def _remember(self, managed: dict[str, Any]) -> None:
        self.m.DB.set_internal("file_managed", managed)
        self._take(managed)

    def _active(self) -> bool:
        c = self.m.CLUSTER.get()
        return not c.configured or self.m.cluster.local_state()[0] == "active"

    def _run(self) -> None:
        seen, again, was_active = "", 0.0, True
        while not self.m._stop.is_set():
            try:
                with open(self.path, "rb") as f:
                    raw = f.read()
            except OSError:
                raw = b""
            digest = hashlib.sha256(raw).hexdigest()
            active = self._active()
            due = digest != seen or self.wake.is_set() or (again and time.monotonic() >= again) or (active and not was_active)
            if raw and due and self.m.CUPS.alive():
                self.wake.clear()
                seen, was_active, again = digest, active, 0.0
                try:
                    if not self.apply(json.loads(raw), active):
                        again = time.monotonic() + self.RETRY    # e.g. a printer that is switched off
                except Exception:      # the background worker must never die
                    log.exception("Configuration file: failed")
                    self.errors = ["internal error, see the log"]
                    again = time.monotonic() + self.RETRY
            self.wake.wait(2) if not self.wake.is_set() else self.m._stop.wait(2)

    def apply(self, data: dict[str, Any], active: bool = True) -> bool:
        """True: everything is as the file says."""
        with self.lock:
            if data.get("errors"):
                errors = [str(e) for e in data["errors"]]
                if errors != self.errors:
                    for e in errors[:50]:
                        log.error("Configuration file: %s", e)
                self.errors = errors
                return True       # only a changed file can help
            c = data["config"]
            errors = []
            self._remember({"sections": {k: sorted(v) if isinstance(v, dict) else True for k, v in c.items() if k in SECTIONS
                                         or k == "tokens"},
                            "printers": [p["name"] for p in c.get("printers", [])], "exact": c.get("exact") is True})
            done: list[str] = []
            steps = [("admin", self._admin), ("tls", self._tls), ("oidc", self._oidc), ("tokens", self._tokens)]
            if active:            # the standby server gets these from the active one
                steps += [("settings", self._settings), ("active_directory", self._ad)]
            if "tokens" not in c:
                self.m.AUTH.file_tokens([])
            for name, fn in steps:
                if name not in c:
                    continue
                try:
                    if fn(c[name]):
                        done.append(name)
                except self.m.AppError as exc:
                    errors.append(f"[{name}]: {exc.text('en')}")
            if active and "printers" in c:
                done += self._printers(c["printers"], c.get("exact") is True, errors)
            for e in errors:
                if e not in self.errors:
                    log.error("Configuration file: %s", e)
            if done:
                log.info("Configuration file applied: %s", ", ".join(done))
            elif self.errors and not errors:
                log.info("Configuration file: no errors any more")
            self.errors, self.applied = errors, int(time.time())
            return not errors

    def _admin(self, a: dict[str, str]) -> bool:
        return self.m.AUTH.file_admin(a["username"], a["password"])

    def _tls(self, c: dict[str, str]) -> bool:
        import base64
        certs = self.m._certs()
        digest = hashlib.sha256((c["cert"] + "\0" + c["key"]).encode()).hexdigest()
        if certs.own and self.m.DB.get_internal("file_tls") == digest:
            return False
        certs.install(base64.b64encode(c["cert"].encode()).decode(), base64.b64encode(c["key"].encode()).decode(), "")
        self.m.DB.set_internal("file_tls", digest)
        self.m.write_print_conf()
        return True

    def _oidc(self, c: dict[str, str]) -> bool:
        conf = self.m.oidc.clean({**{k: v for k, v in c.items() if k != "ca"}, "ca_pem": c.get("ca", ""),
                                  "client_secret": c.get("client_secret", "")})
        if conf == self.m.AUTH.oidc_conf():
            return False
        self.m.DB.set_internal("oidc", conf)      # not asked here: the provider may start later than this server
        return True

    def _tokens(self, tokens: list[dict[str, str]]) -> bool:
        return self.m.AUTH.file_tokens(tokens)

    def _settings(self, wanted: dict[str, Any]) -> bool:
        m = self.m
        st, changed = m.DB.get_settings(), False
        for k, v in wanted.items():
            if k == "public_host":
                v = m.device.normalize_host(v.strip()) if v.strip() else ""
            elif k == "group_ous":
                v = m._clean_ous(v)
            if v != st.get(k):
                m.DB.set_setting(k, v)
                changed = True
        if changed:
            m.write_print_conf()
            m.config_changed()
        return changed

    def _ad(self, c: dict[str, Any]) -> bool:
        m = self.m
        if m.CFG.ldap_url:
            raise m.AppError("ad_env", status=409)
        data = m.addir.clean({**c, "bind_password": c.get("bind_password", "")})
        pem = m._ca_blocks(c["ca"]) if c.get("ca") else ""
        path = os.path.join(m.CFG.data_dir, "ad-ca.pem")
        try:
            with open(path, encoding="ascii") as f:
                have = f.read()
        except OSError:
            have = ""
        old = m.DB.get_internal("ad")
        old = old if isinstance(old, dict) else {}
        if {k: old.get(k) for k in data} == data and pem == have:
            return False
        if pem:
            m._write_ad_ca(pem)
        elif have:
            os.remove(path)
        m._store_ad(data)
        return True

    def _found(self, p: dict[str, Any], cur: dict[str, Any] | None) -> dict[str, Any]:
        """A printer with only an address, completed. One that is set up already stays as it is: it is asked
        only when it is new, its address changed, or its driver is unknown."""
        m = self.m
        host, port = m.device.split_host_port(p["address"])
        host = m.device.normalize_host(host)
        if cur:
            try:
                _, have, have_port, _, _ = m._uri_parts(cur["device_uri"])
                driver, ppd = m.driver_of(cur, None, m.CUPS.drivers())
                if have == host and port in (None, have_port) and driver:
                    return {"location": cur["location"], **p, "uri": cur["device_uri"], "driver": driver, "ppd": ppd}
            except m.AppError:
                pass
        info = m.look_at(p["address"])
        found = m.suggested_driver(info)
        if not found:
            raise m.AppError("file_no_driver" if info["model"] else "file_no_model", model=info["model"], address=p["address"])
        return {"location": info["location"], "model": info["model"], **p, "uri": info["uri"], "driver": found[0], "ppd": found[1]}

    def _printers(self, wanted: list[dict[str, Any]], exact: bool, errors: list[str]) -> list[str]:
        m, done = self.m, []
        listed = {p["name"] for p in wanted}
        # Asking takes seconds per printer, more if it is off: several at once, and before the queues are locked
        now = {p["name"]: p for p in m.CUPS.printers() if not p["is_class"]}
        with ThreadPoolExecutor(max_workers=16) as pool:
            jobs = [(p, pool.submit(self._found, p, now.get(p["name"])) if "address" in p else None) for p in wanted]
        wanted = []
        for p, job in jobs:
            try:
                wanted.append(job.result() if job else p)
            except m.AppError as exc:
                errors.append(f"printers \"{p['name']}\": {exc.text('en')}")
        with m.MIRROR_LOCK:
            local = {p["name"]: p for p in m.CUPS.printers() if not p["is_class"]}
            for p in wanted:
                name, cur = p["name"], local.get(p["name"])
                try:
                    driver = driver_of(p)
                    meta = m.DB.queue_meta(name) or {}
                    defaults = dict(p.get("defaults") or {})
                    entry = {
                        "device_uri": p["uri"], "driver": driver, "ppd": p.get("ppd", ""),
                        "display": p.get("display") or name, "location": p.get("location", ""),
                        "shared": p.get("shared", True),
                        # what the file does not say stays: model, groups, version, and whether an admin paused it
                        "model": p.get("model", meta.get("model", "")),
                        "groups": m.clean_groups(p["groups"]) if "groups" in p else m.DB.queue_groups(name),
                        "generation": m.DB.queue_generation(name),
                        "enabled": cur["state"] != "stopped" if cur else True,
                        "accepting": bool(cur["accepting"]) if cur else True,
                        "defaults": defaults if cur else m._clean_defaults(defaults, driver),
                    }
                    action = m._mirror_printer(name, entry, cur)
                    if action == "created":
                        m.DB.continue_generation(name)
                    if action:
                        done.append(f"{name} {action}")
                except m.AppError as exc:
                    errors.append(f"printers \"{name}\": {exc.text('en')}")
            for name in sorted(set(local) - listed) if exact else []:      # listed, not wanted: one that is off stays
                try:
                    m.CUPS.delete(name)
                    m.DB.delete_queue(name)
                    m.DB.remove_from_templates(name)
                    done.append(f"{name} removed")
                except m.AppError as exc:
                    errors.append(f"printers \"{name}\": {exc.text('en')}")
        if done:
            m.config_changed()
            threading.Thread(target=m.refresh_markers, daemon=True).start()
        return done


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "check":
        r = resolve(argv[1])
        for e in r["errors"]:
            print(e)
        if not r["errors"]:
            c = r["config"]
            print(f"OK – {len(c.get('printers', []))} printers, sections: "
                  f"{', '.join(k for k in c if k not in ('exact', 'printers')) or '(none)'}")
        return 1 if r["errors"] else 0
    if len(argv) == 4 and argv[0] == "resolve":
        r = resolve(argv[1])
        for path, text in ((argv[2], json.dumps({"errors": r["errors"], "config": r["config"]})),
                           (argv[3], "\n".join(f for f in r["files"] if "\n" not in f) + "\n")):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
        return 0
    print("usage: python3 -m app.configfile check FILE | resolve FILE OUT DEPS", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
