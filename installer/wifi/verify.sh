#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$0")"
HOST=192.168.105.1
PORT=${1:-8000}
USER_NAME=${NBT_SSH_USER:-admin}
[[ $PORT =~ ^[0-9]{1,5}$ ]] && (( 10#$PORT >= 1 && 10#$PORT <= 65535 )) || { echo 'Invalid SSH port'; exit 1; }
[[ $USER_NAME =~ ^[a-zA-Z0-9_]+$ ]] || { echo 'Invalid SSH user'; exit 1; }

P=/var/opt/hmi/data/rw/NbtAndroidAutoRT
U=/var/opt/hmi/data/rw/NbtAndroidAutoUpdate
L=/var/opt/hmi/data/rw/Plugins/NbtAndroidAuto
[[ -s slot/version ]] || { echo 'STOP: slot/version not found in package'; exit 1; }
B_VERSION=$(cat slot/version)

sha256sum -c SHA256SUMS --quiet || { echo 'STOP: Local package integrity check failed'; exit 1; }
[[ -f common.sh ]] || { echo 'STOP: common.sh not found in package'; exit 1; }
. ./common.sh
pkg_check
# Slot A's version as install.sh found it before the install (written locally when the request was queued)
A_BASE=''
[[ -s .slot-a-baseline ]] && A_BASE=$(cat .slot-a-baseline)

# Delimiters: echo '' before each ---MARK--- ensures it starts on a new line
# even when the preceding cat output has no trailing newline.
cmd="cat /fs/ram3/nbt-aa-slot-info"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; cat '$P/slot-a/version'; echo ''; echo '---MARK---'"
cmd="$cmd; cat '$P/slot-b/version'; echo ''; echo '---MARK---'"
cmd="$cmd; cat '$P/slot'; echo ''; echo '---MARK---'"
cmd="$cmd; test ! -e '$U' && echo 'no-pending-update' || echo 'pending-update-exists'; echo ''; echo '---MARK---'"
cmd="$cmd; test -f '$P/slot-b/proven' && echo 'proven' || echo 'not-proven'; echo ''; echo '---MARK---'"
cmd="$cmd; cksum '$L/libNbtAndroidAuto.so'; echo ''; echo '---MARK---'"
cmd="$cmd; cksum '$L/NbtAndroidAuto.manifest'; echo ''; echo '---MARK---'"
# Section 8+: cksum of each slot file, then permissions
while IFS=$'\t' read -r mode name; do
  [[ $name =~ ^[a-zA-Z0-9_.-]+$ && $name != . && $name != .. ]] || continue
  cmd="$cmd; cksum '$P/slot-b/$name'"
done < FILES.tsv
cmd="$cmd; echo ''; echo '---MARK---'"
# Section 9: ls -l for permissions
while IFS=$'\t' read -r mode name; do
  [[ $name =~ ^[a-zA-Z0-9_.-]+$ && $name != . && $name != .. ]] || continue
  cmd="$cmd; ls -l '$P/slot-b/$name' 2>/dev/null || echo 'MISSING $name'"
done < FILES.tsv
cmd="$cmd; echo ''; echo '---MARK---'"
# Section 10: essential processes
cmd="$cmd; pidin ar 2>/dev/null || echo 'pidin-unavailable'"

echo "Connecting to NBT SSH: $USER_NAME@$HOST:$PORT"
echo 'This check is read-only. No changes are made.'

out=$(ssh -p "$PORT" -o ConnectTimeout=15 -o StrictHostKeyChecking=ask \
  -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAuthentication=no \
  -T "$USER_NAME@$HOST" "$cmd" | tr -d '\r')

ok=1
fail() { echo "FAIL: $*"; ok=0; }

# Parse: extract section N (0-based) from ---MARK--- delimited output
# Trims blank lines from start/end of each section
field() {
  echo "$out" | awk -v n="$1" '
    /^---MARK---$/ { c++; next }
    c == n { lines[++k] = $0 }
    END {
      s = 1; e = k
      while (s <= e && lines[s] == "") s++
      while (e >= s && lines[e] == "") e--
      for (i = s; i <= e; i++) print lines[i]
    }'
}

running=''
selected=''
slot_info=$(field 0)
while IFS= read -r line; do
  case "$line" in
    running=*) running=${line#running=} ;;
    selected=*) selected=${line#selected=} ;;
  esac
done <<< "$slot_info"

a_ver=$(field 1)
b_ver=$(field 2)
slot_file=$(field 3)
pending=$(field 4)
proven=$(field 5)
loader_cksum=$(field 6)
manifest_cksum=$(field 7)

echo ''
echo "=== Slot State ==="
echo "  running=$running  selected=$selected  slot-file=$slot_file"
echo "  Slot A: $a_ver"
echo "  Slot B: $b_ver"
echo "  Pending update: $pending"
echo "  Proven: $proven"
echo ''

if [[ $running == b && $selected == b ]]; then
  echo 'INSTALL APPLIED: Slot B is running.'
else
  fail "Expected running=b selected=b, got running=$running selected=$selected"
fi

[[ $slot_file == b ]] || fail "Slot file is '$slot_file', expected 'b'"
[[ -n $a_ver ]] || fail 'Slot A has no version'
if [[ -n $A_BASE ]]; then
  [[ $a_ver == "$A_BASE" ]] || fail "Slot A version changed: '$a_ver' (install.sh saw '$A_BASE')"
else
  echo "  (no .slot-a-baseline from install.sh: Slot A '$a_ver' is shown, not compared)"
fi
[[ $b_ver == "$B_VERSION" ]] || fail "Slot B version mismatch: got '$b_ver', expected '$B_VERSION'"
[[ $pending == no-pending-update ]] || fail 'Update still pending'

echo '=== Loader and Manifest ==='
# the shared loader and manifest must be ones the package documents as compatible (never replaced by this package)
if ck_split "$loader_cksum" && compat_ok loader "$CK_SIZE" "$CK_SUM"; then
  echo "  Loader: OK ($COMPAT_DESC)"
else
  fail "Loader mismatch: not on the compatible list (got: ${loader_cksum:-nothing})"
fi
if ck_split "$manifest_cksum" && compat_ok manifest "$CK_SIZE" "$CK_SUM"; then
  echo "  Manifest: OK ($COMPAT_DESC)"
else
  fail "Manifest mismatch: not on the compatible list (got: ${manifest_cksum:-nothing})"
fi

echo ''
echo '=== File Verification ==='
cksum_section=$(field 8)
verified=0
mismatched=0

while IFS=$'\t' read -r mode name; do
  [[ $name =~ ^[a-zA-Z0-9_.-]+$ && $name != . && $name != .. ]] || continue
  expected=$(cksum < "slot/$name")
  exp_sum=$(echo "$expected" | awk '{print $1}')
  exp_size=$(echo "$expected" | awk '{print $2}')
  actual_line=$(echo "$cksum_section" | grep "slot-b/$name\$" || true)
  if [[ -z $actual_line ]]; then
    fail "Missing on car: $name"
    ((++mismatched))
    continue
  fi
  act_sum=$(echo "$actual_line" | awk '{print $1}')
  act_size=$(echo "$actual_line" | awk '{print $2}')
  if [[ $act_sum == "$exp_sum" && $act_size == "$exp_size" ]]; then
    ((++verified))
  else
    fail "Mismatch: $name (expected $exp_sum/$exp_size, got $act_sum/$act_size)"
    ((++mismatched))
  fi
done < FILES.tsv

echo "Verified: $verified/$NFILES"
if (( mismatched > 0 )); then
  echo "Mismatched: $mismatched"
fi

echo ''
echo '=== Permissions ==='
perm_section=$(field 9)
perm_ok=0
perm_bad=0
while IFS=$'\t' read -r mode name; do
  [[ $name =~ ^[a-zA-Z0-9_.-]+$ && $name != . && $name != .. ]] || continue
  perm_line=$(echo "$perm_section" | grep "$name" | head -1 || true)
  if [[ -z $perm_line || $perm_line == MISSING* ]]; then
    fail "Permission check: $name missing"
    ((++perm_bad))
    continue
  fi
  actual_perm=$(echo "$perm_line" | awk '{print $1}')
  case "$mode" in
    700) [[ $actual_perm == -rwx------ ]] && ((++perm_ok)) || { fail "Permission: $name expected 700, got $actual_perm"; ((++perm_bad)); } ;;
    755) [[ $actual_perm == -rwxr-xr-x ]] && ((++perm_ok)) || { fail "Permission: $name expected 755, got $actual_perm"; ((++perm_bad)); } ;;
    644) [[ $actual_perm == -rw-r--r-- ]] && ((++perm_ok)) || { fail "Permission: $name expected 644, got $actual_perm"; ((++perm_bad)); } ;;
    600) [[ $actual_perm == -rw------- ]] && ((++perm_ok)) || { fail "Permission: $name expected 600, got $actual_perm"; ((++perm_bad)); } ;;
    *) ((++perm_ok)) ;;
  esac
done < FILES.tsv
echo "Permissions: $perm_ok OK, $perm_bad bad"

echo ''
echo '=== Essential Processes ==='
proc_section=$(field 10)
native_running=1
# Positive identification: the command (first non-numeric field after pid [tid]) of a row must have the basename
# <name>. A name that is only an argument of another process (grep native_service, vi native_service.log) never counts.
proc_is() {
  echo "$proc_section" | awk -v want="$1" '
    { i = 1; while (i <= NF && $i ~ /^[0-9]+$/ && i < 3) i++
      if (i > NF) next
      cmd = $i; n = split(cmd, parts, "/"); if (parts[n] == want) { found = 1 } }
    END { exit found ? 0 : 1 }'
}
if [[ -z $proc_section || $proc_section == pidin-unavailable* ]]; then
  echo "  pidin not available: native_service NOT VERIFIED (treated as not running)"
  native_running=0
else
  if proc_is native_service; then
    echo "  native_service: running"
  else
    echo "  native_service: NOT FOUND"
    native_running=0
  fi
  if proc_is boot.sh; then
    echo "  boot.sh: running"
  else
    echo "  boot.sh: not running (normal after startup completes)"
  fi
  if proc_is dropbear; then
    echo "  dropbear: running"
  else
    echo "  dropbear: not running (optional depending on SSH settings)"
  fi
fi

echo ''
echo '=== Summary ==='
if (( ok == 0 )); then
  echo 'VERIFICATION FAILED: see errors above.'
  exit 1
fi

if (( verified != NFILES )); then
  echo "STOP: only $verified/$NFILES files verified."
  exit 1
fi

echo "SLOT B RUNNING: yes"
echo "$verified/$NFILES VERIFIED"

if (( native_running == 0 )); then
  echo 'STOP: native_service not running after boot.'
  echo 'Wait 2+ minutes after boot and re-run verify.sh.'
  exit 1
fi

if [[ $proven == proven ]]; then
  echo 'SLOT B PROVEN: yes'
  echo ''
  echo 'WIRELESS AA REQUIRES VEHICLE TEST'
  echo 'Test: pair phone via Bluetooth, tick Wireless, connect to BMW Wi-Fi.'
  exit 0
else
  echo 'SLOT B PROVEN: not yet (wait 2+ minutes and re-run)'
  exit 2
fi
