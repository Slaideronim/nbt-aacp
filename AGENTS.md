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

# Full install USB (slot B, includes loader) — the ONLY format for USB installs
python3 installer/nbt_aa_installer.py \
  --cli install --method usb --slot b \
  --drive /path/to/output/
```

**USB installs MUST use full format** (without `--upgrade`). The `--upgrade` flag is prohibited
for USB and will raise an error. It may only be used for SSH-based slot-only updates where the
existing loader on the car is already correct. History: upgrade-only USB SWIPs exclude the bootstrap
loader and manifest; without them the boot service cannot apply the update.

## USB install verification (read-only SSH)

After USB installation, verify the actual slot on the car:

```bash
ssh root@<ip> 'cat /var/opt/hmi/data/rw/NbtAndroidAutoRT/slot && echo && \
  cat /var/opt/hmi/data/rw/NbtAndroidAutoRT/slot-b/version && \
  ls -la /var/opt/hmi/data/rw/NbtAndroidAutoRT/slot-b/ && \
  ls -la /var/opt/hmi/data/rw/Plugins/NbtAndroidAuto/'
```

Mandatory slot binaries (all must exist with non-zero size): `native_service`, `oneplus_native`,
`nbt_knob`, `nbt_hwvideo`, `decode_runner`, `nbt_cluster`, `nbt_remote`, `libNbtAndroidAutoMain.so`,
`boot.sh`.

## USB install failure history

| Date | Build | Problem | Root cause |
|------|-------|---------|------------|
| 2026-12-29 | RC2 | 5 binaries missing on car | `--upgrade` flag excluded bootstrap; boot service did not apply update |
| 2026-12-30 | RC3 | Same 5 missing | Same root cause; archive was full but USB SWIP format was upgrade-only |
| 2026-12-31 | RC4 | Fixed | Rebuilt without `--upgrade`; added USB+upgrade prohibition and release gate |

The 5 binaries that were missing: `nbt_remote`, `nbt_knob`, `nbt_cluster`, `nbt_hwvideo`, `decode_runner`.
They were present in the archive but the boot service never extracted them because the SWIP lacked
the bootstrap loader (`libNbtAndroidAuto.so`) and manifest (`NbtAndroidAuto.manifest`).

**Key rules:**
- A full archive does NOT prove a full installed slot.
- Successful build + host tests do NOT prove successful USB installation.
- Always verify the actual car state with the SSH command above after installation.

## Wireless AA / Bluetooth status

BT SDP registration cycle (`ERROR_DEFAULT` → deregister → re-register → `ERROR_NONE`) observed in
logs. This is normal startup behavior, not a confirmed defect.

**Block 3 patch applied** (aa_bt.c, nbt_native_service.c):
- SDP discovery refresh when a ticked phone connects and AP is ready.
- Discovery limited to 5 attempts with increasing delays (3, 6, 12, 24, 30 s).
- Late phone requests accepted after the discovery cap.
- Permission rechecked on connect answer (tick revoked between request and answer → disconnect).
- Race condition fix: GCF call IDs published under the mutex before an incoming request can take it.
- `deregister_answer()` keeps the lock across `gcf_call(REGISTER_AA)` to prevent ID race.
- Stale connect answers ignored (ID mismatch guard in `connect_answer()`).
- 180-second passive pairing window: btlink runs during initial stick pairing even before a phone
  is ticked, so AAW SDP is visible for the phone's first scan.
- GCF parser (`gcf_quoted()`) handles double-quoted, unquoted, and overflow values; rejects empty
  and unknown address formats instead of serving them without a tick check.
- `iap_ask()` suppressed when AA connect or worker is in progress (prevents AA/iAP competition).
- `wifi_diag_update()` moved into `report()` to keep diagnostics current during wait states.

Wireless AA functionality **not verified on the car** — vehicle test pending.

## Wi-Fi installation

Wi-Fi installer (`installer/wifi/`) delivers a Termux-compatible ZIP for over-the-air updates
via the RTL8812BU access point. Confirmed working on the car (2026-12-31, Slot B, 38/38 files).

**Mandatory regression requirements for all Wi-Fi releases:**

| Requirement | Detail |
|-------------|--------|
| SSH login | `admin`, port 8000, IP 192.168.105.1 |
| UID | `admin` has UID 0 on this NBT; `id -u` returns leading whitespace — normalize before comparing |
| Missing commands | `printf` and `sync` are absent on this QNX 6.5; use `echo` and atomic rename |
| Hardcoded versions | Prohibited; read from payload, not from previous release constants |
| Identical credentials | `install.sh` and `verify.sh` must use the same SSH user (default: `admin`) |
| Running slot guard | Writing to the running slot is prohibited; `running=b` → safe stop, tell user to switch to A |
| File verification | All 38 slot files must be transferred and independently read back for byte comparison |
| Critical binaries | `nbt_remote`, `nbt_knob`, `nbt_cluster`, `nbt_hwvideo`, `decode_runner` — their absence is NO-GO |
| Final ZIP test | Verify from the extracted archive, not from the build tree |
| QUEUED ≠ APPLIED | A successful `request` file does not prove the boot service applied it |
| Proven ≠ AA working | A proven slot means 2 min without crash, not a working AA session |

**QNX shell compatibility:** remote commands must work in the limited QNX 6.5 shell. No GNU
coreutils, bash, Python, readelf, nm, or sha256sum on the car. Complex processing (SHA-256,
normalization) runs on the Termux side.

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
- `usbd_reset_device()` returns ENODEV (rc=19, QNX `errno.h`) on NBT Classic: the symbol exists but the driver returns an error. `native_service` adds a bounded extra delay after a failed reset before retrying. Physical cause of USB errors (CRC, timeout, stall) not determinable without car — cable/EMI hypothesis only.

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
