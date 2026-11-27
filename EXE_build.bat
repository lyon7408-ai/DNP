@echo off
rem PCB DRILL MASTER - Windows EXE build
rem Result: dist\PCB_DRILL_MASTER.exe  (single file, no console window)
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY where python >nul 2>nul && set PY=python
if not defined PY (
  echo [ERROR] Python is not installed. Install Python 3.12 from https://www.python.org/downloads/
  echo CHECK "Add python.exe to PATH" in the installer, then run this file again.
  pause
  exit /b 1
)

rem Build in a separate virtual environment so the system Python stays clean
if not exist .buildenv\Scripts\python.exe (
  echo [1/3] Creating build environment...
  %PY% -m venv .buildenv || goto :fail
)
set VPY=.buildenv\Scripts\python.exe

echo [2/3] Installing PySide6 6.12.0 / PyInstaller 6.22.3 ...
%VPY% -m pip install --disable-pip-version-check -q --upgrade pip || goto :fail
%VPY% -m pip install --disable-pip-version-check -q PySide6==6.12.0 pyinstaller==6.22.3 || goto :fail

echo [3/3] Building EXE...
%VPY% -m PyInstaller --noconfirm --clean --onefile --windowed --icon icon.ico --name PCB_DRILL_MASTER main.py || goto :fail

echo.
echo [OK] Build complete: %~dp0dist\PCB_DRILL_MASTER.exe
pause
exit /b 0

:fail
echo.
echo [ERROR] Build failed. Check the messages above.
pause
exit /b 1
