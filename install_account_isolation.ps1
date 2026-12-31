$ErrorActionPreference = "Stop"
$installer = Join-Path $PSScriptRoot "scripts\install_account_isolation.ps1"
if (!(Test-Path -LiteralPath $installer)) {
    throw "BoboAI account-isolation verifier not found: $installer"
}
& $installer
if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
