"""Runs the generated Windows script in PowerShell (pwsh) against stand-ins for the printer, registry
and AD calls, and checks what it does with AD groups.

Skipped when pwsh is missing (it is on the GitHub runners); CI sets REQUIRE_PWSH=1 so a missing pwsh
fails there instead of passing silently.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from app import winscript

PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(not PWSH and os.environ.get("REQUIRE_PWSH") != "1", reason="pwsh not installed")

# Stand-ins: functions win over cmdlets in PowerShell. State (printers, registry) lives in a JSON file
# between runs, like a computer between two starts.
HARNESS = r"""
param([string]$Script, [string]$StateFile, [switch]$Check)
$ErrorActionPreference = 'Stop'
$S = Get-Content -Raw -Path $StateFile | ConvertFrom-Json -AsHashtable
$global:Printers = [System.Collections.ArrayList]@($S.printers)
$global:Reg = $S.reg
$global:Calls = [System.Collections.ArrayList]::new()
$global:Filters = [System.Collections.ArrayList]::new()

# The real AD lookup of the script against a stand-in for [adsisearcher] (T_REAL_AD=1): the computer
# account is found at $env:T_PATH, its groups are $env:T_GROUPS
class FakeEntry { [string]$sAMAccountName; FakeEntry([string]$n) { $this.sAMAccountName = $n } }
class FakeResult {
    [string]$Path; [string]$N
    FakeResult([string]$p, [string]$n) { $this.Path = $p; $this.N = $n }
    [object] GetDirectoryEntry() { return [FakeEntry]::new($this.N) }
}
class FakeSearcher {
    [string]$Filter
    FakeSearcher([string]$f) { $this.Filter = $f; $null = $global:Filters.Add($f) }
    [object] FindOne() {
        if ($env:T_OFFLINE -eq '1') { throw 'The server is not operational.' }
        return [FakeResult]::new($env:T_PATH, '')
    }
    [object[]] FindAll() {
        return @($env:T_GROUPS -split ',' | Where-Object { $_ } | ForEach-Object { [FakeResult]::new('LDAP://x', $_) })
    }
}
if ($env:T_REAL_AD -eq '1') {
    [psobject].Assembly.GetType('System.Management.Automation.TypeAccelerators')::Add('adsisearcher', [FakeSearcher])
}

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
    if ($ClassName -eq 'Win32_ComputerSystem') {
        return [pscustomobject]@{ PartOfDomain = ($env:T_DOMAIN -eq '1'); Domain = 'firma.local' }
    }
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
    if ($env:T_ADD_FAILS -and $Arguments.IppURL -like $env:T_ADD_FAILS) { throw 'The specified printer already exists.' }
    $null = $global:Printers.Add($Arguments.Name)
    Add-FakeDevices $Arguments.Name $Arguments.IppURL
}
function Rename-FakePrinter($Old, $New) {
    $global:Printers.Remove($Old); $null = $global:Printers.Add($New); $null = $global:Calls.Add("rename $Old $New")
    foreach ($d in @($global:Pnp)) { if ($d.cls -eq 'PrintQueue' -and $d.name -eq $Old) { $d.name = $New } }
}
function Start-Sleep { }
function Get-WinEvent { }
function Invoke-CimMethod {
    param($Namespace, $ClassName, $MethodName, $Arguments, $OperationTimeoutSec)
    if ($MethodName -eq 'RenamePrinter') { foreach ($o in $input) { Rename-FakePrinter $o.Name $Arguments.NewPrinterName }; return }
    if ($ClassName -ne 'MSFT_Printer') { return }
    if ($MethodName -eq 'AddByExistingPort') {
        $null = $global:Calls.Add("direct $($Arguments.Name) $($Arguments.PortName) $($Arguments.DriverName)")
        if (-not $env:T_INTERNET_PORT) { throw 'The specified port does not exist.' }
        $null = $global:Printers.Add($Arguments.Name)
        return
    }
    $null = $global:Calls.Add("add $($Arguments.Name)")
    Add-FakePrinter $Arguments
}
function Remove-CimInstance {
    foreach ($o in $input) {
        $global:Printers.Remove($o.Name); $null = $global:Calls.Add("remove $($o.Name)")
        foreach ($d in @($global:Pnp)) { if ($d.cls -eq 'PrintQueue' -and $d.name -eq $o.Name) { $global:Pnp.Remove($d) } }
    }
}
function Test-Path { param([string]$Path) $global:Reg.ContainsKey($Path) }
function New-Item {
    param([string]$Path, [string]$Name, [string]$ItemType)
    if ($ItemType) { return }
    $Full = if ($Name) { "$Path\$Name" } else { $Path }
    if (-not $global:Reg.ContainsKey($Full)) { $global:Reg[$Full] = @{} }
    [pscustomobject]@{ PSPath = $Full }
}
function New-ItemProperty {
    param([string]$Path, [string]$LiteralPath, [string]$Name, $Value)
    $P = if ($LiteralPath) { $LiteralPath } else { $Path }
    $global:Reg[$P][$Name] = "$Value"
}
function Get-ItemProperty {
    param([string]$Path, [string]$LiteralPath, [string]$Name)
    $P = if ($LiteralPath) { $LiteralPath } else { $Path }
    if (-not $global:Reg.ContainsKey($P)) { return }
    if ($Name -and -not $global:Reg[$P].ContainsKey($Name)) { return }   # missing value: nothing, like the real one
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
}

$Out = & $Script -Check:$Check
$Code = $LASTEXITCODE
@{ printers = @($global:Printers); reg = $global:Reg; pnp = @($global:Pnp); calls = @($global:Calls); out = @($Out); code = $Code;
   filters = @($global:Filters) } |
    ConvertTo-Json -Depth 5 | Set-Content -Path $StateFile
"""

STUB = """function Get-ComputerGroups {
    if ($env:T_OFFLINE -eq '1') { throw 'no domain controller' }
    return @($env:T_GROUPS -split ',' | Where-Object { $_ })
}
"""

PRINTERS = [
    {"name": "Labor", "url": "http://192.0.2.5:631/printers/labor", "groups": ["GG-Labor"]},
    {"name": "Alle", "url": "http://192.0.2.5:631/printers/alle"},
    {"name": "Verwaltung", "url": "http://192.0.2.5:631/printers/verw", "groups": ["GG-Verwaltung", "GG-Chef"]},
]


class Computer:
    def __init__(self, tmp_path, printers=PRINTERS, remove_unlisted=False, outside_all=False, real_ad=False):
        text = winscript.machine_script("Test", "192.0.2.5", printers, remove_unlisted, "en", outside_all)
        self.real_ad = real_ad
        if not real_ad:
            text, n = re.subn(r"function Get-ComputerGroups .*?\n}\n", STUB.replace("\\", "\\\\"), text, flags=re.S)
            assert n == 1
        stubbed = text
        self.script = tmp_path / "deploy.ps1"
        self.script.write_text(stubbed, encoding="utf-8-sig")
        self.harness = tmp_path / "harness.ps1"
        self.harness.write_text(HARNESS, encoding="utf-8")
        self.state_file = tmp_path / "state.json"
        self.state = {"printers": [], "reg": {}, "pnp": []}

    def run(self, domain=True, groups="", offline=False, check=False, path=""):
        self.state_file.write_text(json.dumps({"printers": self.state["printers"], "reg": self.state["reg"],
                                               "pnp": self.state["pnp"]}))
        env = dict(os.environ, T_DOMAIN="1" if domain else "0", T_GROUPS=groups, T_OFFLINE="1" if offline else "0",
                   T_REAL_AD="1" if self.real_ad else "0", T_PATH=path)
        cmd = [PWSH or "pwsh", "-NoProfile", "-NonInteractive", "-File", str(self.harness),
               "-Script", str(self.script), "-StateFile", str(self.state_file)] + (["-Check"] if check else [])
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        assert res.returncode == 0, res.stdout + res.stderr
        self.state = json.loads(self.state_file.read_text(encoding="utf-8-sig"))
        self.state["printers"] = sorted(self.state["printers"] or [])
        self.state["calls"] = self.state["calls"] or []
        self.state["out"] = "\n".join(self.state["out"] or [])
        self.state["reg"] = self.state["reg"] or {}
        self.state["pnp"] = self.state["pnp"] or []
        return self.state


def test_outside_a_domain_only_printers_for_all_unless_chosen(tmp_path):
    pc = Computer(tmp_path)
    st = pc.run(domain=False)
    assert st["printers"] == ["Alle"], st["out"]
    assert "Not in a domain: only printers without AD groups apply" in st["out"] and st["code"] == 0
    pc = Computer(tmp_path, outside_all=True)
    st = pc.run(domain=False)
    assert st["printers"] == ["Alle", "Labor", "Verwaltung"], st["out"]
    assert "all printers of this script apply" in st["out"]


def test_groups_decide_and_a_change_of_groups_moves_the_printers(tmp_path):
    pc = Computer(tmp_path)
    st = pc.run(groups="Domain Computers,gg-labor")          # any case
    assert st["printers"] == ["Alle", "Labor"], st["out"]
    assert "NOT ASSIGNED: Verwaltung (AD groups: GG-Verwaltung, GG-Chef)" in st["out"]
    assert st["reg"]["HKLM:\\SOFTWARE\\SpoolCenter"]["ComputerGroups"] == "Domain Computers|gg-labor"
    st = pc.run(groups="GG-Chef")                             # moved to another group
    assert st["printers"] == ["Alle", "Verwaltung"], st["out"]
    assert "remove Labor" in st["calls"] and "REMOVED: Labor" in st["out"]
    assert "HKLM:\\SOFTWARE\\SpoolCenter\\Printers\\Labor" not in st["reg"]


def test_without_domain_controller_the_last_known_groups_count_and_nothing_is_removed(tmp_path):
    pc = Computer(tmp_path)
    pc.run(groups="GG-Labor")
    pc.state["reg"]["HKLM:\\SOFTWARE\\SpoolCenter"]["ComputerGroups"] = "GG-Verwaltung"  # changed meanwhile
    st = pc.run(offline=True)
    assert st["printers"] == ["Alle", "Labor", "Verwaltung"], st["out"]   # Labor stays although not assigned
    assert not [c for c in st["calls"] if c.startswith("remove")]
    assert "No domain controller reached: using the AD groups" in st["out"]


def test_without_domain_controller_and_without_known_groups_only_printers_for_all(tmp_path):
    pc = Computer(tmp_path)
    st = pc.run(offline=True)
    assert st["printers"] == ["Alle"], st["out"]
    assert "no AD groups known yet" in st["out"]
    assert "HKLM:\\SOFTWARE\\SpoolCenter" not in st["reg"] or \
        "ComputerGroups" not in st["reg"]["HKLM:\\SOFTWARE\\SpoolCenter"]


def test_printers_of_others_are_never_removed_because_of_groups(tmp_path):
    pc = Computer(tmp_path)
    pc.state["printers"] = ["Labor"]            # installed by hand, not by the script
    st = pc.run(groups="GG-Chef")
    assert "Labor" in st["printers"] and not [c for c in st["calls"] if c == "remove Labor"], st["out"]


def test_check_shows_what_would_happen_and_changes_nothing(tmp_path):
    pc = Computer(tmp_path, remove_unlisted=True)
    pc.run(groups="GG-Labor")
    before = json.dumps(pc.state["reg"], sort_keys=True)
    st = pc.run(groups="GG-Chef", check=True)
    assert st["calls"] == [], st["out"]
    assert json.dumps(st["reg"], sort_keys=True) == before
    assert "CHECK ONLY" in st["out"] and "  GG-Chef" in st["out"]
    assert "WOULD BE REMOVED: Labor" in st["out"] and "WOULD BE SET UP: Verwaltung" in st["out"]


def test_a_script_without_groups_does_not_ask_the_domain(tmp_path):
    pc = Computer(tmp_path, printers=[{"name": "Alle", "url": "http://192.0.2.5:631/printers/alle"}])
    st = pc.run(offline=True)
    assert st["printers"] == ["Alle"] and "domain controller" not in st["out"], st["out"]


def test_the_real_lookup_asks_for_nested_groups_of_the_computer_account(tmp_path):
    pc = Computer(tmp_path, real_ad=True)
    st = pc.run(groups="GG-Labor,Alle Drucker",
                path="LDAP://dc1.firma.local/CN=PC\\/01,OU=Rechner (Test),DC=firma,DC=local")
    assert st["printers"] == ["Alle", "Labor"], st["out"]
    filters = st["filters"]
    assert filters[0].startswith("(&(objectCategory=computer)(sAMAccountName=") and filters[0].endswith("$))")
    # server part gone, "\\/" back to "/", brackets escaped for the filter; matching rule in chain = nesting
    assert filters[1] == "(member:1.2.840.113556.1.4.1941:=CN=PC/01,OU=Rechner \\28Test\\29,DC=firma,DC=local)"
    st = pc.run(offline=True)        # no domain controller: the groups from the run before
    assert st["printers"] == ["Alle", "Labor"] and "using the AD groups" in st["out"], st["out"]



def test_removing_a_printer_also_removes_its_ipp_device(tmp_path):
    pc = Computer(tmp_path)
    pc.run(groups="GG-Labor")
    assert sorted(d["name"] for d in pc.state["pnp"] if d["cls"] == "SoftwareDevice") == ["Alle @ PS", "Labor @ PS"]
    st = pc.run(groups="")
    assert st["printers"] == ["Alle"], st["out"]
    assert sorted(d["name"] for d in st["pnp"]) == ["Alle", "Alle @ PS"], st["pnp"]
