#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Проверка распакованной версии Linux без обращения к GPU или реестру пользователя.
set -euo pipefail
umask 077
dir=$(realpath -- "${1:?Укажите папку с установленным клиентом Linux}")
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export HOME=$tmp HOSHIRO_MODELS="$tmp/models"
cd "$dir"
sha256sum --quiet -c SHA256SUMS
test "$(./hoshiro --version)" = 0.5.2
./hoshiro verify | jq -e '.version=="0.5.2" and .package_version==.version and .native_files_verified' >/dev/null
./hoshiro models | jq -e 'length==9 and all(.registered==0)' >/dev/null
./hoshiro config --profile qwen4-mid-1m --ctx-size auto |
    jq -e '.dynamic and .context==1048576 and .depth==3' >/dev/null
for key in qwen4-v4-mid inkling-2-mini glimmer-v3-low qwen38-low; do
    ./hoshiro config --profile "$key" --vision |
        jq -e '(.dynamic|not) and (.context==2048 or .context==4096)' >/dev/null
done
if ./hoshiro config --profile qwen4-v4-mid --vision --ctx-size auto 2>/dev/null; then exit 1; fi
printf '0\n' | ./hoshiro setup --wizard 2>/dev/null |jq -e '.cancelled' >/dev/null
test ! -e "$HOSHIRO_MODELS/profiles-v4.json"
echo 'HoshiroEngine 0.5.2. Комплект и настройки проверены.'
