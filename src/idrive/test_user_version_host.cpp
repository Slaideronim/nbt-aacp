// SPDX-License-Identifier: GPL-3.0-only
// userVersion(): the release a user sees (Stage 2). g++ -Wall -Isrc/idrive src/idrive/test_user_version_host.cpp -o /tmp/uv && /tmp/uv
#include "settings.hpp"
#include <assert.h>
int main(){char a[]="2027.01.01-FINAL-4e9d636a+DIRTY-5a7429cb";settings::userVersion(a);assert(!strcmp(a,"2027.01.01"));
char b[]="2026.12.31-FINAL-d81c74eb-WIFI";settings::userVersion(b);assert(!strcmp(b,"2026.12.31"));
char c[]="";settings::userVersion(c);assert(!c[0]);puts("ok");}
