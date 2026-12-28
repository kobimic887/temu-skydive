@echo off
cd /d "%~dp0"
set "PATH=%PATH%;%LOCALAPPDATA%\Microsoft\WinGet\Links;%USERPROFILE%\.local\bin"
where uv >nul 2>nul || winget install --id astral-sh.uv -e --accept-source-agreements --accept-package-agreements
if not exist ".venv\Scripts\pythonw.exe" (
  echo First start: installing. This takes a minute or two.
  uv sync --no-dev || (echo Install failed. Check your internet and try again. & pause & exit /b 1)
)
if exist ".needs-sync" call :finish_update
start "" ".venv\Scripts\pythonw.exe" -m temu_skydive
exit /b 0

:finish_update
echo Finishing the update...
ping -n 4 127.0.0.1 >nul
set "EXTRA="
if exist ".venv\Lib\site-packages\faster_whisper" set "EXTRA=--extra local"
uv sync --no-dev %EXTRA%
if errorlevel 1 (
  echo Couldn't finish the update. Check your internet. It will try again next time.
  pause
) else (
  del ".needs-sync"
)
exit /b 0
