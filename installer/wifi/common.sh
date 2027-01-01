# Shared by install.sh, check.sh, status.sh, verify.sh and logs.sh. Sourced only AFTER `sha256sum -c SHA256SUMS`
# succeeded, so a changed copy of this file never runs. Local (Termux) code only: nothing here is sent to the car.
declare -F die >/dev/null || die() { echo "STOP: $*" >&2; exit 1; }

# 38 slot files + release.inv (the boot service's inventory) = NFILES; release.inv is always written LAST.
NFILES=39
# The package itself: NFILES files listed once, every MANDATORY.txt name listed, present and non-empty.
pkg_check() {
  [[ -s slot/version ]] || die 'slot/version not found in package'
  [[ -f FILES.tsv ]] || die 'FILES.tsv not found in package'
  local n u m
  n=$(wc -l < FILES.tsv); n=${n//[[:space:]]/}
  (( n == NFILES )) || die "FILES.tsv has $n entries, expected $NFILES"
  u=$(cut -f2 FILES.tsv | LC_ALL=C sort -u | wc -l); u=${u//[[:space:]]/}
  (( u == NFILES )) || die "FILES.tsv has duplicate entries ($u unique of $n)"
  cut -f2 FILES.tsv | grep -qx -- release.inv || die 'release.inv is not listed in FILES.tsv'
  [[ -s slot/release.inv ]] || die 'slot/release.inv missing or empty in the package'
  [[ -s MANDATORY.txt ]] || die 'MANDATORY.txt not found in package'
  while IFS= read -r m; do
    [[ $m =~ ^[a-zA-Z0-9_.-]+$ ]] || die "invalid name in MANDATORY.txt: $m"
    cut -f2 FILES.tsv | grep -qx -- "$m" || die "mandatory file is not listed in FILES.tsv: $m"
    [[ -s slot/$m ]] || die "mandatory file is missing or empty in the package: slot/$m"
  done < MANDATORY.txt
  [[ -s verify/plugin/COMPATIBLE.tsv ]] || die 'verify/plugin/COMPATIBLE.tsv not found in package'
}

# compat_ok <loader|manifest> <size> <cksum>: is this shared file one the package documents as compatible?
# The list is data (verify/plugin/COMPATIBLE.tsv: kind, size, POSIX cksum, description). The installer never writes
# the shared loader or manifest: it only refuses to continue when they are not on the list.
COMPAT_DESC=''
compat_ok() {
  local k s c d
  while IFS=$'\t' read -r k s c d; do
    [[ $k == "$1" && $s == "$2" && $c == "$3" ]] && { COMPAT_DESC=$d; return 0; }
  done < verify/plugin/COMPATIBLE.tsv
  return 1
}

# ck_split "<cksum line>": sets CK_SUM and CK_SIZE (numeric) or returns 1
CK_SUM=''; CK_SIZE=''
ck_split() {
  local line=${1//$'\r'/} rest
  read -r CK_SUM CK_SIZE rest <<< "$line"
  [[ $CK_SUM =~ ^[0-9]+$ && $CK_SIZE =~ ^[0-9]+$ ]]
}
