// SPDX-License-Identifier: Apache-2.0
#include "platform.h"

static HANDLE child, job, sending, receiving;
static OVERLAPPED rx, tx;
static int pending;
static volatile LONG stopped;
static uint8_t input[65536], *line;
static size_t begin, end, used, capacity;

static BOOL WINAPI on_signal(DWORD type) {
    if (type != CTRL_C_EVENT && type != CTRL_BREAK_EVENT && type != CTRL_CLOSE_EVENT) return FALSE;
    InterlockedExchange(&stopped,1);
    return TRUE;
}

int32_t hs_stopping(void) { return InterlockedCompareExchange(&stopped,0,0) || hs_guard_error(); }

uint64_t hs_nano(void) {
    LARGE_INTEGER tick, frequency;
    QueryPerformanceCounter(&tick);
    QueryPerformanceFrequency(&frequency);
    uint64_t n=(uint64_t)tick.QuadPart, hz=(uint64_t)frequency.QuadPart;
    return n/hz*1000000000 + (n%hz)*1000000000/hz;
}
uint64_t hs_millis(void) { return hs_nano()/1000000; }
uint64_t hs_epoch(void) {
    FILETIME ft;
    GetSystemTimeAsFileTime(&ft);
    return ((((uint64_t)ft.dwHighDateTime<<32) | ft.dwLowDateTime)-116444736000000000ULL)/10000000;
}

int32_t hs_date(uint8_t *out, size_t cap) {
    SYSTEMTIME now;
    GetLocalTime(&now);
    char iso[16];
    if (cap!=10 || snprintf(iso,sizeof(iso),"%04u-%02u-%02u",now.wYear,now.wMonth,now.wDay)!=10) return 0;
    memcpy(out,iso,10);
    return 1;
}

int32_t hs_random(uint64_t *v) {
    return BCryptGenRandom(NULL,(PUCHAR)v,sizeof(*v),BCRYPT_USE_SYSTEM_PREFERRED_RNG)==0;
}

static int argument(WCHAR *cmd, size_t *at, const WCHAR *arg) {
    // Кавычки и обратные косые перед кавычкой удваиваются по правилам CRT.
    if (*at+2*wcslen(arg)+4 >= HS_COMMAND) return 0;
    if (*at) cmd[(*at)++]=' ';
    cmd[(*at)++]='"';
    for (;;) {
        size_t count=0;
        while (*arg=='\\') { count++; arg++; }
        if (*arg=='"' || !*arg) count*=2;
        if (*arg=='"') count++;
        for (size_t i=0; i<count; ++i) cmd[(*at)++]='\\';
        if (!*arg) break;
        cmd[(*at)++]=*arg++;
    }
    cmd[(*at)++]='"';
    cmd[*at]=0;
    return 1;
}

static int arguments(WCHAR *cmd, WCHAR *program, const WCHAR *root, WCHAR *words, int gpu) {
    size_t i=0;
    WCHAR *next=wcschr(words,'\n');
    if (next) *next++=0;
    if (gpu ? (wcscmp(words,L"hoshiro-mid-cli") && wcscmp(words,L"hoshiro-family-cli"))
            : wcscmp(words,L"hoshiro-tokenizer")) return 0;
    if (swprintf(program,HS_PATH,L"%ls\\%ls.exe",root,words)<0 || !argument(cmd,&i,program)) return 0;
    while (next) {
        WCHAR *a=next;
        next=wcschr(a,'\n');
        if (next) *next++=0;
        if (!*a || !argument(cmd,&i,a)) return 0;
    }
    return 1;
}

// Сторона клиента асинхронная. Блокирующий ReadFile не должен удерживать
// веб-чат, а запись длинного V не должна зависнуть при смерти вычислителя.
static int channel(HANDLE *parent, HANDLE *peer, int writer, OVERLAPPED *op) {
    WCHAR name[96];
    uint64_t random;
    if (!hs_random(&random) || swprintf(name,HS_COUNT(name),L"\\\\.\\pipe\\hoshiro-%lu-%016llx",
                                      GetCurrentProcessId(),(unsigned long long)random)<0) return 0;
    DWORD mode=writer ? PIPE_ACCESS_OUTBOUND : PIPE_ACCESS_INBOUND;
    *parent=CreateNamedPipeW(name,mode|FILE_FLAG_FIRST_PIPE_INSTANCE|FILE_FLAG_OVERLAPPED,
          PIPE_TYPE_BYTE|PIPE_READMODE_BYTE|PIPE_WAIT|PIPE_REJECT_REMOTE_CLIENTS,1,65536,65536,0,NULL);
    if (*parent==INVALID_HANDLE_VALUE) return 0;
    *peer=CreateFileW(name,writer ? GENERIC_READ : GENERIC_WRITE,0,NULL,OPEN_EXISTING,
                      SECURITY_SQOS_PRESENT|SECURITY_IDENTIFICATION,NULL);
    if (*peer==INVALID_HANDLE_VALUE) return 0;
    memset(op,0,sizeof(*op));
    op->hEvent=CreateEventW(NULL,TRUE,FALSE,NULL);
    return op->hEvent!=NULL;
}

static void cancel_io(HANDLE pipe, OVERLAPPED *op) {
    DWORD got;
    CancelIoEx(pipe,op);
    GetOverlappedResult(pipe,op,&got,TRUE);
}

void hs_end(void) {
    if (pending) cancel_io(receiving,&rx);
    pending=0;
    drop(&sending);
    drop(&receiving);
    drop(&rx.hEvent);
    drop(&tx.hEvent);
    if (child && WaitForSingleObject(child,8000)!=WAIT_OBJECT_0) {
        TerminateJobObject(job,1);
        WaitForSingleObject(child,3000);
    }
    hs_release();
    drop(&child);
    drop(&job);
    free(line);
    line=NULL;
    begin=end=used=capacity=0;
    SetConsoleCtrlHandler(on_signal,FALSE);
}

int32_t hs_spawn(const uint8_t *root, size_t rlen, const uint8_t *args, size_t n, int32_t gpu) {
    if (child || hs_stopping() || (gpu && !hs_event())) return 0;
    WCHAR directory[HS_PATH], app[HS_PATH];
    WCHAR *words=malloc(HS_COMMAND*sizeof(WCHAR)), *cmd=malloc(HS_COMMAND*sizeof(WCHAR));
    HANDLE in=NULL, out=NULL;
    SetConsoleCtrlHandler(on_signal,TRUE);
    int ok=words && cmd && path_wide(root,rlen,directory) && to_wide(args,n,words,HS_COMMAND) &&
        arguments(cmd,app,directory,words,gpu) &&
        channel(&sending,&in,1,&tx) && channel(&receiving,&out,0,&rx) &&
        hs_start(app,cmd,directory,in,out,!gpu,gpu ? hs_event() : NULL,&child,&job) &&
        (!gpu || hs_watch(child));
    drop(&in);
    drop(&out);
    free(words);
    free(cmd);
    if (!ok) hs_end();
    return ok;
}

int32_t hs_alive(void) {
    return child && !hs_stopping() && WaitForSingleObject(child,0)==WAIT_TIMEOUT;
}

int32_t hs_write(const uint8_t *s, size_t n) {
    if (!child || !n || n > (16u<<20)) return 0;
    if (n>=2 && (s[0]=='0' || s[0]=='F') && s[1]==' ' && !hs_reset()) return 0;
    uint64_t until=hs_millis()+120000;
    while (n && !hs_stopping() && hs_millis()<until) {
        DWORD wrote=0;
        ResetEvent(tx.hEvent);
        if (!WriteFile(sending,s,(DWORD)n,&wrote,&tx)) {
            if (GetLastError()!=ERROR_IO_PENDING) return 0;
            for (;;) {
                DWORD status=WaitForSingleObject(tx.hEvent,100);
                if (status==WAIT_OBJECT_0) break;
                if (status!=WAIT_TIMEOUT || hs_stopping() || hs_millis()>=until) {
                    cancel_io(sending,&tx);
                    return 0;
                }
            }
            if (!GetOverlappedResult(sending,&tx,&wrote,FALSE)) return 0;
        }
        if (!wrote || wrote>n) return 0;
        s+=wrote;
        n-=wrote;
    }
    return n==0;
}

static int fill_input(uint64_t until) {
    DWORD got=0;
    if (!pending) {
        ResetEvent(rx.hEvent);
        if (!ReadFile(receiving,input,sizeof(input),&got,&rx)) {
            if (GetLastError()!=ERROR_IO_PENDING) return -1;
            pending=1;
        }
    }
    if (pending) {
        uint64_t now=hs_millis();
        DWORD result=WaitForSingleObject(rx.hEvent,now>=until ? 0 : (DWORD)(until-now));
        if (result==WAIT_TIMEOUT) return 0;
        if (result!=WAIT_OBJECT_0) return -1;
        pending=0;
        if (!GetOverlappedResult(receiving,&rx,&got,FALSE)) return -1;
    }
    begin=0;
    end=got;
    return got ? 1 : -1;
}

int32_t hs_line(int32_t ms) {
    if (!child || ms<0) return -1;
    uint64_t until=hs_millis()+(uint64_t)ms;
    for (;;) {
        if (hs_stopping()) return -1;
        if (begin==end) {
            int rc=fill_input(until);
            if (rc<=0) return rc;
        }
        uint8_t *nl=memchr(input+begin,'\n',end-begin);
        size_t n=nl ? (size_t)(nl-input)-begin : end-begin;
        if (used+n>(16u<<20)) return -1;
        if (used+n>capacity) {
            size_t next=capacity ? capacity : 1024;
            while (next<used+n) next*=2;
            uint8_t *buf=realloc(line,next);
            if (!buf) return -1;
            line=buf;
            capacity=next;
        }
        if (n) memcpy(line+used,input+begin,n);
        begin+=n;
        used+=n;
        if (nl) {
            ++begin;
            if (used && line[used-1]=='\r') --used;
            if (used) return (int32_t)used;
        }
    }
}

int32_t hs_take(uint8_t *dst, size_t n) {
    if (!used || n!=used) return 0;
    memcpy(dst,line,n);
    used=0;
    return 1;
}
