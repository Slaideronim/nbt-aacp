#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""ONE command from a finished QNX build to releases/<VERSION>/ (USB, Wi-Fi, recovery, docs, checksums). Fails closed.

    python3 scripts/assemble_release.py --built build/fetched-<time> [--releases-dir releases] [--label FINAL]
            [--reference-loader FILE] [--allow-dirty --skip-tests]

    releases/<VERSION>/
      USB/install/UPD12345.BIN             clean install on a stock NBT (loader + manifest + slot B, "install b")
      USB/update/UPD12345.BIN              update of an existing install (slot B only; never replaces the shared loader)
      USB/uninstall/UPD12345.BIN           uninstall request
      USB/install-reference-loader/...     only with --reference-loader: the v174-compatible loader variant
      WIFI/NBT-AACP-by-Slaider-WIFI.zip    the Termux package
      RECOVERY/                            disable_aacp.txt, uninstall/UPD12345.BIN, RECOVERY-RU.md (no rollback claims)
      DOCS/                                the manuals, RELEASE_NOTES_RU.md, TEST_REPORT.md, BUILD_PROVENANCE.md (from real data)
      SHA256SUMS                           every file above

Refuses when: the tree is dirty (unless --allow-dirty, which names the folder <VERSION>-TEST-DIRTY-<id> and is not release
grade), the build folder is stale or fails the ABI gate, releases/<VERSION> already exists (nothing is ever overwritten or
written into an existing release), any package fails its independent verification, any test suite fails (they are run
here; --skip-tests is only accepted together with --allow-dirty), or the tree changed while assembling. Only the verified
recovery artifacts are shipped: the loader that is delivered must name disable_aacp.txt and the uninstall request.
releases/ is ignored by git (.gitignore): the result stays untracked."""
import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import io
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import build_usb_release as bur  # noqa: E402
import build_wifi_package as bwp  # noqa: E402
import check_abi  # noqa: E402
import usb_inventory as inv  # noqa: E402
import verify_usb_package as vp  # noqa: E402
from product_info import release_version  # noqa: E402

DOCS = ['USB_INSTALLER_FROM_SCRATCH_RU.md', 'USB_INSTALLATION_RU.md', 'WIFI_INSTALLATION_RU.md', 'RELEASE_NOTES_RU.md']
SUITES = [
    ('USB pipeline (installer/test_usb_release.py)', [sys.executable, 'installer/test_usb_release.py'], 'unittest'),
    ('installer guard (installer/test_installer_guard.py)', [sys.executable, 'installer/test_installer_guard.py'], 'guard'),
    ('ABI gate (installer/test_abi_gate.py)', [sys.executable, 'installer/test_abi_gate.py'], 'unittest'),
    ('Wi-Fi package end to end (installer/test_wifi_package.py)', [sys.executable, 'installer/test_wifi_package.py'], 'unittest'),
    ('release assembler (installer/test_assemble_release.py)', [sys.executable, 'installer/test_assemble_release.py'], 'unittest'),
    ('branding (installer/test_branding.py)', [sys.executable, 'installer/test_branding.py'], 'unittest'),
    ('Wi-Fi scripts (installer/test_installer_wifi.sh)', ['bash', 'installer/test_installer_wifi.sh'], 'wifi'),
    ('boot service C test (src/srm/test_aa_service_host.c, ASan+UBSan)', None, 'c'),
]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_suites():
    """Runs every suite; returns [(name, passed, failed, skipped, seconds)]; raises ReleaseError if any did not pass."""
    rows = []
    for name, cmd, kind in SUITES:
        t0 = time.time()
        if kind == 'c':
            exe = Path(tempfile.mkdtemp(prefix='nbt-ctest-')) / 'tsvc'
            cc = subprocess.run(['gcc', '-O2', '-Wall', '-Wextra', '-Wno-unused-result', '-fsanitize=address,undefined',
                                 str(ROOT / 'src/srm/test_aa_service_host.c'), '-o', str(exe)], capture_output=True, text=True)
            if cc.returncode != 0:
                raise bur.ReleaseError('%s: does not compile:\n%s' % (name, cc.stderr[-500:]))
            r = subprocess.run([str(exe)], capture_output=True, text=True, cwd=str(ROOT))
            m = re.search(r'(\d+) checks, (\d+) failed', r.stdout)
            shutil.rmtree(exe.parent, ignore_errors=True)
            counts = (int(m.group(1)) - int(m.group(2)), int(m.group(2)), 0) if m else None
        else:
            r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT))
            out = r.stdout + r.stderr
            if kind == 'unittest':
                m = re.search(r'Ran (\d+) tests? in', out)
                sk = re.search(r'skipped=(\d+)', out)
                if m:
                    n, s = int(m.group(1)), int(sk.group(1)) if sk else 0
                    bad = sum(int(x) for x in re.findall(r'(?:failures|errors)=(\d+)', out))
                    counts = (n - bad - s, bad, s)
                else:
                    counts = None
            elif kind == 'wifi':
                m = re.search(r'Results: (\d+) PASS, (\d+) FAIL, (\d+) SKIP', out)
                counts = tuple(int(x) for x in m.groups()) if m else None
            else:    # guard: one "ok" / "FAIL" line per check, "all passed" at the end
                ok = len(re.findall(r'^ok\b', out, re.M))
                bad = len(re.findall(r'^FAIL\b', out, re.M)) + (0 if 'all passed' in out else 1)
                counts = (ok, bad, 0)
        if counts is None or counts[1] != 0 or counts[2] != 0 or r.returncode != 0 or counts[0] == 0:
            raise bur.ReleaseError('test suite did not pass cleanly: %s (counts %s, exit %s)\n%s' % (
                name, counts, r.returncode, ((r.stdout if kind == 'c' else out))[-600:]))
        rows.append((name, counts[0], counts[1], counts[2], time.time() - t0))
        print('  suite ok: %s: %d passed' % (name, counts[0]), flush=True)
    return rows


def tar_members(bin_path):
    with tarfile.open(bin_path) as t:
        return {m.name.split('/423/114', 1)[-1]: t.extractfile(m).read() for m in t if m.isreg()}


def check_recovery(clean_bin, uninstall_bin):
    """Recovery artifacts are shipped only when the DELIVERED loader supports them (it names the stick's file and the
    uninstall request) and the uninstall package passes the independent verifier."""
    loader = tar_members(clean_bin)['/opt/hmi/data/rw/Plugins/NbtAndroidAuto/libNbtAndroidAuto.so']
    for word in (b'disable_aacp.txt', b'uninstall', b'NbtAndroidAutoUpdate'):
        if word not in loader:
            raise bur.ReleaseError('the delivered loader does not name %r: the recovery artifacts would not be honoured' % word.decode())
    rep = vp.verify(uninstall_bin, 'uninstall')
    if rep.failed():
        raise bur.ReleaseError('the uninstall package fails verification: %s' % rep.failed()[:3])
    if (ROOT / 'installer' / 'disable_aacp.txt').stat().st_size == 0:
        raise bur.ReleaseError('installer/disable_aacp.txt is empty')


def tool_version(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True).stdout.splitlines()[0].strip()
    except (OSError, IndexError):
        return 'not installed'


def provenance(state, version, built, compared, abi_rows, summary, wifi, loader, tests, ref, name):
    build_log = built / 'build.log'
    lines = ['# BUILD_PROVENANCE', '',
             'Generated by scripts/assemble_release.py from measured data; nothing here is typed by hand.', '',
             '| Field | Value |', '|---|---|',
             '| Release folder | `releases/%s` |' % name,
             '| Technical version (slot/version) | `%s` |' % version,
             '| Release number (VERSION) | `%s` |' % release_version(),
             '| Commit | `%s` |' % state['commit'],
             '| Branch | `%s` |' % state['branch'],
             '| Tree clean at assembly | %s |' % ('yes' if not state['dirty'] else 'NO (test build, not release grade)'),
             '| Commit contained in a remote branch | %s |' % ('yes' if state['pushed'] else 'no (nothing is pushed by this tool)'),
             '| Build folder | `%s` (%d staged sources compared byte for byte with the checkout) |' % (built.name, compared),
             '| SOURCE_DATE_EPOCH (commit time) | %d |' % state['epoch'],
             '| Build log | %s |' % ('present (%d bytes)' % build_log.stat().st_size if build_log.is_file() else 'not in the fetched folder'),
             '| Loader (shipped in USB/install and checked by WIFI/COMPATIBLE.tsv) | %d bytes, POSIX cksum %d, SHA-256 `%s` |' %
             (len(loader), vp.posix_cksum(loader), hashlib.sha256(loader).hexdigest()),
             '| Reference loader variant | %s |' % (ref or 'not built'),
             '| Python / OS | %s / %s |' % (platform.python_version(), platform.platform()),
             '| gcc | %s |' % tool_version('gcc', '--version'),
             '| sha256sum | %s |' % tool_version('sha256sum', '--version'), '',
             '## Artifacts', '', '| File | Bytes | SHA-256 |', '|---|---|---|']
    for rel, size, digest in summary:
        lines.append('| `%s` | %d | `%s` |' % (rel, size, digest))
    lines += ['', '## ABI gate (scripts/check_abi.py on programs/)', '', '```'] + abi_rows + ['```', '',
              '## Known limits of this provenance', '',
              '- Reproducibility was measured once on 2027-01-01 (two clean builds of one commit): 441 of 446 files were '
              'identical; `dropbear`, `sftp-server`, `oneplus_native`, `nbt_carplay` (embedded build folder name) and '
              '`NbtAndroidAuto_ALL_Texts.zip` (zip timestamps) differed. The package hash is therefore tied to this build, '
              'not to the commit alone.',
              '- The reference loader values (13261 bytes / cksum 3286902679, manifest 1050 / 2347461876) are '
              'compatibility references from a package that installed and ran, not universal facts.',
              '- Nothing was installed in a vehicle: see DOCS/TEST_REPORT.md, "Not covered".']
    return '\n'.join(lines) + '\n'


def test_report(tests, version, state, skipped):
    lines = ['# TEST_REPORT', '', 'Generated by scripts/assemble_release.py on %s.' % time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime()), '',
             'Version `%s`, commit `%s`%s.' % (version, state['short'], '' if not state['dirty'] else ' (dirty tree)'), '']
    if skipped:
        lines += ['**The test suites were NOT run for this assembly (--skip-tests, test build only).**', '']
    else:
        lines += ['| Suite | Passed | Failed | Skipped | Seconds |', '|---|---|---|---|---|']
        for name, p, f, s, sec in tests:
            lines.append('| %s | %d | %d | %d | %.0f |' % (name, p, f, s, sec))
        lines += ['', 'Total: %d passed, %d failed, %d skipped. A suite with a failure or a skip stops the assembly.' % (
            sum(t[1] for t in tests), sum(t[2] for t in tests), sum(t[3] for t in tests))]
    lines += ['', '## Also run by the assembly itself', '',
              '- independent verifier (installer/verify_usb_package.py) on every USB package, before and after the final copy;',
              '- Wi-Fi zip re-read and checked from scratch (build_wifi_package.verify_wifi_zip), extracted, `sha256sum -c`, `bash -n`;',
              '- ABI gate on programs/ (i386, ldqnx interpreter, DT_NEEDED set, no Parcel(int)), with readelf cross-check when installed;',
              '- boot-service smoke run on an isolated filesystem (clean package activated, re-extraction changes nothing);',
              '- `sha256sum -c SHA256SUMS` over the whole folder.', '',
              '## Not covered (hardware only): VEHICLE VALIDATION PENDING', '',
              '- BMW\'s real SWIP extractor (order, behaviour on a failed write, free space on /var);',
              '- the real QNX loader in the car: crash guard, `unproven`/`proven`, the `disable_aacp.txt` stick, `boot.sh`;',
              '- the real sshd, BusyBox/ksh and process list of the head unit for the Wi-Fi scripts;',
              '- the cause of the reboot loop with the stick left in, and why five files were missing from RC4;',
              '- wireless Android Auto / CarPlay behaviour after installation.', '',
              'Nothing in this list is counted as passed.']
    return '\n'.join(lines) + '\n'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--built', type=Path, required=True)
    ap.add_argument('--releases-dir', type=Path, default=ROOT / 'releases')
    ap.add_argument('--label', default='FINAL')
    ap.add_argument('--pem-dir', type=Path, default=ROOT / 'local' / 'pem')
    ap.add_argument('--reference-loader', type=Path, metavar='FILE')
    ap.add_argument('--allow-dirty', action='store_true')
    ap.add_argument('--skip-tests', action='store_true', help='only together with --allow-dirty')
    a = ap.parse_args()
    built = a.built.resolve()
    pem = a.pem_dir.resolve()
    work = None
    created = None
    try:
        if a.skip_tests and not a.allow_dirty:
            raise bur.ReleaseError('--skip-tests is only accepted for a test build (--allow-dirty): a release runs every suite')
        state = bur.git_state()
        version = bur.make_version(state, a.label, None, a.allow_dirty)
        name = release_version() if not state['dirty'] else '%s-TEST-DIRTY-%s' % (release_version(), state['fingerprint'])
        rel_root = a.releases_dir.resolve()
        final = rel_root / name
        if final.exists() or final.is_symlink():
            raise bur.ReleaseError('%s exists: a release folder is never overwritten or written into' % final)
        compared = bur.check_build_folder(built)          # also runs the ABI gate
        abi_problems, abi_rows = check_abi.check_programs(built / 'programs', use_readelf=shutil.which('readelf') is not None)
        if abi_problems:
            raise bur.ReleaseError('ABI gate: ' + '; '.join(abi_problems[:5]))
        rel_root.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix='.partial-%s-' % name, dir=str(rel_root)))
        print('assembling %s (technical version %s)' % (name, version), flush=True)

        # 1. the USB packages and the Wi-Fi package, each through its own fail-closed entry point
        extra = ['--allow-dirty'] if a.allow_dirty else []
        if a.reference_loader:
            extra += ['--reference-loader', str(a.reference_loader)]
        r = subprocess.run([sys.executable, str(ROOT / 'scripts/build_usb_release.py'), '--built', str(built), '--out',
                            str(work / 'usb-out'), '--label', a.label, '--pem-dir', str(pem), *extra],
                           capture_output=True, text=True, cwd=str(ROOT))
        if r.returncode != 0:
            raise bur.ReleaseError('the USB release entry point failed:\n' + r.stderr[-800:])
        (usb_dir,) = list((work / 'usb-out').iterdir())
        wr = subprocess.run([sys.executable, str(ROOT / 'scripts/build_wifi_package.py'), '--built', str(built), '--out',
                             str(work / 'wifi-out'), '--label', a.label, '--pem-dir', str(pem)] +
                            (['--allow-dirty'] if a.allow_dirty else []), capture_output=True, text=True, cwd=str(ROOT))
        if wr.returncode != 0:
            raise bur.ReleaseError('the Wi-Fi package builder failed:\n' + wr.stderr[-800:])
        wifi_zip = work / 'wifi-out' / bwp.ZIP_NAME

        # 2. tests
        tests = []
        if not a.skip_tests:
            print('running the test suites (this takes several minutes) ...', flush=True)
            tests = run_suites()
        if bur.git_state()['fingerprint'] != state['fingerprint'] or bur.git_state()['dirty'] != state['dirty']:
            raise bur.ReleaseError('the working tree changed while assembling: start again')

        # 3. the folder
        tree = work / 'tree'
        copies = [(usb_dir / 'clean-install' / inv.USB_BIN, 'USB/install/' + inv.USB_BIN),
                  (usb_dir / 'update' / inv.USB_BIN, 'USB/update/' + inv.USB_BIN),
                  (usb_dir / 'uninstall' / inv.USB_BIN, 'USB/uninstall/' + inv.USB_BIN),
                  (wifi_zip, 'WIFI/' + bwp.ZIP_NAME),
                  (usb_dir / 'emergency' / 'disable_aacp.txt', 'RECOVERY/disable_aacp.txt'),
                  (usb_dir / 'uninstall' / inv.USB_BIN, 'RECOVERY/uninstall/' + inv.USB_BIN),
                  (ROOT / 'docs' / 'RECOVERY-RU.md', 'RECOVERY/RECOVERY-RU.md'),
                  (usb_dir / 'VERIFY-REPORT.txt', 'DOCS/VERIFY-REPORT.txt'),
                  (usb_dir / 'RELEASE-MANIFEST.json', 'DOCS/RELEASE-MANIFEST.json')]
        if a.reference_loader:
            copies.append((usb_dir / 'clean-install-reference-loader' / inv.USB_BIN, 'USB/install-reference-loader/' + inv.USB_BIN))
        copies += [(ROOT / 'docs' / d, 'DOCS/' + d) for d in DOCS]
        for src, rel in copies:
            if not Path(src).is_file() or Path(src).stat().st_size == 0:
                raise bur.ReleaseError('missing or empty release input: %s' % src)
            dst = tree / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        check_recovery(tree / 'USB/install' / inv.USB_BIN, tree / 'RECOVERY/uninstall' / inv.USB_BIN)
        if (tree / 'RECOVERY/disable_aacp.txt').read_bytes() != (ROOT / 'installer' / 'disable_aacp.txt').read_bytes():
            raise bur.ReleaseError('RECOVERY/disable_aacp.txt differs from installer/disable_aacp.txt')
        if re.search(r'(?i)(откат|rollback)[^.\n]{0,40}(disable|отключен)', (tree / 'RECOVERY/RECOVERY-RU.md').read_text(encoding='utf-8')) and \
                'не откат' not in (tree / 'RECOVERY/RECOVERY-RU.md').read_text(encoding='utf-8'):
            raise bur.ReleaseError('RECOVERY-RU.md must not call disabling a rollback')
        loader = tar_members(tree / 'USB/install' / inv.USB_BIN)['/opt/hmi/data/rw/Plugins/NbtAndroidAuto/libNbtAndroidAuto.so']
        summary = [(rel, (tree / rel).stat().st_size, sha(tree / rel)) for _s, rel in copies if not rel.startswith('DOCS/')]
        ref = None
        if a.reference_loader:
            ref = '`%s` %d bytes' % (a.reference_loader.name, a.reference_loader.stat().st_size)
        (tree / 'DOCS/BUILD_PROVENANCE.md').write_text(
            provenance(state, version, built, compared, abi_rows, summary, wifi_zip, loader, tests, ref, name), encoding='utf-8')
        (tree / 'DOCS/TEST_REPORT.md').write_text(test_report(tests, version, state, a.skip_tests), encoding='utf-8')
        sums = ['%s  %s' % (sha(p), p.relative_to(tree).as_posix()) for p in sorted(tree.rglob('*')) if p.is_file()]
        (tree / 'SHA256SUMS').write_text('\n'.join(sums) + '\n', encoding='utf-8')
        os.rename(tree, final)
        created = final
        shutil.rmtree(work, ignore_errors=True)
        work = None

        # 4. verify what is on disk now, from its final place
        chk = subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=str(final), capture_output=True, text=True)
        if chk.returncode != 0:
            raise bur.ReleaseError('SHA256SUMS does not check: ' + chk.stdout[-300:])
        for rel, wf, flag in (('USB/install', 'clean', False), ('USB/update', 'update', False), ('USB/uninstall', 'uninstall', False),
                              ('RECOVERY/uninstall', 'uninstall', False)) + ((('USB/install-reference-loader', 'clean', True),) if a.reference_loader else ()):
            rep = vp.verify(final / rel / inv.USB_BIN, wf, built=built, repo=ROOT, pem_dir=pem, version=version, reference_loader=flag)
            if rep.failed():
                raise bur.ReleaseError('final verification of %s failed: %s' % (rel, rep.failed()[:3]))
        problems = bwp.verify_wifi_zip(final / 'WIFI' / bwp.ZIP_NAME, built, ROOT, pem, version)
        if problems:
            raise bur.ReleaseError('final verification of the Wi-Fi zip failed: %s' % problems[:3])
    except (bur.ReleaseError, bur._InstallError) as exc:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
        if created is not None:                  # a folder this run made and then could not verify is removed
            shutil.rmtree(created, ignore_errors=True)
        print('RELEASE ASSEMBLY FAILED: %s' % exc, file=sys.stderr)
        return 1
    except Exception:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
        if created is not None:
            shutil.rmtree(created, ignore_errors=True)
        raise
    print('RELEASE ASSEMBLED (software verified, vehicle validation pending)%s' % ('' if not state['dirty'] else '   [test build, not release grade]'))
    print('folder %s' % final)
    for rel, size, digest in summary:
        print('%-46s %10d  %s' % (rel, size, digest))
    return 0


if __name__ == '__main__':
    sys.exit(main())
