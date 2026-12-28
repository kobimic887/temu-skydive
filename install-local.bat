@echo off
rem Adds the local Qwen brain. Needs an NVIDIA card with 8 GB or more. Close Skydive first.
cd /d "%~dp0"
set "PATH=%PATH%;%LOCALAPPDATA%\Microsoft\WinGet\Links;%USERPROFILE%\.local\bin;%LOCALAPPDATA%\Programs\Ollama"
where nvidia-smi >nul 2>nul || (echo No NVIDIA driver found. Use the Gemini brain instead. & pause & exit /b 1)
where uv >nul 2>nul || winget install --id astral-sh.uv -e --accept-source-agreements --accept-package-agreements
where ollama >nul 2>nul || winget install --id Ollama.Ollama -e --accept-source-agreements --accept-package-agreements
uv sync --no-dev --extra local || (echo Install failed. Close Skydive, check your internet and try again. & pause & exit /b 1)
echo.
echo Done. Open Skydive.bat, then Settings, and set Brain to Qwen.
echo The first start downloads the models, so give it a few minutes.
pause
