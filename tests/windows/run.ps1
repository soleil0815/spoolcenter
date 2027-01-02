# Runs the real Group Policy agent on a real Windows (Windows PowerShell 5.1, administrator) against
# tests/windows/server.py: set up over http, print, switch to https, run as SYSTEM through the scheduled
# task, remove again. Ends with exit code 1 when something is not as it should be.
param([string]$Agent, [string]$Requests)
$Name = 'Printer Room 1'
$Policy = 'HKLM:\SOFTWARE\Policies\SpoolCenter'
$script:Bad = 0
function Assert([string]$What, [bool]$Ok) { if ($Ok) { "  ok      $What" } else { "  FAILED  $What"; $script:Bad++ } }
function Names { @(Get-CimInstance Win32_Printer | ForEach-Object Name) }
function Devices { @(Get-PnpDevice | Where-Object InstanceId -like 'SWD\IPP\*') }
function Address { @(Devices | ForEach-Object { (Get-PnpDeviceProperty -InstanceId $_.InstanceId -ErrorAction SilentlyContinue).Data } | Where-Object { "$_" -like '*://localhost*' } | ForEach-Object { "$_".ToLower() } | Select-Object -Unique) -join ' ' }
# prints a page and returns the port of the server it arrived at. An IPP device Windows has known with both
# addresses keeps both, and Windows then prefers https - so what counts is where the document really goes
function PrintedTo {
    $Before = @(Select-String $Requests -Pattern DOCUMENT).Count
    'Test page' | Out-Printer -Name $Name
    for ($i = 0; $i -lt 60; $i++) {
        $Lines = @(Select-String $Requests -Pattern DOCUMENT)
        if ($Lines.Count -gt $Before) { Start-Sleep 3; return ($Lines[-1].Line -split ' ')[1] }
        Start-Sleep 1
    }
    return 'nothing arrived'
}
# right after a printer was set up Windows may still answer with "unspecified failure"
function TwoSided([string]$Printer) {
    foreach ($Try in 1..10) {
        if ((Get-PrintConfiguration -PrinterName $Printer -ErrorAction SilentlyContinue).PrintCapabilitiesXML -match 'TwoSided') { return $true }
        Start-Sleep 2
    }
    return $false
}
function Run([string]$What) {
    Write-Host "--- $What"
    $script:Out = & powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File $Agent 2>&1 | Out-String
    Write-Host $script:Out
    Write-Host "  address: $(Address)"
}
"Windows $([Environment]::OSVersion.Version), driver at the start: $(@(Get-CimInstance Win32_PrinterDriver | Where-Object Name -like 'Microsoft IPP Class*').Count)"
$Start = Get-Date

$null = New-Item "$Policy\Printers" -Force
Set-ItemProperty $Policy Server 'localhost'
Set-ItemProperty $Policy PrintPort 631 -Type DWord
Set-ItemProperty $Policy InfoUrl 'http://localhost:631/printers.json'
Set-ItemProperty "$Policy\Printers" 'Lexmark-XC9235' ''

Run 'set up'
Assert 'the printer has the name from Spool Center' ((Names) -contains $Name)
Assert 'and no second one under a name of Windows' (-not ((Names) -like '*Lexmark*') -and -not ((Names) -like '*IPP*'))
Assert 'no error in the log' ($Out -match 'errors: 0')
Run 'nothing to do'
Assert 'the second run changes nothing' ($Out -match "OK: $Name")

'Test page' | Out-Printer -Name $Name
for ($i = 0; $i -lt 60 -and -not (Select-String $Requests -Pattern DOCUMENT -Quiet); $i++) { Start-Sleep 1 }
Assert 'a print job arrives' (Select-String $Requests -Pattern DOCUMENT -Quiet)

# back and forth, printed on each time: this is what used to end in "already exists"
foreach ($Round in 1..2) {
    foreach ($Way in @{ Port = 632; Encrypted = 1; Scheme = 'https:' }, @{ Port = 631; Encrypted = 0; Scheme = 'http:' }) {
        Set-ItemProperty $Policy PrintPort $Way.Port -Type DWord
        Set-ItemProperty $Policy Encrypted $Way.Encrypted -Type DWord
        Run "switch to $($Way.Scheme) (round $Round)"
        Assert "set up with $($Way.Scheme)" (((Names) -contains $Name) -and $Out -match "NEW: $Name -> $($Way.Scheme)" -and $Out -match 'errors: 0')
        $To = PrintedTo
        Assert "a page arrives, encrypted where it has to be (port $To)" ($To -eq '632' -or ($Way.Encrypted -eq 0 -and $To -eq '631'))
    }
}
Set-ItemProperty $Policy PrintPort 632 -Type DWord
Set-ItemProperty $Policy Encrypted 1 -Type DWord
Run 'switch to https'
Assert 'the printer is there, set up with https' (((Names) -contains $Name) -and $Out -match "NEW: $Name -> https:")
Assert 'one IPP device, the old one is gone' (@(Devices).Count -eq 1)

"--- as SYSTEM through the scheduled task, printer removed by hand"
Get-CimInstance Win32_Printer | Where-Object Name -eq $Name | Remove-CimInstance
$Log = "$env:SystemRoot\Logs\SpoolCenter\agent.log"
$Before = @(Get-Content $Log).Count
schtasks.exe /Run /TN '\Spool Center\Printers'
for ($i = 0; $i -lt 90 -and -not ((Get-Content $Log | Select-Object -Skip $Before) -match 'errors:'); $i++) { Start-Sleep 1 }
Get-Content $Log | Select-Object -Skip $Before
Assert 'the task set it up again' ((Names) -contains $Name)

'Test page' | Out-Printer -Name $Name
Start-Sleep 12
"--- deleted without the agent after printing: Windows keeps port and pairing (what agent 4 and people leave)"
Get-CimInstance Win32_Printer | Where-Object Name -eq $Name | Remove-CimInstance
Devices | ForEach-Object { $null = pnputil /remove-device $_.InstanceId }
Run 'repair'
Assert 'the printer is back' (((Names) -contains $Name) -and $Out -match 'errors: 0')
Assert 'and prints with https' ((PrintedTo) -eq '632')

'Test page' | Out-Printer -Name $Name
Start-Sleep 12
"--- the same, but the address has changed meanwhile: the old pairing must not be used"
Get-CimInstance Win32_Printer | Where-Object Name -eq $Name | Remove-CimInstance
Set-ItemProperty $Policy PrintPort 631 -Type DWord
Set-ItemProperty $Policy Encrypted 0 -Type DWord
Run 'pairing for https, http wanted'
Assert 'set up, with http' (((Names) -contains $Name) -and $Out -match 'errors: 0')
Assert 'and prints' ((PrintedTo) -like '63?')
Assert 'nothing else is left' (-not ((Names) -like '* (new)*') -and @(Devices).Count -eq 1)
'Test page' | Out-Printer -Name $Name
Start-Sleep 12
"--- IPP device and port there, no queue (also when Windows cannot install it)"
Get-CimInstance Win32_Printer | Where-Object Name -eq $Name | Remove-CimInstance
Run 'queue on the port that is there'
Assert 'Windows knows two-sided printing' (TwoSided $Name)
Assert 'the queue is back at once' (((Names) -contains $Name) -and $Out -match 'errors: 0')
Assert 'and prints' ((PrintedTo) -like '63?')
Set-ItemProperty $Policy PrintPort 632 -Type DWord
Set-ItemProperty $Policy Encrypted 1 -Type DWord
$Before = @(Get-Content $Log).Count
schtasks.exe /Run /TN '\Spool Center\Printers'
Run 'two runs at the same time, the address has changed'
for ($i = 0; $i -lt 90 -and @((Get-Content $Log | Select-Object -Skip $Before) -match 'Done, errors').Count -lt 2; $i++) { Start-Sleep 1 }
$Lines = @(Get-Content $Log | Select-Object -Skip $Before); $Lines
Assert 'both ran through without an error' (@($Lines -match 'Done, errors: 0').Count -eq 2)
Assert 'and it prints with https' ((PrintedTo) -eq '632')
Assert 'one of them renewed the printer, there is one' (@($Lines -cmatch '  NEW: ').Count -eq 1 -and @((Names) -eq $Name).Count -eq 1 -and @(Devices).Count -eq 1)

Remove-Item "$Policy\Printers" -Recurse
Run 'removed from the policy'
function State { "  printers: $((Names) -join '; ')"; "  devices: $(@(Devices | ForEach-Object InstanceId) -join '; ')"; "  registry: $(@(Get-ChildItem 'HKLM:\SYSTEM\CurrentControlSet\Control\Print\Printers', 'HKLM:\SYSTEM\CurrentControlSet\Control\Print\Monitors\WSD Port\Ports' | ForEach-Object PSChildName) -join '; ')" }
State; Start-Sleep 10; State
Assert 'printer and IPP device are gone' (-not ((Names) -contains $Name) -and @(Devices).Count -eq 0)
$Ports = @(Get-ChildItem 'HKLM:\SYSTEM\CurrentControlSet\Control\Print\Monitors\WSD Port\Ports' -ErrorAction SilentlyContinue)
Assert 'and no port is left' ($Ports.Count -eq 0)

"--- the name of the queue is taken by a printer added by hand"
Add-Printer -Name 'Lexmark-XC9235' -DriverName 'Microsoft IPP Class Driver' -PortName 'FILE:'
Set-ItemProperty $Policy AllShared 1 -Type DWord
Run 'every shared printer, no list in the policy'
Assert 'set up without a list' (((Names) -contains $Name) -and $Out -match 'errors: 0')
Assert 'the other one is untouched, no copy is left' (((Names) -contains 'Lexmark-XC9235') -and -not ((Names) -like '*(Copy*'))
"--- what agent 5 left: a copy Windows named, unknown to the agent"
Get-CimInstance Win32_Printer | Where-Object Name -eq $Name | Invoke-CimMethod -MethodName RenamePrinter -Arguments @{ NewPrinterName = 'Lexmark-XC9235 (Copy 1)' } | Out-Null
Remove-Item 'HKLM:\SOFTWARE\SpoolCenter\Agent\Printers' -Recurse
Run 'take over the copy'
Assert 'it has the right name again' (((Names) -contains $Name) -and -not ((Names) -like '*(Copy*') -and $Out -match 'errors: 0')
Remove-Printer -Name 'Lexmark-XC9235'
"--- three printers: each new one must leave the others alone"
$null = New-Item "$PSScriptRoot\more" -ItemType File
Set-ItemProperty $Policy AllShared 0 -Type DWord
$null = New-Item "$Policy\Printers" -Force
$Three = 'Printer Room 1', 'Printer Room 6', 'Printer Room 7'
foreach ($n in 5, 6, 7) { Set-ItemProperty "$Policy\Printers" "Lexmark-XC923$n" '' }
Run 'three printers'
Assert 'all three are there' (@($Three | Where-Object { (Names) -contains $_ }).Count -eq 3 -and $Out -match 'errors: 0')
Run 'three printers, second run'
Assert 'nothing to do' (([regex]::Matches($Out, '  OK: ')).Count -eq 3 -and $Out -match 'errors: 0')
Start-Sleep 20
Assert 'and they stay' (@($Three | Where-Object { (Names) -contains $_ }).Count -eq 3 -and @(Devices).Count -eq 3)
"--- Windows has not read what the printer can do: once from scratch, the others stay"
$AgentText = [IO.File]::ReadAllText($Agent)
$Unread = "$PSScriptRoot\unread.ps1"
# every new queue counts as "put on the port by the agent" and never as read: must go through the clean-up
$Text = $AgentText.Replace('V4_PDC_ChangeID', 'NoSuchValue').Replace('$script:OnPort = $false', '$script:OnPort = $true')
[IO.File]::WriteAllText($Unread, $Text, (New-Object Text.UTF8Encoding $true))
Get-CimInstance Win32_Printer | Where-Object Name -eq 'Printer Room 6' | Remove-CimInstance
Start-Sleep 5
$Agent, $Keep = $Unread, $Agent
Run 'set up, cleaned up, set up again'
$Agent = $Keep
Assert 'the clean-up ran' ($Out -match 'NOTE: Windows did not read from Printer Room 6' -and $Out -match 'NEW: Printer Room 6')
Assert 'all three are there, with two-sided printing' (@($Three | Where-Object { (Names) -contains $_ -and (TwoSided $_) }).Count -eq 3 -and $Out -match 'errors: 0')
"--- the older internet port, the last way"
$null = Install-WindowsFeature Internet-Print-Client
Restart-Service Spooler -Force; Start-Sleep 5
$Old = "$PSScriptRoot\old-windows.ps1"
[IO.File]::WriteAllText($Old, ($AgentText -replace "'IppURL' \}\)\.Count", "'NoSuch' }).Count"), (New-Object Text.UTF8Encoding $true))
Get-CimInstance Win32_Printer | Where-Object Name -eq 'Printer Room 7' | Remove-CimInstance
Start-Sleep 5
$Agent, $Keep = $Old, $Agent
Run 'as on Windows Server 2019'
$Agent = $Keep
Assert 'set up over the address as port' ($Out -match 'NOTE: Printer Room 7' -and (Get-CimInstance Win32_Printer | Where-Object Name -eq 'Printer Room 7').PortName -like 'https://*')
$Name = 'Printer Room 7'
Assert 'and prints' ((PrintedTo) -eq '632')
function PortOf([string]$Printer) { return "$((Get-CimInstance Win32_Printer | Where-Object Name -eq $Printer).PortName)" }
"--- Windows was updated and knows printers by address now"
$State = 'HKLM:\SOFTWARE\SpoolCenter\Agent\Printers\Printer Room 7'
Assert 'the state of Windows was noted' ((Get-ItemProperty $State).DirectBuild -match '^\d+\.\d+$')
Run 'same state of Windows: no attempt'
Assert 'left alone' ($Out -match 'OK: Printer Room 7' -and (PortOf $Name) -like 'https://*')
# an attempt that fails: nothing of the normal way works
$Broken = "$PSScriptRoot\broken.ps1"
[IO.File]::WriteAllText($Broken, $AgentText.Replace('-MethodName AddByAdaptivePort', '-MethodName NoSuch'), (New-Object Text.UTF8Encoding $true))
Remove-ItemProperty $State DirectBuild
$Agent, $Keep = $Broken, $Agent
Run 'the attempt fails'
$Agent = $Keep
"  noted after the attempt: $((Get-ItemProperty $State).DirectBuild)"
Assert 'the printer that worked is still there' ($Out -match 'OK: Printer Room 7' -and $Out -match 'errors: 0' -and (PortOf $Name) -like 'https://*' -and -not ((Names) -like '* (new)*'))
Assert 'and still prints' ((PrintedTo) -eq '632')
Set-ItemProperty $State DirectBuild '20348.1'
"  waiting jobs: $(@(Get-CimInstance Win32_PrintJob | ForEach-Object { "$($_.Name) $($_.JobStatus)" }) -join '; ')"
Run 'after an update'
Assert 'switched to the normal way' ($Out -match 'SWITCHED: Printer Room 7' -and (PortOf $Name) -like 'WSD-*' -and (TwoSided $Name))
Assert 'nothing of the old one is left, the others are there' (-not ((Names) -like '* (new)*') -and @($Three | Where-Object { (Names) -contains $_ }).Count -eq 3)
Assert 'and prints' ((PrintedTo) -eq '632')
Run 'afterwards'
Assert 'nothing to do' (([regex]::Matches($Out, '  OK: ')).Count -eq 3 -and $Out -match 'errors: 0')
$Name = 'Printer Room 1'
"--- uninstall"
$Out = & powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File $Agent -Uninstall 2>&1 | Out-String; $Out
Assert 'printers and tasks are gone' (-not ((Names) -like 'Printer Room*') -and @(Get-ScheduledTask -TaskPath '\Spool Center\' -ErrorAction SilentlyContinue).Count -eq 0)

"--- Windows event log: scripts Windows finds suspicious (event 4104, warning)"
$Events = @(Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-PowerShell/Operational'; Id = 4104; Level = 3; StartTime = $Start } -ErrorAction SilentlyContinue |
    Where-Object { $_.Message -match 'SpoolCenter|Spool Center' -and $_.Message -notmatch 'tests.windows' })
$Events | Select-Object -First 3 | ForEach-Object { $_.Message.Substring(0, [Math]::Min(600, $_.Message.Length)) }
Assert 'the agent caused none' ($Events.Count -eq 0)
"--- requests"
Get-Content $Requests
"failed: $script:Bad"
exit [int]($script:Bad -gt 0)
