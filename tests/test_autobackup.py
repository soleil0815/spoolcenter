"""The configuration as a file, saving it by itself, and printers of which the file gives only the address."""

from __future__ import annotations

import json
import os
import tomllib
from types import SimpleNamespace

import pytest

from app import autobackup, configfile, device
from app.cups import Cups, CupsError, driver_for
from app.db import Database
from app.i18n import AppError

NASTY = 'Büro "1", \\OG\\ #x = [1] \x7f 🖨'
SNAPSHOT = {
    "format": "spoolcenter-backup", "version": 1, "created": "2026-12-22T20:00:00",
    "settings": {"public_host": "druck.firma.local", "hide_job_names": False, "encrypted_only": True, "auto_backup": True,
                 "group_ous": ["OU=Drucker,DC=firma,DC=local"]},
    "printers": [
        {"name": "buero", "display": "Büro (1. OG)", "location": 'Raum "1", \\OG\\ #x = [1] 🖨', "device_uri": "ipp://192.0.2.10:631/ipp/print",
         "driver": "everywhere", "ppd": "", "model": "Lexmark XC9235", "shared": True, "groups": ["GG-Büro"],
         "defaults": {"sides": "two-sided-long-edge", "print-color-mode": "monochrome"}, "enabled": True, "accepting": True},
        {"name": "hp", "display": "HP", "location": "", "device_uri": "socket://192.0.2.11:9100", "driver": "model",
         "ppd": "drv:///hpcups.drv/hp-laserjet_1320.ppd", "model": "", "shared": False, "groups": [], "defaults": {}},
        {"name": "sr2", "display": "SR2", "location": "", "device_uri": "ipp://192.0.2.12:631/ipp/print", "driver": "model",
         "ppd": "driverless:ipp://192.0.2.12:631/ipp/print", "model": "Lexmark MB2236adw", "shared": True, "groups": [],
         "defaults": {}},
        {"name": "alt", "display": "Alt", "location": "", "device_uri": "lpd://192.0.2.13/x", "driver": "unknown", "ppd": "",
         "model": "", "shared": True, "groups": [], "defaults": {}},
    ],
    "templates": [], "ad": {"hosts": ["dc1.firma.local"], "mode": "ldaps", "domain": "firma.local", "base_dn": "DC=firma,DC=local",
                            "verify": True, "admin_group": "", "bind_user": "svc", "rev": 3, "bind_password_set": True,
                            "ca_pem": "-----BEGIN CERTIFICATE-----"},
}
OIDC = {"issuer": "https://auth.firma.local", "client_id": "sc", "client_secret": "streng-geheim", "admin_group": "admins",
        "groups_claim": "groups", "username_claim": "", "scopes": "openid groups", "label": "Authelia", "ca_pem": ""}


def test_config_file_is_valid_and_complete(tmp_path):
    text = autobackup.config_file(SNAPSHOT, OIDC, [{"name": "havora", "scope": "admin"}], True)
    f = tmp_path / "spoolcenter.toml"
    f.write_text(text)
    r = configfile.resolve(str(f))
    assert r["errors"] == []
    c = r["config"]
    assert c["settings"] == SNAPSHOT["settings"] and c["exact"] is False
    first = c["printers"][0]
    assert first["location"] == SNAPSHOT["printers"][0]["location"] and first["groups"] == ["GG-Büro"]
    assert first["defaults"] == SNAPSHOT["printers"][0]["defaults"] and first["uri"].startswith("ipp://192.0.2.10")
    assert [p["name"] for p in c["printers"]] == ["buero", "hp", "sr2"] and c["printers"][1]["shared"] is False
    assert c["active_directory"]["hosts"] == ["dc1.firma.local"] and c["oidc"]["label"] == "Authelia"
    # secrets never, but a list of what has to be filled in
    assert "streng-geheim" not in text and "BEGIN CERTIFICATE" not in text
    head = text.split("version = 1")[0]
    for missing in ("[tls]", "service account", "client secret", "API tokens", 'printer "alt"'):
        assert missing in head
    assert "To fill in" not in autobackup.config_file({"settings": {}, "printers": []})


def test_every_text_survives_toml():
    assert tomllib.loads("x = " + autobackup._toml({"a b": [NASTY, "\n\t\x00"], "n": True, "e": {}}))["x"] == \
        {"a b": [NASTY, "\n\t\x00"], "n": True, "e": {}}


@pytest.fixture()
def saver(tmp_path):
    db = Database(str(tmp_path / "app" / "x.db"))
    state = {"n": 0, "snap": SNAPSHOT}

    def snapshot():
        state["n"] += 1
        return json.loads(json.dumps({**state["snap"], "created": f"time {state['n']}"}))
    m = SimpleNamespace(DB=db, AppError=AppError, config_snapshot=snapshot, config_file_text=autobackup.config_file)
    folder = tmp_path / "backup"
    folder.mkdir()
    return autobackup.Saver(m, str(folder)), folder, state


def test_saves_only_changes(saver, monkeypatch):
    s, folder, state = saver
    assert s.view() == {"enabled": False, "folder": str(folder), "saved": 0, "error": ""}
    monkeypatch.setattr(autobackup.time, "strftime", lambda f: "20261222-200000")
    assert s.save() and s.save()
    names = sorted(os.listdir(folder))
    assert names == ["spoolcenter-20261222-200000.json", "spoolcenter-20261222-200000.toml", "spoolcenter.json", "spoolcenter.toml"]
    assert json.loads((folder / "spoolcenter.json").read_text())["printers"][0]["name"] == "buero"
    assert (folder / "spoolcenter.json").stat().st_mode & 0o777 == 0o640 & ~os.umask(os.umask(0o22))
    monkeypatch.setattr(autobackup.time, "strftime", lambda f: "20261222-210000")
    assert s.save() and len(os.listdir(folder)) == 4                    # nothing changed (only the time in it)
    paused = json.loads(json.dumps(SNAPSHOT))
    paused["printers"][0]["enabled"] = False
    state["snap"] = paused
    assert s.save() and len(os.listdir(folder)) == 4                    # somebody paused a printer: no new version
    state["snap"] = {**SNAPSHOT, "settings": {"public_host": "neu.firma.local"}}
    assert s.save() and len(os.listdir(folder)) == 6
    (folder / "spoolcenter.toml").unlink()
    assert s.save() and (folder / "spoolcenter.toml").exists()          # somebody removed it


def test_keeps_the_last_versions_and_foreign_files(saver):
    s, folder, _ = saver
    for i in range(30):
        for kind in ("toml", "json"):
            (folder / f"spoolcenter-20250101-0000{i:02d}.{kind}").write_text("x")
    (folder / "spoolcenter-wichtig.toml").write_text("mine")
    assert s.save()
    left = os.listdir(folder)
    for kind in ("toml", "json"):
        dated = sorted(n for n in left if autobackup.DATED.fullmatch(n) and n.endswith(kind))
        assert len(dated) == autobackup.KEEP and dated[0] == f"spoolcenter-20250101-000011.{kind}"
    assert "spoolcenter-wichtig.toml" in left


def test_a_folder_that_cannot_be_written_is_reported_and_recovers(saver):
    s, folder, _ = saver
    folder.rmdir()
    assert s.save() is False and str(folder) in s.view()["error"] and s.view()["saved"] == 0
    folder.mkdir()
    assert s.save() is True and s.view()["error"] == "" and s.view()["saved"] > 0


DRIVERS = [("drv:///hpcups.drv/hp-laserjet_1320.ppd", "HP LaserJet 1320, hpcups 3.23.12"),
           ("drv:///hpcups.drv/hp-laserjet_1320n.ppd", "HP LaserJet 1320n, hpcups 3.23.12"),
           ("drv:///hpcups.drv/hp-laserjet_1320_series-pcl3.ppd", "HP LaserJet 1320 Series pcl3, hpcups 3.23.12"),
           ("drv:///hpcups.drv/hp-laserjet_p2055dn-pcl3.ppd", "HP LaserJet p2055dn pcl3, hpcups 3.23.12"),
           ("drv:///hpcups.drv/hp-laserjet_1018.ppd", "HP LaserJet 1018, hpcups 3.23.12, requires proprietary plugin"),
           ("drv:///sample.drv/laserjet.ppd", "HP LaserJet Series PCL 4/5"),
           ("driverless:ipp://x.local/ipp/print", "Lexmark MB2236adw, driverless, cups-filters 1.28.17")]


@pytest.mark.parametrize("model, ppd", [
    ("hp LaserJet 1320 series", "hp-laserjet_1320.ppd"), ("Hewlett-Packard HP LaserJet 1320n", "hp-laserjet_1320n.ppd"),
    ("HP LaserJet P2055dn", "hp-laserjet_p2055dn-pcl3.ppd"),
    ("HP LaserJet 1320tn", None), ("HP LaserJet 1018", None), ("HP LaserJet", None), ("HP", None), ("", None),
    ("Lexmark MB2236adw", None),
])
def test_driver_for_exactly_this_model(model, ppd):
    got = driver_for(DRIVERS, model)
    assert (got[0].rsplit("/", 1)[1] if got else None) == ppd


def test_description_from_the_printer_only_from_the_queues_own_address():
    c = Cups("/nowhere")
    c.drivers = lambda: []
    for name in ("driverless:ipp://192.0.2.5:631/ipp/print", "driverless:ipp://evil.example/x"):
        assert c._model_arg("model", name, "ipp://192.0.2.5:631/ipp/print") == "driverless:ipp://192.0.2.5:631/ipp/print"
    with pytest.raises(CupsError):
        c._model_arg("model", "driverless:ipp://192.0.2.5/x", "socket://192.0.2.5:9100")


# --- "address" in the configuration file -------------------------------------------------------

def test_address_or_uri(tmp_path):
    def errors(*lines):
        f = tmp_path / "x.toml"
        f.write_text("version = 1\n[[printers]]\nname = \"a\"\n" + "\n".join(lines) + "\n")
        return configfile.resolve(str(f))["errors"]
    assert errors('address = "192.0.2.1"') == errors('address = "drucker.firma.local:9101"', 'location = "EG"') == []
    assert "either" in errors()[0] and "either" in errors('address = "192.0.2.1"', 'uri = "ipp://192.0.2.1/"')[0]
    assert "automatically" in errors('address = "192.0.2.1"', 'driver = "raw"')[0]
    assert errors('address = "ipp://192.0.2.1/x"') and errors('address = "a b"') and errors('address = "h:99999"')


def make(info=None, error=None):
    asked = []

    def look_at(address):
        asked.append(address)
        if error:
            raise error
        return info
    m = SimpleNamespace(
        device=device, AppError=AppError, look_at=look_at, CUPS=SimpleNamespace(drivers=lambda: DRIVERS),
        driver_of=lambda cur, meta, installed: cur["drv"], _uri_parts=lambda u: ("ipp", *cur_host(u), "/ipp/print", False),
        suggested_driver=lambda i: ("everywhere", "", "") if i["driverless"] else None)
    return configfile.Applier(m, ""), asked


def cur_host(uri):
    host, port = uri.split("//")[1].split("/")[0].rsplit(":", 1)
    return host, int(port)


NEW = {"uri": "ipp://192.0.2.9:631/ipp/print", "model": "Kyocera", "location": "Flur", "driverless": True}
CUR = {"device_uri": "ipp://192.0.2.9:631/ipp/print", "location": "Keller", "drv": ("model", "x.ppd")}


def test_new_printer_is_asked():
    a, asked = make(NEW)
    p = a._found({"name": "a", "address": "192.0.2.9"}, None)
    assert (p["uri"], p["driver"], p["model"], p["location"]) == (NEW["uri"], "everywhere", "Kyocera", "Flur") and asked == ["192.0.2.9"]
    assert a._found({"name": "a", "address": "192.0.2.9", "location": "EG"}, None)["location"] == "EG"


def test_a_working_printer_stays_as_it_is():
    a, asked = make(error=AppError("probe_failed"))
    for address in ("192.0.2.9", "192.0.2.9:631"):
        p = a._found({"name": "a", "address": address}, CUR)
        assert (p["uri"], p["driver"], p["ppd"], p["location"]) == (CUR["device_uri"], "model", "x.ppd", "Keller") and "model" not in p
    assert not asked
    for address, cur in (("192.0.2.8", CUR), ("192.0.2.9:9100", CUR), ("192.0.2.9", {**CUR, "drv": ("", "")})):
        with pytest.raises(AppError):
            a._found({"name": "a", "address": address}, cur)
    assert len(asked) == 3


@pytest.mark.parametrize("model, key", [("HP LaserJet 1018", "file_no_driver"), ("", "file_no_model")])
def test_no_guessing(model, key):
    a, _ = make({**NEW, "driverless": False, "model": model})
    with pytest.raises(AppError) as err:
        a._found({"name": "a", "address": "192.0.2.9"}, None)
    assert err.value.key == key and (model or "192.0.2.9") in err.value.text("en")
