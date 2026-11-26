@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo NOVA is not set up yet. Running setup...
  powershell -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
)
start "" ".venv\Scripts\pythonw.exe" main.py
