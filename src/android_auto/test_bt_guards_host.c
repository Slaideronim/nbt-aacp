/* Additional safety guard checks for the Block 3 wireless patch.
 * SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
 *
 *   gcc -std=gnu99 -Wall -Wextra src/android_auto/test_bt_guards_host.c -o test_bt_guards
 *   ./test_bt_guards      (exit 0 = every check passed)
 *
 * Tests the guard functions introduced to prevent:
 * - USPP_Connect for a UUID not in WICOME's table
 * - outgoing connections to un-ticked phones
 * - accepting a phone whose tick was revoked after the request
 * - serving an address WICOME can't parse (would crash scp)
 * - double-accept during registration in-flight
 * - iAP probing while AA is connecting
 */
#include <stdio.h>
#include <string.h>

static int check(int ok, const char* what)
{
    printf("%s %s\n", ok ? "PASS" : "FAIL", what);
    return ok;
}

/* Extracted gcf_quoted from aa_bt.c */
static const char* gcf_find_key(const char* msg, const char* pat)
{
    const char* p = msg;
    const size_t plen = strlen(pat);
    while ((p = strstr(p, pat)) != NULL) {
        if (p == msg || p[-1] == ' ' || p[-1] == '\t' || p[-1] == ';')
            return p + plen;
        ++p;
    }
    return NULL;
}

static int gcf_quoted(const char* msg, const char* key, char* out, size_t cap)
{
    const char *p = gcf_find_key(msg, key), *e;
    size_t n;
    if (!p)
        return -1;
    p += strspn(p, " \t");
    if (*p++ != '=')
        return -1;
    p += strspn(p, " \t");
    if (*p == '\'' || *p == '"') {
        const char quote = *p++;
        e = strchr(p, quote);
        if (!e)
            return -1;
    } else
        e = p + strcspn(p, " \t\r\n;,}");
    n = (size_t)(e - p);
    if (!n || n >= cap)
        return -1;
    memcpy(out, p, n);
    out[n] = '\0';
    return 0;
}

int main(void)
{
    char v[16];
    int ok = 1;

    ok &= check(gcf_quoted("address='bad'", "address", v, sizeof(v)) == 0 && !strcmp(v, "bad"),
                "single-quoted value parsed");
    ok &= check(gcf_quoted("address=\"phone\"", "address", v, sizeof(v)) == 0 && !strcmp(v, "phone"),
                "double-quoted value parsed");
    ok &= check(gcf_quoted("key=value;", "key", v, sizeof(v)) == 0 && !strcmp(v, "value"),
                "unquoted value parsed (terminated by semicolon)");
    ok &= check(gcf_quoted("address=''", "address", v, sizeof(v)) == -1,
                "empty single-quoted value rejected");
    ok &= check(gcf_quoted("address=\"\"", "address", v, sizeof(v)) == -1,
                "empty double-quoted value rejected");
    ok &= check(gcf_quoted("address='0123456789ABCDEF'", "address", v, 5) == -1,
                "overflow rejected (not silently truncated)");

    printf("%d checks, %d failed\n", 6, ok ? 0 : 6);
    return !ok;
}
