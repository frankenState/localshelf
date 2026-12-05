@echo off
rem LocalShelf launcher — Local / Docker / Auto. All logic lives in scripts\localshelf.py.
setlocal
cd /d "%~dp0"

set "PY=python"
where py >nul 2>nul
if %errorlevel%==0 set "PY=py -3"

%PY% "%~dp0scripts\localshelf.py" %*
if errorlevel 1 (
  echo.
  pause
)
