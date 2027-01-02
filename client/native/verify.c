// SPDX-License-Identifier: Apache-2.0
#include "bridge.h"
#include <openssl/evp.h>
#include <openssl/pem.h>

#include <dlfcn.h>

// На целевых дистрибутивах установлена одна из двух ABI OpenSSL. Берём
// системную библиотеку до проверки пакета. Для дочернего ядра остаётся
// его собственная проверенная libcrypto. Своя криптография не нужна.
#define HS_CRYPTO_SYMBOLS(X) \
    X(BIO_new_mem_buf) X(BIO_free) X(PEM_read_bio_PUBKEY) X(EVP_PKEY_free) \
    X(EVP_MD_CTX_new) X(EVP_MD_CTX_free) X(EVP_sha256) \
    X(EVP_DigestVerifyInit) X(EVP_DigestVerify) \
    X(EVP_DigestInit_ex) X(EVP_DigestUpdate) X(EVP_DigestFinal_ex)

struct hs_crypto {
    void *lib;
#define FIELD(sym) __typeof__(&sym) sym;
    HS_CRYPTO_SYMBOLS(FIELD)
#undef FIELD
};
static struct hs_crypto api;

static int load_crypto(void) {
    if (api.lib) return 1;
    const char *names[] = {"libcrypto.so.4", "libcrypto.so.3"};
    for (size_t i = 0; i < sizeof(names) / sizeof(*names); ++i) {
        struct hs_crypto candidate = {.lib = dlopen(names[i], RTLD_NOW | RTLD_LOCAL)};
        if (!candidate.lib) continue;
        int valid = 1;
#define LOAD(sym) if (!(candidate.sym = dlsym(candidate.lib, #sym))) valid = 0;
        HS_CRYPTO_SYMBOLS(LOAD)
#undef LOAD
        if (valid) { api = candidate; return 1; }
        dlclose(candidate.lib);
    }
    return 0;
}

void hs_private_files(void) { (void)umask(0077); }

int32_t hs_resolve(const uint8_t *path, size_t len, uint8_t *out, size_t cap) {
    char src[PATH_MAX], dst[PATH_MAX];
    if (!hs_path(src, path, len) || !realpath(src, dst) || strlen(dst) > cap) return -1;
    memcpy(out, dst, strlen(dst));
    return (int32_t)strlen(dst);
}

// Проверяются непосредственно те байты манифеста, которые разбирает Blood.
int32_t hs_signature(const uint8_t *pem, size_t plen, const uint8_t *doc, size_t len,
                     const uint8_t *sig, size_t slen) {
    if (!load_crypto()) return -1;
    if (!plen || plen > INT_MAX || !slen || !len) return 0;
    BIO *bio = api.BIO_new_mem_buf(pem, (int)plen);
    EVP_PKEY *key = bio ? api.PEM_read_bio_PUBKEY(bio, NULL, NULL, NULL) : NULL;
    EVP_MD_CTX *ctx = api.EVP_MD_CTX_new();
    int ok = key && ctx &&
        api.EVP_DigestVerifyInit(ctx, NULL, api.EVP_sha256(), NULL, key) == 1 &&
        api.EVP_DigestVerify(ctx, sig, slen, doc, len) == 1;
    api.EVP_MD_CTX_free(ctx);
    api.EVP_PKEY_free(key);
    api.BIO_free(bio);
    return ok;
}

// Для больших GGUF освобождаем прочитанные страницы порциями. Внутреннюю
// проверку блоков при загрузке V4 выполняет подписанный вычислительный модуль.
int32_t hs_file(const uint8_t *name, size_t len, uint64_t size, const uint8_t *digest,
                size_t dlen, int32_t weight, int32_t full) {
    char path[PATH_MAX];
    if ((full && !load_crypto()) || !hs_path(path, name, len) || dlen != 32 || !size) return 0;
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK | (weight ? 0 : O_NOFOLLOW));
    if (fd < 0) return 0;
    struct stat st;
    int ok = !fstat(fd, &st) && S_ISREG(st.st_mode) && (uint64_t)st.st_size == size;
    if (ok && full) {
        EVP_MD_CTX *ctx = api.EVP_MD_CTX_new();
        const size_t step = 1u << 20;
        uint8_t *buf = malloc(step), hash[32];
        uint64_t read_bytes = 0, advised = 0;
        ok = buf && ctx && api.EVP_DigestInit_ex(ctx, api.EVP_sha256(), NULL) == 1;
        if (weight) (void)posix_fadvise(fd, 0, 0, POSIX_FADV_SEQUENTIAL);
        while (ok && read_bytes < size) {
            ssize_t n = read(fd, buf, step);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) { ok = 0; break; }
            ok = api.EVP_DigestUpdate(ctx, buf, (size_t)n) == 1;
            read_bytes += (size_t)n;
            if ((weight || size >= (1u << 20)) &&
                (read_bytes - advised >= (128u << 20) || read_bytes == size)) {
                (void)posix_fadvise(fd, (off_t)advised, (off_t)(read_bytes - advised), POSIX_FADV_DONTNEED);
                advised = read_bytes;
            }
        }
        unsigned int written = 0;
        ok = ok && read_bytes == size && api.EVP_DigestFinal_ex(ctx, hash, &written) == 1 &&
            written == 32 && !memcmp(hash, digest, 32);
        api.EVP_MD_CTX_free(ctx);
        free(buf);
    }
    close(fd);
    return ok;
}
