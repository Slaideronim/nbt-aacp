#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Apply a finished UPD12345.BIN to an ISOLATED stand-in head unit (a folder), never to a car.

    python3 installer/simulate_car.py UPD12345.BIN --root /tmp/nbt-carfs [--existing v174|none] [--boots 3]

The folder is recreated. Like the head unit's SWIP extractor, the tar's files are written below <root>/var in order
with their modes; then the production boot service (src/srm/aa_service.h, compiled for the host with every /var path
below --root by installer/svc_driver.c, needs gcc) runs, as iDrive's plugin load does at the next start. --existing
v174 first puts a complete proven slot A, loader and settings there (the original installation). --boots N extracts and
runs the service N-1 more times (the USB stick left in). Prints what the service did and the resulting tree.
Exit status 0 when the installation is complete afterwards (an uninstall package: when nothing is left), else 1.
What it does not show: BMW's real extractor, the QNX loader, the crash guard, boot.sh, any hardware behaviour."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import usb_fixtures as fx  # noqa: E402
import usb_inventory as inv  # noqa: E402

CODES = {0: 'nothing to do (no request, or package discarded / already installed)', 1: 'installed',
         2: 'uninstalled', -1: 'ERROR while activating'}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('bin')
    ap.add_argument('--root', required=True, type=Path, help='folder that plays the head unit (it is deleted first)')
    ap.add_argument('--existing', choices=['none', 'v174'], default='none')
    ap.add_argument('--boots', type=int, default=1, help='how many starts with the stick in (default 1)')
    args = ap.parse_args()
    root = args.root.resolve()
    if len(root.parts) < 3 or str(root) in ('/', '/var', '/tmp', str(Path.home())):
        print('refusing to use %s as the stand-in head unit' % root, file=sys.stderr)
        return 2
    svc = fx.Service(root=root)
    try:
        car = svc.car()
        if args.existing == 'v174':
            car.install_v174()
        for boot in range(1, args.boots + 1):
            fx.extract_swip(args.bin, car)
            if not car.exists(inv.PLUGIN_DIR + '/libNbtAndroidAuto.so'):
                print('start %d: no loader on the head unit: nothing runs the boot service, the staged files stay '
                      'inert' % boot)
                continue
            code = svc.run()
            print('start %d: boot service: %s' % (boot, CODES.get(code, code)))
        base = '%s/slot-b' % inv.RT_DIR
        complete = all(car.path('%s/%s' % (base, n)).is_file() and car.path('%s/%s' % (base, n)).stat().st_size
                       for n in inv.MANDATORY_SLOT_BINARIES)
        import hashlib
        try:    # the inventory the boot service checks: every listed file's size + SHA-256, independent re-check here
            lines = car.read(base + '/release.inv').decode().split('\n')
            rows = [l.split(' ') for l in lines if l.startswith('file ')]
            inventoried = len(rows) == len(inv.SLOT_FILES) and all(
                hashlib.sha256(car.read('%s/%s' % (base, r[1]))).hexdigest() == r[3] for r in rows)
        except (OSError, KeyError, UnicodeDecodeError):
            inventoried = False
        complete = complete and inventoried
        print('slot file   :', car.read(inv.RT_DIR + '/slot').decode().strip() if car.exists(inv.RT_DIR + '/slot') else '-')
        print('slot B      : %s, version %s' % ('complete (22 of 22 mandatory files, release.inv: all %d files match)' % len(inv.SLOT_FILES) if complete else 'NOT complete',
                                               car.read(base + '/version').decode().strip() if car.exists(base + '/version') else '-'))
        print('slot A      :', 'present' if car.exists(inv.RT_DIR + '/slot-a') else 'absent')
        print('loader      :', 'present' if car.exists(inv.PLUGIN_DIR + '/libNbtAndroidAuto.so') else 'absent')
        print('staging     :', 'left over' if car.exists(inv.UPDATE_DIR) else 'gone')
        print('/var/opt/sys:', 'exists' if car.exists('/var/opt/sys') else 'untouched (absent)')
        import tarfile
        with tarfile.open(args.bin) as tar:
            last = tar.extractfile(tar.getmembers()[-1]).read()
        return (0 if not car.exists(inv.RT_DIR) else 1) if last.startswith(b'uninstall') else (0 if complete else 1)
    finally:
        svc.cleanup()


if __name__ == '__main__':
    sys.exit(main())
