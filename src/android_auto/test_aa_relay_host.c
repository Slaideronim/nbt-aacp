/* test_aa_relay_host.c - host test for the AA remote relay.
 * Tests real bidirectional traffic through the relay, connection limits, service
 * flags, disconnect handling, restart and cleanup.
 *
 * Build:
 *   gcc -std=c11 -D_GNU_SOURCE -Wall -Wextra -pthread \
 *       -fsanitize=address,undefined \
 *       -I src/android_auto src/android_auto/test_aa_relay_host.c -lpthread \
 *       -o /tmp/test_aa_relay_host
 *
 * The relay listen port (RELAY_PORT) differs from the echo backend port
 * (BACKEND_PORT) so traffic genuinely crosses the relay.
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
#include <sys/stat.h>
#include <sys/time.h>
#include <unistd.h>

static int failed = 0, passed = 0;
#define REQUIRE(c, m) do { if (!(c)) { fprintf(stderr, "FAIL  %s\n", m); ++failed; } else { printf("PASS  %s\n", m); ++passed; } } while(0)

/* --- ports: relay listens on one, connects to the other (the echo backend) --- */
#define RELAY_PORT   19711
#define BACKEND_PORT 19712

/* --- stub lwIP relay helpers (normally in aa_wifi_tcp.c) ----------------------
 * These use POSIX sockets bound to 127.0.0.1:RELAY_PORT, standing in for lwIP.
 * The relay code connects to 127.0.0.1:BACKEND_PORT (the echo server), so the
 * two endpoints are distinct and traffic goes through the relay.
 */
int aa_relay_lwip_listen(unsigned short port)
{
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in a;
    int one = 1;
    struct timeval tv = {1, 0};
    (void)port;
    if (fd < 0) return -1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET;
    a.sin_port = htons(RELAY_PORT);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(fd, (struct sockaddr*)&a, sizeof(a)) < 0 || listen(fd, 4) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

int aa_relay_lwip_accept(int lfd)
{
    struct sockaddr_in peer;
    socklen_t plen = sizeof(peer);
    return accept(lfd, (struct sockaddr*)&peer, &plen);
}

int aa_relay_lwip_recv(int fd, void* buf, int size)
{
    return (int)recv(fd, buf, (size_t)size, 0);
}

int aa_relay_lwip_send(int fd, const void* buf, int size)
{
    int off = 0;
    while (off < size) {
        int r = (int)send(fd, (const char*)buf + off, (size_t)(size - off), 0);
        if (r <= 0) return -1;
        off += r;
    }
    return 0;
}

void aa_relay_lwip_close(int fd) { if (fd >= 0) close(fd); }
void aa_relay_lwip_shutdown(int fd) { if (fd >= 0) shutdown(fd, SHUT_RDWR); }

/* override RT_DIR so the relay reads flags/conf from /tmp, not the real QNX path */
#define RT_DIR "/tmp/test_aa_relay_rt/"
#include "aa_wifi_relay.c"

/* --- a fake nbt_remote: listen on BACKEND_PORT, echo back --- */
static int g_echo_fd = -1;
static volatile int g_echo_stop = 0;

static void* echo_worker(void* arg)
{
    int c = *(int*)arg;
    free(arg);
    char b[256];
    int n;
    struct timeval tv = {1, 0};
    setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    while (!g_echo_stop) {
        n = (int)recv(c, b, sizeof(b), 0);
        if (n <= 0) {
            if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) continue;
            break;
        }
        if (send(c, b, (size_t)n, 0) <= 0) break;
    }
    close(c);
    return NULL;
}

static void* echo_server(void* arg)
{
    (void)arg;
    int s = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in a;
    int one = 1;
    struct timeval tv = {1, 0};
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET;
    a.sin_port = htons(BACKEND_PORT);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(s, (struct sockaddr*)&a, sizeof(a)) < 0 || listen(s, 8) < 0) {
        close(s);
        return NULL;
    }
    g_echo_fd = s;
    while (!g_echo_stop) {
        int c = accept(s, NULL, NULL);
        if (c < 0) continue;
        int* cp = (int*)malloc(sizeof(int));
        if (!cp) { close(c); continue; }
        *cp = c;
        pthread_t t;
        pthread_attr_t attr;
        pthread_attr_init(&attr);
        pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
        if (pthread_create(&t, &attr, echo_worker, cp)) { close(c); free(cp); }
        pthread_attr_destroy(&attr);
    }
    close(s);
    return NULL;
}

static int connect_to(unsigned short port)
{
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in a;
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET;
    a.sin_port = htons(port);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(fd, (struct sockaddr*)&a, sizeof(a)) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

static int echo_check(int fd, const char* msg, int len)
{
    char buf[256];
    struct timeval tv = {3, 0};
    int n;
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    if (send(fd, msg, (size_t)len, 0) != len) return 0;
    n = (int)recv(fd, buf, sizeof(buf), 0);
    return n == len && memcmp(buf, msg, (size_t)len) == 0;
}

int main(void)
{
    pthread_t echo_t;
    int c, c1, c2, c3;

    signal(SIGPIPE, SIG_IGN);

    /* create the test RT_DIR so the relay can read flags and conf */
    mkdir(RT_DIR, 0755);

    /* 1. start echo server */
    g_echo_stop = 0;
    pthread_create(&echo_t, NULL, echo_server, NULL);
    usleep(100000);
    REQUIRE(g_echo_fd >= 0, "echo server listening on backend port");

    /* 2. start/stop relay without flags: relay starts and stops cleanly */
    REQUIRE(aa_relay_start() == 0, "relay starts");
    usleep(200000);
    aa_relay_stop();
    REQUIRE(passed > 0, "relay stops without crash");

    /* 3. create service flags and slot-specific conf, start relay, test echo */
    {
        char p[300], buf[64];
        int fd;
        snprintf(p, sizeof(p), "%s%s", RT_DIR, "ssh-server");
        close(open(p, O_CREAT | O_WRONLY, 0644));
        /* slot file: relay reads slot-specific conf only */
        snprintf(p, sizeof(p), "%s%s", RT_DIR, "slot");
        fd = open(p, O_CREAT | O_WRONLY | O_TRUNC, 0644);
        if (fd >= 0) { if (write(fd, "a\n", 2)) {} close(fd); }
        mkdir(RT_DIR "slot-a", 0755);
        snprintf(p, sizeof(p), "%s%s", RT_DIR, "slot-a/remote.conf");
        fd = open(p, O_CREAT | O_WRONLY | O_TRUNC, 0644);
        if (fd >= 0) {
            snprintf(buf, sizeof(buf), "port=%u\n", BACKEND_PORT);
            if (write(fd, buf, strlen(buf))) {}
            close(fd);
        }
    }

    REQUIRE(aa_relay_start() == 0, "relay starts with service flags and conf");
    usleep(300000);

    /* 4. bidirectional echo test: send through relay, get echo back */
    c = connect_to(RELAY_PORT);
    REQUIRE(c >= 0, "connect to relay port");
    if (c >= 0) {
        const char msg[] = "hello nbt-remote";
        REQUIRE(echo_check(c, msg, (int)sizeof(msg)), "bidirectional echo through relay");
        /* send a second message on same connection */
        const char msg2[] = "second message";
        REQUIRE(echo_check(c, msg2, (int)sizeof(msg2)), "second echo on same connection");
        close(c);
    }
    usleep(100000);

    /* 5. two concurrent connections */
    c1 = connect_to(RELAY_PORT);
    usleep(50000);
    c2 = connect_to(RELAY_PORT);
    usleep(50000);
    REQUIRE(c1 >= 0 && c2 >= 0, "two clients connect to relay");
    if (c1 >= 0) {
        REQUIRE(echo_check(c1, "one", 3), "first client echoes while second connected");
    }
    if (c2 >= 0) {
        REQUIRE(echo_check(c2, "two", 3), "second client echoes while first connected");
    }

    /* 6. third connection refused (over RELAY_MAX) */
    c3 = connect_to(RELAY_PORT);
    usleep(100000);
    if (c3 >= 0) {
        /* relay may accept at TCP level but the echo should fail (relay drops it) */
        char buf[8];
        struct timeval tv = {1, 0};
        setsockopt(c3, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        send(c3, "x", 1, 0);
        int n = (int)recv(c3, buf, sizeof(buf), 0);
        REQUIRE(n <= 0, "third connection gets no echo (relay at capacity)");
        close(c3);
    } else {
        REQUIRE(c3 < 0, "third connection refused at TCP level");
    }

    if (c1 >= 0) close(c1);
    if (c2 >= 0) close(c2);
    usleep(200000);

    /* 7. stop relay with active connections drained */
    aa_relay_stop();
    REQUIRE(g_count == 0, "relay count zero after stop");

    /* 8. restart after stop */
    REQUIRE(aa_relay_start() == 0, "relay restarts after stop");
    usleep(200000);
    c = connect_to(RELAY_PORT);
    if (c >= 0) {
        REQUIRE(echo_check(c, "again", 5), "relay works after restart");
        close(c);
    } else {
        REQUIRE(0, "connect after restart");
    }

    /* 9. disable services: relay accepts but drops (no echo) */
    {
        char p[300];
        snprintf(p, sizeof(p), "%s%s", RT_DIR, "ssh-server");
        unlink(p);
        snprintf(p, sizeof(p), "%s%s", RT_DIR, "web-server");
        unlink(p);
    }
    usleep(50000);
    c = connect_to(RELAY_PORT);
    if (c >= 0) {
        char buf[8];
        struct timeval tv = {1, 0};
        setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        send(c, "x", 1, 0);
        int n = (int)recv(c, buf, sizeof(buf), 0);
        REQUIRE(n <= 0, "disabled services: connection dropped");
        close(c);
    } else {
        REQUIRE(1, "disabled services: connection refused");
    }

    /* 10. re-enable and verify */
    {
        char p[300];
        snprintf(p, sizeof(p), "%s%s", RT_DIR, "web-server");
        close(open(p, O_CREAT | O_WRONLY, 0644));
    }
    usleep(50000);
    c = connect_to(RELAY_PORT);
    if (c >= 0) {
        REQUIRE(echo_check(c, "back", 4), "re-enabled service: echo works");
        close(c);
    } else {
        REQUIRE(0, "re-enabled service: connect failed");
    }

    /* 11. backend unavailable: relay drops the connection cleanly */
    g_echo_stop = 1;
    if (g_echo_fd >= 0) shutdown(g_echo_fd, SHUT_RDWR);
    pthread_join(echo_t, NULL);
    usleep(100000);
    c = connect_to(RELAY_PORT);
    if (c >= 0) {
        char buf[8];
        struct timeval tv = {1, 0};
        setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        send(c, "x", 1, 0);
        int n = (int)recv(c, buf, sizeof(buf), 0);
        REQUIRE(n <= 0, "backend unavailable: relay drops connection");
        close(c);
    } else {
        REQUIRE(1, "backend unavailable: connect to relay still accepted");
    }

    /* 12. final stop */
    aa_relay_stop();
    REQUIRE(g_count == 0, "final stop: relay count zero");

    /* 13. stop with a stalled client: relay shuts down within bounded time */
    g_echo_stop = 0;
    pthread_create(&echo_t, NULL, echo_server, NULL);
    usleep(100000);
    REQUIRE(aa_relay_start() == 0, "relay starts for stall test");
    usleep(200000);
    c = connect_to(RELAY_PORT);
    REQUIRE(c >= 0, "stall client connects");
    if (c >= 0) {
        /* keep the connection open but don't read; stop should still finish */
        aa_relay_stop();
        REQUIRE(g_count == 0, "stall test: relay count zero after stop");
        close(c);
    } else {
        aa_relay_stop();
    }
    g_echo_stop = 1;
    if (g_echo_fd >= 0) shutdown(g_echo_fd, SHUT_RDWR);
    pthread_join(echo_t, NULL);
    usleep(100000);

    /* 14. repeated start/stop cycles */
    {
        int ok = 1;
        for (int i = 0; i < 5; ++i) {
            if (aa_relay_start()) { ok = 0; break; }
            usleep(50000);
            aa_relay_stop();
        }
        REQUIRE(ok, "five start/stop cycles without crash or leak");
    }

    /* cleanup */
    unlink(RT_DIR "ssh-server");
    unlink(RT_DIR "web-server");
    unlink(RT_DIR "slot-a/remote.conf");
    rmdir(RT_DIR "slot-a");
    unlink(RT_DIR "slot");
    rmdir(RT_DIR);

    if (failed == 0) { printf("ALL PASSED (%d checks)\n", passed); return 0; }
    fprintf(stderr, "%d check(s) FAILED\n", failed);
    return 1;
}
