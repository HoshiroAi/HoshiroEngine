; SPDX-License-Identifier: Apache-2.0
Target amd64-unicode
Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor zlib
; Установщик не зависит от момента копирования графики при сборке.
SetDateSave off
SetDatablockOptimize on
BrandingText "HoshiroEngine  •  0.5.2    "
!define TITLE "HoshiroEngine 0.5.2"
!define APPKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\HoshiroEngine-0.5.2"
!define VERSION "0.5.2"
InstallDir "$LOCALAPPDATA\Programs\HoshiroEngine-${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=1049 "ProductName" "${TITLE}"
VIAddVersionKey /LANG=1049 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=1049 "FileVersion" "${VERSION}.0"
VIAddVersionKey /LANG=1049 "CompanyName" "HoshiroAi"
VIAddVersionKey /LANG=1049 "LegalCopyright" "Hoshiro Engine contributors"
!define MUI_ICON "Hoshiro.ico"
!define MUI_UNICON "Hoshiro.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "sidebar.bmp"
!define MUI_UNWELCOMEFINISHPAGE_BITMAP "sidebar.bmp"
!define MUI_ABORTWARNING
!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "WinVer.nsh"

!macro Init
    SetShellVarContext current
    SetRegView 64
    StrCpy $INSTDIR "$LOCALAPPDATA\Programs\HoshiroEngine-${VERSION}"
!macroend
