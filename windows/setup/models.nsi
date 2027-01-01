; SPDX-License-Identifier: Apache-2.0
!include common.nsh
!include catalog.nsh
Name "Модели HoshiroEngine"
OutFile "Models.exe"
VIAddVersionKey /LANG=1049 "FileDescription" "Модели HoshiroEngine"
Var Combo
Var Index
Var Key
Var Size
Var Model
Var Draft
Var DraftButton
Var NeedDraft
Var UseDraft
Var Download
Var Fetch
Var Summary
Var ModelPath
Var DraftPath

Page custom Choose Leave
!define MUI_PAGE_HEADER_TEXT "Подключение модели"
!define MUI_PAGE_HEADER_SUBTEXT "Проверка полных файлов может занять несколько минут."
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "Модель подключена"
!define MUI_FINISHPAGE_TEXT "Целостность файлов проверена. Теперь можно открыть локальный веб-чат.$\r$\n$\r$\nЧтобы переключить модель, снова откройте «Модели HoshiroEngine» в меню «Пуск». Сначала закройте запущенный чат."
!define MUI_FINISHPAGE_RUN "$INSTDIR\start.cmd"
!define MUI_FINISHPAGE_RUN_TEXT "Открыть HoshiroEngine"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_LANGUAGE "Russian"

Function .onInit
  !insertmacro InitApp
  StrCpy $Index 0
  StrCpy $UseDraft 1
  StrCpy $Fetch 0
  IfFileExists "$INSTDIR\${PYTHON}" +4
  SetErrorLevel 1
  MessageBox MB_OK|MB_ICONSTOP "Установите HoshiroEngine через мастер Windows." /SD IDOK
  Quit
  IfSilent 0 +3
  SetErrorLevel 1
  Quit
FunctionEnd

Function Choose
  !insertmacro MUI_HEADER_TEXT "Выбор модели" "Выберите папки с GGUF или разрешите загрузку недостающих файлов."
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  GetDlgItem $1 $HWNDPARENT 1
  SendMessage $1 ${WM_SETTEXT} 0 "STR:Подключить"
  ${NSD_CreateDropList} 0 1u 100% 106u ""
  Pop $Combo
  !insertmacro AddModels
  ${NSD_CB_SetSelectionIndex} $Combo $Index
  ${NSD_OnChange} $Combo Update
  ${NSD_CreateLabel} 0 21u 100% 10u "Папка с основной моделью"
  Pop $0
  ${NSD_CreateDirRequest} 0 33u 241u 13u "$ModelPath"
  Pop $Model
  ${NSD_CreateBrowseButton} 244u 32u 56u 15u "Обзор…"
  Pop $0
  ${NSD_OnClick} $0 BrowseModel
  ${NSD_CreateCheckbox} 0 53u 100% 11u "Подключить черновую модель DFlash2"
  Pop $NeedDraft
  ${NSD_SetState} $NeedDraft $UseDraft
  ${NSD_OnClick} $NeedDraft Update
  ${NSD_CreateDirRequest} 0 68u 241u 13u "$DraftPath"
  Pop $Draft
  ${NSD_CreateBrowseButton} 244u 67u 56u 15u "Обзор…"
  Pop $DraftButton
  ${NSD_OnClick} $DraftButton BrowseDraft
  ${NSD_CreateCheckbox} 0 89u 100% 12u "Скачать недостающие файлы из каталога модели"
  Pop $Download
  ${NSD_SetState} $Download $Fetch
  ${NSD_CreateLabel} 0 107u 100% 12u ""
  Pop $Summary
  ${NSD_CreateLabel} 0 123u 100% 26u "Можно указать одну общую папку. Готовые веса проверяются без копирования. Подключение изменит профиль следующего запуска."
  Pop $0
  Call Refresh
  nsDialogs::Show
FunctionEnd

Function Update
  Pop $0
  Call Refresh
FunctionEnd

Function Refresh
  ${NSD_CB_GetSelectionIndex} $Combo $Index
  ${NSD_GetState} $NeedDraft $UseDraft
  EnableWindow $Draft $UseDraft
  EnableWindow $DraftButton $UseDraft
  !insertmacro SelectModel
  ${NSD_SetText} $Summary "Размер полного набора    $Size ГиБ      •      Проверка SHA-256"
FunctionEnd

Function BrowseModel
  Pop $0
  ${NSD_GetText} $Model $ModelPath
  nsDialogs::SelectFolderDialog "Папка с основной моделью" "$ModelPath"
  Pop $0
  ${If} $0 != error
    ${NSD_SetText} $Model "$0"
  ${EndIf}
FunctionEnd

Function BrowseDraft
  Pop $0
  ${NSD_GetText} $Draft $DraftPath
  nsDialogs::SelectFolderDialog "Папка с DFlash2" "$DraftPath"
  Pop $0
  ${If} $0 != error
    ${NSD_SetText} $Draft "$0"
  ${EndIf}
FunctionEnd

Function Leave
  Call Refresh
  ${NSD_GetText} $Model $ModelPath
  ${NSD_GetText} $Draft $DraftPath
  ${NSD_GetState} $Download $Fetch
  ${If} $ModelPath != ""
    ${IfNot} ${FileExists} "$ModelPath\*.*"
      MessageBox MB_OK|MB_ICONEXCLAMATION "Укажите существующую папку с основной моделью."
      ${NSD_SetFocus} $Model
      Abort
    ${EndIf}
  ${EndIf}
  ${If} $UseDraft == 1
  ${AndIf} $DraftPath != ""
    ${IfNot} ${FileExists} "$DraftPath\*.*"
      MessageBox MB_OK|MB_ICONEXCLAMATION "Укажите существующую папку с DFlash2."
      ${NSD_SetFocus} $Draft
      Abort
    ${EndIf}
  ${EndIf}
  ${If} $Fetch == 1
    MessageBox MB_YESNO|MB_DEFBUTTON2|MB_ICONQUESTION "Скачать отсутствующие файлы? Полный набор занимает $Size ГиБ. Условия использования определяет правообладатель модели." IDYES +2
    Abort
  ${EndIf}
  FileOpen $0 "$PLUGINSDIR\choices.txt" w
  FileWriteUTF16LE $0 "$Key$\n$UseDraft$\n$Fetch$\n$ModelPath$\n$DraftPath"
  FileClose $0
FunctionEnd

Section
  !insertmacro IncludeRunner
  !insertmacro RunChecked "$INSTDIR\${PYTHON}" "models" "Подключение модели и проверка SHA-256…"
SectionEnd
