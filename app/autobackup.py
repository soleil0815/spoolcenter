"""The configuration as a file for a new server, and saving it by itself whenever it changes.

Two files: "spoolcenter.toml" sets up an empty server through CONFIG_FILE (see configfile.py),
"spoolcenter.json" is the backup that the web interface restores. Neither contains passwords.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from typing import Any

log = logging.getLogger("spoolcenter")

KEEP = 20                       # dated copies of each kind
SETTLE, LOOK = 20, 600          # seconds: after a change until things are quiet; and in any case
KEY = "auto_backup_state"       # internal value: {"digest", "saved", "error"}
DATED = re.compile(r"spoolcenter-\d{8}-\d{6}\.(toml|json)", re.ASCII)


def _toml(value: Any) -> str:
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{_toml(str(k))} = {_toml(v)}" for k, v in value.items()) + " }" if value else "{}"
    if isinstance(value, list):
        return "[" + ", ".join(_toml(v) for v in value) + "]"
    # JSON strings are TOML strings, except that TOML wants the character DEL written out
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _lines(d: dict[str, Any]) -> list[str]:
    return [f"{k} = {_toml(v)}" for k, v in d.items()]


def config_file(snapshot: dict[str, Any], oidc: dict[str, str] | None = None, tokens: list[dict[str, Any]] | None = None,
                own_certificate: bool = False) -> str:
    """The snapshot (main.config_snapshot) as a configuration file. What only the old server knows – passwords,
    keys, certificates – is left as a comment to fill in."""
    todo: list[str] = []
    out: list[str] = []
    st = snapshot.get("settings") or {}
    out += ["[settings]", *_lines({k: st[k] for k in ("public_host", "hide_job_names", "encrypted_only", "group_ous",
                                                      "auto_backup") if st.get(k) not in (None, "", [])}), ""]
    out += ["# The local admin. Without this section, the first person to open the web interface sets it up.",
            "#[admin]", "#username = \"admin\"", "#password_file = \"/run/secrets/spoolcenter_admin\"", ""]
    if own_certificate:
        todo.append("[tls]: the certificate and its key")
        out += ["#[tls]", "#cert_file = \"/config/tls/fullchain.pem\"", "#key_file = \"/run/secrets/spoolcenter_tls_key\"", ""]
    ad = snapshot.get("ad")
    if isinstance(ad, dict) and ad.get("hosts"):
        out += ["[active_directory]", *_lines({k: ad[k] for k in ("hosts", "mode", "domain", "base_dn", "verify", "admin_group",
                                                                  "bind_user") if ad.get(k) not in (None, "")})]
        if ad.get("bind_password_set"):
            todo.append("[active_directory]: the password of the service account")
            out.append("#bind_password_file = \"/run/secrets/spoolcenter_ad\"")
        if ad.get("ca_pem"):
            todo.append("[active_directory]: the certificate authority")
            out.append("#ca_file = \"/config/ad-ca.pem\"")
        out.append("")
    if oidc:
        out += ["[oidc]", *_lines({k: oidc[k] for k in ("issuer", "client_id", "admin_group", "groups_claim", "username_claim",
                                                        "scopes", "label") if oidc.get(k)})]
        if oidc.get("client_secret"):
            todo.append("[oidc]: the client secret")
            out.append("#client_secret_file = \"/run/secrets/spoolcenter_oidc\"")
        if oidc.get("ca_pem"):
            todo.append("[oidc]: the certificate authority")
            out.append("#ca_file = \"/config/oidc-ca.pem\"")
        out.append("")
    for i, tok in enumerate(tokens or [], 1):
        out += ["#[[tokens]]", f"#name = {_toml(str(tok['name']))}", f"#scope = {_toml(str(tok['scope']))}",
                f"#token_file = \"/run/secrets/spoolcenter_token{i}\"", ""]
    if tokens:
        todo.append("[[tokens]]: the API tokens")
    for p in snapshot.get("printers") or []:
        entry = {"name": p["name"], "display": p["display"], "location": p["location"], "uri": p["device_uri"],
                 "driver": p["driver"], "ppd": p["ppd"] if p["driver"] == "model" else "", "model": p["model"],
                 "shared": bool(p["shared"]), "groups": p["groups"], "defaults": p["defaults"] if p["driver"] != "raw" else {}}
        rows = ["[[printers]]", *_lines({k: v for k, v in entry.items() if v not in ("", [], {}, None)})]
        if p["driver"] == "unknown" or not re.match(r"(ipps?|socket)://", p["device_uri"]):
            todo.append(f"printer {_toml(p['name'])}: its driver or address cannot be written down here")
            rows = ["#" + r for r in rows]
        out += [*rows, ""]
    head = ["# Spool Center – configuration file, written by Spool Center itself.",
            "# With it, an empty server sets itself up: see \"Setting up from a file\" in the manual.",
            "# It contains no passwords. Templates of Deployment, the data protection sheet and the e-mail settings are",
            "# only in the backup (JSON)."]
    if todo:
        head += ["#", "# To fill in before use:", *(f"#   - {x}" for x in todo)]
    return "\n".join([*head, "", "version = 1", "", *out]).rstrip() + "\n"


class Saver:
    """m: the application module (app.main)."""

    def __init__(self, m: Any, folder: str):
        self.m, self.folder = m, folder
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.m.DB.get_settings().get("auto_backup") is True

    def view(self) -> dict[str, Any]:
        state = self._state()
        return {"enabled": self.enabled, "folder": self.folder, "saved": int(state.get("saved") or 0),
                "error": str(state.get("error") or "")}

    def _state(self) -> dict[str, Any]:
        state = self.m.DB.get_internal(KEY)
        return state if isinstance(state, dict) else {}

    def files(self) -> dict[str, str]:
        m = self.m
        snapshot = m.config_snapshot()
        return {"toml": m.config_file_text(snapshot),
                "json": json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n"}

    def save(self) -> bool:
        """Writes both files if something changed or one of them is gone; False: did not work."""
        with self._lock:
            state = self._state()
            try:
                files = self.files()
                # "created" and the queue's state change all the time without anybody having changed something
                digest = hashlib.sha256("\n".join(re.sub(r'^\s*"(created|enabled|accepting)": .*$', "", t, flags=re.M)
                                                  for t in files.values()).encode()).hexdigest()
                there = all(os.path.isfile(os.path.join(self.folder, f"spoolcenter.{k}")) for k in files)
                if digest != state.get("digest") or not there:
                    stamp = time.strftime("%Y%m%d-%H%M%S")
                    for kind, text in files.items():
                        self._write(f"spoolcenter-{stamp}.{kind}", text)
                        self._write(f"spoolcenter.{kind}", text)
                    self._tidy()
                    state = {"digest": digest, "saved": int(time.time())}
                    log.info("Configuration saved to %s", self.folder)
                elif not state.get("error"):
                    return True
                self.m.DB.set_internal(KEY, {**state, "error": ""})
                return True
            except (OSError, self.m.AppError) as exc:
                text = exc.text("en") if isinstance(exc, self.m.AppError) else f"{self.folder}: {exc.strerror or exc}"
                if text != state.get("error"):
                    log.warning("Configuration not saved: %s", text)
                    self.m.DB.set_internal(KEY, {**state, "error": text[:300]})
                return False

    def _write(self, name: str, text: str) -> None:
        path = os.path.join(self.folder, name)
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".tmp", path)

    def _tidy(self) -> None:
        dated = sorted(n for n in os.listdir(self.folder) if DATED.fullmatch(n))
        for kind in ("toml", "json"):
            for name in [n for n in dated if n.endswith(kind)][:-KEEP]:
                os.remove(os.path.join(self.folder, name))

    def run(self, stop: threading.Event) -> None:
        seen, looked = -1.0, 0.0
        while not stop.wait(SETTLE):
            try:
                if not self.enabled or not self.m.CUPS.alive():
                    continue
                rev = self.m.config_revision()
                if rev != seen or time.monotonic() - looked >= LOOK:
                    if rev != seen and time.time() - rev < SETTLE:
                        continue            # somebody is still at it
                    looked = time.monotonic()
                    if self.save():
                        seen = rev
            except Exception:               # the background worker must never die
                log.exception("Saving the configuration failed")
                looked = time.monotonic()
