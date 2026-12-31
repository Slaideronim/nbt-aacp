#!/usr/bin/env bash
# Tests for the NBT AACP Wi-Fi Termux installer (install.sh, verify.sh, status.sh).
# Exercises the scripts against a mock QNX SSH environment that simulates real NBT constraints.
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
#
#   bash installer/test_installer_wifi.sh
#
set -Euo pipefail

PASS=0
FAIL=0
SKIP=0
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
WIFI_DIR="$SCRIPT_DIR/wifi"
TEST_ROOT=$(mktemp -d /tmp/nbt-wifi-test.XXXXXX)
# Mock QNX filesystem
QNX_ROOT="$TEST_ROOT/qnx-fs"
# Package directory (copy of wifi/ with generated slot files)
PKG="$TEST_ROOT/pkg"
# Mock SSH wrapper
MOCK_SSH="$TEST_ROOT/bin/ssh"

# The 38 files from FILES.tsv (mode\tname)
FILES_TSV='700\tnative_service
700\toneplus_native
700\tnbt_knob
700\tnbt_hwvideo
700\tdecode_runner
700\tnbt_cluster
700\tnbt_remote
700\taccessory_window
700\tfifo_http
600\tcert.pem
600\tkey.pem
600\tca.pem
700\tboot.sh
700\trestart.sh
700\tweb-server.sh
700\tgpu-watch.sh
700\ta2i-shim.sh
755\tlibNbtAndroidAutoMain.so
644\tNbtAndroidAuto.xml
644\tNbtAndroidAuto_ALL_Texts.zip
644\tNbtAndroidAuto_ALL_Images.zip
700\tnbt_reset
700\tnbt_hmi_peek
700\tnbt_decoder
644\tnbt_notice.font
700\tnbt_carplay
700\tnbt_keygen
700\tdropbear
700\tsftp-server
644\tdropbear.LICENSE
644\tsftp-server.LICENCE
700\tnbt_wifi
700\tnbt_iapgate
700\tnbt_btlink
755\tlibnbt_a2i_shim.so
755\tlibnbt_aa_hook.so
600\tremote.conf
644\tversion'

A_VERSION='2026.12.27.174-f564d09d+CLEAN'
B_VERSION='2026.12.31-TEST-aaaaaaaa-WIFI'
ROOT_PATH='/var/opt/hmi/data/rw'
P_PATH="$ROOT_PATH/NbtAndroidAutoRT"
U_PATH="$ROOT_PATH/NbtAndroidAutoUpdate"
L_PATH="$ROOT_PATH/Plugins/NbtAndroidAuto"
INFO_PATH='/fs/ram3/nbt-aa-slot-info'

# --- Mock SSH Configuration ---
# Global mock state
MOCK_UID=' 0'       # QNX returns leading space
MOCK_HAS_PRINTF=0
MOCK_HAS_SYNC=0
MOCK_UNAME_S='QNX'
MOCK_UNAME_R='6.5.0'
MOCK_FREE_KB=131072
MOCK_FAIL_AFTER=0    # simulate SSH loss after N remote() calls
MOCK_CALL_COUNT=0

check() {
  if (( $1 )); then
    echo "  PASS $2"
    ((++PASS))
  else
    echo "  FAIL $2"
    ((++FAIL))
  fi
}

cleanup_test() {
  rm -rf "$TEST_ROOT"
}
trap cleanup_test EXIT

# --- Create Mock SSH ---
create_mock_ssh() {
  mkdir -p "$TEST_ROOT/bin"
  cat > "$MOCK_SSH" << 'SSHEOF'
#!/usr/bin/env bash
# Mock SSH for NBT installer tests.
# Intercepts SSH commands and operates on a local QNX mock filesystem.

# Parse args to find the command (last positional arg after all options)
SSH_CMD=""
SSH_USER_HOST=""
CONTROL_MASTER=0
CONTROL_CHECK=0
CONTROL_EXIT=0
BACKGROUND=0
SOCKET_PATH=""

args=("$@")
i=0
while (( i < ${#args[@]} )); do
  case "${args[i]}" in
    -p|-o|-S|-O)
      case "${args[i]}" in
        -S) SOCKET_PATH="${args[i+1]}" ;;
        -O)
          case "${args[i+1]}" in
            check) CONTROL_CHECK=1 ;;
            exit)  CONTROL_EXIT=1 ;;
          esac
          ;;
      esac
      ((i+=2))
      ;;
    -fNT) BACKGROUND=1; ((++i)) ;;
    -T)   ((++i)) ;;
    -*) ((++i)) ;;
    *)
      if [[ -z $SSH_USER_HOST ]]; then
        SSH_USER_HOST="${args[i]}"
      else
        SSH_CMD="${args[i]}"
      fi
      ((++i))
      ;;
  esac
done

# State file for mock
STATE_DIR="${MOCK_STATE_DIR:-/tmp/nbt-mock-state}"

# ControlMaster: create socket marker
if (( BACKGROUND )); then
  mkdir -p "$(dirname "$SOCKET_PATH")"
  touch "$SOCKET_PATH"
  exit 0
fi

# Control check: socket exists?
if (( CONTROL_CHECK )); then
  [[ -f "$SOCKET_PATH" ]] && exit 0 || exit 1
fi

# Control exit: remove socket
if (( CONTROL_EXIT )); then
  rm -f "$SOCKET_PATH" 2>/dev/null
  exit 0
fi

# Check SSH failure simulation
if [[ -f "$STATE_DIR/fail_after" ]]; then
  max=$(cat "$STATE_DIR/fail_after")
  count=$(cat "$STATE_DIR/call_count" 2>/dev/null || echo 0)
  ((count++))
  echo "$count" > "$STATE_DIR/call_count"
  if (( max > 0 && count > max )); then
    exit 255
  fi
fi

# Check if user matches expected
expected_user=$(cat "$STATE_DIR/expected_user" 2>/dev/null || echo "admin")
actual_user="${SSH_USER_HOST%%@*}"
if [[ $actual_user != "$expected_user" ]]; then
  echo "Permission denied" >&2
  exit 1
fi

# No command = nothing to do (shouldn't happen with our mock)
[[ -z $SSH_CMD ]] && exit 0

# QNX filesystem root
QNX_FS=$(cat "$STATE_DIR/qnx_root")

# Map QNX paths to local
map_path() {
  local p="$1"
  echo "${QNX_FS}${p}"
}

# Execute the remote command in a restricted shell that simulates QNX
export QNX_FS STATE_DIR
exec bash -c '
  QNX_FS="'"$QNX_FS"'"
  STATE_DIR="'"$STATE_DIR"'"

  map_path() { echo "${QNX_FS}${1}"; }

  # Override commands to simulate QNX limitations
  printf() {
    if [[ "$(cat "$STATE_DIR/has_printf" 2>/dev/null)" == "1" ]]; then
      command printf "$@"
    else
      echo "sh: printf: cannot execute - No such file or directory" >&2
      return 127
    fi
  }

  sync() {
    if [[ "$(cat "$STATE_DIR/has_sync" 2>/dev/null)" == "1" ]]; then
      command sync "$@"
    else
      echo "sh: sync: not found" >&2
      return 127
    fi
  }

  uname() {
    case "$1" in
      -s) cat "$STATE_DIR/uname_s" ;;
      -r) cat "$STATE_DIR/uname_r" ;;
      *)  cat "$STATE_DIR/uname_s" ;;
    esac
  }

  id() {
    if [[ "${1:-}" == "-u" ]]; then
      cat "$STATE_DIR/uid"
    else
      echo "uid=0(root) gid=0(root)"
    fi
  }

  # df must work on mapped paths
  df() {
    local free_kb
    free_kb=$(cat "$STATE_DIR/free_kb")
    shift  # -kP
    echo "Filesystem     1024-blocks      Used Available Capacity Mounted on"
    echo "/dev/hd0p2       1048576    917504   ${free_kb}      88% /var/opt/hmi/data/rw"
  }

  # Rewrite the command to map paths
  rewrite_cmd() {
    local cmd="$1"
    # Map all absolute QNX paths to local mock
    cmd="${cmd//\/var\/opt\/hmi\/data\/rw/$QNX_FS\/var\/opt\/hmi\/data\/rw}"
    cmd="${cmd//\/fs\/ram3/$QNX_FS\/fs\/ram3}"
    echo "$cmd"
  }

  cmd=$(rewrite_cmd "'"$SSH_CMD"'")
  eval "$cmd"
' 2>&1
SSHEOF
  chmod +x "$MOCK_SSH"
}

# --- Setup Mock QNX Filesystem ---
setup_qnx_fs() {
  rm -rf "$QNX_ROOT"
  mkdir -p "$QNX_ROOT$P_PATH/slot-a"
  mkdir -p "$QNX_ROOT$P_PATH/slot-b"
  mkdir -p "$QNX_ROOT$L_PATH"
  mkdir -p "$QNX_ROOT/fs/ram3"
  mkdir -p "$QNX_ROOT$P_PATH/wifi-firmware"

  # Slot info
  printf 'running=a\nselected=a' > "$QNX_ROOT$INFO_PATH"
  echo 'a' > "$QNX_ROOT$P_PATH/slot"
  echo "$A_VERSION" > "$QNX_ROOT$P_PATH/slot-a/version"
  echo '2026.12.31-FINAL-d81c74eb-WIFI' > "$QNX_ROOT$P_PATH/slot-b/version"

  # Mock shared loader/manifest
  echo "MOCK_LOADER_BINARY_DATA" > "$QNX_ROOT$L_PATH/libNbtAndroidAuto.so"
  echo "MOCK_MANIFEST_DATA" > "$QNX_ROOT$L_PATH/NbtAndroidAuto.manifest"

  # Mock shared Wi-Fi files
  echo "MOCK_WIFI_CONF" > "$QNX_ROOT$P_PATH/wifi.conf.default"
  echo "MOCK_RTL8821" > "$QNX_ROOT$P_PATH/wifi-firmware/rtl8821aufw.bin"
  echo "MOCK_RTW8822" > "$QNX_ROOT$P_PATH/wifi-firmware/rtw8822b_fw.bin"

  # Clean up any pending update
  rm -rf "$QNX_ROOT$U_PATH"
  rm -rf "$QNX_ROOT${U_PATH}".wifi-*
}

# --- Setup Package Directory ---
setup_package() {
  rm -rf "$PKG"
  mkdir -p "$PKG/slot"
  mkdir -p "$PKG/verify/plugin"
  mkdir -p "$PKG/verify/rt/wifi-firmware"

  # Copy the actual scripts
  cp "$WIFI_DIR/install.sh" "$PKG/"
  cp "$WIFI_DIR/verify.sh" "$PKG/"
  cp "$WIFI_DIR/status.sh" "$PKG/"

  # Create FILES.tsv
  echo -e "$FILES_TSV" > "$PKG/FILES.tsv"

  # Create 38 slot files with deterministic content
  while IFS=$'\t' read -r mode name; do
    echo "BINARY_CONTENT_${name}_v2" > "$PKG/slot/$name"
  done <<< "$(echo -e "$FILES_TSV")"

  # Set the version
  echo "$B_VERSION" > "$PKG/slot/version"

  # Create verify files (must match QNX filesystem)
  cp "$QNX_ROOT$L_PATH/libNbtAndroidAuto.so" "$PKG/verify/plugin/"
  cp "$QNX_ROOT$L_PATH/NbtAndroidAuto.manifest" "$PKG/verify/plugin/"
  cp "$QNX_ROOT$P_PATH/wifi.conf.default" "$PKG/verify/rt/"
  cp "$QNX_ROOT$P_PATH/wifi-firmware/rtl8821aufw.bin" "$PKG/verify/rt/wifi-firmware/"
  cp "$QNX_ROOT$P_PATH/wifi-firmware/rtw8822b_fw.bin" "$PKG/verify/rt/wifi-firmware/"

  # Generate SHA256SUMS
  (cd "$PKG" && find slot/ verify/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
}

# --- Setup Mock State ---
setup_mock_state() {
  local state_dir="$TEST_ROOT/mock-state"
  rm -rf "$state_dir"
  mkdir -p "$state_dir"
  echo "$QNX_ROOT" > "$state_dir/qnx_root"
  echo "admin" > "$state_dir/expected_user"
  echo "$MOCK_UID" > "$state_dir/uid"
  echo "$MOCK_HAS_PRINTF" > "$state_dir/has_printf"
  echo "$MOCK_HAS_SYNC" > "$state_dir/has_sync"
  echo "$MOCK_UNAME_S" > "$state_dir/uname_s"
  echo "$MOCK_UNAME_R" > "$state_dir/uname_r"
  echo "$MOCK_FREE_KB" > "$state_dir/free_kb"
  echo "0" > "$state_dir/fail_after"
  echo "0" > "$state_dir/call_count"
  echo "$state_dir"
}

# Run install.sh with mock SSH, feeding "INSTALL B" or custom answer
run_install() {
  local answer="${1:-INSTALL B}"
  local state_dir
  state_dir=$(setup_mock_state)

  # Override env
  export PATH="$TEST_ROOT/bin:$PATH"
  export MOCK_STATE_DIR="$state_dir"
  export NBT_SSH_USER="${NBT_SSH_USER:-admin}"

  echo "$answer" | (cd "$PKG" && bash install.sh 2>&1) || return $?
}

# Run verify.sh with mock SSH
run_verify() {
  local state_dir
  state_dir=$(setup_mock_state)

  export PATH="$TEST_ROOT/bin:$PATH"
  export MOCK_STATE_DIR="$state_dir"
  export NBT_SSH_USER="${NBT_SSH_USER:-admin}"

  (cd "$PKG" && bash verify.sh 2>&1) || return $?
}

# Run status.sh with mock SSH
run_status() {
  local state_dir
  state_dir=$(setup_mock_state)

  export PATH="$TEST_ROOT/bin:$PATH"
  export MOCK_STATE_DIR="$state_dir"
  export NBT_SSH_USER="${NBT_SSH_USER:-admin}"

  (cd "$PKG" && bash status.sh 2>&1) || return $?
}

# --- Save original PATH ---
ORIG_PATH="$PATH"

reset_state() {
  MOCK_UID=' 0'
  MOCK_HAS_PRINTF=0
  MOCK_HAS_SYNC=0
  MOCK_UNAME_S='QNX'
  MOCK_UNAME_R='6.5.0'
  MOCK_FREE_KB=131072
  unset NBT_SSH_USER
  PATH="$ORIG_PATH"
  setup_qnx_fs
  setup_package
}

# ================================================================
# TESTS
# ================================================================

echo "NBT AACP Wi-Fi Installer Tests"
echo "==============================="
echo ""

create_mock_ssh

# --- 1. SSH login as admin ---
test_ssh_admin() {
  echo "Test 1: SSH login as admin"
  reset_state
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc == 0 ))" "install.sh succeeds with admin user"
  check "$(echo "$out" | grep -c 'QUEUED OK')" "QUEUED OK message present"
}

# --- 2. UID "0" accepted ---
test_uid_zero() {
  echo "Test 2: UID '0' (no space) accepted"
  reset_state
  MOCK_UID='0'
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc == 0 ))" "install.sh succeeds with UID=0"
}

# --- 3. UID " 0" (leading space) accepted ---
test_uid_space_zero() {
  echo "Test 3: UID ' 0' (leading space) accepted"
  reset_state
  MOCK_UID=' 0'
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc == 0 ))" "install.sh succeeds with UID=' 0'"
}

# --- 4. UID with spaces and CRLF accepted ---
test_uid_crlf() {
  echo "Test 4: UID with trailing CRLF accepted"
  reset_state
  MOCK_UID=$' 0\r\n'
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc == 0 ))" "install.sh succeeds with UID=' 0\\r\\n'"
}

# --- 5. UID 1000 rejected ---
test_uid_nonroot() {
  echo "Test 5: UID 1000 rejected"
  reset_state
  MOCK_UID='1000'
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc != 0 ))" "install.sh fails with UID=1000"
  check "$(echo "$out" | grep -cE 'not root|UID=1000')" "error mentions non-root UID"
}

# --- 6. Empty UID rejected ---
test_uid_empty() {
  echo "Test 6: Empty UID rejected"
  reset_state
  MOCK_UID=''
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc != 0 ))" "install.sh fails with empty UID"
  check "$(echo "$out" | grep -ci 'empty\|cannot read')" "error mentions empty UID"
}

# --- 7. Missing printf doesn't block ---
test_no_printf() {
  echo "Test 7: Missing printf doesn't block install"
  reset_state
  MOCK_HAS_PRINTF=0
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc == 0 ))" "install.sh succeeds without printf on QNX"
}

# --- 8. Missing sync doesn't block ---
test_no_sync() {
  echo "Test 8: Missing sync doesn't block install"
  reset_state
  MOCK_HAS_SYNC=0
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc == 0 ))" "install.sh succeeds without sync on QNX"
}

# --- 9. Both missing ---
test_no_printf_sync() {
  echo "Test 9: Both printf and sync missing"
  reset_state
  MOCK_HAS_PRINTF=0
  MOCK_HAS_SYNC=0
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc == 0 ))" "install.sh succeeds without printf and sync"
}

# --- 10. running=b → safe stop ---
test_running_b() {
  echo "Test 10: running=b rejected safely"
  reset_state
  printf 'running=b\nselected=b' > "$QNX_ROOT$INFO_PATH"
  echo 'b' > "$QNX_ROOT$P_PATH/slot"
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc != 0 ))" "install.sh fails when running=b"
  check "$(echo "$out" | grep -ci 'slot a\|running.*b\|switch')" "error advises switching to Slot A"
  # Verify no staging directory was created
  local staging_count
  staging_count=$(ls -1d "$QNX_ROOT${U_PATH}".wifi-* 2>/dev/null | wc -l)
  check "$(( staging_count == 0 ))" "no staging directory created"
}

# --- 11. running=a allowed ---
test_running_a() {
  echo "Test 11: running=a allowed"
  reset_state
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc == 0 ))" "install.sh succeeds when running=a"
}

# --- 12. selected and running differ ---
test_mixed_slot() {
  echo "Test 12: selected and running differ"
  reset_state
  printf 'running=a\nselected=b' > "$QNX_ROOT$INFO_PATH"
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc != 0 ))" "install.sh fails when running!=selected"
}

# --- 13. Current B version recognized ---
test_b_version() {
  echo "Test 13: Current B version d81c74eb-WIFI recognized"
  reset_state
  echo '2026.12.31-FINAL-d81c74eb-WIFI' > "$QNX_ROOT$P_PATH/slot-b/version"
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  # install.sh should NOT hardcode a specific B version check
  check "$(( rc == 0 ))" "install.sh does not hardcode old B version"
}

# --- 14. Insufficient space ---
test_low_space() {
  echo "Test 14: Insufficient space rejected"
  reset_state
  MOCK_FREE_KB=32768
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc != 0 ))" "install.sh fails with insufficient space"
  check "$(echo "$out" | grep -ci 'free\|space\|64.*mib')" "error mentions space"
}

# --- 15. Missing slot file rejected ---
test_missing_file() {
  echo "Test 15: Missing individual slot file rejected"
  reset_state
  rm "$PKG/slot/native_service"
  # Regenerate SHA256SUMS after removing file
  (cd "$PKG" && find slot/ verify/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc != 0 ))" "install.sh fails when native_service missing"
}

# --- 16. Corrupted file detected ---
test_corrupted_file() {
  echo "Test 16: Corrupted transferred file detected"
  reset_state
  # We can't easily corrupt during transfer in this mock, but we can verify
  # the SHA256SUMS check catches corruption in the local package
  echo "CORRUPTED" > "$PKG/slot/boot.sh"
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc != 0 ))" "install.sh detects corrupted local file via SHA256SUMS"
}

# --- 17. Missing mandatory binary detected ---
test_missing_mandatory() {
  echo "Test 17: Missing mandatory binary in slot detected"
  reset_state
  # Remove one of the 5 previously-missing binaries
  rm "$PKG/slot/decode_runner"
  (cd "$PKG" && find slot/ verify/ -type f | LC_ALL=C sort | xargs sha256sum > SHA256SUMS)
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc != 0 ))" "install.sh fails when decode_runner missing"
}

# --- 18. Existing pending update rejected ---
test_pending_update() {
  echo "Test 18: Existing pending update rejected"
  reset_state
  mkdir -p "$QNX_ROOT$U_PATH/slot"
  echo 'install b' > "$QNX_ROOT$U_PATH/request"
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc != 0 ))" "install.sh fails with existing pending update"
  check "$(echo "$out" | grep -ci 'existing\|pending\|overwrite')" "error mentions existing update"
}

# --- 19. Existing symlink at U rejected ---
test_symlink_u() {
  echo "Test 19: Existing symlink at U rejected"
  reset_state
  ln -s /tmp "$QNX_ROOT$U_PATH"
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc != 0 ))" "install.sh fails with symlink at U"
}

# --- 20-23. SSH failures (SKIP — requires process control beyond mock) ---
test_ssh_failures() {
  echo "Test 20-23: SSH failure scenarios"
  echo "  SKIP SSH loss simulation (requires real SSH multiplexing)"
  ((SKIP+=4))
}

# --- 24. User cancellation ---
test_cancel() {
  echo "Test 24: User cancellation"
  reset_state
  local out rc=0
  out=$(run_install "" 2>&1) || rc=$?
  check "$(( rc == 0 ))" "install.sh exits cleanly on cancel"
  check "$(echo "$out" | grep -ci 'cancel')" "cancellation message shown"
  # No request queued
  [[ ! -d "$QNX_ROOT$U_PATH" ]]; check "$(( $? == 0 ))" "no update directory created"
}

# --- 25. Successful install without printf and sync ---
test_success_no_printf_sync() {
  echo "Test 25: Successful install without printf and sync"
  reset_state
  MOCK_HAS_PRINTF=0
  MOCK_HAS_SYNC=0
  local out rc=0
  out=$(run_install 2>&1) || rc=$?
  check "$(( rc == 0 ))" "install completes without printf/sync"
  check "$(echo "$out" | grep -c 'QUEUED OK')" "QUEUED OK message"
  # Verify request was created correctly
  local req
  req=$(cat "$QNX_ROOT$U_PATH/request" 2>/dev/null | tr -d '\r')
  [[ $req == 'install b' ]]; check "$(( $? == 0 ))" "request file contains 'install b'"
  local req_size
  req_size=$(wc -c < "$QNX_ROOT$U_PATH/request" 2>/dev/null | tr -d ' ')
  check "$(( req_size == 10 ))" "request file is exactly 10 bytes"
}

# --- 26. Successful verify.sh ---
test_verify_success() {
  echo "Test 26: Successful post-install verify.sh"
  reset_state
  # Simulate post-install state: running=b, all files in slot-b
  printf 'running=b\nselected=b' > "$QNX_ROOT$INFO_PATH"
  echo 'b' > "$QNX_ROOT$P_PATH/slot"
  echo "$B_VERSION" > "$QNX_ROOT$P_PATH/slot-b/version"
  touch "$QNX_ROOT$P_PATH/slot-b/proven"
  rm -rf "$QNX_ROOT$U_PATH"

  # Copy slot files to slot-b on QNX filesystem
  while IFS=$'\t' read -r mode name; do
    cp "$PKG/slot/$name" "$QNX_ROOT$P_PATH/slot-b/$name"
  done <<< "$(echo -e "$FILES_TSV")"

  local out rc=0
  out=$(run_verify 2>&1) || rc=$?
  check "$(( rc == 0 ))" "verify.sh succeeds"
  check "$(echo "$out" | grep -c '38 VERIFIED\|38/38')" "38 files verified"
  check "$(echo "$out" | grep -c 'SLOT B RUNNING')" "reports slot B running"
  check "$(echo "$out" | grep -c 'WIRELESS AA REQUIRES VEHICLE TEST')" "warns about vehicle test"
}

# --- Run all tests ---
test_ssh_admin
test_uid_zero
test_uid_space_zero
test_uid_crlf
test_uid_nonroot
test_uid_empty
test_no_printf
test_no_sync
test_no_printf_sync
test_running_b
test_running_a
test_mixed_slot
test_b_version
test_low_space
test_missing_file
test_corrupted_file
test_missing_mandatory
test_pending_update
test_symlink_u
test_ssh_failures
test_cancel
test_success_no_printf_sync
test_verify_success

echo ""
echo "==============================="
echo "Results: $PASS PASS, $FAIL FAIL, $SKIP SKIP"
echo "==============================="
(( FAIL == 0 ))
