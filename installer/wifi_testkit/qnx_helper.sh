# Simulated QNX 6.5 commands for the mock ssh (sourced on the host side; the car's tree is a folder)
uname() { case "$1" in -s) cat "$_SD/uname_s";; -r) cat "$_SD/uname_r";; *) cat "$_SD/uname_s";; esac; }
id() { [[ "${1:-}" == "-u" ]] && { cat "$_SD/uid"; return; }; echo "uid=0(root) gid=0(root)"; }
df() {
  echo "Filesystem     1024-blocks      Used Available Capacity Mounted on"
  echo "/dev/hd0p2       1048576    917504   $(cat "$_SD/free_kb")      88% /var/opt/hmi/data/rw"
}
cksum() {
  local f="$1"
  if [[ "$f" == "$_QF"* ]]; then
    local orig="${f#$_QF}"
    command cksum "$f" | awk -v p="$orig" '{print $1, $2, p}'
  else
    command cksum "$@"
  fi
}
pidin() { if [[ -f "$_SD/pidin_output" ]]; then cat "$_SD/pidin_output"; else echo 'pidin-unavailable'; fi; }
