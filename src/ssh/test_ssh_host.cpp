/* test_ssh_host.cpp - host test for SSH credential display and remote.conf reading (settings.hpp)
 * Build: g++ -std=c++11 -Wall -Wextra -I src/idrive src/ssh/test_ssh_host.cpp -o /tmp/test_ssh_host
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) 2026 Valentin Radu / fork: BMW F15 feature/nbt-f15-stability
 */
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <sys/stat.h>
#include <unistd.h>

static int failed = 0;
static int passed = 0;
#define REQUIRE(cond, msg) do { if (!(cond)) { fprintf(stderr, "FAIL: %s\n", msg); ++failed; } else { fprintf(stdout, "PASS: %s\n", msg); ++passed; } } while (0)

#include "settings.hpp"

static char g_tmpdir[256];

static void mkdir_p(const char* path) {
    char tmp[400]; snprintf(tmp, sizeof(tmp), "%s", path);
    for (char* p = tmp + 1; *p; ++p) {
        if (*p == '/') { *p = '\0'; mkdir(tmp, 0755); *p = '/'; }
    }
    mkdir(tmp, 0755);
}

static void writeConf(const char* content) {
    char dir[400], confpath[400], slotpath[400];
    FILE* f;
    snprintf(dir, sizeof(dir), "%s%sslot-a", g_tmpdir, settings::kPkgDir);
    mkdir(dir, 0755);
    snprintf(slotpath, sizeof(slotpath), "%s%sslot", g_tmpdir, settings::kPkgDir);
    f = fopen(slotpath, "w");
    if (f) { fputs("a\n", f); fclose(f); }
    snprintf(confpath, sizeof(confpath), "%s/remote.conf", dir);
    f = fopen(confpath, "w");
    if (f) { fputs(content, f); fclose(f); }
}

static void setup() {
    snprintf(g_tmpdir, sizeof(g_tmpdir), "/tmp/test_ssh_host_XXXXXX");
    if (!mkdtemp(g_tmpdir)) { perror("mkdtemp"); exit(1); }
    settings::g_top = g_tmpdir;
    char rtdir[400]; snprintf(rtdir, sizeof(rtdir), "%s%s", g_tmpdir, settings::kPkgDir);
    mkdir_p(rtdir);
}

static void cleanup() {
    char cmd[300]; snprintf(cmd, sizeof(cmd), "rm -rf %s", g_tmpdir);
    system(cmd);
}

int main() {
    setup();

    /* --- remoteConfPassword (no file = empty) --- */
    char rb[128]; settings::remoteConfPassword(rb, sizeof(rb));
    REQUIRE(rb[0] == '\0', "remoteConfPassword empty when no remote.conf");

    /* --- remoteConfPassword reads existing file --- */
    writeConf("bind=0.0.0.0\nport=8000\nuser=admin\npassword=ownerSecret42\n");
    settings::remoteConfPassword(rb, sizeof(rb));
    REQUIRE(strcmp(rb, "ownerSecret42") == 0, "remoteConfPassword reads password from remote.conf");

    /* --- remoteConfPassword with no password= line --- */
    writeConf("bind=0.0.0.0\nport=8000\nuser=admin\n");
    settings::remoteConfPassword(rb, sizeof(rb));
    REQUIRE(rb[0] == '\0', "remoteConfPassword empty when no password= line");

    /* --- wifiApField --- */
    const char* aptext = "ssid TestNet\npassphrase secret123\nchannel 6\nbssid aa:bb:cc:dd:ee:ff\nname RTL8812BU\n";
    char field[64];
    settings::wifiApField(aptext, "ssid", field, sizeof(field));
    REQUIRE(strcmp(field, "TestNet") == 0, "wifiApField parses ssid");
    settings::wifiApField(aptext, "passphrase", field, sizeof(field));
    REQUIRE(strcmp(field, "secret123") == 0, "wifiApField parses passphrase");
    settings::wifiApField(aptext, "name", field, sizeof(field));
    REQUIRE(strcmp(field, "RTL8812BU") == 0, "wifiApField parses name");
    settings::wifiApField(aptext, "missing", field, sizeof(field));
    REQUIRE(field[0] == '\0', "wifiApField returns empty for missing key");

    /* --- wifiApInfo (no file = not found) --- */
    char adapter[64], ssid[64], password[128];
    bool active = true;
    bool found = settings::wifiApInfo(adapter, ssid, password, &active);
    REQUIRE(!found, "wifiApInfo returns false when no wifi-ap file");
    REQUIRE(!active, "wifiApInfo sets active=false when no file");

    /* write mock WIFI_AP_FILE (RAM) and check active flag */
    char wifipath[400]; snprintf(wifipath, sizeof(wifipath), "%s%s", g_tmpdir, settings::kWifiApFile);
    char wifidir[400]; snprintf(wifidir, sizeof(wifidir), "%s/fs/ram3", g_tmpdir);
    mkdir_p(wifidir);
    FILE* wf = fopen(wifipath, "w");
    if (wf) { fputs("ssid BMW-X5-TEST\npassphrase wifipass99\nchannel 36\nbssid 11:22:33:44:55:66\nname RTL8812BU\n", wf); fclose(wf); }
    found = settings::wifiApInfo(adapter, ssid, password, &active);
    REQUIRE(found, "wifiApInfo returns true when RAM file exists");
    REQUIRE(active, "wifiApInfo sets active=true for RAM file");
    REQUIRE(strcmp(ssid, "BMW-X5-TEST") == 0, "wifiApInfo parses SSID");
    REQUIRE(strcmp(password, "wifipass99") == 0, "wifiApInfo parses passphrase");
    REQUIRE(strcmp(adapter, "RTL8812BU") == 0, "wifiApInfo parses adapter name");

    /* remove RAM file, write saved config to flash */
    unlink(wifipath);
    char keptpath[400]; snprintf(keptpath, sizeof(keptpath), "%s%s", g_tmpdir, settings::kWifiApKept);
    FILE* kf = fopen(keptpath, "w");
    if (kf) { fputs("ssid SAVED-NET\npassphrase savedpw\nname RTL8812BU\n", kf); fclose(kf); }
    active = true;
    found = settings::wifiApInfo(adapter, ssid, password, &active);
    REQUIRE(found, "wifiApInfo returns true from flash fallback");
    REQUIRE(!active, "wifiApInfo sets active=false for flash file");
    REQUIRE(strcmp(ssid, "SAVED-NET") == 0, "wifiApInfo reads SSID from flash");

    /* --- kLogLimit constant (should be 5 MiB) --- */
    REQUIRE(settings::kLogLimit == 5LL*1024*1024, "kLogLimit is 5 MiB");

    /* --- slotRunning: reads running slot from slot-info --- */
    {
        char infopath[400];
        snprintf(infopath, sizeof(infopath), "%s/fs/ram3/nbt-aa-slot-info", g_tmpdir);
        FILE* si = fopen(infopath, "w");
        if (si) { fputs("running=b\n", si); fclose(si); }
        char rs = settings::slotRunning();
        REQUIRE(rs == 'b', "slotRunning reads running=b from slot-info");
        unlink(infopath);
        rs = settings::slotRunning();
        REQUIRE(rs == 'a', "slotRunning falls back to slotSelected when no slot-info");
    }

    /* --- remoteConfPassword reads from running slot --- */
    {
        char dir_b[400], confpath_b[400], infopath[400];
        snprintf(dir_b, sizeof(dir_b), "%s%sslot-b", g_tmpdir, settings::kPkgDir);
        mkdir(dir_b, 0755);
        snprintf(confpath_b, sizeof(confpath_b), "%s/remote.conf", dir_b);
        FILE* cf = fopen(confpath_b, "w");
        if (cf) { fputs("user=ownerB\npassword=secretB\nport=8000\n", cf); fclose(cf); }
        snprintf(infopath, sizeof(infopath), "%s/fs/ram3/nbt-aa-slot-info", g_tmpdir);
        FILE* si = fopen(infopath, "w");
        if (si) { fputs("running=b\n", si); fclose(si); }
        settings::remoteConfPassword(rb, sizeof(rb));
        REQUIRE(strcmp(rb, "secretB") == 0, "remoteConfPassword reads from running slot b");
        unlink(infopath);
        unlink(confpath_b);
    }

    cleanup();

    if (failed == 0) { printf("ALL PASSED (%d checks)\n", passed); return 0; }
    fprintf(stderr, "%d check(s) FAILED\n", failed);
    return 1;
}
