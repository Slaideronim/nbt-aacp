// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Valentin Radu
/* Boot-time install/update/uninstall service shared by aa_guard.c (SRM) and aa_loader.c (normal).
 *
 * Installers never touch a slot, the plugin folder or the markers themselves. They put the new files under
 * /var/opt/hmi/data/rw/NbtAndroidAutoUpdate/{slot,plugin,rt,sys}/ and write .../request last:
 *
 *     install a\n      or      install b\n
 *     uninstall\n
 *
 * aa_service_process() applies the request before the plugin is loaded. P0 rules (Stage 1):
 *   - the staged slot must carry an intact release.inv and match it completely (see "Release inventory" below),
 *     else the whole staged package is discarded and nothing changes;
 *   - slot A, the selected slot and the running slot (/fs/ram3/nbt-aa-slot-info) are never replaced;
 *   - /var/opt/sys is never written (a staged sys/ folder is refused; uninstall leaves it alone);
 *   - the last refusal / no-op / install is recorded in /fs/ram3/nbt-aa-service-status (RAM, best effort).
 *   install: swaps the whole target slot directory (old version replaced; no old unproven/proven mark survives),
 *            swaps Plugins/NbtAndroidAuto, copies shared rt files into NbtAndroidAutoRT, global SRM files into
 *            /var/opt/sys, writes the slot file and removes the update directory. A proven/new slot then goes
 *            through the usual unproven -> 2-minute proof in the loader/guard/plugin.
 *   uninstall: removes the plugin folder, everything in NbtAndroidAutoRT except slot-a, and the update dir. It is NOT
 *            a restoration of any earlier installation and never touches slot A.
 * Return: AA_SVC_NONE (no request), AA_SVC_INSTALLED (continue starting the plugin), AA_SVC_UNINSTALLED or
 * AA_SVC_ERROR (do not load the plugin).
 */
#ifndef NBT_AA_SERVICE_H
#define NBT_AA_SERVICE_H

#include <dirent.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

#ifndef AA_SVC_DIR
#define AA_SVC_DIR "/var/opt/hmi/data/rw/NbtAndroidAutoUpdate"
#endif
#ifndef AA_SVC_REQUEST
#define AA_SVC_REQUEST AA_SVC_DIR "/request"
#endif
#ifndef AA_SVC_RT
#define AA_SVC_RT "/var/opt/hmi/data/rw/NbtAndroidAutoRT"
#endif
#ifndef AA_SVC_PLUGIN
#define AA_SVC_PLUGIN "/var/opt/hmi/data/rw/Plugins/NbtAndroidAuto"
#endif
#ifndef AA_SVC_PLUGINS_PARENT
#define AA_SVC_PLUGINS_PARENT "/var/opt/hmi/data/rw/Plugins"
#endif
#ifndef AA_SVC_SRM
#define AA_SVC_SRM "/var/opt/sys"
#endif
/* the loader's RAM file "running=<slot>\nselected=<slot>\n" (aa_loader.c info()); survives an iDrive restart, not a reboot */
/* what the service did last (refused + why, installed, no-op): RAM only, so a refusal changes nothing persistent */
#ifndef AA_SVC_STATUS
#define AA_SVC_STATUS "/fs/ram3/nbt-aa-service-status"
#endif
#ifndef AA_SVC_INFO
#define AA_SVC_INFO "/fs/ram3/nbt-aa-slot-info"
#endif
/* P0: this service never writes /var/opt/sys. A staged sys/ folder (SRM guard + srm.cfg) is refused, and uninstall
 * leaves /var/opt/sys alone. Only the SRM guard build (aa_guard.c) may define these to 1. */
#ifndef AA_SVC_ALLOW_SRM
#define AA_SVC_ALLOW_SRM 0
#endif

#define AA_SVC_NONE 0
#define AA_SVC_INSTALLED 1
#define AA_SVC_UNINSTALLED 2
#define AA_SVC_ERROR (-1)

static int aa_svc_exists(const char *path)
{
    struct stat st;
    return lstat(path, &st) == 0;
}

static int aa_svc_mkdir_p(const char *path)
{
    char buf[512];
    size_t i, n = strlen(path);
    struct stat st;
    if (n == 0 || n >= sizeof(buf)) return -1;
    memcpy(buf, path, n + 1);
    for (i = 1; i < n; ++i) {
        if (buf[i] == '/') {
            buf[i] = 0;
            if (buf[0]) (void)mkdir(buf, 0755);
            buf[i] = '/';
        }
    }
    (void)mkdir(buf, 0755);
    return stat(buf, &st) == 0 && S_ISDIR(st.st_mode) ? 0 : -1;
}

static void aa_svc_rm_rf(const char *path)
{
    struct stat st;
    if (lstat(path, &st) != 0) return;
    if (S_ISDIR(st.st_mode)) {
        DIR *d = opendir(path);
        if (d) {
            struct dirent *e;
            while ((e = readdir(d)) != 0) {
                char child[512];
                if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
                if (snprintf(child, sizeof(child), "%s/%s", path, e->d_name) >= (int)sizeof(child)) continue;
                aa_svc_rm_rf(child);
            }
            closedir(d);
        }
        (void)rmdir(path);
    } else {
        (void)unlink(path);
    }
}

/* move one file into dst atomically: rename on the same filesystem, else copy to dst.tmp + rename.
 * Never unlinks dst before a complete replacement is ready on dst's filesystem. */
static int aa_svc_move_file(const char *src, const char *dst, mode_t mode)
{
    char tmp[512];
    char buf[4096];
    int in, out;
    ssize_t n;
    int ok = 1;
    if (rename(src, dst) == 0) return 0;
    if (snprintf(tmp, sizeof(tmp), "%s.tmp", dst) >= (int)sizeof(tmp)) return -1;
    in = open(src, O_RDONLY);
    if (in < 0) return -1;
    out = open(tmp, O_WRONLY | O_CREAT | O_TRUNC, mode & 0777);
    if (out < 0) { close(in); return -1; }
    while ((n = read(in, buf, sizeof(buf))) > 0) {
        ssize_t at = 0;
        while (at < n) {
            ssize_t w = write(out, buf + at, (size_t)(n - at));
            if (w <= 0) { ok = 0; break; }
            at += w;
        }
        if (!ok) break;
    }
    if (n < 0) ok = 0;
    if (ok && fsync(out) != 0) ok = 0;
    if (close(out) != 0) ok = 0;
    close(in);
    if (ok && chmod(tmp, mode & 0777) != 0) ok = 0;
    if (ok && rename(tmp, dst) == 0) {
        (void)unlink(src);
        return 0;
    }
    (void)unlink(tmp);
    return -1;
}

/* move every entry under src into dst, merging existing directories */
static int aa_svc_move_contents(const char *src, const char *dst)
{
    int ok = 0;
    if (aa_svc_mkdir_p(dst) != 0) return -1;
    for (;;) {
        DIR *d = opendir(src);
        struct dirent *e;
        char name[256], sp[512], dp[512];
        struct stat st;
        int found = 0;
        if (!d) break;
        while ((e = readdir(d)) != 0) {
            if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
            if (snprintf(name, sizeof(name), "%s", e->d_name) >= (int)sizeof(name)) continue;
            found = 1;
            break;
        }
        closedir(d);
        if (!found) break;
        if (snprintf(sp, sizeof(sp), "%s/%s", src, name) >= (int)sizeof(sp) ||
            snprintf(dp, sizeof(dp), "%s/%s", dst, name) >= (int)sizeof(dp)) { ok = -1; break; }
        if (lstat(sp, &st) != 0) { ok = -1; break; }
        if (S_ISDIR(st.st_mode)) {
            if (aa_svc_move_contents(sp, dp) != 0) { ok = -1; break; }
        } else {
            if (aa_svc_move_file(sp, dp, st.st_mode) != 0) { ok = -1; break; }
        }
    }
    if (ok == 0) (void)rmdir(src);
    return ok;
}

/* replace whole directory dst with src, keeping dst.old only during the swap */
static int aa_svc_swap_dir(const char *src, const char *dst)
{
    char old[512];
    if (snprintf(old, sizeof(old), "%s.old", dst) >= (int)sizeof(old)) return -1;
    aa_svc_rm_rf(old);
    if (aa_svc_exists(dst)) {
        if (rename(dst, old) != 0) return -1;
    }
    if (rename(src, dst) != 0) {
        if (aa_svc_exists(old)) (void)rename(old, dst);
        return -1;
    }
    aa_svc_rm_rf(old);
    return 0;
}

static int aa_svc_valid_slot(char slot)
{
    char path[512];
    struct stat st;
    if (snprintf(path, sizeof(path), "%s/slot-%c/libNbtAndroidAutoMain.so", AA_SVC_RT, slot) >= (int)sizeof(path)) return 0;
    if (lstat(path, &st) != 0) return 0;
    if (snprintf(path, sizeof(path), "%s/slot-%c/unproven", AA_SVC_RT, slot) >= (int)sizeof(path)) return 0;
    return lstat(path, &st) != 0;
}

static char aa_svc_selected_slot(void)
{
    char buf[32], sel = 'a';
    int fd = open(AA_SVC_RT "/slot", O_RDONLY);
    if (fd >= 0) {
        int n = (int)read(fd, buf, sizeof(buf));
        int i;
        close(fd);
        for (i = 0; i < n; ++i) {
            if (buf[i] == 'b' || buf[i] == 'B') { sel = 'b'; break; }
            if (buf[i] == 'a' || buf[i] == 'A') { sel = 'a'; break; }
        }
    }
    return sel;
}

static int aa_svc_read_trimmed(const char *path, char *buf, size_t size)
{
    int fd;
    ssize_t n;
    if (!size) return 0;
    fd = open(path, O_RDONLY);
    if (fd < 0) return 0;
    n = read(fd, buf, size - 1);
    close(fd);
    if (n <= 0) return 0;
    while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r' || buf[n - 1] == ' ' || buf[n - 1] == '\t')) --n;
    buf[n] = 0;
    return n > 0;
}

/* ---------------------------------------------------------------------------------------------------------------------
 * SHA-256 (FIPS 180-4), self-contained: the loader is built without any library.
 * ------------------------------------------------------------------------------------------------------------------ */
/* The loader may import only the functions scripts/build_qnx.py LOADER_IMPORTS lists: these two are local. */
static char *aa_svc_chr(const char *s, int ch)
{
    for (; *s; ++s) if (*s == (char)ch) return (char *)s;
    return ch == 0 ? (char *)s : 0;
}

typedef struct { unsigned int h[8]; unsigned char b[64]; unsigned int n; unsigned long long len; } aa_sha;

static const unsigned int aa_sha_k[64] = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
    0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
    0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
    0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
    0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
    0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u
};
#define AA_ROR(x, n) (((x) >> (n)) | ((x) << (32 - (n))))

static void aa_sha_init(aa_sha *c)
{
    c->h[0] = 0x6a09e667u; c->h[1] = 0xbb67ae85u; c->h[2] = 0x3c6ef372u; c->h[3] = 0xa54ff53au;
    c->h[4] = 0x510e527fu; c->h[5] = 0x9b05688cu; c->h[6] = 0x1f83d9abu; c->h[7] = 0x5be0cd19u;
    c->n = 0; c->len = 0;
}

static void aa_sha_block(aa_sha *c, const unsigned char *p)
{
    unsigned int w[64], v[8], t1, t2, s0, s1;
    int i;
    for (i = 0; i < 16; ++i)
        w[i] = ((unsigned int)p[4 * i] << 24) | ((unsigned int)p[4 * i + 1] << 16) |
               ((unsigned int)p[4 * i + 2] << 8) | (unsigned int)p[4 * i + 3];
    for (i = 16; i < 64; ++i) {
        s0 = AA_ROR(w[i - 15], 7) ^ AA_ROR(w[i - 15], 18) ^ (w[i - 15] >> 3);
        s1 = AA_ROR(w[i - 2], 17) ^ AA_ROR(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    for (i = 0; i < 8; ++i) v[i] = c->h[i];
    for (i = 0; i < 64; ++i) {
        t1 = v[7] + (AA_ROR(v[4], 6) ^ AA_ROR(v[4], 11) ^ AA_ROR(v[4], 25)) + ((v[4] & v[5]) ^ (~v[4] & v[6])) +
             aa_sha_k[i] + w[i];
        t2 = (AA_ROR(v[0], 2) ^ AA_ROR(v[0], 13) ^ AA_ROR(v[0], 22)) + ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
        v[7] = v[6]; v[6] = v[5]; v[5] = v[4]; v[4] = v[3] + t1;
        v[3] = v[2]; v[2] = v[1]; v[1] = v[0]; v[0] = t1 + t2;
    }
    for (i = 0; i < 8; ++i) c->h[i] += v[i];
}

static void aa_sha_update(aa_sha *c, const unsigned char *p, size_t n)
{
    c->len += n;
    while (n > 0) {
        size_t take = 64 - c->n;
        if (take > n) take = n;
        memcpy(c->b + c->n, p, take);
        c->n += (unsigned int)take; p += take; n -= take;
        if (c->n == 64) { aa_sha_block(c, c->b); c->n = 0; }
    }
}

static void aa_sha_hex(aa_sha *c, char hex[65])
{
    static const char digits[] = "0123456789abcdef";
    unsigned long long bits = c->len * 8ull;
    unsigned char pad[72];
    size_t padn = (c->n < 56 ? 56 : 120) - c->n;
    int i;
    for (i = 0; i < (int)sizeof(pad); ++i) pad[i] = 0;
    pad[0] = 0x80;
    for (i = 0; i < 8; ++i) pad[padn + (size_t)i] = (unsigned char)(bits >> (56 - 8 * i));
    aa_sha_update(c, pad, padn + 8);
    for (i = 0; i < 32; ++i) {
        unsigned char byte = (unsigned char)(c->h[i / 4] >> (24 - 8 * (i % 4)));
        hex[2 * i] = digits[byte >> 4];
        hex[2 * i + 1] = digits[byte & 15];
    }
    hex[64] = 0;
}

static int aa_svc_sha_file(const char *path, char hex[65], unsigned long long *size)
{
    unsigned char buf[4096];
    aa_sha c;
    ssize_t n;
    int fd = open(path, O_RDONLY);
    if (fd < 0) return 0;
    aa_sha_init(&c);
    *size = 0;
    while ((n = read(fd, buf, sizeof(buf))) > 0) { aa_sha_update(&c, buf, (size_t)n); *size += (unsigned long long)n; }
    close(fd);
    if (n < 0) return 0;
    aa_sha_hex(&c, hex);
    return 1;
}

/* ---------------------------------------------------------------------------------------------------------------------
 * Release inventory: <slot>/release.inv, written by the installer (installer/usb_inventory.py build_inventory()):
 *     NBT-AACP-INV 1
 *     version <version text>
 *     file <name> <size> <sha256 lowercase hex> <x|n>        (x = executable)     one line per slot file
 *     inv-sha256 <sha256 of every byte above this line>                              last line
 * A slot (staged or installed) that this service built is only accepted when the inventory is there, intact and
 * every listed file matches it. It protects against an incomplete or damaged extraction, a package mixed from two
 * releases and a stale leftover; it is not a signature (anyone who can write the folder can write a matching inventory).
 * ------------------------------------------------------------------------------------------------------------------ */
#define AA_INV_NAME "release.inv"
#define AA_INV_MAX 16384

/* every executable and library the slot needs. A USB extraction cut short by a reboot must not replace a working
 * slot; the five files missing on the car (2026-12-30: nbt_remote, nbt_knob, nbt_cluster, nbt_hwvideo,
 * decode_runner) were not caught because only the main library was checked. Mirrored by
 * installer/usb_inventory.py MANDATORY_SLOT_BINARIES; installer/test_usb_release.py fails when they differ. */
static const char *const aa_svc_need[] = {
    "libNbtAndroidAutoMain.so", "boot.sh",
    "native_service", "oneplus_native",
    "nbt_knob", "nbt_hwvideo", "nbt_cluster", "decode_runner",
    "accessory_window", "fifo_http",
    "nbt_decoder", "nbt_carplay",
    "nbt_wifi", "nbt_btlink", "nbt_iapgate",
    "nbt_remote", "nbt_keygen", "nbt_reset",
    "dropbear", "sftp-server",
    "nbt_hmi_peek",
    "libnbt_a2i_shim.so",
    0
};
/* the rest of the 38 slot files (installer/usb_inventory.py SLOT_FILES): resources, certificates, scripts, licences */
static const char *const aa_svc_rest[] = {
    "cert.pem", "key.pem", "ca.pem",
    "restart.sh", "web-server.sh", "gpu-watch.sh", "a2i-shim.sh",
    "NbtAndroidAuto.xml", "NbtAndroidAuto_ALL_Texts.zip", "NbtAndroidAuto_ALL_Images.zip",
    "nbt_notice.font", "dropbear.LICENSE", "sftp-server.LICENCE",
    "libnbt_aa_hook.so", "remote.conf", "version",
    0
};
#define AA_SVC_NNEED 22
#define AA_SVC_NALL 38

static const char *aa_svc_why = "";
static char aa_svc_why_buf[160];

static int aa_svc_fail(const char *what, const char *name)
{
    snprintf(aa_svc_why_buf, sizeof(aa_svc_why_buf), "%s %s", what, name ? name : "");
    aa_svc_why = aa_svc_why_buf;
    return 0;
}

static const char *aa_svc_all_name(int i)
{
    return i < AA_SVC_NNEED ? aa_svc_need[i] : aa_svc_rest[i - AA_SVC_NNEED];
}

static int aa_svc_all_index(const char *name)
{
    int i;
    for (i = 0; i < AA_SVC_NALL; ++i)
        if (strcmp(aa_svc_all_name(i), name) == 0) return i;
    return -1;
}

static char aa_inv_buf[AA_INV_MAX];

static int aa_svc_is_hex64(const char *s)
{
    int i;
    for (i = 0; i < 64; ++i)
        if (!((s[i] >= '0' && s[i] <= '9') || (s[i] >= 'a' && s[i] <= 'f'))) return 0;
    return s[64] == 0;
}

static int aa_svc_name_ok(const char *n)
{
    size_t i, len = strlen(n);
    if (len == 0 || len > 63 || n[0] == '.') return 0;
    for (i = 0; i < len; ++i) {
        char ch = n[i];
        if (!((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9') ||
              ch == '.' || ch == '_' || ch == '-')) return 0;
    }
    return strcmp(n, AA_INV_NAME) != 0;
}

/* split a line (copied into `line`) on single spaces; more than `max` tokens returns max + 1 */
static int aa_svc_split(char *line, char **tok, int max)
{
    int n = 0;
    char *p = line;
    for (;;) {
        if (n == max) return max + 1;
        tok[n++] = p;
        p = aa_svc_chr(p, ' ');
        if (!p) return n;
        *p++ = 0;
    }
}

static int aa_svc_inv_lists(const char *name)
{
    char needle[96];
    if (snprintf(needle, sizeof(needle), "\nfile %s ", name) >= (int)sizeof(needle)) return 0;
    return strstr(aa_inv_buf, needle) != 0;
}

/* `strict`: the folder is a staged package: anything not in the inventory that is executable, an ELF or not a regular
 * file is refused (no stray binary from another release). An installed slot also holds runtime files, so not there. */
static int aa_svc_inv_verify(const char *dir, int strict)
{
    char path[512], line[320], hex[65], ver[128], slotver[128];
    unsigned long long mask = 0, want = (1ull << AA_SVC_NALL) - 1;
    size_t len = 0, pos, digest_at = 0;
    int fd, lineno = 0, have_digest = 0, i;
    ssize_t n;
    aa_sha c;
    struct stat st;

    if (snprintf(path, sizeof(path), "%s/" AA_INV_NAME, dir) >= (int)sizeof(path)) return aa_svc_fail("path", "");
    fd = open(path, O_RDONLY);
    if (fd < 0) return aa_svc_fail("missing", AA_INV_NAME);
    while (len < sizeof(aa_inv_buf) - 1 && (n = read(fd, aa_inv_buf + len, sizeof(aa_inv_buf) - 1 - len)) > 0)
        len += (size_t)n;
    close(fd);
    if (len == 0 || len >= sizeof(aa_inv_buf) - 1) return aa_svc_fail("unusable", AA_INV_NAME);
    aa_inv_buf[len] = 0;
    if (strlen(aa_inv_buf) != len || aa_inv_buf[len - 1] != '\n') return aa_svc_fail("malformed", AA_INV_NAME);

    /* pass 1: the self digest on the last line */
    for (pos = 0; pos < len;) {
        char *nl = aa_svc_chr(aa_inv_buf + pos, '\n');
        size_t ll = (size_t)(nl - (aa_inv_buf + pos));
        if (strncmp(aa_inv_buf + pos, "inv-sha256 ", 11) == 0) {
            if (have_digest || ll != 11 + 64 || pos + ll + 1 != len) return aa_svc_fail("malformed digest line", AA_INV_NAME);
            have_digest = 1; digest_at = pos;
        }
        pos += ll + 1;
    }
    if (!have_digest) return aa_svc_fail("no digest in", AA_INV_NAME);
    aa_sha_init(&c);
    aa_sha_update(&c, (const unsigned char *)aa_inv_buf, digest_at);
    aa_sha_hex(&c, hex);
    if (strncmp(hex, aa_inv_buf + digest_at + 11, 64) != 0) return aa_svc_fail("digest mismatch", AA_INV_NAME);

    /* pass 2: header, then one line per file */
    ver[0] = 0;
    for (pos = 0; pos < digest_at; ++lineno) {
        char *tok[8], *nl = aa_svc_chr(aa_inv_buf + pos, '\n');
        size_t ll = (size_t)(nl - (aa_inv_buf + pos));
        unsigned long long size = 0;
        int nt, idx;
        char *e;
        if (ll >= sizeof(line)) return aa_svc_fail("line too long in", AA_INV_NAME);
        memcpy(line, aa_inv_buf + pos, ll); line[ll] = 0;
        pos += ll + 1;
        if (lineno == 0) {
            if (strcmp(line, "NBT-AACP-INV 1") != 0) return aa_svc_fail("unknown format", AA_INV_NAME);
            continue;
        }
        if (lineno == 1) {
            if (strncmp(line, "version ", 8) != 0 || ll < 9 || ll - 8 >= sizeof(ver)) return aa_svc_fail("no version in", AA_INV_NAME);
            memcpy(ver, line + 8, ll - 8 + 1);
            continue;
        }
        nt = aa_svc_split(line, tok, 6);
        if (nt != 5 || strcmp(tok[0], "file") != 0) return aa_svc_fail("bad line in", AA_INV_NAME);
        if (!aa_svc_name_ok(tok[1])) return aa_svc_fail("bad name", tok[1]);
        if (!aa_svc_is_hex64(tok[3])) return aa_svc_fail("bad digest of", tok[1]);
        if (!(tok[4][0] == 'x' || tok[4][0] == 'n') || tok[4][1]) return aa_svc_fail("bad flag of", tok[1]);
        if (tok[2][0] < '0' || tok[2][0] > '9') return aa_svc_fail("bad size of", tok[1]);
        size = 0;
        for (e = tok[2]; *e; ++e) {
            if (*e < '0' || *e > '9' || size > 0x0fffffffffffffffull / 10) return aa_svc_fail("bad size of", tok[1]);
            size = size * 10 + (unsigned long long)(*e - '0');
        }
        idx = aa_svc_all_index(tok[1]);
        if (idx >= 0) {
            if (mask & (1ull << idx)) return aa_svc_fail("listed twice", tok[1]);
            mask |= 1ull << idx;
            if (idx < AA_SVC_NNEED && tok[4][0] != 'x') return aa_svc_fail("binary not flagged executable", tok[1]);
        }
        if (snprintf(path, sizeof(path), "%s/%s", dir, tok[1]) >= (int)sizeof(path)) return aa_svc_fail("path", tok[1]);
        if (lstat(path, &st) != 0 || !S_ISREG(st.st_mode)) return aa_svc_fail("missing", tok[1]);
        if (size == 0 || st.st_size <= 0) return aa_svc_fail("empty", tok[1]);
        if ((unsigned long long)st.st_size != size) return aa_svc_fail("size differs", tok[1]);
        if (tok[4][0] == 'x' && !(st.st_mode & S_IXUSR)) return aa_svc_fail("not executable", tok[1]);
        {
            unsigned long long got = 0;
            char fh[65];
            if (!aa_svc_sha_file(path, fh, &got) || got != size) return aa_svc_fail("unreadable", tok[1]);
            if (strcmp(fh, tok[3]) != 0) return aa_svc_fail("digest differs", tok[1]);
        }
    }
    if (lineno < 2 || !ver[0]) return aa_svc_fail("no version in", AA_INV_NAME);
    if (mask != want) {
        for (i = 0; i < AA_SVC_NALL; ++i)
            if (!(mask & (1ull << i))) return aa_svc_fail("inventory lacks", aa_svc_all_name(i));
    }
    /* no mixing of releases: the version file says the release the inventory describes */
    if (snprintf(path, sizeof(path), "%s/version", dir) >= (int)sizeof(path) ||
        !aa_svc_read_trimmed(path, slotver, sizeof(slotver)) || strcmp(slotver, ver) != 0)
        return aa_svc_fail("version differs from inventory:", "version");

    if (strict) {
        DIR *d = opendir(dir);
        struct dirent *e;
        if (!d) return aa_svc_fail("unreadable folder", "");
        while ((e = readdir(d)) != 0) {
            unsigned char magic[4];
            int f;
            if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..") || !strcmp(e->d_name, AA_INV_NAME)) continue;
            if (aa_svc_inv_lists(e->d_name)) continue;
            if (snprintf(path, sizeof(path), "%s/%s", dir, e->d_name) >= (int)sizeof(path) || lstat(path, &st) != 0 ||
                !S_ISREG(st.st_mode) || (st.st_mode & 0111)) {
                aa_svc_fail("unlisted entry", e->d_name);
                closedir(d);
                return 0;
            }
            f = open(path, O_RDONLY);
            if (f >= 0) {
                ssize_t r = read(f, magic, 4);
                close(f);
                if (r == 4 && magic[0] == 0x7f && magic[1] == 'E' && magic[2] == 'L' && magic[3] == 'F') {
                    aa_svc_fail("unlisted ELF", e->d_name);
                    closedir(d);
                    return 0;
                }
            }
        }
        closedir(d);
    }
    return 1;
}

/* a staged package: the inventory verified, the staged loader (if any) plausible, and no SRM content (P0) */
static int aa_svc_staging_complete(void)
{
    struct stat st;
    static const char *const plug[] = { "libNbtAndroidAuto.so", "NbtAndroidAuto.manifest", 0 };
    const char *const *f;
    char path[512];
    if (!AA_SVC_ALLOW_SRM && aa_svc_exists(AA_SVC_DIR "/sys")) return aa_svc_fail("staged sys/ (SRM) not allowed", "");
    if (!aa_svc_inv_verify(AA_SVC_DIR "/slot", 1)) return 0;
    if (aa_svc_exists(AA_SVC_DIR "/plugin")) {
        for (f = plug; *f; ++f) {
            if (snprintf(path, sizeof(path), AA_SVC_DIR "/plugin/%s", *f) >= (int)sizeof(path) ||
                lstat(path, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size == 0)
                return aa_svc_fail("staged plugin file missing or empty:", *f);
        }
    }
    return 1;
}

/* an installed slot: built by this service's inventory and still matching it */
static int aa_svc_slot_complete(char slot)
{
    char dir[512];
    if (snprintf(dir, sizeof(dir), "%s/slot-%c", AA_SVC_RT, slot) >= (int)sizeof(dir)) return 0;
    return aa_svc_inv_verify(dir, 0);
}

/* "activated": written into the slot as the very last step of a finished install (after the slot file). */
static int aa_svc_slot_activated(char slot)
{
    char path[512];
    if (snprintf(path, sizeof(path), "%s/slot-%c/activated", AA_SVC_RT, slot) >= (int)sizeof(path)) return 0;
    return aa_svc_exists(path);
}

/* Guard against BMW SWIP automatically re-extracting UPD12345.BIN from a USB stick left plugged in:
 *  - If target_slot (or either slot for `auto`) is `unproven` for the exact same staged `version` AND is complete,
 *    refuse to overwrite it so the unproven guard stays intact instead of looping the stability check forever.
 *  - If the target slot (explicit slot) or the selected slot (`auto`) is selected, valid, complete and has the exact
 *    same `version` (and we are not upgrading from non-SRM to SRM), skip the redundant re-installation: a package that
 *    is extracted again on every start is a no-op, it neither restarts the proof nor ping-pongs between slots.
 *  An installed slot with the same version text that is NOT complete (missing binaries, e.g. the 2026-12-30 slot B)
 *  is never a reason to skip: the staged package repairs it.
 * Returns 1 if the staged update should be discarded without installing. */
static int aa_svc_skip_redundant_install(char target_slot, int is_auto)
{
    char staged_ver[128], slot_ver[128], path[512];
    int srm_upgrade;
    if (!aa_svc_read_trimmed(AA_SVC_DIR "/slot/version", staged_ver, sizeof(staged_ver))) return 0;
    srm_upgrade = aa_svc_exists(AA_SVC_DIR "/sys/srm.cfg") && !aa_svc_exists(AA_SVC_SRM "/srm.cfg");
    if (srm_upgrade) return 0;

    /* Never wipe an unproven mark for the exact same failing version. */
    {
        char slots[2];
        int i, nslots = 1;
        slots[0] = target_slot;
        if (is_auto) { slots[1] = target_slot == 'a' ? 'b' : 'a'; nslots = 2; }
        for (i = 0; i < nslots; ++i) {
            char s = slots[i];
            if (snprintf(path, sizeof(path), "%s/slot-%c/unproven", AA_SVC_RT, s) < (int)sizeof(path) &&
                aa_svc_exists(path) &&
                aa_svc_slot_complete(s) &&
                snprintf(path, sizeof(path), "%s/slot-%c/version", AA_SVC_RT, s) < (int)sizeof(path) &&
                aa_svc_read_trimmed(path, slot_ver, sizeof(slot_ver)) &&
                strcmp(slot_ver, staged_ver) == 0) {
                return 1;
            }
        }
    }

    /* The same version is already installed, valid and complete: nothing to do. `auto` looks at the selected slot;
     * an explicit slot must also carry the mark of a finished activation (written last by aa_svc_do_install), so an
     * activation cut off after the slot swap is completed by the next extraction, while a slot the user has since
     * switched away from (About page, recovery) is not selected again by a package left in the USB port. */
    {
        char s = is_auto ? aa_svc_selected_slot() : target_slot;
        if ((is_auto ? 1 : aa_svc_slot_activated(s)) && aa_svc_valid_slot(s) && aa_svc_slot_complete(s) &&
            snprintf(path, sizeof(path), "%s/slot-%c/version", AA_SVC_RT, s) < (int)sizeof(path) &&
            aa_svc_read_trimmed(path, slot_ver, sizeof(slot_ver)) &&
            strcmp(slot_ver, staged_ver) == 0) {
            return 1;
        }
    }
    return 0;
}

/* the slot the loader/guard would not start now: the other of the valid selected/fallback slot */
static char aa_svc_auto_slot(void)
{
    char sel = aa_svc_selected_slot(), other, run = 0;
    other = sel == 'a' ? 'b' : 'a';
    if (aa_svc_valid_slot(sel)) run = sel;
    else if (aa_svc_valid_slot(other)) run = other;
    if (!run) return sel;
    return run == 'a' ? 'b' : 'a';
}

static int aa_svc_write_text(const char *path, const char *text)
{
    char tmp[512];
    size_t len = strlen(text), at = 0;
    int fd, ok = 1;
    if (snprintf(tmp, sizeof(tmp), "%s.tmp", path) >= (int)sizeof(tmp)) return -1;
    fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) return -1;
    while (at < len) {
        ssize_t n = write(fd, text + at, len - at);
        if (n <= 0) { ok = 0; break; }
        at += (size_t)n;
    }
    if (ok && fsync(fd) != 0) ok = 0;
    if (close(fd) != 0) ok = 0;
    if (!ok || rename(tmp, path) != 0) { (void)unlink(tmp); return -1; }
    return 0;
}

static void aa_svc_status(const char *what, const char *detail)
{
    char text[256];
    snprintf(text, sizeof(text), "%s %s\n", what, detail ? detail : "");
    (void)aa_svc_write_text(AA_SVC_STATUS, text);
}

/* the staged package is verified (aa_svc_staging_complete) before this runs */
static int aa_svc_do_install(char slot)
{
    char src[512], dst[512], slottext[3];
    int err = 0;
    if (aa_svc_mkdir_p(AA_SVC_RT) != 0) {
        (void)unlink(AA_SVC_REQUEST);
        return AA_SVC_ERROR;
    }
    if (snprintf(src, sizeof(src), "%s/slot", AA_SVC_DIR) < (int)sizeof(src) && aa_svc_exists(src)) {
        if (snprintf(dst, sizeof(dst), "%s/slot-%c", AA_SVC_RT, slot) >= (int)sizeof(dst) ||
            aa_svc_swap_dir(src, dst) != 0) err = 1;
    }
    if (!err && snprintf(src, sizeof(src), "%s/plugin", AA_SVC_DIR) < (int)sizeof(src) && aa_svc_exists(src)) {
        if (aa_svc_mkdir_p(AA_SVC_PLUGINS_PARENT) != 0 || aa_svc_swap_dir(src, AA_SVC_PLUGIN) != 0)
            err = 1;
    }
    if (!err && snprintf(src, sizeof(src), "%s/rt", AA_SVC_DIR) < (int)sizeof(src) && aa_svc_exists(src)) {
        if (aa_svc_move_contents(src, AA_SVC_RT) != 0) err = 1;
    }
    if (!err && snprintf(src, sizeof(src), "%s/sys", AA_SVC_DIR) < (int)sizeof(src) && aa_svc_exists(src)) {
        if (aa_svc_mkdir_p(AA_SVC_SRM) != 0) {
            err = 1;
        } else {
            /* Always place the guard before srm.cfg so srm.cfg never points at a missing preload library. */
            char gs[512], gd[512];
            struct stat gst;
            if (snprintf(gs, sizeof(gs), "%s/libnbt_aa_guard.so", src) < (int)sizeof(gs) &&
                snprintf(gd, sizeof(gd), "%s/libnbt_aa_guard.so", AA_SVC_SRM) < (int)sizeof(gd) &&
                lstat(gs, &gst) == 0 && !S_ISDIR(gst.st_mode)) {
                if (aa_svc_move_file(gs, gd, gst.st_mode) != 0) err = 1;
            }
            if (!err && aa_svc_move_contents(src, AA_SVC_SRM) != 0) err = 1;
            if (!err) (void)unlink(AA_SVC_SRM "/libnbt_aa_hook.so");   /* legacy global hook; now in the slot */
        }
    }
    if (err) {
        (void)unlink(AA_SVC_REQUEST);
        return AA_SVC_ERROR;
    }
    (void)unlink(AA_SVC_RT "/disabled");
    (void)unlink(AA_SVC_RT "/gateway");
    if (!aa_svc_exists(AA_SVC_RT "/vid.dpi")) (void)aa_svc_write_text(AA_SVC_RT "/vid.dpi", "100\n");
    slottext[0] = slot; slottext[1] = '\n'; slottext[2] = 0;
    if (aa_svc_write_text(AA_SVC_RT "/slot", slottext) != 0) {
        (void)unlink(AA_SVC_REQUEST);
        return AA_SVC_ERROR;
    }
    {
        char mark[512];
        if (snprintf(mark, sizeof(mark), "%s/slot-%c/activated", AA_SVC_RT, slot) < (int)sizeof(mark))
            (void)aa_svc_write_text(mark, "1\n");
    }
    aa_svc_rm_rf(AA_SVC_DIR);
    {
        char d[8];
        snprintf(d, sizeof(d), "slot-%c", slot);
        aa_svc_status("installed", d);
    }
    sync();
    return AA_SVC_INSTALLED;
}

/* the slot the service is not allowed to replace: slot A is the protected original (P0), the selected slot is the one
 * iDrive starts, the running slot is the one whose programs may still be executing (running != selected is possible:
 * a fallback start, or the slot file changed after the start). Only a slot folder that exists is protected: on a stock
 * unit nothing is there to protect. Returns the reason, or 0 when the install may go ahead. */
static char aa_svc_running_slot(void)
{
    char buf[64];
    char *p;
    if (!aa_svc_read_trimmed(AA_SVC_INFO, buf, sizeof(buf))) return 0;
    p = strstr(buf, "running=");
    if (p && (p[8] == 'a' || p[8] == 'b') && (p[9] == '\n' || p[9] == 0 || p[9] == '\r')) return p[8];
    return 0;
}

static const char *aa_svc_protected(char target)
{
    char dir[512];
    if (snprintf(dir, sizeof(dir), "%s/slot-%c", AA_SVC_RT, target) >= (int)sizeof(dir)) return "path";
    if (!aa_svc_exists(dir)) return 0;
    if (target == 'a') return "slot A is protected";
    if (aa_svc_selected_slot() == target) return "target slot is selected";
    if (aa_svc_running_slot() == target) return "target slot is running";
    return 0;
}

/* uninstall: removes what this package added. It is NOT a restoration of the original (v174) installation and never
 * touches slot A (NbtAndroidAutoRT/slot-a) or /var/opt/sys (the SRM files of an earlier package stay). */
static int aa_svc_do_uninstall(void)
{
    int round;
#if AA_SVC_ALLOW_SRM
    char cfg[4096];
    if (aa_svc_read_trimmed(AA_SVC_SRM "/srm.cfg", cfg, sizeof(cfg)) && strstr(cfg, "libnbt_aa_guard.so"))
        (void)unlink(AA_SVC_SRM "/srm.cfg");
    if (!aa_svc_exists(AA_SVC_SRM "/srm.cfg"))
        (void)unlink(AA_SVC_SRM "/libnbt_aa_guard.so");
    (void)unlink(AA_SVC_SRM "/libnbt_aa_hook.so");
#endif
    aa_svc_rm_rf(AA_SVC_PLUGIN);
    for (round = 0; round < 512; ++round) {      /* everything in RT except slot-a */
        DIR *d = opendir(AA_SVC_RT);
        struct dirent *e;
        char path[512];
        int found = 0;
        if (!d) break;
        while ((e = readdir(d)) != 0) {
            if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..") || !strcmp(e->d_name, "slot-a")) continue;
            if (snprintf(path, sizeof(path), "%s/%s", AA_SVC_RT, e->d_name) >= (int)sizeof(path)) continue;
            aa_svc_rm_rf(path);
            if (aa_svc_exists(path)) continue;
            found = 1;
            break;
        }
        closedir(d);
        if (!found) break;
    }
    (void)rmdir(AA_SVC_RT);                       /* succeeds only when slot-a is not there */
    aa_svc_rm_rf(AA_SVC_DIR);
    sync();
    return AA_SVC_UNINSTALLED;
}

static int aa_service_process(void)
{
    char buf[64];
    int fd, n;
    fd = open(AA_SVC_REQUEST, O_RDONLY);
    if (fd < 0) return AA_SVC_NONE;
    n = (int)read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (n <= 0) return AA_SVC_NONE;
    buf[n] = 0;
    if (strncmp(buf, "uninstall", 9) == 0) return aa_svc_do_uninstall();
    if (strncmp(buf, "install ", 8) == 0) {
        char target = 0;
        int is_auto = 0;
        const char *why;
        if (strncmp(buf + 8, "auto", 4) == 0) { target = aa_svc_auto_slot(); is_auto = 1; }
        else if (buf[8] == 'a' || buf[8] == 'b') { target = buf[8]; }
        if (target) {
            /* 1. the staged package must be complete, intact and of one release: otherwise it is discarded as a
             *    whole (leftovers must not be completed by a later, partly extracted package into a mixture) */
            if (!aa_svc_staging_complete()) {
                aa_svc_rm_rf(AA_SVC_DIR);
                aa_svc_status("refused: staged package not acceptable:", aa_svc_why);
                return AA_SVC_NONE;
            }
            /* 2. a package extracted again with the same version on every start is a no-op */
            if (aa_svc_skip_redundant_install(target, is_auto)) {
                aa_svc_rm_rf(AA_SVC_DIR);
                aa_svc_status("no-op: same version already installed", "");
                sync();
                return AA_SVC_NONE;
            }
            /* 3. slot A, the selected slot and the running slot are never replaced */
            why = aa_svc_protected(target);
            if (why) {
                aa_svc_rm_rf(AA_SVC_DIR);
                aa_svc_status("refused:", why);
                sync();
                return AA_SVC_NONE;
            }
            return aa_svc_do_install(target);
        }
    }
    return AA_SVC_NONE;
}

#endif
