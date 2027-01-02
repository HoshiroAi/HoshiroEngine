#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Автономный установщик и переносимый архив используют идентичные файлы.
set -euo pipefail
umask 077
export TZ=UTC
export SOURCE_DATE_EPOCH=1782864000
if [[ $# != 2 || -e $2 || -L $2 ]]; then
    echo 'bash installer/package.sh КОМПЛЕКТ_WINDOWS НОВАЯ_ПАПКА' >&2
    exit 2
fi
root=$(cd "$(dirname "$0")" && pwd)
src=$(realpath -- "$1")
mkdir -p "$2"
dst=$(realpath -- "$2")
cd "$src"
sha256sum --check --quiet SHA256SUMS
test -z "$(find . \( -name '*.py*' -o -name '*.zip' -o -name '*.gguf' -o -type l \) -print -quit)"
mkdir "$dst/payload"
cp --reflink=auto -r . "$dst/payload/"
cd "$dst/payload"
# Единое время в ZIP и в ресурсах NSIS не зависит от момента копирования файлов.
find . -type f -exec touch -d "@$SOURCE_DATE_EPOCH" {} +
LC_ALL=C find . -type f -printf '%P\n' | LC_ALL=C sort >"$dst/list"
zip -q -X "$dst/HoshiroEngine-0.5.2-windows-x86_64-rtx.zip" -@ <"$dst/list"
cd "$dst"
cp "$root"/{common.nsh,setup.nsi,sidebar.bmp,Hoshiro.ico} .
touch -d "@$SOURCE_DATE_EPOCH" Hoshiro.ico sidebar.bmp
sed 's/\r*$//;s/$/\r/' payload/LICENSE-BINARY.txt | iconv -f UTF-8 -t UTF-16 >terms.txt
# Никакого рекурсивного удаления пользовательских каталогов. Деинсталлятору
# известны только имена файлов из этого набора. Веса находятся отдельно.
while read -r name; do
    [[ $name =~ ^(licenses/)?[A-Za-z0-9_.-]+$ ]] || exit 1
    dir=${name%/*}
    if [[ $dir == "$name" ]]; then dir=; else dir="\\$dir"; fi
    printf 'SetOutPath "$INSTDIR%s"\nFile "payload\\%s"\n' "$dir" "${name//\//\\}" >>payload.nsh
    printf 'Delete "$INSTDIR\\%s"\n' "${name//\//\\}" >>remove.nsh
done <list
printf '%s\n' 'RMDir "$INSTDIR\licenses"' >>remove.nsh
makensis -V2 -INPUTCHARSET UTF8 setup.nsi
unzip -tq HoshiroEngine-0.5.2-windows-x86_64-rtx.zip
sha256sum Hoshiro*.exe Hoshiro*.zip >SHA256SUMS
sha256sum --check --quiet SHA256SUMS
