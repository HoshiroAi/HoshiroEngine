// SPDX-License-Identifier: Apache-2.0
#ifndef HOSHIRO_WINDOWS_PLATFORM_H
#define HOSHIRO_WINDOWS_PLATFORM_H
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <windows.h>
#include <bcrypt.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <limits.h>
#include <wchar.h>

#define HS_PATH 4096
#define HS_COMMAND 32768
#define HS_COUNT(a) (sizeof(a)/sizeof((a)[0]))
static inline void drop(HANDLE *h) {
    if (*h && *h != INVALID_HANDLE_VALUE) CloseHandle(*h);
    *h = NULL;
}

static inline int to_wide(const uint8_t *s, size_t n, WCHAR *dst, size_t cap) {
    if (!n || n >= cap || n > INT_MAX || memchr(s,0,n)) return 0;
    int count = MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,(LPCSTR)s,(int)n,dst,(int)(cap-1));
    dst[count] = 0;
    return count;
}

static inline int path_wide(const uint8_t *s, size_t n, WCHAR *dst) {
    int count = to_wide(s,n,dst,HS_PATH);
    if (count < 3 || dst[1] != ':' || (dst[2] != '/' && dst[2] != '\\') ||
        !((dst[0] >= 'a' && dst[0] <= 'z') || (dst[0] >= 'A' && dst[0] <= 'Z'))) return 0;
    for (int i=2; i<count; ++i) {
        if (dst[i] == ':' || dst[i] < 32) return 0;
        if (dst[i] == '/') dst[i] = '\\';
    }
    return count;
}

static inline int32_t path_utf8(const WCHAR *s, uint8_t *out, size_t cap) {
    if (!*s || !cap || cap > INT_MAX) return -1;
    int count = WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,s,(int)wcslen(s),(LPSTR)out,(int)cap,NULL,NULL);
    if (!count) return -1;
    for (int i=0; i<count; ++i) if (out[i]=='\\') out[i]='/';
    return count;
}

struct hs_limits { int64_t available, free_ram, free_vram, vram; };
uint64_t hs_millis(void);
int32_t hs_stopping(void);
int32_t hs_guard_error(void);
const WCHAR *hs_event(void);
int hs_reset(void);
void hs_cancel(void);
int hs_watch(HANDLE child);
void hs_release(void);
int hs_hash_file(HANDLE file, uint64_t size, const uint8_t *digest, int full);
int hs_start(const WCHAR *app, WCHAR *cmd, const WCHAR *directory, HANDLE input,
             HANDLE output, int quiet, const WCHAR *event, HANDLE *child, HANDLE *job);
#endif
