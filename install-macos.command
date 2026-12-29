#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Вычисления и веса остаются на Linux-ПК. В ярлыке сохраняется только адрес.
set -eu
umask 077
fail() { printf '%s\n' "$1" >&2; exit 1; }
[ "$(uname -s)" = Darwin ] || fail 'Этот клиент предназначен для macOS.'
command -v ssh >/dev/null || fail 'Требуется клиент OpenSSH.'
printf '%s\n' 'HoshiroEngine для macOS • подключение к Linux-ПК с GeForce RTX 30' \
    '1. Установить или обновить движок и настроить модели на Linux-ПК' \
    '2. Подключиться к уже работающему серверу' '0. Выход'
printf 'Выберите действие [1/2/0] '
IFS= read -r mode
case "$mode" in 0) exit 0 ;; 1|2) ;; *) fail 'Неизвестный вариант.' ;; esac
printf 'Адрес SSH (user@host) '
IFS= read -r target
printf '%s\n' "$target" | LC_ALL=C grep -Eq '^[A-Za-z0-9_][A-Za-z0-9_.-]*@[A-Za-z0-9][A-Za-z0-9.-]*$' ||
    fail 'Нужен адрес в формате user@host. Для особых настроек используйте псевдоним в ~/.ssh/config.'
dir="$HOME/Applications"
launcher="$dir/HoshiroEngine.command"
mkdir -p "$dir"
if [ -L "$launcher" ] || { [ -e "$launcher" ] && ! grep -Fxq '# HoshiroEngine SSH v1' "$launcher"; }; then
    fail 'Путь ~/Applications/HoshiroEngine.command уже занят другим файлом.'
fi
if [ "$mode" = 1 ]; then
    # Скачивание и проверка идут на сервере. Ответы пользователя поступают через терминал SSH.
    setup='set -eu; cd ~; d=$(mktemp -d .hoshiro.XXXXXXXX); cleanup() { rm -f $d/install.sh; rmdir $d; }; trap cleanup EXIT; curl -q -fsSL --proto =https --proto-redir =https https://github.com/HoshiroAi/HoshiroEngine/releases/download/v0.4.12-beta.1/install.sh -o $d/install.sh; test $(sha256sum $d/install.sh | cut -c1-64) = 855a1a5a84a537793071de7fb8ed38a44ec14931d64a35f3ddc66645958a698a || { echo SHA-256 >&2; exit 1; }; sh $d/install.sh'
    ssh -t -o ForwardAgent=no "$target" "sh -c '$setup'"
fi
tmp=$(mktemp "$dir/.hoshiro.XXXXXXXX")
trap 'rm -f "$tmp"' EXIT
{
    printf '%s\n' '#!/bin/sh' '# HoshiroEngine SSH v1' \
        "echo 'После подключения откройте http://127.0.0.1:8080/  Для выхода нажмите Ctrl+C.'"
    if [ "$mode" = 1 ]; then
        printf '%s\n' "exec ssh -t -o ForwardAgent=no -o ExitOnForwardFailure=yes -L 127.0.0.1:8080:127.0.0.1:8080 '$target' '~/.local/bin/hoshiro serve'"
    else
        printf '%s\n' "exec ssh -NT -o ForwardAgent=no -o ExitOnForwardFailure=yes -L 127.0.0.1:8080:127.0.0.1:8080 '$target'"
    fi
} >"$tmp"
chmod 700 "$tmp"
mv -f "$tmp" "$launcher"
trap - EXIT
printf 'Готово. Для запуска откройте %s\n' "$launcher"
printf 'Запустить сейчас? [1 — да, Enter — позже] '
IFS= read -r now || exit 0
if [ "$now" = 1 ]; then exec "$launcher"; fi
