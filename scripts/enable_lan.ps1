$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ConfigDirectory = Join-Path $ProjectRoot 'config'
$ConfigPath = Join-Path $ConfigDirectory 'lan.json'
$RuleName = 'JARVIS Home LAN'

$Identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$Principal = [Security.Principal.WindowsPrincipal]::new($Identity)
if (-not $Principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script in PowerShell as Administrator. No LAN settings were changed.'
}

$PrivateProfiles = @(Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq 'Private' })
if ($PrivateProfiles.Count -eq 0) {
    throw 'Set the home network profile to Private in Windows Settings first. No LAN settings were changed.'
}

New-Item -ItemType Directory -Path $ConfigDirectory -Force | Out-Null
$Token = $null
if (Test-Path -LiteralPath $ConfigPath) {
    try {
        $StoredConfig = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json
        $Token = if ($StoredConfig.developer_code) { [string]$StoredConfig.developer_code } else { [string]$StoredConfig.token }
    } catch { $Token = $null }
}
if (-not $Token -or $Token -notmatch '^\d{6}$') {
    $RandomBytes = New-Object byte[] 4
    $Generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $Generator.GetBytes($RandomBytes)
        $RandomValue = [BitConverter]::ToUInt32($RandomBytes, 0) % 1000000
    } finally { $Generator.Dispose() }
    $Token = '{0:D6}' -f $RandomValue
}

$Rule = Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue
if (-not $Rule) {
    New-NetFirewallRule -DisplayName $RuleName -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort 8765 -Profile Private -RemoteAddress LocalSubnet | Out-Null
}

@{ developer_code = $Token } | ConvertTo-Json | Set-Content -LiteralPath $ConfigPath -Encoding UTF8
Write-Host 'BoboAI home-network access is configured.'
Write-Host "Developer code file: $ConfigPath"
Write-Host "Six-digit developer code: $Token"
Write-Host 'Restart BoboAI. Open http://<BoboAI-PC-IPv4>:8765/ on another home PC and sign in with an account.'
Write-Host 'To find the IPv4 address, run: ipconfig'
