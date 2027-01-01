#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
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
A_VERSION=''      # Slot A's version as found at the start: whatever it is, it must not change (no version is hardcoded)
LOADER_CK=''
MANIFEST_CK=''
[[ -s slot/version ]] || { echo 'STOP: slot/version not found in package'; exit 1; }
B_VERSION=$(cat slot/version)
[[ -n $B_VERSION ]] || { echo 'STOP: slot/version is empty'; exit 1; }
STAGE="$U.wifi-$(date +%Y%m%d%H%M%S)-$$"
TMP=''
MASTER=0
cleanup() {
  local ret=$?
  trap - EXIT
  if (( MASTER )); then
    ssh -S "$TMP/s" -p "$PORT" -O exit "$USER_NAME@$HOST" >/dev/null 2>&1 || true
  fi
  if [[ -n $TMP ]]; then rm -rf -- "$TMP"; fi
  if (( ret != 0 )); then
    echo ''
    echo "STOP: installation did not complete (code $ret)."
    echo "Do not reboot until the pending request has been checked."
    echo "Staging path (if created): $STAGE"
    echo "Run status.sh to diagnose. No automatic remote cleanup."
  fi
  exit "$ret"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
die() { echo "STOP: $*" >&2; exit 1; }

for cmd in ssh sha256sum cmp awk sort diff mktemp cut tr; do
  command -v "$cmd" >/dev/null || die "Missing local command: $cmd"
done

sha256sum -c SHA256SUMS --quiet || die 'Local package integrity check failed'
[[ -f common.sh ]] || die 'common.sh not found in package'
. ./common.sh
pkg_check

mapfile -t FILES < FILES.tsv
(( ${#FILES[@]} == NFILES )) || die "Expected $NFILES slot files, got ${#FILES[@]}"
# release.inv goes LAST: a copy that is interrupted earlier never has an inventory, so the boot service never accepts it
INV_ROW=''; OTHER=()
for row in "${FILES[@]}"; do
  if [[ ${row#*$'\t'} == release.inv ]]; then INV_ROW=$row; else OTHER+=("$row"); fi
done
[[ -n $INV_ROW ]] || die 'release.inv is not in FILES.tsv'
FILES=("${OTHER[@]}" "$INV_ROW")

TMP=$(mktemp -d "${TMPDIR:-$HOME}/nbt.XXXXXX")

SSH_OPTS=(-p "$PORT" -o ConnectTimeout=15 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 -o StrictHostKeyChecking=ask -o HostKeyAlgorithms=+ssh-rsa)

echo "Connecting to NBT SSH: $USER_NAME@$HOST:$PORT"
echo 'Use the same SSH credentials as in JuiceSSH. No passwords are changed.'
ssh "${SSH_OPTS[@]}" -o ControlMaster=yes -o ControlPersist=no -o PubkeyAuthentication=no \
  -fNT -S "$TMP/s" "$USER_NAME@$HOST" || die 'SSH login failed'
MASTER=1

remote() {
  ssh -S "$TMP/s" -p "$PORT" -O check "$USER_NAME@$HOST" >/dev/null 2>&1 || die 'SSH session lost'
  ssh "${SSH_OPTS[@]}" -o BatchMode=yes -o ControlMaster=no -S "$TMP/s" -T "$USER_NAME@$HOST" "$1"
}
get() { remote "$1" </dev/null; }
same() { get "cat '$1'" | cmp -s -- "$2" -; }

check_a() {
  local state running
  state=$(get "cat '$INFO'") || die 'Cannot read slot state'
  running=$(echo "$state" | head -1)
  if [[ $running == running=b ]]; then
    die 'Car is running from Slot B. Switch to Slot A first: iDrive > Settings > About > select Slot A, then reboot.'
  fi
  [[ $state == $'running=a\nselected=a' ]] || die "Expected running=a and selected=a; got: $state"
  [[ $(get "cat '$P/slot'") == a ]] || die 'Slot selection file is not A'
  local av
  av=$(get "cat '$P/slot-a/version'" | tr -d '\r')
  [[ -n $av ]] || die 'Slot A has no version file: this is not a car with an existing Slot A'
  if [[ -z $A_VERSION ]]; then A_VERSION=$av; elif [[ $av != "$A_VERSION" ]]; then die 'Slot A changed during the installation'; fi
  get "test ! -e '$U' && test ! -L '$U'" || die 'Existing update staging found; will not overwrite it'
}

echo '[1/5] Read-only preflight'
[[ $(get 'uname -s') == QNX ]] || die 'Not QNX'
[[ $(get 'uname -r') == 6.5.0 ]] || die 'Unexpected QNX release'

# QNX id -u returns leading spaces
uid=$(get 'id -u' | tr -d ' \t\r\n')
[[ -n $uid ]] || die 'Cannot read UID (empty output from id -u)'
[[ $uid == 0 ]] || die "SSH shell is not root (UID=$uid)"

check_a

# The shared loader and manifest are never replaced. They must be one of the documented compatible ones
# (verify/plugin/COMPATIBLE.tsv), and must not change while this script runs.
shared_check() {
  local line
  line=$(get "cksum '$L/libNbtAndroidAuto.so'") || die 'Cannot read the shared loader'
  ck_split "$line" || die "Cannot read the shared loader checksum: $line"
  compat_ok loader "$CK_SIZE" "$CK_SUM" || die "Shared loader differs from the compatible list (${CK_SIZE} bytes, cksum ${CK_SUM}); it is never replaced here"
  if [[ -z $LOADER_CK ]]; then LOADER_CK="$CK_SIZE/$CK_SUM"; echo "  Loader: $COMPAT_DESC"; \
  elif [[ $LOADER_CK != "$CK_SIZE/$CK_SUM" ]]; then die 'Loader changed during transfer'; fi
  line=$(get "cksum '$L/NbtAndroidAuto.manifest'") || die 'Cannot read the shared manifest'
  ck_split "$line" || die "Cannot read the shared manifest checksum: $line"
  compat_ok manifest "$CK_SIZE" "$CK_SUM" || die "Shared manifest differs from the compatible list (${CK_SIZE} bytes, cksum ${CK_SUM})"
  if [[ -z $MANIFEST_CK ]]; then MANIFEST_CK="$CK_SIZE/$CK_SUM"; echo "  Manifest: $COMPAT_DESC"; \
  elif [[ $MANIFEST_CK != "$CK_SIZE/$CK_SUM" ]]; then die 'Manifest changed during transfer'; fi
}
shared_check
for f in wifi.conf.default wifi-firmware/rtl8821aufw.bin wifi-firmware/rtw8822b_fw.bin; do
  same "$P/$f" "verify/rt/$f" || die "Shared runtime file differs: $f"
done

free=$(get "df -kP '$ROOT'" | awk 'NR==2 {print $4}')
[[ $free =~ ^[0-9]+$ ]] && (( free >= 65536 )) || die 'Less than 64 MiB free on target filesystem'
echo "Free space: ${free} KiB. Slot A (${A_VERSION}), loader, manifest and Wi-Fi files verified."

echo "[2/5] Transfer $NFILES files (release.inv last) over Wi-Fi"
get "umask 077; mkdir '$STAGE' && mkdir '$STAGE/slot' && chmod 755 '$STAGE/slot'" \
  || die 'Cannot create staging directory'

i=0
for row in "${FILES[@]}"; do
  IFS=$'\t' read -r mode name <<< "$row"
  [[ $mode =~ ^(600|644|700|755)$ && $name =~ ^[a-zA-Z0-9_.-]+$ && $name != . && $name != .. ]] \
    || die "Invalid filename or mode in FILES.tsv: $mode $name"
  [[ -s slot/$name ]] || die "Empty or missing local file: slot/$name"
  ((++i))
  echo "  $i/$NFILES $name"
  remote "umask 077; cat > '$STAGE/slot/$name.tmp' && chmod '$mode' '$STAGE/slot/$name.tmp' && mv '$STAGE/slot/$name.tmp' '$STAGE/slot/$name'" \
    < "slot/$name" || die "Transfer failed: $name"
  same "$STAGE/slot/$name" "slot/$name" || die "Read-back mismatch: $name"
done

echo '[3/5] Full inventory and final read-back'
printf '%s\n' "${FILES[@]}" | cut -f2 | LC_ALL=C sort > "$TMP/expected"
get "ls -1a '$STAGE/slot'" | tr -d '\r' | awk '$0!="." && $0!=".."' | LC_ALL=C sort > "$TMP/actual"
diff -q "$TMP/expected" "$TMP/actual" || die 'Staging inventory mismatch (extra or missing files)'

for row in "${FILES[@]}"; do
  IFS=$'\t' read -r mode name <<< "$row"
  same "$STAGE/slot/$name" "slot/$name" || die "Final read-back mismatch: $name"
done

check_a
shared_check
echo 'PASS: $NFILES/$NFILES byte-identical. Slot A running, shared loader unchanged.'

echo '[4/5] Confirm activation'
echo ''
echo "New Slot B version: $B_VERSION"
echo 'The next normal reboot will apply Slot B. Slot A stays intact.'
echo 'Type exactly INSTALL B to queue, or press Enter to cancel.'
IFS= read -r answer
if [[ $answer != 'INSTALL B' ]]; then
  echo "Cancelled. Staging retained: $STAGE"
  exit 0
fi

check_a

echo '[5/5] Publish install b request'
# Write request.tmp and verify it BEFORE publishing
get "umask 077; \
  echo 'install b' > '$STAGE/request.tmp' && \
  chmod 644 '$STAGE/request.tmp'" \
  || die 'Failed to create request file in staging'

pre_req=$(get "cat '$STAGE/request.tmp'" | tr -d '\r')
[[ $pre_req == 'install b' ]] || die "Pre-publish request verify failed: got '$pre_req'"
pre_size=$(get "ls -l '$STAGE/request.tmp'" | awk '{print $5}')
[[ $pre_size == 10 ]] || die "Pre-publish request size is $pre_size, expected 10"

# Verify file permissions in staging
perm_errors=0
while IFS=$'\t' read -r mode name; do
  [[ $name =~ ^[a-zA-Z0-9_.-]+$ && $name != . && $name != .. ]] || continue
  actual_perm=$(get "ls -l '$STAGE/slot/$name'" | awk '{print $1}')
  case "$mode" in
    700) [[ $actual_perm == -rwx------ ]] || { echo "WARN: $name perm=$actual_perm expected 700"; ((++perm_errors)); } ;;
    755) [[ $actual_perm == -rwxr-xr-x ]] || { echo "WARN: $name perm=$actual_perm expected 755"; ((++perm_errors)); } ;;
    644) [[ $actual_perm == -rw-r--r-- ]] || { echo "WARN: $name perm=$actual_perm expected 644"; ((++perm_errors)); } ;;
    600) [[ $actual_perm == -rw------- ]] || { echo "WARN: $name perm=$actual_perm expected 600"; ((++perm_errors)); } ;;
  esac
done < FILES.tsv
(( perm_errors == 0 )) || die "$perm_errors file(s) have wrong permissions in staging"

# Atomic publish: rename request.tmp to request, then move staging to final
get "mv '$STAGE/request.tmp' '$STAGE/request' && \
  test ! -e '$U' && test ! -L '$U' && \
  mv '$STAGE' '$U'" \
  || die 'Queueing failed or uncertain; do not reboot. Run status.sh.'

# Post-publication verification
req=$(get "cat '$U/request'" | tr -d '\r')
[[ $req == 'install b' ]] || die "Post-publish request verification failed: got '$req'"

req_size=$(get "ls -l '$U/request'" | awk '{print $5}')
[[ $req_size == 10 ]] || die "Post-publish request size is $req_size, expected 10"

ver=$(get "cat '$U/slot/version'" | tr -d '\r')
[[ $ver == "$B_VERSION" ]] || die "Queued version mismatch: got '$ver', expected '$B_VERSION'"

slot_count=$(get "ls -1 '$U/slot'" | wc -l)
(( slot_count == NFILES )) || die "Published staging has $slot_count files, expected $NFILES"

echo "$A_VERSION" > .slot-a-baseline     # local: verify.sh checks that Slot A is unchanged after the reboot

# Mandatory independent verification (status.sh over the same SSH session) before any reboot advice.
echo ''
echo 'Verifying the queued update with status.sh ...'
st_out="$TMP/status.out"
st_rc=0
NBT_SSH_CONTROL="$TMP/s" bash ./status.sh "$PORT" > "$st_out" 2>&1 < /dev/null || st_rc=$?
cat "$st_out"
if (( st_rc != 0 )) || ! grep -q '^  pending-update: VALID$' "$st_out"; then
  die 'Queued update NOT verified by status.sh (exit '"$st_rc"'). Do NOT reboot. Fix or investigate first.'
fi

echo ''
echo 'QUEUED OK: install b'
echo "Version: $B_VERSION"
echo "$NFILES/$NFILES files verified (status.sh: pending-update VALID)."
echo ''
echo 'Next steps:'
echo '1. Perform ONE normal reboot manually (park, stable power).'
echo '2. Wait 3-5 minutes for boot to complete.'
echo '3. Check About for new version and Slot B.'
echo '4. Run verify.sh to confirm installation.'
echo '5. Test Wireless Android Auto.'
echo ''
echo 'No automatic reboot performed.'
