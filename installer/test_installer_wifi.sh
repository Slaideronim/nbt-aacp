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
644	version'

# --- Write QNX helper (sourced by mock SSH for command overrides) ---
write_helper() {
  cat > "$TR/bin/qnx_helper.sh" << 'HLP'
uname() { case "$1" in -s) cat "$_SD/uname_s";; -r) cat "$_SD/uname_r";; *) cat "$_SD/uname_s";; esac; }
id() { [[ "${1:-}" == "-u" ]] && { cat "$_SD/uid"; return; }; echo "uid=0(root) gid=0(root)"; }
df() {
  echo "Filesystem     1024-blocks      Used Available Capacity Mounted on"
  echo "/dev/hd0p2       1048576    917504   $(cat "$_SD/free_kb")      88% /var/opt/hmi/data/rw"
}
cksum() {
  local f="$1"
  if [[ "$f" == "$_QF"* ]]; then
    local orig="${f#$_QF}"
    command cksum "$f" | awk -v p="$orig" '{print $1, $2, p}'
  else
    command cksum "$@"
  fi
}
pidin() { if [[ -f "$_SD/pidin_output" ]]; then cat "$_SD/pidin_output"; else echo 'pidin-unavailable'; fi; }
HLP
}

# --- Write mock SSH ---
write_mock_ssh() {
  mkdir -p "$TR/bin"
  write_helper
  cat > "$TR/bin/ssh" << 'SSH'
#!/usr/bin/env bash
C="" UH="" BG=0 CC=0 CE=0 SP=""
a=("$@"); i=0
while (( i < ${#a[@]} )); do
  case "${a[i]}" in
    -S) SP="${a[i+1]}"; ((i+=2));;
    -O) case "${a[i+1]}" in check) CC=1;; exit) CE=1;; esac; ((i+=2));;
    -p|-o) ((i+=2));; -fNT) BG=1; ((++i));; -T) ((++i));; -*) ((++i));;
    *) if [[ -z $UH ]]; then UH="${a[i]}"; else C="${a[i]}"; fi; ((++i));;
  esac
done
SD="${MOCK_STATE_DIR:-/tmp/nbt-mock-state}"
(( BG )) && { mkdir -p "$(dirname "$SP")"; touch "$SP"; exit 0; }
(( CC )) && { [[ -f "$SP" ]] && exit 0 || exit 1; }
(( CE )) && { rm -f "$SP" 2>/dev/null; exit 0; }
# Pattern-based failure: if fail_on_pattern is set and command matches, fail
if [[ -f "$SD/fail_on_pattern" ]]; then
  pat=$(cat "$SD/fail_on_pattern")
  if [[ -n "$pat" && -n "$C" ]] && echo "$C" | grep -qE "$pat"; then
    exit 255
  fi
fi
# Count-based failure
if [[ -f "$SD/fail_after" ]]; then
  mx=$(cat "$SD/fail_after"); ct=$(cat "$SD/call_count" 2>/dev/null || echo 0); ((ct++))
  echo "$ct" > "$SD/call_count"
  (( mx > 0 && ct > mx )) && exit 255
fi
eu=$(cat "$SD/expected_user" 2>/dev/null || echo admin)
[[ "${UH%%@*}" == "$eu" ]] || { echo "Permission denied" >&2; exit 1; }
[[ -z $C ]] && exit 0
QF=$(cat "$SD/qnx_root")
mc="${C//\/var\/opt\/hmi\/data\/rw/${QF}\/var\/opt\/hmi\/data\/rw}"
mc="${mc//\/fs\/ram3/${QF}\/fs\/ram3}"
export _QF="$QF" _SD="$SD"
HLP="$(dirname "$0")/qnx_helper.sh"
exec bash -c "source '$HLP'; $mc" 2>&1
SSH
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
  cp "$WIFI_DIR/install.sh" "$WIFI_DIR/verify.sh" "$WIFI_DIR/status.sh" "$PKG/"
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
check "$(echo "$out" | grep -c 'Verified: 38/38')" "38/38 verified"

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
check "$(echo "$out" | grep -c 'Verified: 38/38')" "38/38 despite no trailing newline"

echo "Test 30: verify.sh changed loader"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
echo "DIFFERENT_LOADER" > "$QR$LP/libNbtAndroidAuto.so"
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc!=0))" "fails when loader changed"
check "$(echo "$out" | grep -ci 'loader\|mismatch')" "reports loader mismatch"

echo "Test 31: verify.sh 37-entry FILES.tsv"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
head -37 <<< "$FILES_TSV" > "$PKG/FILES.tsv"
(cd "$PKG" && find slot/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
rc=0; out=$(run_verify 2>&1) || rc=$?
check "$((rc!=0))" "fails with 37 entries"
check "$(echo "$out" | grep -ci '37\|expected 38')" "reports wrong count"

echo "Test 32: verify.sh duplicate entries (38 lines, 37 unique)"
reset; setup_verify_ready; touch "$QR$PP/slot-b/proven"
# Replace last line (version) with a duplicate of native_service: 38 lines, 37 unique
head -37 <<< "$FILES_TSV" > "$PKG/FILES.tsv"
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

echo ""
echo "==============================="
echo "Results: $PASS PASS, $FAIL FAIL, $SKIP SKIP"
echo "==============================="
(( FAIL == 0 ))
