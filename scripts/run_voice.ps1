$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$ModelRoot = 'D:\JARVIS\models'
$Model = if ($env:JARVIS_MODEL) { $env:JARVIS_MODEL } else { 'qwen3:8b' }
$OllamaUrl = if ($env:JARVIS_OLLAMA_URL) { $env:JARVIS_OLLAMA_URL.TrimEnd('/') } else { 'http://127.0.0.1:11434' }
$ApiUrl = 'http://127.0.0.1:8765'

if (-not (Test-Path -LiteralPath $Python)) {
    throw "BoboAI virtual environment was not found: $Python"
}

$env:PYTHONPATH = Join-Path $ProjectRoot 'src'
$env:OLLAMA_MODELS = Join-Path $ModelRoot 'ollama'
$env:JARVIS_VOICE_MODELS_DIR = Join-Path $ModelRoot 'voice'
$env:JARVIS_WAKE_MODEL_DIR = Join-Path $ModelRoot 'voice\wake-ru'
$env:JARVIS_WHISPER_MODEL_DIR = Join-Path $ModelRoot 'voice\whisper'
$env:TTS_HOME = Join-Path $ModelRoot 'voice\xtts'
$env:HF_HOME = $env:TTS_HOME
$LanConfigPath = Join-Path $ProjectRoot 'config\lan.json'
if (Test-Path -LiteralPath $LanConfigPath) {
    $LanConfig = Get-Content -LiteralPath $LanConfigPath -Raw | ConvertFrom-Json
    $DeveloperCode = if ($LanConfig.developer_code) { [string]$LanConfig.developer_code } else { [string]$LanConfig.token }
    if ($DeveloperCode -notmatch '^\d{6}$') {
        throw "Invalid BoboAI developer code configuration: $LanConfigPath"
    }
    $env:JARVIS_HOST = '0.0.0.0'
    $env:JARVIS_DEVELOPER_CODE = $DeveloperCode
    Write-Host 'BoboAI home-network mode enabled; users sign in with their own accounts.'
} else {
    $env:JARVIS_HOST = '127.0.0.1'
    Remove-Item Env:JARVIS_DEVELOPER_CODE -ErrorAction SilentlyContinue
}
Write-Host "BoboAI startup: waiting for Ollama at $OllamaUrl ..."
$Deadline = (Get-Date).AddMinutes(3)
$Ready = $false
while ((Get-Date) -lt $Deadline) {
    try {
        $Tags = Invoke-RestMethod -Uri "$OllamaUrl/api/tags" -TimeoutSec 3
        $Ready = [bool]($Tags.models | Where-Object { $_.name -eq $Model })
        if ($Ready) { break }
        Write-Host "Ollama is responding, waiting for model $Model ..."
    } catch {
        Write-Host 'Ollama is not ready yet; retrying in 5 seconds.'
    }
    Start-Sleep -Seconds 5
}

if (-not $Ready) {
    throw "Ollama or model '$Model' did not become available within 3 minutes."
}

Write-Host "Ollama found $Model. Loading it into GPU memory before voice startup..."
$WarmRequest = @{
    model = $Model
    messages = @(@{ role = 'user'; content = 'Reply with one word: ready.' })
    stream = $false
    think = $false
    keep_alive = -1
    options = @{ num_ctx = 4096; num_predict = 16 }
} | ConvertTo-Json -Depth 5
try {
    Invoke-RestMethod -Uri "$OllamaUrl/api/chat" -Method Post `
        -ContentType 'application/json' -Body $WarmRequest -TimeoutSec 180 | Out-Null
} catch {
    throw "Could not warm Ollama model '$Model': $($_.Exception.Message)"
}

Write-Host 'Ollama is ready and warm. Starting BoboAI Voice. Keep this window open.'
Set-Location -LiteralPath $ProjectRoot

$ChatReady = $false
$ExpectedAuth = 'true'
try {
    $ChatPage = Invoke-WebRequest -Uri "$ApiUrl/" -UseBasicParsing -TimeoutSec 2
    $ChatReady = $ChatPage.StatusCode -eq 200 -and $ChatPage.Content.Contains('BoboAI') `
        -and $ChatPage.Headers['X-BoboAI-Auth-Required'] -eq $ExpectedAuth
} catch {
    $ChatReady = $false
}

if (-not $ChatReady) {
    $env:JARVIS_PORT = '8765'
    $ApiStdout = Join-Path $ProjectRoot 'logs\api.stdout.log'
    $ApiStderr = Join-Path $ProjectRoot 'logs\api.stderr.log'
    $ApiProcess = Start-Process -FilePath $Python -ArgumentList '-m jarvis' `
        -WorkingDirectory $ProjectRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $ApiStdout -RedirectStandardError $ApiStderr
    for ($Attempt = 0; $Attempt -lt 12; $Attempt++) {
        Start-Sleep -Seconds 1
        try {
            $ChatPage = Invoke-WebRequest -Uri "$ApiUrl/" -UseBasicParsing -TimeoutSec 2
            if ($ChatPage.StatusCode -eq 200 -and $ChatPage.Content.Contains('BoboAI') `
                -and $ChatPage.Headers['X-BoboAI-Auth-Required'] -eq $ExpectedAuth) {
                $ChatReady = $true
                break
            }
        } catch {
            if ($ApiProcess.HasExited) { break }
        }
    }
}

if ($ChatReady) {
    Write-Host "BoboAI Chat is ready at $ApiUrl/"
} else {
    Write-Host 'BoboAI Voice will continue; the Chat API did not become ready. Check logs\api.stderr.log.'
}

& $Python -m jarvis.voice
exit $LASTEXITCODE
