"""Mac deployment script: generated text, and its behaviour against stand-ins for the macOS commands."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from app import macscript

STUBS = {
    # printers on the "Mac" are files in $FAKE/printers; every lpadmin call is written to $FAKE/calls
    "lpstat": '[ "$1" = -p ] && [ -f "$FAKE/printers/$2" ]\n',
    "lpadmin": """printf '%s\\n' "$*" >> "$FAKE/calls"
[ -f "$FAKE/fail" ] && { echo "lpadmin: Unable to connect" >&2; exit 1; }
case "$1" in
  -p) printf '%s\\n' "$*" > "$FAKE/printers/$2" ;;
  -x) rm -f "$FAKE/printers/$2" ;;
  -d) printf '%s\\n' "$2" > "$FAKE/default" ;;
esac
""",
    "cupsenable": "exit 0\n",
    "cupsaccept": "exit 0\n",
    # preferences are files: $FAKE/prefs/all for the Mac, $FAKE/prefs/<user> for one user
    "defaults": """case "$2" in /Library/*) f="$FAKE/prefs/all" ;; *) f="$FAKE/prefs/${AS_USER:-root}" ;; esac
[ "$3" = UseLastPrinter ] || exit 9
case "$1" in
  read) cat "$f" 2>/dev/null ;;
  write) [ -f "$FAKE/locked" ] && { echo "Could not write" >&2; exit 1; }
         [ "$4 $5" = "-bool false" ] && echo 0 > "$f" ;;
esac
""",
    "sudo": '[ "$1 $2 $3" = "-n -H -u" ] || exit 9\nAS_USER=$4; export AS_USER; shift 4; exec "$@"\n',
    "stat": '[ "$1 $2" = "-f %Su" ] && basename "$3"\n',
    "id": 'echo "${FAKE_UID:-0}"\n',
}

P1 = {"queue": "DRUCKER-SR2", "display": "Drucker SR2", "location": "Raum 2",
      "url": "ipp://192.0.2.10:631/printers/DRUCKER-SR2", "generation": 1}
P2 = {"queue": "ci-hp", "display": "HP 'alt' $HOME", "location": "",
      "url": "ipp://192.0.2.10:631/printers/ci-hp", "generation": 1}


@pytest.fixture()
def mac(tmp_path):
    bin_dir, fake = tmp_path / "bin", tmp_path / "fake"
    bin_dir.mkdir()
    (fake / "printers").mkdir(parents=True)
    (fake / "prefs").mkdir()
    for name, body in STUBS.items():
        (bin_dir / name).write_text("#!/bin/sh\n" + body)
        (bin_dir / name).chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "FAKE": str(fake), "SPOOLCENTER_STATE": str(tmp_path / "state"),
           "SPOOLCENTER_LOGDIR": str(tmp_path / "logs"),
           "SPOOLCENTER_USERS": str(tmp_path / "users"), "LANG": "C"}

    def run(text: str, **extra: str) -> subprocess.CompletedProcess:
        path = tmp_path / "deploy.sh"
        path.write_text(text)
        return subprocess.run(["sh", str(path)], env={**env, **extra}, capture_output=True, text=True, timeout=30)

    def calls() -> list[str]:
        f = fake / "calls"
        out = f.read_text().splitlines() if f.exists() else []
        f.unlink(missing_ok=True)
        return out
    return run, calls, fake, tmp_path


def test_script_is_valid_posix_sh():
    text = macscript.script("Büro \"2\"", "192.0.2.10", [P1, P2], True, "ci-hp", "de")
    assert text.startswith("#!/bin/sh\n")
    assert subprocess.run(["sh", "-n"], input=text, text=True).returncode == 0
    if shutil.which("shellcheck"):
        r = subprocess.run(["shellcheck", "-s", "sh", "-"], input=text, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout
    assert "Spool Center – Druckerverteilung (Mac): Büro 2" in text      # the title cannot break the comment
    assert "verteilung.log" in text and "-m everywhere" in text


def test_sets_up_keeps_renews_and_readds(mac):
    run, calls, fake, tmp = mac
    first = run(macscript.script("Lehre", "192.0.2.10", [P1, P2], False, "", "de"))
    assert first.returncode == 0, first.stderr
    assert "NEU: Drucker SR2 -> ipp://192.0.2.10:631/printers/DRUCKER-SR2" in first.stdout
    made = calls()
    assert made[0] == ("-p SpoolCenter-DRUCKER-SR2 -E -v ipp://192.0.2.10:631/printers/DRUCKER-SR2 -m everywhere "
                       "-D Drucker SR2 -L Raum 2 -o printer-is-shared=false")
    assert "-D HP 'alt' $HOME -L " in made[1]                                  # passed literally, not expanded
    assert (tmp / "state" / "printers" / "SpoolCenter-ci-hp").read_text() == \
        "192.0.2.10 ipp://192.0.2.10:631/printers/ci-hp 1\n"
    assert "Fertig, Fehler: 0" in (tmp / "logs" / "verteilung.log").read_text()

    again = run(macscript.script("Lehre", "192.0.2.10", [P1, P2], False, "", "de"))
    assert again.returncode == 0 and calls() == [] and again.stdout.count("ist schon eingerichtet") == 2

    reread = run(macscript.script("Lehre", "192.0.2.10", [{**P1, "generation": 2}, P2], False, "", "de"))
    assert "ERNEUERN: Drucker SR2" in reread.stdout
    assert [c.split()[0] for c in calls()] == ["-x", "-p"]

    (fake / "printers" / "SpoolCenter-ci-hp").unlink()                          # someone deleted it
    back = run(macscript.script("Lehre", "192.0.2.10", [{**P1, "generation": 2}, P2], False, "", "de"))
    assert "FEHLT: HP 'alt' $HOME wurde entfernt" in back.stdout and calls()[0].startswith("-p SpoolCenter-ci-hp")


def test_removes_only_its_own_unlisted_printers_and_sets_the_default(mac):
    run, calls, fake, tmp = mac
    assert run(macscript.script("A", "192.0.2.10", [P1, P2], False, "", "en")).returncode == 0
    other = {**P1, "queue": "OTHER", "url": "ipp://192.0.2.99:631/printers/OTHER"}
    assert run(macscript.script("B", "192.0.2.99", [other], False, "", "en")).returncode == 0
    (fake / "printers" / "Foreign").write_text("x")                              # not set up by Spool Center
    calls()
    res = run(macscript.script("A", "192.0.2.10", [P1], True, "DRUCKER-SR2", "en"))
    assert res.returncode == 0, res.stdout
    assert "REMOVED: SpoolCenter-ci-hp" in res.stdout and "Default printer: SpoolCenter-DRUCKER-SR2" in res.stdout
    assert calls() == ["-x SpoolCenter-ci-hp", "-d SpoolCenter-DRUCKER-SR2"]
    assert sorted(os.listdir(fake / "printers")) == ["Foreign", "SpoolCenter-DRUCKER-SR2", "SpoolCenter-OTHER"]
    assert (fake / "default").read_text() == "SpoolCenter-DRUCKER-SR2\n"


def test_default_printer_switches_last_printer_used_off_once_per_user(mac):
    run, calls, fake, tmp = mac
    for user in ("anna", "ben ny", "cara"):
        (tmp / "users" / user / "Library" / "Preferences").mkdir(parents=True)
    (tmp / "users" / "Shared").mkdir()
    prefs = fake / "prefs"
    (prefs / "anna").write_text("1\n")
    (prefs / "ben ny").write_text("1\n")                                         # cara has no own value

    def state() -> dict[str, str]:
        return {f.name: f.read_text().strip() for f in prefs.iterdir()}
    none = run(macscript.script("A", "192.0.2.10", [P1], False, "", "de"))
    assert none.returncode == 0 and state() == {"anna": "1", "ben ny": "1"}      # no default: nothing touched
    first = run(macscript.script("A", "192.0.2.10", [P1, P2], False, "ci-hp", "de"))
    assert first.returncode == 0 and first.stderr == ""
    assert state() == {"all": "0", "anna": "0", "ben ny": "0"}
    assert '"Zuletzt verwendeter Drucker" ausgeschaltet für alle Benutzer' in first.stdout
    assert "ausgeschaltet für ben ny" in first.stdout and "für cara" not in first.stdout

    (prefs / "anna").write_text("1\n")                                           # her own choice afterwards stays
    (prefs / "cara").write_text("1\n")
    again = run(macscript.script("A", "192.0.2.10", [P1, P2], False, "ci-hp", "de"))
    assert "Zuletzt verwendeter" not in again.stdout and state()["anna"] == state()["cara"] == "1"
    run(macscript.script("A", "192.0.2.10", [P1, P2], False, "DRUCKER-SR2", "de"))  # another default printer
    assert state()["anna"] == state()["cara"] == "0"


def test_last_printer_used_that_cannot_be_changed_is_a_note_and_tried_again(mac):
    run, calls, fake, tmp = mac
    (tmp / "users" / "anna" / "Library" / "Preferences").mkdir(parents=True)
    (fake / "prefs" / "anna").write_text("1\n")
    (fake / "locked").write_text("")
    text = macscript.script("A", "192.0.2.10", [P1], False, "DRUCKER-SR2", "en")
    res = run(text)
    assert res.returncode == 0 and 'NOTE: could not switch off "Last Printer Used" (anna): Could not write' in res.stdout
    (fake / "locked").unlink()
    assert 'Setting "Last Printer Used" switched off for anna' in run(text).stdout


def test_foreign_printer_with_the_same_name_is_left_alone(mac):
    run, calls, fake, tmp = mac
    (fake / "printers" / "SpoolCenter-ci-hp").write_text("set up by hand")
    res = run(macscript.script("A", "192.0.2.10", [P2], True, "", "en"))
    assert "SKIPPED: HP 'alt' $HOME" in res.stdout and calls() == []
    assert (fake / "printers" / "SpoolCenter-ci-hp").read_text() == "set up by hand"


def test_errors_are_reported_and_root_is_required(mac):
    run, calls, fake, tmp = mac
    (fake / "fail").write_text("")
    res = run(macscript.script("A", "192.0.2.10", [P1], False, "", "en"))
    assert res.returncode == 1 and "ERROR: Drucker SR2: lpadmin: Unable to connect" in res.stdout
    assert not (tmp / "state" / "printers" / "SpoolCenter-DRUCKER-SR2").exists()   # tried again next time
    res = run(macscript.script("A", "192.0.2.10", [P1], False, "", "de"), FAKE_UID="501")
    assert res.returncode == 1 and "sudo sh" in res.stderr


def test_names_and_addresses():
    assert macscript.mac_name("ci-hp") == "SpoolCenter-ci-hp"
    assert macscript.mac_name("a b/c").startswith("SpoolCenter-a_b_c-")   # changed name: plus a checksum
    assert macscript.client_url("192.0.2.10", 631, "q") == "ipp://192.0.2.10:631/printers/q"
    assert macscript.client_url("2001:db8::1", 631, "q", tls=True) == "ipps://[2001:db8::1]:631/printers/q"
    assert macscript.sh_quote("it's") == "'it'\\''s'"
    assert Path(macscript.__file__).read_text(encoding="utf-8").count("lpadmin -p") == 1


# --- AD groups --------------------------------------------------------------------------------------
# A bound Mac: dsconfigad names the computer account ($FAKE/bound); dscl answers from $FAKE/ad/<record>
# (raw "dscl -read" output of memberOf) and $FAKE/dnmap (distinguished name TAB group name);
# $FAKE/offline: no domain controller.
AD_STUBS = {
    "dsconfigad": """[ -f "$FAKE/bound" ] || exit 0
printf '%s\\n' "Active Directory Forest          = firma.local" \\
    "Active Directory Domain          = firma.local" "Computer Account                 = $(cat "$FAKE/bound")"
""",
    "dscl": """node=$1; shift
case "$1" in
  -list) echo FIRMA; exit 0 ;;
esac
[ -f "$FAKE/offline" ] && { echo "Data source ($node) is not valid." >&2; exit 1; }
case "$node" in "/Active Directory/FIRMA/All Domains") ;; *) exit 1 ;; esac
case "$1" in
  -read)
    f="$FAKE/ad/$(printf '%s' "$2" | tr '/' '_')"
    if [ "$3" = RecordName ]; then
        [ "$2" = "/Computers/$(cat "$FAKE/bound")" ] && { echo "RecordName: $(cat "$FAKE/bound")"; exit 0; }
        exit 1
    fi
    [ -f "$f" ] && { cat "$f"; exit 0; }
    echo "No such key: $3" >&2; exit 1 ;;
  -search)
    awk -F '\\t' -v dn="$4" '$1 == dn { printf "%s\\t\\tdsAttrTypeNative:distinguishedName = (\\n    \\"%s\\"\\n)\\n", $2, $1 }' "$FAKE/dnmap" ;;
esac
""",
}

LAB = dict(P1, queue="labor", display="Labor", groups=["gg-labor"])            # any case
ALL = dict(P1, queue="alle", display="Alle")
NESTED = dict(P1, queue="nested", display="Nested", groups=["Alle Drucker"])   # only via a nested group
BOSS = dict(P1, queue="chef", display="Chef", groups=["GG-Chef"])


def _bind(fake, computer_groups: str) -> None:
    for name, body in AD_STUBS.items():
        path = fake.parent / "bin" / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)
    (fake / "bound").write_text("mac01$\n")
    ad = fake / "ad"
    ad.mkdir(exist_ok=True)
    (ad / "_Computers_mac01$").write_text(computer_groups)
    # the group's CN differs from its name; one nested group has a space and points back (a loop)
    (ad / "_Groups_GG-Labor").write_text("dsAttrTypeNative:memberOf:\n CN=Alle Drucker,OU=Gruppen,DC=firma,DC=local\n")
    (ad / "_Groups_Alle Drucker").write_text("dsAttrTypeNative:memberOf: CN=GG-Drucker-Labor,OU=Gruppen,DC=firma,DC=local\n")
    (fake / "dnmap").write_text("CN=GG-Drucker-Labor,OU=Gruppen,DC=firma,DC=local\tGG-Labor\n")


IN_LAB = "dsAttrTypeNative:memberOf: CN=GG-Drucker-Labor,OU=Gruppen,DC=firma,DC=local CN=X,OU=Gruppen,DC=firma,DC=local\n"
IN_BOSS = "dsAttrTypeNative:memberOf: CN=GG-Chef,OU=Gruppen,DC=firma,DC=local\n"


def _set_up(fake) -> list[str]:
    return sorted(p.name for p in (fake / "printers").iterdir())


def test_not_bound_gets_only_printers_for_all_unless_chosen(mac):
    run, calls, fake, tmp = mac
    r = run(macscript.script("T", "192.0.2.10", [LAB, ALL, BOSS], False, "", "de"))
    assert r.returncode == 0, r.stderr
    assert _set_up(fake) == ["SpoolCenter-alle"], r.stdout
    assert "Nicht an Active Directory gebunden: nur Drucker ohne AD-Gruppen gelten" in r.stdout
    r = run(macscript.script("T", "192.0.2.10", [LAB, ALL, BOSS], False, "", "de", outside_all=True))
    assert _set_up(fake) == ["SpoolCenter-alle", "SpoolCenter-chef", "SpoolCenter-labor"], r.stdout
    assert "alle Drucker dieses Skripts gelten" in r.stdout
    r = run(macscript.script("T", "192.0.2.10", [LAB, ALL, BOSS], False, "", "de"))   # switched back: removed again
    assert _set_up(fake) == ["SpoolCenter-alle"], r.stdout


def test_groups_with_nesting_decide_and_a_new_group_moves_the_printers(mac):
    run, calls, fake, tmp = mac
    _bind(fake, IN_LAB)
    text = macscript.script("T", "192.0.2.10", [LAB, ALL, NESTED, BOSS], False, "", "en")
    r = run(text)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _set_up(fake) == ["SpoolCenter-alle", "SpoolCenter-labor", "SpoolCenter-nested"], r.stdout
    assert "AD groups of this computer: 3 (from the domain controller)" in r.stdout   # GG-Labor, X, Alle Drucker
    assert "NOT ASSIGNED: Chef (AD groups: GG-Chef)" in r.stdout
    assert (tmp / "state" / "computer-groups").read_text().splitlines()[0] == "|GG-Labor|X|Alle Drucker|"
    (fake / "printers" / "foreign").write_text("set up by hand\n")
    (fake / "ad" / "_Computers_mac01$").write_text(IN_BOSS)
    calls()
    r = run(text)
    assert _set_up(fake) == ["SpoolCenter-alle", "SpoolCenter-chef", "foreign"], r.stdout
    assert "REMOVED: Labor - this computer is in none of its AD groups" in r.stdout
    assert not (tmp / "state" / "printers" / "SpoolCenter-labor").exists()


def test_offline_uses_known_groups_and_removes_nothing(mac):
    run, calls, fake, tmp = mac
    _bind(fake, IN_LAB)
    text = macscript.script("T", "192.0.2.10", [LAB, ALL, BOSS], True, "", "en")
    run(text)
    (tmp / "state" / "computer-groups").write_text("|GG-Chef|\n2026-12-01 08:00\n")   # changed meanwhile
    (fake / "offline").write_text("")
    r = run(text)
    assert r.returncode == 0, r.stdout
    assert _set_up(fake) == ["SpoolCenter-alle", "SpoolCenter-chef", "SpoolCenter-labor"], r.stdout
    assert "using the AD groups known since 2026-12-01 08:00 (1)" in r.stdout
    assert not [c for c in calls() if c.startswith("-x")]


def test_offline_without_known_groups_only_printers_for_all(mac):
    run, calls, fake, tmp = mac
    _bind(fake, IN_LAB)
    (fake / "offline").write_text("")
    r = run(macscript.script("T", "192.0.2.10", [LAB, ALL], False, "", "en"))
    assert _set_up(fake) == ["SpoolCenter-alle"], r.stdout
    assert "no AD groups known yet" in r.stdout and not (tmp / "state" / "computer-groups").exists()


def test_check_needs_no_root_and_changes_nothing(mac):
    run, calls, fake, tmp = mac
    _bind(fake, IN_LAB)
    r = run(macscript.script("T", "192.0.2.10", [LAB, ALL, BOSS], True, "alle", "de") + "", FAKE_UID="501")
    assert r.returncode == 1 and "sudo" in r.stderr          # without --check root is still needed
    path = tmp / "deploy.sh"
    r = subprocess.run(["sh", str(path), "--check"], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{tmp / 'bin'}:/usr/bin:/bin", "FAKE": str(fake), "FAKE_UID": "501",
                            "SPOOLCENTER_STATE": str(tmp / "state"), "SPOOLCENTER_LOGDIR": str(tmp / "logs"), "LANG": "C"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "NUR PRÜFEN" in r.stdout and "  GG-Labor" in r.stdout and "  Alle Drucker" in r.stdout
    assert "WÜRDE EINGERICHTET: Labor" in r.stdout and "NICHT ZUGEWIESEN: Chef (AD-Gruppen: GG-Chef)" in r.stdout
    assert calls() == [] and not (tmp / "state").exists() and not (tmp / "logs").exists()


def test_script_with_groups_is_valid_posix_sh():
    text = macscript.script("T", "192.0.2.10", [LAB, ALL, NESTED], True, "alle", "de")
    assert "printer 'SpoolCenter-nested'" in text and "'Alle Drucker'" in text
    assert subprocess.run(["sh", "-n"], input=text, text=True).returncode == 0
    if shutil.which("shellcheck"):
        r = subprocess.run(["shellcheck", "-s", "sh", "-"], input=text, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout
