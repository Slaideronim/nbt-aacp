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
 * aa_service_process() applies the request before the plugin is loaded:
 *   install: swaps the whole target slot directory (old version replaced; no old unproven/proven mark survives),
 *            swaps Plugins/NbtAndroidAuto, copies shared rt files into NbtAndroidAutoRT, global SRM files into
 *            /var/opt/sys, writes the slot file and removes the update directory. A proven/new slot then goes
 *            through the usual unproven -> 2-minute proof in the loader/guard/plugin.
 *   uninstall: removes our srm.cfg first, then the guard/hook, the plugin folder, NbtAndroidAutoRT and the update dir.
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

/* every executable and library the slot needs: a USB extraction cut short by a reboot must not
 * replace a working slot. The five files missing on the car (2026-12-30: nbt_remote, nbt_knob,
 * nbt_cluster, nbt_hwvideo, decode_runner) were not caught because only the main library was
 * checked. Now: all slot executables, libraries, the boot script and the main HMI library. Non-zero
 * size guards against truncated files. Resources (XML, zip, pem, font) are not checked here: a
 * missing resource degrades a feature, a missing binary breaks the slot.
 * This list is mirrored by installer/nbt_aa_installer.py MANDATORY_SLOT_BINARIES and
 * installer/usb_inventory.py; installer/test_usb_release.py fails when they differ. */
static int aa_svc_dir_complete(const char *dir)
{
    static const char *const need[] = {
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
    char path[512];
    const char *const *f;
    struct stat st;
    for (f = need; *f; ++f) {
        if (snprintf(path, sizeof(path), "%s/%s", dir, *f) >= (int)sizeof(path))
            return 0;
        if (stat(path, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size == 0)
            return 0;
    }
    return 1;
}

static int aa_svc_staging_complete(void)
{
    return aa_svc_dir_complete(AA_SVC_DIR "/slot");
}

static int aa_svc_slot_complete(char slot)
{
    char dir[512];
    if (snprintf(dir, sizeof(dir), "%s/slot-%c", AA_SVC_RT, slot) >= (int)sizeof(dir)) return 0;
    return aa_svc_dir_complete(dir);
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

static int aa_svc_do_install(char slot)
{
    char src[512], dst[512], slottext[3];
    int err = 0;
    if (!aa_svc_staging_complete()) {
        /* an incomplete package is discarded as a whole: leftovers must not be completed by a later, partly
         * extracted package into a mixture of two versions */
        aa_svc_rm_rf(AA_SVC_DIR);
        return AA_SVC_NONE;
    }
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
    sync();
    return AA_SVC_INSTALLED;
}

static int aa_svc_do_uninstall(void)
{
    char cfg[4096];
    /* A srm.cfg without our guard is somebody else's: HU Tool's opens SSH on port 31 (discussion 294). */
    if (aa_svc_read_trimmed(AA_SVC_SRM "/srm.cfg", cfg, sizeof(cfg)) && strstr(cfg, "libnbt_aa_guard.so"))
        (void)unlink(AA_SVC_SRM "/srm.cfg");
    /* Never delete the guard while srm.cfg is still present (ldqnx fatal preload error on next boot). */
    if (!aa_svc_exists(AA_SVC_SRM "/srm.cfg"))
        (void)unlink(AA_SVC_SRM "/libnbt_aa_guard.so");
    (void)unlink(AA_SVC_SRM "/libnbt_aa_hook.so");
    aa_svc_rm_rf(AA_SVC_PLUGIN);
    aa_svc_rm_rf(AA_SVC_RT);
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
        if (strncmp(buf + 8, "auto", 4) == 0) { target = aa_svc_auto_slot(); is_auto = 1; }
        else if (buf[8] == 'a' || buf[8] == 'b') { target = buf[8]; }
        if (target) {
            if (aa_svc_skip_redundant_install(target, is_auto)) {
                aa_svc_rm_rf(AA_SVC_DIR);
                sync();
                return AA_SVC_NONE;
            }
            return aa_svc_do_install(target);
        }
    }
    return AA_SVC_NONE;
}

#endif
