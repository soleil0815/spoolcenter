"""PowerShell pieces shared by the Group Policy agent (gpo.py) and the Windows script (winscript.py).

Inserted into f-string templates as a value, so the braces here are single."""

# Removes a printer completely. Windows 11 creates two devices for a printer set up by its IPP address
# (MSFT_Printer AddByAdaptivePort): the queue (class PrintQueue, SWD\PRINTENUM\...) and the IPP device
# behind it (SWD\IPP\..., named "queue @ server"). Deleting only the queue leaves the IPP device, and at
# the next start Windows builds the printer again from it. The IPP device is found by the container of
# the queue or, if the queue is already gone, by the printer address it carries - never by name alone,
# and never one whose container still has another queue. Returns the devices pnputil could not remove
# (callers wrap the result in @()).
REMOVE_PRINTER = r"""
function Remove-SpoolPrinter([string]$Name, [string]$Url) {
    $Ids = @()
    $Containers = @()
    foreach ($d in @(Get-PnpDevice -Class PrintQueue -ErrorAction SilentlyContinue | Where-Object { $_.FriendlyName -eq $Name })) {
        $Ids += $d.InstanceId
        $c = (Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data
        if ($c) { $Containers += "$c" }
    }
    @(Get-CimInstance -ClassName Win32_Printer | Where-Object { $_.Name -eq $Name }) | Remove-CimInstance
    # containers that still have a queue (another printer on the same device): their IPP device stays
    $Busy = @()
    foreach ($d in @(Get-PnpDevice -Class PrintQueue -ErrorAction SilentlyContinue | Where-Object { $_.FriendlyName -ne $Name })) {
        $c = (Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data
        if ($c) { $Busy += "$c" }
    }
    foreach ($d in @(Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -like 'SWD\IPP\*' })) {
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
# exists" - now and at every further attempt. Such a queue is recognised by the address of its IPP device
# and gets the right name.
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
    foreach ($d in @(Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -like 'SWD\IPP\*' })) {
        $Hit = $false
        foreach ($p in @(Get-PnpDeviceProperty -InstanceId $d.InstanceId -ErrorAction SilentlyContinue)) {
            if (@($p.Data) -contains $Url) { $Hit = $true }
        }
        if (-not $Hit) { continue }
        $c = "$((Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue).Data)"
        foreach ($q in @(Get-PnpDevice -Class PrintQueue -ErrorAction SilentlyContinue)) {
            if ($q.FriendlyName -eq $Name -or $q.FriendlyName -notlike '* @ *') { continue }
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
function Add-SpoolPrinter([string]$Name, [string]$Url, [string]$Location) {
    # the same printer with the other scheme under a name of Windows' own: out of the way first
    $Other = if ($Url -like 'https:*') { $Url -replace '^https:', 'http:' } else { $Url -replace '^http:', 'https:' }
    $Found = Find-SelfNamed $Name $Other
    if ($Found) { $null = Remove-SpoolPrinter $Found $Other; Start-Sleep -Seconds 3 }
    if (Rename-SelfNamed $Name $Url) { return $true }
    $NewPrinter = @{ Name = $Name; IppURL = $Url }
    if ($Location) { $NewPrinter.Location = $Location }
    $Problem = $null
    try {
        $null = Invoke-CimMethod -Namespace root/StandardCimv2 -ClassName MSFT_Printer -MethodName AddByAdaptivePort -Arguments $NewPrinter
    } catch { $Problem = $_ }
    foreach ($Try in 1..5) {
        if ((Test-Printer $Name) -or (Rename-SelfNamed $Name $Url)) { return $true }
        Start-Sleep -Seconds 2
    }
    if ($Problem) { throw $Problem }
    return $false
}
"""
