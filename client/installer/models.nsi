; SPDX-License-Identifier: Apache-2.0
!include common.nsh
!include profiles.nsh
Name "Модели HoshiroEngine"
OutFile "Models.exe"
VIAddVersionKey /LANG=1049 "FileDescription" "HoshiroEngine · выбор модели"
Var Combo
Var Index
Var Key
Var Total
Var Model
Var Draft
Var Projector
Var UseDraft
Var UseVision
Var BtnDraft
Var BtnProjector
Var Download
Var DraftOn
Var VisionOn
Var Fetch
Var Summary
Var ModelPath
Var DraftPath
Var ProjectorPath
Var Arguments

Page custom Choose Leave
!define MUI_PAGE_HEADER_TEXT "Подключение модели"
!define MUI_PAGE_HEADER_SUBTEXT "Проверка SHA-256 больших файлов может занять несколько минут."
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "Модель подключена"
!define MUI_FINISHPAGE_TEXT "Целостность файлов проверена. Открыть локальный чат можно из меню «Пуск». Чтобы сменить профиль, закройте чат и снова откройте выбор модели."
!define MUI_FINISHPAGE_RUN "$INSTDIR\start.cmd"
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!define MUI_FINISHPAGE_RUN_TEXT "Открыть HoshiroEngine"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_LANGUAGE "Russian"

Function .onInit
    SetShellVarContext current
    StrCpy $INSTDIR "$EXEDIR"
    StrCpy $Index 0
    StrCpy $DraftOn 1
    StrCpy $VisionOn 0
    StrCpy $Fetch 0
    IfFileExists "$INSTDIR\hoshiro.exe" +4
    MessageBox MB_OK|MB_ICONSTOP "Не найден клиент в папке программы." /SD IDOK
    SetErrorLevel 1
    Quit
    IfSilent 0 +3
    SetErrorLevel 1
    Quit
FunctionEnd

Function Choose
    !insertmacro MUI_HEADER_TEXT "Выбор модели" "Укажите общую папку GGUF или отдельные папки для каждой части."
    nsDialogs::Create 1018
    Pop $0
    ${If} $0 == error
        Abort
    ${EndIf}
    GetDlgItem $1 $HWNDPARENT 1
    SendMessage $1 ${WM_SETTEXT} 0 "STR:Подключить"
    ${NSD_CreateDropList} 0 0u 100% 110u ""
    Pop $Combo
    !insertmacro AddModels
    ${NSD_CB_SetSelectionIndex} $Combo $Index
    ${NSD_OnChange} $Combo RefreshEvent
    ${NSD_CreateLabel} 0 19u 100% 10u "Основная модель или общая папка"
    Pop $0
    ${NSD_CreateDirRequest} 0 31u 241u 13u "$ModelPath"
    Pop $Model
    ${NSD_CreateBrowseButton} 244u 30u 56u 15u "Обзор…"
    Pop $0
    ${NSD_OnClick} $0 BrowseModel
    ${NSD_CreateCheckbox} 0 49u 100% 11u "Ускорение DFlash2"
    Pop $UseDraft
    ${NSD_SetState} $UseDraft $DraftOn
    ${NSD_OnClick} $UseDraft RefreshEvent
    ${NSD_CreateDirRequest} 0 62u 241u 13u "$DraftPath"
    Pop $Draft
    ${NSD_CreateBrowseButton} 244u 61u 56u 15u "Обзор…"
    Pop $BtnDraft
    ${NSD_OnClick} $BtnDraft BrowseDraft
    ${NSD_CreateCheckbox} 0 80u 100% 11u "Изображения · подключить проектор"
    Pop $UseVision
    ${NSD_SetState} $UseVision $VisionOn
    ${NSD_OnClick} $UseVision RefreshEvent
    ${NSD_CreateDirRequest} 0 93u 241u 13u "$ProjectorPath"
    Pop $Projector
    ${NSD_CreateBrowseButton} 244u 92u 56u 15u "Обзор…"
    Pop $BtnProjector
    ${NSD_OnClick} $BtnProjector BrowseProjector
    ${NSD_CreateCheckbox} 0 111u 100% 11u "Скачать недостающие файлы"
    Pop $Download
    ${NSD_SetState} $Download $Fetch
    ${NSD_CreateLabel} 0 127u 100% 22u ""
    Pop $Summary
    Call Refresh
    nsDialogs::Show
FunctionEnd

Function RefreshEvent
    Pop $0
    Call Refresh
FunctionEnd

Function Refresh
    ${NSD_CB_GetSelectionIndex} $Combo $Index
    ${NSD_GetState} $UseDraft $DraftOn
    ${NSD_GetState} $UseVision $VisionOn
    EnableWindow $Draft $DraftOn
    EnableWindow $BtnDraft $DraftOn
    EnableWindow $Projector $VisionOn
    EnableWindow $BtnProjector $VisionOn
    !insertmacro SelectModel
    ${NSD_SetText} $Summary "Выбрано $Total ГиБ. Готовые файлы проверяются без копирования."
FunctionEnd

!macro Browse ID TITLE
Function Browse${ID}
    Pop $0
    ${NSD_GetText} $${ID} $${ID}Path
    nsDialogs::SelectFolderDialog "${TITLE}" "$${ID}Path"
    Pop $0
    ${If} $0 != error
        ${NSD_SetText} $${ID} "$0"
    ${EndIf}
FunctionEnd
!macroend
!insertmacro Browse Model "Папка с основной моделью"
!insertmacro Browse Draft "Папка с DFlash2"
!insertmacro Browse Projector "Папка с проектором"

!macro AddPath ID
    ${NSD_GetText} $${ID} $${ID}Path
    ${If} $${ID}Path != ""
        ${IfNot} ${FileExists} "$${ID}Path\*.*"
            MessageBox MB_OK|MB_ICONEXCLAMATION "Укажите существующую папку GGUF."
            ${NSD_SetFocus} $${ID}
            Abort
        ${EndIf}
        StrLen $0 $Arguments
        StrLen $1 $${ID}Path
        IntOp $0 $0 + $1
        StrLen $1 $INSTDIR
        IntOp $0 $0 + $1
        ${If} $0 > 880
            MessageBox MB_OK|MB_ICONEXCLAMATION "Слишком длинные пути для окна выбора. Используйте setup.cmd."
            Abort
        ${EndIf}
        StrCpy $Arguments '$Arguments --source "$${ID}Path\."'
    ${EndIf}
!macroend

Function Leave
    Call Refresh
    ${NSD_GetState} $Download $Fetch
    StrCpy $Arguments 'prepare --profile "$Key"'
    ${If} $DraftOn == 0
        StrCpy $Arguments "$Arguments --depth 0"
    ${EndIf}
    ${If} $VisionOn == 1
        StrCpy $Arguments "$Arguments --vision"
    ${Else}
        StrCpy $Arguments "$Arguments --no-vision"
    ${EndIf}
    !insertmacro AddPath Model
    ${If} $DraftOn == 1
        !insertmacro AddPath Draft
    ${EndIf}
    ${If} $VisionOn == 1
        !insertmacro AddPath Projector
    ${EndIf}
    ${If} $Fetch == 1
        MessageBox MB_YESNO|MB_DEFBUTTON2|MB_ICONQUESTION "Скачать недостающие файлы? Полный набор занимает $Total ГиБ. Условия использования определяет правообладатель модели." IDYES +2
        Abort
        StrCpy $Arguments "$Arguments --download"
    ${EndIf}
FunctionEnd

Section
    DetailPrint "Подключение профиля $Key и проверка файлов…"
    nsExec::ExecToStack '"$INSTDIR\hoshiro.exe" $Arguments'
    Pop $0
    Pop $1
    ${If} $0 != 0
        SetErrorLevel 1
        MessageBox MB_OK|MB_ICONSTOP "Профиль не подключён. Проверьте путь, размеры и ревизию весов. Для подробной диагностики запустите setup.cmd." /SD IDOK
        Abort
    ${EndIf}
    DetailPrint "Готово. Модель подключена."
SectionEnd
