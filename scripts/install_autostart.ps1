$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Runner = Join-Path $ProjectRoot 'scripts\run_jarvis.cmd'
$TaskName = 'BoboAI Web'
$LegacyTaskNames = @('BoboAI Voice', 'JARVIS Voice')
$CommandPrompt = Join-Path $env:WINDIR 'System32\cmd.exe'
$UserId = [Security.Principal.WindowsIdentity]::GetCurrent().Name

if (-not (Test-Path -LiteralPath $Runner)) {
    throw "BoboAI runner was not found: $Runner"
}

foreach ($LegacyTaskName in $LegacyTaskNames) {
    $LegacyTask = Get-ScheduledTask -TaskName $LegacyTaskName -ErrorAction SilentlyContinue
    if ($LegacyTask) {
        if ($LegacyTask.State -eq 'Running') { Stop-ScheduledTask -TaskName $LegacyTaskName }
        Unregister-ScheduledTask -TaskName $LegacyTaskName -Confirm:$false
    }
}

$ExistingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($ExistingTask) {
    if ($ExistingTask.State -eq 'Running') { Stop-ScheduledTask -TaskName $TaskName }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}

$RunnerCommand = '"' + $Runner + '" --no-voice'
$ActionArguments = '/c "' + $RunnerCommand + '"'
$Action = New-ScheduledTaskAction -Execute $CommandPrompt -Argument $ActionArguments -WorkingDirectory $ProjectRoot
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $UserId
$Principal = New-ScheduledTaskPrincipal -UserId $UserId -LogonType Interactive -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Principal $Principal -Settings $Settings -Description "Starts the BoboAI web API after $UserId signs in; voice is disabled." -Force | Out-Null
Write-Host "Installed '$TaskName' for $UserId. It starts BoboAI Web in one Command Prompt window; voice is disabled."
Write-Host 'Starting it now to verify the web API.'
Start-ScheduledTask -TaskName $TaskName
