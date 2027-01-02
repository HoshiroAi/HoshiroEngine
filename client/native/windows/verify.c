// SPDX-License-Identifier: Apache-2.0
#include "platform.h"
#include <wincrypt.h>

// Доступ к новым файлам определяется правами каталога профиля Windows.
void hs_private_files(void) {}

int32_t hs_program(uint8_t *out, size_t cap) {
    WCHAR path[HS_PATH];
    DWORD n = GetModuleFileNameW(NULL,path,HS_PATH);
    if (!n || n >= HS_PATH) return -1;
    return path_utf8(path,out,cap);
}

int32_t hs_resolve(const uint8_t *path, size_t n, uint8_t *out, size_t cap) {
    WCHAR name[HS_PATH], dst[HS_PATH];
    if (!path_wide(path,n,name)) return -1;
    HANDLE h = CreateFileW(name,FILE_READ_ATTRIBUTES,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
        NULL,OPEN_EXISTING,FILE_FLAG_BACKUP_SEMANTICS,NULL);
    if (h == INVALID_HANDLE_VALUE) return -1;
    DWORD length = GetFinalPathNameByHandleW(h,dst,HS_PATH,FILE_NAME_NORMALIZED|VOLUME_NAME_DOS);
    CloseHandle(h);
    if (!length || length >= HS_PATH) return -1;
    const WCHAR *result = !wcsncmp(dst,L"\\\\?\\",4) ? dst+4 : dst;
    if (wcslen(result) < 3 || result[1] != ':') return -1;
    return path_utf8(result,out,cap);
}

// Публичный ключ привязан к версии в runtime.blood. Подпись пакета
// проверяется средствами Windows над исходными байтами манифеста.
int32_t hs_signature(const uint8_t *pem, size_t plen, const uint8_t *doc, size_t n,
                     const uint8_t *sig, size_t slen) {
    if (!plen || plen > 16384 || !n || n > 65536 || slen != 384) return 0;
    DWORD len = 0, info_len = 0;
    BYTE der[16384], digest[32];
    len = sizeof(der);
    CERT_PUBLIC_KEY_INFO *info = NULL;
    BCRYPT_ALG_HANDLE alg = NULL;
    BCRYPT_KEY_HANDLE key = NULL;
    BCRYPT_PKCS1_PADDING_INFO padding = {BCRYPT_SHA256_ALGORITHM};
    int ok = CryptStringToBinaryA((LPCSTR)pem,(DWORD)plen,CRYPT_STRING_BASE64HEADER,der,&len,NULL,NULL) &&
        CryptDecodeObjectEx(X509_ASN_ENCODING,X509_PUBLIC_KEY_INFO,der,len,CRYPT_DECODE_ALLOC_FLAG,
                            NULL,&info,&info_len) &&
        CryptImportPublicKeyInfoEx2(X509_ASN_ENCODING,info,0,NULL,&key) &&
        BCryptOpenAlgorithmProvider(&alg,BCRYPT_SHA256_ALGORITHM,NULL,0) == 0 &&
        BCryptHash(alg,NULL,0,(PUCHAR)doc,(ULONG)n,digest,sizeof(digest)) == 0 &&
        BCryptVerifySignature(key,&padding,digest,sizeof(digest),(PUCHAR)sig,(ULONG)slen,BCRYPT_PAD_PKCS1) == 0;
    if (alg) BCryptCloseAlgorithmProvider(alg,0);
    if (key) BCryptDestroyKey(key);
    if (info) LocalFree(info);
    return ok;
}

int hs_hash_file(HANDLE file, uint64_t size, const uint8_t *digest, int full) {
    LARGE_INTEGER actual;
    if (GetFileType(file) != FILE_TYPE_DISK || !GetFileSizeEx(file,&actual) ||
        (uint64_t)actual.QuadPart != size || !size) return 0;
    if (!full) return 1;
    BCRYPT_ALG_HANDLE alg = NULL;
    BCRYPT_HASH_HANDLE state = NULL;
    // Буфер, выровненный на страницу, годится и для прямого чтения GGUF.
    BYTE *data = VirtualAlloc(NULL,1u<<20,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE), result[32];
    LARGE_INTEGER zero = {0};
    int ok = data && SetFilePointerEx(file,zero,NULL,FILE_BEGIN) &&
        BCryptOpenAlgorithmProvider(&alg,BCRYPT_SHA256_ALGORITHM,NULL,0) == 0 &&
        BCryptCreateHash(alg,&state,NULL,0,NULL,0,0) == 0;
    uint64_t bytes = 0;
    while (ok && bytes < size) {
        DWORD got = 0;
        ok = ReadFile(file,data,1u<<20,&got,NULL) && got && BCryptHashData(state,data,got,0) == 0;
        bytes += got;
    }
    ok = ok && bytes == size && BCryptFinishHash(state,result,sizeof(result),0) == 0 &&
         !memcmp(result,digest,32);
    if (state) BCryptDestroyHash(state);
    if (alg) BCryptCloseAlgorithmProvider(alg,0);
    if (data) VirtualFree(data,0,MEM_RELEASE);
    return ok;
}

int32_t hs_file(const uint8_t *s, size_t n, uint64_t size, const uint8_t *digest, size_t len,
                int32_t weight, int32_t full) {
    WCHAR path[HS_PATH];
    if (len != 32 || !path_wide(s,n,path)) return 0;
    // На больших файлах не заполняем системный кеш перед загрузкой GPU.
    // Младшие компоненты и чтение только длины не нуждаются в прямом вводе.
    DWORD flags = weight && full && size >= (128u<<20) ? FILE_FLAG_NO_BUFFERING : FILE_FLAG_SEQUENTIAL_SCAN;
    if (!weight) flags |= FILE_FLAG_OPEN_REPARSE_POINT;
    HANDLE file = CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,flags,NULL);
    if (file == INVALID_HANDLE_VALUE) return 0;
    BY_HANDLE_FILE_INFORMATION info;
    int ok = GetFileInformationByHandle(file,&info) &&
        !(info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT)) &&
        hs_hash_file(file,size,digest,full);
    CloseHandle(file);
    return ok;
}
