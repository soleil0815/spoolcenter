"""PowerShell pieces shared by the Group Policy agent (gpo.py) and the Windows script (winscript.py).

Inserted into f-string templates as a value, so the braces here are single."""

# Removes a printer completely. Windows 11 creates two devices for a printer set up by its IPP address
# (MSFT_Printer AddByAdaptivePort): the queue (class PrintQueue, SWD\PRINTENUM\...) and the IPP device
# behind it (SWD\IPP\..., named "queue @ server"). Deleting only the queue leaves the IPP device, and at
# the next start Windows builds the printer again from it. The IPP device is found by the container of
# the queue or, if the queue is already gone, by the printer address it carries - never by name alone,
# and never one whose container still has another queue. Returns the devices pnputil could not remove
# (callers wrap the result in @()).
#
# Reset-Spooler: once something was printed, the spooler keeps the port of the printer open. A queue deleted
# then leaves the port and the pairing of the IPP device behind, invisible in the settings, and Windows
# refuses to set the printer up again ("already exists", 0x80070010). If the queue is deleted right after a
# restart of the spooler, Windows clears everything itself. At once: about three seconds later the spooler
# has opened the port again. Waits for running print jobs first.
# Found and checked on Windows Server 2022 and 2025 (tests/windows).
REMOVE_PRINTER = r"""
function Reset-Spooler {
    foreach ($Try in 1..30) {
        if (@(Get-CimInstance -ClassName Win32_PrintJob).Count -eq 0) { break }
        Start-Sleep -Seconds 1
    }
    Restart-Service -Name Spooler -Force -WarningAction SilentlyContinue
}
function Get-IppDevice { return @(Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -like 'SWD\IPP\*' }) }
function Remove-SpoolPrinter([string]$Name, [string]$Url) {
    $Ids = @()
    $Containers = @()
    foreach ($d in @(Get-PnpDevice -Class PrintQueue -ErrorAction SilentlyContinue | Where-Object { $_.FriendlyName -eq $Name })) {
        $Ids += $d.InstanceId
        $c = (Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data
        if ($c) { $Containers += "$c" }
    }
    if (@(Get-CimInstance -ClassName Win32_Printer | Where-Object { $_.Name -eq $Name }).Count -gt 0) {
        Reset-Spooler
        @(Get-CimInstance -ClassName Win32_Printer | Where-Object { $_.Name -eq $Name }) | Remove-CimInstance
        # Windows removes the devices itself, a moment later. Taking the IPP device away while it does so
        # leaves the pairing behind - so it gets time
        foreach ($Try in 1..15) {
            Start-Sleep -Seconds 1
            $Still = @(Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -like 'SWD\IPP\*' -or $Ids -contains $_.InstanceId } | Where-Object {
                $Containers -contains "$((Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data)" })
            if ($Still.Count -eq 0) { break }
        }
    }
    # containers that still have a queue (another printer on the same device): their IPP device stays
    $Busy = @()
    foreach ($d in @(Get-PnpDevice -Class PrintQueue -ErrorAction SilentlyContinue | Where-Object { $_.FriendlyName -ne $Name })) {
        $c = (Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data
        if ($c) { $Busy += "$c" }
    }
    foreach ($d in @(Get-IppDevice)) {
        $c = "$((Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data)"
        if ($c -and $Busy -contains $c) { continue }
        $Match = $c -and $Containers -contains $c
        if (-not $Match -and $Url) {
            foreach ($p in @(Get-PnpDeviceProperty -InstanceId $d.InstanceId -ErrorAction SilentlyContinue)) {
                if (@($p.Data) -contains $Url) { $Match = $true }
            }
        }
        if ($Match) { $Ids += $d.InstanceId }
    }
    $Left = @()
    foreach ($Id in $Ids) {
        if (-not @(Get-PnpDevice -InstanceId $Id -ErrorAction SilentlyContinue)) { continue }
        $null = & pnputil.exe /remove-device $Id
        if ($LASTEXITCODE -ne 0) { $Left += $Id }
    }
    return $Left
}
"""

# Is the print server usable from this computer at this address? Asked before a printer is set up, and
# above all before a working one is removed to be renewed: Windows itself only reports "the printer
# already exists" when it cannot talk to the server (e.g. a certificate it does not trust). Returns ''
# or the reason. Any answer of the server will do, except 426: it only accepts encrypted connections.
#
# Add-SpoolPrinter: when a printer is set up again soon after it was removed (new address, http -> https),
# Windows 11 creates it, but under a name of its own ("QUEUE @ SERVER"), and reports "the printer already
# exists" - now and at every further attempt. Windows Server 2022 never uses the wanted name: the printer
# is always called like the queue in the address. Such a queue is recognised by the address of its IPP
# device and gets the right name. $Before: the queues before the printer was added - every new one that
# belongs to the address is ours, whatever Windows calls it. If nothing was set up, the IPP device
# Windows may have left behind (a printer without a queue in the settings) is removed again.
#
# Repair-SpoolPrinter: takes away what an earlier removal left behind (see Reset-Spooler): the device association
# service brings the IPP device of the pairing back, which names the printer (UUID); then the ports of that
# printer no queue uses are deleted, together with a queue that hangs in deletion. Also registers the driver, in case Windows could not do that itself.
# Afterwards Windows creates the queue but still answers "already exists" - Rename-SelfNamed finds it.
#
# Get-Problem: the message of an error with its code. Windows often only says "an error occurred, see the
# error details"; the code is what can be looked up.
PROBE_PRINT_URL = r"""
$ProbeResults = @{}
function Test-PrintUrl([string]$Url) {
    $Base = $Url -replace '/printers/.*$', ''
    if (-not $ProbeResults.ContainsKey($Base)) {
        $Reason = ''
        try {
            $null = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 15
        } catch {
            $Answer = $_.Exception.Response
            if (-not $Answer) {
                $Reason = "$($_.Exception.Message)"
                if ($_.Exception.InnerException) { $Reason = "$Reason - $($_.Exception.InnerException.Message)" }
            } elseif ([int]$Answer.StatusCode -eq 426) {
                $Reason = '426'
            }
        }
        $ProbeResults[$Base] = $Reason
    }
    return $ProbeResults[$Base]
}
function Find-SelfNamed([string]$Name, [string]$Url, $Before) {
    $QueueName = ($Url -split '/')[-1]
    foreach ($d in @(Get-IppDevice)) {
        $Hit = $false
        foreach ($p in @(Get-PnpDeviceProperty -InstanceId $d.InstanceId -ErrorAction SilentlyContinue)) {
            if (@($p.Data) -contains $Url) { $Hit = $true }
        }
        if (-not $Hit) { continue }
        $c = "$((Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data)"
        foreach ($q in @(Get-PnpDevice -Class PrintQueue -ErrorAction SilentlyContinue)) {
            if ($q.FriendlyName -eq $Name) { continue }
            $New = $null -ne $Before -and @($Before) -notcontains $q.FriendlyName
            if (-not $New -and $q.FriendlyName -ne $QueueName -and $q.FriendlyName -notlike '* @ *') { continue }
            $qc = "$((Get-PnpDeviceProperty -InstanceId $q.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data)"
            if ($c -and $qc -eq $c) { return "$($q.FriendlyName)" }
        }
    }
    return ''
}
function Test-Printer([string]$Name) {
    return [bool]@(Get-CimInstance -ClassName Win32_Printer | Where-Object { $_.Name -eq $Name }).Count
}
function Rename-SelfNamed([string]$Name, [string]$Url, $Before) {
    $Found = Find-SelfNamed $Name $Url $Before
    if (-not $Found -or -not (Test-Printer $Found)) { return $false }
    $null = @(Get-CimInstance -ClassName Win32_Printer | Where-Object { $_.Name -eq $Found }) | Invoke-CimMethod -MethodName RenamePrinter -Arguments @{ NewPrinterName = $Name }
    return (Test-Printer $Name)
}
function Get-SpoolPath([string]$Address) {   # server and queue, without the scheme and the port
    return ($Address -replace '^https?://', '' -replace '^([^/:]+):\d+/', '$1/')
}
function Repair-SpoolPrinter([string]$Url) {
    if (-not @(Get-CimInstance -Namespace root/StandardCimv2 -ClassName MSFT_PrinterDriver | Where-Object { $_.Name -eq 'Microsoft IPP Class Driver' })) {
        try {
            $null = Invoke-CimMethod -Namespace root/StandardCimv2 -ClassName MSFT_PrinterDriver -MethodName Add -Arguments @{ Name = 'Microsoft IPP Class Driver' }
        } catch { $null = $_ }
    }
    Restart-Service -Name DeviceAssociationService -Force -WarningAction SilentlyContinue -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
    $Path = Get-SpoolPath $Url
    $Uuids = @()
    foreach ($d in @(Get-IppDevice)) {
        foreach ($p in @(Get-PnpDeviceProperty -InstanceId $d.InstanceId -ErrorAction SilentlyContinue)) {
            foreach ($v in @($p.Data)) { if ("$v" -like '*://*' -and (Get-SpoolPath "$v") -eq $Path) { $Uuids += ($d.InstanceId -split '\\')[-1] } }
        }
    }
    if ($Uuids.Count -eq 0) { return }
    Stop-Service -Name Spooler -Force -WarningAction SilentlyContinue
    try {
        # a queue Windows has not finished deleting is called "name,0" and holds the port (names cannot contain a comma)
        $Used = @()
        $Dying = @()
        foreach ($k in @(Get-ChildItem -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Print\Printers' -ErrorAction SilentlyContinue)) {
            $Port = "$((Get-ItemProperty -LiteralPath $k.PSPath -Name Port -ErrorAction SilentlyContinue).Port)"
            if ($k.PSChildName -match ',\d+$') { $Dying += @{ Path = $k.PSPath; Port = $Port } } else { $Used += $Port }
        }
        foreach ($k in @(Get-ChildItem -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Print\Monitors\WSD Port\Ports' -ErrorAction SilentlyContinue)) {
            $Uuid = "$((Get-ItemProperty -LiteralPath $k.PSPath -Name 'Printer UUID' -ErrorAction SilentlyContinue).'Printer UUID')"
            if ($Uuids -notcontains $Uuid -or $Used -contains $k.PSChildName) { continue }
            foreach ($q in $Dying) { if ($q.Port -eq $k.PSChildName) { Remove-Item -LiteralPath $q.Path -Recurse } }
            Remove-Item -LiteralPath $k.PSPath -Recurse
        }
    } finally { Start-Service -Name Spooler }
    Start-Sleep -Seconds 3
}
function Test-IppSupport {   # Windows Server 2019 and older cannot set up a printer by its IPP address
    $Class = Get-CimClass -Namespace root/StandardCimv2 -ClassName MSFT_Printer -ErrorAction SilentlyContinue
    if (-not $Class) { return $true }
    $Method = @($Class.CimClassMethods | Where-Object { $_.Name -eq 'AddByAdaptivePort' })
    return [bool]@($Method | ForEach-Object { $_.Parameters } | Where-Object { $_.Name -eq 'IppURL' }).Count
}
function Add-SpoolPrinter([string]$Name, [string]$Url, [string]$Location) {
    if (-not (Test-IppSupport)) { throw $TooOld }
    # the same printer with the other scheme under a name of Windows' own: out of the way first
    $Other = if ($Url -like 'https:*') { $Url -replace '^https:', 'http:' } else { $Url -replace '^http:', 'https:' }
    $Found = Find-SelfNamed $Name $Other
    if ($Found) { $null = Remove-SpoolPrinter $Found $Other; Start-Sleep -Seconds 3 }
    if (Rename-SelfNamed $Name $Url) { return $true }
    $NewPrinter = @{ Name = $Name; IppURL = $Url }
    if ($Location) { $NewPrinter.Location = $Location }
    # a repair restarts the spooler: for the same printer once a day at most, if it did not help
    $Mark = Join-Path 'HKLM:\SOFTWARE\SpoolCenter\Repair' $Name
    $Day = '{0:yyyy-MM-dd}' -f (Get-Date)
    foreach ($Round in 1..2) {
        if ($Round -eq 2) {
            if ("$((Get-ItemProperty -LiteralPath $Mark -Name Day -ErrorAction SilentlyContinue).Day)" -eq $Day) { break }
            $null = New-Item -Path 'HKLM:\SOFTWARE\SpoolCenter\Repair' -Name $Name -Force
            $null = New-ItemProperty -LiteralPath $Mark -Name Day -Value $Day -PropertyType String -Force
            Repair-SpoolPrinter $Url
        }
        $Problem = $null
        $Before = @(Get-CimInstance -ClassName Win32_Printer | ForEach-Object { $_.Name })
        try {
            $null = Invoke-CimMethod -Namespace root/StandardCimv2 -ClassName MSFT_Printer -MethodName AddByAdaptivePort -Arguments $NewPrinter
        } catch { $Problem = $_ }
        foreach ($Try in 1..5) {
            if ((Test-Printer $Name) -or (Rename-SelfNamed $Name $Url $Before)) {
                if ($Round -eq 2) { Remove-Item -LiteralPath $Mark -Recurse }
                return $true
            }
            Start-Sleep -Seconds 2
        }
    }
    $null = Remove-SpoolPrinter $Name $Url
    if ($Problem) { throw $Problem }
    return $false
}
function Get-Problem($Record) {
    $Text = "$($Record.Exception.Message)"
    if ("$($Record.FullyQualifiedErrorId)" -match 'HRESULT (0x[0-9a-fA-F]{8})') { return "$Text ($($Matches[1]))" }
    return $Text
}
"""
