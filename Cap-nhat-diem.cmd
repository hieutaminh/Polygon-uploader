@echo off
cd /d "%~dp0"
if "%~1"=="" (
  echo Drag one or more problem JSON files onto this CMD to update existing test scores.
  pause
  exit /b 1
)
where python >nul 2>nul
if errorlevel 1 goto launcher
python polygon_upload.py --scores-only --upload --keep-going %*
goto done
:launcher
py -3 polygon_upload.py --scores-only --upload --keep-going %*
:done
pause
