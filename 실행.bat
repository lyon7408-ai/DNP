@echo off
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py
if not defined PY where python >nul 2>nul && set PY=python
if not defined PY (
  echo [ERROR] Python is not installed.
  echo 1. Download Python 3.12 from https://www.python.org/downloads/
  echo 2. In the installer, CHECK "Add python.exe to PATH", then Install.
  echo 3. Run this file again.
  pause
  exit /b 1
)
%PY% -m pip install PySide6
%PY% main.py
pause
