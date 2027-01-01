#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""ABI gate for the QNX 6.5 x86 binaries of a build (programs/). Pure Python (no binutils needed), so it runs in the
builder container, on the build host and in the dev container alike. Fails closed.

    python3 scripts/check_abi.py --built build/qnx-build-<time> [--readelf]

For every ELF file in programs/ (other files, e.g. licence texts, are skipped):
  * 32-bit little-endian ELF for Intel 80386 (EM_386), EXEC or DYN;
  * executables: the interpreter is exactly /usr/lib/ldqnx.so.2 (QNX's loader); shared objects: none;
  * DT_NEEDED is a subset of what the head unit provides: libc.so.3 libm.so.2 libsocket.so.3 libusbdi.so.2 libcpp.so.4
    libz.so.2 (and for the iDrive plugin libNbtAndroidAutoMain.so exactly libAppFramework.A.so libCoreFramework.A.so
    libcpp-ne.so.4 libc.so.3); the loader libNbtAndroidAuto.so must name NO library at all;
  * no undefined symbol bmw::Parcel::Parcel(int) (_ZN3bmw6ParcelC1Ei / C2Ei): the F15's libCoreFramework lacks it
    (removed in c2f409f0); libraries that need the head unit's frameworks must have a readable dynamic symbol table.
The mandatory slot binaries must all be present, non-empty ELF files. --readelf additionally cross-checks NEEDED,
interpreter and the Parcel symbols with `readelf` (binutils) and fails on any disagreement."""
import argparse
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'installer'))
import usb_inventory as inv  # noqa: E402

INTERP = '/usr/lib/ldqnx.so.2'
PLATFORM_LIBS = {'libc.so.3', 'libm.so.2', 'libsocket.so.3', 'libusbdi.so.2', 'libcpp.so.4', 'libz.so.2'}
MAIN = 'libNbtAndroidAutoMain.so'
MAIN_NEEDED = {'libAppFramework.A.so', 'libCoreFramework.A.so', 'libcpp-ne.so.4', 'libc.so.3'}
NO_NEEDED = {'libNbtAndroidAuto.so'}       # the loader loads before anything else: it must name no library
PARCEL_INT = ('C1Ei', 'C2Ei')


class ElfError(Exception):
    pass


def parse(data):
    """{'type', 'machine', 'interp', 'needed', 'undef', 'has_dynsym'} of a 32-bit LE ELF; raises ElfError."""
    if data[:4] != b'\x7fELF':
        raise ElfError('not an ELF file')
    if len(data) < 52 or data[4] != 1 or data[5] != 1:
        raise ElfError('not a 32-bit little-endian ELF')
    (e_type, e_machine, _v, _entry, phoff, shoff, _flags, _eh, phentsize, phnum, shentsize, shnum, _shstr) = \
        struct.unpack_from('<HHIIIIIHHHHHH', data, 16)
    out = {'type': e_type, 'machine': e_machine, 'interp': None, 'needed': [], 'undef': [], 'has_dynsym': False}
    loads, dyn = [], None
    for i in range(phnum):
        off = phoff + i * phentsize
        if off + 32 > len(data):
            raise ElfError('truncated program headers')
        p_type, p_offset, p_vaddr, _pa, p_filesz, _ms, _fl, _al = struct.unpack_from('<IIIIIIII', data, off)
        if p_type == 3:
            out['interp'] = data[p_offset:p_offset + p_filesz].split(b'\0')[0].decode('latin1')
        elif p_type == 1:
            loads.append((p_vaddr, p_offset, p_filesz))
        elif p_type == 2:
            dyn = (p_offset, p_filesz)

    def v2o(vaddr):
        for va, fo, sz in loads:
            if va <= vaddr < va + max(sz, 1):
                return fo + (vaddr - va)
        raise ElfError('dynamic table points outside the file')
    if dyn:
        tags = []
        for off in range(dyn[0], dyn[0] + dyn[1] - 7, 8):
            tag, val = struct.unpack_from('<iI', data, off)
            if tag == 0:
                break
            tags.append((tag, val))
        strtab = next((v for t, v in tags if t == 5), None)
        for t, v in tags:
            if t == 1:
                if strtab is None:
                    raise ElfError('DT_NEEDED without DT_STRTAB')
                s = v2o(strtab) + v
                out['needed'].append(data[s:data.index(b'\0', s)].decode('latin1'))
    for i in range(shnum if shoff else 0):
        off = shoff + i * shentsize
        if off + 40 > len(data):
            raise ElfError('truncated section headers')
        _n, sh_type, _f, _a, sh_off, sh_size, sh_link, _i, _al, sh_entsize = struct.unpack_from('<IIIIIIIIII', data, off)
        if sh_type == 11 and sh_entsize == 16:                       # SHT_DYNSYM
            out['has_dynsym'] = True
            loff = shoff + sh_link * shentsize
            str_off = struct.unpack_from('<IIIIIIIIII', data, loff)[4]
            for j in range(sh_size // 16):
                st_name, _val, _sz, _info, _other, st_shndx = struct.unpack_from('<IIIBBH', data, sh_off + j * 16)
                if st_shndx == 0 and st_name:                        # SHN_UNDEF
                    s = str_off + st_name
                    out['undef'].append(data[s:data.index(b'\0', s)].decode('latin1'))
    return out


def parcel_int(names):
    return sorted({n for n in names if n.startswith('_ZN3bmw6Parcel') and n.endswith(PARCEL_INT)})


def readelf_view(path):
    """(needed, interp, parcel_int symbols) as binutils reads them; None when readelf is not installed."""
    tool = shutil.which('readelf') or shutil.which('ntox86-readelf')
    if not tool:
        return None
    dyn = subprocess.run([tool, '-d', str(path)], capture_output=True, text=True).stdout
    needed = [l.split('[')[1].split(']')[0] for l in dyn.splitlines() if '(NEEDED)' in l]
    hdr = subprocess.run([tool, '-l', str(path)], capture_output=True, text=True).stdout
    interp = next((l.split('interpreter:')[1].strip(' ]') for l in hdr.splitlines() if 'interpreter:' in l), None)
    syms = subprocess.run([tool, '-W', '--dyn-syms', str(path)], capture_output=True, text=True).stdout
    names = [l.split()[-1] for l in syms.splitlines() if len(l.split()) >= 8 and l.split()[6] == 'UND']
    return needed, interp, parcel_int(names)


def check_programs(programs, use_readelf=False):
    """Returns (problems, rows). problems empty = the gate passes."""
    programs = Path(programs)
    problems, rows = [], []
    if not programs.is_dir():
        return ['%s is not a folder' % programs], rows
    seen_elf = set()
    for path in sorted(programs.iterdir()):
        if not path.is_file():
            continue
        data = path.read_bytes()
        if data[:4] != b'\x7fELF':
            continue
        name = path.name
        try:
            e = parse(data)
        except ElfError as exc:
            problems.append('%s: %s' % (name, exc))
            continue
        seen_elf.add(name)
        bad = []
        if e['machine'] != 3:
            bad.append('machine %d is not Intel 80386' % e['machine'])
        if e['type'] == 2:
            if e['interp'] != INTERP:
                bad.append('interpreter %r, expected %s' % (e['interp'], INTERP))
        elif e['type'] == 3:
            if e['interp'] and name not in ('libc.so',):
                bad.append('a shared object with an interpreter (%s)' % e['interp'])
        else:
            bad.append('ELF type %d is neither EXEC nor DYN' % e['type'])
        needed = set(e['needed'])
        if name in NO_NEEDED:
            if needed:
                bad.append('must name no library, has %s' % sorted(needed))
        elif name == MAIN:
            if needed != MAIN_NEEDED:
                bad.append('DT_NEEDED %s, expected exactly %s' % (sorted(needed), sorted(MAIN_NEEDED)))
        else:
            extra = needed - PLATFORM_LIBS
            if extra:
                bad.append('DT_NEEDED not provided by the head unit: %s' % sorted(extra))
        if name == MAIN and not e['has_dynsym']:
            bad.append('no readable dynamic symbol table: Parcel(int) cannot be excluded')
        p = parcel_int(e['undef'])
        if p:
            bad.append('needs Parcel(int) (absent on the F15): %s' % p)
        if use_readelf:
            view = readelf_view(path)
            if view is None:
                bad.append('--readelf given but readelf is not installed')
            else:
                r_needed, r_interp, r_parcel = view
                if sorted(r_needed) != sorted(e['needed']) or r_interp != e['interp'] or r_parcel != parcel_int(e['undef']):
                    bad.append('readelf disagrees (needed %s, interp %s, parcel %s)' % (r_needed, r_interp, r_parcel))
        rows.append('%-4s %-26s %s interp=%s needed=%s' % ('FAIL' if bad else 'ok', name, 'EXEC' if e['type'] == 2 else 'DYN',
                                                           e['interp'] or '-', ' '.join(e['needed']) or '-'))
        problems += ['%s: %s' % (name, b) for b in bad]
    for name in inv.MANDATORY_SLOT_BINARIES:
        origin = inv.SLOT_FILES.get(name, (None, None))[1]
        if name in seen_elf or origin != 'programs':
            continue
        f = programs / name
        problems.append('mandatory binary %s %s' % (name, 'is not an ELF file' if f.is_file() else 'is missing'))
    for name in ('libNbtAndroidAuto.so', MAIN):
        if name not in seen_elf:
            problems.append('%s is missing or not an ELF file' % name)
    return problems, rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--built', type=Path, help='build/qnx-build-<time> (its programs/ is checked)')
    g.add_argument('--programs', type=Path)
    ap.add_argument('--readelf', action='store_true', help='cross-check with binutils readelf')
    ap.add_argument('--quiet', action='store_true')
    a = ap.parse_args()
    problems, rows = check_programs(a.programs or a.built / 'programs', a.readelf)
    if not a.quiet:
        print('\n'.join(rows))
    for p in problems:
        print('FAIL', p)
    print('ABI %s: %d ELF file(s), %d problem(s)' % ('FAIL' if problems else 'OK', len(rows), len(problems)))
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
