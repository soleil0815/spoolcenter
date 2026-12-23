"""What a queue reports: CUPS keeps the printer's condition of the last job, the printer itself knows the present one."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.cups import CupsError
from app.device import current_reasons
from app.i18n import AppError

ASKED = {"reachable": True, "state": "idle", "reasons": []}


def queue(*reasons, state="idle", queued=0):
    return {"reasons": list(reasons), "state": state, "queued": queued}


def test_toner_changed_while_idle():
    old = queue("toner-empty-warning", "media-jam-error", "offline-report", "cups-insecure-filter-warning", "paused")
    assert current_reasons(old, ASKED) == ["cups-insecure-filter-warning", "paused"]


@pytest.mark.parametrize("dev", [
    None,                                                          # not asked yet
    {"reachable": False, "state": "unknown", "reasons": []},       # does not answer
    {"reachable": True, "state": "unknown", "reasons": []}])       # port 9100: only "is there"
def test_without_an_answer_the_last_job_counts(dev):
    assert current_reasons(queue("toner-empty-warning"), dev) == ["toner-empty-warning"]


def test_while_printing_cups_knows_first():
    assert current_reasons(queue("media-jam-error", state="processing"), ASKED) == ["media-jam-error"]
    assert current_reasons(queue("media-empty-error", queued=1), ASKED) == ["media-empty-error"]


def test_read_again_failed_says_that_nothing_changed(monkeypatch):
    from app import main
    asked = []

    def change(*_a):
        raise CupsError("ppd_failed")
    monkeypatch.setattr(main, "_find", lambda name: {"name": name, "device_uri": "ipp://192.0.2.20/ipp/print"})
    monkeypatch.setattr(main, "DB", SimpleNamespace(queue_meta=lambda n: {"driver": "everywhere"}))   # nothing is stored
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(change_driver=change))
    monkeypatch.setattr(main, "_safe_options", lambda name: {})
    monkeypatch.setattr(main, "config_changed", lambda: None)
    monkeypatch.setattr(main, "refresh_markers", asked.append)
    with pytest.raises(AppError) as e:
        main.reread_printer("q", SimpleNamespace(username="admin"))
    assert e.value.key == "reread_failed" and "wie bisher" in e.value.text("de")
    for _ in range(50):
        if asked:
            break
        __import__("time").sleep(0.02)
    assert asked == [["q"]]                                        # supply levels are fetched all the same
