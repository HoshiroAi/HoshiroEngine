#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Кросс-сборка PE x64 из подготовленных исходников. Генератор IR и
# манифеста — Blood. Системные библиотеки и CRT берутся из MinGW-w64.
set -euo pipefail
umask 077
if [[ $# != 3 || -e $3 || -L $3 ]]; then
    echo 'bash windows.sh ИСХОДНИКИ КОДЕКИ_WINDOWS НОВЫЙ_КАТАЛОГ' >&2
    exit 2
fi
root=$(cd "$(dirname "$0")" && pwd)
src=$(realpath -- "$1")
vendor=$(realpath -- "$2")
test "$(cat "$vendor/target")" = windows
cmp "$root/codecs.sha256" "$vendor/licenses/codecs.sha256"
mkdir -p "$3/objects"
out=$(realpath -- "$3")
cc=${BLOOD_CC:-clang}
triplet=x86_64-w64-mingw32
ccroot=$(dirname "$(dirname "$(command -v "$triplet-gcc")")")
sysroot=${MINGW_SYSROOT:-$ccroot/$triplet}
gccdir=$(dirname "$("$triplet-gcc" -print-libgcc-file-name)")
export BLOOD_CPU=generic BLOOD_TOOLCHAIN_AUTO=0 BLOOD_OFFLINE=1
export BLOOD_JOBS=${BLOOD_JOBS:-3}
cd "$src"
[[ $(blood --version) == "blood 0.0.30 "* ]]
blood build --offline --target x86_64-pc-windows-msvc --emit ir -o "$out/ir"
cd "$out/objects"
"$cc" -target x86_64-w64-windows-gnu -Wno-override-module -O1 -ffunction-sections -fdata-sections -c ../ir/*.ll
# В ресурсе Blood также записана версия компилятора. Оставляем его
# настройки UTF-8 и длинных путей, а версию приложения задаём в resource.rc.
LC_ALL=C strings ../ir/blood0.res | sed -n '/^<?xml /,/^<\/assembly>/p' >app.manifest
test "$(grep -c '</assembly>' app.manifest)" = 1
grep -q 'asInvoker' app.manifest
grep -q '<activeCodePage .*UTF-8' app.manifest
"$triplet-windres" -I"$root/installer" -O coff -i "$root/native/windows/resource.rc" -o version.o
"$triplet-gcc" -std=c11 -O2 -Wall -Wextra -Werror -fno-ident -ffunction-sections -fdata-sections \
    -I"$vendor/include" -c "$root/native/image.c" "$root"/native/windows/*.c
"$cc" -target x86_64-w64-windows-gnu --sysroot="$sysroot" -fuse-ld=lld \
    -L"$gccdir" -L"$vendor/lib" -static -s -Wl,--gc-sections,--stack,8388608,--no-insert-timestamp \
    ./*.o -o "$out/hoshiro.exe" -lhspng -lhsz -lhsjpeg -lhswebpdemux -lhswebp -lhssharpyuv \
    -lsynchronization -lbcrypt -lcrypt32 -lntdll -lws2_32 -lshell32 -lucrt
"$triplet-objdump" -p "$out/hoshiro.exe" | awk '/DLL Name:/ {print $NF}' >"$out/imports.txt"
if grep -iE 'python|cygwin|libgcc|libwinpthread|msys-|libjpeg|libpng|libwebp' "$out/imports.txt"; then
    echo 'Непредусмотренная зависимость клиента Windows' >&2
    exit 1
fi
sha256sum "$out/hoshiro.exe"
