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

[[ -s slot/version ]] || { echo 'STOP: slot/version not found in package'; exit 1; }
[[ -f FILES.tsv ]] || { echo 'STOP: FILES.tsv not found in package'; exit 1; }
sha256sum -c SHA256SUMS --quiet || { echo 'STOP: Local package integrity check failed'; exit 1; }
[[ -f common.sh ]] || { echo 'STOP: common.sh not found in package'; exit 1; }
. ./common.sh
pkg_check

echo "NBT AACP Status Check (read-only)"
echo "Connecting to $USER_NAME@$HOST:$PORT ..."
echo ''

# Collect raw data via SSH. No awk, wc, or tr on remote side — all parsing local.
cmd="cat '$INFO' 2>/dev/null || echo 'ERROR_SLOT_INFO'"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; cat '$P/slot' 2>/dev/null || echo 'ERROR_SLOT'"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; cat '$P/slot-a/version' 2>/dev/null || echo 'ERROR_A_VER'"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; cat '$P/slot-b/version' 2>/dev/null || echo 'ERROR_B_VER'"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; test -L '$U' && echo 'SYMLINK' || echo 'OK'"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; test -d '$U' && echo 'EXISTS' || echo 'NONE'"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; cat '$U/request' 2>/dev/null || echo 'NO_REQUEST'"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; cksum '$U/request' 2>/dev/null || echo 'NO_REQUEST_CKSUM'"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; ls -1a '$U/slot' 2>/dev/null || echo 'NO_SLOT_DIR'"
cmd="$cmd; echo ''; echo '---MARK---'"
# Checksum each expected file individually (no for loop on remote)
while IFS=$'\t' read -r _mode name; do
  [[ $name =~ ^[a-zA-Z0-9_.-]+$ && $name != . && $name != .. ]] || continue
  cmd="$cmd; cksum '$U/slot/$name' 2>/dev/null || echo 'MISSING $name'"
done < FILES.tsv
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; test -f '$P/slot-b/proven' && echo 'proven' || echo 'not-proven'"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; ls -la '$ROOT/Plugins/NbtAndroidAuto/libNbtAndroidAuto.so' 2>/dev/null || echo 'loader: MISSING'"
cmd="$cmd; ls -la '$ROOT/Plugins/NbtAndroidAuto/NbtAndroidAuto.manifest' 2>/dev/null || echo 'manifest: MISSING'"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; ls -1d ${U}.wifi-* 2>/dev/null || echo 'none'"
cmd="$cmd; echo ''; echo '---MARK---'"
cmd="$cmd; df -kP '$ROOT'"

# install.sh passes its open SSH session (no second password prompt); standalone runs log in themselves
SSH_REUSE=()
[[ -n ${NBT_SSH_CONTROL:-} ]] && SSH_REUSE=(-o ControlMaster=no -S "$NBT_SSH_CONTROL")
out=$(ssh -p "$PORT" -o ConnectTimeout=15 -o StrictHostKeyChecking=ask \
  -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAuthentication=no "${SSH_REUSE[@]}" \
  -T "$USER_NAME@$HOST" "$cmd" 2>&1 | tr -d '\r') || { echo "SSH connection failed."; exit 1; }

# All parsing done locally in Termux
field() {
  local n=$1 c=0
  local -a buf=()
  while IFS= read -r line; do
    if [[ $line == '---MARK---' ]]; then c=$((c + 1)); continue; fi
    if (( c == n )); then buf+=("$line"); fi
  done <<< "$out"
  local s=0 e=${#buf[@]}
  (( e == 0 )) && return 0
  while (( s < e )) && [[ -z ${buf[$s]} ]]; do ((s++)); done
  while (( e > s )) && [[ -z ${buf[$((e-1))]} ]]; do ((e--)); done
  for (( ; s < e; s++ )); do echo "${buf[$s]}"; done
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

slot_file=$(field 1)
a_ver=$(field 2)
b_ver=$(field 3)
u_link=$(field 4)
u_exists=$(field 5)
req_content=$(field 6)
req_cksum_line=$(field 7)
slot_listing=$(field 8)
slot_cksums=$(field 9)
proven=$(field 10)

echo "=== Slot State ==="
echo "  running=$running  selected=$selected  slot-file=$slot_file"
echo "  Slot A: $a_ver"
echo "  Slot B: $b_ver"
echo "  Proven: $proven"
echo ''
echo "=== Loader and Manifest ==="
echo "  $(field 11)"
echo ''
echo "=== Staging Directories ==="
echo "  $(field 12)"
echo ''
echo "=== Disk Space ==="
field 13
echo ''

echo "=== Update State ==="

update_ok=1
update_status=''
update_errors=()
ufail() { update_ok=0; update_errors+=("$1"); }

if [[ $u_link == SYMLINK ]]; then
  update_status='INVALID'
  ufail 'NbtAndroidAutoUpdate is a symlink'
elif [[ $u_exists == NONE ]]; then
  update_status='NO'
elif [[ $req_content == NO_REQUEST ]]; then
  update_status='INCOMPLETE'
  ufail 'directory exists but no request file'
else
  # Pending update exists — validate fully against local payload

  if [[ $req_content != 'install b' ]]; then
    ufail "request content: '$req_content' (expected 'install b')"
  fi

  if [[ $req_cksum_line == NO_REQUEST_CKSUM ]]; then
    ufail 'cannot read request file cksum'
  else
    req_size=''
    read -r _ req_size _ <<< "$req_cksum_line" || true
    if [[ $req_size != 10 ]]; then
      ufail "request size: $req_size (expected 10)"
    fi
  fi

  if [[ $running != a ]]; then
    ufail "running slot is '$running', expected 'a'"
  fi
  if [[ $selected != a ]]; then
    ufail "selected slot is '$selected', expected 'a'"
  fi
  if [[ $slot_file != a ]]; then
    ufail "slot file is '$slot_file', expected 'a'"
  fi

  # Exact filename match against FILES.tsv — no extras, no missing
  if [[ $slot_listing == NO_SLOT_DIR ]]; then
    ufail 'slot directory missing from staging'
  else
    name_diff=$(diff \
      <(cut -f2 FILES.tsv | LC_ALL=C sort) \
      <(echo "$slot_listing" | awk '$0!="." && $0!=".." && $0!=""' | LC_ALL=C sort) \
      2>&1) || true
    if [[ -n $name_diff ]]; then
      while IFS= read -r d; do
        case "$d" in
          \<*) ufail "missing from staging: ${d#< }" ;;
          \>*) ufail "unexpected in staging: ${d#> }" ;;
        esac
      done <<< "$name_diff"
    fi
  fi

  # Checksum match against local payload
  declare -A remote_cks
  while IFS= read -r ckline; do
    [[ -z $ckline ]] && continue
    if [[ $ckline == MISSING* ]]; then
      mname=${ckline#MISSING }
      remote_cks[$mname]="MISSING"
      continue
    fi
    read -r rsum rsize rpath <<< "$ckline"
    rname=${rpath##*/}
    remote_cks[$rname]="$rsum $rsize"
  done <<< "$slot_cksums"

  while IFS=$'\t' read -r _mode name; do
    [[ $name =~ ^[a-zA-Z0-9_.-]+$ && $name != . && $name != .. ]] || continue
    local_ck=$(cksum < "slot/$name")
    read -r lsum lsize <<< "$local_ck"
    if [[ -z ${remote_cks[$name]+x} ]]; then
      ufail "no checksum for staged: $name"
    elif [[ ${remote_cks[$name]} == MISSING ]]; then
      ufail "missing from staging: $name"
    else
      read -r rsum rsize <<< "${remote_cks[$name]}"
      if [[ $rsum != "$lsum" || $rsize != "$lsize" ]]; then
        ufail "checksum mismatch: $name"
      fi
    fi
  done < FILES.tsv

  if (( update_ok )); then
    update_status='VALID'
  else
    update_status='INVALID'
  fi
fi

echo "  pending-update: $update_status"
if [[ $update_status == VALID ]]; then
  echo "  queued-version: $(cat slot/version)"
fi
for err in "${update_errors[@]+"${update_errors[@]}"}"; do
  echo "  ERROR: $err"
done

echo ''
echo '=== Guidance ==='

if [[ $update_status == VALID ]]; then
  echo 'A valid update is queued and verified against the local payload.'
  echo '  - Reboot the car once (park, stable power).'
  echo '  - After boot, run verify.sh.'
  echo 'If you did NOT queue this update:'
  echo '  - Do NOT reboot until you understand what is queued.'
  exit 0
elif [[ $update_status == INVALID ]]; then
  echo 'STOP: Staged update is INVALID.'
  for err in "${update_errors[@]+"${update_errors[@]}"}"; do
    echo "  - $err"
  done
  echo '  - Do NOT reboot.'
  echo '  - Do NOT re-run installation over existing staging.'
  exit 1
elif [[ $update_status == INCOMPLETE ]]; then
  echo 'STOP: Update directory exists but has NO request file.'
  echo '  - Do NOT reboot.'
  echo '  - Do NOT re-run installation over existing staging.'
  exit 1
elif [[ $running == b ]]; then
  echo 'Car is running Slot B.'
  if [[ $proven == proven ]]; then
    echo 'Slot B is proven. Run verify.sh for full file check.'
  else
    echo 'Slot B is not yet proven. Wait 2+ minutes and check again.'
  fi
  exit 0
elif [[ $running == a ]]; then
  staging_dirs=$(field 12)
  if [[ $staging_dirs != none ]]; then
    echo 'Slot A is running. Leftover staging directory found.'
    echo 'The previous install may have been interrupted.'
    echo 'You can re-run install.sh to try again.'
  else
    echo 'Slot A is running. No pending update. Ready for install.'
  fi
  exit 0
else
  echo 'Could not determine car state. Check output above.'
  exit 1
fi
