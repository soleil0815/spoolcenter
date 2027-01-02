"""Generates PowerShell scripts that set up IPP printers on Windows clients.

Classic printer deployment via Group Policy Preferences knows no IPP
printers. These scripts close that gap:

* Main script: installs printers machine-wide. Meant as a computer startup
  script via GPO or as an Intune platform script (system context). It may run
  any number of times: existing printers stay, changed ones are renewed.
* AD groups: a printer with AD groups only goes to computers that are a member of one of them
  (nested groups count). The computer's groups are looked up live; without a domain controller
  (VPN not up yet) the last known ones are used and nothing is removed because of groups. Computers
  outside a domain (Entra ID / Intune only) get only the printers without groups - or, if chosen
  (outside_all), every printer of the script: then the deployment tool decides who gets which script.
* "-Check" shows the computer's groups and what the script would do, without changing anything.
* Default printer script: sets the default printer. On Windows this is a
  per-user setting, so use it as a user logon script.
"""

from __future__ import annotations

import re
import time

from .pshelpers import PROBE_PRINT_URL, REMOVE_PRINTER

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
  Log: %ProgramData%\\SpoolCenter\\deployment.log
  Test without changes (also as a normal user): powershell -File FILE -Check
  (a downloaded file may first need: Unblock-File FILE)""",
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
        "error": "ERROR: $($p.Name): $(Get-Problem $_)",
        "removed": "REMOVED: $OldName",
        "device_left": "NOTE: $($DevName) - Windows could not remove the device $($Left -join ', '); remove it in Device Manager (Software devices)",
        "remove_error": "ERROR removing $($OldName): $(Get-Problem $_)",
        "done": "Done, errors: $Errors",
        "comment_registry": "# The script notes its printers in the registry (one key per printer, value Entry = marker and\n"
                            "# address). Windows replaces the printer comment with data from the printer, so the comment\n"
                            "# cannot be used for this.",
        "comment_legacy": "# Otherwise Windows picks the default printer itself (\"last used\")",
        "comment_wait": "# Wait a moment in case the startup script is still installing the printer",
        "comment_cim": "# Printers are read, added and removed through their CIM classes: the printer cmdlets load a\n# generated module that PowerShell writes to its log as warnings.",
        "bad_url": "NOT POSSIBLE YET: $($p.Name) - this computer cannot use $($p.Url) ($Reason); a printer that is already there stays as it is",
        "bad_url_426": "NOT POSSIBLE YET: $($p.Name) - the server only accepts encrypted printing: create this script again",
        "bad_url_https": "  Encrypted (IPPS): the server needs a certificate this computer trusts (certificate authority by Group Policy), issued for exactly the name in the address",
        "restored": "KEPT: $($p.Name) could not be renewed and prints to its old address again",
        "too_old": "This Windows cannot set up printers by their IPP address (Windows Server 2019 and older): see the manual, Windows servers",
        "direct": "NOTE: $($p.Name) was set up over the older internet port of Windows. Windows does not offer two-sided printing there: see the manual, Windows servers",
        "unread": "NOTE: Windows did not read from $($p.Name) what it can do, two-sided printing may be missing: see the manual, troubleshooting",
        "upgraded": "SWITCHED: $($p.Name) now uses the normal way of Windows, with everything the printer can do",
        "vanished": "ERROR: $Name was set up, but Windows removed it again",
        "not_created": "Windows did not create the printer",
        "default_fail": "Could not set the default printer: $($_.Exception.Message)",
        "check": "CHECK ONLY - nothing is changed",
        "g_nodomain": "Not in a domain: all printers of this script apply (AD groups are not checked)",
        "g_nodomain_strict": "Not in a domain: only printers without AD groups apply",
        "g_live": "AD groups of this computer: $($MyGroups.Count) (from the domain controller)",
        "g_cached": "No domain controller reached: using the AD groups known since $CachedTime ($($MyGroups.Count)); nothing is removed because of groups",
        "g_unknown": "No domain controller reached and no AD groups known yet: only printers without AD groups now; nothing is removed because of groups",
        "g_unassigned": "NOT ASSIGNED: $($p.Name) (AD groups: $($p.Groups -join ', '))",
        "g_removed": "REMOVED: $($p.Name) - this computer is in none of its AD groups",
        "check_wants": "WOULD BE SET UP: $($p.Name)",
        "check_remove": "WOULD BE REMOVED: $($p.Name) - this computer is in none of its AD groups",
        "check_unlisted": "WOULD BE REMOVED: $OldName (no longer in the script)",
        "g_comment": "# AD groups of this computer account, nested ones included, read with [adsisearcher] (also allowed in\n# Constrained Language Mode). Throws if no domain controller answers.",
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
  Protokoll: %ProgramData%\\SpoolCenter\\verteilung.log
  Testen ohne Aenderungen (auch als normaler Benutzer): powershell -File DATEI -Check
  (eine heruntergeladene Datei ggf. vorher mit Unblock-File DATEI freigeben)""",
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
        "error": "FEHLER: $($p.Name): $(Get-Problem $_)",
        "removed": "ENTFERNT: $OldName",
        "device_left": "HINWEIS: $($DevName) - Windows konnte das Geraet $($Left -join ', ') nicht entfernen; im Geraete-Manager (Softwaregeraete) entfernen",
        "remove_error": "FEHLER beim Entfernen: $($OldName): $(Get-Problem $_)",
        "done": "Fertig, Fehler: $Errors",
        "comment_registry": "# Das Skript merkt sich seine Drucker in der Registry (ein Schlüssel je Drucker, Wert Entry =\n"
                            "# Kennung und Adresse). Den Kommentar des Druckers ersetzt Windows durch Angaben vom Drucker,\n"
                            "# er taugt dafür nicht.",
        "comment_legacy": "# Sonst wählt Windows den Standarddrucker selbst (\"zuletzt verwendet\")",
        "comment_wait": "# Kurz warten, falls das Startskript den Drucker gerade erst anlegt",
        "comment_cim": "# Drucker werden über ihre CIM-Klassen gelesen, angelegt und entfernt: Die Drucker-Cmdlets laden\n# ein erzeugtes Modul, das PowerShell als Warnungen protokolliert.",
        "bad_url": "NOCH NICHT MOEGLICH: $($p.Name) - dieser Rechner kann $($p.Url) nicht verwenden ($Reason); ein schon eingerichteter Drucker bleibt, wie er ist",
        "bad_url_426": "NOCH NICHT MOEGLICH: $($p.Name) - der Server nimmt nur verschluesselte Druckauftraege an: dieses Skript neu erzeugen",
        "bad_url_https": "  Verschluesselt (IPPS): Der Server braucht ein Zertifikat, dem dieser Rechner vertraut (Zertifizierungsstelle per Gruppenrichtlinie), ausgestellt auf genau den Namen in der Adresse",
        "restored": "BEHALTEN: $($p.Name) liess sich nicht erneuern und druckt wieder an die alte Adresse",
        "too_old": "Dieses Windows kann keine Drucker ueber ihre IPP-Adresse einrichten (Windows Server 2019 und aelter): siehe Handbuch, Windows-Server",
        "direct": "HINWEIS: $($p.Name) wurde ueber den aelteren Internet-Anschluss von Windows eingerichtet. Beidseitigen Druck bietet Windows dort nicht an: siehe Handbuch, Windows-Server",
        "unread": "HINWEIS: Windows hat von $($p.Name) nicht gelesen, was er kann, beidseitiger Druck fehlt vielleicht: siehe Handbuch, Fehlerbehebung",
        "upgraded": "UMGESTELLT: $($p.Name) laeuft jetzt ueber den normalen Weg von Windows, mit allem, was der Drucker kann",
        "vanished": "FEHLER: $Name wurde eingerichtet, Windows hat ihn aber wieder entfernt",
        "not_created": "Windows hat den Drucker nicht angelegt",
        "default_fail": "Standarddrucker konnte nicht gesetzt werden: $($_.Exception.Message)",
        "check": "NUR PRUEFEN - es wird nichts geaendert",
        "g_nodomain": "Nicht in einer Domaene: alle Drucker dieses Skripts gelten (AD-Gruppen werden nicht geprueft)",
        "g_nodomain_strict": "Nicht in einer Domaene: nur Drucker ohne AD-Gruppen gelten",
        "g_live": "AD-Gruppen dieses Rechners: $($MyGroups.Count) (vom Domaenencontroller)",
        "g_cached": "Kein Domaenencontroller erreichbar: nehme die AD-Gruppen vom $CachedTime ($($MyGroups.Count)); wegen Gruppen wird nichts entfernt",
        "g_unknown": "Kein Domaenencontroller erreichbar und noch keine AD-Gruppen bekannt: jetzt nur Drucker ohne AD-Gruppen; wegen Gruppen wird nichts entfernt",
        "g_unassigned": "NICHT ZUGEWIESEN: $($p.Name) (AD-Gruppen: $($p.Groups -join ', '))",
        "g_removed": "ENTFERNT: $($p.Name) - dieser Rechner ist in keiner seiner AD-Gruppen",
        "check_wants": "WUERDE EINGERICHTET: $($p.Name)",
        "check_remove": "WUERDE ENTFERNT: $($p.Name) - dieser Rechner ist in keiner seiner AD-Gruppen",
        "check_unlisted": "WUERDE ENTFERNT: $OldName (nicht mehr im Skript)",
        "g_comment": "# AD-Gruppen des Computerkontos, verschachtelte eingeschlossen, gelesen mit [adsisearcher] (auch im\n# eingeschraenkten Sprachmodus erlaubt). Wirft einen Fehler, wenn kein Domaenencontroller antwortet.",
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
                   lang: str = "en", outside_all: bool = False) -> str:
    """printers: [{"name": Windows name, "url": IPP URL, "location": ...}]"""
    t = TEXT["de" if lang == "de" else "en"]
    stamp = time.strftime("%Y-%m-%d %H:%M")
    title = safe_title(title)
    rows = []
    for p in printers:
        # Version: counts "read again" on the server (device swapped); 1 is left out, so printers set up
        # by earlier scripts keep their entry
        version = int(p.get("generation") or 1)
        groups = ", ".join(ps_quote(g) for g in p.get("groups") or [])
        rows.append("    @{ Name = %s; Url = %s; Location = %s; Version = %s; Groups = @(%s) }" % (
            ps_quote(p["name"]), ps_quote(p["url"]), ps_quote(p.get("location", "")),
            ps_quote(str(version) if version > 1 else ""), groups))
    printer_list = ",\n".join(rows)
    uses_groups = any(p.get("groups") for p in printers)
    return f"""#Requires -Version 5.1
<#
  {t["title_main"]}: {title}
  {t["created"]}: {stamp}

{t["usage_main"]}
#>

param([switch]$Check)

$ErrorActionPreference = 'Stop'
$Marker = {ps_quote(MARKER + ' ' + server_id)}
$AnyMarker = {ps_quote(MARKER + ' * | *')}
$RemoveUnlisted = ${'true' if remove_unlisted else 'false'}
$UsesGroups = ${'true' if uses_groups else 'false'}
$OutsideAll = ${'true' if outside_all else 'false'}

$Printers = @(
{printer_list}
)

$LogDir = Join-Path $env:ProgramData 'SpoolCenter'
if (-not $Check) {{ New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }}
$Log = Join-Path $LogDir '{t["log"]}'
function Write-Log([string]$Text) {{
    $Line = '{{0:yyyy-MM-dd HH:mm:ss}}  {{1}}' -f (Get-Date), $Text
    if (-not $Check) {{
        # not Add-Content: two runs writing at the same moment would shut each other out (see app/gpo.py)
        foreach ($Try in 1..10) {{
            try {{ $Line | Out-File -FilePath $Log -Append -Encoding utf8 -Width 4096; break }} catch {{ Start-Sleep -Milliseconds 200 }}
        }}
    }}
    Write-Output $Line
}}
{REMOVE_PRINTER}$TooOld = "{t["too_old"]}"
{PROBE_PRINT_URL}
# Removes a printer of this script completely (entry: "marker | address | version")
function Remove-Ours([string]$DevName, [string]$OldEntry) {{
    $Parts = "$OldEntry".Split('|')
    $OldUrl = if ($Parts.Count -gt 1) {{ $Parts[1].Trim() }} else {{ '' }}
    $Left = @(Remove-SpoolPrinter $DevName $OldUrl)
    if ($Left.Count -gt 0) {{ Write-Log "{t["device_left"]}" }}
}}

$Errors = 0
$Created = @()
Write-Log "{t["start"]}"
if ($Check) {{ Write-Log "{t["check"]}" }}

{t["g_comment"]}
function Get-ComputerGroups {{
    $Account = "$($env:COMPUTERNAME)$"
    $Me = ([adsisearcher]"(&(objectCategory=computer)(sAMAccountName=$Account))").FindOne()
    if (-not $Me) {{ throw "$Account ?" }}
    # distinguished name of the computer, escaped for the LDAP filter
    # (a server part has no "=", ADSI writes "/" inside the name as "\\/")
    $Dn = $Me.Path -replace '^LDAP://([^/=]+/)?', '' -replace '\\\\/', '/'
    $Dn = $Dn -replace '\\\\', '\\5c' -replace '\\*', '\\2a' -replace '\\(', '\\28' -replace '\\)', '\\29'
    $Names = @()
    # 1.2.840.113556.1.4.1941 = LDAP_MATCHING_RULE_IN_CHAIN: every group the computer is in, nested ones too
    foreach ($Group in ([adsisearcher]"(member:1.2.840.113556.1.4.1941:=$Dn)").FindAll()) {{
        $Names += "$($Group.GetDirectoryEntry().sAMAccountName)"
    }}
    return $Names
}}

$GroupMode = 'all'      # all: groups are not checked; live / cached / unknown: see the log lines
$MyGroups = @()
$StateKey = 'HKLM:\\SOFTWARE\\SpoolCenter'
if ($UsesGroups) {{
    $Computer = Get-CimInstance -ClassName Win32_ComputerSystem
    if (-not $Computer.PartOfDomain) {{
        if ($OutsideAll) {{
            Write-Log "{t["g_nodomain"]}"
        }} else {{
            $GroupMode = 'live'   # certainly in no AD group
            Write-Log "{t["g_nodomain_strict"]}"
        }}
    }} else {{
        try {{
            $MyGroups = @(Get-ComputerGroups)
            $GroupMode = 'live'
            if (-not $Check) {{
                if (-not (Test-Path -Path $StateKey)) {{ New-Item -Path $StateKey -Force | Out-Null }}
                New-ItemProperty -Path $StateKey -Name ComputerGroups -Value ($MyGroups -join '|') -PropertyType String -Force | Out-Null
                New-ItemProperty -Path $StateKey -Name ComputerGroupsTime -Value ('{{0:yyyy-MM-dd HH:mm}}' -f (Get-Date)) -PropertyType String -Force | Out-Null
            }}
            Write-Log "{t["g_live"]}"
        }} catch {{
            # read like the printer entries: Get-ItemProperty -Name, no error logged for a missing value
            $Saved = Get-ItemProperty -Path $StateKey -Name ComputerGroups -ErrorAction SilentlyContinue
            if ($null -ne $Saved) {{
                $MyGroups = @("$($Saved.ComputerGroups)" -split '\\|' | Where-Object {{ $_ }})
                $CachedTime = "$((Get-ItemProperty -Path $StateKey -Name ComputerGroupsTime -ErrorAction SilentlyContinue).ComputerGroupsTime)"
                $GroupMode = 'cached'
                Write-Log "{t["g_cached"]}"
            }} else {{
                $GroupMode = 'unknown'
                Write-Log "{t["g_unknown"]}"
            }}
        }}
    }}
    if ($Check) {{ foreach ($g in @($MyGroups | Sort-Object)) {{ Write-Log "  $g" }} }}
}}
function Test-Assigned($p) {{
    if ($GroupMode -eq 'all' -or $p.Groups.Count -eq 0) {{ return $true }}
    foreach ($g in $p.Groups) {{ if ($MyGroups -contains $g) {{ return $true }} }}
    return $false
}}

{t["comment_cim"]}
{t["comment_registry"]}
$Key = 'HKLM:\\SOFTWARE\\SpoolCenter\\Printers'
if (-not $Check -and -not (Test-Path -Path $Key)) {{ New-Item -Path $Key -Force | Out-Null }}
$Known = @{{}}
foreach ($Sub in @(Get-ChildItem -Path $Key -ErrorAction SilentlyContinue)) {{
    $Known[$Sub.PSChildName] = [string](Get-ItemProperty -LiteralPath $Sub.PSPath -Name Entry -ErrorAction SilentlyContinue).Entry
}}
$Installed = @(Get-CimInstance -ClassName Win32_Printer)

foreach ($p in $Printers) {{
    $Entry = "$Marker | $($p.Url)"
    if ($p.Version) {{ $Entry = "$Entry | $($p.Version)" }}
    # Also an entry with another server address is ours (public address set later, redundancy):
    # the printer is renewed with the new address instead of being skipped for ever
    $Ours = "$($Known[$p.Name])" -like $AnyMarker
    $OldUrl = ''      # set while a printer that worked is removed: its way back
    try {{
        $existing = @($Installed | Where-Object {{ $_.Name -eq $p.Name }})[0]
        if (-not (Test-Assigned $p)) {{
            # Removed because of groups only with groups fresh from the domain controller
            if ($GroupMode -eq 'live' -and $existing -and $Ours) {{
                if ($Check) {{ Write-Log "{t["check_remove"]}"; continue }}
                Remove-Ours $p.Name $Known[$p.Name]
                Remove-Item -LiteralPath (Join-Path $Key $p.Name) -Recurse
                Write-Log "{t["g_removed"]}"
            }} else {{
                Write-Log "{t["g_unassigned"]}"
            }}
            continue
        }}
        if ($Check) {{ Write-Log "{t["check_wants"]}"; continue }}
        if ($existing) {{
            if (-not $Ours) {{
                Write-Log "{t["skip"]}"
                continue
            }}
            if ($Known[$p.Name] -eq $Entry) {{
                if (Update-DirectPrinter $existing $p.Url $p.Location (Join-Path $Key $p.Name)) {{
                    $Created += $p.Name
                    Write-Log "{t["upgraded"]}"
                    if ($script:Unread) {{ Write-Log "{t["unread"]}" }}
                }} else {{
                    Write-Log "{t["ok"]}"
                }}
                continue
            }}
        }}
        $Reason = Test-PrintUrl $p.Url
        if ($Reason) {{
            $Errors++
            if ($Reason -eq '426') {{ Write-Log "{t["bad_url_426"]}" }} else {{ Write-Log "{t["bad_url"]}" }}
            if ($Reason -ne '426' -and $p.Url -like 'https:*') {{ Write-Log "{t["bad_url_https"]}" }}
            continue
        }}
        if ($existing) {{
            $Parts = "$($Known[$p.Name])".Split('|')
            if ($Parts.Count -gt 1) {{ $OldUrl = $Parts[1].Trim() }}
            Write-Log "{t["renew"]}"
            Remove-Ours $p.Name $Known[$p.Name]
            Start-Sleep -Seconds 3
        }} elseif ($Ours) {{
            Write-Log "{t["readd"]}"
        }}
        if (-not (Add-SpoolPrinter $p.Name $p.Url $p.Location)) {{ throw "{t["not_created"]}" }}
        $Sub = New-Item -Path $Key -Name $p.Name -Force
        New-ItemProperty -LiteralPath $Sub.PSPath -Name Entry -Value $Entry -PropertyType String -Force | Out-Null
        $Created += $p.Name
        Write-Log "{t["new"]}"
        if ($script:Direct) {{ Set-DirectBuild $Sub.PSPath; Write-Log "{t["direct"]}" }}
        if ($script:Unread) {{ Write-Log "{t["unread"]}" }}
    }} catch {{
        $Errors++
        Write-Log "{t["error"]}"
        if ($OldUrl) {{
            try {{ if (Add-SpoolPrinter $p.Name $OldUrl $p.Location) {{ Write-Log "{t["restored"]}" }} }} catch {{ Write-Log "{t["error"]}" }}
        }}
    }}
}}

# Said "NEW", but gone again: must not end with "errors: 0"
foreach ($Name in $Created) {{
    if (Test-Printer $Name) {{ continue }}
    $Errors++
    Write-Log "{t["vanished"]}"
}}

if ($RemoveUnlisted) {{
    $Names = @($Printers | ForEach-Object {{ $_.Name }})
    foreach ($OldName in @($Known.Keys)) {{
        if ($Names -contains $OldName -or -not ("$($Known[$OldName])" -like "$Marker | *")) {{ continue }}
        if ($Check) {{ Write-Log "{t["check_unlisted"]}"; continue }}
        try {{
            Remove-Ours $OldName $Known[$OldName]
            Remove-Item -LiteralPath (Join-Path $Key $OldName) -Recurse
            Write-Log "{t["removed"]}"
        }} catch {{
            $Errors++
            Write-Log "{t["remove_error"]}"
        }}
    }}
}}

if (-not $Check) {{ Write-Log "{t["done"]}" }}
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
