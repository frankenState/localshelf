@echo off
rem Pick the version, rebuild the engine, build the installer. Logic: scripts\package.py
setlocal
cd /d "%~dp0"

set "PY=python"
where py >nul 2>nul
if %errorlevel%==0 set "PY=py -3"

%PY% "%~dp0scripts\package.py" %*
echo.
pause
