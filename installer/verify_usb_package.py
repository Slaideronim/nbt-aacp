#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Independent verifier of a finished UPD12345.BIN (the file that goes onto the USB stick).

    python3 installer/verify_usb_package.py UPD12345.BIN --workflow clean|update|uninstall
            [--built build/qnx-build-<time>] [--repo .] [--pem-dir local/pem] [--version V] [--json]

It reads the archive as the head unit's SWIP extractor would and compares it with the build output, not with the
installer's own payload folder: it imports only installer/usb_inventory.py (the list of files), never the installer
that built the archive. Exit status 0 only when every check passes (WARN and INFO do not fail).

Checks: archive frame (the /var link, the SWIP marker, regular files only, paths below the link, no duplicates, owner,
fixed mtime); the exact set of files (no missing, no extra, each of the 22 boot-service files non-empty) with
modes; every file byte for byte against its source (build/programs, build/plugin-resources, repo scripts, local/pem,
local/remote.conf, local/wifi) by size and SHA-256; the version file and the version's form (+CLEAN/+DIRTY); the request
(last entry, text); workflow rules (clean: loader + manifest staged and written directly, identical; update: neither;
both: no slot A, no SRM / /var/opt/sys, nothing outside NbtAndroidAutoUpdate and Plugins/NbtAndroidAuto); the loader
itself (32-bit x86 ELF shared object without NEEDED entries, naming every boot-service file).
Without --built the byte comparison is skipped and reported as such."""
import argparse
import hashlib
import io
import json
import re
import struct
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import usb_inventory as inv  # noqa: E402

FAIL, WARN, INFO = 'FAIL', 'WARN', 'INFO'


def posix_cksum(data):
    table = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7) if c & 0x80000000 else (c << 1)
        table.append(c & 0xFFFFFFFF)
    crc = 0
    for b in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ table[((crc >> 24) ^ b) & 0xFF]
    n = len(data)
    while n:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ table[((crc >> 24) ^ (n & 0xFF)) & 0xFF]
        n >>= 8
    return (~crc) & 0xFFFFFFFF


def check_inventory(rep, got_slot):
    """release.inv, parsed here independently of the installer that wrote it (format: usb_inventory.build_inventory):
    the self digest, one line per slot file with size / SHA-256 / executable flag equal to the archive's bytes and mode,
    every one of the 38 names listed, every mandatory binary executable, the version line = the version file."""
    if inv.INVENTORY_NAME not in got_slot:
        rep.add(FAIL, 'slot/%s missing: the boot service refuses a slot without it' % inv.INVENTORY_NAME)
        return
    raw = got_slot[inv.INVENTORY_NAME][1]
    idx = raw.rfind(b'inv-sha256 ')
    if idx < 0 or not raw.endswith(b'\n') or raw[idx:].count(b'\n') != 1 or raw.count(b'inv-sha256 ') != 1:
        rep.add(FAIL, 'release.inv has no single final inv-sha256 line')
        return
    if hashlib.sha256(raw[:idx]).hexdigest().encode() != raw[idx + 11:-1]:
        rep.add(FAIL, 'release.inv self digest does not match')
    try:
        lines = raw[:idx].decode('ascii').split('\n')[:-1]
    except UnicodeDecodeError:
        rep.add(FAIL, 'release.inv is not ASCII')
        return
    if len(lines) < 2 or lines[0] != inv.INVENTORY_FORMAT or not lines[1].startswith('version '):
        rep.add(FAIL, 'release.inv header is wrong')
        return
    listed = {}
    for line in lines[2:]:
        t = line.split(' ')
        if len(t) != 5 or t[0] != 'file' or t[1] in listed or not re.fullmatch(r'[0-9a-f]{64}', t[3]) or t[4] not in 'xn':
            rep.add(FAIL, 'release.inv line malformed: %r' % line[:80])
            continue
        listed[t[1]] = t
    for name in sorted(set(inv.SLOT_FILES) - set(listed)):
        rep.add(FAIL, 'release.inv does not list %s' % name)
    for name in sorted(set(listed) - set(inv.SLOT_FILES)):
        rep.add(FAIL, 'release.inv lists an unknown file %s' % name)
    for name, t in sorted(listed.items()):
        if name not in got_slot:
            continue
        mode, body = got_slot[name]
        if int(t[2]) != len(body) or hashlib.sha256(body).hexdigest() != t[3]:
            rep.add(FAIL, 'release.inv entry of %s differs from the archive (size/sha256)' % name)
        if (t[4] == 'x') != bool(mode & 0o111):
            rep.add(FAIL, 'release.inv executable flag of %s differs from the archive mode %o' % (name, mode))
        if name in inv.MANDATORY_SLOT_BINARIES and t[4] != 'x':
            rep.add(FAIL, 'mandatory binary %s is not flagged executable' % name)
    ver = got_slot.get('version', (0, b''))[1].decode('ascii', 'replace').rstrip('\n')
    if lines[1][len('version '):] != ver:
        rep.add(FAIL, 'release.inv version %r differs from the version file %r' % (lines[1][8:], ver))
    else:
        rep.add(INFO, 'release.inv: %d files, self digest and every entry match the archive' % len(listed))


def elf_problems(data):
    """[] when data is a 32-bit little-endian x86 ELF shared object without DT_NEEDED entries."""
    if len(data) < 52 or data[:4] != b'\x7fELF':
        return ['not an ELF file']
    if data[4] != 1 or data[5] != 1:
        return ['not a 32-bit little-endian ELF']
    e_type, e_machine = struct.unpack_from('<HH', data, 16)
    if e_type != 3:
        return ['ELF type %d is not a shared object' % e_type]
    if e_machine != 3:
        return ['ELF machine %d is not Intel 80386' % e_machine]
    e_phoff, = struct.unpack_from('<I', data, 28)
    e_phentsize, e_phnum = struct.unpack_from('<HH', data, 42)
    problems = []
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        if off + 32 > len(data):
            return ['program header table is truncated']
        p_type, p_offset, _, _, p_filesz = struct.unpack_from('<IIIII', data, off)
        if p_type == 2:   # PT_DYNAMIC
            for j in range(0, p_filesz, 8):
                if p_offset + j + 8 > len(data):
                    return ['dynamic section is truncated']
                tag, _ = struct.unpack_from('<iI', data, p_offset + j)
                if tag == 0:
                    break
                if tag == 1:
                    problems.append('the loader has a NEEDED entry (it must name no library)')
                    break
    return problems


class Report:
    def __init__(self):
        self.rows = []

    def add(self, level, text):
        self.rows.append((level, text))

    def failed(self):
        return [t for lv, t in self.rows if lv == FAIL]


def expected_bytes(origin, rel, built, repo, pem_dir):
    """The bytes a file must have, from its source; None when the source is not given; raises FileNotFoundError."""
    if origin == 'programs':
        base = built and built / 'programs'
    elif origin == 'resources':
        base = built and built / 'plugin-resources'
    elif origin == 'repo':
        base = repo
    elif origin == 'local':
        base = repo and repo / 'local'
    elif origin == 'pem':
        base = pem_dir or (repo and repo / 'local' / 'pem')
    else:
        return None
    if base is None:
        return None
    data = (base / rel).read_bytes()
    if rel.endswith('.sh'):
        data = data.replace(b'\r\n', b'\n')      # make_payload: the car's shell does not accept CR
    return data


def verify(bin_path, workflow, built=None, repo=None, pem_dir=None, version=None, reference_loader=False):
    rep = Report()
    data = Path(bin_path).read_bytes()
    rep.add(INFO, 'archive %s: %d bytes, SHA-256 %s' % (bin_path, len(data), hashlib.sha256(data).hexdigest()))
    if workflow not in inv.WORKFLOWS:
        rep.add(FAIL, 'unknown workflow %r' % workflow)
        return rep
    profile = inv.WORKFLOWS[workflow]
    try:
        tar = tarfile.open(fileobj=io.BytesIO(data))
        members = tar.getmembers()
    except (tarfile.TarError, EOFError) as exc:
        rep.add(FAIL, 'not a readable tar archive: %s' % exc)
        return rep
    link_name = '%s/%s' % (inv.SWIP_PREFIX, inv.SWIP_IDENT)
    prefix = link_name + '/'
    if len(members) < 3 or not members[0].issym() or members[0].name != link_name or \
            members[0].linkname != inv.SWIP_LINK_TARGET:
        rep.add(FAIL, 'first entry must be the symlink %s -> %s' % (link_name, inv.SWIP_LINK_TARGET))
        return rep
    if members[1].name != inv.SWIP_PREFIX or not members[1].isreg() or members[1].size != 0:
        rep.add(FAIL, 'second entry must be the empty SWIP marker file %s' % inv.SWIP_PREFIX)
    files = {}
    order = []
    for m in members[2:]:
        name = m.name
        if not m.isreg():
            rep.add(FAIL, 'not a regular file: %s (type %r)' % (name, m.type))
            continue
        if not name.startswith(prefix) or '..' in name.split('/') or name.startswith('/'):
            rep.add(FAIL, 'path outside the /var link: %s' % name)
            continue
        rel = name[len(prefix):]
        if rel in files:
            rep.add(FAIL, 'duplicate entry: %s' % rel)
            continue
        if m.uid != 0 or m.gid != 0:
            rep.add(FAIL, 'owner is not root: %s' % rel)
        if m.mtime != inv.SWIP_MTIME:
            rep.add(FAIL, 'mtime is not the fixed %d: %s' % (inv.SWIP_MTIME, rel))
        files[rel] = (m.mode & 0o7777, tar.extractfile(m).read())
        order.append(rel)
    for rel, (mode, body) in files.items():
        if not body:
            rep.add(FAIL, 'zero-length file: %s' % rel)
        if not (rel.startswith(inv.STAGE) or rel.startswith(inv.PLUGIN_LIVE)):
            rep.add(FAIL, 'writes outside NbtAndroidAutoUpdate and Plugins/NbtAndroidAuto: %s' % rel)
        if any(rel.startswith(p) for p in inv.FORBIDDEN_PREFIXES) or any(s in rel for s in inv.FORBIDDEN_SUBSTRINGS):
            rep.add(FAIL, 'forbidden path (SRM, slot A, runtime or system folder): %s' % rel)
    request_rel = inv.STAGE + 'request'
    if not order or order[-1] != request_rel:
        rep.add(FAIL, 'the request must be the last entry')
    elif files[request_rel][1] != profile['request'].encode('ascii') or files[request_rel][0] != 0o644:
        rep.add(FAIL, 'request is %r mode %o, expected %r mode 644' % (files[request_rel][1], files[request_rel][0],
                                                                        profile['request']))
    else:
        rep.add(INFO, 'request: %r' % profile['request'])
    if profile['slot'] == 'a' or b'install a' in files.get(request_rel, (0, b''))[1] or \
            b'install auto' in files.get(request_rel, (0, b''))[1]:
        rep.add(FAIL, 'the request may target slot B only')
    if workflow == 'uninstall':
        extra = [r for r in files if r != request_rel]
        if extra:
            rep.add(FAIL, 'an uninstall package holds more than the request: %s' % ', '.join(sorted(extra)[:5]))
        return rep

    # ---- the slot
    slot_prefix = inv.STAGE + 'slot/'
    got_slot = {r[len(slot_prefix):]: v for r, v in files.items() if r.startswith(slot_prefix)}
    want_slot = set(inv.SLOT_FILES) | {inv.INVENTORY_NAME}
    for name in sorted(want_slot - set(got_slot)):
        rep.add(FAIL, 'slot file missing: %s%s' % (name, ' (MANDATORY boot-service file)'
                                                   if name in inv.MANDATORY_SLOT_BINARIES else ''))
    for name in sorted(set(got_slot) - want_slot):
        rep.add(FAIL, 'unexpected slot file: %s' % name)
    for name in inv.MANDATORY_SLOT_BINARIES:
        if name in got_slot and not got_slot[name][1]:
            rep.add(FAIL, 'mandatory file is empty: %s' % name)
    for name in inv.HISTORICAL_MISSING:
        if name not in got_slot or not got_slot[name][1]:
            rep.add(FAIL, 'historical regression: %s absent or empty' % name)
    rep.add(INFO, 'slot files: %d (expected %d incl. version, plus %s)' % (len(got_slot) - (inv.INVENTORY_NAME in got_slot),
                                                                           inv.expected_slot_count(), inv.INVENTORY_NAME))
    check_inventory(rep, got_slot)
    compared = 0
    if inv.INVENTORY_NAME in got_slot and got_slot[inv.INVENTORY_NAME][0] != 0o644:
        rep.add(FAIL, 'mode of slot/%s is %o, expected 644' % (inv.INVENTORY_NAME, got_slot[inv.INVENTORY_NAME][0]))
    for name, (mode, origin, rel) in sorted(inv.SLOT_FILES.items()):
        if name not in got_slot:
            continue
        gmode, body = got_slot[name]
        if '%o' % gmode != mode:
            rep.add(FAIL, 'mode of slot/%s is %o, expected %s' % (name, gmode, mode))
        if origin == 'generated':
            continue
        try:
            want = expected_bytes(origin, rel, built, repo, pem_dir)
        except FileNotFoundError:
            rep.add(FAIL, 'source of slot/%s is missing: %s/%s' % (name, origin, rel))
            continue
        if want is None:
            continue
        compared += 1
        if want != body:
            if name == 'remote.conf':       # the owner's credentials: no hash, no content, in any message
                rep.add(FAIL, 'slot/remote.conf differs from local/remote.conf')
            else:
                rep.add(FAIL, 'slot/%s differs from its source %s/%s (archive %d bytes sha256 %s, source %d bytes '
                              'sha256 %s)' % (name, origin, rel, len(body), hashlib.sha256(body).hexdigest()[:16],
                                              len(want), hashlib.sha256(want).hexdigest()[:16]))
    if built is None and repo is None:
        rep.add(WARN, 'byte comparison with the build output NOT performed (no --built / --repo)')
    else:
        rep.add(INFO, 'compared %d slot files with their sources' % compared)

    # ---- version
    ver_text = got_slot.get('version', (0, b''))[1].decode('ascii', 'replace')
    ver = ver_text.rstrip('\n')
    if not ver_text.endswith('\n') or '\n' in ver or not re.match(inv.VERSION_RE, ver):
        rep.add(FAIL, 'version file %r is not "<version>\\n" of the form %s' % (ver_text, inv.VERSION_RE))
    elif version is not None and ver != version:
        rep.add(FAIL, 'version file says %s, expected %s' % (ver, version))
    else:
        rep.add(INFO, 'version: %s' % ver)

    # ---- rt files
    rt_prefix = inv.STAGE + 'rt/'
    got_rt = {r[len(rt_prefix):]: v for r, v in files.items() if r.startswith(rt_prefix)}
    for name in sorted(set(inv.RT_FILES) - set(got_rt)):
        rep.add(FAIL, 'runtime file missing: rt/%s' % name)
    for name in sorted(set(got_rt) - set(inv.RT_FILES) - set(inv.RT_OPTIONAL)):
        rep.add(FAIL, 'unexpected runtime file: rt/%s' % name)
    for name, (gmode, body) in got_rt.items():
        want_mode = inv.RT_FILES[name][0] if name in inv.RT_FILES else inv.RT_OPTIONAL.get(name)
        if want_mode and '%o' % gmode != want_mode:
            rep.add(FAIL, 'mode of rt/%s is %o, expected %s' % (name, gmode, want_mode))
        if name in inv.RT_FILES:
            _, origin, rel = inv.RT_FILES[name]
            try:
                want = expected_bytes(origin, rel, built, repo, pem_dir)
            except FileNotFoundError:
                rep.add(FAIL, 'source of rt/%s is missing' % name)
                continue
            if want is not None and want != body:
                rep.add(FAIL, 'rt/%s differs from its source' % name)

    # ---- other staged folders
    for r in files:
        if r.startswith(inv.STAGE) and not (r.startswith(slot_prefix) or r.startswith(rt_prefix) or
                                            r.startswith(inv.STAGE + 'plugin/') or r == request_rel):
            rep.add(FAIL, 'unexpected staged path: %s' % r)

    # ---- loader and manifest
    staged_plugin = {r[len(inv.STAGE + 'plugin/'):]: v for r, v in files.items() if r.startswith(inv.STAGE + 'plugin/')}
    live_plugin = {r[len(inv.PLUGIN_LIVE):]: v for r, v in files.items() if r.startswith(inv.PLUGIN_LIVE)}
    if profile['loader']:
        for name in sorted(inv.PLUGIN_FILES):
            for where, group in (('staged', staged_plugin), ('written directly', live_plugin)):
                if name not in group:
                    rep.add(FAIL, '%s missing (%s)' % (name, where))
            if name in staged_plugin and name in live_plugin and staged_plugin[name][1] != live_plugin[name][1]:
                rep.add(FAIL, '%s differs between the staged and the directly written copy' % name)
            for group in (staged_plugin, live_plugin):
                if name in group and '%o' % group[name][0] != inv.PLUGIN_FILES[name][0]:
                    rep.add(FAIL, 'mode of %s is %o, expected %s' % (name, group[name][0], inv.PLUGIN_FILES[name][0]))
            if name in staged_plugin:
                _, origin, rel = inv.PLUGIN_FILES[name]
                try:
                    want = expected_bytes(origin, rel, built, repo, pem_dir)
                except FileNotFoundError:
                    rep.add(FAIL, 'source of %s is missing' % name)
                    want = None
                if reference_loader and name == 'libNbtAndroidAuto.so':
                    want = None            # the reference variant carries the v174 loader, checked against its size/cksum below
                if want is not None and want != staged_plugin[name][1]:
                    rep.add(FAIL, '%s differs from its source' % name)
        extra = (set(staged_plugin) | set(live_plugin)) - set(inv.PLUGIN_FILES)
        for name in sorted(extra):
            rep.add(FAIL, 'unexpected loader-folder file: %s' % name)
        if 'libNbtAndroidAuto.so' in live_plugin:
            loader = live_plugin['libNbtAndroidAuto.so'][1]
            for problem in elf_problems(loader):
                rep.add(FAIL, 'loader: %s' % problem)
            ref = inv.REFERENCE_LOADER
            is_ref = len(loader) == ref['size'] and posix_cksum(loader) == ref['cksum']
            if reference_loader and not is_ref:
                rep.add(FAIL, 'reference variant: the loader is not the v174 reference (%d bytes / cksum %d)' %
                        (ref['size'], ref['cksum']))
            if reference_loader and 'libNbtAndroidAuto.so' in staged_plugin and \
                    staged_plugin['libNbtAndroidAuto.so'][1] != loader:
                rep.add(FAIL, 'reference variant: staged and direct loader differ')
            words = [b'NbtAndroidAutoUpdate', b'install ', b'uninstall', b'unproven', b'disable_aacp.txt', b'pluginAppInfo']
            if reference_loader and is_ref:
                rep.add(INFO, 'REFERENCE LOADER variant: the v174-compatible loader is accepted on purpose; it checks only '
                              'libNbtAndroidAutoMain.so on the car (no 22-file completeness gate)')
            else:
                words += [n.encode('ascii') for n in inv.MANDATORY_SLOT_BINARIES]
            for word in words:
                if word not in loader:
                    rep.add(FAIL, 'loader does not contain %r: its boot service does not check the staged slot '
                                  'for every mandatory file' % word.decode())
            same = is_ref
            rep.add(INFO, 'loader: %d bytes cksum %d (%s the v174 reference %d/%d)' % (
                len(loader), posix_cksum(loader), 'IS' if same else 'differs from', ref['size'], ref['cksum']))
        if 'NbtAndroidAuto.manifest' in live_plugin:
            man = live_plugin['NbtAndroidAuto.manifest'][1]
            norm = man.replace(b'\r\n', b'\n')
            ref, lf = inv.REFERENCE_MANIFEST, inv.REFERENCE_MANIFEST_LF
            same = len(man) == ref['size'] and posix_cksum(man) == ref['cksum']
            same_lf = len(norm) == lf['size'] and posix_cksum(norm) == lf['cksum']
            rep.add(INFO, 'manifest: %d bytes cksum %d (%s; content equals the reference modulo line endings: %s)' % (
                len(man), posix_cksum(man), 'IS the reference' if same else 'differs from the reference',
                'yes' if same_lf else 'NO'))
            if b'<file>{pluginDir}/libNbtAndroidAuto.so</file>' not in man or b'NbtAndroidAuto.xml' not in man:
                rep.add(FAIL, 'manifest does not name the loader and the slot XML')
    else:
        if staged_plugin or live_plugin:
            rep.add(FAIL, 'an update package must not carry the loader or the manifest (the existing ones stay)')
    return rep


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('bin')
    ap.add_argument('--workflow', required=True, choices=sorted(inv.WORKFLOWS))
    ap.add_argument('--built', type=Path, help='scripts/build_all.py output folder (build/qnx-build-<time>)')
    ap.add_argument('--repo', type=Path, help='the checkout the scripts, local/ files and the font come from')
    ap.add_argument('--pem-dir', type=Path)
    ap.add_argument('--version')
    ap.add_argument('--reference-loader', action='store_true',
                    help='accept exactly the v174 reference loader (13261 bytes): variant without the 22-file gate')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()
    rep = verify(args.bin, args.workflow, args.built, args.repo, args.pem_dir, args.version,
                 reference_loader=args.reference_loader)
    if args.json:
        print(json.dumps([{'level': lv, 'text': t} for lv, t in rep.rows], indent=1))
    else:
        for level, text in rep.rows:
            print('%-4s %s' % (level, text))
    bad = rep.failed()
    print('%s: %d check failure(s)' % ('VERIFY FAIL' if bad else 'VERIFY OK', len(bad)))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
