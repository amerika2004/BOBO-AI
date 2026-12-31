$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv/Scripts/python.exe"
& $python -m pip install -e "${root}[face]"
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
& $python (Join-Path $PSScriptRoot "download_face_model.py")
if ($LASTEXITCODE -ne 0) { throw "Model installation failed." }
