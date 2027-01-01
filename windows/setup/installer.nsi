; SPDX-License-Identifier: Apache-2.0
!include common.nsh
Name "HoshiroEngine"
OutFile "${OUTPUT}"
VIAddVersionKey /LANG=1049 "FileDescription" "Установка HoshiroEngine x64"
ShowUninstDetails show

!ifdef OFFLINE
  !define KIND "Автономная установка"
  !define INFO "Движок, встроенный Python и библиотеки CUDA уже в этом файле. Для их установки интернет не требуется."
!else
  !define KIND "Установка из интернета"
  !define INFO "Мастер скачает подписанный архив движка и библиотеки CUDA с GitHub. Встроенный Python уже в этом файле."
!endif
!define MUI_WELCOMEPAGE_TITLE "HoshiroEngine  ${VERSION}$\r$\nWindows x64"
!define MUI_WELCOMEPAGE_TEXT "${KIND}$\r$\n$\r$\n${INFO}$\r$\n$\r$\nВеса моделей подключаются отдельно. Можно выбрать папку с готовыми файлами или скачать их позже.$\r$\n$\r$\nДля запуска чата понадобится поддерживаемая NVIDIA GeForce RTX с драйвером R620 или новее. Закройте чат перед обновлением."
!insertmacro MUI_PAGE_WELCOME
!define MUI_LICENSEPAGE_BUTTON "Принимаю"
!define MUI_LICENSEPAGE_TEXT_TOP "Условия для бинарного ядра. Открытый клиент распространяется по Apache 2.0."
!insertmacro MUI_PAGE_LICENSE "terms.txt"
Var DesktopBox
Var WantDesktop
Page custom Options LeaveOptions
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "HoshiroEngine установлен"
!define MUI_FINISHPAGE_TEXT "В меню «Пуск» доступны чат и выбор модели. Если веса уже подключены, запускайте HoshiroEngine.$\r$\n$\r$\nДля первого запуска подключите основную модель и, при желании, DFlash2. Перед использованием мастер проверит файлы."
!define MUI_FINISHPAGE_RUN "$INSTDIR\Models.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Открыть выбор модели"
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "Будут удалены установленные версии HoshiroEngine и ярлыки. Файлы моделей и сохранённые пути останутся на компьютере. Закройте чат перед удалением."
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!define MUI_UNFINISHPAGE_TEXT "HoshiroEngine удалён. Веса и ваши настройки сохранены."
!insertmacro MUI_UNPAGE_FINISH
!insertmacro MUI_LANGUAGE "Russian"

Function .onInit
  !insertmacro InitApp
  StrCpy $WantDesktop 1
  IfFileExists "$INSTDIR\active.json" 0 +2
  StrCpy $WantDesktop 0
FunctionEnd


Function Options
  !insertmacro MUI_HEADER_TEXT "Настройки установки" "Только для текущего пользователя. Права администратора не нужны."
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  GetDlgItem $1 $HWNDPARENT 1
  SendMessage $1 ${WM_SETTEXT} 0 "STR:Установить"
  ${NSD_CreateLabel} 0 2u 100% 11u "Папка приложения"
  Pop $0
  ${NSD_CreateText} 0 16u 100% 14u "$INSTDIR"
  Pop $0
  SendMessage $0 ${EM_SETREADONLY} 1 0
  ${NSD_CreateLabel} 0 38u 100% 26u "Понадобится около 3 ГиБ свободного места для установки. Для файлов модели потребуется дополнительное место."
  Pop $0
  ${NSD_CreateLabel} 0 67u 100% 29u "В меню «Пуск» будут добавлены HoshiroEngine и выбор модели. Системный Python и переменная PATH останутся без изменений."
  Pop $0
  ${NSD_CreateCheckBox} 0 103u 100% 13u "Создать ярлык чата на рабочем столе"
  Pop $DesktopBox
  ${NSD_SetState} $DesktopBox $WantDesktop
  ${NSD_CreateLabel} 0 123u 100% 24u "При обновлении подключённые веса и сохранённые пути останутся на месте."
  Pop $0
  nsDialogs::Show
FunctionEnd

Function LeaveOptions
  ${NSD_GetState} $DesktopBox $WantDesktop
FunctionEnd

Function un.onInit
  !insertmacro InitApp
FunctionEnd

Section "Движок, веб-чат и выбор модели" Main
  SectionIn RO
  SetDetailsPrint textonly
  DetailPrint "Распаковка встроенной среды…"
  !insertmacro IncludeRuntime
  File "${ZIP}.sig"
  File "Hoshiro.ico"
  File "Models.exe"
  !ifdef OFFLINE
    DetailPrint "Распаковка HoshiroEngine…"
    SetCompress off
    File "${ZIP}"
    SetCompress auto
    SetDetailsPrint both
    !insertmacro RunChecked "$PLUGINSDIR\runtime\python.exe" "offline" "Проверка подписанного пакета и установка…"
  !else
    SetDetailsPrint both
    !insertmacro RunChecked "$PLUGINSDIR\runtime\python.exe" "online" "Загрузка с GitHub, проверка и установка…"
  !endif
  SetOutPath "$INSTDIR"
  ClearErrors
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateDirectory "$SMPROGRAMS\HoshiroEngine"
  CreateShortcut "$SMPROGRAMS\HoshiroEngine\HoshiroEngine.lnk" "$INSTDIR\start.cmd" "" "$INSTDIR\Hoshiro.ico"
  CreateShortcut "$SMPROGRAMS\HoshiroEngine\Модели HoshiroEngine.lnk" "$INSTDIR\Models.exe" "" "$INSTDIR\Hoshiro.ico"
  WriteRegStr HKCU "${APPKEY}" "DisplayName" "HoshiroEngine"
  WriteRegStr HKCU "${APPKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${APPKEY}" "Publisher" "HoshiroAi"
  WriteRegStr HKCU "${APPKEY}" "DisplayIcon" "$INSTDIR\Hoshiro.ico"
  WriteRegStr HKCU "${APPKEY}" "URLInfoAbout" "https://github.com/HoshiroAi/HoshiroEngine"
  WriteRegStr HKCU "${APPKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${APPKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${APPKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${APPKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${APPKEY}" "NoRepair" 1
  ${If} ${Errors}
    SetErrorLevel 1
    MessageBox MB_OK|MB_ICONSTOP "Не удалось создать ярлыки или зарегистрировать установку. Повторите запуск мастера." /SD IDOK
    Abort
  ${EndIf}
  ${GetSize} "$INSTDIR\versions" "/S=0K" $0 $1 $2
  ${GetSize} "$INSTDIR\runtime-3.14.11" "/S=0K" $3 $1 $2
  IntOp $0 $0 + $3
  WriteRegDWORD HKCU "${APPKEY}" "EstimatedSize" $0
SectionEnd

Section
  IfSilent done
  ${If} $WantDesktop == 1
    SetOutPath "$INSTDIR"
    CreateShortcut "$DESKTOP\HoshiroEngine.lnk" "$INSTDIR\start.cmd" "" "$INSTDIR\Hoshiro.ico"
    WriteRegDWORD HKCU "${APPKEY}" "CreatedDesktopLink" 1
  ${EndIf}
  done:
SectionEnd

Section "Uninstall"
  SetDetailsPrint textonly
  DetailPrint "Подготовка к удалению…"
  !insertmacro IncludeRuntime
  SetDetailsPrint both
  !insertmacro RunChecked "$PLUGINSDIR\runtime\python.exe" "remove" "Проверка установленных файлов…"
  Delete "$SMPROGRAMS\HoshiroEngine\HoshiroEngine.lnk"
  Delete "$SMPROGRAMS\HoshiroEngine\Модели HoshiroEngine.lnk"
  RMDir "$SMPROGRAMS\HoshiroEngine"
  ReadRegDWORD $0 HKCU "${APPKEY}" "CreatedDesktopLink"
  ${If} $0 == 1
    Delete "$DESKTOP\HoshiroEngine.lnk"
  ${EndIf}
  DeleteRegKey HKCU "${APPKEY}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
