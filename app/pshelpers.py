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
