// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Valentin Radu
// Host test of src/srm/aa_service.h (boot-time install/uninstall service, Stage 1 P0 rules).
//   gcc -O2 -Wall -Wextra -fsanitize=address,undefined src/srm/test_aa_service_host.c -o /tmp/tsvc && /tmp/tsvc
// Reproduction of the January service (accepted the 16 slot files outside its 22-name list missing):
//   git show <old commit>:src/srm/aa_service.h > /tmp/old/aa_service.h
//   gcc -DOLD_HEADER='"/tmp/old/aa_service.h"' src/srm/test_aa_service_host.c -o /tmp/told && /tmp/told
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define ROOT "/tmp/nbt-aa-svc-host-test"
#define AA_SVC_DIR ROOT "/var/opt/hmi/data/rw/NbtAndroidAutoUpdate"
#define AA_SVC_REQUEST AA_SVC_DIR "/request"
#define AA_SVC_RT ROOT "/var/opt/hmi/data/rw/NbtAndroidAutoRT"
#define AA_SVC_PLUGIN ROOT "/var/opt/hmi/data/rw/Plugins/NbtAndroidAuto"
#define AA_SVC_PLUGINS_PARENT ROOT "/var/opt/hmi/data/rw/Plugins"
#define AA_SVC_SRM ROOT "/var/opt/sys"
#define AA_SVC_INFO ROOT "/ram3-slot-info"
#define AA_SVC_STATUS ROOT "/ram3-status"

#ifdef OLD_HEADER
#include OLD_HEADER
#else
#include "aa_service.h"
#endif

#define OUR_CFG "<SRM-config><EnvSpec><Value>/var/opt/sys/libnbt_aa_guard.so</Value></EnvSpec></SRM-config>"
#define SSH_CFG "<SRM-config><ToolSpec><Name>/../var/opt/sys/libsrm</Name></ToolSpec></SRM-config>"
#define STG AA_SVC_DIR "/slot"
#define NALL 38
#define NNEED 22

static int g_n = 0, g_fail = 0;

static void check(const char *what, int ok)
{
    ++g_n;
    if (!ok) {
        ++g_fail;
        printf("FAIL %s\n", what);
    }
}

static void write_str(const char *path, const char *s, mode_t mode)
{
    char dir[512];
    const char *slash = strrchr(path, '/');
    int fd;
    if (slash && (size_t)(slash - path) < sizeof(dir)) {
        memcpy(dir, path, (size_t)(slash - path));
        dir[slash - path] = 0;
        (void)aa_svc_mkdir_p(dir);
    }
    fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, mode);
    if (fd >= 0) {
        (void)write(fd, s, strlen(s));
        close(fd);
        (void)chmod(path, mode);
    }
}

static int file_eq(const char *path, const char *want)
{
    char buf[256];
    int fd = open(path, O_RDONLY), n;
    if (fd < 0) return 0;
    n = (int)read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (n < 0) return 0;
    buf[n] = 0;
    return strcmp(buf, want) == 0;
}

static int has(const char *path) { return aa_svc_exists(path); }

static void reset_root(void)
{
    aa_svc_rm_rf(ROOT);
    (void)aa_svc_mkdir_p(ROOT "/var/opt/hmi/data/rw");
}

/* ---- the 38 slot files: the names come from the list below, independent of the service's own copy ---- */
static const char *const NAMES[NALL] = {
    "libNbtAndroidAutoMain.so", "boot.sh", "native_service", "oneplus_native", "nbt_knob", "nbt_hwvideo", "nbt_cluster",
    "decode_runner", "accessory_window", "fifo_http", "nbt_decoder", "nbt_carplay", "nbt_wifi", "nbt_btlink",
    "nbt_iapgate", "nbt_remote", "nbt_keygen", "nbt_reset", "dropbear", "sftp-server", "nbt_hmi_peek",
    "libnbt_a2i_shim.so",
    "cert.pem", "key.pem", "ca.pem", "restart.sh", "web-server.sh", "gpu-watch.sh", "a2i-shim.sh",
    "NbtAndroidAuto.xml", "NbtAndroidAuto_ALL_Texts.zip", "NbtAndroidAuto_ALL_Images.zip", "nbt_notice.font",
    "dropbear.LICENSE", "sftp-server.LICENCE", "libnbt_aa_hook.so", "remote.conf", "version"
};

static void content(char *out, size_t size, const char *ver, const char *name)
{
    /* a "text" file, not an ELF: the unlisted-ELF tests write their own magic */
    snprintf(out, size, "%s|%s|0123456789abcdefghijklmnopqrstuvwxyz0123456789abcdefghijklmnopqrstuvwxyz\n", ver, name);
}

static void put_file(const char *dir, int i, const char *ver)
{
    char path[512], data[256];
    snprintf(path, sizeof(path), "%s/%s", dir, NAMES[i]);
    if (!strcmp(NAMES[i], "version")) snprintf(data, sizeof(data), "%s\n", ver);
    else content(data, sizeof(data), ver, NAMES[i]);
    write_str(path, data, i < NNEED ? 0700 : 0644);
}

static void mutate(const char *dir, const char *name, int how)
{
    char path[600], buf[512];
    int fd;
    ssize_t n;
    snprintf(path, sizeof(path), "%s/%s", dir, name);
    fd = open(path, O_RDONLY);
    n = fd >= 0 ? read(fd, buf, sizeof(buf)) : 0;
    if (fd >= 0) close(fd);
    if (n <= 0) n = 1;
    if (how == 0) { (void)unlink(path); return; }                                   /* missing */
    if (how == 1) { write_str(path, "", 0700); return; }                            /* zero length */
    if (how == 2) { buf[n] = 0; buf[n / 2] = 0; write_str(path, buf, 0700); return; } /* truncated, non-empty */
    if (how == 3) { buf[n / 2] ^= 1; buf[n] = 0; write_str(path, buf, 0700); return; } /* one flipped bit, same size */
    if (how == 4) { buf[n] = 0; strcat(buf, "x"); write_str(path, buf, 0700); return; } /* one byte too long */
}

static void stage_files(const char *dir, const char *ver)
{
    int i;
    for (i = 0; i < NALL; ++i) put_file(dir, i, ver);
}

static int request(const char *text)
{
    write_str(AA_SVC_REQUEST, text, 0644);
    return aa_service_process();
}

#ifndef OLD_HEADER
/* release.inv per the documented format. `drop`: name left out (-1 none); `noexec`: name flagged n */
static void write_inv_ex(const char *dir, const char *ver, const char *drop, const char *noexec, int fix_digest)
{
    char text[8192], path[512], hex[65];
    size_t len = 0;
    int i;
    aa_sha c;
    len += (size_t)snprintf(text + len, sizeof(text) - len, "NBT-AACP-INV 1\nversion %s\n", ver);
    for (i = 0; i < NALL; ++i) {
        unsigned long long size;
        struct stat st;
        if (drop && !strcmp(NAMES[i], drop)) continue;
        snprintf(path, sizeof(path), "%s/%s", dir, NAMES[i]);
        if (!aa_svc_sha_file(path, hex, &size) || stat(path, &st) != 0) continue;
        len += (size_t)snprintf(text + len, sizeof(text) - len, "file %s %llu %s %c\n", NAMES[i], size, hex,
                                (st.st_mode & 0100) && !(noexec && !strcmp(noexec, NAMES[i])) ? 'x' : 'n');
    }
    aa_sha_init(&c);
    aa_sha_update(&c, (const unsigned char *)text, len);
    aa_sha_hex(&c, hex);
    if (!fix_digest) hex[0] = hex[0] == '0' ? '1' : '0';
    len += (size_t)snprintf(text + len, sizeof(text) - len, "inv-sha256 %s\n", hex);
    snprintf(path, sizeof(path), "%s/release.inv", dir);
    write_str(path, text, 0644);
}

static void write_inv(const char *dir, const char *ver) { write_inv_ex(dir, ver, 0, 0, 1); }


static void stage_package(const char *ver)
{
    stage_files(STG, ver);
    write_inv(STG, ver);
    write_str(AA_SVC_DIR "/plugin/libNbtAndroidAuto.so", "loader", 0755);
    write_str(AA_SVC_DIR "/plugin/NbtAndroidAuto.manifest", "manifest", 0644);
    write_str(AA_SVC_DIR "/rt/wifi.conf.default", "wifi", 0644);
    write_str(AA_SVC_DIR "/rt/wifi-firmware/fw.bin", "fwdata", 0644);
}

static void seed_slot(char s, const char *ver)
{
    char dir[512], path[600];
    snprintf(dir, sizeof(dir), "%s/slot-%c", AA_SVC_RT, s);
    stage_files(dir, ver);
    write_inv(dir, ver);
    snprintf(path, sizeof(path), "%s/canary", dir);
    write_str(path, "canary\n", 0644);
}

static void select_slot(char s)
{
    char t[3] = { s, '\n', 0 };
    write_str(AA_SVC_RT "/slot", t, 0644);
}


/* order-independent fingerprint of a folder's names, modes and contents */
static unsigned long long fold(const char *dir)
{
    DIR *d = opendir(dir);
    struct dirent *e;
    unsigned long long sum = 0;
    if (!d) return 0;
    while ((e = readdir(d)) != 0) {
        char path[600], hex[65];
        unsigned long long size = 0, h = 1469598103934665603ull;
        struct stat st;
        const char *p;
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        snprintf(path, sizeof(path), "%s/%s", dir, e->d_name);
        if (lstat(path, &st) != 0) continue;
        for (p = e->d_name; *p; ++p) h = (h ^ (unsigned char)*p) * 1099511628211ull;
        h = (h ^ (st.st_mode & 0777)) * 1099511628211ull;
        if (S_ISREG(st.st_mode) && aa_svc_sha_file(path, hex, &size)) {
            int i;
            for (i = 0; i < 16; ++i) h = (h ^ (unsigned char)hex[i]) * 1099511628211ull;
        }
        sum += h;
    }
    closedir(d);
    return sum;
}

static void sha_vectors(void)
{
    char hex[65], path[] = "/tmp/nbt-aa-sha-vec";
    aa_sha c;
    static const struct { const char *in; const char *want; } v[] = {
        { "", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855" },
        { "abc", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad" },
        { "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
          "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1" }
    };
    unsigned i, len;
    for (i = 0; i < 3; ++i) {
        aa_sha_init(&c);
        aa_sha_update(&c, (const unsigned char *)v[i].in, strlen(v[i].in));
        aa_sha_hex(&c, hex);
        check("sha256 known vector", strcmp(hex, v[i].want) == 0);
    }
    aa_sha_init(&c);                                   /* one million 'a', in odd pieces */
    for (i = 0; i < 1000; ++i) {
        unsigned char chunk[1000];
        memset(chunk, 'a', sizeof(chunk));
        aa_sha_update(&c, chunk, i % 2 ? 999 : 1000);
        if (i % 2) aa_sha_update(&c, chunk, 1);
    }
    aa_sha_hex(&c, hex);
    check("sha256 million a", strcmp(hex, "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0") == 0);
    /* padding boundaries against the system sha256sum (skipped silently when it is not installed) */
    for (len = 0; len < 200; len += (len < 70 ? 1 : 13)) {
        char data[256], cmd[128], line[200];
        unsigned long long size;
        FILE *p;
        memset(data, 'q', sizeof(data));
        for (i = 0; i < len; ++i) data[i] = (char)('a' + (i * 7) % 26);
        {
            int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
            (void)write(fd, data, len);
            close(fd);
        }
        aa_svc_sha_file(path, hex, &size);
        snprintf(cmd, sizeof(cmd), "sha256sum %s 2>/dev/null", path);
        p = popen(cmd, "r");
        if (p && fgets(line, sizeof(line), p)) check("sha256 vs sha256sum", strncmp(line, hex, 64) == 0 && size == len);
        if (p) pclose(p);
    }
    (void)unlink(path);
}

static void single_file_matrix(void)
{
    static const char *const how_name[] = { "missing", "zero-length", "truncated", "bit flipped", "one byte added" };
    int i, how;
    char what[160];
    for (how = 0; how < 5; ++how) {
        for (i = 0; i < NALL; ++i) {
            int r;
            unsigned long long a_before;
            reset_root();
            seed_slot('a', "v174");
            select_slot('a');
            a_before = fold(AA_SVC_RT "/slot-a");
            stage_package("v2");
            mutate(STG, NAMES[i], how);
            r = request("install b\n");
            snprintf(what, sizeof(what), "%s %s: refused, slot-b not created, slot-a intact, staging gone", how_name[how], NAMES[i]);
            check(what, r == AA_SVC_NONE && !has(AA_SVC_RT "/slot-b") && fold(AA_SVC_RT "/slot-a") == a_before &&
                        !has(AA_SVC_DIR) && file_eq(AA_SVC_RT "/slot", "a\n") && !has(AA_SVC_PLUGIN));
        }
    }
}

#endif /* !OLD_HEADER */

#ifdef OLD_HEADER
/* probe mode: how many of the 38 single-missing variants does the old header install? */
int main(void)
{
    int i, accepted = 0;
    for (i = 0; i < NALL; ++i) {
        reset_root();
        stage_files(STG, "v2");
        (void)unlink(STG "/release.inv");
        mutate(STG, NAMES[i], 0);
        if (request("install b\n") == AA_SVC_INSTALLED) { ++accepted; printf("old header ACCEPTED without %s\n", NAMES[i]); }
    }
    printf("old header accepted %d of %d single-file-missing variants\n", accepted, NALL);
    aa_svc_rm_rf(ROOT);
    return 0;
}
#else
int main(void)
{
    int i;
    unsigned long long a_before;

    check("service name list has 38 entries", aa_svc_all_index("version") == NALL - 1 && aa_svc_all_index("remote.conf") == 36);
    for (i = 0; i < NALL; ++i) check("service list == test list", aa_svc_all_index(NAMES[i]) == i);
    sha_vectors();

    /* 1. no request */
    reset_root();
    check("no request", aa_service_process() == AA_SVC_NONE);

    /* 2. stock unit (no slot A): clean install into slot B, the loader and shared files staged alongside */
    write_str(AA_SVC_PLUGIN "/libNbtAndroidAuto.so", "boot-loader", 0755);
    write_str(AA_SVC_PLUGIN "/NbtAndroidAuto.manifest", "boot-manifest", 0644);
    stage_package("v1");
    check("stock: install b", request("install b\n") == AA_SVC_INSTALLED);
    check("stock: slot file b", file_eq(AA_SVC_RT "/slot", "b\n"));
    check("stock: slot-b version", file_eq(AA_SVC_RT "/slot-b/version", "v1\n"));
    check("stock: release.inv installed", has(AA_SVC_RT "/slot-b/release.inv"));
    check("stock: activated mark", has(AA_SVC_RT "/slot-b/activated"));
    check("stock: installed slot verifies", aa_svc_slot_complete('b'));
    check("stock: plugin swapped", file_eq(AA_SVC_PLUGIN "/libNbtAndroidAuto.so", "loader"));
    check("stock: rt firmware", file_eq(AA_SVC_RT "/wifi-firmware/fw.bin", "fwdata"));
    check("stock: vid.dpi", file_eq(AA_SVC_RT "/vid.dpi", "100\n"));
    check("stock: staging removed", !has(AA_SVC_DIR));
    check("stock: status", file_eq(AA_SVC_STATUS, "installed slot-b\n"));
    check("stock: no slot A invented", !has(AA_SVC_RT "/slot-a"));

    /* 3. car with a protected slot A (v174 stand-in): update to B, A stays byte-identical */
    reset_root();
    seed_slot('a', "v174");
    select_slot('a');
    write_str(AA_SVC_RT "/vid.dpi", "140\n", 0644);
    write_str(AA_SVC_RT "/disabled", "", 0644);
    write_str(AA_SVC_RT "/slot-b/old_leftover", "stale", 0644);
    write_str(AA_SVC_SRM "/srm.cfg", SSH_CFG, 0644);
    a_before = fold(AA_SVC_RT "/slot-a");
    stage_package("v2");
    check("A present: install b", request("install b\n") == AA_SVC_INSTALLED);
    check("A present: slot b is v2", file_eq(AA_SVC_RT "/slot-b/version", "v2\n"));
    check("A present: stale leftover gone", !has(AA_SVC_RT "/slot-b/old_leftover"));
    check("A present: slot file b", file_eq(AA_SVC_RT "/slot", "b\n"));
    check("A present: slot A byte-identical", fold(AA_SVC_RT "/slot-a") == a_before);
    check("A present: vid.dpi kept", file_eq(AA_SVC_RT "/vid.dpi", "140\n"));
    check("A present: disabled cleared by install", !has(AA_SVC_RT "/disabled"));
    check("A present: /var/opt/sys untouched", file_eq(AA_SVC_SRM "/srm.cfg", SSH_CFG));

    /* 4. the 38 files x 5 kinds of damage */
    single_file_matrix();

    /* 5. inventory problems */
    {
        static const struct { const char *what; int kind; } cases[] = {
            { "no release.inv", 0 }, { "inventory digest wrong", 1 }, { "inventory truncated", 2 },
            { "inventory byte flipped", 3 }, { "inventory omits remote.conf", 4 }, { "inventory omits version", 5 },
            { "binary flagged non-executable", 6 }, { "binary lost its exec bit", 7 }, { "unlisted ELF", 8 },
            { "unlisted executable script", 9 }, { "unlisted subfolder", 10 }, { "listed file is a symlink", 11 },
            { "inventory for another version", 12 }, { "empty inventory", 13 }, { "inventory too large", 14 },
            { "duplicate line", 15 }, { "inventory without newline at end", 16 }
        };
        unsigned k;
        for (k = 0; k < sizeof(cases) / sizeof(cases[0]); ++k) {
            char path[600];
            int r;
            reset_root();
            seed_slot('a', "v174");
            select_slot('a');
            a_before = fold(AA_SVC_RT "/slot-a");
            stage_package("v2");
            switch (cases[k].kind) {
            case 0: (void)unlink(STG "/release.inv"); break;
            case 1: write_inv_ex(STG, "v2", 0, 0, 0); break;
            case 2: { char t[4096]; int fd = open(STG "/release.inv", O_RDONLY); ssize_t n = read(fd, t, sizeof(t) - 1); close(fd);
                      t[n / 2] = 0; write_str(STG "/release.inv", t, 0644); break; }
            case 3: { char t[4096]; int fd = open(STG "/release.inv", O_RDONLY); ssize_t n = read(fd, t, sizeof(t) - 1); close(fd);
                      t[n] = 0; t[40] = t[40] == 'x' ? 'y' : 'x'; write_str(STG "/release.inv", t, 0644); break; }
            case 4: write_inv_ex(STG, "v2", "remote.conf", 0, 1); break;
            case 5: write_inv_ex(STG, "v2", "version", 0, 1); break;
            case 6: write_inv_ex(STG, "v2", 0, "nbt_remote", 1); break;
            case 7: (void)chmod(STG "/nbt_remote", 0600); break;
            case 8: write_str(STG "/stray", "\x7f" "ELF....", 0644); break;
            case 9: write_str(STG "/stray.sh", "#!/bin/sh\n", 0755); break;
            case 10: (void)mkdir(STG "/sub", 0755); break;
            case 11: (void)unlink(STG "/nbt_remote"); (void)symlink(STG "/nbt_knob", STG "/nbt_remote"); break;
            case 12: write_inv_ex(STG, "v3", 0, 0, 1); break;
            case 13: write_str(STG "/release.inv", "", 0644); break;
            case 14: { char big[20000]; memset(big, 'z', sizeof(big) - 1); big[sizeof(big) - 1] = 0; write_str(STG "/release.inv", big, 0644); break; }
            case 15: { char t[8192]; int fd = open(STG "/release.inv", O_RDONLY); ssize_t n = read(fd, t, sizeof(t) - 1); close(fd);
                      t[n] = 0; (void)n; write_inv_ex(STG, "v2", 0, 0, 1);
                      /* the same file line twice, digest recomputed */
                      { char *nl = strstr(t, "file nbt_knob "); char line[300]; char *e = nl ? strchr(nl, '\n') : 0;
                        if (nl && e) { char *dg = strstr(t, "inv-sha256 "); char out[9000]; aa_sha c; char hex[65];
                            memcpy(line, nl, (size_t)(e - nl + 1)); line[e - nl + 1] = 0;
                            *dg = 0; snprintf(out, sizeof(out), "%s%s", t, line);
                            aa_sha_init(&c); aa_sha_update(&c, (const unsigned char *)out, strlen(out)); aa_sha_hex(&c, hex);
                            strcat(out, "inv-sha256 "); strcat(out, hex); strcat(out, "\n");
                            write_str(STG "/release.inv", out, 0644); } }
                      break; }
            case 16: { char t[8192]; int fd = open(STG "/release.inv", O_RDONLY); ssize_t n = read(fd, t, sizeof(t) - 1); close(fd);
                      t[n - 1] = 0; write_str(STG "/release.inv", t, 0644); break; }
            }
            r = request("install b\n");
            snprintf(path, sizeof(path), "inventory: %s refused", cases[k].what);
            check(path, r == AA_SVC_NONE && !has(AA_SVC_RT "/slot-b") && fold(AA_SVC_RT "/slot-a") == a_before && !has(AA_SVC_DIR));
        }
    }

    /* 6. mixtures of two releases */
    reset_root();
    seed_slot('a', "v174"); select_slot('a');
    stage_package("v2");
    for (i = 0; i < 5; ++i) put_file(STG, 3 + i, "v1");                       /* five binaries of release 1 */
    check("mixture: 5 files of another release refused", request("install b\n") == AA_SVC_NONE && !has(AA_SVC_RT "/slot-b"));
    stage_package("v2");
    for (i = 0; i < NALL; ++i) if (strcmp(NAMES[i], "version")) put_file(STG, i, "v1");
    check("mixture: all files of v1 under the v2 inventory refused", request("install b\n") == AA_SVC_NONE);
    stage_package("v2");
    write_str(STG "/version", "v1\n", 0644);
    check("mixture: version file of another release refused", request("install b\n") == AA_SVC_NONE);
    stage_package("v1");
    write_inv(STG, "v1");
    for (i = 0; i < NALL; ++i) put_file(STG, i, "v1");
    write_inv(STG, "v2");
    check("mixture: v1 files, inventory claims v2 refused", request("install b\n") == AA_SVC_NONE);
    /* two releases extracted over each other: the second one is complete and consistent, so it is accepted whole */
    stage_package("v1");
    stage_package("v2");
    check("mixture: a later complete release over leftovers of an earlier one installs", request("install b\n") == AA_SVC_INSTALLED);
    check("mixture: result is all v2", file_eq(AA_SVC_RT "/slot-b/nbt_remote", "v2|nbt_remote|0123456789abcdefghijklmnopqrstuvwxyz0123456789abcdefghijklmnopqrstuvwxyz\n"));

    /* 7. interrupted staging: files without request, request without files, partly extracted */
    reset_root();
    seed_slot('a', "v174"); select_slot('a');
    stage_package("v2");
    check("staging without request: nothing happens", aa_service_process() == AA_SVC_NONE && !has(AA_SVC_RT "/slot-b"));
    aa_svc_rm_rf(AA_SVC_DIR);
    check("request without staging refused", request("install b\n") == AA_SVC_NONE && !has(AA_SVC_RT "/slot-b"));
    stage_package("v2");
    aa_svc_rm_rf(AA_SVC_DIR "/slot");
    check("interrupted: request and plugin only, no slot", request("install b\n") == AA_SVC_NONE && !has(AA_SVC_PLUGIN));
    stage_package("v2");
    (void)unlink(STG "/version");
    check("interrupted: version last and missing", request("install b\n") == AA_SVC_NONE);
    stage_package("v2");
    aa_svc_rm_rf(AA_SVC_DIR "/plugin/libNbtAndroidAuto.so");
    check("staged loader missing refused", request("install b\n") == AA_SVC_NONE && !has(AA_SVC_PLUGIN));
    stage_package("v2");
    write_str(AA_SVC_DIR "/plugin/libNbtAndroidAuto.so", "", 0755);
    check("staged loader empty refused", request("install b\n") == AA_SVC_NONE && !has(AA_SVC_PLUGIN));

    /* 8. slot protection */
    reset_root();
    seed_slot('a', "v174"); seed_slot('b', "v2"); select_slot('b');
    write_str(AA_SVC_SRM "/srm.cfg", SSH_CFG, 0644);
    a_before = fold(AA_SVC_RT "/slot-a");
    {
        unsigned long long b_before = fold(AA_SVC_RT "/slot-b");
        stage_package("v3");
        check("protect: install b while b is selected refused", request("install b\n") == AA_SVC_NONE);
        check("protect: b unchanged, staging discarded", fold(AA_SVC_RT "/slot-b") == b_before && !has(AA_SVC_DIR));
        check("protect: status says why", file_eq(AA_SVC_STATUS, "refused: target slot is selected\n"));
        write_str(AA_SVC_RT "/slot-b/unproven", "", 0644);
        b_before = fold(AA_SVC_RT "/slot-b");
        stage_package("v3");
        check("protect: b selected and unproven refused", request("install b\n") == AA_SVC_NONE && fold(AA_SVC_RT "/slot-b") == b_before);
        (void)unlink(AA_SVC_RT "/slot-b/unproven");
        b_before = fold(AA_SVC_RT "/slot-b");
        select_slot('a');
        write_str(AA_SVC_INFO, "running=b\nselected=a\n", 0644);
        stage_package("v3");
        check("protect: b running while a selected refused", request("install b\n") == AA_SVC_NONE && fold(AA_SVC_RT "/slot-b") == b_before);
        write_str(AA_SVC_INFO, "running=disabled\nselected=a\n", 0644);
        stage_package("v3");
        check("protect: install a refused (slot A protected)", request("install a\n") == AA_SVC_NONE && fold(AA_SVC_RT "/slot-a") == a_before);
        select_slot('b');                                  /* auto now picks the other slot: a */
        stage_package("v3");
        check("protect: auto into protected a refused", request("install auto\n") == AA_SVC_NONE && fold(AA_SVC_RT "/slot-a") == a_before);
        select_slot('a');
        write_str(AA_SVC_INFO, "running=a\nselected=a\n", 0644);
        stage_package("v3");
        check("free: b neither selected nor running: install b ok", request("install b\n") == AA_SVC_INSTALLED);
        check("free: b is v3", file_eq(AA_SVC_RT "/slot-b/version", "v3\n"));
        check("free: a untouched", fold(AA_SVC_RT "/slot-a") == a_before);
        /* a crashed unproven b that is not selected and not running is repaired by a fresh package */
        select_slot('a');
        write_str(AA_SVC_RT "/slot-b/unproven", "", 0644);
        stage_package("v4");
        check("repair: unproven b, selected a, running a: install b ok", request("install b\n") == AA_SVC_INSTALLED && file_eq(AA_SVC_RT "/slot-b/version", "v4\n"));
        check("repair: unproven mark gone with the old slot", !has(AA_SVC_RT "/slot-b/unproven"));
    }

    /* 9. re-extraction (USB left in) and activation bookkeeping */
    select_slot('a');
    stage_package("v4");
    check("same version re-extracted over valid b: no-op", request("install b\n") == AA_SVC_NONE && !has(AA_SVC_DIR));
    check("no-op keeps slot file a", file_eq(AA_SVC_RT "/slot", "a\n"));
    (void)unlink(AA_SVC_RT "/slot-b/activated");
    stage_package("v4");
    check("unfinished activation (no mark) is completed", request("install b\n") == AA_SVC_INSTALLED && has(AA_SVC_RT "/slot-b/activated"));
    select_slot('a');
    (void)unlink(AA_SVC_RT "/slot-b/nbt_remote");
    (void)unlink(AA_SVC_RT "/slot-b/nbt_knob");
    stage_package("v4");
    check("same version over a slot that lost binaries repairs it", request("install b\n") == AA_SVC_INSTALLED && has(AA_SVC_RT "/slot-b/nbt_remote"));
    select_slot('a');
    mutate(AA_SVC_RT "/slot-b", "nbt_cluster", 3);
    stage_package("v4");
    check("same version over a slot with a corrupted binary repairs it", request("install b\n") == AA_SVC_INSTALLED && aa_svc_slot_complete('b'));
    select_slot('a');
    (void)unlink(AA_SVC_RT "/slot-b/release.inv");
    stage_package("v4");
    check("same version over a slot without inventory is replaced", request("install b\n") == AA_SVC_INSTALLED && has(AA_SVC_RT "/slot-b/release.inv"));
    select_slot('a');
    write_str(AA_SVC_RT "/slot-b/unproven", "", 0644);
    stage_package("v4");
    check("same version over unproven complete b: kept unproven", request("install b\n") == AA_SVC_NONE && has(AA_SVC_RT "/slot-b/unproven"));
    (void)unlink(AA_SVC_RT "/slot-b/unproven");

    /* 10. bad requests */
    stage_package("v9");
    check("unknown request ignored", request("bogus\n") == AA_SVC_NONE);
    check("empty request ignored", request("") == AA_SVC_NONE);
    check("install c ignored", request("install c\n") == AA_SVC_NONE);
    check("bad requests: slot b unchanged", file_eq(AA_SVC_RT "/slot-b/version", "v4\n"));
    aa_svc_rm_rf(AA_SVC_DIR);

    /* 11. SRM content is never written (P0) */
    stage_package("v5");
    write_str(AA_SVC_DIR "/sys/libnbt_aa_guard.so", "guard", 0755);
    write_str(AA_SVC_DIR "/sys/srm.cfg", OUR_CFG, 0644);
    select_slot('a');
    check("staged sys/ refused", request("install b\n") == AA_SVC_NONE);
    check("no guard written", !has(AA_SVC_SRM "/libnbt_aa_guard.so"));
    check("foreign srm.cfg untouched", file_eq(AA_SVC_SRM "/srm.cfg", SSH_CFG));
    check("slot b still v4", file_eq(AA_SVC_RT "/slot-b/version", "v4\n"));

    /* 12. uninstall: slot A and /var/opt/sys stay, everything else goes; not a restoration */
    write_str(AA_SVC_SRM "/libnbt_aa_guard.so", "guard", 0755);
    write_str(AA_SVC_RT "/wifi.conf", "x", 0644);
    a_before = fold(AA_SVC_RT "/slot-a");
    write_str(AA_SVC_PLUGIN "/libNbtAndroidAuto.so", "loader", 0755);
    check("uninstall", request("uninstall\n") == AA_SVC_UNINSTALLED);
    check("uninstall: slot A byte-identical", fold(AA_SVC_RT "/slot-a") == a_before && has(AA_SVC_RT "/slot-a/canary"));
    check("uninstall: slot B gone", !has(AA_SVC_RT "/slot-b"));
    check("uninstall: slot file and runtime files gone", !has(AA_SVC_RT "/slot") && !has(AA_SVC_RT "/wifi.conf"));
    check("uninstall: plugin folder gone", !has(AA_SVC_PLUGIN));
    check("uninstall: update dir gone", !has(AA_SVC_DIR));
    check("uninstall: srm.cfg (foreign) kept", file_eq(AA_SVC_SRM "/srm.cfg", SSH_CFG));
    check("uninstall: guard kept (/var/opt/sys untouched)", file_eq(AA_SVC_SRM "/libnbt_aa_guard.so", "guard"));
    write_str(AA_SVC_SRM "/srm.cfg", OUR_CFG, 0644);
    check("uninstall again (nothing left but A)", request("uninstall\n") == AA_SVC_UNINSTALLED && fold(AA_SVC_RT "/slot-a") == a_before);
    check("uninstall: our own srm.cfg kept too", file_eq(AA_SVC_SRM "/srm.cfg", OUR_CFG));

    /* 13. uninstall on a stock-style install (no slot A) removes the whole RT folder */
    reset_root();
    stage_package("v1");
    check("stock install", request("install b\n") == AA_SVC_INSTALLED);
    check("stock uninstall", request("uninstall\n") == AA_SVC_UNINSTALLED && !has(AA_SVC_RT) && !has(AA_SVC_PLUGIN));

    aa_svc_rm_rf(ROOT);
    printf("%d checks, %d failed\n", g_n, g_fail);
    return g_fail != 0;
}
#endif
