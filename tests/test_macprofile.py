"""Configuration profile with AirPrint printers for Mac, iPhone and iPad."""

from __future__ import annotations

import plistlib
import uuid

from app import macprofile

PRINTERS = [{"queue": "DRUCKER-SR2", "name": "Drucker SR2"}, {"queue": "ci-hp", "name": "HP 1320"}]


def test_profile_lists_the_printers_as_airprint_entries():
    data = macprofile.build("Büro 2.OG", "192.0.2.10", 631, PRINTERS, tls=True, lang="de")
    assert data.startswith(b"<?xml") and b"<!DOCTYPE plist" in data
    prof = plistlib.loads(data)
    assert prof["PayloadType"] == "Configuration" and prof["PayloadVersion"] == 1
    assert prof["PayloadScope"] == "System" and prof["PayloadRemovalDisallowed"] is False
    assert prof["PayloadDisplayName"] == "Büro 2.OG (Spool Center)"
    assert prof["PayloadDescription"] == "Drucker von Spool Center auf 192.0.2.10: Drucker SR2, HP 1320"
    (payload,) = prof["PayloadContent"]
    assert payload["PayloadType"] == "com.apple.airprint" and payload["PayloadVersion"] == 1
    assert payload["AirPrint"] == [
        {"IPAddress": "192.0.2.10", "ResourcePath": "printers/DRUCKER-SR2", "Port": 631, "ForceTLS": True},
        {"IPAddress": "192.0.2.10", "ResourcePath": "printers/ci-hp", "Port": 631, "ForceTLS": True}]
    for p in (prof, payload):   # every payload needs these, UUIDs in upper case like Apple's tools
        assert p["PayloadIdentifier"].startswith("local.spoolcenter.192-0-2-10.buero-2-og")
        assert str(uuid.UUID(p["PayloadUUID"])).upper() == p["PayloadUUID"]
    assert payload["PayloadIdentifier"] == prof["PayloadIdentifier"] + ".airprint"
    assert payload["PayloadUUID"] != prof["PayloadUUID"]


def test_same_name_replaces_the_profile_other_names_add_one():
    a = plistlib.loads(macprofile.build("Lehre", "druck.firma.local", 631, PRINTERS[:1]))
    b = plistlib.loads(macprofile.build("Lehre", "druck.firma.local", 631, PRINTERS))
    c = plistlib.loads(macprofile.build("Verwaltung", "druck.firma.local", 631, PRINTERS))
    assert (a["PayloadIdentifier"], a["PayloadUUID"]) == (b["PayloadIdentifier"], b["PayloadUUID"])
    assert a["PayloadIdentifier"] != c["PayloadIdentifier"] and a["PayloadUUID"] != c["PayloadUUID"]
    assert a["PayloadIdentifier"] == "local.spoolcenter.druck-firma-local.lehre"


def test_without_tls_and_with_other_port_and_names():
    prof = plistlib.loads(macprofile.build("  ", "2001:db8::10", 8631, PRINTERS[:1], tls=False))
    (entry,) = prof["PayloadContent"][0]["AirPrint"]
    assert entry == {"IPAddress": "2001:db8::10", "ResourcePath": "printers/DRUCKER-SR2", "Port": 8631}
    assert prof["PayloadDisplayName"] == "Printers (Spool Center)"
    assert prof["PayloadIdentifier"] == "local.spoolcenter.2001-db8-10.printers"
    assert macprofile.filename("Büro 2.OG") == "spoolcenter-buero-2-og.mobileconfig"
    assert macprofile.filename("") == "spoolcenter-printers.mobileconfig"
    assert macprofile.filename("Café Straße") == "spoolcenter-cafe-strasse.mobileconfig"


def test_tls_is_off_unless_asked_for():
    from app import winscript
    (entry,) = plistlib.loads(macprofile.build("x", "192.0.2.10", 631, PRINTERS[:1]))["PayloadContent"][0]["AirPrint"]
    assert "ForceTLS" not in entry
    assert winscript.client_url("192.0.2.10", 631, "ci-hp") == "http://192.0.2.10:631/printers/ci-hp"
    assert winscript.client_url("192.0.2.10", 631, "ci-hp", tls=True) == "https://192.0.2.10:631/printers/ci-hp"
    assert winscript.client_url("2001:db8::10", 631, "ci-hp", True) == "https://[2001:db8::10]:631/printers/ci-hp"
