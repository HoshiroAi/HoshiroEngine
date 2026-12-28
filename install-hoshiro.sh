#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
for cmd in python3 openssl; do
    command -v "$cmd" >/dev/null || { echo "Не найден $cmd" >&2; exit 1; }
done
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else "Требуется Python 3.10+")'
exec python3 -I "$(dirname "$0")/hoshiro.py" install "$@"
