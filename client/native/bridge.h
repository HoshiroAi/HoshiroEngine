// SPDX-License-Identifier: Apache-2.0
#ifndef HOSHIRO_NATIVE_BRIDGE_H
#define HOSHIRO_NATIVE_BRIDGE_H
#define _GNU_SOURCE 1
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

// Из Blood передаются срезы UTF-8. В системных именах запрещён встроенный NUL.
static inline int hs_path(char dst[PATH_MAX], const uint8_t *s, size_t n) {
    if (!n || n >= PATH_MAX || s[0] != '/' || memchr(s, 0, n)) return 0;
    memcpy(dst, s, n);
    dst[n] = 0;
    return 1;
}
#endif
