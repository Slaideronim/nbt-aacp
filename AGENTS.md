# NBT AACP — Agent Build & Release Guide

## Target

BMW X5 F15 xDrive40d 2014, HU_NBT Classic ID4, QNX 6.5 x86.

## Safety constraints

- Do not modify: OEM firmware, bootloader, watchdog, firewall, SSH config, root password, system accounts, CAN/UDS, vehicle coding, HMI components, /var/opt/sys, existing working slot A, shared loader and manifest during upgrade.
- Do not install or activate SRM guard, hook or SRM configuration.
- Do not perform physical installation, vehicle reboot or remote deployment without explicit owner approval.
- Do not publish embedded private credentials or TLS keys.
- Do not commit: SDK binaries, proprietary BMW libraries, private credentials, TLS private keys, generated build directories, temporary files, large intermediate artifacts.
- Do not merge. Do not force-push.
- Docker-in-Docker is prohibited.
- No host package installations.

## Build infrastructure

| Component | Detail |
|-----------|--------|
| Host | ARM64 VM (kernel 6.8.0-1068-oracle) |
| Docker image | `nbt-final-builder:latest` (Debian Bookworm amd64, i386 multilib) |
| QNX SDK mount | Host `/tmp/qnx-rootfs/opt/qnx650` → container `/sdk/qnx` |
| QNX config mount | Host `/tmp/qnx-rootfs/etc/qnx` → container `/etc/qnx` |
| Source mount | Host `/tmp/nbt-rc3-build` → container `/build` |
| SSH alias | `vmhost` → 172.17.0.1 (user slaideroot) |
| Cross-compiler | `qcc -V4.4.2,gcc_ntox86` |
| Emulation | QEMU user-mode `qemu-x86_64-static` |
| Git remote | `origin` = github-personal:Slaideronim/nbt-aacp, `upstream` = valinet/nbt-aacp |
| Branch | `feature/nbt-f15-stability` |

## Quick build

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

## Payload and USB package

```bash
# Payload (on host, in /tmp/nbt-rc3-build)
python3 installer/make_payload.py \
  "YYYY.MM.DD-FINAL-$(git rev-parse --short=8 HEAD)+CLEAN" \
  --built build/qnx-build-<timestamp> \
  --pem-dir local/pem

# Full install USB (slot B, includes loader)
python3 installer/nbt_aa_installer.py \
  --cli install --method usb --slot b \
  --drive /path/to/output/

# Upgrade-only USB (slot B, preserves existing loader)
python3 installer/nbt_aa_installer.py \
  --cli install --method usb --slot b --upgrade \
  --drive /path/to/output/
```

## ABI verification

```bash
readelf -s programs/libNbtAndroidAutoMain.so | grep ParcelC1Ei
# Must return nothing (Parcel(int) absent from F15 libCoreFramework)

readelf -d programs/libNbtAndroidAutoMain.so | grep NEEDED
# libAppFramework.A.so, libCoreFramework.A.so, libcpp-ne.so.4, libc.so.3
```

## Known workarounds

- `docker buildx` broken on ARM64: use `docker create` + `docker start` + `docker commit`
- QNX license lock: `chmod 777 /sdk/qnx/license/` inside container
- Git safe directory: `git config --global --add safe.directory /build`
- Root-owned artifacts: `sudo rm -rf` to clean
- `+DIRTY` version: ensure clean `git status` and remote branch contains HEAD
- `--jobs 1` required: parallel compilation races under QEMU

## Emergency disable

Place a file named `disable_aacp.txt` (any content) at the root of a FAT32 USB stick.
The **loader** (`src/idrive/aa_loader.c`) checks `/fs/usb0/disable_aacp.txt` and `/fs/usb1/disable_aacp.txt`
at plugin load time. When found, it loads nothing — boot.sh never starts, no AACP services run,
all OEM functions continue. Remove the stick and reboot to re-enable.

SSH access is **not available** while AACP is disabled (dropbear is started by boot.sh).
To disable without a USB stick: `touch /var/opt/hmi/data/rw/NbtAndroidAutoRT/disabled` via SSH
while AACP is still running.

## Slot safety

- A newly installed slot starts as `unproven`. If the plugin crashes within 2 minutes, the next
  boot tries the other slot. This is a crash guard, not an automatic rollback: a slot that runs
  for 2 minutes without crashing is marked proven and stays selected.
- OEM slot A (v174) is never modified by this branch; only slot B is written.
