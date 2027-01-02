// SPDX-License-Identifier: Apache-2.0
#include "platform.h"

// Windows 0.5.1 использует блокировку первого байта файла в LocalAppData
// и событие отмены с раздельными именами сеансов.
struct gpu_memory { uint64_t total, free, used; };
struct app { unsigned pid; uint64_t used; unsigned gi, ci; };
static struct {
    HMODULE library;
    int (*init)(void);
    int (*shutdown)(void);
    int (*device)(unsigned,void **);
    int (*temperature)(void *,unsigned,unsigned *);
    int (*memory)(void *,struct gpu_memory *);
    int (*running)(void *,unsigned *,struct app *);
    void *gpu;
    int ready;
} nv;
static struct hs_limits limits;
static HANDLE lock_file, cancel, stop_watch, watcher;
static WCHAR event_name[96];
static volatile LONG failure;
static int lock_session(void) {
    WCHAR path[HS_PATH];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA",path,HS_PATH);
    if (!n || n >= HS_PATH-48) return 0;
    wcscat(path,L"\\HoshiroEngine");
    if (!CreateDirectoryW(path,NULL) && GetLastError() != ERROR_ALREADY_EXISTS) return 0;
    wcscat(path,L"\\hoshiro-sm86.lock");
    lock_file = CreateFileW(path,GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE,
                            NULL,OPEN_ALWAYS,FILE_FLAG_OPEN_REPARSE_POINT,NULL);
    BY_HANDLE_FILE_INFORMATION info;
    OVERLAPPED pos = {0};
    if (lock_file == INVALID_HANDLE_VALUE || !GetFileInformationByHandle(lock_file,&info) ||
        (info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) ||
        !LockFileEx(lock_file,LOCKFILE_EXCLUSIVE_LOCK|LOCKFILE_FAIL_IMMEDIATELY,0,1,0,&pos)) return 0;
    unsigned parts[4];
    if (BCryptGenRandom(NULL,(PUCHAR)parts,sizeof(parts),BCRYPT_USE_SYSTEM_PREFERRED_RNG)) return 0;
    if (swprintf(event_name,HS_COUNT(event_name),L"Local\\HoshiroEngine-%08x%08x%08x%08x",
                 parts[0],parts[1],parts[2],parts[3]) < 0) return 0;
    SetLastError(0);
    cancel = CreateEventW(NULL,FALSE,FALSE,event_name);
    return cancel && GetLastError() != ERROR_ALREADY_EXISTS;
}

static int init_nvml(void) {
    nv.library = LoadLibraryExW(L"nvml.dll",NULL,LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!nv.library) return 0;
#define GPU(name,symbol) do { \
    FARPROC f = GetProcAddress(nv.library,symbol); \
    if (!f) return 0; \
    memcpy(&nv.name,&f,sizeof(f)); \
} while (0)
    GPU(init,"nvmlInit_v2");
    GPU(shutdown,"nvmlShutdown");
    GPU(device,"nvmlDeviceGetHandleByIndex_v2");
    GPU(temperature,"nvmlDeviceGetTemperature");
    GPU(memory,"nvmlDeviceGetMemoryInfo");
    GPU(running,"nvmlDeviceGetComputeRunningProcesses_v3");
#undef GPU
    if (nv.init()) return 0;
    nv.ready = 1;
    return nv.device(0,&nv.gpu) == 0;
}

static int inspect(DWORD pid) {
    struct app apps[128];
    struct gpu_memory memory;
    unsigned count = HS_COUNT(apps), temp;
    if (nv.temperature(nv.gpu,0,&temp) || nv.memory(nv.gpu,&memory)) return 2;
    int status = nv.running(nv.gpu,&count,apps);
    // В WDDM отдельные счётчики могут быть недоступны. Общие лимиты
    // температуры, RAM, свободной VRAM и резерва commit остаются обязательны.
    if (status != 3) {
        if (status || count > HS_COUNT(apps)) return 2;
        for (unsigned i=0; i<count; ++i) {
            if (!pid || apps[i].pid != pid) return 3;
            if (apps[i].used != UINT64_MAX && apps[i].used > ((uint64_t)limits.vram << 20)) return 4;
        }
    }
    if (temp >= (pid ? 80u : 58u)) return 7;
    if ((memory.free >> 20) < (uint64_t)(pid ? 256 : limits.free_vram)) return 4;
    MEMORYSTATUSEX host = {.dwLength=sizeof(host)};
    if (!GlobalMemoryStatusEx(&host)) return 5;
    uint64_t ram = (uint64_t)(pid ? 8192 : limits.available);
    if ((host.ullAvailPhys >> 20) < ram || (host.ullAvailPageFile >> 20) < ram) return 9;
    return 0;
}

int32_t hs_guard(const struct hs_limits *plan) {
    if (!plan || lock_file || plan->free_vram < 1 || plan->available < 1 || plan->vram < 1) return 1;
    limits = *plan;
    int err = !lock_session() ? 1 : !init_nvml() ? 2 : 0;
    for (int i=0; !err && i<3; ++i) {
        if (i) Sleep(1000);
        err = hs_stopping() ? 10 : inspect(0);
    }
    if (err) hs_release();
    return err;
}

int32_t hs_guard_error(void) { return InterlockedCompareExchange(&failure,0,0); }
const WCHAR *hs_event(void) { return nv.ready && cancel ? event_name : NULL; }
int hs_reset(void) { return !cancel || ResetEvent(cancel); }
void hs_cancel(void) {
    if (cancel && !SetEvent(cancel)) InterlockedExchange(&failure,10);
}

static DWORD WINAPI observe(LPVOID arg) {
    HANDLE child = (HANDLE)arg;
    HANDLE handles[] = {stop_watch, child};
    DWORD pid = GetProcessId(child);
    for (;;) {
        DWORD rc = WaitForMultipleObjects(2,handles,FALSE,200);
        if (rc == WAIT_OBJECT_0 || rc == WAIT_OBJECT_0+1) return 0;
        int err = rc == WAIT_TIMEOUT && pid ? inspect(pid) : 5;
        if (err) {
            InterlockedExchange(&failure,err);
            TerminateProcess(child,1);
            return 0;
        }
    }
}

int hs_watch(HANDLE child) {
    if (!nv.ready || watcher || !child) return 0;
    stop_watch = CreateEventW(NULL,TRUE,FALSE,NULL);
    if (stop_watch) watcher = CreateThread(NULL,0,observe,child,0,NULL);
    return watcher != NULL;
}

void hs_release(void) {
    if (watcher) {
        SetEvent(stop_watch);
        WaitForSingleObject(watcher,INFINITE);
    }
    drop(&watcher);
    drop(&stop_watch);
    if (nv.ready) nv.shutdown();
    if (nv.library) FreeLibrary(nv.library);
    memset(&nv,0,sizeof(nv));
    drop(&cancel);
    drop(&lock_file);
}
