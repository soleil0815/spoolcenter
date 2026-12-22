"""The daily look for a new version."""

from __future__ import annotations

import io
import json
import threading
import urllib.error

import pytest

from app import updates
from app.db import Database

URL = "https://github.com/soleil0815/spoolcenter"


@pytest.mark.parametrize("text, version", [
    ("v0.20.0", (0, 20, 0, 0)), ("0.20.0-s2", (0, 20, 0, 2)), ("dev", None), ("0.20", None), ("v1.2.3-beta", None),
    ("0.20.0\n", None), ("٠.٢.٠", None), (None, None), ("1.0.0/../../x", None),
])
def test_parse(text, version):
    assert updates.parse(text) == version


def test_repository():
    assert updates.repository(URL) == updates.repository(URL + ".git") == updates.repository(URL + "/") == "soleil0815/spoolcenter"
    for other in ("https://git.firma.local/x/y", "http://github.com/a/b", "https://github.com/a", "https://github.com/a/b/tree/c",
                  "https://github.com.evil.example/a/b"):
        assert updates.repository(other) == ""


@pytest.fixture()
def checker(tmp_path, monkeypatch):
    def make(version: str, *tags: str, url: str = URL, fail: Exception | None = None):
        asked = []

        def urlopen(req, timeout):
            asked.append(req)
            if fail:
                raise fail
            return io.BytesIO(json.dumps([{"tag_name": t, "draft": t == "v9.9.9", "prerelease": False} for t in tags]).encode())
        monkeypatch.setattr(updates.urllib.request, "urlopen", urlopen)
        return updates.Checker(Database(str(tmp_path / f"{version}.db")), version, url), asked
    return make


@pytest.mark.parametrize("version, tags, latest, security", [
    ("0.20.0", ["v0.20.0", "v0.19.0"], "", False),
    ("0.19.0", ["v0.20.0", "v0.19.0"], "0.20.0", False),
    ("0.9.0", ["v0.10.0"], "0.10.0", False),                              # numbers, not letters
    ("0.20.0", ["v0.20.0-s1", "v0.20.0"], "0.20.0-s1", True),
    ("0.20.0-s1", ["v0.20.0-s1", "v0.20.0"], "", False),
    ("0.19.0", ["v0.21.0", "v0.20.0-s1", "nonsense"], "0.21.0", True),    # a security update in between counts
    ("0.20.0", ["v9.9.9", "v0.20.0"], "", False),                         # a draft
    ("0.21.0", ["v0.20.0"], "", False),
])
def test_notice(checker, version, tags, latest, security):
    c, _ = checker(version, *tags)
    assert c.view()["latest"] == "" and c.view()["checked"] == 0
    assert c.check() is True
    v = c.view()
    assert (v["latest"], v["security"]) == (latest, security) and v["checked"] > 0
    assert v["url"] == (f"{URL}/releases/tag/v{latest}" if latest else "")


def test_nothing_about_the_server_is_sent(checker):
    c, asked = checker("0.20.0", "v0.20.0")
    c.check()
    assert asked[0].full_url == "https://api.github.com/repos/soleil0815/spoolcenter/releases?per_page=30"
    assert asked[0].data is None and dict(asked[0].header_items()) == \
        {"Accept": "application/vnd.github+json", "User-agent": "SpoolCenter"}


def test_no_internet_keeps_what_is_known(checker):
    c, _ = checker("0.19.0", "v0.20.0")
    c.check()
    broken, _ = checker("0.19.0", fail=urllib.error.URLError("no route"))
    assert broken.check() is False and broken.view()["latest"] == "0.20.0"


def test_own_build_or_other_source_never_asks(checker):
    for version, url in (("dev", URL), ("0.20.0", "https://git.firma.local/x/y")):
        c, asked = checker(version, "v9.0.0", url=url)
        stop = threading.Event()
        c.run(stop)                                                        # returns at once
        assert c.check() is False and not asked and c.view()["possible"] is False


def test_runs_soon_then_daily_and_later_after_a_failure(checker, monkeypatch):
    class Stop:
        def __init__(self, rounds):
            self.waits, self.rounds = [], rounds

        def wait(self, seconds):
            self.waits.append(seconds)
            return len(self.waits) > self.rounds
    c, asked = checker("0.20.0", "v0.20.0")
    stop = Stop(1)
    c.run(stop)
    assert 30 <= stop.waits[0] <= 120 and stop.waits[1] >= updates.DAY and len(asked) == 1
    stop = Stop(0)
    c.run(stop)                                                            # restarted: asked only a moment ago
    assert updates.DAY - 60 < stop.waits[0] <= updates.DAY
    broken, _ = checker("0.18.0", fail=OSError("no"))
    stop = Stop(1)
    broken.run(stop)
    assert updates.RETRY <= stop.waits[1] < updates.DAY
