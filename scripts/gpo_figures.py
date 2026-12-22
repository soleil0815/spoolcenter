"""Figures of the Group Policy settings for the README (.github/readme/gpo-*-en.png / -de.png).

Drawn like the settings report of the Group Policy Management Console, with neutral example values
(druck.firma.local / print.company.local). The labels of the template come from app.gpo itself, so
the pictures always match the ADMX/ADML that Spool Center ships. Run it whenever the template or the
recommended settings change:

    python3 scripts/gpo_figures.py [--chrome /usr/bin/google-chrome]

Needs Playwright with Chromium (or a Chrome given with --chrome).
"""
from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".github" / "readme"
sys.path.insert(0, str(ROOT))
from app import gpo  # noqa: E402

TEXT = {
    "de": {
        "computer": "Computerkonfiguration (aktiviert)", "user": "Benutzerkonfiguration (aktiviert)",
        "policies": "Richtlinien", "admin": "Administrative Vorlagen", "prefs": "Einstellungen",
        "policy": "Richtlinie", "setting": "Einstellung", "comment": "Kommentar", "enabled": "Aktiviert",
        "disabled": "Deaktiviert", "hide": "Ausblenden",
        "server": "druck.firma.local",
        "list": [("labor-farbe", "GG-Drucker-Labor"), ("verwaltung", "GG-Drucker-Verwaltung, GG-Drucker-Chef"),
                 ("empfang", "")],
        "list_note": "rechts leer: jeder Rechner, für den diese GPO gilt",
        "default": "empfang",
        "tasks": "Geplante Aufgaben", "immediate": "Sofortige Aufgabe (mindestens Windows 7)",
        "task_rows": [
            ("Allgemein", "Aktion", "Aktualisieren"),
            ("", "Name", "Spool Center"),
            ("", "Benutzerkonto", "NT-AUTORITÄT\\SYSTEM"),
            ("", "Mit höchsten Privilegien ausführen", "Ja"),
            ("", "Konfigurieren für", "Windows 7, Windows Server 2008 R2 oder neuer"),
            ("Aktionen", "Programm starten", "powershell.exe"),
            ("", "Argumente", '-NoProfile -ExecutionPolicy Bypass -File "\\\\firma.local\\NETLOGON\\SpoolCenter\\spoolcenter-agent.ps1"'),
            ("Bedingungen", "Aufgabe nur starten, falls Computer im Netzbetrieb ausgeführt wird", "Nein"),
            ("Gemeinsam", "Einmalig anwenden und nicht erneut anwenden", "Nein"),
        ],
        "startup": "Skripts → Starten (PowerShell-Skripts)", "startup_val": "\\\\firma.local\\NETLOGON\\SpoolCenter\\spoolcenter-agent.ps1",
        "winset": "Windows-Einstellungen",
    },
    "en": {
        "computer": "Computer Configuration (Enabled)", "user": "User Configuration (Enabled)",
        "policies": "Policies", "admin": "Administrative Templates", "prefs": "Preferences",
        "policy": "Policy", "setting": "Setting", "comment": "Comment", "enabled": "Enabled",
        "disabled": "Disabled", "hide": "hide",
        "server": "print.company.local",
        "list": [("lab-color", "GG-Print-Lab"), ("accounts", "GG-Print-Accounts, GG-Print-Management"),
                 ("reception", "")],
        "list_note": "right side empty: every computer this GPO applies to",
        "default": "reception",
        "tasks": "Scheduled Tasks", "immediate": "Immediate Task (At least Windows 7)",
        "task_rows": [
            ("General", "Action", "Update"),
            ("", "Name", "Spool Center"),
            ("", "User account", "NT AUTHORITY\\SYSTEM"),
            ("", "Run with highest privileges", "Yes"),
            ("", "Configure for", "Windows 7, Windows Server 2008 R2 or later"),
            ("Actions", "Start a program", "powershell.exe"),
            ("", "Arguments", '-NoProfile -ExecutionPolicy Bypass -File "\\\\company.local\\NETLOGON\\SpoolCenter\\spoolcenter-agent.ps1"'),
            ("Conditions", "Start the task only if the computer is on AC power", "No"),
            ("Common", "Apply once and do not reapply", "No"),
        ],
        "startup": "Scripts → Startup (PowerShell Scripts)", "startup_val": "\\\\company.local\\NETLOGON\\SpoolCenter\\spoolcenter-agent.ps1",
        "winset": "Windows Settings",
    },
}

CSS = """
body { margin: 0; padding: 18px; background: #fff; font: 13px "Segoe UI", "Noto Sans", Arial, sans-serif; color: #000; width: 960px; }
.he0 { background: #fff; color: #000; font-weight: bold; font-size: 14px; padding: 6px 4px; border-bottom: 1px solid #ccc; }
.he1 { background: #e6edf5; font-weight: bold; padding: 5px 8px; margin-top: 10px; display: flex; justify-content: space-between; }
.he1 span { font-weight: normal; font-size: 11px; color: #00f; }
.he2 { background: #f2f5f9; font-weight: bold; padding: 4px 8px; margin: 8px 0 0 18px; }
.box { margin-left: 36px; padding: 6px 0; }
table.info { width: 100%; border-collapse: collapse; }
table.info th { text-align: left; padding: 4px 8px; border-bottom: 1px solid #bbb; font-weight: bold; }
table.info td { padding: 4px 8px; vertical-align: top; }
table.info td.p { color: #0645ad; width: 36%; }
.sub { background: #dbe4ee; margin: 4px 8px 10px 24px; padding: 6px 8px; }
.sub table { width: 100%; border-collapse: collapse; }
.sub td { padding: 3px 8px; vertical-align: top; }
.sub td.k { width: 48%; }
.list { background: #fff; border: 1px solid #c8d2dc; margin: 4px 0; }
.list td { border-bottom: 1px solid #e4e9ef; }
.list tr.h td { font-weight: 600; background: #f7f9fb; }
.note { color: #555; font-style: italic; font-size: 12px; padding: 2px 8px 0; }
code { font: 12px Consolas, "DejaVu Sans Mono", monospace; word-break: break-all; }
"""


def _labels(lang: str) -> dict[str, str]:
    """Names and labels exactly as in the ADML Spool Center ships."""
    adml = gpo.adml(lang)
    out = {m.group(1): html.unescape(m.group(2)) for m in re.finditer(r'<string id="([^"]+)">([^<]*)</string>', adml)}
    for m in re.finditer(r'refId="([^"]+)"[^>]*>(?:<label>)?([^<]+)', adml):
        out["ref:" + m.group(1)] = html.unescape(m.group(2))
    return out


def _e(s: str) -> str:
    return html.escape(s)


def report(lang: str) -> str:
    t, L = TEXT[lang], _labels(lang)
    rows = [(L["ref:ServerAddress"], t["server"]), (L["ref:PrintPort"], "631"),
            (L["ref:Encrypted"], t["disabled"]), (L["ref:AllShared"], t["disabled"]),
            (L["ref:Interval"], "30"), (L["ref:InfoUrl"], "")]
    server = "".join(f'<tr><td class="k">{_e(k)}</td><td>{_e(v)}</td></tr>' for k, v in rows)
    plist = "".join(f"<tr><td>{_e(q)}</td><td>{_e(g)}</td></tr>" for q, g in t["list"])
    head = f'<table class="info"><tr><th>{_e(t["policy"])}</th><th>{_e(t["setting"])}</th><th>{_e(t["comment"])}</th></tr>'
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<div class="he0">{_e(t["computer"])}</div>
<div class="he1">{_e(t["policies"])}</div>
<div class="he2">{_e(t["admin"])} → {_e(L["SpoolCenter"])}</div>
<div class="box">
{head}<tr><td class="p">{_e(L["Server"])}</td><td>{_e(t["enabled"])}</td><td></td></tr></table>
<div class="sub"><table>{server}</table></div>
{head}<tr><td class="p">{_e(L["Printers"])}</td><td>{_e(t["enabled"])}</td><td></td></tr></table>
<div class="sub"><table class="list"><tr class="h"><td colspan="2">{_e(L["ref:PrinterList"])}</td></tr>{plist}</table>
<div class="note">{_e(t["list_note"])}</div></div>
</div>
<div class="he0" style="margin-top:14px">{_e(t["user"])}</div>
<div class="he1">{_e(t["policies"])}</div>
<div class="he2">{_e(t["admin"])} → {_e(L["SpoolCenter"])}</div>
<div class="box">
{head}<tr><td class="p">{_e(L["DefaultPrinter"])}</td><td>{_e(t["enabled"])}</td><td></td></tr></table>
<div class="sub"><table><tr><td class="k">{_e(L["ref:DefaultQueue"])}</td><td>{_e(t["default"])}</td></tr></table></div>
</div></body></html>"""


def task(lang: str) -> str:
    t = TEXT[lang]
    rows = "".join(
        f'<tr><td style="width:16%;font-weight:600">{_e(a)}</td><td class="k" style="width:38%">{_e(k)}</td>'
        f'<td>{"<code>" + _e(v) + "</code>" if "\\\\" in v or v.endswith(".exe") else _e(v)}</td></tr>'
        for a, k, v in t["task_rows"])
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<div class="he0">{_e(t["computer"])}</div>
<div class="he1">{_e(t["prefs"])}</div>
<div class="he2">{_e(t["tasks"])} → {_e(t["immediate"])}: Spool Center</div>
<div class="sub" style="margin-left:36px"><table>{rows}</table></div>
<div class="he1">{_e(t["policies"])}</div>
<div class="he2">{_e(t["winset"])} → {_e(t["startup"])}</div>
<div class="sub" style="margin-left:36px"><table><tr><td><code>{_e(t["startup_val"])}</code></td></tr></table></div>
</body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--chrome", help="Chrome or Chromium to use instead of Playwright's")
    args = ap.parse_args()
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(**({"executable_path": args.chrome} if args.chrome else {}))
        page = browser.new_page(viewport={"width": 1000, "height": 400}, device_scale_factor=2)
        for lang in ("de", "en"):
            for name, build in (("gpo-policy", report), ("gpo-task", task)):
                page.set_content(build(lang))
                path = OUT / f"{name}-{lang}.png"
                page.locator("body").screenshot(path=str(path))
                print(path.relative_to(ROOT))
        browser.close()


if __name__ == "__main__":
    main()
