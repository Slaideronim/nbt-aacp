/* test_ssh_host.cpp - host test for SSH password generation and remote.conf update (settings.hpp)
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

    /* --- generatePassword --- */
    char pw[20];
    bool ok = settings::generatePassword(pw, sizeof(pw));
    REQUIRE(ok, "generatePassword returns true");
    REQUIRE(strlen(pw) == 16, "generatePassword produces 16 chars");

    bool alnum = true;
    for (int i = 0; i < 16; ++i)
        if (!((pw[i]>='a'&&pw[i]<='z')||(pw[i]>='A'&&pw[i]<='Z')||(pw[i]>='2'&&pw[i]<='9')))
            alnum = false;
    REQUIRE(alnum, "generatePassword output is alphanumeric (no ambiguous chars)");
    REQUIRE(strcmp(pw, "admin") != 0, "generatePassword does not return 'admin'");
    REQUIRE(strcmp(pw, "root") != 0, "generatePassword does not return 'root'");

    char pw2[20]; settings::generatePassword(pw2, sizeof(pw2));
    REQUIRE(strcmp(pw, pw2) != 0, "generatePassword produces unique passwords");

    /* --- writeRemoteConfPassword (new file) --- */
    REQUIRE(settings::writeRemoteConfPassword("testpassword1"), "writeRemoteConfPassword creates remote.conf");
    char rb[128]; settings::remoteConfPassword(rb, sizeof(rb));
    REQUIRE(strcmp(rb, "testpassword1") == 0, "remoteConfPassword reads back written value");

    /* --- writeRemoteConfPassword (update existing with other fields) --- */
    char confpath[400]; snprintf(confpath, sizeof(confpath), "%s%s%s", g_tmpdir, settings::kPkgDir, "remote.conf");
    FILE* f = fopen(confpath, "w");
    if (f) { fputs("bind=0.0.0.0\nport=8000\nuser=admin\npassword=old\n", f); fclose(f); }

    REQUIRE(settings::writeRemoteConfPassword("newpassword2"), "writeRemoteConfPassword updates existing conf");
    char rb2[128]; settings::remoteConfPassword(rb2, sizeof(rb2));
    REQUIRE(strcmp(rb2, "newpassword2") == 0, "remoteConfPassword reads back updated value");

    FILE* fc = fopen(confpath, "r");
    char content[512]; content[0] = 0;
    if (fc) { fread(content, 1, sizeof(content)-1, fc); fclose(fc); }
    REQUIRE(strstr(content, "bind=0.0.0.0") != NULL, "writeRemoteConfPassword preserves bind=");
    REQUIRE(strstr(content, "port=8000") != NULL, "writeRemoteConfPassword preserves port=");
    REQUIRE(strstr(content, "user=admin") != NULL, "writeRemoteConfPassword preserves user=");
    REQUIRE(strstr(content, "password=old") == NULL, "writeRemoteConfPassword removes old password= line");
    REQUIRE(strstr(content, "password=newpassword2") != NULL, "writeRemoteConfPassword writes new password= line");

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

    /* --- sshPasswordSafe (bug 1 regression) --- */
    REQUIRE(settings::writeRemoteConfPassword("admin"), "writeRemoteConfPassword(admin)");
    REQUIRE(!settings::sshPasswordSafe(), "sshPasswordSafe rejects 'admin'");
    REQUIRE(settings::writeRemoteConfPassword("root"), "writeRemoteConfPassword(root)");
    REQUIRE(!settings::sshPasswordSafe(), "sshPasswordSafe rejects 'root'");
    REQUIRE(settings::writeRemoteConfPassword("password"), "writeRemoteConfPassword(password)");
    REQUIRE(!settings::sshPasswordSafe(), "sshPasswordSafe rejects 'password'");
    REQUIRE(settings::writeRemoteConfPassword("myS3cureP4ss!"), "writeRemoteConfPassword(secure)");
    REQUIRE(settings::sshPasswordSafe(), "sshPasswordSafe accepts strong password");

    /* --- writeRemoteConfPassword rename failure (bug 2 regression) --- */
    char baddir[400]; snprintf(baddir, sizeof(baddir), "%s/no_such_dir", g_tmpdir);
    char saved_top[256]; strncpy(saved_top, settings::g_top, sizeof(saved_top));
    settings::g_top = baddir;
    REQUIRE(!settings::writeRemoteConfPassword("test"), "writeRemoteConfPassword fails on bad path");
    settings::g_top = saved_top;

    /* --- wifiApInfo (no file = not found) --- */
    char adapter[64], ssid[64], password[128];
    bool active = true;
    bool found = settings::wifiApInfo(adapter, ssid, password, &active);
    REQUIRE(!found, "wifiApInfo returns false when no wifi-ap file");
    REQUIRE(!active, "wifiApInfo sets active=false when no file");

    /* write mock WIFI_AP_FILE (RAM) and check active flag (bug 4 regression) */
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

    /* remove RAM file, write saved config to flash (bug 4 regression) */
    unlink(wifipath);
    char keptdir[400]; snprintf(keptdir, sizeof(keptdir), "%s%s", g_tmpdir, settings::kPkgDir);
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

    cleanup();

    if (failed == 0) { printf("ALL PASSED (%d checks)\n", passed); return 0; }
    fprintf(stderr, "%d check(s) FAILED\n", failed);
    return 1;
}
