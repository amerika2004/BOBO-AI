$ErrorActionPreference = "Stop"

$Exe = "C:\Caddy\caddy.exe"
$Cfg = "C:\Caddy\Caddyfile"

try {
    $Existing = @(Get-CimInstance Win32_Process |
        Where-Object { $_.Name -eq "caddy.exe" })

    $Matching = @($Existing | Where-Object {
        $_.CommandLine -and
        $_.CommandLine.IndexOf(
            $Cfg,
            [StringComparison]::OrdinalIgnoreCase
        ) -ge 0
    })

    if ($Matching.Count -gt 0) {
        Write-Host "Caddy already running."
        $CaddyProcessId = $Matching[0].ProcessId
    }
    else {
        if ($Existing.Count -gt 0) {
            throw "Another Caddy instance is running."
        }

        Write-Host "Validating Caddy configuration..."

        $Output = & $Exe validate --config $Cfg --adapter caddyfile 2>&1
        $ExitCode = $LASTEXITCODE

        if ($ExitCode -ne 0) {
            $Output | ForEach-Object { Write-Host $_ }
            throw "Caddy validation failed. Exit code: $ExitCode"
        }

        Write-Host "Configuration valid."

        $Process = Start-Process `
            -FilePath $Exe `
            -ArgumentList "run --config `"$Cfg`"" `
            -WorkingDirectory "C:\Caddy" `
            -WindowStyle Hidden `
            -PassThru

        $CaddyProcessId = $Process.Id
        Write-Host "Caddy starting. PID: $CaddyProcessId"
    }

    $Ready = $false

    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 1

        if (!(Get-Process -Id $CaddyProcessId -ErrorAction SilentlyContinue)) {
            throw "Caddy stopped unexpectedly."
        }

        $Listeners = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue)

        $Port80 = @($Listeners | Where-Object {
            $_.LocalPort -eq 80 -and $_.OwningProcess -eq $CaddyProcessId
        }).Count -gt 0

        $Port443 = @($Listeners | Where-Object {
            $_.LocalPort -eq 443 -and $_.OwningProcess -eq $CaddyProcessId
        }).Count -gt 0

        if ($Port80 -and $Port443) {
            $Ready = $true
            break
        }
    }

    if (!$Ready) {
        throw "Caddy ports 80/443 did not become ready."
    }

    Write-Host "CADDY READY: HTTP 80 / HTTPS 443" -ForegroundColor Green
    exit 0
}
catch {
    Write-Host "CADDY STARTUP ERROR: $_" -ForegroundColor Red
    exit 1
}