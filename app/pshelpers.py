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
# Does this IPP device carry the address? The address on the left: a device also has values that are just $true,
# and "$true -eq 'http://...'" is true in PowerShell. That made every device match, and setting up one printer
# removed the one before it.
function Test-DeviceUrl([string]$Id, [string]$Url) {
    if (-not $Url) { return $false }
    foreach ($p in @(Get-PnpDeviceProperty -InstanceId $Id -ErrorAction SilentlyContinue)) {
        foreach ($Value in @($p.Data)) { if ($Url -eq "$Value") { return $true } }
    }
    return $false
}
function Get-IppDevice { return @(Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -like 'SWD\IPP\*' }) }
# UUID of the IPP device behind the port of a queue ('' for other ports). The container is not enough: a queue
# the agent put on the port itself has one of its own.
function Get-QueueUuid($Queue) {
    if ("$($Queue.PortName)" -notlike 'WSD-*') { return '' }
    $Path = Join-Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Print\Monitors\WSD Port\Ports' $Queue.PortName
    return "$((Get-ItemProperty -LiteralPath $Path -Name 'Printer UUID' -ErrorAction SilentlyContinue).'Printer UUID')"
}
# ports of these IPP devices that no queue uses: the spooler only forgets them while it is stopped
function Clear-SpoolPort([string[]]$Uuids) {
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
}
function Remove-SpoolPrinter([string]$Name, [string]$Url) {
    $Ids = @()
    $Containers = @()
    $Own = ''
    foreach ($q in @(Get-CimInstance -ClassName Win32_Printer | Where-Object { $_.Name -eq $Name })) { $Own = Get-QueueUuid $q }
    $Own = if ($Own) { "SWD\IPP\$Own" } else { '' }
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
                $_.InstanceId -eq $Own -or $Containers -contains "$((Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data)" })
            if ($Still.Count -eq 0) { break }
        }
    }
    # containers that still have a queue (another printer on the same device): their IPP device stays
    $Busy = @()
    foreach ($d in @(Get-PnpDevice -Class PrintQueue -ErrorAction SilentlyContinue | Where-Object { $_.FriendlyName -ne $Name })) {
        $c = (Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data
        if ($c) { $Busy += "$c" }
    }
    foreach ($q in @(Get-CimInstance -ClassName Win32_Printer | Where-Object { $_.Name -ne $Name })) {
        $u = Get-QueueUuid $q
        if ($u) { $Busy += "SWD\IPP\$u" }
    }
    foreach ($d in @(Get-IppDevice)) {
        $c = "$((Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data)"
        if (($c -and $Busy -contains $c) -or $Busy -contains $d.InstanceId) { continue }
        $Match = $d.InstanceId -eq $Own -or ($c -and $Containers -contains $c)
        if (-not $Match) { $Match = Test-DeviceUrl $d.InstanceId $Url }
        if ($Match) { $Ids += $d.InstanceId }
    }
    $Left = @()
    foreach ($Id in $Ids) {
        if (-not @(Get-PnpDevice -InstanceId $Id -ErrorAction SilentlyContinue)) { continue }
        $null = & pnputil.exe /remove-device $Id
        if ($LASTEXITCODE -ne 0) { $Left += $Id }
    }
    # a queue the agent put on the port itself: Windows Server 2022 leaves the port behind
    $Gone = @($Ids | Where-Object { $_ -like 'SWD\IPP\*' -and $Left -notcontains $_ } | ForEach-Object { ($_ -split '\\')[-1] })
    $Unused = @(Get-ChildItem -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Print\Monitors\WSD Port\Ports' -ErrorAction SilentlyContinue |
        Where-Object { $Gone -contains "$((Get-ItemProperty -LiteralPath $_.PSPath -Name 'Printer UUID' -ErrorAction SilentlyContinue).'Printer UUID')" })
    if ($Unused.Count -gt 0) { Clear-SpoolPort $Gone }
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
# is called like the queue in the address, or "name (Copy 1)" if that is taken. So the name says nothing:
# the queue is recognised by the address of its IPP device and gets the right name. Windows keeps one queue
# per IPP device, so there is no second one to mix it up with. If nothing was set up, the IPP device
# Windows may have left behind (a printer without a queue in the settings) is removed again.
#
# Connect-SpoolPort: puts the queue on the IPP port Windows already has for this very address. Needed when the
# IPP device and its port are there but no queue: after an earlier removal (see Reset-Spooler), or when Windows
# fails to install the queue itself. Reproduced on Windows Server 2022: a second, newer package of the "Microsoft
# IPP Class Driver" in the driver store. Windows picks it for the new device and fails (event 215, 0x80070002),
# while the registered driver, named here, works. The result is the same as a queue Windows made: checked for printing,
# two-sided, colour and restarts (tests/windows). Never for another address: https must stay https.
#
# Add-DirectPrinter: the last way, over the older internet port of Windows (the address itself is the port). Works
# without an IPP device, so also on Windows Server 2019 and older, but needs the feature "Internet Printing
# Client", and Windows does not learn from the printer whether it can print two-sided.
#
# Update-DirectPrinter: such a printer changes to the normal way as soon as Windows can do it. Seen on a Windows
# 10 LTSC 2021 set up without updates: it did not know printers by address yet, and after the updates the
# printers stayed on the internet port, without two-sided printing. One attempt per state of Windows (build and
# update revision), only without waiting print jobs and with the server in reach. The printer that works is kept
# as "name (old)" until the new one is there, and gets its name back if that fails.
#
# Test-PrinterRead: seen on a Windows Server 2022 with IPP devices of earlier attempts: the queue on the old port
# printed, but without two-sided printing, again and again. After removing queue, device and port together
# Windows read everything. Only checked for queues the agent put on a port itself.
#
# Clear-OldPairing: the same device paired under another address (http instead of https) and without a queue.
# With a queue on its port it can be removed properly, and Windows forgets the pairing.
#
# Repair-SpoolPrinter: the last resort. The device association service brings back the IPP device of a pairing
# whose device was removed; if the queue cannot be put on its port, ports of that printer no queue uses are
# deleted, together with a queue that hangs in deletion. Afterwards Windows creates the queue but still
# answers "already exists" - Rename-SelfNamed finds it.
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
function Find-SelfNamed([string]$Name, [string]$Url) {
    foreach ($d in @(Get-IppDevice)) {
        if (-not (Test-DeviceUrl $d.InstanceId $Url)) { continue }
        foreach ($q in @(Get-CimInstance -ClassName Win32_Printer)) {
            if ($q.Name -ne $Name -and "SWD\IPP\$(Get-QueueUuid $q)" -eq $d.InstanceId) { return "$($q.Name)" }
        }
        $c = "$((Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data)"
        foreach ($q in @(Get-PnpDevice -Class PrintQueue -ErrorAction SilentlyContinue)) {
            if ($q.FriendlyName -eq $Name) { continue }
            $qc = "$((Get-PnpDeviceProperty -InstanceId $q.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data)"
            if ($c -and $qc -eq $c) { return "$($q.FriendlyName)" }
        }
    }
    return ''
}
function Test-Printer([string]$Name) {
    return [bool]@(Get-CimInstance -ClassName Win32_Printer | Where-Object { $_.Name -eq $Name }).Count
}
function Rename-SelfNamed([string]$Name, [string]$Url) {
    $Found = Find-SelfNamed $Name $Url
    if (-not $Found -or -not (Test-Printer $Found)) { return $false }
    $null = @(Get-CimInstance -ClassName Win32_Printer | Where-Object { $_.Name -eq $Found }) | Invoke-CimMethod -MethodName RenamePrinter -Arguments @{ NewPrinterName = $Name }
    return (Test-Printer $Name)
}
function Get-SpoolPath([string]$Address) {   # server and queue, without the scheme and the port
    return ($Address -replace '^https?://', '' -replace '^([^/:]+):\d+/', '$1/')
}
function Register-IppDriver {
    if (@(Get-CimInstance -Namespace root/StandardCimv2 -ClassName MSFT_PrinterDriver | Where-Object { $_.Name -eq 'Microsoft IPP Class Driver' })) { return }
    try {
        $null = Invoke-CimMethod -Namespace root/StandardCimv2 -ClassName MSFT_PrinterDriver -MethodName Add -Arguments @{ Name = 'Microsoft IPP Class Driver' }
    } catch { $null = $_ }
}
# UUIDs of the IPP devices with this address; -Similar: with another scheme or port, but not this address
function Get-SpoolUuid([string]$Url, [switch]$Similar) {
    $Path = Get-SpoolPath $Url
    foreach ($d in @(Get-IppDevice)) {
        $Urls = @(Get-PnpDeviceProperty -InstanceId $d.InstanceId -ErrorAction SilentlyContinue | ForEach-Object { $_.Data } | ForEach-Object { "$_" } | Where-Object { "$_" -like '*://*' })
        $Match = if ($Similar) { $Urls -notcontains $Url -and @($Urls | Where-Object { (Get-SpoolPath "$_") -eq $Path }).Count -gt 0 } else { $Urls -contains $Url }
        if ($Match) { ($d.InstanceId -split '\\')[-1] }
    }
}
function Add-QueueOnPort([string]$Name, [string[]]$Uuids, [string]$Location) {
    if ($Uuids.Count -eq 0) { return $false }
    $Used = @(Get-CimInstance -ClassName Win32_Printer | ForEach-Object { $_.PortName })
    $Queue = @{ Name = $Name; DriverName = 'Microsoft IPP Class Driver' }
    if ($Location) { $Queue.Location = $Location }
    foreach ($k in @(Get-ChildItem -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Print\Monitors\WSD Port\Ports' -ErrorAction SilentlyContinue)) {
        $Uuid = "$((Get-ItemProperty -LiteralPath $k.PSPath -Name 'Printer UUID' -ErrorAction SilentlyContinue).'Printer UUID')"
        if ($Uuids -notcontains $Uuid -or $Used -contains $k.PSChildName) { continue }
        Register-IppDriver
        $Queue.PortName = $k.PSChildName
        try {
            $null = Invoke-CimMethod -Namespace root/StandardCimv2 -ClassName MSFT_Printer -MethodName AddByExistingPort -Arguments $Queue
        } catch { $null = $_ }
        if (Test-Printer $Name) { return $true }
    }
    return $false
}
function Connect-SpoolPort([string]$Name, [string]$Url, [string]$Location) {
    if (-not (Add-QueueOnPort $Name @(Get-SpoolUuid $Url) $Location)) { return $false }
    $script:OnPort = $true
    return $true
}
# $script:Direct tells the caller that this way was used
function Add-DirectPrinter([string]$Name, [string]$Url, [string]$Location) {
    Register-IppDriver
    $Queue = @{ Name = $Name; PortName = $Url; DriverName = 'Microsoft IPP Class Driver' }
    if ($Location) { $Queue.Location = $Location }
    try {
        $null = Invoke-CimMethod -Namespace root/StandardCimv2 -ClassName MSFT_Printer -MethodName AddByExistingPort -Arguments $Queue
    } catch { $null = $_ }
    $script:Direct = Test-Printer $Name
    return $script:Direct
}
function Clear-OldPairing([string]$Name, [string]$Url) {
    $Old = "$Name (old)"
    if (Add-QueueOnPort $Old @(Get-SpoolUuid $Url -Similar) '') { $null = Remove-SpoolPrinter $Old ''; Start-Sleep -Seconds 3 }
}
function Repair-SpoolPrinter([string]$Name, [string]$Url, [string]$Location) {
    Register-IppDriver
    Restart-Service -Name DeviceAssociationService -Force -WarningAction SilentlyContinue -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 5
    if (Connect-SpoolPort $Name $Url $Location) { return }
    Clear-OldPairing $Name $Url
    $Uuids = @(Get-SpoolUuid $Url) + @(Get-SpoolUuid $Url -Similar)
    if ($Uuids.Count -eq 0) { return }
    Clear-SpoolPort $Uuids
    Start-Sleep -Seconds 3
}
function Test-IppSupport {   # Windows Server 2019 and older cannot set up a printer by its IPP address
    $Class = Get-CimClass -Namespace root/StandardCimv2 -ClassName MSFT_Printer -ErrorAction SilentlyContinue
    if (-not $Class) { return $true }
    $Method = @($Class.CimClassMethods | Where-Object { $_.Name -eq 'AddByAdaptivePort' })
    return [bool]@($Method | ForEach-Object { $_.Parameters } | Where-Object { $_.Name -eq 'IppURL' }).Count
}
# Windows could not install the IPP driver itself (event 215) since then: the device and the port are there, the
# queue will never come
function Test-DriverFault($Since) {
    $Filter = @{ LogName = 'Microsoft-Windows-PrintService/Admin'; Id = 215; StartTime = $Since }
    $Found = @(Get-WinEvent -FilterHashtable $Filter -MaxEvents 20 -ErrorAction SilentlyContinue | Where-Object { "$($_.Message)" -like '*Microsoft IPP Class Driver*' })
    return ($Found.Count -gt 0)
}
# Did Windows read from the printer what it can do? Then the driver keeps the state of that answer
function Test-PrinterRead([string]$Name) {
    $Path = "HKLM:\SYSTEM\CurrentControlSet\Control\Print\Printers\$Name\PrinterDriverData"
    foreach ($Try in 1..6) {
        if (Get-ItemProperty -LiteralPath $Path -Name V4_PDC_ChangeID -ErrorAction SilentlyContinue) { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}
function Add-SpoolPrinter([string]$Name, [string]$Url, [string]$Location) {
    $script:Unread = $false
    if (-not (Add-SpoolQueue $Name $Url $Location)) { return $false }
    if (-not $script:OnPort -or (Test-PrinterRead $Name)) { return $true }
    # an old IPP device or port: Windows prints over it but does not ask the printer. Once from scratch
    $Uuids = @(Get-SpoolUuid $Url)
    $null = Remove-SpoolPrinter $Name $Url
    Clear-SpoolPort $Uuids
    Start-Sleep -Seconds 5
    if (-not (Add-SpoolQueue $Name $Url $Location)) { return $false }
    $script:Unread = $script:OnPort -and -not (Test-PrinterRead $Name)
    return $true
}
function Add-SpoolQueue([string]$Name, [string]$Url, [string]$Location) {
    $script:OnPort = $false
    $script:Direct = $false
    if (-not (Test-IppSupport)) {
        if (Add-DirectPrinter $Name $Url $Location) { return $true }
        throw $TooOld
    }
    # the same printer with the other scheme under a name of Windows' own: out of the way first
    $Other = if ($Url -like 'https:*') { $Url -replace '^https:', 'http:' } else { $Url -replace '^http:', 'https:' }
    $Found = Find-SelfNamed $Name $Other
    if ($Found) { $null = Remove-SpoolPrinter $Found $Other; Start-Sleep -Seconds 3 }
    if (Rename-SelfNamed $Name $Url) { return $true }
    if (Connect-SpoolPort $Name $Url $Location) { return $true }
    $NewPrinter = @{ Name = $Name; IppURL = $Url }
    if ($Location) { $NewPrinter.Location = $Location }
    # a repair restarts the spooler: for the same printer once a day at most, if it did not help
    $Mark = Join-Path 'HKLM:\SOFTWARE\SpoolCenter\Repair' $Name
    $Day = '{0:yyyy-MM-dd}' -f (Get-Date)
    # known not to work on this computer: no waiting for Windows (it takes half a minute per printer to give up)
    $Known = Test-DriverFault (Get-Date).AddDays(-7)
    foreach ($Round in 1..2) {
        if ($Round -eq 2) {
            if ("$((Get-ItemProperty -LiteralPath $Mark -Name Day -ErrorAction SilentlyContinue).Day)" -eq $Day) { break }
            $null = New-Item -Path 'HKLM:\SOFTWARE\SpoolCenter\Repair' -Name $Name -Force
            $null = New-ItemProperty -LiteralPath $Mark -Name Day -Value $Day -PropertyType String -Force
            Repair-SpoolPrinter $Name $Url $Location
            if (Test-Printer $Name) { Remove-Item -LiteralPath $Mark -Recurse; return $true }
        }
        $Problem = $null
        $Limit = @{}
        if ($Known -and $Round -eq 1) { $Limit.OperationTimeoutSec = 6 }
        $Since = Get-Date
        try {
            $null = Invoke-CimMethod -Namespace root/StandardCimv2 -ClassName MSFT_Printer -MethodName AddByAdaptivePort -Arguments $NewPrinter @Limit
        } catch { $Problem = $_ }
        # after a repair Windows sets the device up from scratch, which takes longer on a slow computer
        $Tries = if ($Round -eq 2) { 20 } else { 5 }
        for ($Try = 1; $Try -le $Tries; $Try++) {
            $Done = (Test-Printer $Name) -or (Rename-SelfNamed $Name $Url)
            if (-not $Done -and ($Try -eq $Tries -or (Test-DriverFault $Since))) { $Done = Connect-SpoolPort $Name $Url $Location }
            if ($Done) {
                if ($Round -eq 2) { Remove-Item -LiteralPath $Mark -Recurse }
                return $true
            }
            Start-Sleep -Seconds 2
        }
    }
    if (Add-DirectPrinter $Name $Url $Location) { return $true }
    if ($Problem) { throw $Problem }
    return $false
}
function Get-WindowsBuild {
    $v = Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction SilentlyContinue
    return ('{0}.{1}' -f $v.CurrentBuild, $v.UBR)
}
function Set-DirectBuild([string]$StatePath) {
    $null = New-ItemProperty -LiteralPath $StatePath -Name DirectBuild -Value (Get-WindowsBuild) -PropertyType String -Force
}
function Rename-SpoolPrinter([string]$From, [string]$To) {
    if ((Test-Printer $To) -or -not (Test-Printer $From)) { return $false }
    $null = @(Get-CimInstance -ClassName Win32_Printer | Where-Object { $_.Name -eq $From }) | Invoke-CimMethod -MethodName RenamePrinter -Arguments @{ NewPrinterName = $To }
    return (Test-Printer $To)
}
# the printer kept aside by Update-DirectPrinter, also one left over from a run that broke off
function Remove-DirectLeftover([string]$Name, [string]$Url) {
    $Old = "$Name (old)"
    $Found = @(Get-CimInstance -ClassName Win32_Printer | Where-Object {
        $_.Name -eq $Old -and "$($_.PortName)" -like 'http*' -and (Get-SpoolPath "$($_.PortName)") -eq (Get-SpoolPath $Url) })
    if ($Found.Count -gt 0) { $null = Remove-SpoolPrinter $Old '' }
}
function Update-DirectPrinter($Printer, [string]$Url, [string]$Location, [string]$StatePath) {
    if ("$($Printer.PortName)" -notlike 'http*') { return $false }
    $Tried = "$((Get-ItemProperty -LiteralPath $StatePath -Name DirectBuild -ErrorAction SilentlyContinue).DirectBuild)"
    if ($Tried -eq (Get-WindowsBuild) -or -not (Test-IppSupport)) { return $false }
    if (@(Get-CimInstance -ClassName Win32_PrintJob).Count -gt 0 -or (Test-PrintUrl $Url)) { return $false }
    Set-DirectBuild $StatePath
    $Name = "$($Printer.Name)"
    $Old = "$Name (old)"
    if (-not (Rename-SpoolPrinter $Name $Old)) { return $false }
    $Ok = $false
    try { $Ok = (Add-SpoolPrinter $Name $Url $Location) -and -not $script:Direct } catch { $null = $_ }
    if ($Ok) { Remove-DirectLeftover $Name $Url; return $true }
    @(Get-CimInstance -ClassName Win32_Printer | Where-Object { $_.Name -eq $Name }) | Remove-CimInstance
    foreach ($Try in 1..10) {
        if (Rename-SpoolPrinter $Old $Name) { break }
        Start-Sleep -Seconds 1
    }
    return $false
}
function Get-Problem($Record) {
    $Text = "$($Record.Exception.Message)"
    if ("$($Record.FullyQualifiedErrorId)" -match 'HRESULT (0x[0-9a-fA-F]{8})') { return "$Text ($($Matches[1]))" }
    return $Text
}
"""
