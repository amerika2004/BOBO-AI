$ErrorActionPreference = 'Stop'
$Identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$Principal = [Security.Principal.WindowsPrincipal]::new($Identity)
if (-not $Principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script in PowerShell as Administrator. No LAN settings were changed.'
}

$ConfigPath = Join-Path (Split-Path -Parent $PSScriptRoot) 'config\lan.json'
$RuleName = 'JARVIS Home LAN'
Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Remove-Item -LiteralPath $ConfigPath -Force -ErrorAction SilentlyContinue
Write-Host 'BoboAI home-network access is disabled. Restart BoboAI to use this PC only.'
