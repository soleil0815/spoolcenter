"""Printer deployment by Group Policy: an ADMX template and a fixed agent script.

The administrative template (ADMX + ADML) is imported into the domain once. A Group Policy then says
which Spool Center server and which printers – optionally with AD groups – a computer gets. The agent
script is the same for every installation and holds no printers and no server address: once stored
as a computer startup script, nothing has to be downloaded again when printers change.

What the agent does (as SYSTEM):
* the startup script copies it to %ProgramFiles%\\Spool Center (only administrators may write there)
  and registers two scheduled tasks: as SYSTEM at start-up and every N minutes (policy "Interval"),
  and – for the default printer of the user part – at every sign-in in the user's context;
* it reads the policy (HKLM\\SOFTWARE\\Policies\\SpoolCenter), the list of printers (queue → AD groups;
  a list that adds up over several GPOs) and, from Spool Center, the shared printers with display
  name, location, version and AD groups (GET /deploy/printers.json, read-only, no sign-in);
* AD groups: those in the policy; if empty, those set in Spool Center; if both are empty, every
  computer the GPO applies to. The computer's groups are read like in the generated scripts
  ([adsisearcher], nested groups, cached for times without a domain controller);
* it sets up what is assigned and removes what it set up itself and is no longer assigned. Without a
  policy (GPO removed) it removes its printers. Without a domain controller nothing is removed because
  of groups; without an answer from Spool Center, printers are neither set up nor removed because of
  what the server says.
"""

from __future__ import annotations

import io
import zipfile

from .pshelpers import PROBE_PRINT_URL, REMOVE_PRINTER
AGENT_VERSION = 7
NAMESPACE = "SpoolCenter.Policies.SpoolCenter"

TEXT = {
    "en": {
        "title": "Spool Center – printer deployment by Group Policy (agent)",
        "usage": """  Set up once:
    1. Copy SpoolCenter.admx and the ADML files into the central store of the domain
       (\\\\DOMAIN\\SYSVOL\\DOMAIN\\Policies\\PolicyDefinitions).
    2. GPO: Computer Configuration > Policies > Windows Settings > Scripts > Startup,
       tab "PowerShell Scripts": this file. It copies itself to %ProgramFiles%\\Spool Center
       and runs from there at start-up and every few minutes as SYSTEM.
    3. Same GPO or another one: Computer Configuration > Policies > Administrative Templates >
       Spool Center: server, printers (queue name, AD groups).
  Nothing in this file has to be changed; when printers change, only the policy changes.
  Log: %SystemRoot%\\Logs\\SpoolCenter\\agent.log
  Test without changes: powershell -File FILE -Check   ·   remove everything: -Uninstall""",
        "log": "agent.log",
        "start": "Start (agent version {ver}, Windows $Windows)",
        "check": "CHECK ONLY - nothing is changed",
        "installed": "Agent stored in $InstallDir, scheduled tasks set up (every $Interval minutes)",
        "task_error": "ERROR setting up the scheduled tasks: $($_.Exception.Message)",
        "no_policy": "No Spool Center policy for this computer",
        "server": "Server: $Server, printers in the policy: $($Listed.Count), assignment from Spool Center: $AllShared",
        "list_ignored": "NOTE: assignment from Spool Center is switched on - the list in the setting 'Printers' ($($Listed.Count) entries) is not used",
        "info_live": "Printers on the server: $($Info.Count)",
        "info_cached": "Spool Center not reachable ($InfoError): using the list from $InfoTime",
        "info_none": "Spool Center not reachable ($InfoError) and no list known yet: nothing is set up or removed for now",
        "newer_agent": "NOTE: Spool Center offers a newer agent (version $($Answer.agent_version)) - download it under Deployment",
        "g_live": "AD groups of this computer: $($MyGroups.Count) (from the domain controller)",
        "g_cached": "No domain controller reached: using the AD groups known since $CachedTime ($($MyGroups.Count)); nothing is removed because of groups",
        "g_unknown": "No domain controller reached and no AD groups known yet: only printers without AD groups now; nothing is removed because of groups",
        "not_on_server": "NOT ON THE SERVER: $Queue (not there or not shared)",
        "unassigned": "NOT ASSIGNED: $Queue (AD groups: $($Groups -join ', '))",
        "ok": "OK: $Name",
        "new": "NEW: $Name -> $Url",
        "renew": "RENEW: $Name (address or printer changed)",
        "readd": "MISSING: $Name was removed, setting it up again",
        "adopt": "TAKEN OVER: $Name (was set up by a Spool Center script)",
        "skip": "SKIPPED: $Name exists but does not belong to Spool Center",
        "removed": "REMOVED: $OldName ($Why)",
        "device_left": "NOTE: $($DevName) - Windows could not remove the device $($Left -join ', '); remove it in Device Manager (Software devices)",
        "why_policy": "no longer in the policy",
        "why_groups": "this computer is in none of its AD groups",
        "why_server": "no longer on the server",
        "why_renamed": "renamed on the server",
        "duplicate": "SKIPPED: $Queue - another queue already has the display name $Name",
        "would_set_up": "WOULD BE SET UP: $Name",
        "would_remove": "WOULD BE REMOVED: $OldName ($Why)",
        "error": "ERROR: $($Name): $(Get-Problem $_)",
        "remove_error": "ERROR removing $($OldName): $(Get-Problem $_)",
        "bad_url": "NOT POSSIBLE YET: $Name - this computer cannot use $Url ($Reason); a printer that is already there stays as it is",
        "bad_url_426": "NOT POSSIBLE YET: $Name - the server only accepts encrypted printing: switch on 'Encrypted (IPPS)' in the policy",
        "bad_url_https": "  Encrypted (IPPS): the server needs a certificate this computer trusts (certificate authority by Group Policy), issued for exactly the name in the address",
        "restored": "KEPT: $Name could not be renewed and prints to its old address again",
        "only_encrypted": "Spool Center only accepts encrypted printing: using https://",
        "later": "WAITING: $Name - renewing it did not work today, next attempt tomorrow",
        "too_old": "This Windows cannot set up printers by their IPP address (Windows Server 2019 and older): see the manual, Windows servers",
        "direct": "NOTE: $Name was set up over the older internet port of Windows. Windows does not offer two-sided printing there: see the manual, Windows servers",
        "unread": "NOTE: Windows did not read from $Name what it can do, two-sided printing may be missing: see the manual, troubleshooting",
        "upgraded": "SWITCHED: $Name now uses the normal way of Windows, with everything the printer can do",
        "vanished": "ERROR: $Name was set up, but Windows removed it again",
        "waiting": "Another run of the agent is active or broke off: waiting, ten minutes at most",
        "not_created": "Windows did not create the printer",
        "done": "Done, errors: $Errors",
        "default_set": "Default printer: $Name",
        "default_missing": "Default printer $Queue is not set up on this computer",
        "uninstalled": "Removed: printers of the agent, scheduled tasks, $InstallDir",
        "not_admin": "Please run as administrator (or as SYSTEM).",
    },
    "de": {
        "title": "Spool Center – Druckerverteilung per Gruppenrichtlinie (Agent)",
        "usage": """  Einmal einrichten:
    1. SpoolCenter.admx und die ADML-Dateien in den zentralen Speicher der Domaene kopieren
       (\\\\DOMAENE\\SYSVOL\\DOMAENE\\Policies\\PolicyDefinitions).
    2. GPO: Computerkonfiguration > Richtlinien > Windows-Einstellungen > Skripts > Starten,
       Reiter "PowerShell-Skripts": diese Datei. Sie kopiert sich nach %ProgramFiles%\\Spool Center
       und laeuft von dort beim Start und alle paar Minuten als SYSTEM.
    3. Dieselbe oder eine andere GPO: Computerkonfiguration > Richtlinien > Administrative Vorlagen >
       Spool Center: Server, Drucker (Warteschlange, AD-Gruppen).
  An dieser Datei muss nichts geaendert werden; aendern sich Drucker, aendert sich nur die Richtlinie.
  Protokoll: %SystemRoot%\\Logs\\SpoolCenter\\agent.log
  Testen ohne Aenderungen: powershell -File DATEI -Check   ·   alles entfernen: -Uninstall""",
        "log": "agent.log",
        "start": "Start (Agent-Version {ver}, Windows $Windows)",
        "check": "NUR PRUEFEN - es wird nichts geaendert",
        "installed": "Agent in $InstallDir abgelegt, geplante Aufgaben eingerichtet (alle $Interval Minuten)",
        "task_error": "FEHLER beim Einrichten der geplanten Aufgaben: $($_.Exception.Message)",
        "no_policy": "Keine Spool-Center-Richtlinie fuer diesen Rechner",
        "server": "Server: $Server, Drucker in der Richtlinie: $($Listed.Count), Zuordnung aus Spool Center: $AllShared",
        "list_ignored": "HINWEIS: Zuordnung aus Spool Center ist eingeschaltet - die Liste in der Einstellung 'Drucker' ($($Listed.Count) Eintraege) wird nicht verwendet",
        "info_live": "Drucker auf dem Server: $($Info.Count)",
        "info_cached": "Spool Center nicht erreichbar ($InfoError): nehme die Liste vom $InfoTime",
        "info_none": "Spool Center nicht erreichbar ($InfoError) und noch keine Liste bekannt: vorerst wird nichts eingerichtet oder entfernt",
        "newer_agent": "HINWEIS: Spool Center bietet einen neueren Agenten an (Version $($Answer.agent_version)) - unter Verteilung herunterladen",
        "g_live": "AD-Gruppen dieses Rechners: $($MyGroups.Count) (vom Domaenencontroller)",
        "g_cached": "Kein Domaenencontroller erreichbar: nehme die AD-Gruppen vom $CachedTime ($($MyGroups.Count)); wegen Gruppen wird nichts entfernt",
        "g_unknown": "Kein Domaenencontroller erreichbar und noch keine AD-Gruppen bekannt: jetzt nur Drucker ohne AD-Gruppen; wegen Gruppen wird nichts entfernt",
        "not_on_server": "NICHT AUF DEM SERVER: $Queue (nicht vorhanden oder nicht freigegeben)",
        "unassigned": "NICHT ZUGEWIESEN: $Queue (AD-Gruppen: $($Groups -join ', '))",
        "ok": "OK: $Name",
        "new": "NEU: $Name -> $Url",
        "renew": "ERNEUERN: $Name (Adresse oder Drucker geaendert)",
        "readd": "FEHLT: $Name wurde entfernt, wird neu eingerichtet",
        "adopt": "UEBERNOMMEN: $Name (war von einem Spool-Center-Skript eingerichtet)",
        "skip": "UEBERSPRUNGEN: $Name gibt es schon, gehoert aber nicht zu Spool Center",
        "removed": "ENTFERNT: $OldName ($Why)",
        "device_left": "HINWEIS: $($DevName) - Windows konnte das Geraet $($Left -join ', ') nicht entfernen; im Geraete-Manager (Softwaregeraete) entfernen",
        "why_policy": "nicht mehr in der Richtlinie",
        "why_groups": "dieser Rechner ist in keiner seiner AD-Gruppen",
        "why_server": "nicht mehr auf dem Server",
        "why_renamed": "auf dem Server umbenannt",
        "duplicate": "UEBERSPRUNGEN: $Queue - eine andere Warteschlange hat schon den Anzeigenamen $Name",
        "would_set_up": "WUERDE EINGERICHTET: $Name",
        "would_remove": "WUERDE ENTFERNT: $OldName ($Why)",
        "error": "FEHLER: $($Name): $(Get-Problem $_)",
        "remove_error": "FEHLER beim Entfernen von $($OldName): $(Get-Problem $_)",
        "bad_url": "NOCH NICHT MOEGLICH: $Name - dieser Rechner kann $Url nicht verwenden ($Reason); ein schon eingerichteter Drucker bleibt, wie er ist",
        "bad_url_426": "NOCH NICHT MOEGLICH: $Name - der Server nimmt nur verschluesselte Druckauftraege an: 'Verschluesselt (IPPS)' in der Richtlinie einschalten",
        "bad_url_https": "  Verschluesselt (IPPS): Der Server braucht ein Zertifikat, dem dieser Rechner vertraut (Zertifizierungsstelle per Gruppenrichtlinie), ausgestellt auf genau den Namen in der Adresse",
        "restored": "BEHALTEN: $Name liess sich nicht erneuern und druckt wieder an die alte Adresse",
        "only_encrypted": "Spool Center nimmt nur verschluesselte Druckauftraege an: nehme https://",
        "later": "WARTET: $Name - das Erneuern hat heute nicht geklappt, naechster Versuch morgen",
        "too_old": "Dieses Windows kann keine Drucker ueber ihre IPP-Adresse einrichten (Windows Server 2019 und aelter): siehe Handbuch, Windows-Server",
        "direct": "HINWEIS: $Name wurde ueber den aelteren Internet-Anschluss von Windows eingerichtet. Beidseitigen Druck bietet Windows dort nicht an: siehe Handbuch, Windows-Server",
        "unread": "HINWEIS: Windows hat von $Name nicht gelesen, was er kann, beidseitiger Druck fehlt vielleicht: siehe Handbuch, Fehlerbehebung",
        "upgraded": "UMGESTELLT: $Name laeuft jetzt ueber den normalen Weg von Windows, mit allem, was der Drucker kann",
        "vanished": "FEHLER: $Name wurde eingerichtet, Windows hat ihn aber wieder entfernt",
        "waiting": "Ein anderer Lauf des Agenten ist aktiv oder wurde abgebrochen: warte hoechstens zehn Minuten",
        "not_created": "Windows hat den Drucker nicht angelegt",
        "done": "Fertig, Fehler: $Errors",
        "default_set": "Standarddrucker: $Name",
        "default_missing": "Standarddrucker $Queue ist auf diesem Rechner nicht eingerichtet",
        "uninstalled": "Entfernt: Drucker des Agenten, geplante Aufgaben, $InstallDir",
        "not_admin": "Bitte als Administrator (oder als SYSTEM) starten.",
    },
}


def agent_script(lang: str = "en") -> str:
    t = TEXT["de" if lang == "de" else "en"]
    return f"""#Requires -Version 5.1
<#
  {t["title"]}

{t["usage"]}
#>

param([switch]$Check, [switch]$UserDefault, [switch]$Uninstall)

$ErrorActionPreference = 'Stop'
$AgentVersion = {AGENT_VERSION}
$InstallDir = Join-Path $env:ProgramFiles 'Spool Center'
$InstalledAgent = Join-Path $InstallDir 'agent.ps1'
$PolicyKey = 'HKLM:\\SOFTWARE\\Policies\\SpoolCenter'
$UserPolicyKey = 'HKCU:\\SOFTWARE\\Policies\\SpoolCenter'
$StateKey = 'HKLM:\\SOFTWARE\\SpoolCenter\\Agent'
$Key = 'HKLM:\\SOFTWARE\\SpoolCenter\\Agent\\Printers'
$ScriptKey = 'HKLM:\\SOFTWARE\\SpoolCenter\\Printers'
$TaskFolder = '\\Spool Center\\'

# Logs where only administrators may write (not under ProgramData, where users can create files)
$LogDir = Join-Path $env:SystemRoot 'Logs\\SpoolCenter'
$Log = Join-Path $LogDir '{t["log"]}'
function Write-Log([string]$Text) {{
    $Line = '{{0:yyyy-MM-dd HH:mm:ss}}  {{1}}' -f (Get-Date), $Text
    if (-not $Check -and -not $UserDefault) {{
        # a second run may be writing just now; the log is no reason to stop. Not Add-Content: if two runs write at
        # the same moment, both keep the file open and shut each other out until they end
        foreach ($Try in 1..10) {{
            try {{ $Line | Out-File -FilePath $Log -Append -Encoding utf8 -Width 4096; break }} catch {{ Start-Sleep -Milliseconds 200 }}
        }}
    }}
    Write-Output $Line
}}

# A value of a policy or of the state: Get-ItemProperty -Name, no error logged for a missing value
function Get-Value([string]$Path, [string]$Name) {{
    $Item = Get-ItemProperty -Path $Path -Name $Name -ErrorAction SilentlyContinue
    if ($null -eq $Item) {{ return $null }}
    return ($Item | Select-Object -ExpandProperty $Name)
}}
{REMOVE_PRINTER}$TooOld = "{t["too_old"]}"
{PROBE_PRINT_URL}
# Removes a printer of this agent completely and logs Windows devices that could not be removed
function Remove-Managed([string]$DevName, [string]$OldEntry) {{
    $OldUrl = "$OldEntry".Split('|')[0].Trim()
    $Left = @(Remove-SpoolPrinter $DevName $OldUrl)
    if ($Left.Count -gt 0) {{ Write-Log "{t["device_left"]}" }}
}}

# --- default printer (user part, runs at sign-in in the user's context) ---------------------------
if ($UserDefault) {{
    $Queue = "$(Get-Value $UserPolicyKey 'DefaultPrinter')".Trim()
    if (-not $Queue) {{ exit 0 }}
    $Name = $null
    for ($i = 0; $i -lt 12 -and -not $Name; $i++) {{
        foreach ($Sub in @(Get-ChildItem -Path $Key -ErrorAction SilentlyContinue)) {{
            if ("$(Get-Value $Sub.PSPath 'Queue')" -eq $Queue) {{ $Name = $Sub.PSChildName }}
        }}
        if (-not $Name) {{ Start-Sleep -Seconds 5 }}
    }}
    if (-not $Name) {{ Write-Output "{t["default_missing"]}"; exit 0 }}
    Set-ItemProperty -Path 'HKCU:\\Software\\Microsoft\\Windows NT\\CurrentVersion\\Windows' -Name 'LegacyDefaultPrinterMode' -Value 1 -Type DWord
    $Printer = @(Get-CimInstance -ClassName Win32_Printer | Where-Object {{ $_.Name -eq $Name }})[0]
    if ($Printer) {{ $null = $Printer | Invoke-CimMethod -MethodName SetDefaultPrinter; Write-Output "{t["default_set"]}" }}
    exit 0
}}

if (-not $Check) {{ New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }}
$Errors = 0
$Windows = "$(@(Get-CimInstance -ClassName Win32_OperatingSystem)[0].Version)"
Write-Log "{t["start"].format(ver=AGENT_VERSION)}"
if ($Check) {{ Write-Log "{t["check"]}" }}

# --- scheduled tasks ----------------------------------------------------------------------------------
function Register-Tasks([int]$Minutes) {{
    $ErrorActionPreference = 'Continue'      # an error message of schtasks is reported below, see Read-PolicyList
    $Ps = Join-Path $env:SystemRoot 'System32\\WindowsPowerShell\\v1.0\\powershell.exe'
    $Common = '<Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><StartWhenAvailable>true</StartWhenAvailable><ExecutionTimeLimit>PT15M</ExecutionTimeLimit><Enabled>true</Enabled></Settings>'
    $TaskArgs = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File &quot;$InstalledAgent&quot;"
    $System = '<?xml version="1.0" encoding="UTF-16"?><Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">' +
        '<Triggers><BootTrigger><Delay>PT1M</Delay><Enabled>true</Enabled></BootTrigger>' +
        "<TimeTrigger><StartBoundary>2000-01-01T00:00:00</StartBoundary><Repetition><Interval>PT$($Minutes)M</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition><Enabled>true</Enabled></TimeTrigger></Triggers>" +
        '<Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>' +
        $Common + "<Actions Context=`"Author`"><Exec><Command>$Ps</Command><Arguments>$TaskArgs</Arguments></Exec></Actions></Task>"
    $User = '<?xml version="1.0" encoding="UTF-16"?><Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">' +
        '<Triggers><LogonTrigger><Delay>PT30S</Delay><Enabled>true</Enabled></LogonTrigger></Triggers>' +
        '<Principals><Principal id="Users"><GroupId>S-1-5-32-545</GroupId><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>' +
        $Common + "<Actions Context=`"Users`"><Exec><Command>$Ps</Command><Arguments>$TaskArgs -UserDefault</Arguments></Exec></Actions></Task>"
    foreach ($Task in @(@{{ Name = 'Printers'; Xml = $System }}, @{{ Name = 'Default printer'; Xml = $User }})) {{
        $File = Join-Path $InstallDir "task-$($Task.Name -replace ' ', '-').xml"
        Set-Content -Path $File -Value $Task.Xml -Encoding Unicode
        $Out = & schtasks.exe /Create /TN "$TaskFolder$($Task.Name)" /XML $File /F 2>&1
        if ($LASTEXITCODE -ne 0) {{ throw "schtasks: $Out" }}
        Remove-Item -LiteralPath $File -Force
    }}
}}

function Start-DefaultTask {{
    $ErrorActionPreference = 'Continue'      # nobody signed in is no reason to stop
    $null = & schtasks.exe /Run /TN "$($TaskFolder)Default printer" 2>&1
}}

function Remove-Tasks {{
    $ErrorActionPreference = 'Continue'
    foreach ($Name in @('Printers', 'Default printer')) {{ $null = & schtasks.exe /Delete /TN "$TaskFolder$Name" /F 2>&1 }}
}}

# --- policy -------------------------------------------------------------------------------------------
# The list of printers (queue name -> AD groups) is read with reg.exe: value names of a key without
# .NET tricks, also in Constrained Language Mode
function Read-PolicyList {{
    $Out = @{{}}
    # a program that writes an error ends the script in Windows PowerShell 5.1, even with 2>$null
    $ErrorActionPreference = 'Continue'
    if (-not (Test-Path -Path 'HKLM:\\SOFTWARE\\Policies\\SpoolCenter\\Printers')) {{ return $Out }}
    $Lines = & reg.exe query 'HKLM\\SOFTWARE\\Policies\\SpoolCenter\\Printers' 2>$null
    if ($LASTEXITCODE -ne 0) {{ return $Out }}
    foreach ($Line in @($Lines)) {{
        if ("$Line" -match '^\\s{{4}}([A-Za-z0-9][A-Za-z0-9_.-]{{0,62}})\\s{{4}}REG_(?:EXPAND_)?SZ(?:\\s{{4}}(.*))?$') {{
            $Out[$Matches[1]] = "$($Matches[2])".Trim()
        }}
    }}
    return $Out
}}

function Split-Groups([string]$Text) {{
    return @("$Text" -split '[,;]' | ForEach-Object {{ $_.Trim() }} | Where-Object {{ $_ }})
}}

# --- AD groups of this computer account (nested ones included), like the generated scripts ------------
function Get-ComputerGroups {{
    $Account = "$($env:COMPUTERNAME)$"
    $Me = ([adsisearcher]"(&(objectCategory=computer)(sAMAccountName=$Account))").FindOne()
    if (-not $Me) {{ throw "$Account ?" }}
    $Dn = $Me.Path -replace '^LDAP://([^/=]+/)?', '' -replace '\\\\/', '/'
    $Dn = $Dn -replace '\\\\', '\\5c' -replace '\\*', '\\2a' -replace '\\(', '\\28' -replace '\\)', '\\29'
    $Names = @()
    foreach ($Group in ([adsisearcher]"(member:1.2.840.113556.1.4.1941:=$Dn)").FindAll()) {{
        $Names += "$($Group.GetDirectoryEntry().sAMAccountName)"
    }}
    return $Names
}}

# --- printers on the server -------------------------------------------------------------------------
function Get-ServerPrinters([string]$Url) {{
    return Invoke-RestMethod -Uri $Url -UseBasicParsing -TimeoutSec 15
}}

# --- uninstall ----------------------------------------------------------------------------------------
if ($Uninstall) {{
    foreach ($Sub in @(Get-ChildItem -Path $Key -ErrorAction SilentlyContinue)) {{
        $OldName = $Sub.PSChildName
        Remove-Managed $OldName "$(Get-Value $Sub.PSPath 'Entry')"
        Remove-Item -LiteralPath $Sub.PSPath -Recurse
        $Why = 'uninstall'
        Write-Log "{t["removed"]}"
    }}
    Remove-Tasks
    Remove-Item -LiteralPath $StateKey -Recurse -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $InstallDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Log "{t["uninstalled"]}"
    exit 0
}}

# --- install (when started from the startup script, not from its own copy) ----------------------------
$Interval = [int]("0$(Get-Value $PolicyKey 'Interval')")
if ($Interval -lt 5 -or $Interval -gt 1440) {{ $Interval = 30 }}
$Self = $MyInvocation.MyCommand.Path
if (-not $Check) {{
    try {{
        $FromCopy = $Self -and ((Resolve-Path -LiteralPath $Self).Path -eq $InstalledAgent)
        $Changed = $false
        if (-not $FromCopy -and $Self) {{
            New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
            if (-not (Test-Path -LiteralPath $InstalledAgent) -or
                (Get-FileHash -LiteralPath $Self).Hash -ne (Get-FileHash -LiteralPath $InstalledAgent).Hash) {{
                Copy-Item -LiteralPath $Self -Destination $InstalledAgent -Force
                $Changed = $true
            }}
        }}
        if ($Changed -or "$(Get-Value $StateKey 'TaskInterval')" -ne "$Interval") {{
            if (Test-Path -LiteralPath $InstalledAgent) {{
                Register-Tasks $Interval
                if (-not (Test-Path -Path $StateKey)) {{ New-Item -Path $StateKey -Force | Out-Null }}
                New-ItemProperty -Path $StateKey -Name TaskInterval -Value "$Interval" -PropertyType String -Force | Out-Null
                Write-Log "{t["installed"]}"
            }}
        }}
    }} catch {{
        $Errors++
        Write-Log "{t["task_error"]}"
    }}
}}

# --- what this computer should have -------------------------------------------------------------------
if (-not (Test-Path -Path $Key) -and -not $Check) {{ New-Item -Path $Key -Force | Out-Null }}
# Only one run at a time: the scheduled task and a run started by Group Policy can meet, and both would add
# and remove the same printers. The second one waits; a run that broke off counts for ten minutes at most.
if (-not $Check) {{
    foreach ($Try in 1..120) {{
        $Since = "$(Get-Value $StateKey 'Running')"
        if (-not $Since -or $Since -lt ('{{0:yyyy-MM-dd HH:mm:ss}}' -f (Get-Date).AddMinutes(-10))) {{ break }}
        if ($Try -eq 1) {{ Write-Log "{t["waiting"]}" }}
        Start-Sleep -Seconds 5
    }}
    if (-not (Test-Path -Path $StateKey)) {{ New-Item -Path $StateKey -Force | Out-Null }}
    New-ItemProperty -Path $StateKey -Name Running -Value ('{{0:yyyy-MM-dd HH:mm:ss}}' -f (Get-Date)) -PropertyType String -Force | Out-Null
}}

$Managed = @{{}}
foreach ($Sub in @(Get-ChildItem -Path $Key -ErrorAction SilentlyContinue)) {{
    $Managed[$Sub.PSChildName] = @{{ Entry = "$(Get-Value $Sub.PSPath 'Entry')"; Queue = "$(Get-Value $Sub.PSPath 'Queue')" }}
}}
$Server = "$(Get-Value $PolicyKey 'Server')".Trim()
$Listed = Read-PolicyList
$AllShared = "$(Get-Value $PolicyKey 'AllShared')" -eq '1'
$Wanted = @{{}}             # Windows name -> @{{ Queue; Url; Entry; Location }}
$Keep = @{{}}               # Windows names that must not be removed in this run
$Reliable = @{{ Server = $false; Groups = $false }}

if (-not $Server) {{
    Write-Log "{t["no_policy"]}"
}} else {{
    $Port = [int]("0$(Get-Value $PolicyKey 'PrintPort')")
    if ($Port -lt 1 -or $Port -gt 65535) {{ $Port = 631 }}
    $Scheme = if ("$(Get-Value $PolicyKey 'Encrypted')" -eq '1') {{ 'https' }} else {{ 'http' }}
    $HostPart = if ($Server.Contains(':') -and -not $Server.StartsWith('[')) {{ "[$Server]" }} else {{ $Server }}
    $InfoUrl = "$(Get-Value $PolicyKey 'InfoUrl')".Trim()
    if (-not $InfoUrl) {{ $InfoUrl = "http://$($HostPart):8631/deploy/printers.json" }}
    Write-Log "{t["server"]}"

    # Printers on the server (display name, location, version, AD groups); kept for times without it
    $Cache = Join-Path $InstallDir 'printers.json'
    $Info = @{{}}
    $Answer = $null
    try {{
        $Answer = Get-ServerPrinters $InfoUrl
        if ("$($Answer.format)" -ne 'spoolcenter-printers') {{ throw 'format' }}
        $Reliable.Server = $true
        if (-not $Check -and (Test-Path -LiteralPath $InstallDir)) {{
            ConvertTo-Json -InputObject $Answer -Depth 5 | Set-Content -Path $Cache -Encoding UTF8
        }}
    }} catch {{
        $InfoError = "$($_.Exception.Message)"
        if (Test-Path -LiteralPath $Cache) {{
            $Answer = Get-Content -Raw -Path $Cache -Encoding UTF8 | ConvertFrom-Json
            $InfoTime = '{{0:yyyy-MM-dd HH:mm}}' -f (Get-Item -LiteralPath $Cache).LastWriteTime
            Write-Log "{t["info_cached"]}"
        }} else {{
            Write-Log "{t["info_none"]}"
        }}
    }}
    if ($Answer) {{
        foreach ($P in @($Answer.printers)) {{
            if ("$($P.queue)" -match '^[A-Za-z0-9][A-Za-z0-9_.-]{{0,62}}$') {{ $Info["$($P.queue)"] = $P }}
        }}
        if ($Reliable.Server) {{ Write-Log "{t["info_live"]}" }}
        if ("$($Answer.encrypted_only)" -eq 'True' -and $Scheme -ne 'https') {{
            $Scheme = 'https'
            Write-Log "{t["only_encrypted"]}"
        }}
        if ([int]("0$($Answer.agent_version)") -gt $AgentVersion) {{ Write-Log "{t["newer_agent"]}" }}
    }}

    # Queues for this computer – either from the list of the policy, or (switch "assignment from Spool
    # Center") every shared printer with the AD groups set in Spool Center. Never mixed: no groups means
    # every computer of the GPO.
    $Queues = @{{}}
    if ($AllShared) {{
        foreach ($Q in $Info.Keys) {{ $Queues[$Q] = @($Info[$Q].groups | Where-Object {{ $_ }}) }}
        if ($Listed.Count -gt 0) {{ Write-Log "{t["list_ignored"]}" }}
        # no list from the server yet: nothing can be decided, so nothing is removed
        if (-not $Answer) {{ foreach ($n in $Managed.Keys) {{ $Keep[$n] = $true }} }}
    }} else {{
        foreach ($Q in $Listed.Keys) {{ $Queues[$Q] = Split-Groups $Listed[$Q] }}
    }}
    $NeedGroups = $false
    foreach ($Q in @($Queues.Keys)) {{ if ($Queues[$Q].Count -gt 0) {{ $NeedGroups = $true }} }}

    $GroupMode = 'none'
    $MyGroups = @()
    if ($NeedGroups) {{
        try {{
            $MyGroups = @(Get-ComputerGroups)
            $GroupMode = 'live'
            $Reliable.Groups = $true
            if (-not $Check) {{
                if (-not (Test-Path -Path $StateKey)) {{ New-Item -Path $StateKey -Force | Out-Null }}
                New-ItemProperty -Path $StateKey -Name ComputerGroups -Value ($MyGroups -join '|') -PropertyType String -Force | Out-Null
                New-ItemProperty -Path $StateKey -Name ComputerGroupsTime -Value ('{{0:yyyy-MM-dd HH:mm}}' -f (Get-Date)) -PropertyType String -Force | Out-Null
            }}
            Write-Log "{t["g_live"]}"
        }} catch {{
            $Saved = Get-ItemProperty -Path $StateKey -Name ComputerGroups -ErrorAction SilentlyContinue
            if ($null -ne $Saved) {{
                $MyGroups = @("$($Saved.ComputerGroups)" -split '\\|' | Where-Object {{ $_ }})
                $CachedTime = "$(Get-Value $StateKey 'ComputerGroupsTime')"
                $GroupMode = 'cached'
                Write-Log "{t["g_cached"]}"
            }} else {{
                $GroupMode = 'unknown'
                Write-Log "{t["g_unknown"]}"
            }}
        }}
        if ($Check) {{ foreach ($g in @($MyGroups | Sort-Object)) {{ Write-Log "  $g" }} }}
    }}

    foreach ($Queue in @($Queues.Keys | Sort-Object)) {{
        $Groups = @($Queues[$Queue])
        $Mine = @($Managed.Keys | Where-Object {{ $Managed[$_].Queue -eq $Queue }})
        if (-not $Info.ContainsKey($Queue)) {{
            # unknown to the server: keep what is there unless the server answered just now
            if ($Answer) {{ Write-Log "{t["not_on_server"]}" }}
            if (-not $Reliable.Server) {{ foreach ($n in $Mine) {{ $Keep[$n] = $true }} }}
            continue
        }}
        if ($Groups.Count -gt 0) {{
            $In = $false
            foreach ($g in $Groups) {{ if ($MyGroups -contains $g) {{ $In = $true }} }}
            if (-not $In) {{
                Write-Log "{t["unassigned"]}"
                if (-not $Reliable.Groups) {{ foreach ($n in $Mine) {{ $Keep[$n] = $true }} }}
                continue
            }}
        }}
        $P = $Info[$Queue]
        $Name = "$($P.display)".Trim()
        if (-not $Name) {{ $Name = $Queue }}
        $Url = "$($Scheme)://$($HostPart):$Port/printers/$Queue"
        $Entry = "$Url | $([int]("0$($P.generation)"))"
        if ($Wanted.ContainsKey($Name)) {{ Write-Log "{t["duplicate"]}"; continue }}
        $Wanted[$Name] = @{{ Queue = $Queue; Url = $Url; Entry = $Entry; Location = "$($P.location)" }}
    }}
}}

# --- set up ---------------------------------------------------------------------------------------------
$Installed = @(Get-CimInstance -ClassName Win32_Printer)
$Today = '{{0:yyyy-MM-dd}}' -f (Get-Date)
$SetUp = $false
$Created = @()
foreach ($Name in @($Wanted.Keys | Sort-Object)) {{
    $W = $Wanted[$Name]
    $Url = $W.Url
    $OldUrl = ''      # set while a printer that worked is removed: its way back
    try {{
        $Existing = @($Installed | Where-Object {{ $_.Name -eq $Name }})[0]
        $Ours = $Managed.ContainsKey($Name)
        $ByScript = -not $Ours -and "$(Get-Value (Join-Path $ScriptKey $Name) 'Entry')" -like 'Spool Center * | *'
        if ($Check) {{
            if ($Ours -and $Existing -and $Managed[$Name].Entry -eq $W.Entry) {{ Write-Log "{t["ok"]}" }} else {{ Write-Log "{t["would_set_up"]}" }}
            continue
        }}
        if ($Existing) {{
            if (-not $Ours -and -not $ByScript) {{ Write-Log "{t["skip"]}"; continue }}
            if ($Ours -and $Managed[$Name].Entry -eq $W.Entry) {{
                if (Update-DirectPrinter $Existing $Url $W.Location (Join-Path $Key $Name)) {{
                    $SetUp = $true
                    $Created += $Name
                    Write-Log "{t["upgraded"]}"
                    if ($script:Unread) {{ Write-Log "{t["unread"]}" }}
                }} else {{
                    Write-Log "{t["ok"]}"
                }}
                continue
            }}
        }}
        $Reason = Test-PrintUrl $Url
        if ($Reason) {{
            $Errors++
            if ($Reason -eq '426') {{ Write-Log "{t["bad_url_426"]}" }} else {{ Write-Log "{t["bad_url"]}" }}
            if ($Reason -ne '426' -and $Url -like 'https:*') {{ Write-Log "{t["bad_url_https"]}" }}
            continue
        }}
        if ($Existing) {{
            # not every 30 minutes: each attempt takes the printer away for some seconds
            if ($Ours -and "$(Get-Value (Join-Path $Key $Name) 'Failed')" -eq "$Today $($W.Entry)") {{ Write-Log "{t["later"]}"; continue }}
            $OldUrl = if ($Ours) {{ $Managed[$Name].Entry.Split('|')[0].Trim() }} else {{ '' }}
            if ($ByScript) {{
                Write-Log "{t["adopt"]}"
                Remove-Item -LiteralPath (Join-Path $ScriptKey $Name) -Recurse
            }} else {{
                Write-Log "{t["renew"]}"
            }}
            if ($Ours) {{ Remove-Managed $Name $Managed[$Name].Entry }} else {{ Remove-Managed $Name '' }}
            Start-Sleep -Seconds 3
        }} elseif ($Ours) {{
            Write-Log "{t["readd"]}"
        }}
        if (-not (Add-SpoolPrinter $Name $Url $W.Location)) {{ throw "{t["not_created"]}" }}
        $Sub = New-Item -Path $Key -Name $Name -Force
        New-ItemProperty -LiteralPath $Sub.PSPath -Name Entry -Value $W.Entry -PropertyType String -Force | Out-Null
        New-ItemProperty -LiteralPath $Sub.PSPath -Name Queue -Value $W.Queue -PropertyType String -Force | Out-Null
        $SetUp = $true
        $Created += $Name
        Write-Log "{t["new"]}"
        if ($script:Direct) {{ Set-DirectBuild $Sub.PSPath; Write-Log "{t["direct"]}" }}
        if ($script:Unread) {{ Write-Log "{t["unread"]}" }}
    }} catch {{
        $Errors++
        Write-Log "{t["error"]}"
        if ($OldUrl) {{
            New-ItemProperty -LiteralPath (Join-Path $Key $Name) -Name Failed -Value "$Today $($W.Entry)" -PropertyType String -Force | Out-Null
            try {{ if (Add-SpoolPrinter $Name $OldUrl $W.Location) {{ Write-Log "{t["restored"]}" }} }} catch {{ Write-Log "{t["error"]}" }}
        }}
    }}
}}

# Said "NEW", but gone again: must not end with "errors: 0"
foreach ($Name in $Created) {{
    if (Test-Printer $Name) {{ continue }}
    $Errors++
    Write-Log "{t["vanished"]}"
}}

# Windows picks another default printer when one is removed: set the one of the policy again for whoever is
# signed in now (the task runs as that user; without a default printer in the policy it does nothing)
if ($SetUp) {{ Start-DefaultTask }}

# --- remove what this agent set up and is no longer assigned ----------------------------------------------
foreach ($OldName in @($Managed.Keys | Sort-Object)) {{
    if ($Wanted.ContainsKey($OldName) -or $Keep.ContainsKey($OldName)) {{ continue }}
    $Queue = $Managed[$OldName].Queue
    if (-not $Server -or -not $Queues.ContainsKey($Queue)) {{ $Why = "{t["why_policy"]}" }}
    elseif (-not $Info.ContainsKey($Queue)) {{ $Why = "{t["why_server"]}" }}
    elseif (@($Wanted.Values | Where-Object {{ $_.Queue -eq $Queue }}).Count -gt 0) {{ $Why = "{t["why_renamed"]}" }}
    else {{ $Why = "{t["why_groups"]}" }}
    if ($Check) {{ Write-Log "{t["would_remove"]}"; continue }}
    try {{
        Remove-Managed $OldName $Managed[$OldName].Entry
        Remove-Item -LiteralPath (Join-Path $Key $OldName) -Recurse
        Write-Log "{t["removed"]}"
    }} catch {{
        $Errors++
        Write-Log "{t["remove_error"]}"
    }}
}}

if (-not $Check) {{
    New-ItemProperty -Path $StateKey -Name Running -Value '' -PropertyType String -Force | Out-Null
    Write-Log "{t["done"]}"
}}
if ($Errors -gt 0) {{ exit 1 }} else {{ exit 0 }}
"""


# --- administrative template ---------------------------------------------------------------------------

def admx() -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!-- Spool Center: printer deployment by Group Policy. Agent version {AGENT_VERSION}. -->
<policyDefinitions xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" revision="1.0" schemaVersion="1.0" xmlns="http://schemas.microsoft.com/GroupPolicy/2006/07/PolicyDefinitions">
  <policyNamespaces>
    <target prefix="spoolcenter" namespace="{NAMESPACE}" />
  </policyNamespaces>
  <resources minRequiredRevision="1.0" />
  <supportedOn>
    <definitions>
      <definition name="SUPPORTED_Agent" displayName="$(string.SUPPORTED_Agent)" />
    </definitions>
  </supportedOn>
  <categories>
    <category name="SpoolCenter" displayName="$(string.SpoolCenter)" explainText="$(string.SpoolCenter_Help)" />
  </categories>
  <policies>
    <policy name="Server" class="Machine" displayName="$(string.Server)" explainText="$(string.Server_Help)" presentation="$(presentation.Server)" key="Software\\Policies\\SpoolCenter">
      <parentCategory ref="SpoolCenter" />
      <supportedOn ref="SUPPORTED_Agent" />
      <elements>
        <text id="ServerAddress" valueName="Server" required="true" maxLength="253" />
        <decimal id="PrintPort" valueName="PrintPort" minValue="1" maxValue="65535" />
        <boolean id="Encrypted" valueName="Encrypted">
          <trueValue><decimal value="1" /></trueValue>
          <falseValue><decimal value="0" /></falseValue>
        </boolean>
        <boolean id="AllShared" valueName="AllShared">
          <trueValue><decimal value="1" /></trueValue>
          <falseValue><decimal value="0" /></falseValue>
        </boolean>
        <decimal id="Interval" valueName="Interval" minValue="5" maxValue="1440" />
        <text id="InfoUrl" valueName="InfoUrl" maxLength="500" />
      </elements>
    </policy>
    <policy name="Printers" class="Machine" displayName="$(string.Printers)" explainText="$(string.Printers_Help)" presentation="$(presentation.Printers)" key="Software\\Policies\\SpoolCenter\\Printers">
      <parentCategory ref="SpoolCenter" />
      <supportedOn ref="SUPPORTED_Agent" />
      <elements>
        <list id="PrinterList" key="Software\\Policies\\SpoolCenter\\Printers" explicitValue="true" additive="true" />
      </elements>
    </policy>
    <policy name="DefaultPrinter" class="User" displayName="$(string.DefaultPrinter)" explainText="$(string.DefaultPrinter_Help)" presentation="$(presentation.DefaultPrinter)" key="Software\\Policies\\SpoolCenter">
      <parentCategory ref="SpoolCenter" />
      <supportedOn ref="SUPPORTED_Agent" />
      <elements>
        <text id="DefaultQueue" valueName="DefaultPrinter" required="true" maxLength="63" />
      </elements>
    </policy>
  </policies>
</policyDefinitions>
"""


ADML = {
    "en": {
        "culture": "en-US",
        "displayName": "Spool Center",
        "description": "Printer deployment from a Spool Center print server (IPP, driverless).",
        "SpoolCenter": "Spool Center",
        "SpoolCenter_Help": "Printers from a Spool Center print server. Needs the Spool Center agent, started as SYSTEM under Computer Configuration (startup script or immediate task; spoolcenter-agent.ps1, from Spool Center under Deployment).",
        "SUPPORTED_Agent": "Windows 10 and later with the Spool Center agent",
        "Server": "Spool Center server",
        "Server_Help": """The Spool Center server the printers come from. Without this setting the agent sets up nothing and removes the printers it set up.

Server address: host name or IP address clients print to – with redundancy, the shared name or address.
Print port: usually 631.
Encrypted (IPPS): print over https:// – needs a certificate on the server that the computers trust.
Assignment from Spool Center: decides where the assignment of printers to AD groups is kept – either here or in Spool Center, never both.
– Off (recommended with Group Policy): only the list in the setting "Printers" counts. The AD groups entered at the printers in Spool Center are not used.
– On: every printer shared in Spool Center, with the AD groups entered there; a shared printer without AD groups goes to every computer this GPO applies to. The setting "Printers" is then not used.
Interval: how often the agent checks (minutes, 5–1440, default 30).
Address of the printer list: only if Spool Center is not reachable at http://SERVER:8631/deploy/printers.json (e.g. behind a reverse proxy).""",
        "Printers": "Printers",
        "Printers_Help": """Printers this computer gets: on the left the queue name in Spool Center (e.g. lab-color), on the right AD groups separated by commas (pre-Windows 2000 names, e.g. GG-Print-Lab).

A computer gets the printer if its computer account is in one of the groups (nested groups count). Right side empty: every computer this GPO applies to gets the printer – who that is, you decide by linking the GPO (OU, security filtering).

Only this list counts: the AD groups entered at the printers in Spool Center are not used here. Not used either if "Assignment from Spool Center" is switched on in the setting "Spool Center server".

The lists of several GPOs add up: one GPO per department or admin is fine. If the same queue is in two GPOs, the one applied last wins.

A printer that is no longer assigned is removed at the next run – only printers the agent set up itself.""",
        "DefaultPrinter": "Default printer",
        "DefaultPrinter_Help": """Queue name in Spool Center of the printer that becomes the default printer when a user signs in. The printer must be assigned to the computer (setting "Printers").

Users can still choose another default printer; at the next sign-in this one is set again.""",
        "label_server": "Server address (name or IP)",
        "label_port": "Print port",
        "label_encrypted": "Encrypted (IPPS)",
        "label_all": "Assignment from Spool Center instead of the list \"Printers\"",
        "label_interval": "Check every … minutes",
        "label_info": "Address of the printer list (optional)",
        "label_list": "Queue name → AD groups",
        "label_default": "Queue name",
    },
    "de": {
        "culture": "de-DE",
        "displayName": "Spool Center",
        "description": "Druckerverteilung von einem Spool-Center-Druckserver (IPP, treiberlos).",
        "SpoolCenter": "Spool Center",
        "SpoolCenter_Help": "Drucker von einem Spool-Center-Druckserver. Braucht den Spool-Center-Agenten, als SYSTEM gestartet unter Computerkonfiguration (Startskript oder sofortige Aufgabe; spoolcenter-agent.ps1, aus Spool Center unter Verteilung).",
        "SUPPORTED_Agent": "Windows 10 und neuer mit dem Spool-Center-Agenten",
        "Server": "Spool-Center-Server",
        "Server_Help": """Der Spool-Center-Server, von dem die Drucker kommen. Ohne diese Einstellung richtet der Agent nichts ein und entfernt die Drucker, die er eingerichtet hat.

Serveradresse: Name oder IP-Adresse, auf die die Rechner drucken – bei Redundanz der gemeinsame Name bzw. die gemeinsame Adresse.
Druckport: meist 631.
Verschlüsselt (IPPS): über https:// drucken – dafür braucht der Server ein Zertifikat, dem die Rechner vertrauen.
Zuordnung aus Spool Center: legt fest, wo die Zuordnung der Drucker zu AD-Gruppen gepflegt wird – entweder hier oder in Spool Center, nie beides.
– Aus (empfohlen bei Gruppenrichtlinien): Es zählt nur die Liste in der Einstellung „Drucker“. Die AD-Gruppen, die in Spool Center bei den Druckern stehen, werden nicht verwendet.
– An: jeder in Spool Center freigegebene Drucker mit den dort eingetragenen AD-Gruppen; ein freigegebener Drucker ohne AD-Gruppen kommt auf jeden Rechner, für den diese GPO gilt. Die Einstellung „Drucker“ wird dann nicht verwendet.
Intervall: wie oft der Agent prüft (Minuten, 5–1440, Standard 30).
Adresse der Druckerliste: nur, wenn Spool Center nicht unter http://SERVER:8631/deploy/printers.json erreichbar ist (z. B. hinter einem Reverse Proxy).""",
        "Printers": "Drucker",
        "Printers_Help": """Die Drucker, die dieser Rechner bekommt: links der Warteschlangenname in Spool Center (z. B. labor-farbe), rechts AD-Gruppen, durch Kommas getrennt (Prä-Windows-2000-Namen, z. B. GG-Drucker-Labor).

Ein Rechner bekommt den Drucker, wenn sein Computerkonto in einer der Gruppen ist (verschachtelte Gruppen zählen mit). Rechts leer: Jeder Rechner, für den diese GPO gilt, bekommt den Drucker – wer das ist, legst du über die Verknüpfung der GPO fest (OU, Sicherheitsfilterung).

Es zählt nur diese Liste: Die AD-Gruppen, die in Spool Center bei den Druckern stehen, werden hier nicht verwendet. Ebenfalls nicht verwendet wird sie, wenn in der Einstellung „Spool-Center-Server“ die „Zuordnung aus Spool Center“ eingeschaltet ist.

Die Listen mehrerer GPOs werden zusammengeführt: Eine GPO je Abteilung oder Admin ist kein Problem. Steht dieselbe Warteschlange in zwei GPOs, gilt die zuletzt angewendete.

Ein Drucker, der nicht mehr zugewiesen ist, wird beim nächsten Lauf entfernt – nur Drucker, die der Agent selbst eingerichtet hat.""",
        "DefaultPrinter": "Standarddrucker",
        "DefaultPrinter_Help": """Warteschlangenname in Spool Center des Druckers, der bei der Anmeldung eines Benutzers Standarddrucker wird. Der Drucker muss dem Rechner zugewiesen sein (Einstellung „Drucker“).

Benutzer können trotzdem einen anderen Standarddrucker wählen; bei der nächsten Anmeldung wird wieder dieser gesetzt.""",
        "label_server": "Serveradresse (Name oder IP)",
        "label_port": "Druckport",
        "label_encrypted": "Verschlüsselt (IPPS)",
        "label_all": "Zuordnung aus Spool Center statt der Liste „Drucker“",
        "label_interval": "Alle … Minuten prüfen",
        "label_info": "Adresse der Druckerliste (optional)",
        "label_list": "Warteschlange → AD-Gruppen",
        "label_default": "Warteschlangenname",
    },
}


def _x(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def adml(lang: str = "en") -> str:
    t = ADML["de" if lang == "de" else "en"]
    strings = "\n".join(f'      <string id="{k}">{_x(t[k])}</string>' for k in (
        "SpoolCenter", "SpoolCenter_Help", "SUPPORTED_Agent", "Server", "Server_Help", "Printers", "Printers_Help",
        "DefaultPrinter", "DefaultPrinter_Help"))
    return f"""<?xml version="1.0" encoding="utf-8"?>
<policyDefinitionResources xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" revision="1.0" schemaVersion="1.0" xmlns="http://schemas.microsoft.com/GroupPolicy/2006/07/PolicyDefinitions">
  <displayName>{_x(t["displayName"])}</displayName>
  <description>{_x(t["description"])}</description>
  <resources>
    <stringTable>
{strings}
    </stringTable>
    <presentationTable>
      <presentation id="Server">
        <textBox refId="ServerAddress"><label>{_x(t["label_server"])}</label></textBox>
        <decimalTextBox refId="PrintPort" defaultValue="631">{_x(t["label_port"])}</decimalTextBox>
        <checkBox refId="Encrypted" defaultChecked="false">{_x(t["label_encrypted"])}</checkBox>
        <checkBox refId="AllShared" defaultChecked="false">{_x(t["label_all"])}</checkBox>
        <decimalTextBox refId="Interval" defaultValue="30">{_x(t["label_interval"])}</decimalTextBox>
        <textBox refId="InfoUrl"><label>{_x(t["label_info"])}</label></textBox>
      </presentation>
      <presentation id="Printers">
        <listBox refId="PrinterList">{_x(t["label_list"])}</listBox>
      </presentation>
      <presentation id="DefaultPrinter">
        <textBox refId="DefaultQueue"><label>{_x(t["label_default"])}</label></textBox>
      </presentation>
    </presentationTable>
  </resources>
</policyDefinitionResources>
"""


README = {
    "en": """Spool Center – printer deployment by Group Policy (agent version {ver})

PolicyDefinitions/          copy its content into the central store of the domain:
                            \\\\DOMAIN\\SYSVOL\\DOMAIN\\Policies\\PolicyDefinitions
spoolcenter-agent.ps1       put it on a share all computers can read, e.g.
                            \\\\DOMAIN\\NETLOGON\\SpoolCenter\\spoolcenter-agent.ps1
                            and have a GPO start it, always as SYSTEM, never as a logon script:
                            - computers on site: startup script (Computer Configuration >
                              Policies > Windows Settings > Scripts > Startup,
                              tab "PowerShell Scripts")
                            - laptops with VPN: immediate task (Computer Configuration >
                              Preferences > Control Panel Settings > Scheduled Tasks),
                              user account NT AUTHORITY\\SYSTEM, "Run with highest
                              privileges", program powershell.exe, arguments
                              -NoProfile -ExecutionPolicy Bypass -File "<path to the agent>",
                              condition "only on AC power" switched off,
                              "Apply once and do not reapply" not ticked

Then: Computer Configuration > Policies > Administrative Templates > Spool Center.
Either the list "Printers" (recommended) or "Assignment from Spool Center" in "Spool Center server" - never both.
List: right side empty = every computer of the GPO. Spool Center: printers without AD groups go to every computer.
Test without changes (PowerShell as administrator): spoolcenter-agent.ps1 -Check
Both files only change with a new agent version – not when printers change.
Details: manual of Spool Center, chapter "Deployment by Group Policy".
""",
    "de": """Spool Center – Druckerverteilung per Gruppenrichtlinie (Agent-Version {ver})

PolicyDefinitions/          Inhalt in den zentralen Speicher der Domaene kopieren:
                            \\\\DOMAENE\\SYSVOL\\DOMAENE\\Policies\\PolicyDefinitions
spoolcenter-agent.ps1       in eine Freigabe legen, die alle Rechner lesen duerfen, z. B.
                            \\\\DOMAENE\\NETLOGON\\SpoolCenter\\spoolcenter-agent.ps1
                            und per GPO starten, immer als SYSTEM, nie als Anmeldeskript:
                            - Rechner im Haus: Startskript (Computerkonfiguration >
                              Richtlinien > Windows-Einstellungen > Skripts > Starten,
                              Reiter "PowerShell-Skripts")
                            - Laptops mit VPN: sofortige Aufgabe (Computerkonfiguration >
                              Einstellungen > Systemsteuerungseinstellungen > Geplante
                              Aufgaben), Benutzerkonto NT-AUTORITAET\\SYSTEM, "Mit hoechsten
                              Privilegien ausfuehren", Programm powershell.exe, Argumente
                              -NoProfile -ExecutionPolicy Bypass -File "<Pfad zum Agenten>",
                              Bedingung "nur im Netzbetrieb" aus,
                              "Einmalig anwenden und nicht erneut anwenden" nicht anhaken

Danach: Computerkonfiguration > Richtlinien > Administrative Vorlagen > Spool Center.
Entweder die Liste "Drucker" (empfohlen) oder "Zuordnung aus Spool Center" in "Spool-Center-Server" - nie beides.
Liste: rechts leer = jeder Rechner der GPO. Spool Center: Drucker ohne AD-Gruppen kommen auf jeden Rechner.
Testen ohne Aenderungen (PowerShell als Administrator): spoolcenter-agent.ps1 -Check
Beide Dateien aendern sich nur mit einer neuen Agent-Version – nicht, wenn sich Drucker aendern.
Mehr dazu: Handbuch von Spool Center, Kapitel "Verteilung per Gruppenrichtlinie".
""",
}


def package(lang: str = "en") -> bytes:
    """ZIP: PolicyDefinitions (ADMX, de-DE and en-US ADML), the agent in the chosen language, a short readme."""
    lang = "de" if lang == "de" else "en"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        def put(name: str, text: str, bom: bool = False) -> None:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, ("\ufeff" if bom else "") + text.replace("\n", "\r\n"))
        put("PolicyDefinitions/SpoolCenter.admx", admx())
        put("PolicyDefinitions/en-US/SpoolCenter.adml", adml("en"))
        put("PolicyDefinitions/de-DE/SpoolCenter.adml", adml("de"))
        put("spoolcenter-agent.ps1", agent_script(lang), bom=True)   # BOM: Windows PowerShell 5.1 reads UTF-8
        put("README.txt" if lang == "en" else "LIESMICH.txt", README[lang].format(ver=AGENT_VERSION))
    return buf.getvalue()
