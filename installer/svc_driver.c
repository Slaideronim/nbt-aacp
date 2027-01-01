// SPDX-License-Identifier: GPL-3.0-only
// Host driver for the head unit's boot service: the production header src/srm/aa_service.h, compiled with every
// /var path moved below SVC_ROOT (-DSVC_ROOT="/some/folder"). Prints aa_service_process()'s result:
// 0 none, 1 installed, 2 uninstalled, -1 error. Used by installer/test_usb_release.py; never built for the car.
#include <stdio.h>

#ifndef SVC_ROOT
#error "compile with -DSVC_ROOT=\"/path\""
#endif
#define AA_SVC_DIR SVC_ROOT "/var/opt/hmi/data/rw/NbtAndroidAutoUpdate"
#define AA_SVC_REQUEST AA_SVC_DIR "/request"
#define AA_SVC_RT SVC_ROOT "/var/opt/hmi/data/rw/NbtAndroidAutoRT"
#define AA_SVC_PLUGIN SVC_ROOT "/var/opt/hmi/data/rw/Plugins/NbtAndroidAuto"
#define AA_SVC_PLUGINS_PARENT SVC_ROOT "/var/opt/hmi/data/rw/Plugins"
#define AA_SVC_SRM SVC_ROOT "/var/opt/sys"
#define AA_SVC_INFO SVC_ROOT "/fs/ram3/nbt-aa-slot-info"
#define AA_SVC_STATUS SVC_ROOT "/fs/ram3/nbt-aa-service-status"

#include "../src/srm/aa_service.h"

int main(void)
{
    printf("%d\n", aa_service_process());
    return 0;
}
