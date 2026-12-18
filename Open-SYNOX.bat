@echo off
rem Open-SYNOX.bat -- open the SYNOX web page on this computer (starts SYNOX first if it is not running).
rem Issues a fresh one-time owner login link and opens it in the default browser; no Telegram needed.
rem ASCII-only on purpose: cmd.exe reads .bat files in the console code page.
setlocal
cd /d "%~dp0"
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
call "%~dp0setup\clean-python-env.bat"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
if not exist "%VENV_PY%" goto notinstalled
if not exist "%~dp0config.json" goto notinstalled
rem Packages first (src/synox/envcheck.py): a damaged package is repaired here instead of crashing below.
"%VENV_PY%" -m synox.envcheck
if errorlevel 3 (
  pause
  exit /b 1
)
"%VENV_PY%" -m synox web-login
if errorlevel 1 pause
exit /b
:notinstalled
echo [X] SYNOX is not set up yet. Double-click Setup.bat first.
pause
exit /b 1
