@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "AME_RELAY=%~dp0..\relay"
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\pythonw.exe" exit /b 2
if /i "%~1"=="--check" (
  ".venv\Scripts\python.exe" -X utf8 -c "import panel, session, voice_engine, audio_io, hearing; print('Ame Voice OK')"
  exit /b
)
start "" ".venv\Scripts\pythonw.exe" -X utf8 "panel.py"
