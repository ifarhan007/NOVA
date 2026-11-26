# NOVA one-time setup: creates the Python environment and downloads the offline models.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
if (-not (Test-Path $py)) { winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements }
if (-not (Test-Path ".venv")) { & $py -m venv .venv }
& .venv\Scripts\python.exe -m pip install --upgrade pip -q
& .venv\Scripts\python.exe -m pip install -r requirements.txt
New-Item -ItemType Directory -Force models | Out-Null
Set-Location models
if (-not (Get-ChildItem *.gguf -EA 0)) { curl.exe -L --fail -o qwen2.5-1.5b-instruct-q4_k_m.gguf "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf" }
if (-not (Test-Path hand_landmarker.task)) { curl.exe -L --fail -o hand_landmarker.task "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task" }
if (-not (Get-ChildItem -Directory vosk-model* -EA 0)) {
  curl.exe -L --fail -o vosk.zip "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
  Expand-Archive vosk.zip -DestinationPath . -Force; Remove-Item vosk.zip
}
Set-Location $PSScriptRoot
# natural voices (Piper) and accurate hearing (Whisper), from the official Hugging Face repositories
& .venv\Scripts\python.exe -c @"
import os
from huggingface_hub import hf_hub_download, snapshot_download
for v in ['en/en_GB/alan/medium/en_GB-alan-medium', 'en/en_US/amy/medium/en_US-amy-medium']:
    for ext in ('.onnx', '.onnx.json'):
        hf_hub_download('rhasspy/piper-voices', v + ext, local_dir=os.path.join('models', 'piper'))
for size in ['base.en', 'tiny.en']:
    snapshot_download('Systran/faster-whisper-' + size, local_dir=os.path.join('models', 'whisper', size))
"@
# the AI brain (Ollama). Install Ollama from https://ollama.com first if it isn't installed.
$ollama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe"
if (Test-Path $ollama) { & $ollama pull qwen3:1.7b } else { Write-Host "Install Ollama from https://ollama.com, then run: ollama pull qwen3:1.7b" }
Write-Host "NOVA setup complete. Double-click NOVA.bat to start."
