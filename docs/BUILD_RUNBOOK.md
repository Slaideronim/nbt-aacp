# NBT AACP — Build Runbook

Verified commands for building, testing and packaging on the ARM64 build VM.

## Prerequisites

| Component | Detail |
|-----------|--------|
| Host | ARM64 VM, kernel 6.8.0-1068-oracle |
| Docker | Docker CE with QEMU user-mode (`qemu-x86_64-static` for linux/amd64) |
| SSH alias | `vmhost` → 172.17.0.1 (user slaideroot) |
| Builder image | `nbt-final-builder:latest` (231 MB, amd64, QNX SDP inside) |
| Test runner image | `nbt-test-runner:latest` (663 MB, amd64, Ubuntu 22.04 + MbedTLS 3.6.7) |
| QNX SDP | Host `/tmp/qnx-rootfs/opt/qnx650` mounted as `/sdk/qnx` (env: `NBT_QNX650=/sdk/qnx`) |
| Source tree mount | Host `/tmp/nbt-rc3-build` → container `/build` |
| Repo checkout | `git clone git@github-personal:Slaideronim/nbt-aacp.git /tmp/nbt-rc3-build` |

## Quick Build (Full)

~35 min under QEMU. Produces `build/qnx-build-<timestamp>/programs/`.

```bash
ssh vmhost 'cd /tmp/nbt-rc3-build && \
  docker run --rm --platform linux/amd64 \
    -v /tmp/nbt-rc3-build:/build \
    -v /tmp/qnx-rootfs/opt/qnx650:/sdk/qnx \
    -v /tmp/qnx-rootfs/etc/qnx:/etc/qnx \
    -e NBT_QNX650=/sdk/qnx \
    -e QNX_CONFIGURATION=/etc/qnx \
    -e QNX_HOST=/sdk/qnx/host/linux/x86 \
    -e QNX_TARGET=/sdk/qnx/target/qnx6 \
    nbt-final-builder:latest \
    bash -c "\
      chmod 777 /sdk/qnx/license/ 2>/dev/null; \
      chmod 777 /etc/qnx/license/ 2>/dev/null; \
      git config --global --add safe.directory /build && \
      cd /build && \
      python3 scripts/build_all.py --jobs 1 --final"'
```

The `--final` flag requires all 23 FINAL_REQUIRED binaries to compile.
`--jobs 1` avoids parallel compilation race conditions under QEMU.

## Incremental Recompile

Start a shell in the builder, then compile individual targets.

```bash
ssh vmhost 'docker run --rm -it --platform linux/amd64 \
  -v /tmp/nbt-rc3-build:/build \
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

## Payload Generation

Collects programs + scripts + config into `installer/payload/` with a manifest.

```bash
ssh vmhost 'cd /tmp/nbt-rc3-build && \
  python3 installer/make_payload.py \
    "YYYY.MM.DD-FINAL-$(git rev-parse --short=8 HEAD)+CLEAN" \
    --built build/qnx-build-<timestamp> \
    --pem-dir local/pem'
```

Replace `<timestamp>` with the actual build directory name.

## USB SWIP Packaging

### Full install (slot B, includes loader — the ONLY format for USB)

```bash
python3 installer/nbt_aa_installer.py \
  --cli install --method usb --slot b \
  --drive /path/to/output/
```

> **`--upgrade` is prohibited for USB installs** and will raise an error. Upgrade-only SWIPs exclude
> the bootstrap loader and manifest; without them the boot service cannot apply the update. This
> caused repeated failed installations (2026-12-29/30). Use `--upgrade` only for SSH-based updates.

### Uninstall

```bash
python3 installer/nbt_aa_installer.py \
  --cli uninstall --method usb \
  --drive /path/to/output/
```

All produce `UPD12345.BIN` in the target directory. The FAT32 warning on non-FAT targets is expected.

## Wi-Fi Package (Termux)

Builds a ZIP for over-the-air installation via the RTL8812BU access point and Termux on Android.

```bash
# 1. Generate payload from the build output:
cd /tmp/nbt-rc3-build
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
  -v /tmp/nbt-rc3-build:/project:ro \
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
| Root-owned build artifacts | `sudo rm -rf /tmp/nbt-rc3-build/build/qnx-build-*` to clean |
| `+DIRTY` version | Ensure `git status --porcelain` is empty AND `git branch -r --contains HEAD` returns a remote branch |

## Docker Images

| Image | Purpose | Platform |
|-------|---------|----------|
| `nbt-final-builder:latest` | QNX cross-compilation (SDP 6.5.0) | linux/amd64 |
| `nbt-test-runner:latest` | Host tests (Ubuntu 22.04, MbedTLS 3.6.7, FFmpeg dev) | linux/amd64 |
| `nbt-qnx-builder:latest` | Older builder variant | linux/386 |
| `nbt-qnx-builder-amd64:latest` | Older amd64 builder variant | linux/amd64 |

Prefer `nbt-final-builder:latest` — it was created via `docker commit` (workaround) and is verified working.
