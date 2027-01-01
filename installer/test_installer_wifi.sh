#!/usr/bin/env bash
# Tests for the NBT AACP Wi-Fi Termux installer (install.sh, verify.sh, status.sh).
# Exercises the scripts against a mock QNX SSH environment.
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
#   bash installer/test_installer_wifi.sh
set -Euo pipefail

PASS=0 FAIL=0 SKIP=0
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
WIFI_DIR="$SCRIPT_DIR/wifi"
TR=$(mktemp -d /tmp/nbt-wifi-test.XXXXXX)
QR="$TR/qnx-fs"
PKG="$TR/pkg"
ORIG_PATH="$PATH"

A_VER='2026.12.27.174-f564d09d+CLEAN'
B_VER='2026.12.31-TEST-aaaaaaaa-WIFI'
RP='/var/opt/hmi/data/rw'
PP="$RP/NbtAndroidAutoRT"
UP="$RP/NbtAndroidAutoUpdate"
LP="$RP/Plugins/NbtAndroidAuto"
IP='/fs/ram3/nbt-aa-slot-info'

MOCK_UID=' 0'
MOCK_FREE=131072

check() { if (( $1 )); then echo "  PASS $2"; ((++PASS)); else echo "  FAIL $2"; ((++FAIL)); fi; }
cleanup() { rm -rf "$TR"; }
trap cleanup EXIT

FILES_TSV='700	native_service
700	oneplus_native
700	nbt_knob
700	nbt_hwvideo
700	decode_runner
700	nbt_cluster
700	nbt_remote
700	accessory_window
700	fifo_http
600	cert.pem
600	key.pem
600	ca.pem
700	boot.sh
700	restart.sh
700	web-server.sh
700	gpu-watch.sh
700	a2i-shim.sh
755	libNbtAndroidAutoMain.so
644	NbtAndroidAuto.xml
644	NbtAndroidAuto_ALL_Texts.zip
644	NbtAndroidAuto_ALL_Images.zip
700	nbt_reset
700	nbt_hmi_peek
700	nbt_decoder
644	nbt_notice.font
700	nbt_carplay
700	nbt_keygen
700	dropbear
700	sftp-server
644	dropbear.LICENSE
644	sftp-server.LICENCE
700	nbt_wifi
700	nbt_iapgate
700	nbt_btlink
755	libnbt_a2i_shim.so
755	libnbt_aa_hook.so
600	remote.conf
644	version
644	release.inv'

# --- Write QNX helper (sourced by mock SSH for command overrides) ---
# --- The mock ssh and the simulated QNX commands live in installer/wifi_testkit/ (shared with test_wifi_package.py) ---
write_mock_ssh() {
  mkdir -p "$TR/bin"
  cp "$SCRIPT_DIR/wifi_testkit/ssh" "$SCRIPT_DIR/wifi_testkit/qnx_helper.sh" "$TR/bin/"
  chmod +x "$TR/bin/ssh"
}

# --- Setup QNX filesystem ---
setup_qnx() {
  rm -rf "$QR" 2>/dev/null || true
  mkdir -p "$QR$PP/slot-a" "$QR$PP/slot-b" "$QR$LP" "$QR/fs/ram3" "$QR$PP/wifi-firmware"
  command printf 'running=a\nselected=a' > "$QR$IP"
  echo a > "$QR$PP/slot"
  echo "$A_VER" > "$QR$PP/slot-a/version"
  echo 'old-version' > "$QR$PP/slot-b/version"
  echo "MOCK_LOADER" > "$QR$LP/libNbtAndroidAuto.so"
  echo "MOCK_MANIFEST" > "$QR$LP/NbtAndroidAuto.manifest"
  echo "MOCK_WIFI" > "$QR$PP/wifi.conf.default"
  echo "MOCK_RTL" > "$QR$PP/wifi-firmware/rtl8821aufw.bin"
  echo "MOCK_RTW" > "$QR$PP/wifi-firmware/rtw8822b_fw.bin"
  rm -rf "$QR$UP" "$QR${UP}".wifi-*
}

# --- Setup package ---
setup_pkg() {
  rm -rf "$PKG"
  mkdir -p "$PKG/slot" "$PKG/verify/plugin" "$PKG/verify/rt/wifi-firmware"
  cp "$WIFI_DIR/install.sh" "$WIFI_DIR/verify.sh" "$WIFI_DIR/status.sh" "$WIFI_DIR/check.sh" "$WIFI_DIR/logs.sh" \
     "$WIFI_DIR/common.sh" "$PKG/"
  printf '%s\n' native_service oneplus_native nbt_knob nbt_hwvideo decode_runner nbt_cluster nbt_remote accessory_window \
     fifo_http boot.sh libNbtAndroidAutoMain.so nbt_reset nbt_hmi_peek nbt_decoder nbt_carplay nbt_keygen dropbear \
     sftp-server nbt_wifi nbt_iapgate nbt_btlink libnbt_a2i_shim.so > "$PKG/MANDATORY.txt"
  echo "$FILES_TSV" > "$PKG/FILES.tsv"
  while IFS=$'\t' read -r mode name; do
    echo "BIN_${name}_v2" > "$PKG/slot/$name"
  done <<< "$FILES_TSV"
  echo "$B_VER" > "$PKG/slot/version"
  cp "$QR$LP/libNbtAndroidAuto.so" "$PKG/verify/plugin/"
  cp "$QR$LP/NbtAndroidAuto.manifest" "$PKG/verify/plugin/"
  cp "$QR$PP/wifi.conf.default" "$PKG/verify/rt/"
  cp "$QR$PP/wifi-firmware/rtl8821aufw.bin" "$PKG/verify/rt/wifi-firmware/"
  cp "$QR$PP/wifi-firmware/rtw8822b_fw.bin" "$PKG/verify/rt/wifi-firmware/"
  # the documented compatible shared files (the package's own reference copies are the mock car's)
  local s z
  { read -r s z _ < <(cksum "$PKG/verify/plugin/libNbtAndroidAuto.so"); printf 'loader\t%s\t%s\tmock loader\n' "$z" "$s"
    read -r s z _ < <(cksum "$PKG/verify/plugin/NbtAndroidAuto.manifest"); printf 'manifest\t%s\t%s\tmock manifest\n' "$z" "$s"
    printf 'loader\t13261\t3286902679\tv174 reference\n'; } > "$PKG/verify/plugin/COMPATIBLE.tsv"
  (cd "$PKG" && find slot/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
}

setup_state() {
  local sd="$TR/mock-state"
  rm -rf "$sd"; mkdir -p "$sd"
  echo "$QR" > "$sd/qnx_root"
  echo admin > "$sd/expected_user"
  echo "$MOCK_UID" > "$sd/uid"
  echo QNX > "$sd/uname_s"
  echo 6.5.0 > "$sd/uname_r"
  echo "$MOCK_FREE" > "$sd/free_kb"
  echo 0 > "$sd/fail_after"
  echo 0 > "$sd/call_count"
  echo "" > "$sd/fail_on_pattern"
  # a healthy car: native_service is a running process (tests that need pidin missing or other output override this)
  printf '     pid tid name\n       1   1 procnto\n   4100   1 /var/opt/hmi/data/rw/NbtAndroidAutoRT/slot-b/native_service\n' > "$sd/pidin_output"
  echo "$sd"
}

run_install() {
  local ans="${1-INSTALL B}" sd
  sd=$(setup_state)
  if [[ -n "${MOCK_FAIL_AFTER:-}" ]]; then echo "$MOCK_FAIL_AFTER" > "$sd/fail_after"; fi
  if [[ -n "${MOCK_FAIL_PATTERN:-}" ]]; then echo "$MOCK_FAIL_PATTERN" > "$sd/fail_on_pattern"; fi
  PATH="$TR/bin:$ORIG_PATH" MOCK_STATE_DIR="$sd" NBT_SSH_USER="${NBT_SSH_USER:-admin}" \
    bash -c 'cd "$1" && echo "$2" | bash install.sh' _ "$PKG" "$ans" 2>&1 || return $?
}

run_verify() {
  local sd
  sd=$(setup_state)
  PATH="$TR/bin:$ORIG_PATH" MOCK_STATE_DIR="$sd" NBT_SSH_USER="${NBT_SSH_USER:-admin}" \
    bash -c 'cd "$1" && bash verify.sh' _ "$PKG" 2>&1 || return $?
}

run_status() {
  local sd
  sd=$(setup_state)
  PATH="$TR/bin:$ORIG_PATH" MOCK_STATE_DIR="$sd" NBT_SSH_USER="${NBT_SSH_USER:-admin}" \
    bash -c 'cd "$1" && bash status.sh' _ "$PKG" 2>&1 || return $?
}

reset() {
  MOCK_UID=' 0'; MOCK_FREE=131072
  MOCK_FAIL_AFTER=''; MOCK_FAIL_PATTERN=''
  unset NBT_SSH_USER 2>/dev/null || true
  setup_qnx; setup_pkg
}

# Set up verify-ready QNX state (Slot B running, files installed)
setup_verify_ready() {
  command printf 'running=b\nselected=b' > "$QR$IP"
  echo b > "$QR$PP/slot"
  echo "$B_VER" > "$QR$PP/slot-b/version"
  rm -rf "$QR$UP"
  while IFS=$'\t' read -r mode name; do
    cp "$PKG/slot/$name" "$QR$PP/slot-b/$name"
    chmod "$mode" "$QR$PP/slot-b/$name"
  done < "$PKG/FILES.tsv"
}

# ================================================================
echo "NBT AACP Wi-Fi Installer Tests"
echo "==============================="
echo ""
write_mock_ssh

# --- install.sh basic tests ---

echo "Test 1: SSH login as admin"
reset
out=$(run_install 2>&1) || true
check "$(echo "$out" | grep -c 'QUEUED OK')" "install.sh succeeds with admin user"

echo "Test 2: UID 0"
reset; MOCK_UID='0'; out=$(run_install 2>&1) || true
check "$(echo "$out" | grep -c 'QUEUED OK')" "UID=0 accepted"

echo "Test 3: UID ' 0' (leading space)"
reset; MOCK_UID=' 0'; out=$(run_install 2>&1) || true
check "$(echo "$out" | grep -c 'QUEUED OK')" "UID=' 0' accepted"

echo "Test 4: UID with CRLF"
reset; MOCK_UID=$' 0\r\n'; out=$(run_install 2>&1) || true
check "$(echo "$out" | grep -c 'QUEUED OK')" "UID with CRLF accepted"

echo "Test 5: UID 1000 rejected"
reset; MOCK_UID='1000'; rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "fails with UID=1000"

echo "Test 6: empty UID rejected"
reset; MOCK_UID=''; rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "fails with empty UID"

echo "Test 7: running=b rejected"
reset
command printf 'running=b\nselected=b' > "$QR$IP"; echo b > "$QR$PP/slot"
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "fails when running=b"
check "$(echo "$out" | grep -ci 'slot a\|running.*b\|switch')" "advises Slot A"

echo "Test 8: mixed selected/running rejected"
reset; command printf 'running=a\nselected=b' > "$QR$IP"
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "fails when selected!=running"

echo "Test 9: B version not hardcoded"
reset; echo 'old-build' > "$QR$PP/slot-b/version"
out=$(run_install 2>&1) || true
check "$(echo "$out" | grep -c 'QUEUED OK')" "no hardcoded B version check"

echo "Test 10: insufficient space"
reset; MOCK_FREE=32768; rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "fails with low space"

echo "Test 11: missing slot file"
reset; rm "$PKG/slot/native_service"
(cd "$PKG" && find slot/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "fails when file missing from package"

echo "Test 12: corrupted file"
reset; echo CORRUPT > "$PKG/slot/boot.sh"
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "SHA256SUMS catches corruption"

echo "Test 13: existing pending update"
reset; mkdir -p "$QR$UP/slot"; echo 'install b' > "$QR$UP/request"
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "fails with pending update"

echo "Test 14: symlink at U"
reset; ln -s /tmp "$QR$UP"
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "fails with symlink"

echo "Test 15: user cancellation"
reset
rc=0; out=$(run_install "" 2>&1) || rc=$?
check "$((rc==0))" "clean exit on cancel"
check "$(echo "$out" | grep -ci cancel)" "shows cancel message"

echo "Test 16: full success verifies request"
reset
out=$(run_install 2>&1) || true
check "$(echo "$out" | grep -c 'QUEUED OK')" "QUEUED OK"
req=$(cat "$QR$UP/request" 2>/dev/null | tr -d '\r')
t16_req=0; [[ "$req" == 'install b' ]] && t16_req=1
check "$t16_req" "request = 'install b'"
sz=$(wc -c < "$QR$UP/request" 2>/dev/null | tr -d ' ')
check "$((sz==10))" "request is 10 bytes"

# --- install.sh: each critical binary missing ---

for bin in nbt_remote nbt_knob nbt_cluster nbt_hwvideo decode_runner; do
  echo "Test: missing critical binary $bin"
  reset; rm "$PKG/slot/$bin"
  (cd "$PKG" && find slot/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
  rc=0; out=$(run_install 2>&1) || rc=$?
  check "$((rc!=0))" "fails when $bin missing"
done

# --- install.sh: SSH failure scenarios ---

echo "Test 20: SSH failure during transfer"
reset; MOCK_FAIL_PATTERN='cat >.*slot/nbt_cluster\.tmp'
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "fails on SSH error mid-transfer"
t20_exists=0; [[ -d "$QR$UP" ]] && t20_exists=1
check "$((t20_exists==0))" "no NbtAndroidAutoUpdate after transfer failure"

echo "Test 21: SSH failure during final readback"
reset; MOCK_FAIL_PATTERN='cat.*\.wifi-.*slot/version'
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "fails on SSH error during readback"

echo "Test 22: SSH failure before publication (on mv to final)"
reset; MOCK_FAIL_PATTERN="mv.*request\.tmp.*request.*test ! -e"
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "fails before publication"
t22_exists=0; [[ -d "$QR$UP" ]] && t22_exists=1
check "$((t22_exists==0))" "NbtAndroidAutoUpdate not created"

echo "Test 23: SSH failure on post-publish readback"
reset; MOCK_FAIL_PATTERN="cat.*NbtAndroidAutoUpdate/request"
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "nonzero exit on post-publish failure"
t23_req=0; [[ -f "$QR$UP/request" ]] && t23_req=1
check "$t23_req" "pending request preserved"
check "$(echo "$out" | grep -ci 'do not reboot\|do NOT reboot\|status\.sh')" "warns not to reboot"

# --- verify.sh tests ---

echo "Test 26: verify.sh full success (proven)"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc==0))" "verify.sh succeeds when proven"
check "$(echo "$out" | grep -c 'SLOT B PROVEN: yes')" "reports proven"
check "$(echo "$out" | grep -c 'Verified: 39/39')" "39/39 verified"

echo "Test 27: verify.sh not proven exits 2"
reset; setup_verify_ready
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc==2))" "exits 2 when not proven"
check "$(echo "$out" | grep -c 'not yet')" "reports not yet proven"

echo "Test 28: verify.sh pending update exists"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
mkdir -p "$QR$UP"; echo 'something' > "$QR$UP/request"
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc!=0))" "fails when update still pending"

echo "Test 29: verify.sh slot-info without trailing newline"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
command printf 'running=b\nselected=b' > "$QR$IP"
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc==0))" "handles slot-info without trailing newline"
check "$(echo "$out" | grep -c 'Verified: 39/39')" "39/39 despite no trailing newline"

echo "Test 30: verify.sh changed loader"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
echo "DIFFERENT_LOADER" > "$QR$LP/libNbtAndroidAuto.so"
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc!=0))" "fails when loader changed"
check "$(echo "$out" | grep -ci 'loader\|mismatch')" "reports loader mismatch"

echo "Test 31: verify.sh 38-entry FILES.tsv"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
head -38 <<< "$FILES_TSV" > "$PKG/FILES.tsv"
(cd "$PKG" && find slot/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc!=0))" "fails with 38 entries (release.inv dropped)"
check "$(echo "$out" | grep -ci '38\|expected 39')" "reports wrong count"

echo "Test 32: verify.sh duplicate entries (38 lines, 37 unique)"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
# Replace last line (version) with a duplicate of native_service: 38 lines, 37 unique
head -38 <<< "$FILES_TSV" > "$PKG/FILES.tsv"
echo "700	native_service" >> "$PKG/FILES.tsv"
(cd "$PKG" && find slot/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc!=0))" "fails with duplicate entries"
check "$(echo "$out" | grep -ci 'duplicate')" "reports duplicate"

echo "Test 33: verify.sh wrong B version on car"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
echo "WRONG-VERSION" > "$QR$PP/slot-b/version"
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc!=0))" "fails with version mismatch"

echo "Test 34: verify.sh wrong slot (running=a)"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
command printf 'running=a\nselected=a' > "$QR$IP"
echo a > "$QR$PP/slot"
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc!=0))" "fails when not running slot B"

# --- status.sh tests ---

echo "Test 35: status.sh empty pending directory"
reset
mkdir -p "$QR$UP"
rc=0; out=$(run_status 2>&1) || rc=$?
check "$(echo "$out" | grep -c 'INCOMPLETE')" "reports INCOMPLETE"
check "$(echo "$out" | grep -ci 'Do NOT reboot\|STOP')" "warns not to reboot"

echo "Test 36: status.sh missing request file"
reset
mkdir -p "$QR$UP/slot"
rc=0; out=$(run_status 2>&1) || rc=$?
check "$(echo "$out" | grep -c 'INCOMPLETE')" "reports INCOMPLETE for dir without request"

echo "Test 37: status.sh incorrect request content"
reset
mkdir -p "$QR$UP/slot"
echo "install a" > "$QR$UP/request"
while IFS=$'\t' read -r mode name; do
  echo "BIN_${name}_v2" > "$QR$UP/slot/$name"
done <<< "$FILES_TSV"
echo "$B_VER" > "$QR$UP/slot/version"
rc=0; out=$(run_status 2>&1) || rc=$?
check "$(echo "$out" | grep -c 'INVALID')" "reports INVALID for wrong request"

echo "Test 38: status.sh valid pending"
reset
mkdir -p "$QR$UP/slot"
command printf 'install b\n' > "$QR$UP/request"
while IFS=$'\t' read -r mode name; do
  echo "BIN_${name}_v2" > "$QR$UP/slot/$name"
done <<< "$FILES_TSV"
echo "$B_VER" > "$QR$UP/slot/version"
rc=0; out=$(run_status 2>&1) || rc=$?
check "$(echo "$out" | grep -c 'pending-update: VALID')" "reports VALID"

echo "Test 39: status.sh no pending"
reset
rc=0; out=$(run_status 2>&1) || rc=$?
check "$(echo "$out" | grep -c 'pending-update: NO')" "reports NO"
check "$(echo "$out" | grep -c 'Ready for install')" "shows ready guidance"

echo "Test 40: status.sh running=b proven"
reset
command printf 'running=b\nselected=b' > "$QR$IP"
echo b > "$QR$PP/slot"
touch "$QR$PP/slot-b/proven"
rc=0; out=$(run_status 2>&1) || rc=$?
check "$(echo "$out" | grep -c 'running Slot B')" "detects running=b"
check "$(echo "$out" | grep -c 'proven')" "mentions proven"

# --- Regression tests ---

echo "Regression R1: 38 unrelated files in staging must not be VALID"
reset
mkdir -p "$QR$UP/slot"
command printf 'install b\n' > "$QR$UP/request"
while IFS=$'\t' read -r mode name; do
  echo "WRONG_CONTENT_$RANDOM" > "$QR$UP/slot/$name"
done <<< "$FILES_TSV"
echo "$B_VER" > "$QR$UP/slot/version"
rc=0; out=$(run_status 2>&1) || rc=$?
check "$((rc!=0))" "nonzero exit"
r1_valid=0; echo "$out" | grep -q 'pending-update: VALID' && r1_valid=1
check "$((r1_valid==0))" "not VALID"
check "$(echo "$out" | grep -c 'checksum mismatch\|ERROR')" "reports errors"

echo "Regression R2: nbt_btlink replaced must report checksum mismatch"
reset
mkdir -p "$QR$UP/slot"
command printf 'install b\n' > "$QR$UP/request"
while IFS=$'\t' read -r mode name; do
  cp "$PKG/slot/$name" "$QR$UP/slot/$name"
done <<< "$FILES_TSV"
echo "$B_VER" > "$QR$UP/slot/version"
echo "REPLACED_BINARY" > "$QR$UP/slot/nbt_btlink"
rc=0; out=$(run_status 2>&1) || rc=$?
check "$((rc!=0))" "nonzero exit"
r2_valid=0; echo "$out" | grep -q 'pending-update: VALID' && r2_valid=1
check "$((r2_valid==0))" "not VALID"
check "$(echo "$out" | grep -c 'checksum mismatch.*nbt_btlink\|mismatch.*nbt_btlink')" "reports nbt_btlink mismatch"

echo "Regression R3: verify.sh native_service not running after boot"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
sd=$(setup_state)
printf 'pid tid name\n 1   1 procnto\n 2   1 boot.sh\n 3   1 dropbear\n' > "$sd/pidin_output"
rc=0; out=$(PATH="$TR/bin:$ORIG_PATH" MOCK_STATE_DIR="$sd" NBT_SSH_USER=admin \
  bash -c 'cd "$1" && bash verify.sh' _ "$PKG" 2>&1) || rc=$?
check "$((rc!=0))" "fails when native_service absent"
check "$(echo "$out" | grep -c 'native_service.*not running\|native_service.*NOT FOUND')" "reports native_service missing"

echo "Regression R4: verify.sh native_service running succeeds"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
sd=$(setup_state)
printf 'pid tid name\n 1   1 procnto\n 2   1 native_service\n 3   1 boot.sh\n' > "$sd/pidin_output"
rc=0; out=$(PATH="$TR/bin:$ORIG_PATH" MOCK_STATE_DIR="$sd" NBT_SSH_USER=admin \
  bash -c 'cd "$1" && bash verify.sh' _ "$PKG" 2>&1) || rc=$?
check "$((rc==0))" "succeeds when native_service running"
check "$(echo "$out" | grep -c 'SLOT B PROVEN: yes')" "reports proven"

# --- Phase A additions: no hardcoded Slot A version, compatible-loader list, check.sh, logs.sh, QNX command hygiene ---

run_script() {   # run_script <script> [stdin]
  local sd; sd=$(setup_state)
  PATH="$TR/bin:$ORIG_PATH" MOCK_STATE_DIR="$sd" NBT_SSH_USER="${NBT_SSH_USER:-admin}" \
    bash -c 'cd "$1" && echo "$3" | bash "$2"' _ "$PKG" "$1" "${2-}" 2>&1 || return $?
}
car_snapshot() { (cd "$QR" && find . -type f -o -type l | LC_ALL=C sort | xargs -r cksum 2>/dev/null | cksum); }

echo "Test 41: any Slot A version is accepted (none is hardcoded); baseline recorded; later change is caught"
reset; echo 'some-other-A-version-1.2.3' > "$QR$PP/slot-a/version"
out=$(run_install 2>&1) || true
check "$(echo "$out" | grep -c 'QUEUED OK')" "install with a Slot A that is not v174"
t41=0; [[ "$(cat "$PKG/.slot-a-baseline" 2>/dev/null)" == 'some-other-A-version-1.2.3' ]] && t41=1
check "$t41" "Slot A version recorded locally"
setup_verify_ready; touch "$QR$PP/slot-b/proven"; echo 'changed-A' > "$QR$PP/slot-a/version"
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc!=0))" "verify.sh fails: Slot A differs from the recorded baseline"
echo 'some-other-A-version-1.2.3' > "$QR$PP/slot-a/version"
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc==0))" "verify.sh passes with Slot A unchanged"
check "$([[ $(cat "$WIFI_DIR"/*.sh | grep -c '2026\.12\.2[0-9]\|f564d09d') == 0 ]] && echo 1 || echo 0)" "no old version string hardcoded in the scripts"

echo "Test 42: compatible loader list: a listed second loader passes, an unlisted one stops and is never replaced"
reset
echo "ALTERNATIVE_LOADER_BYTES" > "$TR/alt.so"; read -r s z _ < <(cksum "$TR/alt.so")
printf 'loader\t%s\t%s\tdocumented alternative\n' "$z" "$s" >> "$PKG/verify/plugin/COMPATIBLE.tsv"
cp "$TR/alt.so" "$QR$LP/libNbtAndroidAuto.so"
(cd "$PKG" && find slot/ verify/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
out=$(run_install 2>&1) || true
check "$(echo "$out" | grep -c 'QUEUED OK')" "listed alternative loader accepted"
check "$(echo "$out" | grep -c 'documented alternative')" "says which documented loader it found"
reset; echo "UNLISTED" > "$QR$LP/libNbtAndroidAuto.so"; before=$(cksum < "$QR$LP/libNbtAndroidAuto.so")
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "unlisted loader stops the install"
check "$(echo "$out" | grep -ci 'compatible list')" "explains the compatible list"
check "$([[ "$(cksum < "$QR$LP/libNbtAndroidAuto.so")" == "$before" ]] && echo 1 || echo 0)" "car loader untouched"
reset; echo "UNLISTED" > "$QR$LP/NbtAndroidAuto.manifest"
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "unlisted manifest stops the install"

echo "Test 44: check.sh is read-only and reports READY / NOT READY"
reset; snap=$(car_snapshot)
rc=0; out=$(run_script check.sh 2>&1) || rc=$?
check "$((rc==0))" "check.sh READY on a good car"
check "$(echo "$out" | grep -c 'READY: install.sh')" "says READY"
check "$([[ "$(car_snapshot)" == "$snap" ]] && echo 1 || echo 0)" "check.sh changed nothing on the car"
reset; command printf 'running=b\nselected=b' > "$QR$IP"; echo b > "$QR$PP/slot"
rc=0; out=$(run_script check.sh 2>&1) || rc=$?
check "$((rc!=0))" "check.sh NOT READY while Slot B runs"
reset; mkdir -p "$QR$UP"
rc=0; out=$(run_script check.sh 2>&1) || rc=$?
check "$((rc!=0))" "check.sh NOT READY with a pending update directory"
reset; echo "UNLISTED" > "$QR$LP/libNbtAndroidAuto.so"
rc=0; out=$(run_script check.sh 2>&1) || rc=$?
check "$((rc!=0))" "check.sh NOT READY with an unlisted loader"
reset; MOCK_UID='1000'
rc=0; out=$(run_script check.sh 2>&1) || rc=$?
check "$((rc!=0))" "check.sh NOT READY when not root"
reset; MOCK_UID=$' 0\r\n'
rc=0; out=$(run_script check.sh 2>&1) || rc=$?
check "$((rc==0))" "check.sh accepts id -u with leading blank and CRLF"

echo "Test 45: logs.sh is read-only, redacts secrets, never reads remote.conf or keys"
reset; mkdir -p "$QR$PP/logs"
printf 'start ok\nwifi password=Hunter2Secret\nnbt token: abc123\n' > "$QR$PP/logs/session1.log"
echo 'owner-credential-xyz' > "$QR$PP/slot-b/remote.conf"
snap=$(car_snapshot)
rc=0; out=$(NBT_LOGS_OUT="$TR/logs-out.txt" run_script logs.sh 2>&1) || rc=$?
check "$((rc==0))" "logs.sh succeeds"
check "$([[ -s "$TR/logs-out.txt" ]] && echo 1 || echo 0)" "log file written"
check "$(grep -c 'start ok' "$TR/logs-out.txt")" "includes the session log"
check "$([[ $(grep -c 'Hunter2Secret\|abc123\|owner-credential' "$TR/logs-out.txt") == 0 ]] && echo 1 || echo 0)" "secrets redacted"
check "$([[ $(stat -c %a "$TR/logs-out.txt") == 600 ]] && echo 1 || echo 0)" "file mode 600"
check "$([[ $(grep -c 'remote.conf\|key.pem\|cert.pem' "$TR/mock-state/commands.log") == 0 ]] && echo 1 || echo 0)" "no command read remote.conf or keys"
check "$([[ "$(car_snapshot)" == "$snap" ]] && echo 1 || echo 0)" "logs.sh changed nothing on the car"

echo "Test 46: QNX hygiene: no printf/sync/awk/wc/tr/sed/mapfile on the car, in any script"
reset; run_install >/dev/null 2>&1 || true
cat "$TR/mock-state/commands.log" > "$TR/all-cmds.txt"
setup_verify_ready; touch "$QR$PP/slot-b/proven"; run_verify >/dev/null 2>&1 || true; cat "$TR/mock-state/commands.log" >> "$TR/all-cmds.txt"
run_script status.sh >/dev/null 2>&1 || true; cat "$TR/mock-state/commands.log" >> "$TR/all-cmds.txt"
run_script check.sh >/dev/null 2>&1 || true; cat "$TR/mock-state/commands.log" >> "$TR/all-cmds.txt"
NBT_LOGS_OUT="$TR/l2.txt" run_script logs.sh >/dev/null 2>&1 || true; cat "$TR/mock-state/commands.log" >> "$TR/all-cmds.txt"
check "$([[ -s "$TR/all-cmds.txt" ]] && echo 1 || echo 0)" "remote commands were recorded"
check "$([[ $(grep -cwE 'printf|sync|awk|wc|tr|sed|mapfile|xargs' "$TR/all-cmds.txt") == 0 ]] && echo 1 || echo 0)" "no forbidden remote command"
check "$([[ $(grep -c 'reboot\|shutdown\|rm \|rmdir' "$TR/all-cmds.txt") == 0 ]] && echo 1 || echo 0)" "no reboot and no delete on the car"

echo "Test 47: zero-length mandatory file with a matching SHA256SUMS is refused"
reset; : > "$PKG/slot/nbt_knob"
(cd "$PKG" && find slot/ verify/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "install refuses"
check "$(echo "$out" | grep -c 'nbt_knob')" "names the file"

echo "Test 48: tampered script/list in the package is caught before anything runs"
for f in common.sh FILES.tsv MANDATORY.txt verify/plugin/COMPATIBLE.tsv; do
  reset; (cd "$PKG" && find . -type f ! -name SHA256SUMS | sed 's#^\./##' | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
  echo '# tampered' >> "$PKG/$f"
  rc=0; out=$(run_install 2>&1) || rc=$?
  check "$((rc!=0))" "tampered $f stops install.sh"
  rc=0; out=$(run_script check.sh 2>&1) || rc=$?
  check "$((rc!=0))" "tampered $f stops check.sh"
done

echo "Regression R5: verify.sh fails when pidin is unavailable (native_service not verified)"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
sd=$(setup_state); rm -f "$sd/pidin_output"
rc=0; out=$(PATH="$TR/bin:$ORIG_PATH" MOCK_STATE_DIR="$sd" NBT_SSH_USER=admin \
  bash -c 'cd "$1" && bash verify.sh' _ "$PKG" 2>&1) || rc=$?
check "$((rc!=0))" "fails without pidin"
check "$(echo "$out" | grep -c 'NOT VERIFIED')" "says native_service was not verified"
check "$([[ $(echo "$out" | grep -c 'SLOT B PROVEN: yes') == 0 ]] && echo 1 || echo 0)" "no proven claim"

echo "Regression R6: native_service only as an argument of another process does not count"
i=0
for row in '   77   1 grep native_service' '   77   1 vi native_service.log' '   77   1 /bin/sh -c native_service' \
           '   77   1 /usr/bin/not_native_service' '   77   1 /tmp/native_service.bak' '   77   1 cat /x/native_service' '   77 native_service_old'; do
  ((++i)); reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
  sd=$(setup_state)
  printf '     pid tid name\n       1   1 procnto\n%s\n' "$row" > "$sd/pidin_output"
  rc=0; out=$(PATH="$TR/bin:$ORIG_PATH" MOCK_STATE_DIR="$sd" NBT_SSH_USER=admin \
    bash -c 'cd "$1" && bash verify.sh' _ "$PKG" 2>&1) || rc=$?
  check "$((rc!=0))" "case $i ($(echo $row)) fails"
  check "$(echo "$out" | grep -c 'native_service: NOT FOUND')" "case $i reports NOT FOUND"
done
echo "Regression R6b: positive identification by basename works (pid-only, pid-tid, path)"
for row in '   77 native_service' '   77   1 native_service' '   77   1 /a/b/native_service --flag x' '   77 /a/b/native_service'; do
  reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
  sd=$(setup_state)
  printf '     pid tid name\n%s\n' "$row" > "$sd/pidin_output"
  rc=0; out=$(PATH="$TR/bin:$ORIG_PATH" MOCK_STATE_DIR="$sd" NBT_SSH_USER=admin \
    bash -c 'cd "$1" && bash verify.sh' _ "$PKG" 2>&1) || rc=$?
  check "$((rc==0))" "accepted: $(echo $row)"
done

echo "Regression R7: install.sh runs status.sh before any reboot advice"
reset
out=$(run_install 2>&1) || true
check "$(echo "$out" | grep -c 'pending-update: VALID')" "status.sh output shown, pending VALID"
check "$(echo "$out" | grep -c 'Next steps')" "reboot advice printed after a passing status.sh"
reset; MOCK_FAIL_PATTERN='ERROR_SLOT_INFO'
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "status.sh failure makes install.sh fail"
check "$([[ $(echo "$out" | grep -c 'Next steps\|QUEUED OK\|ONE normal reboot') == 0 ]] && echo 1 || echo 0)" "no reboot advice when verification failed"
check "$(echo "$out" | grep -ci 'NOT verified\|Do not reboot')" "tells the user not to reboot"
reset; MOCK_FAIL_PATTERN='NO_REQUEST_CKSUM'
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "install.sh fails when status cannot read the queued request"
check "$([[ $(echo "$out" | grep -c 'Next steps\|ONE normal reboot') == 0 ]] && echo 1 || echo 0)" "no reboot advice (skipped verification)"

echo "Regression R8: release.inv is transferred LAST; a package without it is refused; an interrupted copy has no release.inv"
reset
out=$(run_install 2>&1) || true
last=$(echo "$out" | grep -E '^  [0-9]+/39 ' | tail -1)
check "$(echo "$last" | grep -c 'release.inv')" "release.inv is the last file transferred"
reset; grep -v 'release.inv' "$PKG/FILES.tsv" > "$PKG/F2"; mv "$PKG/F2" "$PKG/FILES.tsv"; rm "$PKG/slot/release.inv"
(cd "$PKG" && find slot/ verify/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "package without release.inv refused"
reset; MOCK_FAIL_PATTERN='slot/release.inv'
rc=0; out=$(run_install 2>&1) || rc=$?
check "$((rc!=0))" "failure while copying release.inv fails the install"
check "$([[ $(ls "$QR$UP" 2>/dev/null | wc -l) == 0 ]] && echo 1 || echo 0)" "nothing published (no request)"
check "$([[ $(ls "$QR$UP".wifi-*/slot/release.inv 2>/dev/null | wc -l) == 0 ]] && echo 1 || echo 0)" "no release.inv on the car in the interrupted staging"

echo ""
echo "==============================="
echo "Results: $PASS PASS, $FAIL FAIL, $SKIP SKIP"
echo "==============================="
(( FAIL == 0 ))
