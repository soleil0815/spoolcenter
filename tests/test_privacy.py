"""The data protection sheet: automatic texts from the settings, own texts, and what has changed since."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from app import cluster, privacy
from app.db import Database

FACTS = {"history": (30, "d"), "log_details": False, "allow": [], "hidden": True, "encrypted_only": True, "https": True,
         "own_certificate": True, "idle_hours": 8, "ad_group": "", "oidc_host": "", "oidc_group": "", "tokens": 0, "printers": 3,
         "printers_encrypted": 3, "backup": False, "redundancy": False, "updates": True, "mails": 0}


@pytest.fixture()
def app_main(tmp_path, monkeypatch):
    from app import main
    db = Database(str(tmp_path / "t.db"))
    monkeypatch.setattr(main, "DB", db)
    monkeypatch.setattr(main.AUTH, "db", db)
    monkeypatch.setattr(main, "CLUSTER", cluster.ConfStore(str(tmp_path / "cluster.conf")))
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(drivers=lambda: [], printers=lambda: [
        {"device_uri": "ipps://192.0.2.10/ipp/print", "is_class": False},
        {"device_uri": "socket://192.0.2.11:9100", "is_class": False},
        {"device_uri": "usb://HP/1320", "is_class": False},
        {"device_uri": "file:///dev/null", "is_class": True}]))
    for k in ("JOB_HISTORY", "CUPS_LOGLEVEL", "ALLOW_FROM"):
        monkeypatch.delenv(k, raising=False)
    return main


def field(view, key):
    return next(f for f in view["fields"] if f["key"] == key)


@pytest.mark.parametrize("value, want", [("", (30, "d")), ("30d", (30, "d")), ("2w", (2, "w")), ("3600", (3600, "s")),
                                         ("Yes", None), ("No", (0, "d")), ("0", (0, "d"))])
def test_history(value, want):
    assert privacy.history(value) == want


def test_texts_follow_the_facts():
    de = privacy.auto(FACTS, "de")
    assert "nach 30 Tagen" in de["retention"] and "nur verschlüsseltes Drucken" in de["measures"]
    assert "3 von 3 Verbindungen" in de["measures"] and "eigenem Zertifikat" in de["measures"]
    assert "GitHub" in de["transfer"] and "Redundanz" not in de["internal"]
    other = {**FACTS, "history": None, "hidden": False, "encrypted_only": False, "own_certificate": False, "ad_group": "Druck-Admins",
             "oidc_host": "auth.firma.local", "oidc_group": "admins", "tokens": 2, "printers_encrypted": 1, "redundancy": True,
             "updates": False, "allow": ["192.0.2.0/24"], "log_details": True, "backup": True}
    en = privacy.auto(other, "en")
    assert "no time limit" in en["retention"] and "not required" in en["measures"] and "192.0.2.0/24" in en["measures"]
    assert "Druck-Admins" in en["internal"] and "auth.firma.local" in en["internal"] and "GitHub" not in en["transfer"]
    assert "auth.firma.local" in en["transfer"] and "container log" in en["categories"].lower()
    assert "nach 1 Tag," in privacy.auto({**FACTS, "history": (1, "d")}, "de")["retention"]
    assert "sobald der Auftrag erledigt ist" in privacy.auto({**FACTS, "history": (0, "d")}, "de")["retention"]
    assert "Reverse Proxy" in privacy.auto({**FACTS, "https": False}, "de")["measures"]
    # nothing left over from building the texts
    for f in (FACTS, other):
        for lang in ("en", "de"):
            assert not re.search(r"\b(None|False|True)\b|\{|\}", json.dumps(list(privacy.auto(f, lang).values())))
    assert privacy.notices(FACTS, "de") == [] and len(privacy.notices(other, "de")) == 6


def test_every_field_is_complete():
    texts = privacy.auto(FACTS, "en")
    assert set(texts) <= set(privacy.KEYS) and set(texts) == set(privacy.auto(FACTS, "de"))
    sections = {s[0] for s in privacy.SECTIONS}
    for key, section, _needed, label, hint in privacy.FIELDS:
        assert section in sections and all(label) and bool(hint[0]) == bool(hint[1])


def test_changes_are_marked_until_saved(app_main):
    main = app_main
    view = privacy.view(main, "de")
    assert not any(f["changed"] for f in view["fields"]) and view["updated"] == 0
    assert "1 von 2 Verbindungen" in field(view, "measures")["auto"]           # USB and classes do not count
    privacy.save(main.DB, {"controller": " Beispiel GmbH\r\nWeg 1 ", "measures": "eigener Text"},
                 {f["key"]: f["digest"] for f in view["fields"]})
    view = privacy.view(main, "en")                                            # another language is no change
    assert not any(f["changed"] for f in view["fields"]) and view["updated"]
    assert field(view, "controller")["value"] == "Beispiel GmbH\nWeg 1"
    main.DB.set_setting("hide_job_names", False)
    view = privacy.view(main, "de")
    assert [f["key"] for f in view["fields"] if f["changed"]] == ["categories", "measures"]
    assert field(view, "measures")["value"] == "eigener Text"


def test_only_known_texts_are_stored():
    c = privacy.clean({"values": {"controller": "a\x00\x1bb\tc", "other": "x", "dpo": 5, "remarks": "  ", "contact": "y" * 9000},
                       "seen": {"purpose": "0123456789abcdef", "legal": "<script>", "x": "0123456789abcdef"}, "updated": "now"})
    assert c == {"values": {"controller": "ab\tc", "contact": "y" * privacy.MAX_TEXT}, "seen": {"purpose": "0123456789abcdef"}, "updated": 0}
    assert privacy.clean(None) == {"values": {}, "seen": {}, "updated": 0}


def test_partner_and_backup(app_main, monkeypatch):
    main = app_main
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(printers=lambda: [], drivers=lambda: []))
    before = main.config_snapshot()
    assert "privacy" not in before                                            # untouched installations stay as they were
    privacy.save(main.DB, {"dpo": "Erika Beispiel"}, {})
    snap = main.config_snapshot()
    assert snap["privacy"]["values"] == {"dpo": "Erika Beispiel"} and cluster.fingerprint(snap) != cluster.fingerprint(before)
    main.DB.set_internal(privacy.KEY, None)
    main.mirror(before)                                                       # an older partner says nothing about it
    assert privacy.load(main.DB)["updated"] == 0
    main.mirror(snap)
    assert main.config_snapshot()["privacy"] == snap["privacy"]
    # never in the file for a new server
    assert "Erika" not in main.config_file_text(snap)


def test_no_page_log():
    """CUPS would write user, computer and document name of every job to the container log."""
    from pathlib import Path
    conf = (Path(__file__).parent.parent / "docker" / "cupsd.conf.in").read_text(encoding="utf-8")
    assert re.search(r"^PageLogFormat$", conf, re.M)
