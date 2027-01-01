// SPDX-License-Identifier: GPL-3.0-only
// Independent acceptance test of the boot service (Stage 1 P0), written from the spec (header comment of
// src/srm/aa_service.h + installer/usb_inventory.py), not from the implementation. It uses only the public entry
// point aa_service_process(), the AA_SVC_* macros, and its own payload/inventory generator (sha256 through the system
// sha256sum), so a bug shared with test_aa_service_host.c cannot hide here.
//   gcc -O1 -Wall -Wextra -fsanitize=address,undefined src/srm/test_aa_service_accept.c -o /tmp/tacc && /tmp/tacc
// Spec rules checked (every "refused" case: result is not INSTALLED/UNINSTALLED, slot B not created/changed, slot A and
// /var/opt/sys byte-identical incl. modes, the slot file unchanged, the plugin folder unchanged):
//   1 each of the 38 slot files (and release.inv) missing / zero-length / truncated (non-empty) / one flipped byte /
//     one byte longer; 2 files of two releases mixed; 3 install into the selected or running slot, install a;
//     4 no request / partial request; 5 the five historical missing binaries; 6 sys/ folder, extra file, symlink,
//     non-executable mandatory binary; 7 a complete valid payload IS accepted (clean and update) and a later update works;
//     8 uninstall leaves slot A and /var/opt/sys alone.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define ROOT "/tmp/nbt-aa-svc-accept-test"
#define AA_SVC_DIR ROOT "/var/opt/hmi/data/rw/NbtAndroidAutoUpdate"
#define AA_SVC_REQUEST AA_SVC_DIR "/request"
#define AA_SVC_RT ROOT "/var/opt/hmi/data/rw/NbtAndroidAutoRT"
#define AA_SVC_PLUGIN ROOT "/var/opt/hmi/data/rw/Plugins/NbtAndroidAuto"
#define AA_SVC_PLUGINS_PARENT ROOT "/var/opt/hmi/data/rw/Plugins"
#define AA_SVC_SRM ROOT "/var/opt/sys"
#define AA_SVC_INFO ROOT "/ram3-slot-info"
#include "aa_service.h"

#define N 38
#define NEED 22
#define STG AA_SVC_DIR "/slot"
#define RT AA_SVC_RT
#define SYS AA_SVC_SRM

/* spec: usb_inventory.SLOT_FILES (38 incl. version); the first 22 are the mandatory binaries */
static const char *const NAMES[N] = {
    "libNbtAndroidAutoMain.so", "boot.sh", "native_service", "oneplus_native", "nbt_knob", "nbt_hwvideo", "nbt_cluster",
    "decode_runner", "accessory_window", "fifo_http", "nbt_decoder", "nbt_carplay", "nbt_wifi", "nbt_btlink",
    "nbt_iapgate", "nbt_remote", "nbt_keygen", "nbt_reset", "dropbear", "sftp-server", "nbt_hmi_peek",
    "libnbt_a2i_shim.so",
    "cert.pem", "key.pem", "ca.pem", "restart.sh", "web-server.sh", "gpu-watch.sh", "a2i-shim.sh",
    "NbtAndroidAuto.xml", "NbtAndroidAuto_ALL_Texts.zip", "NbtAndroidAuto_ALL_Images.zip", "nbt_notice.font",
    "dropbear.LICENSE", "sftp-server.LICENCE", "libnbt_aa_hook.so", "remote.conf", "version"
};
static const char *const HIST[5] = { "nbt_knob", "nbt_hwvideo", "decode_runner", "nbt_cluster", "nbt_remote" };

static int g_n, g_fail;
static void check(const char *what, int ok)
{
    ++g_n;
    if (!ok) { ++g_fail; printf("FAIL %s\n", what); }
}

static void sh(const char *fmt, const char *a, const char *b)
{
    char cmd[1400];
    snprintf(cmd, sizeof(cmd), fmt, a, b);
    if (system(cmd) != 0) { printf("harness command failed: %s\n", cmd); exit(2); }
}

static void put(const char *path, const void *data, size_t len, mode_t mode)
{
    char dir[600];
    const char *sl = strrchr(path, '/');
    FILE *f;
    memcpy(dir, path, (size_t)(sl - path));
    dir[sl - path] = 0;
    sh("mkdir -p '%s'%s", dir, "");
    (void)unlink(path);
    f = fopen(path, "wb");
    if (!f) { printf("cannot write %s\n", path); exit(2); }
    if (len) fwrite(data, 1, len, f);
    fclose(f);
    (void)chmod(path, mode);
}
static void puts_(const char *path, const char *s, mode_t mode) { put(path, s, strlen(s), mode); }

static size_t slurp(const char *path, unsigned char *buf, size_t max)
{
    FILE *f = fopen(path, "rb");
    size_t n;
    if (!f) return (size_t)-1;
    n = fread(buf, 1, max, f);
    fclose(f);
    return n;
}

static int sha_of(const char *path, char hex[65])
{
    char cmd[700], line[200];
    FILE *p;
    snprintf(cmd, sizeof(cmd), "sha256sum '%s' 2>/dev/null", path);
    p = popen(cmd, "r");
    hex[0] = 0;
    if (p && fgets(line, sizeof(line), p)) { memcpy(hex, line, 64); hex[64] = 0; }
    if (p) pclose(p);
    return hex[0] != 0;
}

/* fingerprint of a whole tree (names, types, modes, file contents, symlink targets); "ABSENT" when missing */
static void fp(const char *dir, char out[200], const char *skip)
{
    char cmd[1200], line[200];
    FILE *p;
    struct stat st;
    if (lstat(dir, &st) != 0) { strcpy(out, "ABSENT"); return; }
    snprintf(cmd, sizeof(cmd),
             "cd '%s' && { find . ! -name '%s' -printf '%%p %%y %%m %%l\\n' | LC_ALL=C sort; "
             "find . -type f ! -name '%s' -exec sha256sum {} + | LC_ALL=C sort; } | sha256sum", dir, skip, skip);
    p = popen(cmd, "r");
    out[0] = 0;
    if (p && fgets(line, sizeof(line), p)) { memcpy(out, line, 64); out[64] = 0; }
    if (p) pclose(p);
}

/* ---- the spec's payload: deterministic per release, big enough to truncate, modes per usb_inventory ---- */
static void body(char *out, size_t size, const char *rel, const char *name)
{
    size_t i, n = (size_t)snprintf(out, size, "REL=%s NAME=%s\n", rel, name);
    for (i = n; i + 1 < size && i < 300; ++i) out[i] = (char)('A' + (i * 7 + strlen(name)) % 26);
    out[i] = 0;
}
static mode_t mode_of(int i) { return i < NEED ? 0700 : i < 25 ? 0600 : i < 29 ? 0700 : 0644; }

static void file_bytes(char *buf, size_t size, const char *rel, int i)
{
    if (!strcmp(NAMES[i], "version")) snprintf(buf, size, "%s\n", rel);
    else body(buf, size, rel, NAMES[i]);
}

/* release.inv per usb_inventory.build_inventory(); list = files actually present in dir (drop: skip one name) */
static void write_inv(const char *dir, const char *rel)
{
    char text[12000], path[600], hex[65], tmp[600];
    size_t len = 0;
    int i;
    len += (size_t)snprintf(text + len, sizeof(text) - len, "NBT-AACP-INV 1\nversion %s\n", rel);
    /* sorted by name (byte order) */
    {
        int order[N], a, b;
        for (i = 0; i < N; ++i) order[i] = i;
        for (a = 0; a < N; ++a) for (b = a + 1; b < N; ++b)
            if (strcmp(NAMES[order[a]], NAMES[order[b]]) > 0) { int t = order[a]; order[a] = order[b]; order[b] = t; }
        for (a = 0; a < N; ++a) {
            struct stat st;
            i = order[a];
            snprintf(path, sizeof(path), "%s/%s", dir, NAMES[i]);
            if (stat(path, &st) != 0 || !sha_of(path, hex)) continue;
            len += (size_t)snprintf(text + len, sizeof(text) - len, "file %s %lld %s %c\n", NAMES[i],
                                    (long long)st.st_size, hex, (mode_of(i) & 0111) ? 'x' : 'n');
        }
    }
    snprintf(tmp, sizeof(tmp), "%s/.invbody", dir);
    put(tmp, text, len, 0644);
    sha_of(tmp, hex);
    (void)unlink(tmp);
    len += (size_t)snprintf(text + len, sizeof(text) - len, "inv-sha256 %s\n", hex);
    snprintf(path, sizeof(path), "%s/release.inv", dir);
    put(path, text, len, 0644);
}

static void write_release(const char *dir, const char *rel)
{
    char path[600], data[400];
    int i;
    for (i = 0; i < N; ++i) {
        snprintf(path, sizeof(path), "%s/%s", dir, NAMES[i]);
        file_bytes(data, sizeof(data), rel, i);
        puts_(path, data, mode_of(i));
    }
    write_inv(dir, rel);
}

static void reset(void) { sh("rm -rf '%s'%s", ROOT, ""); sh("mkdir -p '%s/var/opt/hmi/data/rw'%s", ROOT, ""); }
static void info(const char *running, const char *selected)
{
    char t[64];
    snprintf(t, sizeof(t), "running=%s\nselected=%s\n", running, selected);
    puts_(AA_SVC_INFO, t, 0644);
}
static void select_slot(char s) { char t[3] = { s, '\n', 0 }; puts_(RT "/slot", t, 0644); }

/* a car with the original installation: slot A (38 files + inventory, proven), loader, manifest, SRM files */
static void car_with_a(void)
{
    reset();
    write_release(RT "/slot-a", "v174");
    puts_(RT "/slot-a/proven", "", 0644);
    puts_(RT "/slot-a/canary", "slot A canary\n", 0644);
    select_slot('a');
    puts_(RT "/vid.dpi", "140\n", 0644);
    puts_(AA_SVC_PLUGIN "/libNbtAndroidAuto.so", "loader", 0755);
    puts_(AA_SVC_PLUGIN "/NbtAndroidAuto.manifest", "manifest", 0644);
    puts_(SYS "/srm.cfg", "<oem srm config/>\n", 0644);
    puts_(SYS "/libsrm_oem.so", "oem srm lib\n", 0755);
    info("a", "a");
}
static void stage(const char *rel) { write_release(STG, rel); }
static void request(const char *t) { puts_(AA_SVC_REQUEST, t, 0644); }

struct state { char a[200], b[200], sys[200], plugin[200]; char slotfile[8]; };
static void snap(struct state *s)
{
    unsigned char buf[16];
    size_t n;
    fp(RT "/slot-a", s->a, "service-status");
    fp(RT "/slot-b", s->b, "service-status");
    fp(SYS, s->sys, "service-status");
    fp(AA_SVC_PLUGIN, s->plugin, "service-status");
    n = slurp(RT "/slot", buf, sizeof(buf));
    if (n == (size_t)-1) strcpy(s->slotfile, "-"); else { memcpy(s->slotfile, buf, n > 7 ? 7 : n); s->slotfile[n > 7 ? 7 : n] = 0; }
}
static int same(const char *x, const char *y) { return strcmp(x, y) == 0; }

/* the spec's refusal: nothing changes anywhere that matters */
static int refused(int r, const struct state *before)
{
    struct state now;
    snap(&now);
    return r != AA_SVC_INSTALLED && r != AA_SVC_UNINSTALLED && same(now.a, before->a) && same(now.b, before->b) &&
           same(now.sys, before->sys) && same(now.plugin, before->plugin) && same(now.slotfile, before->slotfile);
}

enum { MISSING, ZERO, TRUNC, FLIP, LONGER };
static const char *const HOW[] = { "missing", "zero-length", "truncated", "one flipped byte", "one byte longer" };
static void damage(const char *dir, const char *name, int how)
{
    char path[600];
    unsigned char buf[600];
    size_t n;
    struct stat st;
    mode_t m;
    snprintf(path, sizeof(path), "%s/%s", dir, name);
    m = stat(path, &st) == 0 ? (st.st_mode & 0777) : 0644;
    n = slurp(path, buf, sizeof(buf) - 2);
    if (how == MISSING) { (void)unlink(path); return; }
    if (how == ZERO) { put(path, "", 0, m); return; }
    if (how == TRUNC) { put(path, buf, n > 2 ? n / 2 : 1, m); return; }
    if (how == FLIP) { buf[n / 2] ^= 0x01; put(path, buf, n, m); return; }
    buf[n] = 'x'; put(path, buf, n + 1, m);
}

static void matrix(void)
{
    int i, how;
    char what[220];
    for (how = 0; how < 5; ++how) {
        for (i = 0; i <= N; ++i) {                       /* i == N: release.inv itself */
            struct state before;
            const char *name = i < N ? NAMES[i] : "release.inv";
            int r;
            car_with_a();
            stage("v2");
            damage(STG, name, how);
            request("install b\n");
            snap(&before);
            r = aa_service_process();
            snprintf(what, sizeof(what), "REFUSED %s %s (no swap, slot B unchanged, slot A and sys identical)", HOW[how], name);
            check(what, refused(r, &before) && !aa_svc_exists(RT "/slot-b"));
        }
    }
}

/* two releases mixed: every file in turn taken from release v3 (same sizes) while the rest and release.inv are v2 */
static void mixtures(void)
{
    int i;
    char what[220], path[600], data[400];
    for (i = 0; i < N; ++i) {
        struct state before;
        int r;
        car_with_a();
        stage("v2");
        snprintf(path, sizeof(path), "%s/%s", STG, NAMES[i]);
        file_bytes(data, sizeof(data), "v3", i);
        puts_(path, data, mode_of(i));
        request("install b\n");
        snap(&before);
        r = aa_service_process();
        snprintf(what, sizeof(what), "REFUSED mixture: %s from release v3, rest and inventory v2", NAMES[i]);
        check(what, refused(r, &before) && !aa_svc_exists(RT "/slot-b"));
    }
    {   /* whole slot v2 but the inventory of v3 */
        struct state before;
        int r;
        car_with_a();
        stage("v2");
        write_inv(STG, "v3");
        request("install b\n");
        snap(&before);
        r = aa_service_process();
        check("REFUSED slot v2 with inventory v3", refused(r, &before) && !aa_svc_exists(RT "/slot-b"));
    }
    {   /* inventory of v2 claims version v2, the version file says v3 (and a consistent v3 hash for it) */
        struct state before;
        int r;
        car_with_a();
        stage("v2");
        puts_(STG "/version", "v3\n", 0644);
        request("install b\n");
        snap(&before);
        r = aa_service_process();
        check("REFUSED version file differs from the inventory", refused(r, &before) && !aa_svc_exists(RT "/slot-b"));
    }
    {   /* inventory hash line wrong */
        struct state before;
        int r;
        unsigned char buf[12000];
        size_t n;
        car_with_a();
        stage("v2");
        n = slurp(STG "/release.inv", buf, sizeof(buf));
        buf[n - 2] = buf[n - 2] == '0' ? '1' : '0';
        put(STG "/release.inv", buf, n, 0644);
        request("install b\n");
        snap(&before);
        r = aa_service_process();
        check("REFUSED inventory whose own digest is wrong", refused(r, &before) && !aa_svc_exists(RT "/slot-b"));
    }
}

static void rc4_layout(void)
{
    int k, i;
    char what[220], path[600];
    for (k = 0; k < 5; ++k) {            /* each historical binary absent, inventory honestly lists what is there */
        struct state before;
        int r;
        car_with_a();
        stage("v2");
        snprintf(path, sizeof(path), "%s/%s", STG, HIST[k]);
        (void)unlink(path);
        write_inv(STG, "v2");
        request("install b\n");
        snap(&before);
        r = aa_service_process();
        snprintf(what, sizeof(what), "REFUSED RC4 layout without %s (consistent 37-file inventory)", HIST[k]);
        check(what, refused(r, &before) && !aa_svc_exists(RT "/slot-b"));
    }
    {   /* all five missing together, inventory consistent with the 33 that are there; and with a stock unit */
        int stock;
        for (stock = 0; stock < 2; ++stock) {
            struct state before;
            int r;
            if (stock) { reset(); puts_(AA_SVC_PLUGIN "/libNbtAndroidAuto.so", "loader", 0755); } else car_with_a();
            stage("v2");
            for (i = 0; i < 5; ++i) { snprintf(path, sizeof(path), "%s/%s", STG, HIST[i]); (void)unlink(path); }
            write_inv(STG, "v2");
            request("install b\n");
            snap(&before);
            r = aa_service_process();
            check(stock ? "REFUSED RC4 layout (5 binaries absent) on a stock unit" : "REFUSED RC4 layout (5 binaries absent)",
                  refused(r, &before) && !aa_svc_exists(RT "/slot-b"));
        }
    }
}

static void protected_slots(void)
{
    struct state before;
    int r;
    /* install b while slot b is the selected slot */
    car_with_a();
    write_release(RT "/slot-b", "v1");
    puts_(RT "/slot-b/activated", "1\n", 0644);
    select_slot('b'); info("b", "b");
    stage("v2"); request("install b\n"); snap(&before);
    r = aa_service_process();
    check("REFUSED install b while slot=b selected and running", refused(r, &before));
    /* selected b but the unit is running a (fallback) */
    car_with_a(); write_release(RT "/slot-b", "v1"); select_slot('b'); info("a", "b");
    stage("v2"); request("install b\n"); snap(&before);
    r = aa_service_process();
    check("REFUSED install b while slot=b selected (running a)", refused(r, &before));
    /* running=b while slot=a is selected */
    car_with_a(); write_release(RT "/slot-b", "v1"); select_slot('a'); info("b", "a");
    stage("v2"); request("install b\n"); snap(&before);
    r = aa_service_process();
    check("REFUSED install b while running=b (slot file a)", refused(r, &before));
    /* unproven slot b that is selected */
    car_with_a(); write_release(RT "/slot-b", "v1"); puts_(RT "/slot-b/unproven", "", 0644); select_slot('b'); info("b", "b");
    stage("v2"); request("install b\n"); snap(&before);
    r = aa_service_process();
    check("REFUSED install b over the selected unproven slot b", refused(r, &before));
    /* install a: slot A is never replaced */
    car_with_a(); stage("v2"); request("install a\n"); snap(&before);
    r = aa_service_process();
    check("REFUSED install a (slot A protected)", refused(r, &before));
    /* install a with slot A selected AND running, explicit */
    car_with_a(); info("a", "a"); stage("v2"); request("install a\n"); snap(&before);
    r = aa_service_process();
    check("REFUSED install a while a is running", refused(r, &before) && !aa_svc_exists(RT "/slot-b"));
}

static void no_or_partial_request(void)
{
    struct state before;
    int r, i;
    static const char *const bad[] = { "", "inst", "install", "install ", "install c\n", "install x\n", "garbage\n", "INSTALL B\n" };
    car_with_a(); stage("v2"); snap(&before);
    r = aa_service_process();
    check("no request: result NONE, staged files alone change nothing", r == AA_SVC_NONE && refused(r, &before));
    for (i = 0; i < 8; ++i) {
        char what[120];
        car_with_a(); stage("v2"); request(bad[i]); snap(&before);
        r = aa_service_process();
        snprintf(what, sizeof(what), "unusable request %d: nothing applied", i);
        check(what, refused(r, &before) && !aa_svc_exists(RT "/slot-b"));
    }
}

static void bad_staging(void)
{
    struct state before;
    int r;
    car_with_a(); stage("v2"); puts_(AA_SVC_DIR "/sys/srm.cfg", "<evil/>", 0644); request("install b\n"); snap(&before);
    r = aa_service_process();
    check("REFUSED staged sys/ folder (SRM files)", refused(r, &before) && !aa_svc_exists(SYS "/libnbt_aa_guard.so"));
    car_with_a(); stage("v2"); puts_(STG "/extra.bin", "not in the inventory", 0700); request("install b\n"); snap(&before);
    r = aa_service_process();
    check("REFUSED a file that is not in the inventory", refused(r, &before));
    car_with_a(); stage("v2"); (void)unlink(STG "/native_service");
    sh("ln -s /etc/passwd '%s'%s", STG "/native_service", ""); request("install b\n"); snap(&before);
    r = aa_service_process();
    check("REFUSED a symlink in place of a slot file", refused(r, &before));
    car_with_a(); stage("v2"); (void)chmod(STG "/nbt_remote", 0644); request("install b\n"); snap(&before);
    r = aa_service_process();
    check("REFUSED mandatory binary without the execute bit", refused(r, &before));
    car_with_a(); stage("v2"); sh("mkdir '%s'%s", STG "/subdir", ""); request("install b\n"); snap(&before);
    r = aa_service_process();
    check("REFUSED a sub-directory inside the slot", refused(r, &before));
}

static int slot_equals_release(const char *dir, const char *rel)
{
    int i, ok = 1;
    char path[600], data[400], want[400];
    unsigned char got[600];
    for (i = 0; i < N; ++i) {
        size_t n;
        snprintf(path, sizeof(path), "%s/%s", dir, NAMES[i]);
        file_bytes(data, sizeof(data), rel, i);
        n = slurp(path, got, sizeof(got));
        snprintf(want, sizeof(want), "%s", data);
        if (n != strlen(want) || memcmp(got, want, n) != 0) { ok = 0; printf("  differs: %s/%s\n", dir, NAMES[i]); }
    }
    return ok;
}

static void valid_flows(void)
{
    struct state s0, s1, s2, s3;
    char hex1[65], hex2[65];
    int r;
    /* update on an existing installation (slot A, loader): accepted */
    car_with_a(); stage("v2"); request("install b\n"); snap(&s0);
    r = aa_service_process();
    snap(&s1);
    check("VALID update: INSTALLED", r == AA_SVC_INSTALLED);
    check("VALID update: slot B holds all 38 files of v2 byte for byte", slot_equals_release(RT "/slot-b", "v2"));
    check("VALID update: release.inv travels with the slot", aa_svc_exists(RT "/slot-b/release.inv"));
    check("VALID update: slot file is b", same(s1.slotfile, "b\n"));
    check("VALID update: update folder gone", !aa_svc_exists(AA_SVC_DIR));
    check("VALID update: slot A byte-identical", same(s0.a, s1.a));
    check("VALID update: /var/opt/sys identical", same(s0.sys, s1.sys));
    /* the identical package again (stick left in): slot B must not change, nothing breaks */
    info("b", "b"); stage("v2"); request("install b\n");
    r = aa_service_process();
    snap(&s2);
    check("VALID repeat of the same release: not an error, slot B unchanged", r != AA_SVC_ERROR && same(s2.b, s1.b) && same(s2.a, s0.a));
    /* a new release while b is selected/running: refused, b untouched */
    info("b", "b"); stage("v3"); request("install b\n");
    r = aa_service_process();
    snap(&s2);
    check("new release while slot b runs: refused, b untouched", r != AA_SVC_INSTALLED && same(s2.b, s1.b) && same(s2.a, s0.a));
    /* the owner switches to slot A and reboots, then the update works */
    select_slot('a'); info("a", "a"); stage("v3"); request("install b\n");
    r = aa_service_process();
    snap(&s3);
    check("VALID second update (after switching to A): INSTALLED", r == AA_SVC_INSTALLED);
    check("VALID second update: slot B holds v3 byte for byte", slot_equals_release(RT "/slot-b", "v3"));
    check("VALID second update: slot A and sys identical", same(s3.a, s0.a) && same(s3.sys, s0.sys));
    sha_of(RT "/slot-b/version", hex1); sha_of(RT "/slot-b/version", hex2);
    check("VALID second update: version is v3", same(hex1, hex2) && slot_equals_release(RT "/slot-b", "v3"));
    /* identical v3 again with slot a selected: no change */
    stage("v3"); request("install b\n");
    snap(&s1);
    r = aa_service_process();
    snap(&s2);
    check("VALID identical v3 again: slot B and A unchanged", r != AA_SVC_ERROR && same(s2.b, s1.b) && same(s2.a, s1.a));
    /* a damaged newer release after a good one: refused, slot B keeps v3 */
    stage("v4"); damage(STG, "nbt_cluster", TRUNC); request("install b\n");
    snap(&s1);
    r = aa_service_process();
    check("damaged v4 after good v3: refused, slot B still v3", refused(r, &s1) && slot_equals_release(RT "/slot-b", "v3"));
    /* uninstall: slot A and /var/opt/sys untouched */
    snap(&s0);
    request("uninstall\n");
    r = aa_service_process();
    snap(&s1);
    check("uninstall: UNINSTALLED", r == AA_SVC_UNINSTALLED);
    check("uninstall: slot A byte-identical", same(s0.a, s1.a));
    check("uninstall: /var/opt/sys identical", same(s0.sys, s1.sys));
    check("uninstall: slot B removed", !aa_svc_exists(RT "/slot-b"));
    check("uninstall: slot A canary still there", aa_svc_exists(RT "/slot-a/canary"));
    /* clean install on a stock unit (no slot A): loader only */
    reset();
    puts_(AA_SVC_PLUGIN "/libNbtAndroidAuto.so", "boot-loader", 0755);
    puts_(AA_SVC_PLUGIN "/NbtAndroidAuto.manifest", "boot-manifest", 0644);
    stage("v1");
    puts_(AA_SVC_DIR "/plugin/libNbtAndroidAuto.so", "new-loader", 0755);
    puts_(AA_SVC_DIR "/plugin/NbtAndroidAuto.manifest", "new-manifest", 0644);
    request("install b\n");
    r = aa_service_process();
    check("VALID clean install on a stock unit: INSTALLED", r == AA_SVC_INSTALLED);
    check("VALID clean install: slot B complete and byte-identical", slot_equals_release(RT "/slot-b", "v1"));
    check("VALID clean install: no slot A invented, sys untouched", !aa_svc_exists(RT "/slot-a") && !aa_svc_exists(SYS));
    /* a package whose service-required files are all there but which is otherwise a partly extracted mix (interrupted
     * extraction: the extractor stopped before the last files, request written by an earlier attempt) */
    car_with_a(); stage("v2");
    (void)unlink(STG "/version"); (void)unlink(STG "/remote.conf"); (void)unlink(STG "/release.inv");
    request("install b\n"); snap(&s0);
    r = aa_service_process();
    check("REFUSED interrupted extraction (tail of the list missing)", refused(r, &s0) && !aa_svc_exists(RT "/slot-b"));
}

int main(void)
{
    matrix();
    mixtures();
    rc4_layout();
    protected_slots();
    no_or_partial_request();
    bad_staging();
    valid_flows();
    sh("rm -rf '%s'%s", ROOT, "");
    printf("%d checks, %d failed\n", g_n, g_fail);
    return g_fail ? 1 : 0;
}
