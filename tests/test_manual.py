"""The manual: the PDFs belong to the current text, the help page finds its chapters."""

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import build_manual  # noqa: E402

HELP = ROOT / "app" / "static" / "help"


def test_pdfs_were_built_from_the_current_manual():
    recorded = (HELP / "manual.sha256").read_text(encoding="utf-8")
    assert recorded == build_manual.digest_lines(), \
        "the manual or its pictures changed: run python3 scripts/build_manual.py and commit the PDFs"
    for lang in build_manual.LANGS.values():
        pdf = HELP / lang["file"]
        assert pdf.read_bytes()[:5] == b"%PDF-" and pdf.stat().st_size > 100_000


def test_every_picture_exists_and_none_is_unused():
    used = {p.relative_to(HELP).as_posix() for p in build_manual.sources() if p.suffix != ".md"}
    assert all((HELP / p).is_file() for p in used)
    shipped = {f"img/{f}" for f in os.listdir(HELP / "img")}
    assert shipped == used


def _slug(text: str) -> str:   # as in app/static/md.js
    s = re.sub(r"[*_`]", "", text.lower())
    return re.sub(r"^-|-$", "", re.sub(r"[^a-z0-9äöüß]+", "-", s))


def test_links_from_the_interface_reach_their_chapter():
    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    topics = re.findall(r'(de|en): "([a-z0-9äöüß-]+)"', app_js.split("const HELP_TOPICS", 1)[1].split("\n", 1)[0])
    assert topics
    for lang, anchor in topics:
        heads = re.findall(r"^#{2,3} (.+)$", (HELP / f"manual.{lang}.md").read_text(encoding="utf-8"), re.M)
        assert anchor in {_slug(h) for h in heads}, (lang, anchor)
    for lang, name in re.findall(r'(de|en): "(SpoolCenter-[A-Za-z]+\.pdf)"', app_js):
        assert (HELP / name).is_file() and build_manual.LANGS[lang]["file"] == name
