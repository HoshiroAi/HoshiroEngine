// SPDX-License-Identifier: Apache-2.0
#include "platform.h"
#include <shellapi.h>

// После READY разрешён только собственный адрес на loopback.
int32_t hs_browser(int32_t port) {
    WCHAR url[64];
    if (port<1 || port>65535 || swprintf(url,HS_COUNT(url),L"http://127.0.0.1:%d/",port)<0) return 0;
    return (INT_PTR)ShellExecuteW(NULL,L"open",url,NULL,NULL,SW_SHOWNORMAL)>32;
}

// SOCKET на x64 шире i32. В Blood передаётся индекс ячейки, без усечения
// дескрипторов. Активный ответ не попадает в очередь новых заголовков.
#define CLIENTS 32
#define HEADER_CAP 16384
static SOCKET listener=INVALID_SOCKET;
static struct peer {
    SOCKET socket;
    int active;
    size_t bytes;
    uint64_t deadline;
    char head[HEADER_CAP];
} peers[CLIENTS];

static SOCKET connection(int32_t id) {
    return id>=0 && id<CLIENTS && peers[id].active ? peers[id].socket : INVALID_SOCKET;
}
static void forget(int i) {
    if (peers[i].socket!=INVALID_SOCKET) closesocket(peers[i].socket);
    peers[i].socket=INVALID_SOCKET;
    peers[i].active=0;
}

static int nonblocking(SOCKET fd) {
    u_long on=1;
    return ioctlsocket(fd,FIONBIO,&on)==0;
}

int32_t hs_bind(int32_t port) {
    WSADATA data;
    if (listener!=INVALID_SOCKET || port<1 || port>65535 || WSAStartup(MAKEWORD(2,2),&data)) return 0;
    SOCKET fd=socket(AF_INET,SOCK_STREAM,IPPROTO_TCP);
    struct sockaddr_in addr={0};
    addr.sin_family=AF_INET;
    addr.sin_port=htons((unsigned short)port);
    addr.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    int one=1;
    if (fd==INVALID_SOCKET || !nonblocking(fd) ||
        setsockopt(fd,SOL_SOCKET,SO_EXCLUSIVEADDRUSE,(const char *)&one,sizeof(one)) ||
        bind(fd,(struct sockaddr *)&addr,sizeof(addr))) {
        if (fd!=INVALID_SOCKET) closesocket(fd);
        WSACleanup();
        return 0;
    }
    listener=fd;
    for (int i=0; i<CLIENTS; ++i) peers[i].socket=INVALID_SOCKET;
    return 1;
}

int32_t hs_begin(void) { return listener!=INVALID_SOCKET && listen(listener,CLIENTS)==0; }

void hs_unbind(void) {
    if (listener==INVALID_SOCKET) return;
    closesocket(listener);
    listener=INVALID_SOCKET;
    for (int i=0; i<CLIENTS; ++i) forget(i);
    WSACleanup();
}

static void accept_one(void) {
    SOCKET fd=accept(listener,NULL,NULL);
    if (fd==INVALID_SOCKET) return;
    int one=1;
    setsockopt(fd,IPPROTO_TCP,TCP_NODELAY,(const char *)&one,sizeof(one));
    if (nonblocking(fd)) for (int i=0; i<CLIENTS; ++i) {
        if (peers[i].socket!=INVALID_SOCKET) continue;
        peers[i].socket=fd;
        peers[i].bytes=0;
        peers[i].deadline=hs_millis()+10000;
        return;
    }
    closesocket(fd);
}

static int temporary(void) {
    int code=WSAGetLastError();
    return code==WSAEWOULDBLOCK || code==WSAEINTR;
}

int32_t hs_next(int32_t ms, uint8_t *dst, size_t cap, int32_t *id) {
    if (listener==INVALID_SOCKET || cap<HEADER_CAP || ms<0) return -1;
    WSAPOLLFD poll[CLIENTS+1]={{listener,POLLRDNORM,0}};
    int index[CLIENTS+1], count=1;
    uint64_t now=hs_millis();
    for (int i=0; i<CLIENTS; ++i) {
        if (peers[i].active || peers[i].socket==INVALID_SOCKET) continue;
        if (now>=peers[i].deadline) { forget(i); continue; }
        index[count]=i;
        poll[count++]=(WSAPOLLFD){peers[i].socket,POLLRDNORM,0};
    }
    int rc=WSAPoll(poll,(ULONG)count,ms);
    if (rc<0) return temporary() ? 0 : -1;
    if (!rc) return 0;
    if (poll[0].revents & POLLRDNORM) accept_one();
    for (int j=1; j<count; ++j) {
        if (!poll[j].revents) continue;
        int i=index[j];
        struct peer *c=&peers[i];
        size_t prev=c->bytes;
        int got=recv(c->socket,c->head+prev,(int)(HEADER_CAP-prev),MSG_PEEK);
        if (got<0 && temporary()) continue;
        if (got<=0) { forget(i); continue; }
        size_t need=(size_t)got;
        int found=0;
        for (size_t t=prev>3 ? prev-3 : 0; t+4<=prev+(size_t)got; ++t) {
            if (!memcmp(c->head+t,"\r\n\r\n",4)) { need=t+4-prev; found=1; break; }
        }
        got=recv(c->socket,c->head+prev,(int)need,0);
        if (got<0 && temporary()) continue;
        if (got<=0) { forget(i); continue; }
        c->bytes+=(size_t)got;
        if (found && (size_t)got==need) {
            memcpy(dst,c->head,c->bytes);
            c->active=1;
            *id=i;
            return (int32_t)c->bytes;
        }
        if (c->bytes>=HEADER_CAP) forget(i);
    }
    return 0;
}

static int exchange(int32_t id, uint8_t *in, const uint8_t *out, size_t n) {
    SOCKET fd=connection(id);
    if (fd==INVALID_SOCKET || n>INT_MAX) return 0;
    uint64_t until=hs_millis()+(out ? 5000 : 15000);
    while (n && !hs_stopping() && hs_millis()<until) {
        int got=out ? send(fd,(const char *)out,(int)n,0) : recv(fd,(char *)in,(int)n,0);
        if (got>0) {
            if (out) out+=got;
            else in+=got;
            n-=(size_t)got;
            continue;
        }
        if (!got || !temporary()) return 0;
        WSAPOLLFD f={fd,out ? POLLWRNORM : POLLRDNORM,0};
        if (WSAPoll(&f,1,100)<0 && !temporary()) return 0;
    }
    return n==0;
}
int32_t hs_body(int32_t id, uint8_t *body, size_t n) { return exchange(id,body,NULL,n); }
int32_t hs_send(int32_t id, const uint8_t *s, size_t n) { return exchange(id,NULL,s,n); }
int32_t hs_gone(int32_t id) {
    SOCKET fd=connection(id);
    char c;
    int n=recv(fd,&c,1,MSG_PEEK);
    return !n || (n<0 && !temporary());
}
void hs_finish(int32_t id) {
    SOCKET fd=connection(id);
    if (fd==INVALID_SOCKET) return;
    shutdown(fd,SD_SEND);
    forget(id);
}
