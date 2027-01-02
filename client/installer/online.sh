#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Закрепляем размеры и хеш конкретного Offline.exe внутри небольшого Setup.exe.
set -euo pipefail
export TZ=UTC SOURCE_DATE_EPOCH=1782864000
[[ $# == 2 && -f $1 && ! -e $2 && ! -L $2 ]] || exit 2
root=$(cd "$(dirname "$0")" && pwd)
exe=$(realpath -- "$1")
[[ $(basename "$exe") == HoshiroEngine-0.5.2-Windows-x64-Offline.exe ]]
mkdir -p "$2"
cd "$2"
cp "$root"/{common.nsh,online.nsi,Hoshiro.ico,sidebar.bmp,check.c} .
touch -d "@$SOURCE_DATE_EPOCH" Hoshiro.ico sidebar.bmp
hash=$(sha256sum "$exe" | cut -d' ' -f1)
size=$(stat -c %s -- "$exe")
x86_64-w64-mingw32-gcc -std=c11 -O2 -Wall -Wextra -Werror -fno-ident -s -static -municode \
    -Wl,--no-insert-timestamp -DEXPECTED_SIZE="$size" "-DEXPECTED_SHA256=\"$hash\"" \
    check.c -lbcrypt -o check.exe
makensis -V2 -INPUTCHARSET UTF8 online.nsi
