$ErrorActionPreference = "Stop"

$root = "D:\myLLM"
$python = "$root\.venv\Scripts\python.exe"
$patch = "$root\backups\account_isolation_20261230_130011\apply_patch.py"

if (!(Test-Path $python)) { throw "Python not found" }
if (!(Test-Path $patch)) { throw "Patch not found" }

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$backup = "$root\backups\account_isolation_retry_$stamp"
New-Item -ItemType Directory -Path $backup -Force | Out-Null

$sourceFiles = @(
    "$root\src\jarvis\memory\store.py",
    "$root\tests\test_memory.py"
)

foreach ($file in $sourceFiles) {
    if (!(Test-Path $file)) {
        throw "Source file not found: $file"
    }
}

Write-Host "`n=== APPLYING PATCH ===" -ForegroundColor Cyan

& $python $patch $backup
if ($LASTEXITCODE -ne 0) {
    throw "Patch application failed"
}

try {
    Write-Host "`n=== PYTHON SYNTAX CHECK ===" -ForegroundColor Cyan

    & $python -m py_compile `
        "$root\src\jarvis\memory\store.py" `
        "$root\tests\test_memory.py"

    if ($LASTEXITCODE -ne 0) {
        throw "Python syntax check failed"
    }

    Write-Host "`n=== MEMORY ISOLATION TESTS ===" -ForegroundColor Cyan

    $env:PYTHONPATH = "$root\src"

    Push-Location $root
    try {
        & $python -m unittest discover -s tests -p test_memory.py -v

        if ($LASTEXITCODE -ne 0) {
            throw "Unit tests failed"
        }
    }
    finally {
        Pop-Location
    }

    Write-Host "`nPATCH AND TESTS PASSED" -ForegroundColor Green
    Write-Host "Backup: $backup"
    Write-Host "Database migration has not been started."
}
catch {
    Write-Host "`nRESTORING SOURCE FILES..." -ForegroundColor Red

    Copy-Item "$backup\store.py" "$root\src\jarvis\memory\store.py" -Force
    Copy-Item "$backup\test_memory.py" "$root\tests\test_memory.py" -Force

    throw "Sources restored. Backup: $backup. Error: $_"
}