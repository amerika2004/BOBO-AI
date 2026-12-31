$ErrorActionPreference = 'Stop'
foreach ($TaskName in @('BoboAI Web', 'BoboAI Voice', 'JARVIS Voice')) {
    $Task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($Task) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Removed '$TaskName'."
    }
}
