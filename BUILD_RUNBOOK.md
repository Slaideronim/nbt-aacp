# NBT AACP: Build Runbook (canonical)

Verified commands for building, testing and packaging. Everything that needs docker runs on the build host
(`ssh vmhost`, user `slaideroot`, `sudo -n docker ...`); the development container has **no docker**. The Russian
step-by-step manual with the reasons and the checks is `docs/USB_INSTALLER_FROM_SCRATCH_RU.md`;
`docs/BUILD_RUNBOOK.md` points here.

Status words used everywhere: **SOFTWARE VERIFIED** (built, independently checked, tested on isolated filesystems) and
**VEHICLE VALIDATION PENDING** (nothing here has been run in a car).

## Prerequisites

| Component | Detail |
|-----------|--------|
| Build host | `ssh -o BatchMode=yes vmhost` (ARM64 VM, 2 CPUs, ~20 GB free), `sudo -n docker` |
| Builder image | `nbt-final-builder:latest` (amd64, QNX 6.5 cross compiler via `qcc`) |
| Test image | `nbt-test-runner:latest` (host tests) |
| QNX SDP | host `/tmp/qnx-rootfs/opt/qnx650` (mounted `/sdk/qnx`), config `/tmp/qnx-rootfs/etc/qnx` |
| Toolchain deps | `local/` of the build folder (dropbear, openssh, ffmpeg, mbedtls, lwip, ...; proprietary `hmi-libs`; owner files `pem/`, `remote.conf`, `wifi/` firmware). Not in Git. |
| Dev container | git, python3 >= 3.8, gcc (host tests of the boot service) |

Verify the host (read-only): `ssh -o BatchMode=yes vmhost 'sudo -n docker images | grep nbt; ls /tmp/qnx-rootfs/opt/qnx650 | head -3'`.

## 1. Choose the commit and sync it (isolated build folder)

A release is built from a **committed, clean HEAD** of this checkout. Build folders are per build and named
`/tmp/nbt-usb-*` on the host; `/tmp/nbt-rc3-build`, `releases/` and `release/` are never touched.

```bash
cd <checkout>                      # the branch/commit to release is checked out here: git status must be clean
git status --porcelain             # empty
scripts/usb_build_host.sh sync     # HEAD only (a release). For a test build of uncommitted work: sync --worktree
scripts/usb_build_host.sh local    # first time only: local/ (toolchain deps) copied from NBT_LOCAL_SRC on the host
```

`sync` copies a shallow `.git` (version stamps need it) and the files of HEAD to `vmhost:/tmp/nbt-usb-build`.
`local` copies `/tmp/nbt-rc3-build/local` (read only) with docker, because some files there are root-owned.
Environment overrides: `NBT_BUILD_HOST`, `NBT_BUILD_DIR` (must match `/tmp/nbt-usb-*`), `NBT_LOG_DIR`, `NBT_LOCAL_SRC`,
`NBT_QNX_ROOT`. For a clean rebuild first: `scripts/usb_build_host.sh clean` (removes `<build dir>/build` only).

## 2. Full QNX build

About 35 min (up to 70 min when the host is busy). `--jobs 1` is required (parallel compilation races under QEMU).

```bash
scripts/usb_build_host.sh build            # starts the docker build on the host in the background
scripts/usb_build_host.sh status           # tail of the log; ends with EXIT=0 when it worked
```

That runs exactly (on the host, log in `/tmp/nbt-usb-logs/build-<id>.log`):

```bash
sudo -n docker run --rm --platform linux/amd64 \
  -v /tmp/nbt-usb-build:/build \
  -v /tmp/qnx-rootfs/opt/qnx650:/sdk/qnx -v /tmp/qnx-rootfs/etc/qnx:/etc/qnx \
  -e NBT_QNX650=/sdk/qnx -e QNX_CONFIGURATION=/etc/qnx \
  -e QNX_HOST=/sdk/qnx/host/linux/x86 -e QNX_TARGET=/sdk/qnx/target/qnx6 \
  -e SOURCE_DATE_EPOCH=$(git log -1 --format=%ct HEAD) \
  nbt-final-builder:latest \
  bash -c 'chmod 777 /sdk/qnx/license/ /etc/qnx/license/ 2>/dev/null; \
           git config --global --add safe.directory /build && cd /build && \
           python3 scripts/build_all.py --jobs 1 --final'
```

`--final` requires all 23 `FINAL_REQUIRED` binaries to compile. `SOURCE_DATE_EPOCH` fixes the compile stamp that
`nbt_remote` embeds (without it two builds of one commit differ by that stamp). Output: `build/qnx-build-<timestamp>/`
with `programs/`, `plugin-resources/`, `work/` (the staged sources and objects) and `build.log`.

## 3. Bring the build output back and package

```bash
scripts/usb_build_host.sh fetch build/fetched-<timestamp>     # programs, plugin-resources, work/src, build.log
python3 scripts/build_usb_release.py --built build/fetched-<timestamp>          # clean HEAD: version ...+CLEAN
python3 scripts/build_usb_release.py --built build/fetched-<timestamp> --allow-dirty   # test build: ...+DIRTY-<id>
python3 scripts/build_usb_release.py --built build/fetched-<timestamp> --reference-loader <file>   # ALSO clean-install-reference-loader/ (only a 13261-byte / cksum 3286902679 file is accepted; HEAD loader stays the default, NOT vehicle-proven; update never carries a loader)
```

Output (default `build/usb-release/<version>/`, never overwritten):
`clean-install/UPD12345.BIN`, `update/UPD12345.BIN`, `uninstall/UPD12345.BIN`, `emergency/disable_aacp.txt`,
`SHA256SUMS`, `RELEASE-MANIFEST.json`, `VERIFY-REPORT.txt`, `MAKE-PAYLOAD-LOG.txt`. The tool exits non-zero and leaves no
output when anything is wrong. It needs `local/remote.conf`, `local/pem/`, `local/wifi/` firmware and gcc in the
checkout it runs in.

Independent check of any finished package (also what the tool runs):

```bash
python3 installer/verify_usb_package.py build/usb-release/<version>/clean-install/UPD12345.BIN \
  --workflow clean --built build/fetched-<timestamp> --repo . --pem-dir local/pem
```

Apply a finished package to an **isolated stand-in head unit** (never a car):

```bash
python3 installer/simulate_car.py build/usb-release/<version>/clean-install/UPD12345.BIN --root /tmp/nbt-carfs --boots 3
python3 installer/simulate_car.py build/usb-release/<version>/update/UPD12345.BIN --root /tmp/nbt-carfs --existing v174
```

## 4. Tests

```bash
python3 installer/test_usb_release.py          # USB pipeline on isolated filesystems (needs gcc), ~1 min
python3 installer/test_installer_guard.py      # installer safety net (stand-in head unit), prints "all passed"
gcc -O2 -Wall -Wextra -fsanitize=address,undefined src/srm/test_aa_service_host.c -o /tmp/tsvc && /tmp/tsvc
bash installer/test_installer_wifi.sh          # the Wi-Fi installer scripts (not part of the USB release)
```

## USB workflows (summary)

| | `clean-install` | `update` | `uninstall` |
|---|---|---|---|
| for | stock NBT without AACP | existing installation with a loader that has the boot service | remove everything |
| loader + manifest | written and staged | not carried (the car's stay) | - |
| request | `install b` | `install b` | `uninstall` |
| slot A, SRM, `/var/opt/sys` | never touched | never touched | only our folders |

Manual CLI equivalents (the entry point does these plus all checks; do not use them for a release):
`python3 installer/nbt_aa_installer.py --cli install --method usb --usb-workflow clean|update --drive <dir>`;
`... --cli uninstall --method usb --drive <dir>`. `--upgrade` is the same as `--usb-workflow update`. A USB install
without a workflow is refused.

## Incremental Recompile

Start a shell in the builder, then compile individual targets.

```bash
ssh vmhost 'docker run --rm -it --platform linux/amd64 \
  -v /tmp/nbt-usb-build:/build \
  -v /tmp/qnx-rootfs/opt/qnx650:/sdk/qnx \
  -v /tmp/qnx-rootfs/etc/qnx:/etc/qnx \
  -e NBT_QNX650=/sdk/qnx \
  -e QNX_CONFIGURATION=/etc/qnx \
  -e QNX_HOST=/sdk/qnx/host/linux/x86 \
  -e QNX_TARGET=/sdk/qnx/target/qnx6 \
  nbt-final-builder:latest bash'
```

Inside the container:

```bash
chmod 777 /sdk/qnx/license/
git config --global --add safe.directory /build
cd /build/build/qnx-build-<timestamp>/work

# C binary (example: nbt_wifi)
QCC="/sdk/qnx/host/linux/x86/usr/bin/qcc -V4.4.2,gcc_ntox86"
$QCC -O2 -Wall -Wextra -Wc,-std=gnu99 -D_QNX_SOURCE \
  -I src/wifi src/wifi/nbt_wifi.c src/wifi/wifi_*.c \
  -o /build/build/qnx-build-<timestamp>/programs/nbt_wifi

# C++ binary (example: nbt_remote, needs mbedtls + socket + zlib)
$QCC -V4.4.2,gcc_ntox86_cpp -lang-c++ -O1 -Wall -D_QNX_SOURCE -Wc,-std=gnu++0x \
  -DNDEBUG -I src/remote -I src/idrive -I src/android_auto -I mbedtls-3.6.7/include \
  src/remote/nbt_remote.cpp src/remote/update.cpp src/remote/web.cpp src/remote/frame.cpp \
  -L mbedtls-3.6.7/library -lmbedtls -lmbedx509 -lmbedcrypto -lsocket -lz \
  -o /build/build/qnx-build-<timestamp>/programs/nbt_remote
```

For exact compile commands per binary, see `scripts/build_qnx.py`.

## Wi-Fi Package (Termux)

Builds a ZIP for over-the-air installation via the RTL8812BU access point and Termux on Android.

```bash
# 1. Generate payload from the build output:
cd /tmp/nbt-usb-build
VERSION="YYYY.MM.DD-$(git rev-parse --short=8 HEAD)+CLEAN"
python3 installer/make_payload.py "$VERSION" \
  --built build/qnx-build-<timestamp> \
  --pem-dir local/pem

# 2. Assemble the Wi-Fi ZIP:
ZIPDIR=/tmp/nbt-wifi-pkg
rm -rf "$ZIPDIR" && mkdir -p "$ZIPDIR/slot" "$ZIPDIR/verify/plugin" "$ZIPDIR/verify/rt"
cp installer/payload/slot/* "$ZIPDIR/slot/"
echo -n "$VERSION" > "$ZIPDIR/slot/version"
cp installer/wifi/install.sh installer/wifi/verify.sh \
   installer/wifi/status.sh installer/wifi/README-RU.txt "$ZIPDIR/"
# FILES.tsv: mode<TAB>filename for all 38 slot files
python3 -c "
import json
m = json.load(open('installer/payload/manifest.json'))
with open('$ZIPDIR/FILES.tsv', 'w') as f:
    for e in m['files']:
        if e['source'].startswith('slot/'):
            f.write('%s\t%s\n' % (e['mode'], e['source'][5:]))
    f.write('644\tversion\n')
"
# Reference files for verify.sh loader/manifest check
cp installer/payload/plugin/* "$ZIPDIR/verify/plugin/"
cp -r installer/payload/rt/* "$ZIPDIR/verify/rt/" 2>/dev/null || true
cd "$ZIPDIR" && find slot/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS
cd "$ZIPDIR" && python3 -c "
import zipfile, os
with zipfile.ZipFile('/tmp/NBT-WIFI-$VERSION.zip', 'w', zipfile.ZIP_DEFLATED) as zf:
    for root, dirs, files in os.walk('.'):
        for f in sorted(files):
            zf.write(os.path.join(root, f), os.path.join(root, f).lstrip('./'))
"
```

The ZIP contains: `install.sh`, `verify.sh`, `status.sh`, `README-RU.txt`, `FILES.tsv`,
`SHA256SUMS`, `slot/` (38 files) and `verify/` (reference plugin and runtime files).

**Always test from the extracted archive**, not from the build tree:

```bash
mkdir /tmp/wifi-test && cd /tmp/wifi-test
unzip /tmp/NBT-WIFI-<version>.zip
sha256sum -c SHA256SUMS
wc -l FILES.tsv   # must be 38
ls slot/ | wc -l  # must be 38
```

See `installer/wifi/README-RU.txt` for end-user installation instructions.

## Testing

### Host tests in test-runner container

```bash
ssh vmhost 'docker run --rm --platform linux/amd64 \
  -v /tmp/nbt-usb-build:/project:ro \
  -v /tmp/nbt-test-output:/output \
  nbt-test-runner:latest bash -c "\
    cd /project && \
    mkdir -p /output/tests && \
    <test commands from docker-compose.yml test-runner service>"'
```

### Key individual tests

```bash
# Wi-Fi (MbedTLS 3.6.7)
gcc -std=gnu99 -Wall -I src/wifi \
  src/wifi/test_wifi_host.c src/wifi/wifi_crypto.c src/wifi/wifi_ap.c \
  src/wifi/wifi_dhcp.c src/wifi/wifi_link.c src/wifi/wifi_conf.c \
  -lmbedcrypto -o test_wifi_host && ./test_wifi_host

# Installer guard
python3 installer/test_installer_guard.py

# SSH
g++ -std=c++11 -Wall -I src/idrive -I src/ssh \
  src/ssh/test_ssh_host.cpp -o test_ssh_host && ./test_ssh_host
```

### Expected results

52 PASS, 25 build-environment skips (QNX headers, proprietary BMW libs, missing FFmpeg/lwIP in test image).

## ABI Verification

```bash
# Inside builder container:
file programs/nbt_wifi programs/nbt_remote programs/libNbtAndroidAutoMain.so
# Expected: ELF 32-bit LSB executable, Intel 80386, ... interpreter /usr/lib/ldqnx.so.2

readelf -d programs/libNbtAndroidAutoMain.so | grep NEEDED
# Expected: libAppFramework.A.so, libCoreFramework.A.so, libcpp-ne.so.4, libc.so.3

# Verify no Parcel(int):
readelf -s programs/libNbtAndroidAutoMain.so | grep ParcelC1Ei
# Should return nothing (Parcel(int) removed in c2f409f0)
```

## Known Workarounds

| Issue | Workaround |
|-------|-----------|
| `docker buildx` broken on ARM64 | Use `docker create --platform linux/amd64 <base> sleep 3600 && docker start && docker exec <install> && docker commit` |
| QNX license lock | `chmod 777 /sdk/qnx/license/` inside container before build |
| Git safe directory | `git config --global --add safe.directory /build` inside container |
| Root-owned build artifacts | `sudo rm -rf /tmp/nbt-usb-build/build/qnx-build-*` to clean |
| `+DIRTY` version | `scripts/build_usb_release.py` labels `+CLEAN` only for a clean tree (`git status --porcelain --untracked-files=all` empty); otherwise it refuses (or `+DIRTY-<id>` with `--allow-dirty`). `make_payload.py` without an explicit version additionally wants a remote branch containing HEAD |

## Docker Images

| Image | Purpose | Platform |
|-------|---------|----------|
| `nbt-final-builder:latest` | QNX cross-compilation (SDP 6.5.0) | linux/amd64 |
| `nbt-test-runner:latest` | Host tests (Ubuntu 22.04, MbedTLS 3.6.7, FFmpeg dev) | linux/amd64 |
| `nbt-qnx-builder:latest` | Older builder variant | linux/386 |
| `nbt-qnx-builder-amd64:latest` | Older amd64 builder variant | linux/amd64 |

Prefer `nbt-final-builder:latest` — it was created via `docker commit` (workaround) and is verified working.
