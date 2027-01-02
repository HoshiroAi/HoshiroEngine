; SPDX-License-Identifier: Apache-2.0
!include common.nsh
Name "${TITLE}"
OutFile "HoshiroEngine-${VERSION}-Windows-x64-Offline.exe"
VIAddVersionKey /LANG=1049 "FileDescription" "Автономная установка HoshiroEngine для Windows x64"
ShowInstDetails show
ShowUninstDetails show

!define MUI_WELCOMEPAGE_TITLE "HoshiroEngine ${VERSION}$\r$\nWindows x64"
!define MUI_WELCOMEPAGE_TEXT "Локальный веб-чат и API с поддержкой изображений. В комплекте клиент на Blood, вычислительное ядро и библиотеки CUDA.$\r$\n$\r$\nУстановка работает без интернета, Python и WSL. Веса подключаются отдельно. Ранее установленные версии сохранятся.$\r$\n$\r$\nДля запуска модели нужны Windows 10 22H2 или 11 x64 и совместимая NVIDIA GeForce RTX с драйвером R620 или новее."
!insertmacro MUI_PAGE_WELCOME
!define MUI_LICENSEPAGE_BUTTON "Принимаю"
!define MUI_LICENSEPAGE_TEXT_TOP "Условия для бинарного ядра. Клиент распространяется по Apache 2.0."
!insertmacro MUI_PAGE_LICENSE "terms.txt"
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "HoshiroEngine установлен"
!define MUI_FINISHPAGE_TEXT "В меню «Пуск» доступны чат и выбор модели. Если у вас есть готовые GGUF, укажите папку с ними. Повторно скачивать эти файлы не потребуется.$\r$\n$\r$\nВыбор модели изменяет профиль следующего запуска. Веса остаются в выбранной папке."
!define MUI_FINISHPAGE_RUN "$INSTDIR\Models.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Подключить модель"
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "Закройте чат и мастер моделей. Будет удалена только версия ${VERSION}. Загруженные веса и настройки моделей останутся на компьютере."
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH
!insertmacro MUI_LANGUAGE "Russian"

Function .onInit
    !insertmacro Init
    IfFileExists "$INSTDIR\*.*" 0 +4
    MessageBox MB_OK|MB_ICONSTOP "Версия ${VERSION} уже установлена или папка занята. Для переустановки удалите только эту версию через «Приложения». Веса сохранятся." /SD IDOK
    SetErrorLevel 1
    Quit
FunctionEnd

Function un.onInit
    !insertmacro Init
    IfFileExists "$INSTDIR\native.version" +3
    SetErrorLevel 1
    Quit
FunctionEnd

Section "Клиент, ядро и выбор модели"
    SectionIn RO
    SetOutPath "$INSTDIR"
    SetOverwrite off
    SetDetailsPrint textonly
    DetailPrint "Распаковка клиента и библиотек CUDA…"
    ClearErrors
    !include payload.nsh
    ${If} ${Errors}
        SetErrorLevel 1
        MessageBox MB_OK|MB_ICONSTOP "Не удалось записать все файлы. Проверьте свободное место и доступ к папке." /SD IDOK
        SetOutPath "$TEMP"
        !include remove.nsh
        RMDir "$INSTDIR"
        Abort
    ${EndIf}
    SetOutPath "$INSTDIR"
    DetailPrint "Проверка подписи ядра и контрольных сумм…"
    nsExec::ExecToStack '"$INSTDIR\hoshiro.exe" verify'
    Pop $0
    Pop $1
    ${If} $0 != 0
        SetErrorLevel 1
        MessageBox MB_OK|MB_ICONSTOP "Не удалось проверить комплект. Установка отменена." /SD IDOK
        SetOutPath "$TEMP"
        !include remove.nsh
        RMDir "$INSTDIR"
        Abort
    ${EndIf}
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    CreateDirectory "$SMPROGRAMS\${TITLE}"
    CreateShortCut "$SMPROGRAMS\${TITLE}\Чат.lnk" "$INSTDIR\start.cmd" "" "$INSTDIR\Hoshiro.ico"
    CreateShortCut "$SMPROGRAMS\${TITLE}\Выбор модели.lnk" "$INSTDIR\Models.exe" "" "$INSTDIR\Hoshiro.ico"
    CreateShortCut "$SMPROGRAMS\${TITLE}\Инструкция.lnk" "$INSTDIR\README.md" "" "$INSTDIR\Hoshiro.ico"
    WriteRegStr HKCU "${APPKEY}" "DisplayName" "${TITLE}"
    WriteRegStr HKCU "${APPKEY}" "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "${APPKEY}" "Publisher" "HoshiroAi"
    WriteRegStr HKCU "${APPKEY}" "DisplayIcon" "$INSTDIR\Hoshiro.ico"
    WriteRegStr HKCU "${APPKEY}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${APPKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegStr HKCU "${APPKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
    WriteRegDWORD HKCU "${APPKEY}" "NoRepair" 1
    WriteRegDWORD HKCU "${APPKEY}" "NoModify" 1
SectionEnd

Section "Uninstall"
    SetOutPath "$TEMP"
    ClearErrors
    Delete "$INSTDIR\hoshiro.exe"
    ${If} ${Errors}
        SetErrorLevel 1
        MessageBox MB_OK|MB_ICONSTOP "Сначала закройте запущенный чат." /SD IDOK
        Abort
    ${EndIf}
    Delete "$SMPROGRAMS\${TITLE}\Чат.lnk"
    Delete "$SMPROGRAMS\${TITLE}\Выбор модели.lnk"
    Delete "$SMPROGRAMS\${TITLE}\Инструкция.lnk"
    RMDir "$SMPROGRAMS\${TITLE}"
    DeleteRegKey HKCU "${APPKEY}"
    !include remove.nsh
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
SectionEnd
