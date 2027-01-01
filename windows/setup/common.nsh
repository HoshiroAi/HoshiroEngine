; SPDX-License-Identifier: Apache-2.0
Target amd64-unicode
Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor zlib
SetDatablockOptimize on
ShowInstDetails show
BrandingText "HoshiroEngine  •  v${VERSION}    "
InstallDir "$LOCALAPPDATA\HoshiroEngine"
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=1049 "ProductName" "HoshiroEngine"
VIAddVersionKey /LANG=1049 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=1049 "FileVersion" "${VERSION}.0"
VIAddVersionKey /LANG=1049 "CompanyName" "HoshiroAi"
VIAddVersionKey /LANG=1049 "LegalCopyright" "Hoshiro Engine contributors"
!define APPKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\HoshiroEngine"
!define ZIP "HoshiroEngine-${VERSION}-windows-x86_64-rtx.zip"
!define PYTHON "runtime-3.14.11\python.exe"
!define MUI_ICON "Hoshiro.ico"
!define MUI_UNICON "Hoshiro.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "sidebar.bmp"
!define MUI_UNWELCOMEFINISHPAGE_BITMAP "sidebar.bmp"
!define MUI_ABORTWARNING
!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"

!macro InitApp
  SetShellVarContext current
  SetRegView 64
  StrCpy $INSTDIR "$LOCALAPPDATA\HoshiroEngine"
  InitPluginsDir
!macroend

!macro IncludeRunner
  SetOutPath "$PLUGINSDIR"
  File "runner.py"
  File "release.py"
!macroend

!macro IncludeRuntime
  SetOutPath "$PLUGINSDIR\runtime"
  File "runtime\*.*"
  !insertmacro IncludeRunner
!macroend

!macro RunChecked PY MODE MESSAGE
  DetailPrint "${MESSAGE}"
  nsExec::ExecToLog '"${PY}" -I -B -X utf8 "$PLUGINSDIR\runner.py" ${MODE}'
  Pop $0
  ${If} $0 != 0
    StrCpy $2 "Не удалось завершить операцию. Проверьте свободное место и закройте запущенный чат."
    IfFileExists "$PLUGINSDIR\error.txt" 0 +4
    FileOpen $1 "$PLUGINSDIR\error.txt" r
    FileReadUTF16LE $1 $2
    FileClose $1
    DetailPrint "$2"
    SetErrorLevel 1
    MessageBox MB_OK|MB_ICONSTOP "$2" /SD IDOK
    Abort
  ${EndIf}
!macroend
