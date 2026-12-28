"""main only takes pull requests (rule set on GitHub): no workflow may push to it. Releases failed because of
that on 2026-12-28; the security update of the next patch day would have failed, too."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_no_workflow_pushes_to_main():
    for f in [*(ROOT / ".github").rglob("*.yml"), *(ROOT / ".github").rglob("*.sh")]:
        for line in re.findall(r"git push.*", f.read_text(encoding="utf-8")):
            assert "main" not in line and "refs/tags/" in line, (f.name, line)


def _changelog(tmp_path, *args):
    return subprocess.run(["sh", str(ROOT / ".github/scripts/changelog.sh"), *args], cwd=tmp_path, capture_output=True, text=True)


def test_changelog_section_of_a_version(tmp_path):
    log = tmp_path / "CHANGELOG.md"
    log.write_text("# Changelog\n\n## Unreleased\n\n- New.\n- Two.\n\n## 1.2.0 – 2026-01-01\n\n- Old.\n", encoding="utf-8")
    assert _changelog(tmp_path, "notes", "1.2.1").returncode == 1            # not written yet: no release
    assert _changelog(tmp_path, "release", "1.2.1", "2026-02-01").returncode == 0
    assert _changelog(tmp_path, "notes", "1.2.1").stdout == "- New.\n- Two.\n"
    assert _changelog(tmp_path, "notes", "1.2.0").stdout == "- Old.\n"
    assert _changelog(tmp_path, "release", "1.2.2", "2026-02-02").returncode == 1   # nothing to release
