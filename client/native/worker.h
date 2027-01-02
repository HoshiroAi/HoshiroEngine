// SPDX-License-Identifier: Apache-2.0
#ifndef HOSHIRO_NATIVE_WORKER_H
#define HOSHIRO_NATIVE_WORKER_H
#include "bridge.h"

struct hs_limits {
    int64_t available, free_ram, free_vram, vram;
};

int hs_watch(pid_t pid);
void hs_unwatch(void);
int32_t hs_guard_error(void);
void hs_release(void);
int hs_is_guarded(void);
uint64_t hs_millis(void);
int32_t hs_stopping(void);
#endif
