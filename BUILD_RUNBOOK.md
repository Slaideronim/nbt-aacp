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
bash installer/test_installer_wifi.sh          # the Wi-Fi installer scripts on hand-made packages (107 checks)
python3 installer/test_wifi_package.py         # the Wi-Fi zip built, extracted and run against a simulated QNX
python3 installer/test_abi_gate.py             # the ABI gate
python3 installer/test_assemble_release.py     # the release assembler
python3 installer/test_branding.py             # branding and the version display rule
```

## Which guarantee applies in which configuration (Stage 1 P0)

The boot service is compiled into the loader that is already on the car, so a package adds the guarantees below only by carrying this
build's loader. Status: SOFTWARE VERIFIED / VEHICLE VALIDATION PENDING.

| Configuration | Guarantees |
|---|---|
| `clean-install`, stock NBT, this build's loader | `release.inv` gate (38 files: present, non-empty, size + SHA-256, executable, one release, no stray ELF), slot A / selected / running slot never replaced, no `/var/opt/sys` write, `disable_aacp.txt` before a pending request, `uninstall` keeps slot A |
| `update`, car runs this build's loader | the same |
| `update`, car runs the historical loader (13261 B, cksum 3286902679, manifest 1050 / 2347461876) | NONE of them (that loader checks at most the main library, ignores `release.inv`, applies the request before the stick, and its uninstall deletes the whole `NbtAndroidAutoRT` including slot A). Left: the byte-exact gate at build time, `boot.sh` slot check, unproven/proven mark, read-only verification after the install. Not labelled safe |
| `uninstall` | this build's loader: removes our files except `slot-a`, not a restoration of v174, `/var/opt/sys` untouched; historical loader: also deletes slot A |

`build_usb_release.py` writes this as `README-CONFIGURATIONS.txt`, `RELEASE-MANIFEST.json` (`configurations`, `status`) and the first line of
`VERIFY-REPORT.txt`; the installer prints a NOTE for the update and uninstall workflows. Details (Russian): `docs/USB_INSTALLER_FROM_SCRATCH_RU.md` section 26.
The slot folder carries `release.inv` (39 entries in the tar: 38 slot files + inventory); `make_payload.py` and `staged_entries()` both build it with
`usb_inventory.build_inventory()`. Host test of the service (includes SHA-256 vectors, 38 files x 5 kinds of damage, protection rules):
`gcc -O2 -Wall -Wextra -fsanitize=address,undefined src/srm/test_aa_service_host.c -o /tmp/tsvc && /tmp/tsvc`; reproduce the January service's
16-of-38 acceptance with `-DOLD_HEADER='"<old aa_service.h>"'` (see the test header).

## USB workflows (summary)

| | `clean-install` | `update` | `uninstall` |
|---|---|---|---|
| for | stock NBT without AACP | existing installation with a loader that has the boot service | remove everything |
| loader + manifest | written and staged | not carried (the car's stay) | - |
| request | `install b` | `install b` | `uninstall` |
| slot A, SRM, `/var/opt/sys` | never touched | never touched | our folders; slot A and `/var/opt/sys` untouched only with this build's loader |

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

Builds `NBT-AACP-by-Slaider-WIFI.zip` (slot B over the BMW Wi-Fi from Termux on Android) with one fail-closed command:

```bash
python3 scripts/build_wifi_package.py --built build/fetched-<timestamp>           # clean HEAD (or --allow-dirty: test build)
python3 scripts/build_wifi_package.py --built build/fetched-<timestamp> --verify build/wifi-release/NBT-AACP-by-Slaider-WIFI.zip \
        --version <technical version>                                              # re-check a finished zip
```

The version comes from the payload `make_payload.py` builds (same honest version as the USB release). The zip holds
`install.sh check.sh status.sh verify.sh logs.sh common.sh README-RU.txt FILES.tsv MANDATORY.txt SHA256SUMS`, `slot/` (38
files), `verify/plugin/` (this build's loader and manifest plus `COMPATIBLE.tsv`, the documented compatible shared files:
the v174 reference loader 13261 B / cksum 3286902679, manifests 1050 B / 2347461876 and 1026 B / 314588330, and this build's)
and `verify/rt/` (the shared Wi-Fi runtime files). The scripts never write the shared loader; they stop when the car's loader
or manifest is not on the list. The builder re-reads the finished zip, compares every file with its source, extracts it and
runs `sha256sum -c` and `bash -n`; output is never overwritten and nothing is left on failure. The zip contains the owner's
`slot/remote.conf`: keep it private (`*.zip` and `releases/` are ignored by git).

Tests that EXTRACT the zip and run the packaged scripts against a simulated QNX (mock ssh + the production boot service):
`python3 installer/test_wifi_package.py` (about 4 minutes). Hand-made edge cases: `bash installer/test_installer_wifi.sh`.
User text: `docs/WIFI_INSTALLATION_RU.md`, `installer/wifi/README-RU.txt`.

## 5. One command: the release folder

```bash
python3 scripts/assemble_release.py --built build/fetched-<timestamp>                    # clean HEAD: releases/<VERSION>/
python3 scripts/assemble_release.py --built build/fetched-<timestamp> --reference-loader <13261-byte file>   # + USB/install-reference-loader/
python3 scripts/assemble_release.py --built build/fetched-<timestamp> --allow-dirty --skip-tests             # test build only
```

It runs the ABI gate, both package builders, **every test suite** (about 12 minutes), builds `releases/<VERSION>/`
(`USB/{install,update,uninstall}`, `WIFI/`, `RECOVERY/`, `DOCS/`, `SHA256SUMS`), and verifies the result again from its final
place. It refuses a dirty tree (without `--allow-dirty`), a stale build, an ABI failure, a failing or skipped test, and any
existing `releases/<VERSION>`; it never writes into `releases/2026.12.31` or `releases/FINAL-118acb62`. `releases/` is ignored
by git, so the artifacts stay untracked. `DOCS/TEST_REPORT.md` and `DOCS/BUILD_PROVENANCE.md` are generated from measured data.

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

One automated gate, pure Python (no binutils needed; runs in the builder container, on the build host and in the dev
container). It is part of `build_usb_release.py`, `build_wifi_package.py` and `assemble_release.py` (a build that fails it
yields no package):

```bash
python3 scripts/check_abi.py --built build/qnx-build-<timestamp>              # or --programs <dir>; add --readelf to cross-check
```

It checks every ELF in `programs/`: 32-bit Intel 80386; executables use the interpreter `/usr/lib/ldqnx.so.2`; `DT_NEEDED`
is a subset of `libc.so.3 libm.so.2 libsocket.so.3 libusbdi.so.2 libcpp.so.4 libz.so.2`; the iDrive plugin
`libNbtAndroidAutoMain.so` needs exactly `libAppFramework.A.so libCoreFramework.A.so libcpp-ne.so.4 libc.so.3`; the loader
`libNbtAndroidAuto.so` needs nothing; no undefined `bmw::Parcel::Parcel(int)` (`_ZN3bmw6ParcelC1Ei`/`C2Ei`, absent on the
F15's libCoreFramework); every mandatory binary is a non-empty ELF. The manual equivalents:

```bash
file programs/nbt_wifi programs/nbt_remote programs/libNbtAndroidAutoMain.so
readelf -d programs/libNbtAndroidAutoMain.so | grep NEEDED
readelf -s programs/libNbtAndroidAutoMain.so | grep ParcelC1Ei     # must print nothing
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
