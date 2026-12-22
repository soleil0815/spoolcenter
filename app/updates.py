"""Is there a newer version? Asked once a day at GitHub, so that somebody who runs a fixed version hears of
updates too. Nothing is installed and nothing about this server is sent; without internet nothing happens.
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any

log = logging.getLogger("spoolcenter")

DAY = 86400
RETRY = 6 * 3600
MAX_ANSWER = 5_000_000
KEY = "update_check"            # internal value: {"versions": newest first, "checked": time of the last answer}

Version = tuple[int, int, int, int]


def parse(text: Any) -> Version | None:
    """ "v0.20.0" → (0, 20, 0, 0); "0.20.0-s2" (second security update) → (0, 20, 0, 2)."""
    m = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})(?:-s(\d{1,4}))?", str(text), re.ASCII)
    return (int(m[1]), int(m[2]), int(m[3]), int(m[4] or 0)) if m else None


def name(v: Version) -> str:
    return f"{v[0]}.{v[1]}.{v[2]}" + (f"-s{v[3]}" if v[3] else "")


def repository(source_url: str) -> str:
    """ "owner/name" of the source code, "" if it is not at GitHub (a changed version of somebody else)."""
    m = re.fullmatch(r"https://github\.com/([A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}?)(?:\.git)?/?", source_url)
    return m[1] if m else ""


def fetch(repo: str, timeout: float = 15) -> list[str]:
    """The published versions, newest first."""
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases?per_page=30",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "SpoolCenter"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read(MAX_ANSWER))
    if not isinstance(data, list):
        raise ValueError("unexpected answer")
    found = {v for r in data if isinstance(r, dict) and not r.get("draft") and not r.get("prerelease")
             if (v := parse(r.get("tag_name")))}
    return [name(v) for v in sorted(found, reverse=True)]


class Checker:
    def __init__(self, db: Any, version: str, source_url: str):
        self.db, self.current, self.source_url = db, parse(version), source_url.rstrip("/").removesuffix(".git")
        self.repo = repository(source_url)
        self._lock = threading.Lock()

    @property
    def possible(self) -> bool:
        """Not for a build of one's own ("dev") or source code elsewhere."""
        return bool(self.current and self.repo)

    def check(self) -> bool:
        if not self.possible:
            return False
        with self._lock:
            try:
                versions = fetch(self.repo)
            except (OSError, ValueError, urllib.error.URLError) as exc:
                log.info("Looking for a new version: no answer (%s)", str(exc)[:200])
                return False
            self.db.set_internal(KEY, {"versions": versions, "checked": int(time.time())})
        return True

    def view(self) -> dict[str, Any]:
        """Compared with the running version every time, so the notice is gone right after an update."""
        stored = self.db.get_internal(KEY)
        stored = stored if isinstance(stored, dict) else {}
        out: dict[str, Any] = {"possible": self.possible, "checked": int(stored.get("checked") or 0), "latest": "",
                               "security": False, "url": ""}
        newer = [v for v in map(parse, stored.get("versions") or []) if v and self.current and v > self.current]
        if self.possible and newer:
            latest = name(max(newer))
            out.update(latest=latest, security=any(v[3] for v in newer),
                       url=f"{self.source_url}/releases/tag/v{latest}")
        return out

    def run(self, stop: threading.Event) -> None:
        """In the background: soon after the start (unless asked lately), then once a day."""
        if not self.possible:
            return
        since = time.time() - self.view()["checked"]
        wait = random.uniform(30, 120) if not 0 <= since < DAY else DAY - since
        while not stop.wait(wait):
            try:
                ok = self.check()
            except Exception:       # the background worker must never die
                log.exception("Looking for a new version failed")
                ok = False
            wait = (DAY if ok else RETRY) + random.uniform(0, 1800)
