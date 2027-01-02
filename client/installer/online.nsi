; SPDX-License-Identifier: Apache-2.0
!include common.nsh
Name "HoshiroEngine ${VERSION} · загрузка"
OutFile "HoshiroEngine-${VERSION}-Windows-x64-Setup.exe"
VIAddVersionKey /LANG=1049 "FileDescription" "HoshiroEngine · установка по сети для Windows x64"
!define OFFLINE "HoshiroEngine-${VERSION}-Windows-x64-Offline.exe"
!define URL "https://github.com/HoshiroAi/HoshiroEngine/releases/download/v${VERSION}/${OFFLINE}"
ShowInstDetails show
!define MUI_WELCOMEPAGE_TITLE "Установка HoshiroEngine ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "Мастер скачает пакет для Windows x64 с GitHub (около 425 МиБ), проверит SHA-256 и запустит установку.$\r$\n$\r$\nЕсли файл Offline.exe с оригинальным именем лежит рядом, интернет не понадобится. Модели подключаются отдельно."
!define MUI_WELCOMEPAGE_BUTTON "Продолжить"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Russian"
Section
    InitPluginsDir
    SetOutPath "$PLUGINSDIR"
    SetDetailsPrint textonly
    File "check.exe"
    ${If} ${FileExists} "$EXEDIR\${OFFLINE}"
        DetailPrint "Чтение локального пакета…"
        ClearErrors
        CopyFiles /SILENT /FILESONLY "$EXEDIR\${OFFLINE}" "$PLUGINSDIR"
        IfErrors download_error
    ${Else}
        DetailPrint "Загрузка с GitHub. Дождитесь окончания загрузки…"
        nsExec::ExecToStack '"$SYSDIR\curl.exe" -q --proto "=https" --proto-redir "=https" -fsSL --retry 3 --connect-timeout 30 -o "$PLUGINSDIR\${OFFLINE}" "${URL}"'
        Pop $0
        Pop $1
        StrCmp $0 0 +2
        Goto download_error
    ${EndIf}
    DetailPrint "Проверка SHA-256 автономного пакета…"
    nsExec::ExecToStack '"$PLUGINSDIR\check.exe" "$PLUGINSDIR\${OFFLINE}"'
    Pop $0
    Pop $1
    ${If} $0 != 0
        SetErrorLevel 1
        MessageBox MB_OK|MB_ICONSTOP "Не совпала контрольная сумма. Запуск отменён. Скачайте Offline.exe из выпуска ${VERSION}." /SD IDOK
        Abort
    ${EndIf}
    DetailPrint "Установка HoshiroEngine…"
    HideWindow
    ClearErrors
    ${If} ${Silent}
        ExecWait '"$PLUGINSDIR\${OFFLINE}" /S' $0
    ${Else}
        ExecWait '"$PLUGINSDIR\${OFFLINE}"' $0
    ${EndIf}
    IfErrors download_error
    SetErrorLevel $0
    Quit
download_error:
    SetErrorLevel 1
    MessageBox MB_OK|MB_ICONSTOP "Не удалось получить или запустить пакет. Проверьте сеть и свободное место либо скачайте Offline.exe из выпуска ${VERSION}." /SD IDOK
    Abort
SectionEnd
