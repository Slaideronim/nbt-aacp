/* pairing_window() unit test: the 180-second passive BT SDP window for initial Wi-Fi stick pairing.
 * SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
 *
 *   gcc -std=gnu99 -Wall -Wextra src/android_auto/test_pairing_window_host.c -o test_pairing_window
 *   ./test_pairing_window      (exit 0 = every check passed)
 */
#include <stdio.h>

static int pairing_window(int stick, int enabled, long long now)
{
    static long long until;
    if (!stick)
        until = 0;
    else if (!until || enabled)
        until = now + 180000;
    return stick && now < until;
}

static int check(int ok, const char* what)
{
    printf("%s %s\n", ok ? "PASS" : "FAIL", what);
    return ok;
}

int main(void)
{
    int ok = 1;

    ok &= check(!pairing_window(0, 0, 0), "no stick, no phone: no window");
    ok &= check(pairing_window(1, 0, 1000), "stick inserted, no phone ticked: window opens");
    ok &= check(pairing_window(1, 0, 100000), "within 180 s: still open");
    ok &= check(pairing_window(1, 0, 179999), "just before 180 s: still open");
    ok &= check(!pairing_window(1, 0, 181000), "after 180 s: window closed");
    ok &= check(!pairing_window(0, 0, 182000), "stick removed: window reset");
    ok &= check(pairing_window(1, 0, 200000), "stick reinserted: new window");
    ok &= check(pairing_window(1, 1, 300000), "phone ticked: window extended");
    ok &= check(pairing_window(1, 0, 479999), "within extended window: still open");
    ok &= check(!pairing_window(1, 0, 480001), "after extended window: closed");

    printf("%d checks, %d failed\n", 10, 10 - (ok ? 10 : 0));
    return !ok;
}
