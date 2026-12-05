"""Generates PowerShell scripts that set up IPP printers on Windows clients.

Classic printer deployment via Group Policy Preferences knows no IPP
printers. These scripts close that gap:

* Main script: installs printers machine-wide. Meant as a computer startup
  script via GPO or as an Intune platform script (system context). It may run
  any number of times: existing printers stay, changed ones are renewed.
* Default printer script: sets the default printer. On Windows this is a
  per-user setting, so use it as a user logon script.
"""

from __future__ import annotations

import re
import time

MARKER = "Spool Center"

TEXT = {
    "en": {
        "title_main": "Spool Center – printer deployment",
        "title_default": "Spool Center – default printer",
        "created": "Created",
        "usage_main": """  Usage:
    * GPO: Computer Configuration > Policies > Windows Settings >
      Scripts > Startup (runs as SYSTEM at computer startup)
    * Intune: Devices > Scripts > Platform scripts, "Run this script using
      the logged on credentials" = No, "Run script in 64 bit PowerShell" = Yes

  The script needs administrator rights and may run any number of times.
  Log: %ProgramData%\\SpoolCenter\\deployment.log""",
        "usage_default": """  Use as a user logon script (GPO: User Configuration > Policies >
  Windows Settings > Scripts > Logon) or as an Intune script in user
  context. The main script must have installed the printer first.""",
        "log": "deployment.log",
        "start": "Start: $($Printers.Count) printers",
        "ok": "OK: $($p.Name) is already installed",
        "skip": "SKIPPED: $($p.Name) exists but does not belong to Spool Center",
        "renew": "RENEW: $($p.Name) (address or printer changed)",
        "readd": "MISSING: $($p.Name) was removed, installing it again",
        "new": "NEW: $($p.Name) -> $($p.Url)",
        "error": "ERROR: $($p.Name): $($_.Exception.Message)",
        "removed": "REMOVED: $OldName",
        "remove_error": "ERROR removing $($OldName): $($_.Exception.Message)",
        "done": "Done, errors: $Errors",
        "comment_registry": "# The script notes its printers in the registry (one key per printer, value Entry = marker and\n"
                            "# address). Windows replaces the printer comment with data from the printer, so the comment\n"
                            "# cannot be used for this.",
        "comment_legacy": "# Otherwise Windows picks the default printer itself (\"last used\")",
        "comment_wait": "# Wait a moment in case the startup script is still installing the printer",
        "comment_cim": "# Printers are read, added and removed through their CIM classes: the printer cmdlets load a\n# generated module that PowerShell writes to its log as warnings.",
        "not_created": "Windows did not create the printer",
        "default_fail": "Could not set the default printer: $($_.Exception.Message)",
    },
    "de": {
        "title_main": "Spool Center – Druckerverteilung",
        "title_default": "Spool Center – Standarddrucker",
        "created": "Erstellt",
        "usage_main": """  Einsatz:
    * GPO: Computerkonfiguration > Richtlinien > Windows-Einstellungen >
      Skripts > Starten (läuft als SYSTEM beim Rechnerstart)
    * Intune: Geräte > Skripts > Plattformskripts, "Skript mit den
      Anmeldeinformationen des angemeldeten Benutzers ausführen" = Nein,
      "Skript in 64-Bit-PowerShell ausführen" = Ja

  Das Skript braucht Administratorrechte und darf beliebig oft laufen.
  Protokoll: %ProgramData%\\SpoolCenter\\verteilung.log""",
        "usage_default": """  Einsatz als Benutzer-Anmeldeskript (GPO: Benutzerkonfiguration > Richtlinien >
  Windows-Einstellungen > Skripts > Anmelden) oder als Intune-Skript im
  Benutzerkontext. Der Drucker muss vorher vom Hauptskript eingerichtet sein.""",
        "log": "verteilung.log",
        "start": "Start: $($Printers.Count) Drucker",
        "ok": "OK: $($p.Name) ist schon eingerichtet",
        "skip": "UEBERSPRUNGEN: $($p.Name) gibt es schon, gehoert aber nicht zu Spool Center",
        "renew": "ERNEUERN: $($p.Name) (Adresse oder Drucker geaendert)",
        "readd": "FEHLT: $($p.Name) wurde entfernt, wird neu eingerichtet",
        "new": "NEU: $($p.Name) -> $($p.Url)",
        "error": "FEHLER: $($p.Name): $($_.Exception.Message)",
        "removed": "ENTFERNT: $OldName",
        "remove_error": "FEHLER beim Entfernen: $($OldName): $($_.Exception.Message)",
        "done": "Fertig, Fehler: $Errors",
        "comment_registry": "# Das Skript merkt sich seine Drucker in der Registry (ein Schlüssel je Drucker, Wert Entry =\n"
                            "# Kennung und Adresse). Den Kommentar des Druckers ersetzt Windows durch Angaben vom Drucker,\n"
                            "# er taugt dafür nicht.",
        "comment_legacy": "# Sonst wählt Windows den Standarddrucker selbst (\"zuletzt verwendet\")",
        "comment_wait": "# Kurz warten, falls das Startskript den Drucker gerade erst anlegt",
        "comment_cim": "# Drucker werden über ihre CIM-Klassen gelesen, angelegt und entfernt: Die Drucker-Cmdlets laden\n# ein erzeugtes Modul, das PowerShell als Warnungen protokolliert.",
        "not_created": "Windows hat den Drucker nicht angelegt",
        "default_fail": "Standarddrucker konnte nicht gesetzt werden: $($_.Exception.Message)",
    },
}


# Windows PowerShell 5.1 reads a script without BOM (copied into Notepad and saved) as Windows-1252.
# Then "ł" (UTF-8 C5 82) contains "‚", which PowerShell treats as a single quote and which would end
# the string, and "ü" becomes "Ã¼" – another printer name than with BOM. So every character outside
# ASCII is written as a [char] code: names are the same however the script was saved.
def _ps_risky(ch: str) -> bool:
    return ord(ch) > 127


def ps_quote(text: str) -> str:
    """Safe PowerShell string in single quotes (an expression in parentheses if it needs [char] codes).

    PowerShell also treats the typographic variants ‘ ’ ‚ ‛ as single quotes; like every non-ASCII
    character they never appear literally in the result.
    """
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    if not any(_ps_risky(ch) for ch in text):
        return "'" + text.replace("'", "''") + "'"
    parts, buf = ["''"], ""
    for ch in text:
        if _ps_risky(ch):
            if buf:
                parts.append("'" + buf.replace("'", "''") + "'")
                buf = ""
            units = ch.encode("utf-16-be")  # outside the BMP: two [char] (surrogate pair)
            parts += ["[char]0x%04X" % int.from_bytes(units[i:i + 2], "big") for i in range(0, len(units), 2)]
        else:
            buf += ch
    if buf:
        parts.append("'" + buf.replace("'", "''") + "'")
    return "(" + " + ".join(parts) + ")"


def safe_title(text: str) -> str:
    """Title for comment blocks: harmless characters only, so no "#>" can end
    the comment and inject code."""
    return re.sub(r"[^\w .()+&-]", "", text or "")[:80] or "Printers"


def client_url(public_host: str, port: int, queue: str, tls: bool = False) -> str:
    """The queue's address for clients; tls: encrypted (ipps) - Windows needs a certificate it trusts."""
    host = f"[{public_host}]" if ":" in public_host and not public_host.startswith("[") else public_host
    return f"{'https' if tls else 'http'}://{host}:{port}/printers/{queue}"


def machine_script(title: str, server_id: str, printers: list[dict], remove_unlisted: bool,
                   lang: str = "en") -> str:
    """printers: [{"name": Windows name, "url": IPP URL, "location": ...}]"""
    t = TEXT["de" if lang == "de" else "en"]
    stamp = time.strftime("%Y-%m-%d %H:%M")
    title = safe_title(title)
    rows = []
    for p in printers:
        # Version: counts "read again" on the server (device swapped); 1 is left out, so printers set up
        # by earlier scripts keep their entry
        version = int(p.get("generation") or 1)
        rows.append("    @{ Name = %s; Url = %s; Location = %s; Version = %s }" % (
            ps_quote(p["name"]), ps_quote(p["url"]), ps_quote(p.get("location", "")),
            ps_quote(str(version) if version > 1 else "")))
    printer_list = ",\n".join(rows)
    return f"""#Requires -Version 5.1
<#
  {t["title_main"]}: {title}
  {t["created"]}: {stamp}

{t["usage_main"]}
#>

$ErrorActionPreference = 'Stop'
$Marker = {ps_quote(MARKER + ' ' + server_id)}
$AnyMarker = {ps_quote(MARKER + ' * | *')}
$RemoveUnlisted = ${'true' if remove_unlisted else 'false'}

$Printers = @(
{printer_list}
)

$LogDir = Join-Path $env:ProgramData 'SpoolCenter'
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$Log = Join-Path $LogDir '{t["log"]}'
function Write-Log([string]$Text) {{
    $Line = '{{0:yyyy-MM-dd HH:mm:ss}}  {{1}}' -f (Get-Date), $Text
    Add-Content -Path $Log -Value $Line -Encoding UTF8
    Write-Output $Line
}}

$Errors = 0
Write-Log "{t["start"]}"

{t["comment_cim"]}
{t["comment_registry"]}
$Key = 'HKLM:\\SOFTWARE\\SpoolCenter\\Printers'
if (-not (Test-Path -Path $Key)) {{ New-Item -Path $Key -Force | Out-Null }}
$Known = @{{}}
foreach ($Sub in @(Get-ChildItem -Path $Key)) {{
    $Known[$Sub.PSChildName] = [string](Get-ItemProperty -LiteralPath $Sub.PSPath -Name Entry -ErrorAction SilentlyContinue).Entry
}}
$Installed = @(Get-CimInstance -ClassName Win32_Printer)

foreach ($p in $Printers) {{
    $Entry = "$Marker | $($p.Url)"
    if ($p.Version) {{ $Entry = "$Entry | $($p.Version)" }}
    # Also an entry with another server address is ours (public address set later, redundancy):
    # the printer is renewed with the new address instead of being skipped for ever
    $Ours = "$($Known[$p.Name])" -like $AnyMarker
    try {{
        $existing = @($Installed | Where-Object {{ $_.Name -eq $p.Name }})[0]
        if ($existing) {{
            if (-not $Ours) {{
                Write-Log "{t["skip"]}"
                continue
            }}
            if ($Known[$p.Name] -eq $Entry) {{
                Write-Log "{t["ok"]}"
                continue
            }}
            Write-Log "{t["renew"]}"
            $existing | Remove-CimInstance
        }} elseif ($Ours) {{
            Write-Log "{t["readd"]}"
        }}
        $NewPrinter = @{{ Name = $p.Name; IppURL = $p.Url }}
        if ($p.Location) {{ $NewPrinter.Location = $p.Location }}
        $null = Invoke-CimMethod -Namespace root/StandardCimv2 -ClassName MSFT_Printer -MethodName AddByAdaptivePort -Arguments $NewPrinter
        if (-not @(Get-CimInstance -ClassName Win32_Printer | Where-Object {{ $_.Name -eq $p.Name }})) {{
            throw "{t["not_created"]}"
        }}
        $Sub = New-Item -Path $Key -Name $p.Name -Force
        New-ItemProperty -LiteralPath $Sub.PSPath -Name Entry -Value $Entry -PropertyType String -Force | Out-Null
        Write-Log "{t["new"]}"
    }} catch {{
        $Errors++
        Write-Log "{t["error"]}"
    }}
}}

if ($RemoveUnlisted) {{
    $Names = @($Printers | ForEach-Object {{ $_.Name }})
    foreach ($OldName in @($Known.Keys)) {{
        if ($Names -contains $OldName -or -not ("$($Known[$OldName])" -like "$Marker | *")) {{ continue }}
        try {{
            @(Get-CimInstance -ClassName Win32_Printer | Where-Object {{ $_.Name -eq $OldName }}) | Remove-CimInstance
            Remove-Item -LiteralPath (Join-Path $Key $OldName) -Recurse
            Write-Log "{t["removed"]}"
        }} catch {{
            $Errors++
            Write-Log "{t["remove_error"]}"
        }}
    }}
}}

Write-Log "{t["done"]}"
if ($Errors -gt 0) {{ exit 1 }} else {{ exit 0 }}
"""


def default_printer_script(title: str, printer_name: str, lang: str = "en") -> str:
    t = TEXT["de" if lang == "de" else "en"]
    stamp = time.strftime("%Y-%m-%d %H:%M")
    title = safe_title(title)
    return f"""<#
  {t["title_default"]}: {title}
  {t["created"]}: {stamp}

{t["usage_default"]}
#>

$Name = {ps_quote(printer_name)}

{t["comment_legacy"]}
$Key = 'HKCU:\\Software\\Microsoft\\Windows NT\\CurrentVersion\\Windows'
Set-ItemProperty -Path $Key -Name 'LegacyDefaultPrinterMode' -Value 1 -Type DWord

{t["comment_wait"]}
$Printer = $null
for ($i = 0; $i -lt 12; $i++) {{
    $Printer = @(Get-CimInstance -ClassName Win32_Printer | Where-Object {{ $_.Name -eq $Name }})[0]
    if ($Printer) {{ break }}
    Start-Sleep -Seconds 5
}}

try {{
    if (-not $Printer) {{ throw "$Name ?" }}
    $Result = $Printer | Invoke-CimMethod -MethodName SetDefaultPrinter
    if ($Result.ReturnValue -ne 0) {{ throw "Win32_Printer.SetDefaultPrinter: $($Result.ReturnValue)" }}
}} catch {{
    Write-Warning "{t["default_fail"]}"
    exit 1
}}
"""
