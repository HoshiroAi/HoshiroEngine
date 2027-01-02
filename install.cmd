@echo off
rem SPDX-License-Identifier: Apache-2.0
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "HOSHIRO_VERSION=0.5.2"
set "HS_EXE=HoshiroEngine-0.5.2-Windows-x64-Offline.exe"
set "HS_EXE_SHA=006993c958445a26ecab1d2d075967bb6297931d4cf7876f618eec5bc997d3fc"
set "HS_ZIP_SHA=b9c825bfc76e704eaa9166e7a73ad542fae6e354ccd16ca6b3ab441f3ad817d6"
set "HS_FOLDER=%~dp0"
set "HS_ARCHIVE="
set "HS_QUIET="
:parse
if "%~1"=="" goto start
if /I "%~1"=="--no-models" (
    set "HS_QUIET=1"
    shift
    goto parse
)
if /I "%~1"=="--archive" (
    if "%~2"=="" goto usage
    set "HS_ARCHIVE=%~f2"
    shift
    shift
    goto parse
)
:usage
echo install.cmd [--archive ZIP] [--no-models]
exit /b 2
:start
set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS%" exit /b 1
"%PS%" -NoLogo -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop';" ^
  "$tmp=Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString());" ^
  "$null=New-Item $tmp -ItemType Directory;" ^
  "try {" ^
  "  if ($env:HS_ARCHIVE) {" ^
  "    $file=Join-Path $tmp 'bundle.zip'; Copy-Item -LiteralPath $env:HS_ARCHIVE -Destination $file;" ^
  "    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $env:HS_ZIP_SHA) {throw 'ZIP SHA-256 mismatch'};" ^
  "    $dst=Join-Path $env:LOCALAPPDATA ('Programs\HoshiroEngine-'+$env:HOSHIRO_VERSION+'-portable');" ^
  "    if (Test-Path -LiteralPath $dst) {throw 'Portable folder already exists'};" ^
  "    Expand-Archive -LiteralPath $file -DestinationPath $dst;" ^
  "    & (Join-Path $dst 'hoshiro.exe') verify; if ($LASTEXITCODE -ne 0) {throw 'Invalid package'};" ^
  "    Write-Output $dst; if (!$env:HS_QUIET) {Start-Process -FilePath (Join-Path $dst 'Models.exe')};" ^
  "  } else {" ^
  "    $file=Join-Path $tmp $env:HS_EXE; $local=Join-Path $env:HS_FOLDER $env:HS_EXE;" ^
  "    if (Test-Path -LiteralPath $local -PathType Leaf) {Copy-Item -LiteralPath $local -Destination $file} else {" ^
  "      $url='https://github.com/HoshiroAi/HoshiroEngine/releases/download/v'+$env:HOSHIRO_VERSION+'/'+$env:HS_EXE;" ^
  "      & (Join-Path $env:SystemRoot 'System32\curl.exe') -q --proto '=https' --proto-redir '=https' -fL --retry 3 -o $file $url;" ^
  "      if ($LASTEXITCODE -ne 0) {throw 'Download failed'}" ^
  "    };" ^
  "    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $env:HS_EXE_SHA) {throw 'Installer SHA-256 mismatch'};" ^
  "    $opts=@{FilePath=$file;PassThru=$true;Wait=$true};if ($env:HS_QUIET) {$opts.ArgumentList='/S'};" ^
  "    $result=Start-Process @opts; exit $result.ExitCode" ^
  "  }" ^
  "} finally {Remove-Item -LiteralPath $tmp -Recurse -Force}"
exit /b %errorlevel%
