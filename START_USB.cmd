@echo off
setlocal
cd /d "%~dp0"
set "VENV=%LOCALAPPDATA%\SSN.music\usb-companion-venv"
if not exist "%VENV%\Scripts\python.exe" (
  py -3.13 -m venv "%VENV%"
  if errorlevel 1 goto error
)
"%VENV%\Scripts\python.exe" -c "import importlib.metadata as m; assert m.version('pymobiledevice3')=='11.67.2'" >nul 2>nul
if errorlevel 1 (
  echo Installing USB Companion dependencies from PyPI...
  "%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check --timeout 60 --retries 3 pymobiledevice3==11.67.2
  if errorlevel 1 goto error
)
"%VENV%\Scripts\python.exe" "%~dp0usb_companion.py"
if errorlevel 1 goto error
exit /b 0
:error
echo Setup failed. Verify Python 3.13 and internet connection.
pause
exit /b 1
