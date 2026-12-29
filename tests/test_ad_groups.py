"""AD groups per printer: checked names, storage, backup."""

from __future__ import annotations

import sqlite3

import pytest

from app import macscript, winscript
from app.db import Database
from app.i18n import AppError


def _main():
    from app import main
    return main


@pytest.mark.parametrize("bad", ["FIRMA\\GG", "a/b", 'x"y', "[g]", "a:b", "a;b", "a|b", "a=b", "a,b", "a+b",
                                 "a*b", "a?b", "<g>", "a@b", "tab\tname", "...", "x" * 121])
def test_invalid_group_names_are_refused(bad):
    with pytest.raises(AppError) as e:
        _main().clean_groups([bad])
    assert e.value.key in ("group_invalid",)


def test_group_names_are_trimmed_and_kept_once():
    assert _main().clean_groups([" GG-Labor ", "", "gg-labor", "Drucker 2. OG", "Ärzte"]) == \
        ["GG-Labor", "Drucker 2. OG", "Ärzte"]
    with pytest.raises(AppError) as e:
        _main().clean_groups([f"g{i}" for i in range(21)])
    assert e.value.key == "group_too_many"


def test_stored_groups_from_backup_skip_bad_names():
    assert _main()._stored_groups(["ok", "bad\\x", 5, "OK"]) == ["ok"]
    assert _main()._stored_groups("not a list") == []


def test_database_of_an_older_version_gets_the_column(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE queues (name TEXT PRIMARY KEY, driver TEXT NOT NULL, created INTEGER NOT NULL)")
    con.execute("INSERT INTO queues(name, driver, created) VALUES('alt', 'raw', 1)")
    con.commit()
    con.close()
    db = Database(str(path))
    assert db.queue_groups("alt") == []
    db.set_queue_groups("alt", ["GG-A"])
    db.set_queue_meta("alt", "everywhere", 2)            # other data keeps the groups
    db.rename_queue("alt", "neu")
    assert db.queue_groups("neu") == ["GG-A"] and db.queue_meta("neu")["driver"] == "everywhere"
    db.delete_queue("neu")
    assert db.queue_groups("neu") == []
    db.set_queue_groups("frisch", ["GG-B"])               # a queue without a row yet
    assert db.queue_groups("frisch") == ["GG-B"]


def test_scripts_without_groups_stay_as_before():
    """Existing deployments: no printer with groups → no AD lookup, nothing else changes."""
    w = winscript.machine_script("T", "192.0.2.5", [{"name": "A", "url": "u"}], False)
    assert "$UsesGroups = $false" in w and "Groups = @() }" in w
    m = macscript.script("T", "192.0.2.5", [{"queue": "a", "display": "A", "url": "u"}], False)
    assert "USES_GROUPS=0" in m and "printer 'SpoolCenter-a' 'u' '1' 'A' '' ''" in m


def test_group_names_are_quoted_safely_in_both_scripts():
    evil = "x'; Remove-Item C:\\ #"   # would be refused by clean_groups; the scripts quote it anyway
    w = winscript.machine_script("T", "192.0.2.5", [{"name": "A", "url": "u", "groups": [evil, "Ä"]}], False)
    assert "Groups = @('x''; Remove-Item C:\\ #', ('' + [char]0x00C4)) }" in w
    m = macscript.script("T", "192.0.2.5", [{"queue": "a", "display": "A", "url": "u", "groups": ["$(id)", "b"]}], False)
    assert "'$(id)|b'" in m


def test_windows_script_stays_in_the_constrained_language_and_avoids_flagged_words():
    """No .NET types outside the Constrained Language Mode list, no COM, nothing PowerShell rates as
    suspicious in its log (event 4104)."""
    text = winscript.machine_script("T", "192.0.2.5", [{"name": "A", "url": "u", "groups": ["GG"]}], True, "de", True)
    for word in ("[System.", "New-Object", "ComObject", "Add-Type", "Bypass", "Properties", "GetMethod",
                 "InvokeMember", "Reflection", "FromBase64String", "IntPtr", "Marshal"):
        assert word.lower() not in text.lower(), word   # Windows ignores case, also in comments
