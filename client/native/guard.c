// SPDX-License-Identifier: Apache-2.0
#include "worker.h"
#include <dlfcn.h>
#include <pthread.h>
#include <pwd.h>
#include <signal.h>
#include <stdatomic.h>
#include <sys/file.h>

// ABI NVML соответствует nvmlProcessInfo_v2_t и nvmlMemory_t.
// Библиотека требуется только при запуске GPU.
typedef struct { uint32_t pid; uint64_t mem; uint32_t gi, ci; } hs_app;
typedef struct { uint64_t total, free, used; } hs_memory;
_Static_assert(sizeof(hs_app) == 24 && sizeof(hs_memory) == 24, "NVML ABI");
static struct {
    void *lib, *gpu;
    int (*init)(void), (*shutdown)(void);
    int (*device)(unsigned, void **);
    int (*apps)(void *, unsigned *, hs_app *);
    int (*temp)(void *, unsigned, unsigned *);
    int (*memory)(void *, hs_memory *);
    int ready;
} nv;

static struct hs_limits limits;
static uint64_t initial_swap;
static int locks[2] = {-1,-1};
static pthread_t monitor;
static int watching;
static atomic_int finished, failure;

static int load_nvml(void) {
    nv.lib = dlopen("libnvidia-ml.so.1", RTLD_LOCAL | RTLD_NOW);
    if (!nv.lib) return 0;
#define NEED(member, entry) do { if (!(nv.member = dlsym(nv.lib, entry))) return 0; } while (0)
    NEED(init, "nvmlInit_v2");
    NEED(shutdown, "nvmlShutdown");
    NEED(device, "nvmlDeviceGetHandleByIndex_v2");
    NEED(apps, "nvmlDeviceGetComputeRunningProcesses_v3");
    NEED(temp, "nvmlDeviceGetTemperature");
    NEED(memory, "nvmlDeviceGetMemoryInfo");
#undef NEED
    if (nv.init()) return 0;
    nv.ready = 1;
    return nv.device(0, &nv.gpu) == 0;
}

static int lock_at(int slot, const char *path) {
    int fd = open(path, O_CREAT | O_WRONLY | O_NONBLOCK | O_NOFOLLOW, 0600);
    if (fd < 0) return 0;
    struct stat st;
    // Эти два дескриптора наследует только вычислительный процесс.
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != getuid() ||
        flock(fd, LOCK_EX | LOCK_NB)) {
        close(fd);
        return 0;
    }
    locks[slot] = fd;
    return 1;
}

static int acquire(void) {
    struct passwd *pw = getpwuid(getuid());
    char path[PATH_MAX];
    const char *xdg = getenv("XDG_RUNTIME_DIR");
    if (!pw || !xdg || *xdg != '/') return 0;
    if (snprintf(path, sizeof(path), "%s/DoryBF16Bench", pw->pw_dir) >= PATH_MAX) return 0;
    struct stat st;
    if (!stat(path, &st)) {
        if (!S_ISDIR(st.st_mode) ||
            snprintf(path, sizeof(path), "%s/DoryBF16Bench/run.lock", pw->pw_dir) >= PATH_MAX ||
            !lock_at(0, path)) return 0;
    } else if (errno != ENOENT) return 0;
    if (snprintf(path, sizeof(path), "%s/hoshiro-sm86.lock", xdg) >= PATH_MAX) return 0;
    return lock_at(1, path);
}

static int counter(const char *file, const char *label, uint64_t *value) {
    char row[256];
    FILE *f = fopen(file, "re");
    if (!f) return 0;
    int ok = 0;
    while (fgets(row, sizeof(row), f)) {
        if (strncmp(row, label, strlen(label))) continue;
        char *end;
        errno = 0;
        const char *p = row + strlen(label);
        *value = strtoull(p, &end, 10);
        ok = errno == 0 && end != p;
        break;
    }
    fclose(f);
    return ok;
}

// Для сравнения с 1.00 и 2.00 читаем сотые доли без зависимости от LC_NUMERIC.
static int memory_pressure(unsigned *value) {
    FILE *f = fopen("/proc/pressure/memory", "re");
    if (!f) return 0;
    unsigned whole, fraction;
    int ok = fscanf(f, "some %*[^\n]\nfull avg10=%u.%2u", &whole, &fraction) == 2;
    if (ok) *value = whole * 100 + fraction;
    fclose(f);
    return ok;
}

static int inspect(pid_t pid) {
    hs_app apps[64];
    unsigned count = 64, temp, pressure;
    uint64_t pages, available, free_kib;
    if (nv.apps(nv.gpu, &count, apps) || count > 64 || nv.temp(nv.gpu, 0, &temp)) return 2;
    for (unsigned i = 0; i < count; ++i) {
        if (!pid || apps[i].pid != (unsigned)pid) return 3;
        if (apps[i].mem > ((uint64_t)limits.vram << 20)) return 4;
    }
    if (!counter("/proc/vmstat", "pswpout ", &pages) ||
        !counter("/proc/meminfo", "MemAvailable:", &available) ||
        !counter("/proc/meminfo", "MemFree:", &free_kib) ||
        !memory_pressure(&pressure)) return 5;
    if (pages > initial_swap + 4096) return 6;
    if (temp >= (pid ? 80u : 58u)) return 7;
    if (pid ? pressure > 200 : pressure >= 100) return 8;
    if (available / 1024 < (pid ? 8192u : (uint64_t)limits.available) ||
        free_kib / 1024 < (pid ? 2048u : (uint64_t)limits.free_ram)) return 9;
    if (!pid) {
        hs_memory mem;
        if (nv.memory(nv.gpu, &mem)) return 2;
        if (mem.free < ((uint64_t)limits.free_vram << 20)) return 4;
    }
    return 0;
}

int32_t hs_guard(const struct hs_limits *plan) {
    if (locks[1] >= 0 || !acquire()) return 1;
    if (!load_nvml()) return 2;
    if (!counter("/proc/vmstat", "pswpout ", &initial_swap)) return 5;
    limits = *plan;
    for (int i = 0; i < 3; ++i) {
        if (i) usleep(1000000);
        if (hs_stopping()) return 10;
        int code = inspect(0);
        if (code) return code;
    }
    return 0;
}

int hs_is_guarded(void) { return nv.ready && locks[1] >= 0; }
int32_t hs_guard_error(void) { return atomic_load(&failure); }

static void *watch(void *arg) {
    pid_t pid = (pid_t)(intptr_t)arg;
    while (!atomic_load(&finished)) {
        usleep(50000);
        if (atomic_load(&finished)) break;
        int code = inspect(pid);
        if (code) {
            atomic_store(&failure, code);
            if (!atomic_load(&finished)) (void)kill(pid, SIGTERM);
            break;
        }
    }
    return NULL;
}

int hs_watch(pid_t pid) {
    atomic_store(&finished, 0);
    watching = !pthread_create(&monitor, NULL, watch, (void *)(intptr_t)pid);
    return watching;
}

void hs_unwatch(void) {
    if (watching) {
        atomic_store(&finished, 1);
        pthread_join(monitor, NULL);
        watching = 0;
    }
}

void hs_release(void) {
    if (nv.ready) (void)nv.shutdown();
    if (nv.lib) dlclose(nv.lib);
    memset(&nv, 0, sizeof(nv));
    for (int i = 0; i < 2; ++i) {
        if (locks[i] >= 0) close(locks[i]);
        locks[i] = -1;
    }
}
