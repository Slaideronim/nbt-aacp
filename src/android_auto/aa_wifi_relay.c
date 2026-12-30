/* Remote-service relay for Wireless Android Auto: phone -> lwIP -> QNX loopback -> nbt_remote.
 *
 * During a Wireless AA session the phone's network ends in this program's lwIP stack (aa_wifi.c).
 * nbt_remote listens on the head unit's own interfaces (127.0.0.1:<port>). This relay bridges the
 * two: it listens on lwIP's <port> (the same as nbt_remote's), accepts up to 2 connections from
 * the phone, and forwards each one to 127.0.0.1:<port> over a POSIX socket. nbt_remote sees
 * the connection as local and handles SSH/HTTP detection, authentication and the session itself.
 *
 * The pattern follows cp_web.c (CarPlay's identical relay in nbt_carplay).
 *
 * Separate TU: POSIX sockets here (sys/socket.h), lwIP sockets in aa_wifi_tcp.c (lwip/sockets.h).
 * The two namespaces never mix in one TU.
 *
 * SPDX-License-Identifier: GPL-3.0-only
 */
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#include "aa_wifi_relay.h"

/* lwIP helpers in aa_wifi_tcp.c (separate TU to avoid header collision) */
int aa_relay_lwip_listen(unsigned short port);
int aa_relay_lwip_accept(int lfd);
int aa_relay_lwip_recv(int fd, void* buf, int size);
int aa_relay_lwip_send(int fd, const void* buf, int size);
void aa_relay_lwip_close(int fd);
void aa_relay_lwip_shutdown(int fd);

#define RELAY_MAX   2
#define RELAY_BUF   4096
#ifndef RT_DIR
#define RT_DIR      "/var/opt/hmi/data/rw/NbtAndroidAutoRT/"
#endif

#ifndef MSG_NOSIGNAL
#define MSG_NOSIGNAL 0
#endif

static pthread_mutex_t g_mx = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t  g_cv = PTHREAD_COND_INITIALIZER;
static int g_count;
static volatile int g_stop;
static pthread_t g_thread;
static int g_started;
static int g_listen_fd = -1;

struct relay {
    int phone;          /* lwIP fd */
    int car;            /* POSIX fd (loopback) */
    volatile int over;
    int threads;        /* 2 when both directions run, 1 after one exits */
};

static int remote_enabled(void)
{
    return access(RT_DIR "web-server", F_OK) == 0 ||
           access(RT_DIR "ssh-server", F_OK) == 0;
}

static unsigned short remote_port(void)
{
    char buf[512], slot_conf[256];
    unsigned v = 8000, x;
    const char* p;
    int fd = -1, n;
    char slot_ch = 0;
    /* prefer the running slot (loader writes /fs/ram3/nbt-aa-slot-info at boot) */
    {
        char info[64];
        const int rf = open("/fs/ram3/nbt-aa-slot-info", O_RDONLY);
        if (rf >= 0) {
            const int rn = (int)read(rf, info, sizeof(info) - 1);
            close(rf);
            if (rn > 0) {
                const char *r;
                info[rn] = 0;
                r = strstr(info, "running=");
                if (r && (r[8] == 'a' || r[8] == 'b'))
                    slot_ch = r[8];
            }
        }
    }
    /* fall back to selected slot file */
    if (!slot_ch) {
        char sel[8];
        const int sf = open(RT_DIR "slot", O_RDONLY);
        if (sf >= 0) {
            const int sr = (int)read(sf, sel, sizeof(sel) - 1);
            close(sf);
            if (sr > 0) {
                sel[sr] = 0;
                if (sel[0] == 'a' || sel[0] == 'b')
                    slot_ch = sel[0];
            }
        }
    }
    if (slot_ch) {
        snprintf(slot_conf, sizeof(slot_conf), RT_DIR "slot-%c/remote.conf", slot_ch);
        fd = open(slot_conf, O_RDONLY);
    }
    if (fd < 0)
        return 8000;
    n = (int)read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (n <= 0)
        return 8000;
    buf[n] = 0;
    p = buf;
    while (p) {
        if (sscanf(p, " port = %u", &x) == 1 && x >= 1 && x <= 65535)
            v = x;
        p = strchr(p, '\n');
        p = p ? p + 1 : 0;
    }
    return (unsigned short)v;
}

static void leave(struct relay* r)
{
    int last;
    r->over = 1;
    shutdown(r->car, SHUT_RDWR);
    aa_relay_lwip_shutdown(r->phone);
    pthread_mutex_lock(&g_mx);
    last = --r->threads == 0;
    if (last)
        --g_count;
    pthread_cond_signal(&g_cv);
    pthread_mutex_unlock(&g_mx);
    if (last) {
        aa_relay_lwip_close(r->phone);
        close(r->car);
        free(r);
    }
}

static void* to_car(void* arg)
{
    struct relay* r = (struct relay*)arg;
    char b[RELAY_BUF];
    while (!r->over && !g_stop) {
        const int n = aa_relay_lwip_recv(r->phone, b, (int)sizeof(b));
        int at = 0;
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR))
            continue;
        if (n <= 0)
            break;
        while (at < n) {
            const int k = (int)send(r->car, b + at, (size_t)(n - at), MSG_NOSIGNAL);
            if (k <= 0 && !(k < 0 && errno == EINTR))
                break;
            at += k > 0 ? k : 0;
        }
        if (at < n)
            break;
    }
    leave(r);
    return 0;
}

static void* to_phone(void* arg)
{
    struct relay* r = (struct relay*)arg;
    char b[RELAY_BUF];
    while (!r->over && !g_stop) {
        const int n = (int)recv(r->car, b, sizeof(b), 0);
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR))
            continue;
        if (n <= 0)
            break;
        if (aa_relay_lwip_send(r->phone, b, n) < 0)
            break;
    }
    leave(r);
    return 0;
}

static int pass_on(int phone, unsigned short to)
{
    struct relay* r;
    struct sockaddr_in a;
    struct timeval tv = {2, 0};
    pthread_attr_t attr;
    pthread_t t1, t2;
    const int one = 1;
    int full;
    const int car = socket(AF_INET, SOCK_STREAM, 0);
    if (car < 0)
        return -1;
    setsockopt(car, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(car, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET;
    a.sin_port = htons(to);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(car, (struct sockaddr*)&a, sizeof(a))) {
        close(car);
        return -1;
    }
    setsockopt(car, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    r = (struct relay*)calloc(1, sizeof(*r));
    if (!r) {
        close(car);
        return -1;
    }
    r->phone = phone;
    r->car = car;
    r->threads = 2;
    pthread_mutex_lock(&g_mx);
    full = g_count >= RELAY_MAX;
    if (!full)
        ++g_count;
    pthread_mutex_unlock(&g_mx);
    if (full) {
        free(r);
        close(car);
        return -1;
    }
    pthread_attr_init(&attr);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    pthread_attr_setstacksize(&attr, 64 * 1024);
    if (pthread_create(&t1, &attr, to_car, r)) {
        pthread_attr_destroy(&attr);
        pthread_mutex_lock(&g_mx);
        --g_count;
        pthread_cond_signal(&g_cv);
        pthread_mutex_unlock(&g_mx);
        close(car);
        free(r);
        return -1;
    }
    if (pthread_create(&t2, &attr, to_phone, r)) {
        leave(r);
    }
    pthread_attr_destroy(&attr);
    return 0;
}

static void* relay_main(void* arg)
{
    const unsigned short p = remote_port();
    int s, said = 0;
    (void)arg;
    s = aa_relay_lwip_listen(p);
    if (s < 0) {
        printf("AA_RELAY_BIND_FAILED port=%u\n", p);
        return 0;
    }
    g_listen_fd = s;
    printf("AA_RELAY_LISTENING port=%u\n", p);
    while (!g_stop) {
        const int c = aa_relay_lwip_accept(s);
        if (c < 0)
            continue;
        if (!remote_enabled()) {
            aa_relay_lwip_close(c);
            continue;
        }
        if (pass_on(c, p)) {
            aa_relay_lwip_close(c);
            continue;
        }
        if (!said++)
            printf("AA_RELAY_CONNECTED port=%u\n", p);
    }
    aa_relay_lwip_close(s);
    g_listen_fd = -1;

    /* wait for all relay workers to finish (bounded: 3 seconds) */
    {
        struct timespec ts;
        clock_gettime(CLOCK_REALTIME, &ts);
        ts.tv_sec += 3;
        pthread_mutex_lock(&g_mx);
        while (g_count > 0)
            if (pthread_cond_timedwait(&g_cv, &g_mx, &ts))
                break;
        pthread_mutex_unlock(&g_mx);
    }

    puts("AA_RELAY_STOPPED");
    return 0;
}

int aa_relay_start(void)
{
    if (g_started)
        return 0;
    pthread_mutex_lock(&g_mx);
    if (g_count > 0) {
        pthread_mutex_unlock(&g_mx);
        return -1;
    }
    pthread_mutex_unlock(&g_mx);
    g_stop = 0;
    g_listen_fd = -1;

    signal(SIGPIPE, SIG_IGN);

    if (pthread_create(&g_thread, 0, relay_main, 0) != 0)
        return -1;
    g_started = 1;
    return 0;
}

void aa_relay_stop(void)
{
    if (!g_started)
        return;
    g_stop = 1;
    /* close the listener so accept() unblocks */
    if (g_listen_fd >= 0)
        aa_relay_lwip_shutdown(g_listen_fd);
    pthread_join(g_thread, 0);

    /* wait for any straggler workers beyond relay_main's bounded wait */
    {
        struct timespec ts;
        clock_gettime(CLOCK_REALTIME, &ts);
        ts.tv_sec += 2;
        pthread_mutex_lock(&g_mx);
        while (g_count > 0)
            if (pthread_cond_timedwait(&g_cv, &g_mx, &ts))
                break;
        pthread_mutex_unlock(&g_mx);
    }
    g_started = 0;
}
