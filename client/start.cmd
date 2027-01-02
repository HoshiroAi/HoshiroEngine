@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
if not defined HOSHIRO_MODELS set "HOSHIRO_MODELS=%LOCALAPPDATA%\HoshiroEngine\models"
if not exist "%HOSHIRO_MODELS%\profiles-v4.json" (
  "%~dp0Models.exe"
  exit /b
)
"%~dp0hoshiro.exe" serve --open-browser
if errorlevel 1 (
  echo Для подключения модели запустите Models.exe или setup.cmd
  pause
  exit /b 1
)
