"""SQLite storage for the admin account, sessions, settings and templates.

CUPS manages the printers themselves. This database only keeps what CUPS
does not know (e.g. which driver path a queue was created with).
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS admin (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    username TEXT NOT NULL,
    pw_hash TEXT NOT NULL,
    updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    source TEXT NOT NULL,
    csrf TEXT NOT NULL,
    created INTEGER NOT NULL,
    last_seen INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS queues (
    name TEXT PRIMARY KEY,
    driver TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    ppd TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    scope TEXT NOT NULL,
    from_file INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL,
    expires INTEGER NOT NULL DEFAULT 0,
    last_used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pages (
    name TEXT NOT NULL,
    source TEXT NOT NULL,
    day TEXT NOT NULL,
    total INTEGER NOT NULL,
    PRIMARY KEY (name, source, day)
);
CREATE TABLE IF NOT EXISTS internal (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# Columns added after the first release: (table, column, definition)
_MIGRATIONS = [
    ("queues", "model", "TEXT NOT NULL DEFAULT ''"),
    ("queues", "ppd", "TEXT NOT NULL DEFAULT ''"),
    # counts "printer read again" (device swapped): the Windows script sets the printer up anew
    ("queues", "generation", "INTEGER NOT NULL DEFAULT 1"),
    # AD groups (JSON list): computers in one of them get the printer from the scripts; [] = all computers
    ("queues", "groups", "TEXT NOT NULL DEFAULT '[]'"),
]

DEFAULT_SETTINGS: dict[str, Any] = {
    "public_host": "",        # address clients use to reach this server
    "hide_job_names": True,   # hide document names in jobs and log
    # printing only over https:// / ipps; None: once there is an own certificate (main.encrypted_only)
    "encrypted_only": False,
    "auto_backup": False,     # save the configuration to the backup folder whenever it changes
    "group_ous": [],          # OUs (DNs) with the AD groups for printers; [] = the whole domain
}


class Database:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)
        self._migrate()
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _migrate(self) -> None:
        for table, column, definition in _MIGRATIONS:
            cols = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def execute(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, args)

    def one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, args).fetchone()

    def all(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    # --- settings ---
    def get_settings(self) -> dict[str, Any]:
        result = dict(DEFAULT_SETTINGS)
        for row in self.all("SELECT key, value FROM settings"):
            if row["key"] in result:
                try:
                    result[row["key"]] = json.loads(row["value"])
                except ValueError:
                    pass
        return result

    def set_setting(self, key: str, value: Any) -> None:
        if key not in DEFAULT_SETTINGS:
            raise KeyError(key)
        self.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (key, json.dumps(value)))

    # --- internal values (not part of settings or backups) ---
    def get_internal(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM internal WHERE key = ?", (key,))
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return default

    def set_internal(self, key: str, value: Any) -> None:
        self.execute("INSERT INTO internal(key, value) VALUES(?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))

    # --- extra queue data ---
    def queue_meta(self, name: str) -> dict[str, str] | None:
        row = self.one("SELECT driver, model, ppd FROM queues WHERE name = ?", (name,))
        return {"driver": row["driver"], "model": row["model"], "ppd": row["ppd"]} if row else None

    def set_queue_meta(self, name: str, driver: str, now: int, model: str | None = None,
                       ppd: str = "") -> None:
        """Stores driver info. model=None keeps the stored device model."""
        self.execute("INSERT INTO queues(name, driver, model, ppd, created) VALUES(?, ?, ?, ?, ?) "
                     "ON CONFLICT(name) DO UPDATE SET driver = excluded.driver, ppd = excluded.ppd, "
                     "model = CASE WHEN ? IS NULL THEN queues.model ELSE excluded.model END",
                     (name, driver, model or "", ppd, now, model))

    def queue_groups(self, name: str) -> list[str]:
        row = self.one("SELECT groups FROM queues WHERE name = ?", (name,))
        try:
            value = json.loads(row["groups"]) if row else []
        except ValueError:
            return []
        return [g for g in value if isinstance(g, str)] if isinstance(value, list) else []

    def set_queue_groups(self, name: str, groups: list[str]) -> None:
        """groups must be checked already (main.clean_groups); the row is created if a queue has none yet."""
        self.execute("INSERT INTO queues(name, driver, created, groups) VALUES(?, '', ?, ?) "
                     "ON CONFLICT(name) DO UPDATE SET groups = excluded.groups",
                     (name, int(time.time()), json.dumps(groups)))

    def queue_generation(self, name: str) -> int:
        row = self.one("SELECT generation FROM queues WHERE name = ?", (name,))
        return int(row["generation"]) if row else 1

    def set_queue_generation(self, name: str, generation: int) -> None:
        """generation 1 is the start; the row is created if a queue has none yet."""
        self.execute("INSERT INTO queues(name, driver, created, generation) VALUES(?, '', ?, ?) "
                     "ON CONFLICT(name) DO UPDATE SET generation = excluded.generation",
                     (name, int(time.time()), max(1, int(generation))))

    def rename_queue(self, old: str, new: str) -> None:
        """A queue got a new name: its driver info and the templates follow."""
        # a leftover row under the new name (queue removed outside Spool Center) would block the rename
        self.execute("DELETE FROM queues WHERE name = ? AND name != ?", (new, old))
        self.execute("UPDATE queues SET name = ? WHERE name = ?", (new, old))
        from . import monitor
        monitor.rename(self, old, new)
        for t in self.templates():
            printers = t.get("printers") or []
            if old not in printers and t.get("default") != old:
                continue
            data = {k: v for k, v in t.items() if k not in ("id", "name")}
            data["printers"] = [new if p == old else p for p in printers]
            if data.get("default") == old:
                data["default"] = new
            self.save_template(t["id"], t["name"], data)

    def delete_queue(self, name: str) -> None:
        # The version is remembered: a queue created again under this name counts on from it, so
        # Windows and Mac scripts set the (possibly different) printer up anew on the computers
        self.set_internal(f"gone_generation:{name.lower()}", self.queue_generation(name))
        self.execute("DELETE FROM queues WHERE name = ?", (name,))
        from . import monitor
        monitor.rename(self, name, None)

    def continue_generation(self, name: str) -> None:
        """A queue (new or renamed) under the name of a deleted one: its version counts on from there."""
        gone = self.get_internal(f"gone_generation:{name.lower()}")
        if isinstance(gone, int) and gone >= 1:
            self.set_queue_generation(name, max(self.queue_generation(name), gone + 1))

    def remove_from_templates(self, name: str) -> None:
        """A deleted queue leaves the templates (a later queue with the same name must not join them)."""
        for t in self.templates():
            printers = t.get("printers") or []
            if name not in printers and t.get("default") != name:
                continue
            data = {k: v for k, v in t.items() if k not in ("id", "name")}
            data["printers"] = [p for p in printers if p != name]
            if data.get("default") == name:
                data["default"] = ""
            self.save_template(t["id"], t["name"], data)

    # --- templates for distribution scripts ---
    def templates(self) -> list[dict[str, Any]]:
        out = []
        for row in self.all("SELECT id, name, data FROM templates ORDER BY name COLLATE NOCASE"):
            try:
                data = json.loads(row["data"])
            except ValueError:
                data = {}
            out.append({"id": row["id"], "name": row["name"], **data})
        return out

    def save_template(self, tid: int | None, name: str, data: dict[str, Any]) -> int:
        payload = json.dumps(data)
        if tid is None:
            cur = self.execute("INSERT INTO templates(name, data) VALUES(?, ?)", (name, payload))
            return int(cur.lastrowid)
        cur = self.execute("UPDATE templates SET name = ?, data = ? WHERE id = ?", (name, payload, tid))
        if cur.rowcount == 0:
            raise KeyError(tid)
        return tid

    def delete_template(self, tid: int) -> bool:
        return self.execute("DELETE FROM templates WHERE id = ?", (tid,)).rowcount > 0
