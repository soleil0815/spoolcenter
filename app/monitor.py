"""What a printer tells beyond printing: page counter, serial number, supplies in pages – and the SNMP access for it.

IPP comes first (it works without any setup), SNMP adds what IPP leaves out. The SNMP credentials are stored in the
internal value "snmp": up to five communities and five SNMP v3 users for all printers, and an own access for single
printers. Page counters are kept per day, to say how much was printed lately.
"""

from __future__ import annotations

import re
import time
from datetime import date, timedelta
from typing import Any

from . import snmp
from .i18n import AppError

KEY = "snmp"
MAX = 5
MIN_PASSWORD = 8            # RFC 3414: shorter ones are not allowed
KEEP_DAYS = 400
WINDOW = 30
MODES = ("default", "off", "community", "v3")


# --- SNMP access -------------------------------------------------------------------------------------

def _text(value: Any, longest: int = 64) -> str:
    value = value if isinstance(value, str) else ""
    if len(value) > longest or not value.isprintable():
        raise AppError("snmp_invalid")
    return value


def clean_user(u: dict[str, Any], old: dict[str, Any] | None = None) -> dict[str, str]:
    """An SNMP v3 user; an empty password keeps the stored one of the same user."""
    old = old or {}
    name, auth, priv = _text(u.get("user"), 32).strip(), _text(u.get("auth")), _text(u.get("priv"))
    if not name:
        raise AppError("snmp_user_missing")
    if auth not in ("", *snmp.AUTH) or priv not in ("", *snmp.PRIV):
        raise AppError("snmp_invalid")
    if priv and not auth:
        raise AppError("snmp_priv_needs_auth")
    keep = old.get("user") == name
    out = {"user": name, "auth": auth, "auth_password": "", "priv": priv, "priv_password": ""}
    for kind in ("auth", "priv"):
        if out[kind]:
            pw = _text(u.get(kind + "_password"), 128) or (str(old.get(kind + "_password") or "") if keep else "")
            if len(pw) < MIN_PASSWORD:
                raise AppError("snmp_password_short", user=name, n=MIN_PASSWORD)
            out[kind + "_password"] = pw
    return out


def clean(data: dict[str, Any], old: dict[str, Any] | None = None) -> dict[str, Any]:
    old = old or {}
    communities = list(dict.fromkeys(c for c in (_text(x).strip() for x in data.get("communities") or []) if c))
    users_in = [u for u in data.get("users") or [] if isinstance(u, dict)]
    if len(communities) > MAX or len(users_in) > MAX:
        raise AppError("snmp_too_many", n=MAX)
    before = {str(u.get("user")): u for u in old.get("users") or []}
    users = [clean_user(u, before.get(str(u.get("user") or "").strip())) for u in users_in]
    if len({u["user"] for u in users}) != len(users):
        raise AppError("snmp_user_twice")
    return {"communities": communities, "users": users}


def clean_own(data: dict[str, Any], old: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The access of a single printer; None = like all others."""
    mode = data.get("mode")
    if mode not in MODES:
        raise AppError("snmp_invalid")
    if mode == "default":
        return None
    if mode == "off":
        return {"mode": "off"}
    if mode == "community":
        community = _text(data.get("community")).strip() or str((old or {}).get("community") or "")
        if not community:
            raise AppError("snmp_community_missing")
        return {"mode": mode, "community": community}
    return {"mode": mode, "user": clean_user(data.get("user") or {}, (old or {}).get("user"))}


def load(db: Any) -> dict[str, Any]:
    raw = db.get_internal(KEY)
    if not isinstance(raw, dict):
        return {"communities": ["public"], "users": [], "printers": {}, "rev": 0}
    return {"communities": list(raw.get("communities") or []), "users": list(raw.get("users") or []),
            "printers": dict(raw.get("printers") or {}), "rev": int(raw.get("rev") or 0)}


def store(db: Any, conf: dict[str, Any], rev: int | None = None) -> None:
    db.set_internal(KEY, {**conf, "rev": rev if rev is not None else max(int(time.time()), int(conf.get("rev") or 0) + 1)})
    apply(db)


def apply(db: Any) -> None:
    conf = load(db)
    snmp.use([{"community": c} for c in conf["communities"]] + conf["users"])


def access(conf: dict[str, Any], name: str) -> list[dict[str, str]] | None:
    """Credentials for one printer; None = those for all, [] = SNMP is off for it."""
    own = conf["printers"].get(name)
    if not own:
        return None
    if own["mode"] == "off":
        return []
    return [{"community": own["community"]}] if own["mode"] == "community" else [own["user"]]


def _public_user(u: dict[str, Any]) -> dict[str, Any]:
    return {"user": u.get("user", ""), "auth": u.get("auth", ""), "priv": u.get("priv", ""),
            "auth_password_set": bool(u.get("auth_password")), "priv_password_set": bool(u.get("priv_password"))}


def view(conf: dict[str, Any]) -> dict[str, Any]:
    return {"communities": conf["communities"], "users": [_public_user(u) for u in conf["users"]], "max": MAX,
            "own": sorted(conf["printers"])}


def view_own(conf: dict[str, Any], name: str) -> dict[str, Any]:
    own = conf["printers"].get(name) or {"mode": "default"}
    return {"mode": own["mode"], "community": own.get("community", ""), "user": _public_user(own.get("user") or {})}


def rename(db: Any, old: str, new: str | None) -> None:
    """A printer got a new name (or None: was deleted): its access and its counters follow."""
    conf = load(db)
    own = conf["printers"].pop(old, None)
    if own:
        if new:
            conf["printers"][new] = own
        store(db, conf)
    db.execute("DELETE FROM pages WHERE name = ?", (new or old,))
    if new:
        db.execute("UPDATE pages SET name = ? WHERE name = ?", (new, old))


# --- merging IPP and SNMP ----------------------------------------------------------------------------

def _same(a: str, b: str) -> bool:
    def plain(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", s.lower())
    return plain(a) == plain(b)


def merge(dev: dict[str, Any], more: dict[str, Any] | None, before: dict[str, Any] | None = None) -> dict[str, Any]:
    """dev: the answer over IPP (or "port 9100 is open"); more: snmp.details; before: what was known until now."""
    out = {**dev, "snmp": more is not None}
    if more is None:
        # one lost packet must not switch the counter to another way of counting
        if before and before.get("snmp") and dev.get("reachable") and before.get("missed", 0) < 3:
            keep = {k: before[k] for k in ("pages", "serial", "pages_from") if k in before}
            out.update(keep, snmp=True, missed=before.get("missed", 0) + 1)
            if not dev.get("markers"):
                out["markers"] = before.get("markers") or []
        return out
    if more["pages"] is not None:
        out["pages"], out["pages_from"] = more["pages"], "snmp"
    out["serial"] = more["serial"] or dev.get("serial", "")
    have, extra = list(dev.get("markers") or []), more["markers"]
    if not have:
        out["markers"] = extra
        return out
    for i, m in enumerate(have):
        hit = next((x for x in extra if _same(x["name"], m["name"])), None)
        if hit is None and len(extra) == len(have) and abs(extra[i]["level"] - m["level"]) <= 2:
            hit = extra[i]             # other names, but the same list with the same levels
        if hit and "pages" in hit and "pages" not in m:
            have[i] = {**m, "pages": hit["pages"]}
    out["markers"] = have
    return out


# --- page counters -----------------------------------------------------------------------------------

def record(db: Any, name: str, dev: dict[str, Any], today: date | None = None) -> None:
    pages, source = dev.get("pages"), dev.get("pages_from")
    if not isinstance(pages, int) or not source:
        return
    day = (today or date.today()).isoformat()
    last = db.one("SELECT day, total FROM pages WHERE name = ? AND source = ? ORDER BY day DESC LIMIT 1", (name, source))
    if last and pages < last["total"]:
        db.execute("DELETE FROM pages WHERE name = ? AND source = ?", (name, source))     # another device now
        last = None
    if not last or last["day"] != day:
        db.execute("INSERT OR REPLACE INTO pages(name, source, day, total) VALUES(?, ?, ?, ?)", (name, source, day, pages))
        cutoff = ((today or date.today()) - timedelta(days=KEEP_DAYS)).isoformat()
        db.execute("DELETE FROM pages WHERE day < ?", (cutoff,))


def lately(db: Any, name: str, dev: dict[str, Any], today: date | None = None) -> dict[str, int] | None:
    """{"pages", "days"} printed in the last 30 days, or since the first count if that is later; None on the first day."""
    pages, source = dev.get("pages"), dev.get("pages_from")
    if not isinstance(pages, int) or not source:
        return None
    now = today or date.today()
    # each row holds the first count of its day
    row = db.one("SELECT day, total FROM pages WHERE name = ? AND source = ? AND day >= ? ORDER BY day LIMIT 1",
                 (name, source, (now - timedelta(days=WINDOW)).isoformat()))
    if not row or pages < row["total"]:
        return None
    days = (now - date.fromisoformat(row["day"])).days
    return {"pages": pages - row["total"], "days": days} if days else None
