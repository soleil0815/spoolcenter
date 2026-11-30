"""Builds the PDF manuals from app/static/help/manual.<lang>.md – the same text as the help page.

    python3 scripts/build_manual.py [--chrome /usr/bin/google-chrome]

Needs Playwright with Chromium. Renders the Markdown with app/static/md.js (the renderer of the help
page) and writes app/static/help/SpoolCenter-Handbuch.pdf and SpoolCenter-Manual.pdf. They are
shipped in the image; the help page links them.

app/static/help/manual.sha256 records what the PDFs were built from; a test fails when the manual
or its pictures change without the PDFs being built again. So: run this after every change to the
manual.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import re
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"
HELP = STATIC / "help"
FONTS = STATIC / "fonts"

LANGS = {
    "de": {"file": "SpoolCenter-Handbuch.pdf", "title": "Handbuch", "sub": "Druckserver mit Weboberfläche",
           "contents": "Inhalt"},
    "en": {"file": "SpoolCenter-Manual.pdf", "title": "Manual", "sub": "Print server with a web interface",
           "contents": "Contents"},
}


def sources() -> list[Path]:
    """The manuals and every picture they show."""
    files = [HELP / f"manual.{lang}.md" for lang in LANGS]
    pics: set[str] = set()
    for f in files:
        pics |= set(re.findall(r"\]\((img/[\w.-]+)\)", f.read_text(encoding="utf-8")))
    return files + [HELP / p for p in sorted(pics)]


def digest_lines() -> str:
    return "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(HELP).as_posix()}\n"
                   for p in sources())


CSS = """
@font-face { font-family: Plex; src: url("FONTS/ibm-plex-sans-latin-400-normal.woff2"); font-weight: 400; }
@font-face { font-family: Plex; src: url("FONTS/ibm-plex-sans-latin-500-normal.woff2"); font-weight: 500; }
@font-face { font-family: Plex; src: url("FONTS/ibm-plex-sans-latin-600-normal.woff2"); font-weight: 600 700; }
@font-face { font-family: PlexMono; src: url("FONTS/ibm-plex-mono-latin-400-normal.woff2"); }
@page { size: A4; margin: 18mm 17mm 20mm; }
* { box-sizing: border-box; }
body { font-family: Plex, "Segoe UI", Helvetica, Arial, sans-serif; color: #14273d; font-size: 10.5pt;
       line-height: 1.55; margin: 0; }
.cover { height: 250mm; display: flex; flex-direction: column; justify-content: center; page-break-after: always; }
.cover svg { width: 40mm; height: 40mm; }
.cover h1 { font-size: 34pt; margin: 10mm 0 2mm; letter-spacing: -0.5pt; font-weight: 600; }
.cover .sub { font-size: 15pt; color: #4a5768; margin: 0; }
.cover .bar { display: flex; gap: 2mm; margin-top: 8mm; }
.cover .bar i { width: 14mm; height: 2.2mm; border-radius: 1mm; display: block; }
.cover .meta { margin-top: 16mm; color: #6b7684; font-size: 10pt; }
.toc { page-break-after: always; }
.toc h2 { font-size: 16pt; margin: 0 0 6mm; border: 0; }
.toc ol { margin: 0; padding-left: 6mm; }
.toc li { margin: 1.8mm 0; font-size: 11pt; }
.toc a { color: #14273d; text-decoration: none; }
h2 { font-size: 16pt; margin: 9mm 0 3mm; padding-bottom: 1.5mm; border-bottom: 0.6pt solid #d8d0c0;
     page-break-after: avoid; font-weight: 600; }
h2.chapter { page-break-before: always; margin-top: 0; }
h3 { font-size: 12pt; margin: 6mm 0 2mm; page-break-after: avoid; font-weight: 600; }
p, ul, ol { margin: 0 0 3mm; }
li { margin: 0.8mm 0; }
code { font-family: PlexMono, Consolas, monospace; font-size: 9pt; background: #f1ece2; padding: 0.3mm 1.2mm;
       border-radius: 1mm; }
pre { background: #f7f3ec; border: 0.2mm solid #e2dccf; border-radius: 1.5mm; padding: 2.5mm 3mm;
      margin: 2mm 0 3.5mm; white-space: pre-wrap; break-inside: avoid; }
pre code { background: none; padding: 0; font-size: 7.8pt; }
figure { margin: 3mm 0 5mm; page-break-inside: avoid; }
img { max-width: 100%; max-height: 120mm; border: 0.5pt solid #d8d0c0; border-radius: 2mm; display: block; }
figcaption { font-size: 8.5pt; color: #6b7684; margin-top: 1.5mm; }
table { border-collapse: collapse; width: 100%; font-size: 8.8pt; margin: 2mm 0 4mm; }
th, td { text-align: left; vertical-align: top; padding: 1.2mm 2mm; border-bottom: 0.2mm solid #e2dccf; }
th { font-weight: 600; border-bottom-width: 0.4mm; }
tr { break-inside: avoid; }
"""


def build(chrome: str | None) -> None:
    from playwright.sync_api import sync_playwright

    icon = (STATIC / "icon.svg").read_text(encoding="utf-8")
    today = datetime.date.today().isoformat()
    with sync_playwright() as pw, tempfile.TemporaryDirectory(prefix="sc-manual-") as tmp:
        browser = pw.chromium.launch(executable_path=chrome) if chrome else pw.chromium.launch()
        for lang, L in LANGS.items():
            md = (HELP / f"manual.{lang}.md").read_text(encoding="utf-8")
            md = re.sub(r"^# .*\n", "", md, count=1)
            page = browser.new_page()
            page.set_content("<!doctype html><meta charset='utf-8'><body></body>")
            page.add_script_tag(path=str(STATIC / "md.js"))
            rendered = page.evaluate("t => { const r = MD.render(t); "
                                     "return { html: r.html, heads: r.headings.filter(x => x.level === 2) }; }", md)
            page.close()
            body = rendered["html"]
            # every chapter on a new page (the first one follows the table of contents anyway)
            body = re.sub(r"<h2 id=", '<h2 class="chapter" id=', body)
            body = body.replace(' loading="lazy"', "")   # a lazy picture would be missing in the PDF
            toc = "".join(f'<li><a href="#{html.escape(h["id"])}">{html.escape(h["text"])}</a></li>'
                          for h in rendered["heads"])
            css = CSS.replace("FONTS/", FONTS.as_uri() + "/")
            doc = (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><base href="{HELP.as_uri()}/">'
                   f"<title>Spool Center – {L['title']}</title>"
                   f"<style>{css}</style></head><body>"
                   f'<section class="cover">{icon}<h1>Spool Center</h1><p class="sub">{L["title"]} – {L["sub"]}</p>'
                   '<div class="bar"><i style="background:#18a4d8"></i><i style="background:#e2336b"></i>'
                   '<i style="background:#f2c230"></i><i style="background:#14273d"></i></div>'
                   f'<p class="meta">{today}</p></section>'
                   f'<section class="toc"><h2>{L["contents"]}</h2><ol>{toc}</ol></section>{body}</body></html>')
            # loaded as a file, so the page may read the pictures and fonts next to it
            src = Path(tmp) / f"manual-{lang}.html"
            src.write_text(doc, encoding="utf-8")
            page = browser.new_page()
            page.goto(src.as_uri(), wait_until="load")
            page.evaluate("document.fonts.ready")
            footer = ('<div style="width:100%;font-size:8px;color:#8a94a0;padding:0 17mm;display:flex;'
                      f'justify-content:space-between"><span>Spool Center – {L["title"]}</span>'
                      '<span class="pageNumber"></span></div>')
            page.pdf(path=str(HELP / L["file"]), format="A4", print_background=True, display_header_footer=True,
                     header_template="<span></span>", footer_template=footer,
                     margin={"top": "18mm", "bottom": "20mm", "left": "17mm", "right": "17mm"})
            page.close()
            print(f"{L['file']}: {(HELP / L['file']).stat().st_size / 1024:.0f} KB")
        browser.close()
    (HELP / "manual.sha256").write_text(digest_lines(), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--chrome", help="path of a Chrome/Chromium to use instead of Playwright's own")
    build(ap.parse_args().chrome)
