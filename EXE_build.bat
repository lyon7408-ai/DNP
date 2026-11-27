@echo off
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py
if not defined PY where python >nul 2>nul && set PY=python
if not defined PY (
  echo [ERROR] Python is not installed. Install Python 3.12 from https://www.python.org/downloads/
  echo CHECK "Add python.exe to PATH" in the installer, then run this file again.
  pause
  exit /b 1
)
%PY% -m pip install PySide6 pyinstaller
%PY% -m PyInstaller --noconfirm --onefile --windowed --name PCB_DRILL_MASTER main.py
pause
