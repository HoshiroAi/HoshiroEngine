#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
umask 077
fail() { printf '%s\n' "$1" >&2; exit 1; }
[ "$#" = 0 ] || fail "У команды rollback нет параметров."
root="$HOME/.local/share/hoshiro"
cli="$HOME/.local/bin/hoshiro"
self=$(readlink -f -- "$0")
here=${self%/*}
exec 9>"$root/.install.lock"
flock -n 9 || fail "Дождитесь завершения установки."
[ -L "$cli" ] && [ -L "$root/current" ] && [ "$(readlink -f "$cli")" = "$here/launch.sh" ] &&
    [ "$(readlink -f "$root/current")" = "$here" ] || fail "Для отката запустите установленный клиент."
[ -f "$root/previous" ] && [ ! -L "$root/previous" ] || fail "Предыдущая версия отсутствует."
prev=$(cat "$root/previous")
case "$prev" in
    stable-0.5.0|stable-0.5.1) run=hoshiro.py ;;
    *) fail "Для этой версии нужен её собственный установщик." ;;
esac
dest="$root/versions/$prev"
[ -d "$dest" ] && [ ! -L "$dest" ] && [ -x "$dest/$run" ] || fail "Не найдена предыдущая версия."
[ -x /usr/bin/python3 ] || fail "Для предыдущего клиента 0.5.x требуется системный Python."
tmp=$(mktemp -d "$root/.rollback.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
cp "$root/trusted.pub" "$tmp/trusted.pub"
ln -s "$dest" "$tmp/current"
# Перед переключением сверяем подписанный манифест и каждый файл.
verified=$("$here/hoshiro" verify --runtime-root "$tmp")
case "$verified" in
    *"\"package_version\":\"${prev#stable-}\""*) ;;
    *) fail "Манифест не соответствует версии." ;;
esac
ln -s "$root/current/$run" "$tmp/cli"
ln -s "$here" "$tmp/original"
mv -Tf "$tmp/current" "$root/current"
if ! mv -Tf "$tmp/cli" "$cli"; then
    mv -Tf "$tmp/original" "$root/current"
    fail "Не удалось обновить команду запуска."
fi
mv -T "$root/previous" "$tmp/done"
printf 'Активна версия %s. Веса и остальные версии сохранены.\n' "${prev#stable-}"
