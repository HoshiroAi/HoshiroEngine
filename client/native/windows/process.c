// SPDX-License-Identifier: Apache-2.0
#include "platform.h"

static int add_env(WCHAR *block, size_t *used, const WCHAR *key, const WCHAR *value) {
    size_t a=wcslen(key), b=wcslen(value);
    if (*used+a+b+3 > HS_COMMAND) return 0;
    memcpy(block+*used,key,a*sizeof(WCHAR));
    *used+=a;
    block[(*used)++] = '=';
    memcpy(block+*used,value,(b+1)*sizeof(WCHAR));
    *used+=b+1;
    return 1;
}

// Дочерние процессы не получают параметры CUDA, пользовательские настройки
// клиента, токены загрузки или произвольные каталоги из PATH.
static int child_env(WCHAR *block, const WCHAR *directory, const WCHAR *event) {
    static const WCHAR *const names[] = {
        L"APPDATA", L"HOSHIRO_CANCEL_EVENT", L"LOCALAPPDATA", L"PATH", L"PROGRAMDATA",
        L"SYSTEMDRIVE", L"SYSTEMROOT", L"TEMP", L"TMP", L"USERPROFILE", L"WINDIR"
    };
    WCHAR value[2*HS_PATH+2], system[HS_PATH];
    UINT n = GetSystemDirectoryW(system,HS_PATH);
    if (!n || n >= HS_PATH) return 0;
    size_t used=0;
    for (size_t i=0; i<HS_COUNT(names); ++i) {
        const WCHAR *key=names[i];
        if (!wcscmp(key,L"HOSHIRO_CANCEL_EVENT")) {
            if (event && !add_env(block,&used,key,event)) return 0;
        } else if (!wcscmp(key,L"PATH")) {
            if (swprintf(value,HS_COUNT(value),L"%ls;%ls",directory,system)<0 ||
                !add_env(block,&used,key,value)) return 0;
        } else {
            DWORD len = GetEnvironmentVariableW(key,value,HS_COUNT(value));
            if (!len) continue;
            if (len >= HS_COUNT(value) || !add_env(block,&used,key,value)) return 0;
        }
    }
    block[used] = 0;
    return 1;
}

static HANDLE inherited(HANDLE h, DWORD access) {
    HANDLE result = NULL;
    if (h && h != INVALID_HANDLE_VALUE &&
        DuplicateHandle(GetCurrentProcess(),h,GetCurrentProcess(),&result,0,TRUE,DUPLICATE_SAME_ACCESS))
        return result;
    if (h) return NULL;
    SECURITY_ATTRIBUTES sa = {sizeof(sa),NULL,TRUE};
    result = CreateFileW(L"NUL",access,FILE_SHARE_READ|FILE_SHARE_WRITE,&sa,OPEN_EXISTING,0,NULL);
    return result == INVALID_HANDLE_VALUE ? NULL : result;
}

// Сначала назначаем дочерний процесс объекту задания Windows. До этого
// его главный поток приостановлен. При аварии клиента ядро не останется в VRAM.
int hs_start(const WCHAR *app, WCHAR *cmd, const WCHAR *directory, HANDLE input,
             HANDLE output, int quiet, const WCHAR *event, HANDLE *child, HANDLE *job) {
    int ok=0, attrs=0;
    WCHAR *env=calloc(HS_COMMAND,sizeof(WCHAR));
    STARTUPINFOEXW si={0};
    si.StartupInfo.cb=sizeof(si);
    si.StartupInfo.dwFlags=STARTF_USESTDHANDLES;
    HANDLE handles[3] = {inherited(input,GENERIC_READ),inherited(output,GENERIC_WRITE),NULL};
    if (!quiet) handles[2]=inherited(GetStdHandle(STD_ERROR_HANDLE),GENERIC_WRITE);
    if (!handles[2]) handles[2]=inherited(NULL,GENERIC_WRITE);
    si.StartupInfo.hStdInput=handles[0];
    si.StartupInfo.hStdOutput=handles[1];
    si.StartupInfo.hStdError=handles[2];
    PROCESS_INFORMATION process={0};
    SIZE_T size=0;
    HANDLE group=CreateJobObjectW(NULL,NULL);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits={0};
    limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!handles[0] || !handles[1] || !handles[2] || !group || !env || !child_env(env,directory,event)) goto finish;
    if (!SetInformationJobObject(group,JobObjectExtendedLimitInformation,&limits,sizeof(limits))) goto finish;
    InitializeProcThreadAttributeList(NULL,1,0,&size);
    if (!size || !(si.lpAttributeList=malloc(size))) goto finish;
    if (!InitializeProcThreadAttributeList(si.lpAttributeList,1,0,&size)) goto finish;
    attrs=1;
    if (!UpdateProcThreadAttribute(si.lpAttributeList,0,PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                    handles,sizeof(handles),NULL,NULL)) goto finish;
    DWORD flags=CREATE_SUSPENDED|CREATE_UNICODE_ENVIRONMENT|CREATE_NO_WINDOW|EXTENDED_STARTUPINFO_PRESENT;
    if (!CreateProcessW(app,cmd,NULL,NULL,TRUE,flags,env,directory,&si.StartupInfo,&process)) goto finish;
    if (!AssignProcessToJobObject(group,process.hProcess) || ResumeThread(process.hThread)==(DWORD)-1) {
        TerminateProcess(process.hProcess,1);
        WaitForSingleObject(process.hProcess,5000);
        goto finish;
    }
    *child=process.hProcess;
    *job=group;
    ok=1;
finish:
    if (!ok) {
        drop(&process.hProcess);
        drop(&group);
    }
    drop(&process.hThread);
    for (int i=0; i<3; ++i) drop(&handles[i]);
    if (attrs) DeleteProcThreadAttributeList(si.lpAttributeList);
    free(si.lpAttributeList);
    free(env);
    return ok;
}
