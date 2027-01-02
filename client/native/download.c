// SPDX-License-Identifier: Apache-2.0
#include "bridge.h"
#include <signal.h>
#include <sys/file.h>
#include <sys/prctl.h>
#include <sys/statvfs.h>
#include <sys/wait.h>

extern int32_t hs_file(const uint8_t *, size_t, uint64_t, const uint8_t *,
                       size_t, int32_t, int32_t);

// Запуск без shell и без конфигурации curl пользователя. Выход направлен
// в уже открытый дескриптор, чтобы curl не открывал файл повторно по имени.
static int transfer(int out, char *url, uint64_t bytes, uint64_t offset) {
    char max[32], start[32];
    snprintf(max, sizeof(max), "%llu", (unsigned long long)bytes);
    snprintf(start, sizeof(start), "%llu", (unsigned long long)offset);
    char *args[40] = {
        "/usr/bin/curl", "-q", "--fail", "--location", "--max-redirs", "10",
        "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "20",
        "--speed-time", "60", "--speed-limit", "10240", "--max-filesize", max,
        isatty(2) ? "--progress-bar" : "--silent", NULL
    };
    int i = 0;
    while (args[i]) ++i;
    if (offset) {
        args[i++] = "--continue-at";
        args[i++] = start;
    }
    args[i++] = "--";
    args[i++] = url;
    args[i] = NULL;
    if (lseek(out, (off_t)offset, SEEK_SET) != (off_t)offset) return 0;
    pid_t parent = getpid(), child = fork();
    if (child < 0) return 0;
    if (child == 0) {
        if (prctl(PR_SET_PDEATHSIG, SIGTERM) || getppid() != parent ||
            dup2(out, STDOUT_FILENO) < 0 || fcntl(STDOUT_FILENO, F_SETFD, 0) < 0) _exit(126);
        char *env[] = {"PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", NULL};
        execve(args[0], args, env);
        _exit(127);
    }
    int status;
    pid_t ret;
    do { ret = waitpid(child, &status, 0); } while (ret < 0 && errno == EINTR);
    return ret == child && WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

// Проверка длины и SHA-256 завершается до публикации имени .gguf.
// Повторный запуск продолжает частичный файл. Чужой файл не заменяется.
int32_t hs_fetch(const uint8_t *name, size_t n, const uint8_t *uri, size_t len,
                 uint64_t size, const uint8_t *digest, size_t dlen) {
    char final[PATH_MAX], part[PATH_MAX], url[2048];
    static const char prefix[] = "https://huggingface.co/";
    if (!hs_path(final, name, n) || n + 6 > sizeof(part) || !size || dlen != 32 ||
        len < sizeof(prefix) || len >= sizeof(url) || memchr(uri, 0, len) ||
        memcmp(uri, prefix, sizeof(prefix)-1)) return 1;
    memcpy(url, uri, len);
    url[len] = '\0';
    memcpy(part, final, n);
    memcpy(part+n, ".part", 6);
    struct stat st, current;
    if (lstat(final, &st) == 0 || errno != ENOENT) return 2;
    int fd = open(part, O_RDWR | O_CLOEXEC | O_CREAT | O_NOFOLLOW | O_NONBLOCK, 0600);
    if (fd < 0) return 3;
    int result = 3;
    if (flock(fd, LOCK_EX | LOCK_NB) || fstat(fd, &st) || !S_ISREG(st.st_mode) ||
        st.st_uid != getuid() || st.st_nlink != 1 || (uint64_t)st.st_size > size) goto end;
    struct statvfs space;
    if (size > (uint64_t)st.st_size) {
        result = 4;
        if (fstatvfs(fd, &space) || (uint64_t)space.f_bavail * space.f_frsize <
            size - (uint64_t)st.st_size + (12ULL<<30)) goto end;
        result = 5;
        if (!transfer(fd, url, size, (uint64_t)st.st_size)) goto end;
    }
    result = 6;
    if (fsync(fd) || !hs_file((const uint8_t *)part, n+5, size, digest, dlen, 0, 1)) goto end;
    result = 7;
    if (lstat(part, &current) || current.st_ino != st.st_ino || current.st_dev != st.st_dev ||
        current.st_nlink != 1 || (uint64_t)current.st_size != size ||
        renameat2(AT_FDCWD, part, AT_FDCWD, final, RENAME_NOREPLACE)) goto end;
    result = 0;
end:
    close(fd);
    return result;
}
