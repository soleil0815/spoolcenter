"""The Group Policy agent, run in PowerShell (pwsh) against stand-ins for the registry, the printer
classes, reg.exe/schtasks, the server's printer list and the AD lookup.

Skipped when pwsh is missing (it is on the GitHub runners); CI sets REQUIRE_PWSH=1.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from app import gpo

PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(not PWSH and os.environ.get("REQUIRE_PWSH") != "1", reason="pwsh not installed")

HARNESS = r"""
param([string]$Script, [string]$StateFile, [switch]$Check, [switch]$UserDefault, [switch]$Uninstall)
$ErrorActionPreference = 'Stop'
$S = Microsoft.PowerShell.Management\Get-Content -Raw -Path $StateFile | ConvertFrom-Json -AsHashtable
$global:Printers = [System.Collections.ArrayList]@($S.printers)
$global:Reg = $S.reg
$global:Files = $S.files
$global:Calls = [System.Collections.ArrayList]::new()

# Windows 11 sets up two devices per IPP printer: the queue and the IPP device behind it ("name @ server").
# Removing the queue (Win32_Printer) leaves the IPP device, as on a real computer.
$global:Pnp = [System.Collections.ArrayList]::new()
foreach ($d in @($S.pnp)) { if ($d) { $null = $global:Pnp.Add($d) } }
function Add-FakeDevices([string]$Name, [string]$Url) {
    $c = "{$([guid]::NewGuid().ToString().ToUpper())}"
    $null = $global:Pnp.Add(@{ id = "SWD\PRINTENUM\$c-q"; cls = 'PrintQueue'; name = $Name; container = $c; url = '' })
    $null = $global:Pnp.Add(@{ id = "SWD\IPP\$($c.Trim('{}'))"; cls = 'SoftwareDevice'; name = "$Name @ PS"; container = $c; url = $Url })
}
function Get-PnpDevice {
    param([string]$Class, [string]$InstanceId)
    foreach ($d in @($global:Pnp)) {
        if ($Class -and $d.cls -ne $Class) { continue }
        if ($InstanceId -and $d.id -ne $InstanceId) { continue }
        [pscustomobject]@{ InstanceId = $d.id; FriendlyName = $d.name; Class = $d.cls }
    }
}
function Get-PnpDeviceProperty {
    param([string]$InstanceId, [string]$KeyName)
    $d = @($global:Pnp | Where-Object { $_.id -eq $InstanceId })[0]
    if (-not $d) { return }
    if ($KeyName) { return [pscustomobject]@{ KeyName = $KeyName; Data = $d.container } }
    [pscustomobject]@{ KeyName = 'DEVPKEY_Device_ContainerId'; Data = $d.container }
    [pscustomobject]@{ KeyName = 'DEVPKEY_Device_IsPresent'; Data = $true }      # not every property is text
    if ($d.url) { [pscustomobject]@{ KeyName = '{A35996AB-11CF-4935-8B61-A6761081ECDF} 12'; Data = $d.url } }
}
function pnputil.exe {
    $id = $args[1]
    $null = $global:Calls.Add("pnputil $id")
    foreach ($d in @($global:Pnp)) { if ($d.id -eq $id) { $global:Pnp.Remove($d) } }
    $global:LASTEXITCODE = 0
}

function Join-Path { "$($args[0])\$($args[1])" }
function Get-CimClass { param($Namespace, $ClassName, $ErrorAction) $M = if ($env:T_OLD_WINDOWS) { 'DeviceURL' } else { 'IppUrl' }
    [pscustomobject]@{ CimClassMethods = @([pscustomobject]@{ Name = 'AddByAdaptivePort'; Parameters = @([pscustomobject]@{ Name = 'Name' }, [pscustomobject]@{ Name = $M }) }) } }
function Add-Content { }
function Restart-Service { param($Name, [switch]$Force, $WarningAction, $ErrorAction) $null = $global:Calls.Add("restart $Name") }
function Stop-Service { param($Name, [switch]$Force, $WarningAction) }
function Start-Service { param($Name) }
function Get-CimInstance {
    param([string]$ClassName, [string]$Namespace)
    if ($ClassName -ne 'Win32_Printer') { return }
    foreach ($n in @($global:Printers)) { [pscustomobject]@{ Name = $n } }
}
function Invoke-WebRequest {
    param($Uri, [switch]$UseBasicParsing, $TimeoutSec)
    $null = $global:Calls.Add("probe $Uri")
    if ($env:T_PROBE_FAILS -and "$Uri" -like $env:T_PROBE_FAILS) { throw 'The remote certificate is invalid' }
}
function Add-FakePrinter($Arguments) {
    # Windows 11 right after a removal: the queue gets a name of its own, and the call fails
    if ($env:T_SELF_NAMED -and $Arguments.IppURL -like $env:T_SELF_NAMED) {
        $Own = "$(($Arguments.IppURL -split '/')[-1]) @ PS"
        if ($global:Printers -notcontains $Own) {
            $null = $global:Printers.Add($Own)
            Add-FakeDevices $Own $Arguments.IppURL
        }
        throw 'The specified printer already exists.'
    }
    # Windows Server 2022: always named like the queue, the address in small letters
    if ($env:T_QUEUE_NAMED) {
        $Own = ($Arguments.IppURL -split '/')[-1]
        $null = $global:Printers.Add($Own)
        Add-FakeDevices $Own $Arguments.IppURL.ToLower()
        return
    }
    if ($env:T_ADD_FAILS -and $Arguments.IppURL -like $env:T_ADD_FAILS) { throw 'The specified printer already exists.' }
    $null = $global:Printers.Add($Arguments.Name)
    Add-FakeDevices $Arguments.Name $Arguments.IppURL
}
function Rename-FakePrinter($Old, $New) {
    $global:Printers.Remove($Old); $null = $global:Printers.Add($New); $null = $global:Calls.Add("rename $Old $New")
    foreach ($d in @($global:Pnp)) { if ($d.cls -eq 'PrintQueue' -and $d.name -eq $Old) { $d.name = $New } }
}
function Get-WinEvent { }
function Invoke-CimMethod {
    param($Namespace, $ClassName, $MethodName, $Arguments, $OperationTimeoutSec)
    if ($MethodName -eq 'RenamePrinter') { foreach ($o in $input) { Rename-FakePrinter $o.Name $Arguments.NewPrinterName }; return }
    if ($MethodName -eq 'SetDefaultPrinter') { foreach ($o in $input) { $null = $global:Calls.Add("default $($o.Name)") }; return }
    if ($ClassName -ne 'MSFT_Printer') { return }
    if ($MethodName -eq 'AddByExistingPort') {
        $null = $global:Calls.Add("direct $($Arguments.Name) $($Arguments.PortName) $($Arguments.DriverName)")
        if (-not $env:T_INTERNET_PORT) { throw 'The specified port does not exist.' }
        $null = $global:Printers.Add($Arguments.Name)
        return
    }
    $null = $global:Calls.Add("add $($Arguments.Name) $($Arguments.IppURL)")
    Add-FakePrinter $Arguments
}
function Remove-CimInstance {
    foreach ($o in $input) {
        $global:Printers.Remove($o.Name); $null = $global:Calls.Add("remove $($o.Name)")
        foreach ($d in @($global:Pnp)) { if ($d.cls -eq 'PrintQueue' -and $d.name -eq $o.Name) { $global:Pnp.Remove($d) } }
    }
}
function Test-Path { param([string]$Path, [string]$LiteralPath) $P = if ($LiteralPath) { $LiteralPath } else { $Path }; $global:Reg.ContainsKey($P) -or $global:Files.ContainsKey($P) }
function New-Item {
    param([string]$Path, [string]$Name, [string]$ItemType)
    if ($ItemType) { return }
    $Full = if ($Name) { "$Path\$Name" } else { $Path }
    if (-not $global:Reg.ContainsKey($Full)) { $global:Reg[$Full] = @{} }
    [pscustomobject]@{ PSPath = $Full }
}
function New-ItemProperty { param([string]$Path, [string]$LiteralPath, [string]$Name, $Value)
    $P = if ($LiteralPath) { $LiteralPath } else { $Path }; $global:Reg[$P][$Name] = "$Value" }
function Set-ItemProperty { param([string]$Path, [string]$Name, $Value) $null = $global:Calls.Add("set $Name") }
function Get-ItemProperty {
    param([string]$Path, [string]$LiteralPath, [string]$Name)
    $P = if ($LiteralPath) { $LiteralPath } else { $Path }
    if (-not $global:Reg.ContainsKey($P)) { return }
    if ($Name -and -not $global:Reg[$P].ContainsKey($Name)) { return }
    [pscustomobject]$global:Reg[$P]
}
function Get-ChildItem {
    param([string]$Path)
    foreach ($k in @($global:Reg.Keys)) {
        if ($k.StartsWith("$Path\") -and -not $k.Substring($Path.Length + 1).Contains('\')) {
            [pscustomobject]@{ PSChildName = $k.Substring($Path.Length + 1); PSPath = $k }
        }
    }
}
function Remove-Item {
    param([string]$LiteralPath)
    foreach ($k in @($global:Reg.Keys)) { if ($k -eq $LiteralPath -or $k.StartsWith("$LiteralPath\")) { $global:Reg.Remove($k) } }
    foreach ($k in @($global:Files.Keys)) { if ($k -eq $LiteralPath -or $k.StartsWith("$LiteralPath\")) { $global:Files.Remove($k) } }
}
function Copy-Item { param([string]$LiteralPath, [string]$Destination) $global:Files[$Destination] = 'agent'; $null = $global:Calls.Add('copy') }
function Get-FileHash { param([string]$LiteralPath) [pscustomobject]@{ Hash = 'same agent' } }
function Set-Content { param([string]$Path, $Value) $global:Files[$Path] = "$Value" }
function Get-Content { param([string]$Path) $global:Files[$Path] }
function Get-Item { param([string]$LiteralPath) [pscustomobject]@{ LastWriteTime = [datetime]'2026-12-01 08:00' } }
function Start-Sleep { }
function schtasks.exe { $null = $global:Calls.Add("schtasks $args") }

$Out = & $Script -Check:$Check -UserDefault:$UserDefault -Uninstall:$Uninstall
$Code = $LASTEXITCODE
@{ printers = @($global:Printers); reg = $global:Reg; files = $global:Files; pnp = @($global:Pnp); calls = @($global:Calls); out = @($Out); code = $Code } |
    ConvertTo-Json -Depth 6 | Microsoft.PowerShell.Utility\Out-File -FilePath $StateFile -Encoding utf8
"""

STUBS = {
    "Read-PolicyList": """function Read-PolicyList {
    $Out = @{}
    if ($env:T_LIST) { ($env:T_LIST | ConvertFrom-Json -AsHashtable).GetEnumerator() | ForEach-Object { $Out[$_.Key] = "$($_.Value)" } }
    return $Out
}
""",
    "Get-ComputerGroups": """function Get-ComputerGroups {
    if ($env:T_DC -eq '0') { throw 'no domain controller' }
    return @($env:T_GROUPS -split ',' | Where-Object { $_ })
}
""",
    "Get-ServerPrinters": """function Get-ServerPrinters([string]$Url) {
    $null = $global:Calls.Add("fetch $Url")
    if ($env:T_SERVER -eq '0') { throw 'Unable to connect' }
    return ($env:T_INFO | ConvertFrom-Json)
}
""",
    "Register-Tasks": """function Register-Tasks([int]$Minutes) { $null = $global:Calls.Add("tasks $Minutes") }
""",
    "Remove-Tasks": """function Remove-Tasks { $null = $global:Calls.Add('tasks removed') }
""",
}

POLICY = "HKLM:\\SOFTWARE\\Policies\\SpoolCenter"
MANAGED = "HKLM:\\SOFTWARE\\SpoolCenter\\Agent\\Printers"

INFO = {"format": "spoolcenter-printers", "version": 1, "agent_version": 2, "printers": [
    {"queue": "lab", "display": "Labor", "location": "1. OG", "generation": 1, "groups": []},
    {"queue": "alle", "display": "Alle", "location": "", "generation": 2, "groups": []},
    {"queue": "chef", "display": "Chef", "location": "", "generation": 1, "groups": ["GG-Chef"]},
]}


class Pc:
    def __init__(self, tmp_path, lang="en"):
        text = gpo.agent_script(lang)
        for name, stub in STUBS.items():
            text, n = re.subn(r"function %s\b.*?\n}\n" % re.escape(name), stub.replace("\\", "\\\\"), text, flags=re.S)
            assert n == 1, name
        self.script = tmp_path / "spoolcenter-agent.ps1"
        self.script.write_text(text, encoding="utf-8-sig")
        self.harness = tmp_path / "harness.ps1"
        self.harness.write_text(HARNESS, encoding="utf-8")
        self.state_file = tmp_path / "state.json"
        self.state = {"printers": [], "reg": {}, "files": {}, "pnp": []}

    def policy(self, server="druck.firma.local", listed=None, all_shared=False, interval=None, encrypted=False):
        self.listed = listed or {}
        self.state["reg"].pop(POLICY + "\\Printers", None)
        if self.listed:
            self.state["reg"][POLICY + "\\Printers"] = {}
        if server is None:
            self.state["reg"].pop(POLICY, None)
            return
        values = {"Server": server}
        if all_shared:
            values["AllShared"] = "1"
        if encrypted:
            values["Encrypted"] = "1"
        if interval:
            values["Interval"] = str(interval)
        self.state["reg"][POLICY] = values

    def run(self, *args, groups="", dc=True, server=True, info=INFO, user_default=None, **fake):
        reg = dict(self.state["reg"])
        if user_default:
            reg["HKCU:\\SOFTWARE\\Policies\\SpoolCenter"] = {"DefaultPrinter": user_default}
        self.state_file.write_text(json.dumps({"printers": self.state["printers"], "reg": reg,
                                               "files": self.state["files"], "pnp": self.state["pnp"]}))
        env = dict(os.environ, T_LIST=json.dumps(getattr(self, "listed", {})), T_GROUPS=groups,
                   T_DC="1" if dc else "0", T_SERVER="1" if server else "0", T_INFO=json.dumps(info),
                   **{k: v for k, v in fake.items() if v})
        cmd = [PWSH or "pwsh", "-NoProfile", "-NonInteractive", "-File", str(self.harness),
               "-Script", str(self.script), "-StateFile", str(self.state_file)]
        cmd += list(args)          # -Check, -UserDefault, -Uninstall
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        assert res.returncode == 0, res.stdout + res.stderr
        st = json.loads(self.state_file.read_text(encoding="utf-8-sig"))
        st["printers"] = sorted(st["printers"] or [])
        st["calls"] = st["calls"] or []
        st["out"] = "\n".join(st["out"] or [])
        st["reg"] = st["reg"] or {}
        st["files"] = st["files"] or {}
        st["pnp"] = st["pnp"] or []
        st["reg"].pop("HKCU:\\SOFTWARE\\Policies\\SpoolCenter", None)
        self.state = st
        return st


def test_without_policy_nothing_happens(tmp_path):
    pc = Pc(tmp_path)
    st = pc.run()
    assert st["printers"] == [] and "No Spool Center policy" in st["out"], st["out"]
    assert not [c for c in st["calls"] if c.startswith("fetch")]


def test_list_with_groups_installs_the_agent_and_the_assigned_printers(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": "GG-Labor", "alle": "", "chef": ""})
    st = pc.run(groups="gg-labor")
    assert st["printers"] == ["Alle", "Chef", "Labor"], st["out"]              # empty right side: every computer
    assert "add Labor http://druck.firma.local:631/printers/lab" in st["calls"]
    assert "fetch http://druck.firma.local:8631/deploy/printers.json" in st["calls"]
    assert "copy" in st["calls"] and "tasks 30" in st["calls"]
    assert st["reg"][MANAGED + "\\Labor"] == {"Entry": "http://druck.firma.local:631/printers/lab | 1", "Queue": "lab"}
    assert "NOT ASSIGNED" not in st["out"]                                     # GG-Chef in Spool Center not used
    st = pc.run(groups="gg-labor")                                              # second run: nothing to do
    assert "OK: Labor" in st["out"] and "copy" not in st["calls"] and not [c for c in st["calls"] if c.startswith("tasks")]


def test_list_groups_decide_and_group_changes_move_printers(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": "GG-Labor", "alle": ""})
    pc.run(groups="GG-Labor")
    assert pc.state["printers"] == ["Alle", "Labor"]
    st = pc.run(groups="GG-Chef")
    assert st["printers"] == ["Alle"], st["out"]
    assert "REMOVED: Labor (this computer is in none of its AD groups)" in st["out"]


def test_assignment_from_spool_center_ignores_the_list(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": "GG-Labor"}, all_shared=True)
    st = pc.run(groups="GG-Labor")
    assert st["printers"] == ["Alle", "Labor"], st["out"]                      # no groups in Spool Center: all
    assert "the list in the setting 'Printers' (1 entries) is not used" in st["out"], st["out"]
    st = pc.run(groups="GG-Chef")
    assert st["printers"] == ["Alle", "Chef", "Labor"], st["out"]              # chef: GG-Chef from Spool Center
    st = pc.run(groups="")
    assert st["printers"] == ["Alle", "Labor"], st["out"]
    assert "REMOVED: Chef (this computer is in none of its AD groups)" in st["out"]


def test_assignment_from_spool_center_without_any_server_list_removes_nothing(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(all_shared=True)
    pc.run(groups="GG-Chef")
    assert pc.state["printers"] == ["Alle", "Chef", "Labor"]
    pc.state["files"] = {k: v for k, v in pc.state["files"].items() if not k.endswith("printers.json")}
    st = pc.run(groups="GG-Chef", server=False)
    assert st["printers"] == ["Alle", "Chef", "Labor"], st["out"]


def test_without_domain_controller_or_server_nothing_is_removed_for_that_reason(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": "GG-Labor", "alle": ""})
    pc.run(groups="GG-Labor")
    st = pc.run(dc=False, groups="")                                           # groups from the last run
    assert st["printers"] == ["Alle", "Labor"] and "using the AD groups known since" in st["out"], st["out"]
    pc.state["reg"]["HKLM:\\SOFTWARE\\SpoolCenter\\Agent"]["ComputerGroups"] = "GG-Other"
    st = pc.run(dc=False)
    assert st["printers"] == ["Alle", "Labor"], st["out"]                      # kept: groups not reliable
    pc.state["files"]["\\Spool Center\\printers.json"] = json.dumps(INFO)
    st = pc.run(server=False, groups="GG-Labor")
    assert st["printers"] == ["Alle", "Labor"] and "Spool Center not reachable" in st["out"], st["out"]
    pc.listed = {"alle": ""}                                                    # taken out of the policy
    st = pc.run(server=False, groups="GG-Labor")
    assert st["printers"] == ["Alle"] and "REMOVED: Labor (no longer in the policy)" in st["out"], st["out"]


def test_no_list_known_and_server_unreachable_sets_up_nothing(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"alle": ""})
    st = pc.run(server=False)
    assert st["printers"] == [] and "no list known yet" in st["out"], st["out"]


def test_policy_removed_removes_only_own_printers(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"alle": "", "lab": ""})
    pc.state["printers"] = ["Fremd"]
    pc.run()
    assert pc.state["printers"] == ["Alle", "Fremd", "Labor"]
    pc.policy(server=None)
    st = pc.run()
    assert st["printers"] == ["Fremd"], st["out"]
    assert not [k for k in st["reg"] if k.startswith(MANAGED + "\\")]


def test_takes_over_printers_of_the_generated_script_and_skips_foreign_ones(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"alle": "", "lab": ""})
    pc.state["printers"] = ["Alle", "Labor"]
    pc.state["reg"]["HKLM:\\SOFTWARE\\SpoolCenter\\Printers\\Alle"] = {"Entry": "Spool Center 192.0.2.5 | http://x:631/printers/alle"}
    st = pc.run()
    assert "TAKEN OVER: Alle" in st["out"] and "SKIPPED: Labor exists but does not belong" in st["out"], st["out"]
    assert "HKLM:\\SOFTWARE\\SpoolCenter\\Printers\\Alle" not in st["reg"] and MANAGED + "\\Alle" in st["reg"]


def test_rename_and_reread_on_the_server(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    pc.run()
    info = json.loads(json.dumps(INFO))
    info["printers"][0].update(display="Labor 2", generation=2)
    st = pc.run(info=info)
    assert st["printers"] == ["Labor 2"] and "REMOVED: Labor (renamed on the server)" in st["out"], st["out"]
    info["printers"][0].update(generation=3)
    st = pc.run(info=info)
    assert "RENEW: Labor 2" in st["out"], st["out"]


def test_check_changes_nothing(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": "GG-Labor", "alle": ""})
    pc.run(groups="GG-Labor")
    before = json.dumps(pc.state["reg"], sort_keys=True)
    pc.listed = {"alle": ""}
    st = pc.run("-Check", groups="GG-Labor")
    assert st["printers"] == ["Alle", "Labor"] and json.dumps(st["reg"], sort_keys=True) == before
    assert "CHECK ONLY" in st["out"] and "WOULD BE REMOVED: Labor (no longer in the policy)" in st["out"], st["out"]
    assert not [c for c in st["calls"] if c.startswith(("add", "remove", "tasks", "copy"))]


def test_interval_change_registers_the_tasks_again(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"alle": ""}, interval=60)
    st = pc.run()
    assert "tasks 60" in st["calls"]
    pc.policy(listed={"alle": ""}, interval=60)
    st = pc.run()
    assert not [c for c in st["calls"] if c.startswith("tasks")]
    pc.policy(listed={"alle": ""}, interval=3)                                   # out of range: 30
    st = pc.run()
    assert "tasks 30" in st["calls"]


def test_default_printer_of_the_user_part(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    pc.run()
    st = pc.run("-UserDefault", user_default="lab")
    assert "default Labor" in st["calls"] and "set LegacyDefaultPrinterMode" in st["calls"], st["out"]
    st = pc.run("-UserDefault", user_default="unknown")
    assert not [c for c in st["calls"] if c.startswith("default")] and "is not set up" in st["out"]


def test_uninstall_removes_printers_tasks_and_files(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"alle": ""})
    pc.state["printers"] = ["Fremd"]
    pc.run()
    st = pc.run("-Uninstall")
    assert st["printers"] == ["Fremd"] and "tasks removed" in st["calls"], st["out"]
    assert not [k for k in st["reg"] if k.startswith("HKLM:\\SOFTWARE\\SpoolCenter\\Agent")]


def _ipp(st):
    return sorted(d["name"] for d in st["pnp"] if d["id"].startswith("SWD\\IPP\\"))


def test_removing_a_printer_also_removes_its_ipp_device(tmp_path):
    # Windows 11 keeps an IPP device ("name @ server") next to the queue; left behind, it builds the
    # printer again at the next start. Removing must take both.
    pc = Pc(tmp_path)
    pc.state["pnp"] = [{"id": "SWD\\IPP\\FOREIGN", "cls": "SoftwareDevice", "name": "Fremd @ andere",
                        "container": "{FOREIGN}", "url": "http://192.0.2.9:631/printers/x"}]
    pc.policy(listed={"lab": "", "alle": ""})
    st = pc.run()
    assert _ipp(st) == ["Alle @ PS", "Fremd @ andere", "Labor @ PS"], st["pnp"]
    pc.policy(listed={"alle": ""})
    st = pc.run()
    assert st["printers"] == ["Alle"], st["out"]
    assert _ipp(st) == ["Alle @ PS", "Fremd @ andere"], st["pnp"]                # foreign device untouched
    assert not [d for d in st["pnp"] if d["name"] == "Labor"]
    assert [c for c in st["calls"] if c.startswith("pnputil SWD\\IPP\\")], st["calls"]


def test_left_over_ipp_device_is_found_by_its_address(tmp_path):
    # the queue is already gone (removed by an older agent or by hand), only the IPP device is left
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": "", "alle": ""})
    pc.run()
    pc.state["printers"] = [p for p in pc.state["printers"] if p != "Labor"]
    pc.state["pnp"] = [d for d in pc.state["pnp"] if not (d["cls"] == "PrintQueue" and d["name"] == "Labor")]
    pc.policy(listed={"alle": ""})
    st = pc.run()
    assert _ipp(st) == ["Alle @ PS"], st["pnp"]


def test_renewing_a_printer_does_not_pile_up_ipp_devices(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    pc.run()
    info = json.loads(json.dumps(INFO))
    info["printers"][0]["generation"] = 2
    st = pc.run(info=info)
    assert "RENEW: Labor" in st["out"] and _ipp(st) == ["Labor @ PS"], st["pnp"]


def test_uninstall_removes_the_ipp_devices_too(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": "", "alle": ""})
    pc.run()
    st = pc.run("-Uninstall")
    assert st["printers"] == [] and st["pnp"] == [], st["pnp"]


HTTPS = "https://druck.firma.local:631/printers/lab"


def test_a_working_printer_stays_if_the_new_address_does_not_work_from_here(tmp_path):
    # switched to encrypted, but the computer does not trust the certificate: Windows would only say
    # "the printer already exists" - after the working printer is gone
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    pc.run()
    pc.policy(listed={"lab": ""}, encrypted=True)
    st = pc.run(T_PROBE_FAILS="https:*")
    assert st["printers"] == ["Labor"] and st["code"] == 1, st["out"]
    assert "NOT POSSIBLE YET: Labor" in st["out"] and "certificate is invalid" in st["out"], st["out"]
    assert not [c for c in st["calls"] if c.startswith(("remove", "add"))]
    st = pc.run()                                                                # trusted now
    assert "RENEW: Labor" in st["out"] and f"NEW: Labor -> {HTTPS}" in st["out"], st["out"]
    assert [d["url"] for d in st["pnp"] if d["url"]] == [HTTPS]


@pytest.mark.parametrize("left_over", [False, True])
def test_a_queue_windows_named_itself_gets_the_right_name(tmp_path, left_over):
    # seen on Windows 11: set up again right after removing it, the printer is called "QUEUE @ SERVER"
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    pc.run()
    pc.policy(listed={"lab": ""}, encrypted=True)
    if left_over:           # what agent version 3 left: our name gone, the self-named queue there
        pc.state["printers"] = ["lab @ PS"]
        pc.state["pnp"] = [{"id": "SWD\\PRINTENUM\\1", "cls": "PrintQueue", "name": "lab @ PS", "container": "{1}", "url": ""},
                           {"id": "SWD\\IPP\\1", "cls": "SoftwareDevice", "name": "lab @ PS", "container": "{1}", "url": HTTPS}]
    st = pc.run(T_SELF_NAMED="https:*")
    assert st["printers"] == ["Labor"] and st["code"] == 0, st["out"]
    assert "rename lab @ PS Labor" in st["calls"] and "ERROR" not in st["out"], st["out"]
    st = pc.run()
    assert "OK: Labor" in st["out"], st["out"]


def test_a_self_named_queue_with_the_other_scheme_is_replaced(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""}, encrypted=True)
    http = HTTPS.replace("https", "http")
    pc.state["printers"] = ["lab @ PS", "Fremd @ andere"]
    pc.state["pnp"] = [{"id": "SWD\\PRINTENUM\\1", "cls": "PrintQueue", "name": "lab @ PS", "container": "{1}", "url": ""},
                       {"id": "SWD\\IPP\\1", "cls": "SoftwareDevice", "name": "lab @ PS", "container": "{1}", "url": http}]
    st = pc.run()
    assert st["printers"] == ["Fremd @ andere", "Labor"], st["out"]
    assert [d["url"] for d in st["pnp"] if d["url"]] == [HTTPS]


def test_server_2022_names_the_printer_like_the_queue(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    st = pc.run(T_QUEUE_NAMED="1")
    assert st["printers"] == ["Labor"] and "rename lab Labor" in st["calls"] and "ERROR" not in st["out"], st["out"]
    assert "OK: Labor" in pc.run(T_QUEUE_NAMED="1")["out"]


def test_a_printer_windows_called_copy_1_gets_the_right_name(tmp_path):
    # Windows Server 2022: the name of the queue was taken by a printer somebody had added by hand
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    http = HTTPS.replace("https", "http")
    pc.state["printers"] = ["lab (Copy 1)", "lab"]
    pc.state["pnp"] = [{"id": "SWD\\PRINTENUM\\1", "cls": "PrintQueue", "name": "lab (Copy 1)", "container": "{1}", "url": ""},
                       {"id": "SWD\\IPP\\1", "cls": "SoftwareDevice", "name": "lab", "container": "{1}", "url": http}]
    st = pc.run(T_ADD_FAILS="http*")
    assert sorted(st["printers"]) == ["Labor", "lab"] and "NEW: Labor" in st["out"], st["out"]


def test_the_spooler_restarts_right_before_a_queue_is_deleted(tmp_path):
    # otherwise Windows keeps the port of a printer that was printed on, and refuses to set it up again
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    assert not [c for c in pc.run()["calls"] if c.startswith("restart")]
    pc.policy(listed={"lab": ""}, encrypted=True)
    calls = pc.run()["calls"]
    assert calls[calls.index("remove Labor") - 1] == "restart Spooler", calls


def test_a_repair_that_does_not_help_is_not_repeated_the_same_day(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    st = pc.run(T_ADD_FAILS="http*")
    assert "restart DeviceAssociationService" in st["calls"] and st["code"] == 1, st["out"]
    st = pc.run(T_ADD_FAILS="http*")
    assert not [c for c in st["calls"] if c.startswith("restart")] and "ERROR: Labor" in st["out"], st["out"]
    st = pc.run()
    assert "NEW: Labor" in st["out"], st["out"]


def test_a_second_run_waits_for_the_first_but_not_forever(tmp_path):
    from datetime import datetime, timedelta
    state = "HKLM:\\SOFTWARE\\SpoolCenter\\Agent"
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    for minutes in (1, 30):                      # still running (the stand-in does not really wait), broken off
        pc.state["reg"].setdefault(state, {})["Running"] = (datetime.now() - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
        st = pc.run()
        assert st["code"] == 0 and st["reg"][state]["Running"] == "", st["out"]


def test_windows_without_ipp_addresses_says_so(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    st = pc.run(T_OLD_WINDOWS="1")
    assert "Windows Server 2019 and older" in st["out"] and not [c for c in st["calls"] if c.startswith(("add", "restart"))], st["out"]


def test_failed_renewal_brings_the_old_printer_back_and_waits_a_day(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    pc.run()
    pc.policy(listed={"lab": ""}, encrypted=True)
    st = pc.run(T_ADD_FAILS="https:*")
    assert st["printers"] == ["Labor"] and "KEPT: Labor" in st["out"], st["out"]
    st = pc.run(T_ADD_FAILS="https:*")
    assert "WAITING: Labor" in st["out"] and not [c for c in st["calls"] if c.startswith("remove")], st["out"]
    st["reg"][MANAGED + "\\Labor"]["Failed"] = "2026-01-01 x"                    # the next day
    st = pc.run()
    assert f"NEW: Labor -> {HTTPS}" in st["out"], st["out"]


def test_a_server_that_only_accepts_encrypted_printing_switches_the_address(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    pc.run()
    st = pc.run(info={**INFO, "encrypted_only": True})
    assert f"NEW: Labor -> {HTTPS}" in st["out"], st["out"]
    st = pc.run()                                                                # switched off again
    assert f"NEW: Labor -> {HTTPS.replace('https', 'http')}" in st["out"], st["out"]


def test_default_printer_is_set_again_after_printers_were_set_up(tmp_path):
    # removing the default printer makes Windows choose another one; not only at the next sign-in
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    st = pc.run()
    assert [c for c in st["calls"] if c.startswith("schtasks /Run") and c.endswith("Default printer")], st["calls"]
    st = pc.run()
    assert not [c for c in st["calls"] if c.startswith("schtasks")], st["calls"]


def test_a_new_printer_leaves_the_others_alone(tmp_path):
    # version 6 before its release took every IPP device for the one with the address: the printer set up last remained
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": "", "alle": ""})
    pc.run()
    pc.policy(listed={"lab": "", "alle": "", "chef": ""})
    st = pc.run()
    assert st["printers"] == ["Alle", "Chef", "Labor"], st["out"]
    assert not [c for c in st["calls"] if c.startswith(("remove", "rename", "pnputil"))], st["calls"]


def test_the_internet_port_is_the_last_way(tmp_path):
    pc = Pc(tmp_path)
    pc.policy(listed={"lab": ""})
    st = pc.run(T_OLD_WINDOWS="1", T_INTERNET_PORT="1")
    assert st["printers"] == ["Labor"] and "NOTE: Labor" in st["out"] and "errors: 0" in st["out"], st["out"]
    assert "direct Labor http://druck.firma.local:631/printers/lab Microsoft IPP Class Driver" in st["calls"]
    st = pc.run(T_OLD_WINDOWS="1", T_INTERNET_PORT="1")
    assert "OK: Labor" in st["out"] and not [c for c in st["calls"] if c.startswith("direct")], st["out"]
