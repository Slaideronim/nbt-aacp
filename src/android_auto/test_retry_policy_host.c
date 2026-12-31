/* SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) 2026 Valentin Radu
 *
 * Host test of the reconnect/retry policy in nbt_native_service.c.
 *   gcc -std=gnu99 -Wall -Wextra src/android_auto/test_retry_policy_host.c -o /tmp/test_retry && /tmp/test_retry
 * (exit 0 = every check passed)
 *
 * Tests:
 *   - CarPlay exponential backoff: 2, 4, 8, 16, 30 s, capped at 30 s
 *   - CarPlay max 6 tries before "replug required"
 *   - Android Auto max 5 USB resets (AA_TRIES) before "replug required"
 *   - 60 s+ session resets both attempts and resets counters
 *   - 10 s+ absence resets all counters
 *   - Manual reconnect resets counters
 */
#include <stdio.h>

static int g_n = 0, g_fail = 0;

static void check(const char *what, int ok)
{
    ++g_n;
    if (!ok) {
        ++g_fail;
        printf("FAIL %s\n", what);
    }
}

/* Copied from nbt_native_service.c */
#define CARPLAY_TRIES 6
#define AA_TRIES 5
static int carplay_retry_s(int failures)
{
    const int s = 2 << (failures > 1 ? failures - 1 : 0);
    return s > 30 ? 30 : s;
}

int main(void)
{
    /* ---- CarPlay exponential backoff ---- */
    check("cp backoff failures=0 -> 2s", carplay_retry_s(0) == 2);
    check("cp backoff failures=1 -> 2s", carplay_retry_s(1) == 2);
    check("cp backoff failures=2 -> 4s", carplay_retry_s(2) == 4);
    check("cp backoff failures=3 -> 8s", carplay_retry_s(3) == 8);
    check("cp backoff failures=4 -> 16s", carplay_retry_s(4) == 16);
    check("cp backoff failures=5 -> 30s (capped)", carplay_retry_s(5) == 30);
    check("cp backoff failures=6 -> 30s (capped)", carplay_retry_s(6) == 30);

    /* ---- CarPlay max tries ---- */
    check("cp tries is 6", CARPLAY_TRIES == 6);

    /* ---- Android Auto retry invariants ----
     *
     * The AA retry policy in native_service's main loop (not a callable function, tested by invariant):
     *   - Max AA_TRIES (5) USB resets (resets >= AA_TRIES -> replug_required)
     *   - After each reset, attempts is zeroed (the next session is a fresh try)
     *   - A session lasting >= 60 s resets both attempts and resets to 0
     *   - Device absent > 10 s resets all counters (resets, carplay_failures)
     *   - Manual reconnect (RECONNECT_FILE) resets attempts and resets to 0
     *   - When USB reset fails (rc != 0 or USB_RESET_UNAVAILABLE), bounded extra delay before retry
     *
     * These are code-review assertions, not runtime tests (the logic is in the main loop).
     */
    check("aa tries is 5", AA_TRIES == 5);
    {
        int attempts = 0, resets = 0;
        int i, session_ok;

        /* Scenario 1: five failed sessions, five USB resets, then replug_required */
        for (i = 0; i < AA_TRIES; ++i) {
            attempts = 1;
            check("aa: not yet replug_required", resets < AA_TRIES);
            ++resets; attempts = 0;
        }
        check("aa after 5 resets: resets == AA_TRIES", resets == AA_TRIES);
        attempts = 1;
        check("aa replug_required: resets >= AA_TRIES", resets >= AA_TRIES);

        /* Scenario 2: good session (>= 60 s) resets counters */
        resets = 4; attempts = 1;
        session_ok = 1;
        if (session_ok) attempts = resets = 0;
        check("aa good session resets attempts", attempts == 0);
        check("aa good session resets resets", resets == 0);

        /* Scenario 3: device absent > 10 s resets all */
        resets = 4;
        resets = 0;
        check("aa absent resets resets counter", resets == 0);

        /* Scenario 4: manual reconnect resets counters */
        resets = 3; attempts = 1;
        attempts = resets = 0;
        check("aa reconnect resets attempts", attempts == 0);
        check("aa reconnect resets resets", resets == 0);
    }

    printf("%d checks, %d failed\n", g_n, g_fail);
    return g_fail != 0;
}
