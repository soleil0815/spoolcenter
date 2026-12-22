"""The printer model taken from the name of a model driver (real names from "lpinfo -m")."""

from __future__ import annotations

import pytest

from app.main import model_from_driver


@pytest.mark.parametrize("driver, model", [
    ("HP LaserJet 1320 Series, hpcups 3.22.10", "HP LaserJet 1320 Series"),
    ("HP LaserJet 1320 Series pcl3, hpcups 3.22.10", "HP LaserJet 1320 Series pcl3"),
    ("Brother HL-2030 Foomatic/hl1250 (recommended)", "Brother HL-2030"),
    ("Epson Stylus Photo R300 - CUPS+Gutenprint v5.3.4", "Epson Stylus Photo R300"),
    ("Lexmark  MB2236adw", "Lexmark MB2236adw"),
    ("", ""),
])
def test_model_from_driver(driver, model):
    assert model_from_driver(driver) == model


def test_news_in_both_languages_and_only_new_ones():
    from app import news
    for e in news.NEWS:
        assert len(e["items"]["en"]) == len(e["items"]["de"]) > 0 and len(e["todo"]["en"]) == len(e["todo"]["de"])
    assert news.view(None, "de")["unseen"] == len(news.NEWS) and news.view(news.latest(), "en")["unseen"] == 0
    assert news.view("0.9", "en")["unseen"] == len(news.NEWS)


def test_encrypted_by_default_only_for_new_installations(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app import main
    from app.auth import Auth
    from app.db import Database
    own = SimpleNamespace(own=False)
    monkeypatch.setattr(main.tls, "CERTS", own)
    for fresh in (True, False):
        db = Database(str(tmp_path / f"{fresh}.db"))
        if not fresh:
            db.set_queue_meta("buero", "everywhere", 1)
        monkeypatch.setattr(main, "DB", db)
        monkeypatch.setattr(main, "AUTH", Auth(db, main.CFG))
        main.first_start_defaults()
        own.own = False
        assert main.encrypted_only() is False          # Windows could not print with the self-signed certificate
        own.own = True
        assert main.encrypted_only() is fresh
        db.set_setting("encrypted_only", not fresh)    # a decision wins, also over a restart
        main.first_start_defaults()
        assert main.encrypted_only() is not fresh
