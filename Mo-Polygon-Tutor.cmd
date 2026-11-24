@echo off
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 goto launcher
python quick.py %*
goto done
:launcher
py -3 quick.py %*
:done
if errorlevel 1 pause

