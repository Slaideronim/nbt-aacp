#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""The one entry point that turns a finished QNX build into the USB release packages. Fails closed.

    python3 scripts/build_usb_release.py --built build/qnx-build-<time> [--out build/usb-release] [--label FINAL]
            [--pem-dir local/pem] [--allow-dirty] [--version V] [--no-service-smoke]

Output (never overwrites: the version folder must not exist yet):
    <out>/<version>/clean-install/UPD12345.BIN   stock NBT without AACP: loader + manifest + slot B  (request "install b")
    <out>/<version>/update/UPD12345.BIN          existing installation whose loader has the boot service: slot B only
    <out>/<version>/uninstall/UPD12345.BIN       the uninstall request
    <out>/<version>/emergency/disable_aacp.txt   the kill-switch file for the stick's root
    <out>/<version>/SHA256SUMS, RELEASE-MANIFEST.json, VERIFY-REPORT.txt

Steps: (1) git state and the honest version (<VERSION>-<label>-<commit8>+CLEAN, or +DIRTY-<fingerprint> with
--allow-dirty: a dirty tree is refused otherwise; +CLEAN never labels uncommitted work); (2) the build folder must come
from this source tree (every src/ file the build staged is compared with the checkout; every mandatory binary exists);
(3) installer/make_payload.py into a private folder; (4) the three SWIPs through the installer's own release gate;
(5) installer/verify_usb_package.py on each written file: every expected file against the build output by size, mode and
SHA-256, inventory, request, loader; (6) the finished clean package is extracted onto an isolated filesystem and
the real boot service (src/srm/aa_service.h, host build) activates it; (7) the files are written, then re-read and
verified again from their final place. Any failure removes the partial output and exits non-zero."""
import argparse
import copy
import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'installer'))
sys.path.insert(0, str(ROOT / 'scripts'))
from product_info import release_version  # noqa: E402  (VERSION: the one release number)
import usb_inventory as inv  # noqa: E402
import verify_usb_package as vp  # noqa: E402


class ReleaseError(Exception):
    pass


import nbt_aa_installer as _tool  # noqa: E402
_InstallError = _tool.InstallError


REF_FOLDER = 'clean-install-reference-loader'


def git(*args):
    r = subprocess.run(['git', *args], cwd=str(ROOT), capture_output=True, text=True)
    if r.returncode != 0:
        raise ReleaseError('git %s failed: %s' % (' '.join(args), r.stderr.strip()))
    return r.stdout.strip()


def git_state():
    commit = git('rev-parse', 'HEAD')
    dirty_lines = git('status', '--porcelain', '--untracked-files=all').splitlines()
    fingerprint = ''
    if dirty_lines:
        h = hashlib.sha256(git('diff', 'HEAD').encode())
        for line in sorted(dirty_lines):
            h.update(line.encode())
            path = ROOT / line[3:].strip().strip('"')
            if line.startswith('??') and path.is_file():
                h.update(path.read_bytes())
        fingerprint = h.hexdigest()[:8]
    try:
        pushed = bool(git('branch', '-r', '--contains', 'HEAD'))
    except ReleaseError:
        pushed = False
    return {'commit': commit, 'short': commit[:8], 'date': git('log', '-1', '--format=%cs', 'HEAD').replace('-', '.'),
            'epoch': int(git('log', '-1', '--format=%ct', 'HEAD')), 'branch': git('rev-parse', '--abbrev-ref', 'HEAD'),
            'dirty': bool(dirty_lines), 'dirty_files': len(dirty_lines), 'fingerprint': fingerprint, 'pushed': pushed}


def make_version(state, label, explicit, allow_dirty):
    if state['dirty'] and not allow_dirty:
        raise ReleaseError('the working tree has %d uncommitted change(s): commit them (a release is built from a '
                           'clean HEAD) or pass --allow-dirty for a test build labelled +DIRTY' % state['dirty_files'])
    try:
        release = release_version()       # VERSION of this checkout (product_info.ROOT)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ReleaseError('VERSION (the release number, YYYY.MM.DD[.N]) is missing or invalid: %s' % exc)
    honest = '%s-%s-%s+%s' % (release, label, state['short'],
                              'DIRTY-' + state['fingerprint'] if state['dirty'] else 'CLEAN')
    if explicit and explicit != honest:
        raise ReleaseError('--version %s is not what the tree says (%s): a version is never labelled CLEAN for '
                           'uncommitted work and never invented' % (explicit, honest))
    if not re.match(inv.VERSION_RE, honest):
        raise ReleaseError('version %r does not match %s' % (honest, inv.VERSION_RE))
    return honest


def check_build_folder(built):
    """The build must be complete and come from this checkout."""
    problems = []
    for folder in ('programs', 'plugin-resources'):
        if not (built / folder).is_dir():
            problems.append('%s/ is missing in %s' % (folder, built))
    if problems:
        raise ReleaseError('; '.join(problems))
    for name in inv.MANDATORY_SLOT_BINARIES:
        if name in ('boot.sh',):
            continue
        p = built / 'programs' / name
        if not p.is_file() or p.stat().st_size == 0:
            problems.append('build output lacks %s' % name)
    for name in ('libNbtAndroidAuto.so', 'libnbt_aa_hook.so', 'nbt_reset', 'nbt_hmi_peek'):
        p = built / 'programs' / name
        if not p.is_file() or p.stat().st_size == 0:
            problems.append('build output lacks %s' % name)
    staged = built / 'work' / 'src'
    compared = 0
    if not staged.is_dir():
        problems.append('%s has no work/src: cannot prove the build came from this checkout' % built)
    else:
        for path in sorted(staged.rglob('*')):
            if not path.is_file():
                continue
            rel = path.relative_to(staged)
            mine = ROOT / 'src' / rel
            if mine.is_file():
                compared += 1
                if mine.read_bytes() != path.read_bytes():
                    problems.append('the build staged a different src/%s than the checkout has (stale build?)' % rel)
    if compared < 100 and staged.is_dir():
        problems.append('only %d staged source files could be compared with the checkout' % compared)
    import check_abi            # the ABI gate: i386 ELF, ldqnx interpreter, DT_NEEDED set, no Parcel(int)
    abi_problems, _rows = check_abi.check_programs(built / 'programs')
    problems += ['ABI gate: %s' % p for p in abi_problems]
    if problems:
        raise ReleaseError('build folder %s is not usable:\n  %s' % (built, '\n  '.join(problems[:20])))
    return compared


def run_make_payload(built, pem_dir, version, out, log):
    cmd = [sys.executable, str(ROOT / 'installer' / 'make_payload.py'), version, '--built', str(built),
           '--pem-dir', str(pem_dir), '--out', str(out)]
    r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
    log.write('$ %s\n%s%s\n' % (' '.join(cmd), r.stdout, r.stderr))
    if r.returncode != 0:
        raise ReleaseError('make_payload.py failed:\n' + '\n'.join((r.stdout + r.stderr).strip().splitlines()[-8:]))
    left_out = [l for l in r.stdout.splitlines() if l.startswith('leaving out')]
    if left_out:
        raise ReleaseError('make_payload.py left components out (a release carries everything):\n  ' + '\n  '.join(left_out))


def smoke_service(clean_bin, built, version):
    """Extract the finished clean package on an isolated filesystem and let the production boot service activate it."""
    import usb_fixtures as fx
    svc = fx.Service()
    try:
        car = svc.car()
        fx.extract_swip(clean_bin, car)
        code = svc.run()
        if code != 1:
            raise ReleaseError('service smoke: the boot service returned %d instead of 1 (installed)' % code)
        base = '%s/slot-b' % inv.RT_DIR
        for name in inv.MANDATORY_SLOT_BINARIES:
            p = car.path('%s/%s' % (base, name))
            if not p.is_file() or p.stat().st_size == 0:
                raise ReleaseError('service smoke: slot B lacks %s after activation' % name)
        if car.read(base + '/version').decode().strip() != version:
            raise ReleaseError('service smoke: wrong version installed')
        if car.read(inv.RT_DIR + '/slot') != b'b\n' or car.exists(inv.RT_DIR + '/slot-a') or car.exists('/var/opt/sys'):
            raise ReleaseError('service smoke: slot file, slot A or /var/opt/sys state is wrong')
        before = car.snapshot()
        fx.extract_swip(clean_bin, car)
        if svc.run() != 0 or car.snapshot() != before:
            raise ReleaseError('service smoke: the package extracted again (USB left in) changed the installation')
    finally:
        svc.cleanup()


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--built', type=Path, required=True, help='scripts/build_all.py output folder')
    ap.add_argument('--out', type=Path, default=ROOT / 'build' / 'usb-release')
    ap.add_argument('--label', default='FINAL')
    ap.add_argument('--pem-dir', type=Path, default=ROOT / 'local' / 'pem')
    ap.add_argument('--version', help='must equal the computed version (checked, never trusted)')
    ap.add_argument('--allow-dirty', action='store_true', help='test build from an uncommitted tree (+DIRTY-<id>)')
    ap.add_argument('--reference-loader', type=Path, metavar='FILE',
                    help='ALSO build the variant clean-install-reference-loader/ with this loader instead of the HEAD-built one; '
                         'accepted only if it is byte-identical in size/cksum to the v174-compatible reference '
                         '(13261 bytes, cksum 3286902679)')
    ap.add_argument('--no-service-smoke', action='store_true', help='skip the host boot-service run (needs gcc)')
    args = ap.parse_args()
    built = args.built.resolve()
    partial = None
    try:
        state = git_state()
        version = make_version(state, args.label, args.version, args.allow_dirty)
        final = args.out.resolve() / version
        if final.exists():
            raise ReleaseError('%s exists: a release folder is never overwritten' % final)
        ref_loader = None
        if args.reference_loader is not None:
            try:
                ref_loader = args.reference_loader.read_bytes()
            except OSError as exc:
                raise ReleaseError('--reference-loader: cannot read %s: %s' % (args.reference_loader, exc))
            want = inv.REFERENCE_LOADER
            if len(ref_loader) != want['size'] or vp.posix_cksum(ref_loader) != want['cksum']:
                raise ReleaseError('--reference-loader: %s is %d bytes / cksum %d, not the v174-compatible reference '
                                   '(%d / %d)' % (args.reference_loader, len(ref_loader), vp.posix_cksum(ref_loader),
                                                  want['size'], want['cksum']))
        compared = check_build_folder(built)
        if not args.pem_dir.is_dir():
            raise ReleaseError('--pem-dir %s is not a folder' % args.pem_dir)
        if not (ROOT / 'local' / 'remote.conf').is_file():
            raise ReleaseError('local/remote.conf is missing (it is part of the slot; the owner creates it)')
        if not args.no_service_smoke and shutil.which('gcc') is None:
            raise ReleaseError('gcc is needed for the boot-service smoke run (or pass --no-service-smoke)')
        args.out.mkdir(parents=True, exist_ok=True)
        partial = Path(tempfile.mkdtemp(prefix='.partial-%s-' % version, dir=str(args.out.resolve())))
        log = open(partial / 'BUILD-LOG.txt', 'w')
        payload = partial / 'payload'
        run_make_payload(built, args.pem_dir.resolve(), version, payload, log)
        os.environ['NBT_AA_PAYLOAD_DIR'] = str(payload)
        import nbt_aa_installer as tool
        manifest = tool.load_manifest()
        if manifest.get('version') != version:
            raise ReleaseError('payload says version %s, expected %s' % (manifest.get('version'), version))
        names = {'clean': 'clean-install', 'update': 'update', 'uninstall': 'uninstall'}
        report = []
        summary = {}
        for wf, folder in names.items():
            dest = partial / folder
            dest.mkdir()
            if wf == 'uninstall':
                data = tool.build_swip_update(manifest, action='uninstall')
            else:
                data = tool.build_swip_update(manifest, 'b', workflow=wf)
            path = dest / inv.USB_BIN
            path.write_bytes(data)
            rep = vp.verify(path, wf, built=built, repo=ROOT, pem_dir=args.pem_dir.resolve(), version=version)
            report.append('== %s (%s)%s' % (folder, wf, {
                'update': ' NEW SERVICE GUARANTEES ONLY IF THE CAR ALREADY RUNS THIS BUILD\'S LOADER; with the historical '
                          'loader (13261 B / 3286902679) none of them apply: not labelled safe there',
                'uninstall': ' with the historical loader the car\'s service also deletes slot A: use only with this build\'s loader'
            }.get(wf, '')))

            report += ['%-4s %s' % row for row in rep.rows]
            if rep.failed():
                raise ReleaseError('independent verification of %s FAILED:\n  %s' % (wf, '\n  '.join(rep.failed()[:15])))
            summary[wf] = {'file': '%s/%s' % (folder, inv.USB_BIN), 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        if ref_loader is not None:
            variant = copy.deepcopy(manifest)
            for e in variant['files']:
                if e['target'].endswith('/libNbtAndroidAuto.so'):
                    e['data'], e['size'], e['sha256'] = ref_loader, len(ref_loader), hashlib.sha256(ref_loader).hexdigest()
            dest = partial / REF_FOLDER
            dest.mkdir()
            data = tool.build_swip_update(variant, 'b', workflow='clean')
            (dest / inv.USB_BIN).write_bytes(data)
            rep = vp.verify(dest / inv.USB_BIN, 'clean', built=built, repo=ROOT, pem_dir=args.pem_dir.resolve(),
                            version=version, reference_loader=True)
            report.append('== %s (clean, v174 reference loader, NOT vehicle-proven with this slot; no 22-file gate on the car)' % REF_FOLDER)
            report += ['%-4s %s' % row for row in rep.rows]
            if rep.failed():
                raise ReleaseError('independent verification of the reference-loader variant FAILED:\n  %s' %
                                   '\n  '.join(rep.failed()[:15]))
            summary['clean-reference-loader'] = {'file': '%s/%s' % (REF_FOLDER, inv.USB_BIN), 'size': len(data),
                                                 'sha256': hashlib.sha256(data).hexdigest()}
            report.append('service smoke for the reference-loader variant: NOT APPLICABLE (the host smoke runs the HEAD '
                          'service source, not the v174 loader binary)')
        if not args.no_service_smoke:
            smoke_service(partial / 'clean-install' / inv.USB_BIN, built, version)
            report.append('service smoke: the clean package activated by the production boot service on an '
                          'isolated filesystem, and left unchanged when extracted again')
        else:
            report.append('service smoke: NOT RUN (--no-service-smoke)')
        (partial / 'emergency').mkdir()
        shutil.copyfile(ROOT / 'installer' / 'disable_aacp.txt', partial / 'emergency' / 'disable_aacp.txt')
        # the manifest: inventory with hashes (the owner's credentials file only by name)
        files = []
        for name, (mode, origin, rel) in sorted(inv.SLOT_FILES.items()):
            entry = next((e for e in manifest['files'] if e['target'] == '{slot}/' + name), None)
            item = {'slot_file': name, 'mode': mode, 'size': entry['size'] if entry else len(version) + 1}
            if name not in ('remote.conf', 'version'):
                item['sha256'] = entry['sha256'] if entry else None
            files.append(item)
        loader = next(e for e in manifest['files'] if e['target'].endswith('/libNbtAndroidAuto.so'))
        (partial / 'RELEASE-MANIFEST.json').write_text(json.dumps({
            'version': version, 'commit': state['commit'], 'branch': state['branch'], 'tree_clean': not state['dirty'],
            'commit_on_a_remote_branch': state['pushed'], 'release_grade': not state['dirty'],
            'built_from_dir': built.name, 'staged_sources_compared': compared,
            'workflows': summary,
            'loader': {'size': loader['size'], 'sha256': loader['sha256'],
                       'posix_cksum': vp.posix_cksum(loader['data']) if 'data' in loader else None},
            'slot_files': files, 'slot_file_count': len(files),
            'tools': {'python': platform.python_version(), 'os': platform.platform()},
            'reference_loader_variant': (None if ref_loader is None else {
                'folder': REF_FOLDER, 'size': len(ref_loader), 'posix_cksum': vp.posix_cksum(ref_loader),
                'note': 'v174-compatible loader, no 22-file gate on the car; not vehicle-proven with this slot'}),
            'status': inv.STATUS_WORDS,
            'configurations': [{'configuration': t, 'guarantees': b} for t, b in inv.CONFIGURATIONS],
            'vehicle_validation': 'PENDING (software verified only)'}, indent=2) + '\n', encoding='utf-8')
        (partial / 'README-CONFIGURATIONS.txt').write_text(
            'NBT AACP USB release %s\nStatus: %s\n\n%s\n' % (version, inv.STATUS_WORDS, inv.configuration_text()), encoding='utf-8')
        report.insert(0, 'STATUS: ' + inv.STATUS_WORDS + ' (see README-CONFIGURATIONS.txt: the new guarantees apply only when '
                      'the car runs this build\'s loader; the update package on a car with the historical loader has none of them)')
        (partial / 'VERIFY-REPORT.txt').write_text('\n'.join(report) + '\n', encoding='utf-8')
        log.close()
        shutil.rmtree(payload)          # contains the owner's credentials file: not part of the release folder
        os.replace(partial / 'BUILD-LOG.txt', partial / 'MAKE-PAYLOAD-LOG.txt')
        sums = []
        for p in sorted(partial.rglob('*')):
            if p.is_file() and p.name != 'SHA256SUMS':
                sums.append('%s  %s' % (sha256(p), p.relative_to(partial).as_posix()))
        (partial / 'SHA256SUMS').write_text('\n'.join(sums) + '\n', encoding='utf-8')
        os.rename(partial, final)
        partial = None
        # re-verify what is now on disk, from its final place
        for wf, folder in list(names.items()) + ([('clean', REF_FOLDER)] if ref_loader is not None else []):
            rep = vp.verify(final / folder / inv.USB_BIN, wf, built=built, repo=ROOT, pem_dir=args.pem_dir.resolve(),
                            version=version,
                            reference_loader=(folder == REF_FOLDER))
            if rep.failed():
                raise ReleaseError('final re-verification of %s failed: %s' % (folder, rep.failed()[:3]))
            key = 'clean-reference-loader' if folder == REF_FOLDER else wf
            if sha256(final / folder / inv.USB_BIN) != summary[key]['sha256']:
                raise ReleaseError('%s changed between writing and re-reading' % wf)
        sums_check = subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=str(final), capture_output=True, text=True)
        if sums_check.returncode != 0:
            raise ReleaseError('SHA256SUMS does not check: ' + sums_check.stdout[-300:])
    except (ReleaseError, _InstallError) as exc:
        if partial is not None:
            shutil.rmtree(partial, ignore_errors=True)
        print('RELEASE FAILED: %s' % exc, file=sys.stderr)
        return 1
    except Exception:
        if partial is not None:
            shutil.rmtree(partial, ignore_errors=True)
        raise
    print('RELEASE OK (software verified, vehicle validation pending)')
    print('version    %s%s' % (version, '' if not state['dirty'] else '   [test build, not release grade]'))
    for wf, folder in list(names.items()) + ([('clean-reference-loader', REF_FOLDER)] if ref_loader is not None else []):
        print('%-10s %s  %d bytes  sha256 %s' % (wf, final / folder / inv.USB_BIN, summary[wf]['size'], summary[wf]['sha256']))
    print('folder     %s' % final)
    return 0


if __name__ == '__main__':
    sys.exit(main())
