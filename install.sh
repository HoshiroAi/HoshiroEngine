#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# HoshiroEngine для Linux x86-64. Системные каталоги и драйверы не меняются.
set -eu
umask 077
export PATH=/usr/bin:/bin
VERSION=0.5.2
TAG=v0.5.2
PACKAGE=HoshiroEngine-$VERSION-linux-x86_64-rtx.tar
SHA=39c6a8d7d44cd420e923f91cbcd3007d3651357116b53085615def829527060a
BASE=https://github.com/HoshiroAi/HoshiroEngine/releases/download/$TAG
fail() { printf 'HoshiroEngine — %s\n' "$1" >&2; exit 1; }
usage() {
    echo 'sh install.sh [--archive ПУТЬ.tar] [--no-models]'
    echo 'Сохраните файл .tar.sig рядом с архивом для установки без сети.'
    echo 'После установки запустите ~/.local/bin/hoshiro serve'
}
archive=
models=yes
while [ "$#" -gt 0 ]; do
    case "$1" in
        --help|-h) usage; exit 0 ;;
        --no-models) models=no ;;
        --archive) [ "$#" -ge 2 ] && [ -n "$2" ] || fail "Укажите архив."
                   archive=$2; shift ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done
[ "$(uname -sm)" = "Linux x86_64" ] || fail "Нужна система Linux x86-64."
case "$HOME" in /*) ;; *) fail "Нужен абсолютный путь HOME.";; esac
case "$HOME" in *:*) fail "Путь HOME не должен содержать двоеточие.";; esac
for tool in openssl flock tar gzip sha256sum mktemp readlink sort getconf cmp; do
    command -v "$tool" >/dev/null || fail "Не найдена программа $tool."
done
libc=$(getconf GNU_LIBC_VERSION 2>/dev/null || :)
case "$libc" in 'glibc '*) ;; *) fail "Нужна glibc от 2.38.";; esac
[ "$(printf '%s\n' 2.38 "${libc#glibc }" | sort -V | head -n1)" = 2.38 ] || fail "Нужна glibc от 2.38."
root="$HOME/.local/share/hoshiro"
bin="$HOME/.local/bin"
cli="$bin/hoshiro"
slot="$root/versions/stable-$VERSION"
for f in "$root" "$root/versions" "$root/previous" "$root/trusted.pub" "$root/.install.lock"; do
    [ ! -L "$f" ] || fail "Проверьте символическую ссылку $f."
done
mkdir -p "$bin" "$root/versions"
exec 9>"$root/.install.lock"
flock -n 9 || fail "Установка уже выполняется."
if [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -f "$XDG_RUNTIME_DIR/hoshiro-sm86.lock" ]; then
    exec 8<"$XDG_RUNTIME_DIR/hoshiro-sm86.lock"
    flock -n 8 || fail "Идёт вычисление. Закройте локальный сервер перед обновлением."
fi
if [ -L "$cli" ]; then
    case "$(readlink "$cli")" in "$root/current/hoshiro.py"|"$root/current/launch.sh") ;; *) fail "Команда hoshiro указывает на другую установку.";; esac
elif [ -e "$cli" ]; then
    fail "Существующий файл $cli сохранён. Проверьте его назначение."
fi
previous=
if [ -L "$root/current" ]; then
    previous=$(readlink -f -- "$root/current")
    case "$previous" in
        "$root/versions/stable-0.5.0"|"$root/versions/stable-0.5.1"|"$slot") ;;
        *) fail "Автоматическое обновление разрешено с 0.5.0 и 0.5.1. Другая версия сохранена.";;
    esac
    [ -f "$previous/manifest.json" ] && [ -f "$root/trusted.pub" ] || fail "Проверьте текущую установку."
elif [ -e "$root/current" ]; then
    fail "Папка current уже используется."
fi
tmp=$(mktemp -d "$root/.install.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
cat >"$tmp/key" <<'HOSHIRO_PUBLIC_KEY'
-----BEGIN PUBLIC KEY-----
MIIBojANBgkqhkiG9w0BAQEFAAOCAY8AMIIBigKCAYEAvWtXkUsiX/H8Y19yXY5h
uXpJ8BEqwReYLMy5ASTJpADp5rDGUpWkOHO9hzeEbISkUFhMhdjCZnfDFDUhjADy
oubz7dwaPl02uGmKUEr80P439kSEql+aPItF0MRsEikIFzBJbm9jl7o4k5a+8mMO
LtzGywJp2Zr4HBpk9XqiV5jRu0XuR2tSpkYjk5c6aM27+4/B7qpkSAzRCWfHz7BR
j8eXtQLrKgqxol0k5C+4955bAnAX23YY97upXG/Z2vlQqDqnRUjKZ1YSPIlnixRk
8MoHLxPSxwmMuvjzIMqZqzLhOJB/8H1PIXPGZ2lO5esOXUyvMxKCGjjOefDgqzLD
oX5Vbv1cafwIvho2qW6axWkkopSxHZ1pvxhSToy+g2p8MUZ6vSdmLFxGxNJXKBLU
/TmBZclLOeCTWyaBR0Sb/Ncxkz4IMT+KQMXFoHCkw1mQIVfPJXvVLxSsXQjj/pf/
m70KDy6+bgbxNFUfum4tcNg7Fpj1ShJOIZELSvdpxFuJAgMBAAE=
-----END PUBLIC KEY-----
HOSHIRO_PUBLIC_KEY
if [ -e "$root/trusted.pub" ]; then
    cmp -s "$root/trusted.pub" "$tmp/key" || fail "Ключ отличается от сохранённого. Обновление отменено."
fi
[ "$(df -Pk "$root" | awk 'END{print $4}')" -ge 3145728 ] || fail "Освободите 3 ГиБ на диске для установки."
if [ -n "$archive" ]; then
    [ -f "$archive" ] && [ -f "$archive.sig" ] || fail "Нужны архив и его подпись .sig."
    cp --reflink=auto -- "$archive" "$tmp/package"
    cp -- "$archive.sig" "$tmp/package.sig"
else
    command -v curl >/dev/null || fail "Для загрузки нужен curl."
    echo "Загрузка HoshiroEngine $VERSION…"
    curl -q --proto '=https' --proto-redir '=https' -fsSL --retry 3 "$BASE/$PACKAGE.sig" -o "$tmp/package.sig"
    curl -q --proto '=https' --proto-redir '=https' -fL --progress-bar --retry 3 "$BASE/$PACKAGE" -o "$tmp/package"
fi
echo 'Проверка SHA-256 и подписи архива…'
(cd "$tmp" && printf '%s  package\n' "$SHA" | sha256sum --quiet -c -) || fail "Неверная сумма архива."
openssl dgst -sha256 -verify "$tmp/key" -signature "$tmp/package.sig" "$tmp/package" >/dev/null || fail "Подпись не подтверждена."
mkdir "$tmp/outer" "$tmp/bundle"
tar -xf "$tmp/package" -C "$tmp/outer" --strip-components=1 --no-same-owner
cmp "$tmp/key" "$tmp/outer/hoshiro.pub"
tar -xzf "$tmp/outer/hoshiro.tar.gz" -C "$tmp/bundle" --no-same-owner
for name in manifest.json manifest.sig; do cmp "$tmp/bundle/$name" "$tmp/outer/$name"; done
cmp "$tmp/key" "$tmp/bundle/trusted.pub"
(cd "$tmp/bundle" && sha256sum --quiet -c SHA256SUMS && ./hoshiro verify >/dev/null)
[ "$("$tmp/bundle/hoshiro" --version)" = "$VERSION" ] || fail "Другая версия клиента."
if [ -e "$slot" ] || [ -L "$slot" ]; then
    [ -d "$slot" ] && [ ! -L "$slot" ] || fail "Место установки занято."
    # Сначала сверяем по списку из подписанного архива, затем запускаем.
    (cd "$slot" && sha256sum --quiet -c "$tmp/bundle/SHA256SUMS" && ./hoshiro verify >/dev/null) ||
        fail "Установленная версия отличается от архива. Каталог сохранён."
else
    mv -T "$tmp/bundle" "$slot"
fi
if [ ! -e "$root/trusted.pub" ]; then mv "$tmp/key" "$root/trusted.pub"; fi
if [ -n "$previous" ] && [ "$previous" != "$slot" ]; then
    printf '%s' "${previous##*/}" >"$tmp/previous"
    mv -Tf "$tmp/previous" "$root/previous"
fi
ln -s "$slot" "$tmp/next"
ln -s "$root/current/launch.sh" "$tmp/cli"
mv -Tf "$tmp/next" "$root/current"
if ! mv -Tf "$tmp/cli" "$cli"; then
    if [ -n "$previous" ]; then
        ln -s "$previous" "$tmp/restore"
        mv -Tf "$tmp/restore" "$root/current"
    else
        mv -T "$root/current" "$tmp/unused"
    fi
    fail "Не удалось переключить команду запуска."
fi
exec 8<&- 9>&-
printf 'HoshiroEngine %s установлен.\n' "$VERSION"
if [ "$models" = yes ] && [ -t 0 ]; then
    "$cli" setup --wizard
else
    echo 'Подключить модель  ~/.local/bin/hoshiro setup --wizard'
fi
echo 'Запустить чат      ~/.local/bin/hoshiro serve'
echo 'Веб-чат            http://127.0.0.1:8080/'
