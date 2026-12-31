$ErrorActionPreference = 'Stop'
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$ModelRoot = 'D:\JARVIS\models\voice'
$WakeDir = Join-Path $ModelRoot 'wake-ru'
$TtsDir = Join-Path $ModelRoot 'xtts'
$WhisperDir = Join-Path $ModelRoot 'whisper'
New-Item -ItemType Directory -Force -Path $WakeDir, $TtsDir, $WhisperDir | Out-Null

$env:JARVIS_VOICE_MODELS_DIR = $ModelRoot
$env:JARVIS_WAKE_MODEL_DIR = $WakeDir
$env:JARVIS_WHISPER_MODEL_DIR = $WhisperDir
$env:TTS_HOME = $TtsDir
$env:HF_HOME = $TtsDir
@'
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import shutil
from huggingface_hub import hf_hub_download

root = Path(__import__("os").environ["JARVIS_WAKE_MODEL_DIR"])
archive = hf_hub_download(
    repo_id="rhasspy/vosk-models",
    filename="ru/vosk-model-small-ru-0.22.zip",
    revision="e7ac2109d134b5f2404ba95389b2fb51916d4cab",
)
with TemporaryDirectory(dir=root.parent) as temp:
    temp_path = Path(temp).resolve()
    with ZipFile(archive) as zipped:
        for item in zipped.infolist():
            if not (temp_path / item.filename).resolve().is_relative_to(temp_path):
                raise RuntimeError("Unsafe path in wake-word model archive")
        zipped.extractall(temp_path)
    model = next(temp_path.glob("vosk-model-small-ru-0.22"))
    shutil.copytree(model, root, dirs_exist_ok=True)
print("Russian wake-word model ready:", root)
'@ | & $Python -

& $Python -c 'from TTS.api import TTS; TTS("tts_models/multilingual/multi-dataset/xtts_v2")'
if ($LASTEXITCODE -ne 0) {
    throw "XTTS-v2 setup failed with exit code $LASTEXITCODE."
}

Write-Output "Voice models ready under $ProjectRoot\data\models"
