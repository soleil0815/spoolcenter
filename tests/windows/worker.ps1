param([string]$Mode, [string]$Log, [string]$Id, [string]$Go)
$ErrorActionPreference = 'Stop'
$Fail = 0; $Lost = 0; $Msg = @{}
while (-not (Test-Path $Go)) { }
foreach ($n in 1..6) {
    $Done = $false
    foreach ($Try in 1..10) {
        try {
            if ($Mode -eq 'add') { Add-Content -Path $Log -Value "$Id $n" -Encoding UTF8 } else { "$Id $n" | Out-File -FilePath $Log -Append -Encoding utf8 }
            $Done = $true; break
        } catch { $Fail++; $Msg["$($_.Exception.GetType().Name): $($_.Exception.Message)"] = 1; Start-Sleep -Milliseconds 200 }
    }
    if (-not $Done) { $Lost++ }
    Start-Sleep -Milliseconds 20
}
"$Mode $Id failed tries $Fail lost lines $Lost $($Msg.Keys -join ' | ')"
