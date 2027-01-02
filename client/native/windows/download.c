// SPDX-License-Identifier: Apache-2.0
#include "platform.h"

static int fetch_to(HANDLE part, const WCHAR *url, uint64_t size, uint64_t offset) {
    WCHAR system[HS_PATH], app[HS_PATH], cmd[HS_PATH+4096], resume[80]={0};
    UINT n=GetSystemDirectoryW(system,HS_PATH);
    if (!n || n>=HS_PATH-12 || swprintf(app,HS_PATH,L"%ls\\curl.exe",system)<0) return 0;
    if (offset && swprintf(resume,HS_COUNT(resume),L" --continue-at %llu",(unsigned long long)offset)<0) return 0;
    if (swprintf(cmd,HS_COUNT(cmd),L"\"%ls\" -q --fail --location --max-redirs 10 --proto =https "
                 L"--proto-redir =https --connect-timeout 20 --speed-time 60 --speed-limit 10240 "
                 L"--max-filesize %llu --progress-bar%ls -- \"%ls\"",app,(unsigned long long)size,resume,url)<0) return 0;
    LARGE_INTEGER start={.QuadPart=(LONGLONG)offset};
    if (!SetFilePointerEx(part,start,NULL,FILE_BEGIN)) return 0;
    HANDLE child=NULL, job=NULL;
    if (!hs_start(app,cmd,system,NULL,part,0,NULL,&child,&job)) return 0;
    DWORD status=1;
    int ok=WaitForSingleObject(child,INFINITE)==WAIT_OBJECT_0 && GetExitCodeProcess(child,&status) && !status;
    drop(&job);
    drop(&child);
    return ok;
}

// Работаем с одним дескриптором до атомарного переименования. Файл .part
// не может подмениться между проверкой размеров, SHA-256 и регистрацией.
int32_t hs_fetch(const uint8_t *name, size_t n, const uint8_t *uri, size_t len,
                 uint64_t size, const uint8_t *digest, size_t dlen) {
    WCHAR final[HS_PATH], tmp[HS_PATH], url[2048], folder[HS_PATH];
    int count=path_wide(name,n,final);
    if (!count || count+6>HS_PATH || !size || dlen!=32 || !to_wide(uri,len,url,HS_COUNT(url)) ||
        wcsncmp(url,L"https://huggingface.co/",23) || wcspbrk(url,L" \r\n\t\"\\")) return 1;
    DWORD attr=GetFileAttributesW(final);
    if (attr!=INVALID_FILE_ATTRIBUTES || GetLastError()!=ERROR_FILE_NOT_FOUND) return 2;
    wcscpy(tmp,final);
    wcscat(tmp,L".part");
    wcscpy(folder,final);
    WCHAR *slash=wcsrchr(folder,'\\');
    if (!slash) return 1;
    slash[1]=0;
    HANDLE file=CreateFileW(tmp,GENERIC_READ|GENERIC_WRITE|DELETE,0,NULL,OPEN_ALWAYS,
                             FILE_FLAG_OPEN_REPARSE_POINT|FILE_FLAG_SEQUENTIAL_SCAN,NULL);
    if (file==INVALID_HANDLE_VALUE) return 3;
    int result=3;
    BY_HANDLE_FILE_INFORMATION info;
    LARGE_INTEGER actual;
    if (!GetFileInformationByHandle(file,&info) || info.nNumberOfLinks!=1 ||
        (info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT)) ||
        !GetFileSizeEx(file,&actual) || (uint64_t)actual.QuadPart>size) goto finish;
    uint64_t offset=(uint64_t)actual.QuadPart;
    if (offset<size) {
        ULARGE_INTEGER free_bytes;
        result=4;
        if (!GetDiskFreeSpaceExW(folder,&free_bytes,NULL,NULL) || free_bytes.QuadPart<size-offset+(12ULL<<30)) goto finish;
        result=5;
        if (!fetch_to(file,url,size,offset)) goto finish;
    }
    result=6;
    if (!FlushFileBuffers(file) || !hs_hash_file(file,size,digest,1)) goto finish;
    result=7;
    DWORD bytes=sizeof(FILE_RENAME_INFO)+(DWORD)count*sizeof(WCHAR);
    FILE_RENAME_INFO *dest=calloc(1,bytes);
    if (dest) {
        dest->ReplaceIfExists=FALSE;
        dest->FileNameLength=(DWORD)count*sizeof(WCHAR);
        memcpy(dest->FileName,final,dest->FileNameLength);
        if (SetFileInformationByHandle(file,FileRenameInfo,dest,bytes)) result=0;
        free(dest);
    }
finish:
    CloseHandle(file);
    return result;
}
