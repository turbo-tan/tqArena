@echo off
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
  echo Install uv from https://docs.astral.sh/uv/ and open Start-Arena.cmd again.
  pause
  exit /b 1
)
uv run --locked tq-arena setup --guided
if errorlevel 1 pause
