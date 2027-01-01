#!/usr/bin/env bash
# Read-only pre-install check: the package on this phone and the car, before install.sh. Changes nothing.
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
L=$ROOT/Plugins/NbtAndroidAuto
INFO=/fs/ram3/nbt-aa-slot-info

sha256sum -c SHA256SUMS --quiet || { echo 'STOP: Local package integrity check failed'; exit 1; }
[[ -f common.sh ]] || { echo 'STOP: common.sh not found in package'; exit 1; }
. ./common.sh
pkg_check
echo "Package OK: $(cat slot/version), $NFILES files, $(wc -l < MANDATORY.txt | tr -d ' ') mandatory files present."
echo "Connecting to $USER_NAME@$HOST:$PORT (read-only check) ..."

# Only cat, echo, test, uname, id, cksum, df run on the car. No printf, sync, awk, wc or tr there: all parsing is local.
cmd="uname -s; echo '---MARK---'"
cmd="$cmd; uname -r; echo '---MARK---'"
cmd="$cmd; id -u; echo '---MARK---'"
cmd="$cmd; cat '$INFO' 2>/dev/null || echo 'ERROR_SLOT_INFO'; echo ''; echo '---MARK---'"
cmd="$cmd; cat '$P/slot' 2>/dev/null || echo 'ERROR_SLOT'; echo ''; echo '---MARK---'"
cmd="$cmd; cat '$P/slot-a/version' 2>/dev/null || echo 'ERROR_A_VER'; echo ''; echo '---MARK---'"
cmd="$cmd; test -e '$U' && echo 'PENDING' || echo 'NONE'; echo '---MARK---'"
cmd="$cmd; test -L '$U' && echo 'SYMLINK' || echo 'OK'; echo '---MARK---'"
cmd="$cmd; cksum '$L/libNbtAndroidAuto.so' 2>/dev/null || echo 'MISSING'; echo '---MARK---'"
cmd="$cmd; cksum '$L/NbtAndroidAuto.manifest' 2>/dev/null || echo 'MISSING'; echo '---MARK---'"
cmd="$cmd; df -kP '$ROOT'"
out=$(ssh -p "$PORT" -o ConnectTimeout=15 -o StrictHostKeyChecking=ask -o HostKeyAlgorithms=+ssh-rsa \
  -o PubkeyAuthentication=no -T "$USER_NAME@$HOST" "$cmd" | tr -d '\r') || { echo 'STOP: SSH failed'; exit 1; }

field() {
  local n=$1 c=0 line
  while IFS= read -r line; do
    if [[ $line == '---MARK---' ]]; then c=$((c + 1)); continue; fi
    if (( c == n )) && [[ -n $line ]]; then echo "$line"; fi
  done <<< "$out"
}

ok=1
bad() { echo "  FAIL: $*"; ok=0; }
good() { echo "  ok:   $*"; }

[[ $(field 0) == QNX ]] && good 'QNX' || bad 'not QNX'
[[ $(field 1) == 6.5.0 ]] && good 'QNX 6.5.0' || bad 'unexpected QNX release'
uid=$(field 2); uid=${uid//[[:space:]]/}     # QNX id -u can print leading blanks
[[ $uid == 0 ]] && good 'SSH shell is root' || bad "SSH shell is not root (uid '${uid}')"

running=''; selected=''
while IFS= read -r line; do
  case "$line" in running=*) running=${line#running=};; selected=*) selected=${line#selected=};; esac
done <<< "$(field 3)"
slot_file=$(field 4); a_ver=$(field 5)
if [[ $running == a && $selected == a && $slot_file == a ]]; then good 'Slot A is running and selected'
else bad "running='$running' selected='$selected' slot='$slot_file': switch to Slot A in About, reboot, and check again (never install while Slot B runs)"; fi
if [[ -n $a_ver && $a_ver != ERROR_A_VER ]]; then good "Slot A version: $a_ver (recorded by install.sh, never changed)"; else bad 'Slot A has no version: no existing Slot A'; fi
[[ $(field 6) == NONE && $(field 7) == OK ]] && good 'no pending update on the car' || bad 'an update directory exists: run status.sh, do not install over it'

if ck_split "$(field 8)" && compat_ok loader "$CK_SIZE" "$CK_SUM"; then good "shared loader: $COMPAT_DESC ($CK_SIZE bytes)"
else bad 'shared loader is not on the documented compatible list (COMPATIBLE.tsv); install.sh would refuse, and never replaces it'; fi
if ck_split "$(field 9)" && compat_ok manifest "$CK_SIZE" "$CK_SUM"; then good "shared manifest: $COMPAT_DESC"
else bad 'shared manifest is not on the documented compatible list'; fi
free=$(field 10 | awk 'NR==2 {print $4}')
if [[ $free =~ ^[0-9]+$ ]] && (( free >= 65536 )); then good "free space ${free} KiB"; else bad 'less than 64 MiB free'; fi

echo ''
if (( ok )); then echo 'READY: install.sh can be run (it asks for INSTALL B and reboots nothing).'; exit 0; fi
echo 'NOT READY: fix the FAIL lines above first.'
exit 1
