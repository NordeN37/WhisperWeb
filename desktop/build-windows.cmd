@echo off
setlocal
cd /d "%~dp0.."
if not exist .venv\Scripts\python.exe py -3.13 -m venv .venv || exit /b 1
.venv\Scripts\python.exe -m pip install -r desktop\requirements-build.txt || exit /b 1
.venv\Scripts\python.exe desktop\build.py || exit /b 1
echo Built: dist-desktop\Whisper Desktop\Whisper Desktop.exe
