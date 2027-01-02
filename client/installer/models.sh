#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Профили и размер набора для четырёх комбинаций DFlash2 и проектора.
set -euo pipefail
umask 077
export TZ=UTC SOURCE_DATE_EPOCH=1782864000
here=$(cd "$(dirname "$0")" && pwd)
repo=${HOSHIRO_SOURCE:-$(realpath "$here/../../..")}
catalog="$repo/engine/models/catalog.json"
if [[ -d "$here/../plan" ]]; then catalog="$here/../../models/catalog.json"; fi
bash "$here/../catalog.sh" "$catalog" >/dev/null
mkdir -p "$1"
cd "$1"
cp "$here"/{Hoshiro.ico,sidebar.bmp,common.nsh,models.nsi} .
touch -d "@$SOURCE_DATE_EPOCH" Hoshiro.ico sidebar.bmp
ids=(qwen4-v4-mid glimmer-v3-low inkling-2-mini qwen38-low qwen4-v4-low qwen4-v4-high glimmer-v3-mid glimmer-v3-high qwen38-mid)
labels=('Qwen4 35B-A3B · V4 Mid' 'Muse Glimmer 1.5 30B · V3 Low' 'Inkling 2 Mini' 'Qwen3.8 27B · Low'
        'Qwen4 35B-A3B · V4 Low' 'Qwen4 35B-A3B · V4 High' 'Muse Glimmer 1.5 30B · V3 Mid v2'
        'Muse Glimmer 1.5 30B · V3 High' 'Qwen3.8 27B · Mid')
test "$(jq '.models | length' "$catalog")" = "${#ids[@]}"
{
    echo '!macro AddModels'
    for label in "${labels[@]}"; do printf '  ${NSD_CB_AddString} $Combo "%s"\n' "$label"; done
    echo '!macroend'
    echo '!macro SelectModel'
    for i in "${!ids[@]}"; do
        key=${ids[$i]}
        printf '  ${If} $Index == %d\n    StrCpy $Key "%s"\n' "$i" "$key"
        for draft in 0 1; do
            for vision in 0 1; do
                size=$(jq -er --arg key "$key" --argjson draft "$draft" --argjson vision "$vision" '
                . as $cat | [$cat.models[$key] | to_entries[]
                    | select(.key == "model" or .key == "model_2" or (.key == "draft" and $draft == 1) or (.key == "mmproj" and $vision == 1))
                    | $cat.files[.value].bytes] | add/1073741824*10 | ceil/10' "$catalog")
                printf '    ${If} $DraftOn == %d\n    ${AndIf} $VisionOn == %d\n      StrCpy $Total "%s"\n    ${EndIf}\n' "$draft" "$vision" "${size/./,}"
            done
        done
        echo '  ${EndIf}'
    done
    echo '!macroend'
} >profiles.nsh
makensis -V2 -INPUTCHARSET UTF8 models.nsi
