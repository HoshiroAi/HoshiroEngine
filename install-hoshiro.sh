#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
for cmd in python3 openssl; do
    command -v "$cmd" >/dev/null || { echo "Не найден $cmd" >&2; exit 1; }
done
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else "Требуется Python 3.10+")'
client="$(dirname "$0")/hoshiro.py"
if [ "${1:-}" = --check ]; then
    shift
    exec python3 -I "$client" plan "$@"
fi
if [ "${1:-}" = --model-only ]; then
    exec python3 -I "$client" setup
fi
ask=1
if [ "${1:-}" = --no-models ]; then
    ask=0
    shift
fi
python3 -I "$client" install "$@"
if [ "$ask" = 1 ] && [ -t 0 ]; then
    exec python3 -I "$client" setup
fi
