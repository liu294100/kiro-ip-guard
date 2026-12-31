@echo off
rem Retake the README screenshots (docs\images). Windows only.
rem   scripts\docs\screenshots.cmd          UI + installer
rem   scripts\docs\screenshots.cmd ui       settings window only (demo data, ~1 minute; keep the window visible)
rem   scripts\docs\screenshots.cmd installer installer wizard only (needs release.bat output)
setlocal
for %%I in ("%~dp0\..\..") do set "ROOT=%%~fI"
set "PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "WHAT=%~1"
if "%WHAT%"=="" set "WHAT=all"
cd /d "%ROOT%"
if /i "%WHAT%"=="ui" goto ui
if /i "%WHAT%"=="installer" goto installer
if /i not "%WHAT%"=="all" (echo Usage: screenshots.cmd [ui^|installer^|all] & exit /b 2)
:ui
"%PY%" "%ROOT%\scripts\docs\capture_ui.py" || exit /b 1
if /i "%WHAT%"=="ui" exit /b 0
:installer
"%PY%" "%ROOT%\scripts\docs\capture_installer.py" || exit /b 1
exit /b 0
