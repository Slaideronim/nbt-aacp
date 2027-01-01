#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Build-host helper for the USB release (docker only runs on the build host, never in the dev container).
#
#   scripts/usb_build_host.sh sync [--worktree]   copy this checkout's HEAD (+ uncommitted changes with --worktree) to
#                                                  $NBT_BUILD_DIR on $NBT_BUILD_HOST (.git included: version stamps)
#   scripts/usb_build_host.sh local                copy local/ (toolchain deps, owner files) from $NBT_LOCAL_SRC on the host
#   scripts/usb_build_host.sh build [id]           full QNX build in docker (35-70 min), log: $NBT_LOG_DIR/build-<id>.log
#   scripts/usb_build_host.sh status [id]          tail of that log
#   scripts/usb_build_host.sh fetch <dest>         copy the newest build/qnx-build-* (programs, plugin-resources, work/src,
#                                                  build.log) to <dest> here
#   scripts/usb_build_host.sh clean                remove $NBT_BUILD_DIR/build (root-owned files, via docker)
#
# Env (defaults): NBT_BUILD_HOST=vmhost  NBT_BUILD_DIR=/tmp/nbt-usb-build  NBT_LOG_DIR=/tmp/nbt-usb-logs
#                 NBT_LOCAL_SRC=/tmp/nbt-rc3-build/local (read only)  NBT_QNX_ROOT=/tmp/qnx-rootfs
# Never touches /tmp/nbt-rc3-build (besides reading its local/), releases/ or release/. Only directories named
# /tmp/nbt-usb-* are ever written or removed.
set -euo pipefail
HOST=${NBT_BUILD_HOST:-vmhost}
DIR=${NBT_BUILD_DIR:-/tmp/nbt-usb-build}
LOGS=${NBT_LOG_DIR:-/tmp/nbt-usb-logs}
LOCAL_SRC=${NBT_LOCAL_SRC:-/tmp/nbt-rc3-build/local}
QNX=${NBT_QNX_ROOT:-/tmp/qnx-rootfs}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SSH=(ssh -o BatchMode=yes "$HOST")
case "$DIR" in /tmp/nbt-usb-*) ;; *) echo "refusing NBT_BUILD_DIR=$DIR (must be /tmp/nbt-usb-*)" >&2; exit 2;; esac
case "$LOGS" in /tmp/nbt-usb-*) ;; *) echo "refusing NBT_LOG_DIR=$LOGS (must be /tmp/nbt-usb-*)" >&2; exit 2;; esac

cmd=${1:-}; shift || true
case "$cmd" in
sync)
    worktree=0; [ "${1:-}" = "--worktree" ] && worktree=1
    cd "$ROOT"
    tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
    git clone -q --depth 1 --no-local "file://$ROOT" "$tmp/clone"
    "${SSH[@]}" "mkdir -p '$DIR' '$LOGS'"
    tar -C "$tmp/clone" -cf - .git | "${SSH[@]}" "tar -C '$DIR' -xf -"
    if [ $worktree = 1 ]; then
        { git ls-files; git ls-files --others --exclude-standard; } | sort -u \
            | grep -v '^modules/\|^\.claude/\|^\.autonomous/\|^release/' > "$tmp/list"
        while read -r f; do [ -e "$f" ] && echo "$f"; done < "$tmp/list" > "$tmp/list2"
    else
        git archive HEAD | "${SSH[@]}" "tar -C '$DIR' -xf -"
        echo "synced HEAD $(git rev-parse --short=8 HEAD) to $HOST:$DIR"
        exit 0
    fi
    tar -cf - -T "$tmp/list2" | "${SSH[@]}" "tar -C '$DIR' -xf -"
    echo "synced $(wc -l < "$tmp/list2") files (HEAD $(git rev-parse --short=8 HEAD) + working tree) to $HOST:$DIR"
    ;;
local)
    "${SSH[@]}" "sudo -n docker run --rm -v '$LOCAL_SRC':/src:ro -v '$DIR':/dst alpine:3.19 sh -c 'rm -rf /dst/local && cp -a /src /dst/local' && du -sh '$DIR/local'"
    ;;
build)
    id=${1:-$(date +%Y%m%dT%H%M%S)}
    epoch=$(git -C "$ROOT" log -1 --format=%ct HEAD)
    # a small runner on the host (no nested quoting through ssh); the log is the only output
    "${SSH[@]}" "mkdir -p '$LOGS' && cat > '$LOGS/run_build.sh' && chmod +x '$LOGS/run_build.sh'" <<EOS
#!/bin/bash
sudo -n docker run --rm --label project=nbt-aacp --name nbt-build-\$1 --platform linux/amd64 \\
  -v '$DIR':/build -v '$QNX/opt/qnx650':/sdk/qnx -v '$QNX/etc/qnx':/etc/qnx \\
  -e NBT_QNX650=/sdk/qnx -e QNX_CONFIGURATION=/etc/qnx -e QNX_HOST=/sdk/qnx/host/linux/x86 \\
  -e QNX_TARGET=/sdk/qnx/target/qnx6 -e SOURCE_DATE_EPOCH=$epoch \\
  nbt-final-builder:latest \\
  bash -c 'chmod 777 /sdk/qnx/license/ /etc/qnx/license/ 2>/dev/null; git config --global --add safe.directory /build && cd /build && python3 scripts/build_all.py --jobs 1 --final' \\
  > "$LOGS/build-\$1.log" 2>&1
echo EXIT=\$? >> "$LOGS/build-\$1.log"
EOS
    "${SSH[@]}" "nohup '$LOGS/run_build.sh' '$id' > /dev/null 2>&1 &"
    echo "build started: log $HOST:$LOGS/build-$id.log (scripts/usb_build_host.sh status $id)"
    ;;
status)
    id=${1:-}
    "${SSH[@]}" "f=\$( [ -n '$id' ] && echo '$LOGS/build-$id.log' || ls -t '$LOGS'/build-*.log | head -1 ); echo \$f; tail -n 5 \"\$f\""
    ;;
fetch)
    dest=${1:?usage: fetch <dest>}
    [ -e "$dest" ] && { echo "$dest exists" >&2; exit 2; }
    latest=$("${SSH[@]}" "ls -d '$DIR'/build/qnx-build-* | tail -1")
    mkdir -p "$dest"
    "${SSH[@]}" "cd '$latest' && tar -cf - programs plugin-resources build.log work/src" | tar -C "$dest" -xf -
    echo "fetched $latest -> $dest"
    ;;
clean)
    "${SSH[@]}" "sudo -n docker run --rm -v '$DIR':/b alpine:3.19 rm -rf /b/build"
    ;;
*)
    sed -n 2,20p "$0"; exit 2;;
esac
