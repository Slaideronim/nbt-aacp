#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$0")"
HOST=192.168.105.1
PORT=${1:-8000}
USER_NAME=${NBT_SSH_USER:-admin}
[[ $PORT =~ ^[0-9]{1,5}$ ]] && (( 10#$PORT >= 1 && 10#$PORT <= 65535 )) || { echo 'Invalid SSH port'; exit 1; }
[[ $USER_NAME =~ ^[a-zA-Z0-9_]+$ ]] || { echo 'Invalid SSH user'; exit 1; }

ROOT=/var/opt/hmi/data/rw
P=$ROOT/NbtAndroidAutoRT
U=$ROOT/NbtAndroidAutoUpdate
INFO=/fs/ram3/nbt-aa-slot-info

echo "NBT AACP Status Check (read-only)"
echo "Connecting to $USER_NAME@$HOST:$PORT ..."
echo ''

cmd="echo '=== Slot State ==='"
cmd="$cmd; cat '$INFO' 2>/dev/null || echo 'ERROR: cannot read slot info'"
cmd="$cmd; echo 'slot-file:'; cat '$P/slot' 2>/dev/null || echo 'ERROR: cannot read slot file'"
cmd="$cmd; echo '---'"
cmd="$cmd; echo 'Slot A:'; cat '$P/slot-a/version' 2>/dev/null || echo 'ERROR: no A version'"
cmd="$cmd; echo 'Slot B:'; cat '$P/slot-b/version' 2>/dev/null || echo 'ERROR: no B version'"
cmd="$cmd; echo '---'"
cmd="$cmd; echo '=== Update State ==='"
cmd="$cmd; test -L '$U' && echo 'WARNING: $U is a symlink' || true"
cmd="$cmd; if test -f '$U/request'; then"
cmd="$cmd   REQ=\$(cat '$U/request') && RSIZE=\$(ls -l '$U/request' | awk '{print \$5}');"
cmd="$cmd   echo \"pending-request: \$REQ\";"
cmd="$cmd   echo \"request-size: \$RSIZE\";"
cmd="$cmd   if test -f '$U/slot/version'; then echo \"queued-version: \$(cat '$U/slot/version')\"; else echo 'queued-version: MISSING'; fi;"
cmd="$cmd   SCOUNT=\$(ls -1 '$U/slot' 2>/dev/null | wc -l | tr -d ' ');"
cmd="$cmd   echo \"slot-files: \$SCOUNT\";"
cmd="$cmd   if test \"\$REQ\" = 'install b' && test \"\$RSIZE\" = '10' && test \"\$SCOUNT\" -ge 38; then"
cmd="$cmd     echo 'pending-update: VALID';"
cmd="$cmd   else"
cmd="$cmd     echo 'pending-update: INVALID';"
cmd="$cmd   fi;"
cmd="$cmd elif test -d '$U'; then"
cmd="$cmd   echo 'pending-update: INCOMPLETE (directory exists but no request file)';"
cmd="$cmd else"
cmd="$cmd   echo 'pending-update: NO';"
cmd="$cmd fi"
cmd="$cmd; echo '---'"
cmd="$cmd; echo '=== Staging Directories ==='"
cmd="$cmd; ls -1d ${U}.wifi-* 2>/dev/null || echo 'none'"
cmd="$cmd; echo '---'"
cmd="$cmd; echo '=== Proven Status ==='"
cmd="$cmd; test -f '$P/slot-b/proven' && echo 'Slot B: proven' || echo 'Slot B: not proven'"
cmd="$cmd; echo '---'"
cmd="$cmd; echo '=== Loader and Manifest ==='"
cmd="$cmd; ls -la '$ROOT/Plugins/NbtAndroidAuto/libNbtAndroidAuto.so' 2>/dev/null || echo 'loader: MISSING'"
cmd="$cmd; ls -la '$ROOT/Plugins/NbtAndroidAuto/NbtAndroidAuto.manifest' 2>/dev/null || echo 'manifest: MISSING'"
cmd="$cmd; echo '---'"
cmd="$cmd; echo '=== Disk Space ==='"
cmd="$cmd; df -kP '$ROOT'"

out=$(ssh -p "$PORT" -o ConnectTimeout=15 -o StrictHostKeyChecking=ask \
  -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAuthentication=no \
  -T "$USER_NAME@$HOST" "$cmd" 2>&1 | tr -d '\r') || { echo "SSH connection failed."; exit 1; }

echo "$out"
echo ''
echo '=== Guidance ==='

if echo "$out" | grep -q 'pending-update: VALID'; then
  echo 'A valid update is queued. If it was your install:'
  echo '  - Reboot the car once (park, stable power).'
  echo '  - After boot, run verify.sh.'
  echo 'If you did NOT queue this update:'
  echo '  - Do NOT reboot until you understand what is queued.'
elif echo "$out" | grep -q 'pending-update: INVALID'; then
  echo 'STOP: Update staging is INCOMPLETE or CORRUPT.'
  echo '  - Do NOT reboot. The request or payload is malformed.'
  echo '  - Re-run install.sh from Slot A to fix.'
elif echo "$out" | grep -q 'pending-update: INCOMPLETE'; then
  echo 'STOP: Update directory exists but has NO request file.'
  echo '  - Do NOT reboot. This is leftover from an interrupted install.'
  echo '  - Re-run install.sh from Slot A to fix.'
elif echo "$out" | grep -q 'running=b'; then
  echo 'Car is running Slot B.'
  if echo "$out" | grep -q 'Slot B: proven'; then
    echo 'Slot B is proven. Run verify.sh for full file check.'
  else
    echo 'Slot B is not yet proven. Wait 2+ minutes and check again.'
  fi
elif echo "$out" | grep -q 'running=a'; then
  if echo "$out" | grep -qE '\.wifi-'; then
    echo 'Slot A is running. Leftover staging directory found.'
    echo 'The previous install may have been interrupted.'
    echo 'You can re-run install.sh to try again.'
  else
    echo 'Slot A is running. No pending update. Ready for install.'
  fi
else
  echo 'Could not determine car state. Check SSH output above.'
fi
