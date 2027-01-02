#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Определяем путь один раз, даже если current обновится во время запуска.
set -eu
self=$(readlink -f -- "$0")
dir=${self%/*}
case ${1-} in
    rollback) shift; exec "$dir/rollback.sh" "$@" ;;
    *) exec "$dir/hoshiro" "$@" ;;
esac
