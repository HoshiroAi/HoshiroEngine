#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Воспроизводимая сборка только из локальных файлов. Установку не меняет.
set -euo pipefail
umask 077
if [[ $# -lt 1 || $# -gt 2 || ( $# == 2 && $2 != --windows ) || -e $1 || -L $1 ]]; then
    echo 'Укажите новый каталог вывода. bash build.sh ПУТЬ [--windows]' >&2
    exit 2
fi
src=$(cd "$(dirname "$0")" && pwd)
repo=${HOSHIRO_SOURCE:-$(realpath "$src/../..")}
plan="$repo/bench/experiments/blood-plan"
catalog="$repo/engine/models/catalog.json"
if [[ -d "$src/plan" ]]; then
    plan="$src/plan"
    catalog="$src/../models/catalog.json"
fi
vendor=$(realpath -- "${HOSHIRO_CODECS:?Нужен каталог vendor из codecs.sh linux}")
test "$(cat "$vendor/target")" = linux
cmp "$src/codecs.sha256" "$vendor/licenses/codecs.sha256"
if [[ ${2:-} == --windows ]]; then
    win=$(realpath -- "${HOSHIRO_WIN_CODECS:?Нужен каталог vendor из codecs.sh windows}")
fi
mkdir -p "$1/src/native"
out=$(realpath -- "$1")
stage=$out/src
export BLOOD_CPU=generic BLOOD_TOOLCHAIN_AUTO=0 BLOOD_OFFLINE=1
export BLOOD_JOBS=${BLOOD_JOBS:-3}
cd "$stage"
if [[ $(blood --version) != "blood 0.0.30 "* ]]; then
    echo 'Нужен Blood 0.0.30' >&2
    exit 1
fi
cp -- "$src"/*.blood "$stage/"
cp -r -- "$vendor" "$stage/vendor"
cp -- "$src"/native/*.[ch] "$stage/native/"
cp -- "$plan"/{policy,plan,probe,windows}.blood "$stage/"
bash "$src/catalog.sh" "$catalog" >"$stage/catalog.blood"
cc -std=c11 -Ivendor/include -Wall -Wextra -Werror -fsyntax-only native/*.c
blood check --all-errors
blood lint
blood test --offline
# В используемом Clang 23.1.5 есть предупреждение о векторизации при -O2/-O3.
blood build --release --opt 1 --offline -o "$out/hoshiro"
"$out/hoshiro" --version
sha256sum "$out/hoshiro"
if [[ ${2:-} == --windows ]]; then
    bash "$src/windows.sh" "$stage" "$win" "$out/windows"
fi
