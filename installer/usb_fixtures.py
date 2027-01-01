# SPDX-License-Identifier: GPL-3.0-only
"""Isolated-filesystem fixtures for the USB pipeline tests (installer/test_usb_release.py).

Nothing here pretends a step succeeded: the fixtures only supply *inputs* (a build folder with stand-in binaries, a
payload folder in make_payload.py's format) and an isolated "head unit" folder tree. The code under test is the
production code: installer/nbt_aa_installer.py builds the SWIP, installer/verify_usb_package.py verifies it, and the
head unit's boot service is src/srm/aa_service.h itself, compiled for the host by installer/svc_driver.c with every
/var path redirected into the fixture tree. Extraction plays the part of the head unit's SWIP extractor (it writes the
tar entries below the /var link, in order, with their modes); it can be stopped, can skip or truncate entries to
reproduce an interrupted or damaged transfer."""
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import tarfile
import tempfile
from pathlib import Path

import usb_inventory as inv

HERE = Path(__file__).resolve().parent
REPO = HERE.parent


def det_bytes(name, size=None):
    """Deterministic stand-in content, different for every name, never empty."""
    size = size or (200 + (sum(name.encode()) % 300))
    seed = hashlib.sha256(name.encode()).digest()
    out = b''
    while len(out) < size:
        out += seed
        seed = hashlib.sha256(seed).digest()
    return out[:size]


def make_loader(names=None, extra=b''):
    """A minimal 32-bit x86 ELF shared object without NEEDED entries whose strings name what the real loader names."""
    names = inv.MANDATORY_SLOT_BINARIES if names is None else names
    phoff, dyn_off = 52, 52 + 32
    header = bytearray(52)
    header[0:4] = b'\x7fELF'
    header[4], header[5], header[6] = 1, 1, 1
    struct.pack_into('<HHI', header, 16, 3, 3, 1)
    struct.pack_into('<I', header, 28, phoff)
    struct.pack_into('<HHH', header, 40, 52, 32, 1)
    phdr = struct.pack('<IIIIIIII', 2, dyn_off, dyn_off, dyn_off, 8, 8, 6, 4)
    dynamic = struct.pack('<iI', 0, 0)
    strings = b'\0'.join([b'NbtAndroidAutoUpdate/request', b'install ', b'uninstall', b'unproven', b'disable_aacp.txt',
                          b'pluginAppInfo'] + [n.encode() for n in names]) + b'\0' + extra
    return bytes(header) + phdr + dynamic + strings


def make_elf(kind='exec', needed=('libc.so.3',), interp='/usr/lib/ldqnx.so.2', undef=(), machine=3, tag=b''):
    """A minimal valid 32-bit x86 ELF the ABI gate (scripts/check_abi.py) parses like a real one: optional PT_INTERP, a
    PT_LOAD for the whole file, PT_DYNAMIC with DT_NEEDED entries, and .dynsym/.dynstr sections naming undefined symbols.
    kind: 'exec' (ET_EXEC) or 'dyn' (ET_DYN). tag: extra bytes so that different stand-ins differ."""
    strs = b'\0'
    def add(text):
        nonlocal strs
        off = len(strs)
        strs += text.encode() + b'\0'
        return off
    need_offs = [add(n) for n in needed]
    sym_offs = [add(n) for n in undef]
    interp_b = (interp.encode() + b'\0') if interp else b''
    nph = (1 if interp_b else 0) + 2
    off = 52 + 32 * nph
    interp_off = off
    off += len(interp_b)
    dyn_off = off
    dyn = b''.join(struct.pack('<iI', 1, o) for o in need_offs)
    str_va = 0                                   # patched below: DT_STRTAB is a vaddr == file offset (PT_LOAD maps 1:1)
    dyn_len = len(dyn) + 8 * 3
    off += dyn_len
    str_off = off
    off += len(strs)
    sym_off = (off + 3) & ~3
    syms = struct.pack('<IIIBBH', 0, 0, 0, 0, 0, 0) + b''.join(struct.pack('<IIIBBH', o, 0, 0, 0x12, 0, 0) for o in sym_offs)
    off = sym_off + len(syms)
    body_end = off
    sh_off = (body_end + len(tag) + 3) & ~3
    dyn += struct.pack('<iI', 5, str_off) + struct.pack('<iI', 10, len(strs)) + struct.pack('<iI', 0, 0)
    hdr = bytearray(52)
    hdr[0:4] = b'\x7fELF'
    hdr[4], hdr[5], hdr[6] = 1, 1, 1
    struct.pack_into('<HHIIIIIHHHHHH', hdr, 16, 2 if kind == 'exec' else 3, machine, 1, 0, 52, sh_off, 0, 52, 32, nph, 40, 3, 0)
    phs = b''
    if interp_b:
        phs += struct.pack('<IIIIIIII', 3, interp_off, interp_off, interp_off, len(interp_b), len(interp_b), 4, 1)
    phs += struct.pack('<IIIIIIII', 1, 0, 0, 0, body_end, body_end, 5, 4096)
    phs += struct.pack('<IIIIIIII', 2, dyn_off, dyn_off, dyn_off, dyn_len, dyn_len, 6, 4)
    img = bytes(hdr) + phs + interp_b + dyn + strs
    img += b'\0' * (sym_off - len(img)) + syms + tag
    img += b'\0' * (sh_off - len(img))
    sh = struct.pack('<IIIIIIIIII', *([0] * 10))
    sh += struct.pack('<IIIIIIIIII', 0, 11, 2, 0, sym_off, len(syms), 2, 1, 4, 16)      # .dynsym, link -> section 2
    sh += struct.pack('<IIIIIIIIII', 0, 3, 2, 0, str_off, len(strs), 0, 0, 1, 0)        # .dynstr
    return img + sh


MANIFEST_XML = (b'<?xml version="1.0" encoding="UTF-8"?>\n<plugin>\n  <name>NbtAndroidAuto</name>\n'
                b'  <file>{pluginDir}/libNbtAndroidAuto.so</file>\n  <DescFile>/fs/ram3/nbt-aa-slot/NbtAndroidAuto.xml'
                b'</DescFile>\n</plugin>\n')


def _origin_dir(origin, build, repo, pem):
    return {'programs': build / 'programs', 'resources': build / 'plugin-resources', 'repo': repo,
            'local': repo / 'local', 'pem': pem}[origin]


def make_sources(root, skip=()):
    """root/build (programs, plugin-resources), root/repo (scripts, font, wifi.conf.default, local/...), root/pem.
    Returns (build, repo, pem). skip: names (slot, rt or plugin) to leave out."""
    root = Path(root)
    build, repo, pem = root / 'build', root / 'repo', root / 'pem'
    for table in (inv.SLOT_FILES, inv.RT_FILES, inv.PLUGIN_FILES):
        for name, (mode, origin, rel) in table.items():
            if origin == 'generated' or name in skip:
                continue
            path = _origin_dir(origin, build, repo, pem) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if name == 'libNbtAndroidAuto.so':
                body = make_loader()
            elif origin == 'programs' and mode in ('700', '755') and not name.endswith(('.LICENSE', '.LICENCE')):
                tag = det_bytes(name)
                if name == 'libNbtAndroidAutoMain.so':
                    body = make_elf('dyn', ('libAppFramework.A.so', 'libCoreFramework.A.so', 'libcpp-ne.so.4', 'libc.so.3'),
                                    None, ('_ZN3bmw6ParcelC1Eb',), tag=tag)
                elif name.endswith('.so'):
                    body = make_elf('dyn', ('libc.so.3',), None, tag=tag)
                else:
                    body = make_elf('exec', ('libsocket.so.3', 'libc.so.3'), tag=tag)
            elif name == 'NbtAndroidAuto.manifest':
                body = MANIFEST_XML
            elif name.endswith('.sh'):
                body = b'#!/bin/sh\necho ' + name.encode() + b'\n'
            else:
                body = det_bytes(name)
            path.write_bytes(body)
    (build / 'programs').mkdir(parents=True, exist_ok=True)
    # the SRM pair make_payload also puts into the payload (never into a package without --srm)
    (build / 'programs' / 'libnbt_aa_guard.so').write_bytes(det_bytes('guard'))
    return build, repo, pem


def make_payload(root, version, build, repo, pem, drop=(), empty=(), corrupt=(), modes=None, dup=()):
    """A payload folder in make_payload.py's format (manifest.json + slot/ plugin/ rt/ srm/), from the sources.
    drop: entries left out of the manifest; empty: entries written with no content (manifest says so); corrupt: the
    file on disk differs from the manifest's hash; modes: {name: mode} overrides; dup: entries listed twice."""
    out = Path(root) / 'payload'
    if out.exists():
        shutil.rmtree(out)
    entries = []
    modes = modes or {}

    def add(group, name, mode, source, target):
        if name in drop:
            return
        data = b'' if name in empty else source.read_bytes()
        if name.endswith('.sh'):
            data = data.replace(b'\r\n', b'\n')
        dest = out / group / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        good_hash = hashlib.sha256(data).hexdigest()
        dest.write_bytes(data[:-1] + b'X' if name in corrupt and data else data)
        row = {'source': '%s/%s' % (group, name), 'target': target, 'mode': modes.get(name, mode), 'size': len(data),
               'sha256': good_hash}
        entries.append(row)
        if name in dup:
            entries.append(dict(row))

    for name, (mode, origin, rel) in inv.SLOT_FILES.items():
        if origin == 'generated':
            continue
        add('slot', name, mode, _origin_dir(origin, build, repo, pem) / rel, '{slot}/' + name)
    for name, (mode, origin, rel) in inv.PLUGIN_FILES.items():
        add('plugin', name, mode, _origin_dir(origin, build, repo, pem) / rel, inv.PLUGIN_DIR + '/' + name)
    for name, (mode, origin, rel) in inv.RT_FILES.items():
        add('rt', name, mode, _origin_dir(origin, build, repo, pem) / rel, inv.RT_DIR + '/' + name)
    guard = build / 'programs' / 'libnbt_aa_guard.so'
    add('srm', 'libnbt_aa_guard.so', '755', guard, inv.SRM_DIR + '/libnbt_aa_guard.so')
    cfg = out / 'srm' / 'srm.cfg'
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_bytes(b'<SRM-config/>\n')
    entries.append({'source': 'srm/srm.cfg', 'target': inv.SRM_DIR + '/srm.cfg', 'mode': '644', 'size': 14,
                    'sha256': hashlib.sha256(b'<SRM-config/>\n').hexdigest()})
    out.mkdir(parents=True, exist_ok=True)
    (out / 'manifest.json').write_text(json.dumps({'version': version, 'layout': 'slots', 'files': entries}, indent=2),
                                       encoding='utf-8')
    return out


class Sources:
    """A complete set of stand-in sources + its payload folder, in a private temp dir."""

    def __init__(self, version='2027.01.01-FINAL-aaaaaaaa+CLEAN', skip=(), **payload_opts):
        self.root = Path(tempfile.mkdtemp(prefix='nbt-usb-test-'))
        self.version = version
        self.build, self.repo, self.pem = make_sources(self.root, skip=skip)
        self.payload = make_payload(self.root, version, self.build, self.repo, self.pem, **payload_opts)

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


# ---- the head unit -------------------------------------------------------------------------------------------------
class CarFS:
    """An isolated head unit: <root>/var/opt/hmi/data/rw (+ /var/opt/sys for the protected-file checks)."""

    def __init__(self, root):
        self.root = Path(root)
        if self.root.exists():
            shutil.rmtree(self.root)
        (self.root / 'var/opt/hmi/data/rw').mkdir(parents=True)

    def path(self, absolute):
        return self.root / str(absolute).lstrip('/')

    def write(self, absolute, data, mode=0o644):
        p = self.path(absolute)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
        p.chmod(mode)

    def read(self, absolute):
        return self.path(absolute).read_bytes()

    def exists(self, absolute):
        return os.path.lexists(self.path(absolute))

    def snapshot(self, absolute='/'):
        """{relative path: (mode, sha256 or None for dirs)} of everything below a folder."""
        base = self.path(absolute)
        out = {}
        for dirpath, dirs, files in os.walk(base):
            for name in dirs:
                p = Path(dirpath) / name
                out[str(p.relative_to(self.root))] = (p.stat().st_mode & 0o7777, None)
            for name in files:
                p = Path(dirpath) / name
                out[str(p.relative_to(self.root))] = (p.stat().st_mode & 0o7777, hashlib.sha256(p.read_bytes()).hexdigest())
        return out

    def install_v174(self, loader=None, manifest=None):
        """The original installation: loader, manifest, a complete proven slot A, user settings."""
        loader = loader if loader is not None else det_bytes('v174-loader', inv.REFERENCE_LOADER['size'])
        self.write(inv.PLUGIN_DIR + '/libNbtAndroidAuto.so', loader, 0o755)
        self.write(inv.PLUGIN_DIR + '/NbtAndroidAuto.manifest', manifest or MANIFEST_XML, 0o644)
        self.write_slot('a', 'v174', complete=True, proven=True)
        self.write(inv.RT_DIR + '/slot', 'a\n')
        self.write(inv.RT_DIR + '/vid.dpi', '140\n')
        self.write(inv.RT_DIR + '/settings.conf', 'user=setting\n')

    def write_slot(self, slot, version, complete=True, proven=False, unproven=False, missing=()):
        base = '%s/slot-%s' % (inv.RT_DIR, slot)
        names = list(inv.MANDATORY_SLOT_BINARIES) + ['NbtAndroidAuto.xml']
        for name in names:
            if name in missing or (not complete and name in inv.HISTORICAL_MISSING):
                continue
            self.write('%s/%s' % (base, name), det_bytes('%s-%s' % (version, name)), 0o700)
        self.write(base + '/version', version + '\n')
        if proven:
            self.write(base + '/proven', '')
        if unproven:
            self.write(base + '/unproven', '')


def extract_swip(bin_path, car, stop_after=None, skip=(), truncate=(), zero=()):
    """What the head unit's SWIP extractor does: every regular entry is written below /var (the link target) in tar
    order with its mode; entries are created, or overwritten in place (no delete of other files). stop_after: stop
    after that many entries (cut transfer); skip: entry suffixes not written (a failed write that did not abort);
    truncate: entry suffixes written with half their bytes; zero: entry suffixes written empty."""
    prefix = '%s/%s/' % (inv.SWIP_PREFIX, inv.SWIP_IDENT)
    written = 0
    with tarfile.open(bin_path) as tar:
        for m in tar.getmembers():
            if not m.isreg() or not m.name.startswith(prefix):
                continue
            if stop_after is not None and written >= stop_after:
                break
            written += 1
            rel = m.name[len(prefix):]
            if any(rel.endswith(s) for s in skip):
                continue
            data = tar.extractfile(m).read()
            if any(rel.endswith(s) for s in truncate):
                data = data[:len(data) // 2]
            if any(rel.endswith(s) for s in zero):
                data = b''
            dest = car.root / 'var' / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(dest, 'wb') as f:
                f.write(data)
            dest.chmod(m.mode & 0o7777)
    return written


# ---- the boot service, compiled from the production header ----------------------------------------------------------
class Service:
    """src/srm/aa_service.h compiled for the host with every path below a fixture root (installer/svc_driver.c)."""

    def __init__(self, root=None):
        self.dir = Path(tempfile.mkdtemp(prefix='nbt-svc-'))
        self.root = Path(root).resolve() if root else self.dir / 'car'
        self.exe = self.dir / 'svc'
        cmd = ['gcc', '-O1', '-Wall', '-Wextra', '-Wno-unused-function', '-DSVC_ROOT="%s"' % self.root,
               str(HERE / 'svc_driver.c'), '-o', str(self.exe)]
        subprocess.run(cmd, check=True, capture_output=True)

    def car(self):
        return CarFS(self.root)

    def run(self):
        """aa_service_process(): 0 none, 1 installed, 2 uninstalled, -1 error. The service lives in the loader: with
        no loader on the (fixture) head unit nothing runs it, exactly as on the car, and the answer is 0."""
        if not (self.root / inv.PLUGIN_DIR.lstrip('/') / 'libNbtAndroidAuto.so').exists():
            return 0
        r = subprocess.run([str(self.exe)], capture_output=True, text=True, check=True)
        return int(r.stdout.strip())

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def _cksum(data):
    """POSIX cksum (independent copy: the fixture must not lean on the verifier it helps test)."""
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


def make_reference_sized_loader():
    """A stand-in with exactly the v174 reference loader's size and POSIX cksum (13261 / 3286902679): a minimal loader
    without the 22-file list, padded, its last 4 bytes solved (GF(2) linear system) to hit the reference checksum.
    Only the *acceptance rule* for the reference variant is tested with it, never the real v174 bytes."""
    want_size, want_sum = inv.REFERENCE_LOADER['size'], inv.REFERENCE_LOADER['cksum']
    body = make_loader(names=['libNbtAndroidAutoMain.so'])
    body += b'\0' * (want_size - 4 - len(body))

    def f(x):
        return _cksum(body + x.to_bytes(4, 'big'))
    f0 = f(0)
    cols = [f(1 << i) ^ f0 for i in range(32)]           # effect of each input bit
    target = want_sum ^ f0
    # Gaussian elimination: find x with XOR of cols[i] for set bits == target
    rows = []                                              # (pivot value, mask of input bits)
    for i, c in enumerate(cols):
        v, m = c, 1 << i
        for pv, pm in rows:
            if v ^ pv < v:
                v, m = v ^ pv, m ^ pm
        if v:
            rows.append((v, m))
            rows.sort(reverse=True)
    x, v = 0, target
    for pv, pm in rows:
        if v ^ pv < v:
            v, x = v ^ pv, x ^ pm
    assert v == 0, 'the checksum is not reachable'
    data = body + x.to_bytes(4, 'big')
    assert len(data) == want_size and _cksum(data) == want_sum
    return data
