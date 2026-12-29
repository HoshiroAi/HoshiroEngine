@echo off
rem SPDX-License-Identifier: Apache-2.0
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -File "%~dp0install-windows.ps1"
if errorlevel 1 (
  pause
  exit /b 1
)
