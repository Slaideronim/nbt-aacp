#!/usr/bin/env bash
# Read-only diagnostics: collects state and the newest session logs from the car into ONE local text file to send to
# the developer. Changes nothing on the car. remote.conf, keys and certificates are never read.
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
INFO=/fs/ram3/nbt-aa-slot-info
sha256sum -c SHA256SUMS --quiet || { echo 'STOP: Local package integrity check failed'; exit 1; }
[[ -f common.sh ]] || { echo 'STOP: common.sh not found in package'; exit 1; }
. ./common.sh
OUTFILE=${NBT_LOGS_OUT:-nbt-aacp-logs-$(date +%Y%m%d-%H%M%S).txt}
SSH=(ssh -p "$PORT" -o ConnectTimeout=15 -o StrictHostKeyChecking=ask -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAuthentication=no -T "$USER_NAME@$HOST")

# what looks like a secret is blanked locally before anything is written
redact() { sed -E 's/((pass(word|wd)?|secret|token|psk|key)[A-Za-z_]*[ \t]*[=:][ \t]*).*/\1[redacted]/I' | tr -d '\r'; }

echo "Reading (read-only) from $USER_NAME@$HOST:$PORT ..."
cmd="echo '## slot info'; cat '$INFO' 2>&1; echo ''"
cmd="$cmd; echo '## slot file'; cat '$P/slot' 2>&1"
cmd="$cmd; echo '## slot-a version'; cat '$P/slot-a/version' 2>&1"
cmd="$cmd; echo '## slot-b version'; cat '$P/slot-b/version' 2>&1"
cmd="$cmd; echo '## update dir'; ls -la '$U' 2>&1"
cmd="$cmd; echo '## runtime dir'; ls -la '$P' 2>&1"
cmd="$cmd; echo '## slot-b dir'; ls -la '$P/slot-b' 2>&1"
cmd="$cmd; echo '## logs dir'; ls -1 '$P/logs' 2>&1"
state=$("${SSH[@]}" "$cmd" | redact) || { echo 'STOP: SSH failed'; exit 1; }

names=$(echo "$state" | awk '/^## logs dir$/ {on=1; next} /^## / {on=0} on' | tail -n 3)
body=''
if [[ -n $names ]]; then
  cmd2=''
  while IFS= read -r n; do
    [[ $n =~ ^[a-zA-Z0-9_.-]+$ ]] || continue
    cmd2="$cmd2; echo '## log $n (last 200 lines)'; tail -n 200 '$P/logs/$n' 2>&1"
  done <<< "$names"
  [[ -n $cmd2 ]] && body=$("${SSH[@]}" "${cmd2#; }" | redact) || true
fi
{
  echo "NBT AACP logs; package $(cat slot/version); collected $(date)"
  echo "$state"
  echo "$body"
} > "$OUTFILE"
chmod 600 "$OUTFILE"
echo "Saved: $OUTFILE ($(wc -l < "$OUTFILE" | tr -d ' ') lines). Send this file; it holds no passwords or keys."
