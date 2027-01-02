// SPDX-License-Identifier: Apache-2.0
#include "worker.h"
#include <poll.h>
#include <signal.h>
#include <sys/prctl.h>
#include <sys/random.h>
#include <sys/wait.h>
#include <time.h>

static pid_t child = -1;
static int cmd_fd = -1, answer_fd = -1;
static volatile sig_atomic_t stopped;
static uint8_t input[65536], *line;
static size_t begin, end, used, capacity;

static void stop_requested(int sig) { (void)sig; stopped = 1; }

int32_t hs_stopping(void) { return stopped || hs_guard_error(); }

uint64_t hs_nano(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000 + (uint64_t)t.tv_nsec;
}

uint64_t hs_millis(void) { return hs_nano() / 1000000; }

int32_t hs_date(uint8_t *out, size_t cap) {
    time_t now = time(NULL);
    struct tm stamp;
    char text[16];
    if (cap != 10 || !localtime_r(&now, &stamp) ||
        strftime(text, sizeof(text), "%Y-%m-%d", &stamp) != 10) return 0;
    memcpy(out, text, 10);
    return 1;
}

uint64_t hs_epoch(void) { return (uint64_t)time(NULL); }

int32_t hs_random(uint64_t *v) {
    ssize_t n;
    do { n = getrandom(v, sizeof(*v), 0); } while (n < 0 && errno == EINTR);
    return n == sizeof(*v);
}

static void close_pair(int p[2]) {
    if (p[0] != -1) close(p[0]);
    if (p[1] != -1) close(p[1]);
}

// Граница argv — перевод строки. Пустые и многострочные аргументы
// отклоняет Blood ещё до сериализации. Вызовов shell нет.
static int split(char *v[], size_t count, char *s) {
    size_t i = 0;
    for (char *part = s; part; ) {
        char *a = strsep(&part, "\n");
        if (!a[0] || i + 1 >= count) return 0;
        v[i++] = a;
    }
    v[i] = NULL;
    return i > 0;
}

int32_t hs_scope(int64_t high, int64_t max, const uint8_t *argv, size_t n) {
    char exe[PATH_MAX], h[64], m[64];
    ssize_t size = readlink("/proc/self/exe", exe, sizeof(exe));
    if (size <= 0 || size >= (ssize_t)sizeof(exe) || !n || n > 65536 || memchr(argv, 0, n)) return 0;
    exe[size] = 0;
    snprintf(h, sizeof(h), "MemoryHigh=%lldM", (long long)high);
    snprintf(m, sizeof(m), "MemoryMax=%lldM", (long long)max);
    char *args[256] = {"/usr/bin/systemd-run", "--user", "--scope", "--quiet", "--collect",
        "-p", h, "-p", m, "-p", "MemorySwapMax=0", "--", exe};
    char *copy = strndup((const char *)argv, n);
    if (copy && split(args + 13, 243, copy)) execv(args[0], args);
    free(copy);
    return 0;
}

static int redirect(int fd, int dst) {
    if (fd == dst) return fcntl(fd, F_SETFD, 0) != -1;
    return dup2(fd, dst) != -1;
}

static int nonblocking(int fd) {
    int flags = fcntl(fd, F_GETFL);
    return flags >= 0 && fcntl(fd, F_SETFL, flags | O_NONBLOCK) >= 0;
}

int32_t hs_spawn(const uint8_t *root, size_t rlen, const uint8_t *argv, size_t n, int32_t gpu) {
    char dir[PATH_MAX], libs[PATH_MAX + 32], *args[256];
    if (child > 0 || !hs_path(dir, root, rlen) || !n || n > 65536 || memchr(argv, 0, n)) return 0;
    if (gpu && !hs_is_guarded()) return 0;
    char *copy = strndup((const char *)argv, n);
    int to[2] = {-1,-1}, from[2] = {-1,-1};
    if (!copy || !split(args, 256, copy)) goto failed;
    if (gpu ? (strcmp(args[0], "hoshiro-mid-cli") && strcmp(args[0], "hoshiro-family-cli"))
            : strcmp(args[0], "hoshiro-tokenizer")) goto failed;
    if (pipe2(to, O_CLOEXEC) || pipe2(from, O_CLOEXEC) ||
        !nonblocking(to[1]) || !nonblocking(from[0])) goto failed;
    snprintf(libs, sizeof(libs), "LD_LIBRARY_PATH=%s", dir);
    struct sigaction action = {.sa_handler = stop_requested};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGINT, &action, NULL) || sigaction(SIGTERM, &action, NULL)) goto failed;
    signal(SIGPIPE, SIG_IGN);
    pid_t parent = getpid();
    pid_t pid = fork();
    if (pid < 0) goto failed;
    if (pid == 0) {
        // При аварии управляющего процесса вычислитель не остаётся без защиты.
        signal(SIGINT, SIG_DFL);
        signal(SIGTERM, SIG_DFL);
        signal(SIGPIPE, SIG_DFL);
        sigset_t empty;
        sigemptyset(&empty);
        sigprocmask(SIG_SETMASK, &empty, NULL);
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent ||
            !redirect(to[0], 0) || !redirect(from[1], 1) || chdir(dir)) _exit(126);
        if (!gpu) {
            int null_fd = open("/dev/null", O_WRONLY | O_CLOEXEC);
            if (null_fd != -1) (void)redirect(null_fd, 2);
        }
        char *env[] = {libs, "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", NULL};
        execve(args[0], args, env);
        _exit(127);
    }
    free(copy);
    close(to[0]); close(from[1]);
    child = pid;
    cmd_fd = to[1]; answer_fd = from[0];
    begin = end = used = 0;
    if (gpu && !hs_watch(pid)) return 0;
    return 1;
failed:
    free(copy);
    close_pair(to);
    close_pair(from);
    return 0;
}

int32_t hs_write(const uint8_t *s, size_t n) {
    if (child < 0 || cmd_fd < 0 || !n) return 0;
    uint64_t deadline = hs_millis() + 120000;
    while (n && !hs_stopping() && hs_millis() < deadline) {
        ssize_t z = write(cmd_fd, s, n);
        if (z > 0) { s += z; n -= (size_t)z; continue; }
        if (z < 0 && errno == EINTR) continue;
        if (z >= 0 || errno != EAGAIN) return 0;
        struct pollfd p = {cmd_fd, POLLOUT, 0};
        if (poll(&p, 1, 100) < 0 && errno != EINTR) return 0;
    }
    return n == 0;
}

// Сохраняем хвост после перевода строки. Одно чтение из pipe может содержать
// несколько токенов, а одна длинная строка E может потребовать сотни чтений.
int32_t hs_line(int32_t timeout_ms) {
    if (child < 0 || timeout_ms < 0) return -1;
    const uint64_t until = hs_millis() + (uint64_t)timeout_ms;
    for (;;) {
        if (hs_stopping()) return -1;
        if (begin == end) {
            uint64_t now = hs_millis();
            int ms = now >= until ? 0 : (int)(until - now);
            struct pollfd p = {answer_fd, POLLIN, 0};
            int count = poll(&p, 1, ms);
            if (count < 0 && errno == EINTR) continue;
            if (count == 0) return 0;
            if (count < 0) return -1;
            ssize_t z = read(answer_fd, input, sizeof(input));
            if (z < 0 && (errno == EAGAIN || errno == EINTR)) continue;
            if (z <= 0) return -1;
            begin = 0;
            end = (size_t)z;
        }
        uint8_t *nl = memchr(input + begin, '\n', end - begin);
        size_t n = nl ? (size_t)(nl - input) - begin : end - begin;
        if (used + n > (16u << 20)) return -1;
        if (used + n > capacity) {
            size_t next = capacity ? capacity : 1024;
            while (next < used + n) next *= 2;
            uint8_t *buf = realloc(line, next);
            if (!buf) return -1;
            capacity = next;
            line = buf;
        }
        if (n) memcpy(line + used, input + begin, n);
        begin += n;
        used += n;
        if (nl) {
            begin++;
            if (used && line[used - 1] == '\r') used--;
            if (used) return (int32_t)used;
        }
    }
}

int32_t hs_take(uint8_t *dst, size_t n) {
    if (!used || n != used) return 0;
    memcpy(dst, line, n);
    used = 0;
    return 1;
}

int32_t hs_alive(void) {
    if (child < 0 || hs_stopping()) return 0;
    siginfo_t info = {0};
    return waitid(P_PID, (id_t)child, &info, WEXITED | WNOHANG | WNOWAIT) == 0 && info.si_pid == 0;
}

void hs_cancel(void) {
    if (child > 0) (void)kill(child, SIGUSR1);
}

static int wait_done(int milliseconds) {
    const uint64_t deadline = hs_millis() + (uint64_t)milliseconds;
    do {
        pid_t status = waitpid(child, NULL, WNOHANG);
        if (status == child || (status < 0 && errno == ECHILD)) return 1;
        usleep(10000);
    } while (hs_millis() < deadline);
    return 0;
}

void hs_end(void) {
    if (cmd_fd >= 0) close(cmd_fd);
    cmd_fd = -1;
    if (answer_fd >= 0) close(answer_fd);
    answer_fd = -1;
    hs_unwatch();
    if (child > 0 && !wait_done(8000)) {
        (void)kill(child, SIGTERM);
        if (!wait_done(6000)) {
            (void)kill(child, SIGKILL);
            while (waitpid(child, NULL, 0) < 0 && errno == EINTR) {}
        }
    }
    child = -1;
    free(line);
    line = NULL;
    begin = end = capacity = used = 0;
    hs_release();
}
