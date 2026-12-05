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
    for name, body in STUBS.items():
        (bin_dir / name).write_text("#!/bin/sh\n" + body)
        (bin_dir / name).chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "FAKE": str(fake), "SPOOLCENTER_STATE": str(tmp_path / "state"),
           "SPOOLCENTER_LOGDIR": str(tmp_path / "logs"), "LANG": "C"}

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
