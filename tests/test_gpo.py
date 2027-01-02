"""Group Policy deployment: template files, package, printer list for the agent."""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from app import gpo

NS = {"p": "http://schemas.microsoft.com/GroupPolicy/2006/07/PolicyDefinitions"}


def test_admx_and_both_adml_fit_together():
    admx = ET.fromstring(gpo.admx())
    used_strings = set(re.findall(r"\$\(string\.([A-Za-z0-9_]+)\)", gpo.admx()))
    used_pres = set(re.findall(r"\$\(presentation\.([A-Za-z0-9_]+)\)", gpo.admx()))
    elements = {e.get("id") for e in admx.iter() if e.get("id") and e.tag.split("}")[1] in ("text", "decimal", "boolean", "list")}
    for lang in ("en", "de"):
        adml = ET.fromstring(gpo.adml(lang))
        strings = {s.get("id") for s in adml.iterfind(".//p:stringTable/p:string", NS)}
        pres = {p.get("id"): p for p in adml.iterfind(".//p:presentationTable/p:presentation", NS)}
        assert used_strings <= strings, (lang, used_strings - strings)
        assert used_pres == set(pres), lang
        refs = {c.get("refId") for p in pres.values() for c in p}
        assert refs == elements, (lang, refs ^ elements)
    # the list adds up over several GPOs and has two columns (queue → AD groups)
    lst = [e for e in admx.iter() if e.tag.endswith("}list")][0]
    assert lst.get("additive") == "true" and lst.get("explicitValue") == "true"
    keys = {p.get("name"): (p.get("class"), p.get("key")) for p in admx.iterfind(".//p:policies/p:policy", NS)}
    assert keys == {"Server": ("Machine", "Software\\Policies\\SpoolCenter"),
                    "Printers": ("Machine", "Software\\Policies\\SpoolCenter\\Printers"),
                    "DefaultPrinter": ("User", "Software\\Policies\\SpoolCenter")}


def test_value_names_in_the_template_are_the_ones_the_agent_reads():
    admx, agent = gpo.admx(), gpo.agent_script("en")
    for name in re.findall(r'valueName="([A-Za-z]+)"', admx):
        assert f"'{name}'" in agent, name
    assert "SOFTWARE\\Policies\\SpoolCenter\\Printers" in agent


def test_package_holds_template_agent_and_readme():
    for lang, readme in (("de", "LIESMICH.txt"), ("en", "README.txt")):
        z = zipfile.ZipFile(io.BytesIO(gpo.package(lang)))
        assert sorted(z.namelist()) == sorted(["PolicyDefinitions/SpoolCenter.admx", "PolicyDefinitions/en-US/SpoolCenter.adml",
                                               "PolicyDefinitions/de-DE/SpoolCenter.adml", "spoolcenter-agent.ps1", readme])
        agent = z.read("spoolcenter-agent.ps1")
        assert agent.startswith(b"\xef\xbb\xbf") and b"\r\n" in agent      # BOM for Windows PowerShell 5.1
        ET.fromstring(z.read("PolicyDefinitions/de-DE/SpoolCenter.adml").decode("utf-8"))


def test_agent_stays_in_the_constrained_language_and_avoids_flagged_words():
    for lang in ("en", "de"):
        text = gpo.agent_script(lang)
        for word in ("[System.", "New-Object", "ComObject", "Add-Type", "Bypass", "Properties", "GetMethod",
                     "InvokeMember", "Reflection", "FromBase64String", "IntPtr", "Marshal", "Get-ItemPropertyValue"):
            assert word.lower() not in text.lower(), (lang, word)   # Windows ignores case, also in comments
        assert not re.search(r"\.\$[A-Za-z(]", text.replace('"', "'"))   # no member named through a variable
        # "$Name:" would be read as a scope-qualified variable (a parse error) – as fixed in the scripts before
        bad = [m for m in re.findall(r"\$([A-Za-z_]+):", text) if m.lower() not in ("env", "global", "script")]
        assert not bad, (lang, bad)
        # logs and the copy of the agent only where administrators write (not ProgramData)
        assert "Join-Path $env:ProgramFiles 'Spool Center'" in text and "Join-Path $env:SystemRoot 'Logs\\SpoolCenter'" in text
        assert "$env:ProgramData" not in text
        # the user's task runs with least privilege, the printer task as SYSTEM
        assert "<GroupId>S-1-5-32-545</GroupId><RunLevel>LeastPrivilege</RunLevel>" in text
        assert "<UserId>S-1-5-18</UserId>" in text


def test_printer_list_for_the_agent_only_shared_queues(monkeypatch):
    from types import SimpleNamespace

    from app import main
    monkeypatch.setattr(main, "CUPS", SimpleNamespace(printers=lambda: [
        {"name": "a", "display": "A", "location": "EG", "shared": True, "is_class": False},
        {"name": "b", "display": "B", "location": "", "shared": False, "is_class": False},
        {"name": "c", "display": "C", "location": "", "shared": True, "is_class": True}]))
    monkeypatch.setattr(main, "DB", SimpleNamespace(queue_generation=lambda n: 3, queue_groups=lambda n: ["GG-A"],
                                                    get_settings=lambda: {"encrypted_only": False}))
    import json
    body = json.loads(main.deploy_printers().body)
    assert body["format"] == "spoolcenter-printers" and body["agent_version"] == gpo.AGENT_VERSION
    assert body["printers"] == [{"queue": "a", "display": "A", "location": "EG", "generation": 3, "groups": ["GG-A"]}]


def test_two_runs_can_write_the_log():
    # Add-Content keeps the file open when two runs write at the same moment: both lose their lines
    from app import gpo, winscript
    for text in (gpo.agent_script("de"), gpo.agent_script("en"), Path(winscript.__file__).read_text(encoding="utf-8")):
        assert "Add-Content -" not in text
        assert "Out-File -FilePath $Log -Append -Encoding utf8" in text
