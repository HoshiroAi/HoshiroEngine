#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
# Для обоих имён используется установщик текущего выпуска.
exec /bin/sh "$(dirname "$0")/install.sh" "$@"
