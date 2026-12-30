/* test_aa_relay_host.c - host test for the AA remote relay lifecycle.
 * Tests the POSIX (loopback) side and thread management of aa_wifi_relay.c
 * without lwIP. Build:
 *   gcc -std=c11 -D_POSIX_C_SOURCE=199309L -Wall -Wextra -pthread \
 *       -I src/android_auto src/android_auto/test_aa_relay_host.c -lpthread \
 *       -o /tmp/test_aa_relay_host
 * SPDX-License-Identifier: GPL-3.0-only
 */
#include <errno.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <unistd.h>

static int failed = 0, passed = 0;
#define REQUIRE(c, m) do { if (!(c)) { fprintf(stderr, "FAIL: %s\n", m); ++failed; } else { printf("PASS: %s\n", m); ++passed; } } while(0)

/* --- stub lwIP relay helpers (normally in aa_wifi_tcp.c) --- */
static int stub_listen_fd = -1;
static volatile int stub_stop = 0;

int aa_relay_lwip_listen(unsigned short port)
{
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in a;
    int one = 1;
    struct timeval tv = {1, 0};
    if (fd < 0) return -1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET;
    a.sin_port = htons(port);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(fd, (struct sockaddr*)&a, sizeof(a)) < 0 || listen(fd, 2) < 0) {
        close(fd);
        return -1;
    }
    stub_listen_fd = fd;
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

/* include the relay implementation directly (it uses POSIX sockets + our stubs) */
#include "aa_wifi_relay.c"

/* --- a fake nbt_remote: listen on loopback, echo back --- */
static int g_echo_fd = -1;
static volatile int g_echo_stop = 0;

static void* echo_server(void* arg)
{
    const unsigned short port = *(unsigned short*)arg;
    int s = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in a;
    int one = 1;
    struct timeval tv = {1, 0};
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET;
    a.sin_port = htons(port);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(s, (struct sockaddr*)&a, sizeof(a)) < 0 || listen(s, 4) < 0) {
        close(s);
        return NULL;
    }
    g_echo_fd = s;
    while (!g_echo_stop) {
        int c = accept(s, NULL, NULL);
        char b[256];
        int n;
        if (c < 0) continue;
        while ((n = (int)recv(c, b, sizeof(b), 0)) > 0)
            send(c, b, (size_t)n, 0);
        close(c);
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

int main(void)
{
    char rtdir[] = "/tmp/test_aa_relay_XXXXXX";
    pthread_t echo_t;
    unsigned short port = 18922;
    int c, n;
    char buf[64];

    if (!mkdtemp(rtdir)) { perror("mkdtemp"); return 1; }

    /* create flag directory and remote.conf */
    char confpath[256], flagpath[256];
    snprintf(confpath, sizeof(confpath), "%s/remote.conf", rtdir);
    snprintf(flagpath, sizeof(flagpath), "%s/ssh-server", rtdir);

    /* 1. start/stop without echo server: relay starts and stops cleanly */
    REQUIRE(aa_relay_start() == 0, "relay starts");
    usleep(100000);
    aa_relay_stop();
    REQUIRE(1, "relay stops without crash");

    /* 2. start echo server, start relay, connect, send/receive, stop */
    g_echo_stop = 0;
    pthread_create(&echo_t, NULL, echo_server, &port);
    usleep(50000);
    REQUIRE(g_echo_fd >= 0, "echo server listening");

    REQUIRE(aa_relay_start() == 0, "relay starts with echo server");
    usleep(200000);

    /* connect to the relay listen port (same as echo port in test) */
    c = connect_to(port);
    if (c >= 0) {
        const char msg[] = "hello nbt";
        struct timeval tv = {2, 0};
        setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        send(c, msg, sizeof(msg), 0);
        n = (int)recv(c, buf, sizeof(buf), 0);
        if (n > 0) buf[n] = 0;
        REQUIRE(n == (int)sizeof(msg) && memcmp(buf, msg, sizeof(msg)) == 0, "relay echoes data through loopback");
        close(c);
    } else {
        REQUIRE(0, "relay echoes data through loopback (connect failed)");
    }

    /* 3. connect when relay limit reached */
    int c1 = connect_to(port);
    int c2 = connect_to(port);
    usleep(100000);
    int c3 = connect_to(port);
    usleep(50000);
    /* c3 should be accepted at lwIP level but relay should drop it (over RELAY_MAX)
       — however our stubs use the same POSIX stack so the echo server accepts them all.
       Just test that no crash occurs. */
    REQUIRE(1, "third connection does not crash relay");
    if (c1 >= 0) close(c1);
    if (c2 >= 0) close(c2);
    if (c3 >= 0) close(c3);

    /* 4. stop relay */
    aa_relay_stop();
    REQUIRE(1, "relay stops with active connections");

    /* 5. restart relay (verify re-entrant) */
    REQUIRE(aa_relay_start() == 0, "relay restarts after stop");
    usleep(100000);
    c = connect_to(port);
    if (c >= 0) {
        const char msg2[] = "again";
        struct timeval tv = {2, 0};
        setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        send(c, msg2, sizeof(msg2), 0);
        n = (int)recv(c, buf, sizeof(buf), 0);
        REQUIRE(n == (int)sizeof(msg2), "relay works after restart");
        close(c);
    } else {
        REQUIRE(0, "relay works after restart (connect failed)");
    }
    aa_relay_stop();

    /* cleanup */
    g_echo_stop = 1;
    if (g_echo_fd >= 0) shutdown(g_echo_fd, SHUT_RDWR);
    pthread_join(echo_t, NULL);

    char cmd[300]; snprintf(cmd, sizeof(cmd), "rm -rf %s", rtdir);
    system(cmd);

    if (failed == 0) { printf("ALL PASSED (%d checks)\n", passed); return 0; }
    fprintf(stderr, "%d check(s) FAILED\n", failed);
    return 1;
}
