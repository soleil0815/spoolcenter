"""Owner's decision 2026-12-10: a HIGH/CRITICAL vulnerability with a fix in the published image starts the security
update right away (not on the next patch day). The daily scan only reads; a small job starts the update."""

import json
import os
import shutil
import subprocess
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, ".github", "scripts", "trivy-scan.sh")


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def _job(text, name):
    start = text.index(f"\n  {name}:\n")
    rest = text[start + 1:]
    nxt = [i for i in (rest.find("\n  # "), rest.find("\n  start-security-update:")) if i > 0]
    return rest[: min(nxt)] if nxt else rest


def test_scan_jobs_read_only_start_job_only_actions_write():
    wf = _read(".github/workflows/image-scan.yml")
    scan = _job(wf, "scan")
    start = wf[wf.index("\n  start-security-update:\n"):]
    assert "    permissions:\n      contents: read\n    steps:" in scan, "the scanner cannot start workflows"
    assert "FIXABLE_FILE: ${{ runner.temp }}/fixable-${{ matrix.arch }}.txt" in scan
    assert "name: fixable-${{ matrix.arch }}" in scan
    assert "if: always() && github.event_name == 'schedule' && github.ref == 'refs/heads/main'" in start
    assert "    permissions:\n      actions: write\n    steps:" in start
    assert "actions/workflows/security-update.yml/dispatches\" -f ref=main" in start
    assert 'grep -qx true "$RUNNER_TEMP"/fixable/fixable-*.txt' in start
    for word in ("checkout", "trivy", "docker"):
        assert word not in start.lower(), word


def _run(report, rc=0):
    if not shutil.which("jq"):
        pytest.skip("jq missing")
    with tempfile.TemporaryDirectory() as d:
        fake = os.path.join(d, "trivy")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\n"
                    'while [ $# -gt 0 ]; do [ "$1" = --output ] && out="$2"; shift; done\n'
                    f"cat > \"$out\" <<'JSON'\n{json.dumps(report)}\nJSON\nexit {rc}\n")
        os.chmod(fake, 0o755)
        flag = os.path.join(d, "fixable.txt")
        env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", FIXABLE_FILE=flag, GITHUB_STEP_SUMMARY=os.devnull)
        p = subprocess.run(["sh", SCRIPT, "image:test", "Trivy"], env=env, capture_output=True, text=True)
        with open(flag) as f:
            return p.returncode, f.read().strip()


VULN = {"Severity": "HIGH", "VulnerabilityID": "CVE-1", "PkgName": "libc6", "InstalledVersion": "1", "FixedVersion": "2"}


def test_fixable_vulnerability_marks_true():
    assert _run({"Results": [{"Target": "x", "Vulnerabilities": [VULN]}]}) == (1, "true")


def test_clean_image_marks_false():
    assert _run({"Results": [{"Target": "x"}]}) == (0, "false")


def test_secret_alone_is_not_fixable_by_an_update():
    code, flag = _run({"Results": [{"Target": "x", "Secrets": [{"Severity": "HIGH", "RuleID": "key"}]}]})
    assert (code, flag) == (1, "false")


def test_failed_scan_is_not_fixable():
    assert _run({}, rc=2) == (1, "false")
