foreach ($Mode in 'add', 'out') {
    $Stat = @{ rounds = 0; clash = 0; lost = 0; missing = 0 }; $Seen = @{}
    foreach ($r in 1..60) {
        $d = New-Item -ItemType Directory "$env:TEMP\p-$Mode-$r"; $Log = "$d\agent.log"; 'first' | Set-Content $Log -Encoding UTF8
        $ps = 1..2 | ForEach-Object { Start-Process powershell.exe -ArgumentList "-NoProfile -ExecutionPolicy RemoteSigned -File `"$PSScriptRoot\worker.ps1`" $Mode `"$Log`" w$_ `"$d\go`"" -RedirectStandardOutput "$d\o$_.txt" -NoNewWindow -PassThru }
        Start-Sleep -Milliseconds 1500; $null = New-Item "$d\go"
        $ps | Wait-Process
        $Stat.rounds++
        $Lines = @(Get-Content $Log | Where-Object { $_ -match '^w\d \d$' }).Count
        if ($Lines -ne 12) { $Stat.missing++ }
        $o = Get-Content "$d\o1.txt", "$d\o2.txt"
        if ($o -match 'failed tries [1-9]') { $Stat.clash++ }
        if ($o -match 'lost lines [1-9]') { $Stat.lost++; "round ${r}: $Lines of 12"; $o }
        $o | ForEach-Object { ($_ -replace '^.*lost lines \d+ ', '') -split ' \| ' } | Where-Object { $_ } | ForEach-Object { $Seen[($_ -replace "'.*'", "FILE")]++ }
    }
    "RESULT $Mode rounds $($Stat.rounds), with a clash $($Stat.clash), with lost lines $($Stat.lost), file incomplete $($Stat.missing)"
    $Seen.GetEnumerator() | ForEach-Object { "  $($_.Value)x $($_.Key)" }
}
