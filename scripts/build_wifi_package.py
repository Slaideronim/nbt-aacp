#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Builds and independently verifies the Wi-Fi (Termux) package NBT-AACP-by-Slaider-WIFI.zip. Fails closed.

    python3 scripts/build_wifi_package.py --built build/qnx-build-<time> [--out build/wifi-release] [--allow-dirty]

The package is the 38 slot files of slot B plus the installer/wifi scripts (install.sh, check.sh, status.sh, verify.sh,
logs.sh, common.sh, README-RU.txt), FILES.tsv, MANDATORY.txt (the 22 files the boot service needs), verify/ (the loader and
manifest of this build, verify/plugin/COMPATIBLE.tsv: the documented compatible shared loaders/manifests, the shared Wi-Fi
runtime files) and SHA256SUMS over every file. It never carries or replaces the shared loader on the car, and nothing of SRM.
The version is read from the payload make_payload.py builds (the same honest version as the USB release; a dirty tree is
refused without --allow-dirty). The output is never overwritten. The finished zip is re-read and checked from scratch
(verify_wifi_zip) and its scripts are syntax-checked after extraction; any failure leaves no output and exits non-zero.
The zip holds the owner's slot/remote.conf (credentials): keep it private, like the USB stick."""
import argparse
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import build_usb_release as bur  # noqa: E402  (one git state / version / build-folder gate for every package)
import usb_inventory as inv  # noqa: E402
import verify_usb_package as vp  # noqa: E402

PKG_NAME = 'NBT-AACP-by-Slaider-WIFI'
ZIP_NAME = PKG_NAME + '.zip'
ZIP_DATE = (2025, 1, 1, 0, 0, 0)
SCRIPTS = ['install.sh', 'check.sh', 'status.sh', 'verify.sh', 'logs.sh', 'common.sh', 'README-RU.txt']
EXEC = {'install.sh', 'check.sh', 'status.sh', 'verify.sh', 'logs.sh'}
RT_VERIFY = sorted(inv.RT_FILES)                     # shared Wi-Fi runtime files the scripts compare on the car
FORBIDDEN = ('srm', 'guard', '/sys/', 'opt/sys', 'slot-a')


class WifiError(bur.ReleaseError):
    pass


def _ck(data):
    return vp.posix_cksum(data)


def compat_tsv(loader, manifest):
    """verify/plugin/COMPATIBLE.tsv: kind, size, POSIX cksum, description. The shared files on the car must be on this
    list; the scripts never write them. References are compatibility references, not universal: see the README."""
    rows = []

    def add(kind, data, note):
        key = (kind, len(data), _ck(data))
        if key not in [r[:3] for r in rows]:
            rows.append(key + (note,))
    r = inv.REFERENCE_LOADER
    rows.append(('loader', r['size'], r['cksum'], 'v174-compatible reference loader (its boot service checks only libNbtAndroidAutoMain.so)'))
    add('loader', loader, 'loader of this package build (22-file completeness gate; not vehicle-proven)')
    m, lf = inv.REFERENCE_MANIFEST, inv.REFERENCE_MANIFEST_LF
    rows.append(('manifest', m['size'], m['cksum'], 'reference manifest, CRLF'))
    rows.append(('manifest', lf['size'], lf['cksum'], 'reference manifest, LF'))
    add('manifest', manifest, 'manifest of this package build')
    return ('# kind<TAB>size<TAB>POSIX cksum<TAB>description; the shared loader/manifest on the car must be listed; never replaced\n' +
            ''.join('%s\t%d\t%d\t%s\n' % row for row in rows)).encode('utf-8')


def sums_text(files):
    return ''.join('%s  %s\n' % (hashlib.sha256(files[n]).hexdigest(), n) for n in sorted(files) if n != 'SHA256SUMS').encode()


def _files_tsv():
    return ''.join('%s\t%s\n' % (inv.SLOT_FILES[n][0], n) for n in sorted(inv.SLOT_FILES)) + '644\t%s\n' % inv.INVENTORY_NAME


def collect(built, manifest, version, pem_dir):
    """The package's files: {relative path: (bytes, mode)} from the built folder and the payload manifest."""
    files = {}
    by_target = {e['target']: e for e in manifest['files']}
    slot = {t[len('{slot}/'):]: e for t, e in by_target.items() if t.startswith('{slot}/')}
    if set(slot) | {'version'} != set(inv.SLOT_FILES) or 'version' in slot:      # version: written by the installer, not in the payload
        raise WifiError('payload slot files differ from the inventory: missing %s, extra %s' % (
            sorted(set(inv.SLOT_FILES) - set(slot)), sorted(set(slot) - set(inv.SLOT_FILES))))
    for name in sorted(slot):
        data = slot[name]['data']
        if not data:
            raise WifiError('slot file %s is empty' % name)
        files['slot/' + name] = (data, inv.SLOT_FILES[name][0])
    files['slot/version'] = ((version + '\n').encode(), inv.SLOT_FILES['version'][0])
    files['slot/' + inv.INVENTORY_NAME] = (inv.build_inventory(version, {n[5:]: (m, d) for n, (d, m) in files.items() if n.startswith('slot/')}), '644')
    for name in inv.MANDATORY_SLOT_BINARIES:
        if not files['slot/' + name][0]:
            raise WifiError('mandatory %s is empty' % name)
    plug = {n: by_target[inv.PLUGIN_DIR + '/' + n]['data'] for n in inv.PLUGIN_FILES if inv.PLUGIN_DIR + '/' + n in by_target}
    if set(plug) != set(inv.PLUGIN_FILES):
        raise WifiError('payload lacks the loader or the manifest')
    loader, manifest_bytes = plug['libNbtAndroidAuto.so'], plug['NbtAndroidAuto.manifest']
    files['verify/plugin/libNbtAndroidAuto.so'] = (loader, '644')
    files['verify/plugin/NbtAndroidAuto.manifest'] = (manifest_bytes, '644')
    files['verify/plugin/COMPATIBLE.tsv'] = (compat_tsv(loader, manifest_bytes), '644')
    for name in RT_VERIFY:
        e = by_target.get(inv.RT_DIR + '/' + name)
        if e is None or not e['data']:
            raise WifiError('payload lacks the shared runtime file %s' % name)
        files['verify/rt/' + name] = (e['data'], '644')
    for name in SCRIPTS:
        files[name] = ((ROOT / 'installer' / 'wifi' / name).read_bytes(), '755' if name in EXEC else '644')
    files['FILES.tsv'] = (_files_tsv().encode(), '644')
    files['MANDATORY.txt'] = (''.join(n + '\n' for n in inv.MANDATORY_SLOT_BINARIES).encode(), '644')
    files['SHA256SUMS'] = (sums_text({n: d for n, (d, _m) in files.items()}), '644')
    return files


def write_zip(path, files):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in sorted(files):
            data, mode = files[name]
            info = zipfile.ZipInfo('%s/%s' % (PKG_NAME, name), ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100000 | int(mode, 8)) << 16
            z.writestr(info, data)


def verify_wifi_zip(zip_path, built, repo, pem_dir, version):
    """An independent check of the finished zip. Returns a list of problems (empty = fine)."""
    bad = []
    try:
        z = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        return ['not a readable zip: %s' % exc]
    with z:
        if z.testzip() is not None:
            return ['zip member fails its CRC: %s' % z.testzip()]
        infos = z.infolist()
        names = [i.filename for i in infos]
        if len(set(names)) != len(names):
            bad.append('duplicate zip entries')
        files = {}
        for i in infos:
            n = i.filename
            if n.startswith('/') or '..' in n.split('/') or not n.startswith(PKG_NAME + '/') or n.endswith('/'):
                bad.append('unexpected path %r' % n)
                continue
            if (i.external_attr >> 16) & 0o170000 not in (0o100000,):
                bad.append('not a regular file: %s' % n)
            files[n[len(PKG_NAME) + 1:]] = z.read(i)
    want = {'slot/' + n for n in inv.SLOT_FILES} | {'slot/' + inv.INVENTORY_NAME} | {'verify/plugin/' + n for n in inv.PLUGIN_FILES} | \
           {'verify/plugin/COMPATIBLE.tsv'} | {'verify/rt/' + n for n in RT_VERIFY} | set(SCRIPTS) | \
           {'FILES.tsv', 'MANDATORY.txt', 'SHA256SUMS'}
    if set(files) != want:
        bad.append('file set differs: missing %s, extra %s' % (sorted(want - set(files)), sorted(set(files) - want)))
        return bad
    for n in files:
        if any(f in n.lower() for f in FORBIDDEN) and not n.startswith('slot/') and n != 'common.sh':
            bad.append('forbidden (SRM/slot A) name: %s' % n)
    for n in SCRIPTS:
        if files[n] != (repo / 'installer' / 'wifi' / n).read_bytes():
            bad.append('%s differs from installer/wifi/%s' % (n, n))
    if files['FILES.tsv'].decode() != _files_tsv():
        bad.append('FILES.tsv is not the 38-file inventory + release.inv with its modes')
    try:
        exp_inv = inv.build_inventory(version, {n[5:]: (m, files[n]) for n, m in [('slot/' + k, v[0]) for k, v in inv.SLOT_FILES.items()]})
        if files['slot/' + inv.INVENTORY_NAME] != exp_inv:
            bad.append('slot/release.inv does not describe the package slot files')
    except (ValueError, KeyError) as e:
        bad.append('slot/release.inv: %s' % e)
    if files['MANDATORY.txt'].decode().split() != inv.MANDATORY_SLOT_BINARIES:
        bad.append('MANDATORY.txt is not the 22 mandatory files')
    for name, (mode, origin, rel) in inv.SLOT_FILES.items():
        data = files['slot/' + name]
        if not data:
            bad.append('zero-length file slot/%s' % name)
            continue
        if name == 'version':
            if data != (version + '\n').encode():
                bad.append('slot/version is not the package version')
            continue
        try:
            exp = vp.expected_bytes(origin, rel, built, repo, pem_dir)
        except FileNotFoundError:
            bad.append('source of slot/%s is missing' % name)
            continue
        if exp is not None and exp != data:
            bad.append('slot/%s differs from its source' % (name if name != 'remote.conf' else 'remote.conf (owner file)'))
    for name in inv.HISTORICAL_MISSING + inv.MANDATORY_SLOT_BINARIES:
        if not files.get('slot/' + name):
            bad.append('mandatory slot/%s missing or empty' % name)
    for name, (mode, origin, rel) in inv.PLUGIN_FILES.items():
        exp = vp.expected_bytes(origin, rel, built, repo, pem_dir)
        if exp is not None and exp != files['verify/plugin/' + name]:
            bad.append('verify/plugin/%s differs from the build' % name)
    for name, (mode, origin, rel) in inv.RT_FILES.items():
        try:
            exp = vp.expected_bytes(origin, rel, built, repo, pem_dir)
        except FileNotFoundError:
            bad.append('source of verify/rt/%s is missing' % name)
            continue
        if exp != files['verify/rt/' + name]:
            bad.append('verify/rt/%s differs from its source' % name)
    loader = files['verify/plugin/libNbtAndroidAuto.so']
    bad += ['loader: %s' % p for p in vp.elf_problems(loader)]
    ref = inv.REFERENCE_LOADER
    if not (len(loader) == ref['size'] and _ck(loader) == ref['cksum']):
        for w in [n.encode() for n in inv.MANDATORY_SLOT_BINARIES] + [b'NbtAndroidAutoUpdate']:
            if w not in loader:
                bad.append('this build\'s loader lacks %r (no completeness gate)' % w.decode())
                break
    tsv = files['verify/plugin/COMPATIBLE.tsv'].decode()
    rows = [l.split('\t') for l in tsv.splitlines() if l and not l.startswith('#')]
    if any(len(r) != 4 or not r[1].isdigit() or not r[2].isdigit() or r[0] not in ('loader', 'manifest') for r in rows):
        bad.append('COMPATIBLE.tsv has a malformed row')
    have = {(r[0], r[1], r[2]) for r in rows if len(r) == 4}
    for need in [('loader', str(ref['size']), str(ref['cksum'])), ('loader', str(len(loader)), str(_ck(loader))),
                 ('manifest', str(inv.REFERENCE_MANIFEST['size']), str(inv.REFERENCE_MANIFEST['cksum'])),
                 ('manifest', str(len(files['verify/plugin/NbtAndroidAuto.manifest'])),
                  str(_ck(files['verify/plugin/NbtAndroidAuto.manifest'])))]:
        if need not in have:
            bad.append('COMPATIBLE.tsv lacks %s' % (need,))
    sums = {}
    for line in files['SHA256SUMS'].decode().splitlines():
        h, _, n = line.partition('  ')
        sums[n] = h
    if set(sums) != set(files) - {'SHA256SUMS'}:
        bad.append('SHA256SUMS does not list exactly the package files')
    for n, h in sums.items():
        if n in files and hashlib.sha256(files[n]).hexdigest() != h:
            bad.append('SHA256SUMS mismatch: %s' % n)
    # the package must also work as shipped: extract, sha256sum -c, bash -n on every script
    tmp = Path(tempfile.mkdtemp(prefix='wifi-verify-'))
    try:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tmp)
        d = tmp / PKG_NAME
        r = subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=str(d), capture_output=True, text=True)
        if r.returncode != 0:
            bad.append('sha256sum -c failed after extraction')
        for n in SCRIPTS:
            if n.endswith('.sh') and subprocess.run(['bash', '-n', str(d / n)], capture_output=True).returncode != 0:
                bad.append('bash -n fails for %s' % n)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return bad


def build(built, out, label='FINAL', pem_dir=None, explicit_version=None, allow_dirty=False):
    """Returns {'zip': Path, 'version': str, 'sha256': str, 'size': int}; raises WifiError/ReleaseError."""
    built = Path(built).resolve()
    pem_dir = Path(pem_dir or ROOT / 'local' / 'pem').resolve()
    state = bur.git_state()
    version = bur.make_version(state, label, explicit_version, allow_dirty)
    out = Path(out).resolve()
    final = out / ZIP_NAME
    if final.exists():
        raise WifiError('%s exists: a package is never overwritten' % final)
    bur.check_build_folder(built)
    if not pem_dir.is_dir():
        raise WifiError('--pem-dir %s is not a folder' % pem_dir)
    if not (ROOT / 'local' / 'remote.conf').is_file():
        raise WifiError('local/remote.conf is missing (it is part of the slot; the owner creates it)')
    for n in SCRIPTS:
        if not (ROOT / 'installer' / 'wifi' / n).is_file():
            raise WifiError('installer/wifi/%s is missing' % n)
    work = Path(tempfile.mkdtemp(prefix='.wifi-work-'))
    try:
        payload = work / 'payload'
        import io as _io
        log = _io.StringIO()
        bur.run_make_payload(built, pem_dir, version, payload, log)
        os.environ['NBT_AA_PAYLOAD_DIR'] = str(payload)
        import nbt_aa_installer as tool
        manifest = tool.load_manifest()
        tool.validate_manifest(manifest)
        if manifest.get('version') != version:
            raise WifiError('payload says version %s, expected %s' % (manifest.get('version'), version))
        files = collect(built, manifest, version, pem_dir)
        out.mkdir(parents=True, exist_ok=True)
        tmp_zip = work / ZIP_NAME
        write_zip(tmp_zip, files)
        problems = verify_wifi_zip(tmp_zip, built, ROOT, pem_dir, version)
        if problems:
            raise WifiError('independent verification FAILED:\n  ' + '\n  '.join(problems[:15]))
        data = tmp_zip.read_bytes()
        staging = out / ('.partial-' + ZIP_NAME)
        staging.write_bytes(data)
        try:
            os.link(staging, final)          # fails if it exists: never overwrites
        except FileExistsError:
            raise WifiError('%s exists: a package is never overwritten' % final)
        finally:
            staging.unlink()
        problems = verify_wifi_zip(final, built, ROOT, pem_dir, version)     # again, from its final place
        if problems:
            final.unlink()
            raise WifiError('final re-verification FAILED:\n  ' + '\n  '.join(problems[:15]))
        return {'zip': final, 'version': version, 'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data),
                'dirty': state['dirty']}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--built', type=Path, required=True)
    ap.add_argument('--out', type=Path, default=ROOT / 'build' / 'wifi-release')
    ap.add_argument('--label', default='FINAL')
    ap.add_argument('--pem-dir', type=Path, default=ROOT / 'local' / 'pem')
    ap.add_argument('--version')
    ap.add_argument('--allow-dirty', action='store_true')
    ap.add_argument('--verify', type=Path, metavar='ZIP', help='only re-verify this finished zip against --built and --version')
    a = ap.parse_args()
    if a.verify:
        if not a.version:
            print('--verify needs --version', file=sys.stderr)
            return 2
        problems = verify_wifi_zip(a.verify, a.built.resolve(), ROOT, a.pem_dir.resolve(), a.version)
        for p in problems:
            print('FAIL', p)
        print('VERIFY %s: %d problem(s)' % ('FAIL' if problems else 'OK', len(problems)))
        return 1 if problems else 0
    try:
        r = build(a.built, a.out, a.label, a.pem_dir, a.version, a.allow_dirty)
    except (bur.ReleaseError, bur._InstallError) as exc:
        print('WIFI PACKAGE FAILED: %s' % exc, file=sys.stderr)
        return 1
    print('WIFI PACKAGE OK (software verified, vehicle validation pending)')
    print('version %s%s' % (r['version'], '   [test build, not release grade]' if r['dirty'] else ''))
    print('%s  %d bytes  sha256 %s' % (r['zip'], r['size'], r['sha256']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
