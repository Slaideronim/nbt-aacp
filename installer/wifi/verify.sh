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
A_VERSION='2026.12.27.174-f564d09d+CLEAN'
[[ -s slot/version ]] || { echo 'STOP: slot/version not found in package'; exit 1; }
B_VERSION=$(cat slot/version)

sha256sum -c SHA256SUMS --quiet || { echo 'STOP: Local package integrity check failed'; exit 1; }

# Single SSH command; sections delimited by ---MARK---
# Section 0: slot-info, 1: A version, 2: B version, 3: slot file,
# 4: pending, 5: proven, 6+: cksum lines
cmd="cat /fs/ram3/nbt-aa-slot-info; echo '---MARK---'"
cmd="$cmd; cat '$P/slot-a/version'; echo '---MARK---'"
cmd="$cmd; cat '$P/slot-b/version'; echo '---MARK---'"
cmd="$cmd; cat '$P/slot'; echo '---MARK---'"
cmd="$cmd; test ! -e '$U' && echo 'no-pending-update' || echo 'pending-update-exists'; echo '---MARK---'"
cmd="$cmd; test -f '$P/slot-b/proven' && echo 'proven' || echo 'not-proven'; echo '---MARK---'"
while IFS=$'\t' read -r mode name; do
  [[ $name =~ ^[a-zA-Z0-9_.-]+$ && $name != . && $name != .. ]] || continue
  cmd="$cmd; cksum '$P/slot-b/$name'"
done < FILES.tsv

echo "Connecting to NBT SSH: $USER_NAME@$HOST:$PORT"
echo 'This check is read-only. No changes are made.'

out=$(ssh -p "$PORT" -o ConnectTimeout=15 -o StrictHostKeyChecking=ask \
  -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAuthentication=no \
  -T "$USER_NAME@$HOST" "$cmd" | tr -d '\r')

ok=1
fail() { echo "FAIL: $*"; ok=0; }

# Parse: extract field N (0-based) from ---MARK--- delimited output
field() { echo "$out" | awk -v n="$1" '/^---MARK---$/{c++;next} c==n{print;exit}'; }

running=''
selected=''
while IFS= read -r line; do
  case "$line" in
    running=*) running=${line#running=} ;;
    selected=*) selected=${line#selected=} ;;
  esac
done <<< "$(echo "$out" | awk '/^---MARK---$/{exit}{print}')"

a_ver=$(field 1)
b_ver=$(field 2)
slot_file=$(field 3)
pending=$(field 4)
proven=$(field 5)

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
[[ $a_ver == "$A_VERSION" ]] || fail "Slot A version changed: '$a_ver'"
[[ $b_ver == "$B_VERSION" ]] || fail "Slot B version mismatch: got '$b_ver', expected '$B_VERSION'"
[[ $pending == no-pending-update ]] || fail 'Update still pending'

if [[ $proven == proven ]]; then
  echo 'SLOT B PROVEN: ran without crash for required period.'
else
  echo 'SLOT B NOT PROVEN YET: wait 2+ minutes and check again.'
fi

echo ''
echo '=== File Verification ==='
cksum_lines=$(echo "$out" | awk '/^---MARK---$/{n++;next} n>=5')
verified=0
mismatched=0

while IFS=$'\t' read -r mode name; do
  [[ $name =~ ^[a-zA-Z0-9_.-]+$ && $name != . && $name != .. ]] || continue
  expected=$(cksum < "slot/$name")
  exp_sum=$(echo "$expected" | awk '{print $1}')
  exp_size=$(echo "$expected" | awk '{print $2}')
  actual_line=$(echo "$cksum_lines" | grep "slot-b/$name\$" || true)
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

echo "Verified: $verified/38"
if (( mismatched > 0 )); then
  echo "Mismatched: $mismatched"
fi

echo ''
echo '=== Summary ==='
if (( ok )); then
  echo "SLOT B RUNNING: yes"
  [[ $proven == proven ]] && echo "SLOT B PROVEN: yes" || echo "SLOT B PROVEN: not yet"
  echo "$verified/38 VERIFIED"
  echo ''
  echo 'WIRELESS AA REQUIRES VEHICLE TEST'
  echo 'Test: pair phone via Bluetooth, tick Wireless, connect to BMW Wi-Fi.'
else
  echo 'VERIFICATION FAILED: see errors above.'
  exit 1
fi
