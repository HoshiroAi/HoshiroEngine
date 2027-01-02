// SPDX-License-Identifier: Apache-2.0
#include "worker.h"
#include <arpa/inet.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>

// Единственная очередь входящих заголовков. Незавершённое подключение
// браузера не должно блокировать SSE или проверку готовности.
#define CLIENTS 32
#define HEADER_CAP 16384
static int listener = -1;
static struct peer {
    int fd;
    size_t bytes;
    uint64_t deadline;
    uint8_t head[HEADER_CAP];
} peers[CLIENTS];

int32_t hs_bind(int32_t port) {
    if (listener >= 0 || port < 1 || port > 65535) return 0;
    int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0) return 0;
    int one = 1;
    (void)setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in addr = {.sin_family = AF_INET, .sin_port = htons((uint16_t)port),
                               .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr))) {
        close(fd);
        return 0;
    }
    listener = fd;
    for (int i = 0; i < CLIENTS; ++i) peers[i].fd = -1;
    return 1;
}

// До READY только резервируем порт. У запросов готовности короткий
// таймаут, их нельзя накапливать в очереди на время загрузки модели.
int32_t hs_begin(void) {
    return listener >= 0 && listen(listener, CLIENTS) == 0;
}

void hs_unbind(void) {
    if (listener < 0) return;
    close(listener);
    listener = -1;
    for (int i = 0; i < CLIENTS; ++i) {
        if (peers[i].fd >= 0) close(peers[i].fd);
        peers[i].fd = -1;
    }
}

static void accept_one(void) {
    int fd = accept4(listener, NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
    if (fd < 0) return;
    int yes = 1;
    (void)setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &yes, sizeof(yes));
    for (int i = 0; i < CLIENTS; ++i) {
        if (peers[i].fd >= 0) continue;
        peers[i].fd = fd;
        peers[i].bytes = 0;
        peers[i].deadline = hs_millis() + 10000;
        return;
    }
    close(fd);
}

// Заголовки читаются отдельно от тела. Нулевой таймаут позволяет
// вызывать функцию между порциями токенов, не задерживая генерацию.
int32_t hs_next(int32_t ms, uint8_t *dst, size_t cap, int32_t *fd) {
    if (listener < 0 || cap < HEADER_CAP || ms < 0) return -1;
    struct pollfd fds[CLIENTS + 1] = {{listener, POLLIN, 0}};
    uint64_t now = hs_millis();
    for (int i = 0; i < CLIENTS; ++i) {
        if (peers[i].fd >= 0 && now > peers[i].deadline) {
            close(peers[i].fd);
            peers[i].fd = -1;
        }
        fds[i+1] = (struct pollfd){peers[i].fd, POLLIN, 0};
    }
    int count = poll(fds, CLIENTS + 1, ms);
    if (count < 0) return errno == EINTR ? 0 : -1;
    if (!count) return 0;
    if (fds[0].revents & POLLIN) accept_one();
    for (int i = 0; i < CLIENTS; ++i) {
        struct peer *c = &peers[i];
        if (!fds[i+1].revents || c->fd < 0) continue;
        size_t prev = c->bytes;
        ssize_t z = recv(c->fd, c->head + prev, HEADER_CAP - prev, MSG_PEEK);
        if (z < 0 && (errno == EAGAIN || errno == EINTR)) continue;
        if (z > 0) {
            size_t offset = prev < 3 ? 0 : prev - 3;
            uint8_t *e = memmem(c->head + offset, prev + (size_t)z - offset, "\r\n\r\n", 4);
            size_t need = e ? (size_t)(e - c->head) + 4 - prev : (size_t)z;
            ssize_t n = recv(c->fd, c->head + prev, need, 0);
            if (n > 0) {
                c->bytes += (size_t)n;
                if (e && (size_t)n == need) {
                    memcpy(dst, c->head, c->bytes);
                    *fd = c->fd;
                    c->fd = -1;
                    return (int32_t)c->bytes;
                }
                if (c->bytes < HEADER_CAP) continue;
            }
        }
        close(c->fd);
        c->fd = -1;
    }
    return 0;
}

static int ready(int fd, short events, uint64_t until) {
    while (!hs_stopping() && hs_millis() < until) {
        struct pollfd p = {fd, events, 0};
        int r = poll(&p, 1, 100);
        if (r > 0) return (p.revents & events) != 0;
        if (r < 0 && errno != EINTR) return 0;
    }
    return 0;
}

int32_t hs_body(int32_t fd, uint8_t *body, size_t n) {
    uint64_t until = hs_millis() + 15000;
    while (n && !hs_stopping() && hs_millis() < until) {
        ssize_t z = recv(fd, body, n, 0);
        if (z > 0) { body += z; n -= (size_t)z; continue; }
        if (z < 0 && errno == EINTR) continue;
        if (z >= 0 || errno != EAGAIN || !ready(fd, POLLIN, until)) return 0;
    }
    return n == 0;
}

int32_t hs_send(int32_t fd, const uint8_t *text, size_t n) {
    uint64_t until = hs_millis() + 5000;
    while (n && !hs_stopping() && hs_millis() < until) {
        ssize_t z = send(fd, text, n, MSG_NOSIGNAL);
        if (z > 0) { text += z; n -= (size_t)z; continue; }
        if (z < 0 && errno == EINTR) continue;
        if (z >= 0 || errno != EAGAIN || !ready(fd, POLLOUT, until)) return 0;
    }
    return n == 0;
}

int32_t hs_gone(int32_t fd) {
    struct pollfd p = {fd, POLLERR | POLLHUP, 0};
    return poll(&p, 1, 0) > 0 && (p.revents & (POLLERR | POLLHUP));
}

void hs_finish(int32_t fd) {
    if (fd < 0) return;
    // При отказе по заголовкам тело может оставаться в сокете.
    // Завершаем запись до close, чтобы клиент получил код отказа.
    shutdown(fd, SHUT_WR);
    close(fd);
}
