@echo off
setlocal
chcp 65001 >nul
set "SSN_ROOT=%LOCALAPPDATA%\Programs\SSN.music\runtime"
set "PY="
for /d %%D in ("%SSN_ROOT%\python-*") do if exist "%%~fD\python.exe" set "PY=%%~fD\python.exe"
if not defined PY (
 echo SSN.music private Python not found. Install the desktop application first.
 pause
 exit /b 1
)
"%PY%" -X utf8 -c "import sys,runpy; p=sys.argv.pop(1); sys.path.insert(0,p); runpy.run_path(p+'/mobile_bridge.py',run_name='__main__')" "%~dp0."
pause
