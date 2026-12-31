$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$requiredFiles = @(
    "src\jarvis\accounts.py",
    "src\jarvis\memory\store.py",
    "src\jarvis\api.py",
    "tests\test_memory.py"
)
if (!(Test-Path -LiteralPath $python)) { throw "Python environment not found: $python" }
foreach ($relative in $requiredFiles) {
    $path = Join-Path $root $relative
    if (!(Test-Path -LiteralPath $path)) { throw "Account-isolation source file not found: $path" }
}
$env:PYTHONPATH = Join-Path $root "src"
Push-Location $root
try {
    Write-Host "`n=== ACCOUNT ISOLATION: SYNTAX ===" -ForegroundColor Cyan
    & $python -m py_compile src\jarvis\accounts.py src\jarvis\memory\store.py src\jarvis\api.py tests\test_memory.py
    if ($LASTEXITCODE -ne 0) { throw "Python syntax check failed." }
    Write-Host "`n=== ACCOUNT ISOLATION: TESTS ===" -ForegroundColor Cyan
    & $python -m unittest discover -s tests -p test_memory.py -v
    if ($LASTEXITCODE -ne 0) { throw "Account-isolation tests failed." }
    Write-Host "`nACCOUNT ISOLATION IS PRESENT AND TESTED." -ForegroundColor Green
    Write-Host "No source patch or database reset was performed."
    Write-Host "SQLite schema migration runs when BoboAI opens the database."
}
finally { Pop-Location }
