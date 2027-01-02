#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# В клиент попадают профили и закреплённые URL, размеры и SHA-256. Содержимого
# файлов, локальных путей и токенов доступа в сборке нет.
set -euo pipefail
test "$(sha256sum -- "$1" | cut -d' ' -f1)" = 0cde0bf90fc5298bec439b96b388fa021c9ae5c23b76438459c3e3ed27e06d8d || {
    echo 'Изменился каталог. Сверьте его с версией ядра.' >&2
    exit 1
}
printf '%s\n' 'namespace hoshiro' 'fn catalog_text() -> str {'
printf '    r#"'
jq -c -j '.files |= with_entries(.value |= {bytes,sha256,url}) | del(.schema)' < "$1"
printf '%s\n' '"#' '}'
