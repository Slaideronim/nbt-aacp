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

## Docker safety (permanent)

- Forbidden: `docker kill` / `docker rm -f` on more than one explicit ID, `docker system prune`, `docker container prune`,
  `docker image prune`, `docker volume prune`, any global cleanup, removing images or volumes that this task did not create.
- Never touch the containers `common_nginx`, `vaultwarden`, `devbox` (or any container not started by this task).
- Start project containers only with `--label project=nbt-aacp --name nbt-<purpose>-<id>` and record the name/ID in
  `.autonomous/STAGE1_PROGRESS.md`; stop/remove them only by that explicit name or ID after checking the label
  (`docker inspect -f '{{.Config.Labels.project}}' <id>` must print `nbt-aacp`). Prefer `docker run --rm`.

## Build infrastructure

| Component | Detail |
|-----------|--------|
| Host | ARM64 VM (kernel 6.8.0-1068-oracle) |
| Docker image | `nbt-final-builder:latest` (Debian Bookworm amd64, i386 multilib) |
| QNX SDK mount | Host `/tmp/qnx-rootfs/opt/qnx650` → container `/sdk/qnx` |
| QNX config mount | Host `/tmp/qnx-rootfs/etc/qnx` → container `/etc/qnx` |
| Source mount | Host `/tmp/nbt-usb-build` (isolated, per build) → container `/build` |
| SSH alias | `vmhost` → 172.17.0.1 (user slaideroot) |
| Cross-compiler | `qcc -V4.4.2,gcc_ntox86` |
| Emulation | QEMU user-mode `qemu-x86_64-static` |
| Git remote | `origin` = github-personal:Slaideronim/nbt-aacp, `upstream` = valinet/nbt-aacp |
| Branch | `feature/nbt-usb-branding-release` (base `feature/nbt-f15-stability`) |

## Quick build

Canonical, verified command lines: [BUILD_RUNBOOK.md](BUILD_RUNBOOK.md) (the release path is section 7 to 11 there).
Use an isolated build folder per build (`/tmp/nbt-usb-build`); never reuse or modify `/tmp/nbt-rc3-build`, `releases/`
or `release/`.

```bash
ssh vmhost 'docker run --rm --platform linux/amd64 \
    -v /tmp/nbt-usb-build:/build \
    -v /tmp/qnx-rootfs/opt/qnx650:/sdk/qnx \
    -v /tmp/qnx-rootfs/etc/qnx:/etc/qnx \
    -e NBT_QNX650=/sdk/qnx -e QNX_CONFIGURATION=/etc/qnx \
    -e QNX_HOST=/sdk/qnx/host/linux/x86 -e QNX_TARGET=/sdk/qnx/target/qnx6 \
    -e SOURCE_DATE_EPOCH=<commit time, git log -1 --format=%ct> \
    nbt-final-builder:latest \
    bash -c "chmod 777 /sdk/qnx/license/ /etc/qnx/license/ 2>/dev/null; \
      git config --global --add safe.directory /build && cd /build && \
      python3 scripts/build_all.py --jobs 1 --final"'
```

(`sudo -n docker` on the build host.) `--jobs 1` is required.

## USB release package: one entry point

```bash
python3 scripts/build_usb_release.py --built build/qnx-build-<timestamp>      # committed clean HEAD => +CLEAN
python3 scripts/build_usb_release.py --built build/qnx-build-<timestamp> --allow-dirty   # test build => +DIRTY-<id>
```

It builds three packages (`clean-install`, `update`, `uninstall`), checks each finished `UPD12345.BIN` with the
independent `installer/verify_usb_package.py` against the build output, runs the clean package through the production
boot service on an isolated filesystem and refuses (non-zero, no output left) on anything wrong. The lists it checks
are in `installer/usb_inventory.py` (38 slot files incl. `version`, 22 mandatory, 5 runtime files, loader + manifest).
Do not call `make_payload.py` + `nbt_aa_installer.py --method usb` by hand for a release.

Two workflows, never silently equal (both write **slot B only**, never slot A, never SRM):

| | `clean` (stock NBT without AACP) | `update` (existing installation) |
|---|---|---|
| loader + manifest | yes (the build's; written directly and staged) | no (the car's existing ones stay) |
| needs | nothing | a loader that already has the boot service (v174 loader 13261 bytes has it) |
| request | `install b` | `install b` |

CLI: `python3 installer/nbt_aa_installer.py --cli install --method usb --drive <dir> --usb-workflow clean|update`
(`--upgrade` = `--usb-workflow update`; the workflow is mandatory for USB installs).

## USB install failure history (what is confirmed and what is not)

Confirmed from the repository (`docs/USB_INSTALLER_FROM_SCRATCH_RU.md` section 20 has the evidence):

- The boot service (`src/srm/aa_service.h`) is compiled **into the loader** `libNbtAndroidAuto.so`. It never extracts
  anything: BMW's SWIP extractor writes the tar below `/var`; the service only swaps the directories that are already
  staged (`NbtAndroidAutoUpdate/slot` -> `slot-b`) at the next iDrive start. So "the 5 binaries were not extracted
  because the SWIP lacked the bootstrap loader" (the earlier entry here) is **refuted**: an update package without the
  loader is applied by the loader already on the car if that loader has the service.
- Before 2026-12-31 the service checked only `libNbtAndroidAutoMain.so` before swapping a slot. Any staged directory
  that had that one file, but lacked binaries, became the slot (and the 2-minute proof marked it proven).
- `release/UPD12345.BIN` (built 2026-12-31 14:49, after that fix) still carried the 13261-byte loader (the same bytes as
  FINAL-118acb62 of 2026-12-30, i.e. a loader without the completeness check), not the loader the repo's own build
  makes (13935 bytes in the rc3 build folder). A car running that loader never had the 22-file staging check; the only
  guards left on such a car are `boot.sh` (7 files) and the proof thread.
- `releases/2026.12.31` was an SRM package (guard + `srm.cfg` under `/opt/sys`): not a valid release (P0).

Stage 1 additions (host-tested only, VEHICLE VALIDATION PENDING): the service now refuses a staged slot without a matching `release.inv`
(the January service accepted 16 of 38 single-file-missing variants: every file outside its 22-name list), never replaces slot A, the
selected or the running slot, and never writes `/var/opt/sys`. These guarantees exist only on a car whose loader is this build's; a car
with the historical 13261-byte loader has none of them (see `docs/USB_INSTALLER_FROM_SCRATCH_RU.md` section 26, `docs/STAGE1_RC4_COMPARISON.md`).

Not established (hypotheses, vehicle logs needed): why exactly `nbt_remote`, `nbt_knob`, `nbt_cluster`, `nbt_hwvideo`,
`decode_runner` (five consecutive entries of the tar) were absent from RC4's slot B; what makes a reboot loop while a
USB stick is in (candidates: the extractor re-running with the stick left in, the runtime handling of the stick);
whether the extractor keeps going after a failed write.

Key rules:
- A full archive does NOT prove a full installed slot; a successful build + host tests do NOT prove a USB install.
  Status words: SOFTWARE VERIFIED / VEHICLE VALIDATION PENDING.
- Verify the actual car state (read-only) after installation; the commands are in `docs/USB_INSTALLER_FROM_SCRATCH_RU.md`
  section 18.
- The slot crash-guard (`unproven` mark, 2 minutes) is NOT a rollback and is not claimed to be one.

## USB install verification (read-only SSH)

After USB installation, verify the actual slot on the car:

```bash
ssh root@<ip> 'cat /var/opt/hmi/data/rw/NbtAndroidAutoRT/slot && echo && \
  cat /var/opt/hmi/data/rw/NbtAndroidAutoRT/slot-b/version && \
  ls -la /var/opt/hmi/data/rw/NbtAndroidAutoRT/slot-b/ && \
  ls -la /var/opt/hmi/data/rw/Plugins/NbtAndroidAuto/'
```

Mandatory slot files (all must exist with non-zero size, 22): `libNbtAndroidAutoMain.so`, `boot.sh`, `native_service`,
`oneplus_native`, `nbt_knob`, `nbt_hwvideo`, `nbt_cluster`, `decode_runner`, `accessory_window`, `fifo_http`,
`nbt_decoder`, `nbt_carplay`, `nbt_wifi`, `nbt_btlink`, `nbt_iapgate`, `nbt_remote`, `nbt_keygen`, `nbt_reset`,
`dropbear`, `sftp-server`, `nbt_hmi_peek`, `libnbt_a2i_shim.so` (= `aa_svc_dir_complete()`; a file installed by
the service adds `activated`).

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
via the RTL8812BU access point. An earlier version of these scripts was reported working on the car (2026-12-31, Slot B,
38/38 files); the scripts changed since (compatible-loader list, no hardcoded Slot A version, `check.sh`, `logs.sh`,
`common.sh`), so the current ones are **VEHICLE VALIDATION PENDING**.

Build it with `python3 scripts/build_wifi_package.py --built <build folder>` (fail-closed; version from the payload; output
`NBT-AACP-by-Slaider-WIFI.zip`, never overwritten). `installer/test_wifi_package.py` extracts the zip and runs the packaged
scripts against a simulated QNX (mock ssh + the production boot service); `installer/test_installer_wifi.sh` keeps the
hand-made edge cases. The shared loader/manifest on the car is never replaced: the scripts compare size and cksum with
`verify/plugin/COMPATIBLE.tsv` (v174 reference 13261 / 3286902679, manifests 1050 / 2347461876 and 1026 / 314588330, and
this build's own) and stop when the car's is not listed.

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

## Release folder (one command) and ABI gate

```bash
python3 scripts/assemble_release.py --built build/fetched-<timestamp>      # releases/<VERSION>/: USB, WIFI, RECOVERY, DOCS, SHA256SUMS
python3 scripts/check_abi.py --built build/fetched-<timestamp>              # the ABI gate alone (pure Python; --readelf to cross-check)
```

`assemble_release.py` runs the ABI gate, both package builders, every test suite and the final re-verification; it refuses a
dirty tree, a stale build and any existing `releases/<VERSION>` (`releases/` is git-ignored: artifacts stay untracked). The
ABI gate is also inside `build_usb_release.py` and `build_wifi_package.py`.

## ABI verification (manual equivalents of `scripts/check_abi.py`)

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

Order at start (this branch's loader): the stick is checked before a pending install/uninstall request, which then stays pending. The historical
loader applied the request first. Emergency disable is not a rollback; uninstall is not a restoration of v174 (this branch's service keeps
`slot-a` and `/var/opt/sys`; the historical loader's uninstall deletes slot A too).

SSH access is **not available** while AACP is disabled (dropbear is started by boot.sh).
To disable without a USB stick: `touch /var/opt/hmi/data/rw/NbtAndroidAutoRT/disabled` via SSH
while AACP is still running.

## Slot safety

- A newly installed slot starts as `unproven`. If the plugin crashes within 2 minutes, the next
  boot tries the other slot. This is a crash guard, not an automatic rollback: a slot that runs
  for 2 minutes without crashing is marked proven and stays selected.
- OEM slot A (v174) is never modified by this branch; only slot B is written. The boot service (this branch's loader) also refuses to replace the
  selected or the running slot: to update slot B, first choose slot A (About page). Historical-loader cars have no such protection.
