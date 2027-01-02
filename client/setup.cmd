@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
"%~dp0hoshiro.exe" setup --wizard
if errorlevel 1 (
  pause
  exit /b 1
)
echo Для запуска используйте start.cmd
pause
