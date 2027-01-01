#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""scripts/build_wifi_package.py end to end, and the packaged scripts run from the EXTRACTED zip.

The build uses a throw-away git repository made of this checkout (EntryPointFixture in test_usb_release.py) with
stand-in binaries as the build output; everything else is real: make_payload.py, the installer's gate, the package
builder, its independent verifier. The scripts then run from the extracted zip against a simulated QNX head unit: the
mock ssh of installer/wifi_testkit/ (shared with test_installer_wifi.sh) executes the remote commands on a folder tree,
and the production boot service (src/srm/aa_service.h via installer/svc_driver.c) applies the queued request on that
same tree, so install.sh -> reboot -> verify.sh is the whole real chain on a host. Not covered (hardware only): BMW's
busybox/ksh, the real sshd, the real boot, the running processes.  bash installer/test_installer_wifi.sh covers the
scripts' edge cases with hand-made packages."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import usb_fixtures as fx  # noqa: E402
import usb_inventory as inv  # noqa: E402
from test_usb_release import EntryPointFixture  # noqa: E402

PKG = 'NBT-AACP-by-Slaider-WIFI'
RW = '/var/opt/hmi/data/rw'
RT = RW + '/NbtAndroidAutoRT'
PLUGIN = RW + '/Plugins/NbtAndroidAuto'
UPDATE = RW + '/NbtAndroidAutoUpdate'
INFO = '/fs/ram3/nbt-aa-slot-info'


class WifiFixture(EntryPointFixture):
    """A built zip (once per test: cheap enough) plus helpers for the simulated car."""

    def wifi_build(self, repo, build, *extra, out=None):
        cmd = [sys.executable, str(repo / 'scripts' / 'build_wifi_package.py'), '--built', str(build),
               '--out', str(out or self.outdir(repo)), *extra]
        return subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True)

    def built_zip(self, *extra, repo_edit=None):
        repo, build = self.repo()
        if repo_edit:
            repo_edit(repo, build)
        r = self.wifi_build(repo, build, *extra)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return repo, build, self.outdir(repo) / (PKG + '.zip'), r

    def extract(self, zpath, name='phone'):
        dest = self.tmp / ('%s-%d' % (name, type(self).n)) / 'x'
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(dest)
        return dest / PKG

    def car(self, pkg, a_version='2026.12.27.174-f564d09d+CLEAN', loader=None, manifest=None):
        """A stock NBT with AACP (loader + manifest + slot A + the shared Wi-Fi runtime files) and the mock ssh."""
        type(self).n += 1
        self.svc = fx.Service(root=self.tmp / ('car-%d' % type(self).n))
        self.addCleanup(self.svc.cleanup)
        car = self.svc.car()
        car.install_v174(loader=loader if loader is not None else (pkg / 'verify/plugin/libNbtAndroidAuto.so').read_bytes(),
                         manifest=manifest if manifest is not None else (pkg / 'verify/plugin/NbtAndroidAuto.manifest').read_bytes())
        car.write(RT + '/slot-a/version', a_version + '\n')
        car.write(RT + '/slot', 'a\n')
        for n in inv.RT_FILES:
            car.write(RT + '/' + n, (pkg / 'verify/rt' / n).read_bytes())
        car.write(INFO, 'running=a\nselected=a')
        self.car_fs = car
        self.state = self.tmp / ('state-%d' % type(self).n)
        self.state.mkdir()
        bindir = self.tmp / ('bin-%d' % type(self).n)
        bindir.mkdir()
        for f in ('ssh', 'qnx_helper.sh'):
            shutil.copy(HERE / 'wifi_testkit' / f, bindir / f)
        (bindir / 'ssh').chmod(0o755)
        self.bindir = bindir
        for k, v in (('qnx_root', str(self.svc.root)), ('expected_user', 'admin'), ('uid', ' 0'), ('uname_s', 'QNX'),
                     ('uname_r', '6.5.0'), ('free_kb', '131072'), ('fail_after', '0'), ('call_count', '0'),
                     ('fail_on_pattern', '')):
            (self.state / k).write_text(v + '\n')
        return car

    def run_script(self, pkg, script, stdin='', uid=None):
        if uid is not None:
            (self.state / 'uid').write_text(uid)
        env = dict(os.environ, PATH='%s:%s' % (self.bindir, os.environ['PATH']), MOCK_STATE_DIR=str(self.state),
                   NBT_SSH_USER='admin', HOME=str(pkg.parent), TMPDIR=str(pkg.parent))
        return subprocess.run(['bash', script], cwd=str(pkg), input=stdin, capture_output=True, text=True, env=env, timeout=300)

    def reseal(self, pkg):
        """SHA256SUMS over every file again (a repack that keeps the package self-consistent)."""
        lines = []
        for p in sorted(pkg.rglob('*')):
            if p.is_file() and p.name != 'SHA256SUMS' and p.name != '.slot-a-baseline':
                lines.append('%s  %s' % (__import__('hashlib').sha256(p.read_bytes()).hexdigest(), p.relative_to(pkg).as_posix()))
        (pkg / 'SHA256SUMS').write_text('\n'.join(lines) + '\n')

    def reboot(self):
        """The head unit's next start: the production boot service applies the queued request; slot B then runs."""
        code = self.svc.run()
        if code == 1:
            self.car_fs.write(INFO, 'running=b\nselected=b')
            # the started slot's native_service is a running process (pidin ar); before the boot there is none
            (self.state / 'pidin_output').write_text(
                '     pid tid name\n       1   1 procnto\n    4100   1 %s/slot-b/native_service\n' % RT)
        return code


class TestWifiPackageBuild(WifiFixture, unittest.TestCase):
    def test_zip_has_the_documented_content_and_is_reproducible(self):
        repo, build, z, r = self.built_zip()
        self.assertIn('WIFI PACKAGE OK', r.stdout)
        with zipfile.ZipFile(z) as zf:
            names = {n[len(PKG) + 1:] for n in zf.namelist()}
        for n in ('install.sh', 'check.sh', 'status.sh', 'verify.sh', 'logs.sh', 'README-RU.txt', 'FILES.tsv', 'SHA256SUMS',
                  'MANDATORY.txt', 'verify/plugin/libNbtAndroidAuto.so', 'verify/plugin/NbtAndroidAuto.manifest',
                  'verify/plugin/COMPATIBLE.tsv'):
            self.assertIn(n, names)
        self.assertEqual(len([n for n in names if n.startswith('slot/')]), 39)
        self.assertEqual({n for n in names if n.startswith('slot/')}, {'slot/' + n for n in inv.SLOT_FILES} | {'slot/release.inv'})
        self.assertFalse([n for n in names if 'srm' in n.lower() or 'guard' in n.lower() or n.startswith('sys/')])
        r2 = self.wifi_build(repo, build, out=self.outdir(repo, '2'))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(z.read_bytes(), (self.outdir(repo, '2') / (PKG + '.zip')).read_bytes())
        # never overwritten
        r3 = self.wifi_build(repo, build)
        self.assertNotEqual(r3.returncode, 0)
        self.assertIn('never overwritten', r3.stderr)

    def test_version_comes_from_the_payload_and_is_never_invented(self):
        repo, build, z, r = self.built_zip()
        pkg = self.extract(z)
        ver = (pkg / 'slot/version').read_text().strip()
        self.assertRegex(ver, inv.VERSION_RE)
        self.assertTrue(ver.endswith('+CLEAN'))
        repo, build = self.repo()
        r = self.wifi_build(repo, build, '--version', 'invented-1.0+CLEAN')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(list(self.outdir(repo).iterdir()) if self.outdir(repo).exists() else [], [])

    def test_fail_closed_on_dirty_tree_stale_build_and_missing_inputs(self):
        repo, build = self.repo()
        (repo / 'installer' / 'new_file.txt').write_text('x')
        r = self.wifi_build(repo, build)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('uncommitted', r.stderr)
        r = self.wifi_build(repo, build, '--allow-dirty')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(next(self.outdir(repo).iterdir()).name, r'\.zip$')
        for name in inv.HISTORICAL_MISSING + ['nbt_decoder', 'libNbtAndroidAuto.so']:
            with self.subTest(missing=name):
                repo, build = self.repo()
                (build / 'programs' / name).unlink()
                r = self.wifi_build(repo, build)
                self.assertNotEqual(r.returncode, 0)
                self.assertFalse(self.outdir(repo).exists() and list(self.outdir(repo).iterdir()))
        for name in inv.HISTORICAL_MISSING:
            with self.subTest(empty=name):
                repo, build = self.repo()
                (build / 'programs' / name).write_bytes(b'')
                r = self.wifi_build(repo, build)
                self.assertNotEqual(r.returncode, 0)
                self.assertFalse(self.outdir(repo).exists() and list(self.outdir(repo).iterdir()))
        repo, build = self.repo()
        shutil.rmtree(build / 'work')
        self.assertNotEqual(self.wifi_build(repo, build).returncode, 0)
        repo, build = self.repo()
        (repo / 'VERSION').unlink()
        r = self.wifi_build(repo, build, '--allow-dirty')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('VERSION', r.stderr)
        self.assertNotIn('Traceback', r.stderr)
        repo, build = self.repo()
        (build / 'programs' / 'libNbtAndroidAuto.so').write_bytes(fx.make_loader(names=['libNbtAndroidAutoMain.so']))
        r = self.wifi_build(repo, build)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('loader', r.stderr)

    def test_verifier_rejects_a_tampered_zip(self):
        repo, build, z, r = self.built_zip()
        ver = (self.extract(z) / 'slot/version').read_text().strip()

        def verify(path):
            return subprocess.run([sys.executable, str(repo / 'scripts' / 'build_wifi_package.py'), '--built', str(build),
                                   '--verify', str(path), '--version', ver], cwd=str(repo), capture_output=True, text=True)
        self.assertEqual(verify(z).returncode, 0)
        cases = {'slot file bytes': 'slot/nbt_remote', 'FILES.tsv': 'FILES.tsv', 'script': 'install.sh',
                 'compat list': 'verify/plugin/COMPATIBLE.tsv', 'mandatory list': 'MANDATORY.txt', 'loader': 'verify/plugin/libNbtAndroidAuto.so'}
        for label, member in cases.items():
            with self.subTest(tampered=label):
                bad = self.tmp / ('bad-%s.zip' % label.replace(' ', '_'))
                with zipfile.ZipFile(z) as src, zipfile.ZipFile(bad, 'w') as dst:
                    for i in src.infolist():
                        data = src.read(i)
                        if i.filename == '%s/%s' % (PKG, member):
                            data = data + b'#x\n' if member.endswith(('.sh', '.tsv', '.txt')) else bytes([data[0] ^ 1]) + data[1:]
                        dst.writestr(i, data)
                self.assertNotEqual(verify(bad).returncode, 0)
        for member in ['slot/nbt_knob', 'slot/version', 'verify/rt/wifi.conf.default']:
            with self.subTest(dropped=member):
                bad = self.tmp / 'dropped.zip'
                with zipfile.ZipFile(z) as src, zipfile.ZipFile(bad, 'w') as dst:
                    for i in src.infolist():
                        if i.filename != '%s/%s' % (PKG, member):
                            dst.writestr(i, src.read(i))
                self.assertNotEqual(verify(bad).returncode, 0)
        with zipfile.ZipFile(z) as src, zipfile.ZipFile(self.tmp / 'empty.zip', 'w') as dst:
            for i in src.infolist():
                dst.writestr(i, b'' if i.filename.endswith('/slot/nbt_cluster') else src.read(i))
        self.assertNotEqual(verify(self.tmp / 'empty.zip').returncode, 0)


class TestPackagedScriptsFromTheExtractedZip(WifiFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # one build for the whole class: the scripts are what is under test here
        repo, build = cls.template, None
        cls.repo_dir = cls.tmp / 'repo-shared'
        shutil.copytree(cls.template, cls.repo_dir, symlinks=True)
        cls.build_dir, _, _ = fx.make_sources(cls.tmp / 'fx-shared')
        shutil.copytree(cls.repo_dir / 'src', cls.build_dir / 'work' / 'src')
        out = cls.tmp / 'shared-out'
        r = subprocess.run([sys.executable, str(cls.repo_dir / 'scripts' / 'build_wifi_package.py'), '--built', str(cls.build_dir),
                            '--out', str(out)], cwd=str(cls.repo_dir), capture_output=True, text=True)
        if r.returncode != 0:
            raise AssertionError(r.stderr + r.stdout)
        cls.zip_path = out / (PKG + '.zip')

    def fresh(self, **kw):
        pkg = self.extract(self.zip_path)
        car = self.car(pkg, **kw)
        return pkg, car

    def test_check_install_reboot_verify_end_to_end(self):
        pkg, car = self.fresh(a_version='A-version-that-is-not-v174')
        before_loader = car.read(PLUGIN + '/libNbtAndroidAuto.so')
        slot_a_before = car.snapshot(RT + '/slot-a')
        r = self.run_script(pkg, 'check.sh')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('READY', r.stdout)
        r = self.run_script(pkg, 'install.sh', 'INSTALL B\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('QUEUED OK: install b', r.stdout)
        self.assertEqual(car.read(UPDATE + '/request'), b'install b\n')
        self.assertEqual(len(list(car.path(UPDATE + '/slot').iterdir())), 39)
        self.assertEqual(self.run_script(pkg, 'status.sh').returncode, 0)
        self.assertEqual(self.run_script(pkg, 'verify.sh').returncode, 1, 'before the reboot slot B does not run')
        self.assertEqual(self.reboot(), 1)
        car.write(RT + '/slot-b/proven', '')
        r = self.run_script(pkg, 'verify.sh')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('39/39 VERIFIED', r.stdout)
        self.assertEqual(car.read(PLUGIN + '/libNbtAndroidAuto.so'), before_loader, 'the shared loader is never replaced')
        self.assertEqual(car.snapshot(RT + '/slot-a'), slot_a_before, 'slot A untouched')
        self.assertFalse(car.exists('/var/opt/sys'))

    def test_reference_sized_v174_loader_is_accepted_and_kept(self):
        pkg = self.extract(self.zip_path)
        ref = fx.make_reference_sized_loader()
        self.car(pkg, loader=ref)
        r = self.run_script(pkg, 'install.sh', 'INSTALL B\n')
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('v174-compatible reference', r.stdout)
        self.assertEqual(self.car_fs.read(PLUGIN + '/libNbtAndroidAuto.so'), ref)

    def test_unlisted_loader_or_manifest_stops_and_is_not_replaced(self):
        pkg = self.extract(self.zip_path)
        self.car(pkg, loader=b'\x7fELF-some-other-loader')
        r = self.run_script(pkg, 'install.sh', 'INSTALL B\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('compatible list', r.stdout + r.stderr)
        self.assertFalse(self.car_fs.exists(UPDATE))
        self.assertEqual(self.car_fs.read(PLUGIN + '/libNbtAndroidAuto.so'), b'\x7fELF-some-other-loader')
        self.assertNotEqual(self.run_script(pkg, 'check.sh').returncode, 0)
        pkg = self.extract(self.zip_path, 'phone2')
        self.car(pkg, manifest=b'<plugin/>')
        self.assertNotEqual(self.run_script(pkg, 'install.sh', 'INSTALL B\n').returncode, 0)

    def test_historical_missing_five_in_the_package(self):
        for name in inv.HISTORICAL_MISSING:
            for how in ('removed', 'emptied'):
                with self.subTest(file=name, how=how):
                    pkg = self.extract(self.zip_path, 'phone-%s-%s' % (name, how))
                    self.car(pkg)
                    if how == 'removed':
                        (pkg / 'slot' / name).unlink()
                    else:
                        (pkg / 'slot' / name).write_bytes(b'')
                    # 1) as shipped: the package checksum catches it
                    r = self.run_script(pkg, 'install.sh', 'INSTALL B\n')
                    self.assertNotEqual(r.returncode, 0)
                    # 2) repacked to be self-consistent: the mandatory-file check still refuses
                    self.reseal(pkg)
                    r = self.run_script(pkg, 'install.sh', 'INSTALL B\n')
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn(name, r.stdout + r.stderr)
                    self.assertFalse(self.car_fs.exists(UPDATE), 'nothing is queued')
                    self.assertNotEqual(self.run_script(pkg, 'check.sh').returncode, 0)

    def test_historical_missing_five_on_the_car_are_reported_by_verify(self):
        for name in inv.HISTORICAL_MISSING:
            with self.subTest(file=name):
                pkg, car = self.fresh()
                self.assertEqual(self.run_script(pkg, 'install.sh', 'INSTALL B\n').returncode, 0)
                self.assertEqual(self.reboot(), 1)
                car.write(RT + '/slot-b/proven', '')
                self.assertEqual(self.run_script(pkg, 'verify.sh').returncode, 0)
                car.path(RT + '/slot-b/' + name).unlink()           # the RC4 state: the file is not on the car
                r = self.run_script(pkg, 'verify.sh')
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(name, r.stdout)
                car.write(RT + '/slot-b/' + name, b'')               # present but empty
                self.assertNotEqual(self.run_script(pkg, 'verify.sh').returncode, 0)

    def test_tampered_package_files_stop_every_script(self):
        for member in ('slot/nbt_remote', 'slot/version', 'install.sh', 'common.sh', 'FILES.tsv', 'MANDATORY.txt',
                       'verify/plugin/COMPATIBLE.tsv', 'verify/rt/wifi.conf.default', 'check.sh'):
            with self.subTest(member=member):
                pkg, car = self.fresh()
                p = pkg / member
                p.write_bytes(p.read_bytes() + b'\n# changed\n')
                for script in ('install.sh', 'check.sh', 'status.sh', 'verify.sh'):
                    if script == member:
                        continue
                    r = self.run_script(pkg, script, 'INSTALL B\n')
                    self.assertNotEqual(r.returncode, 0, '%s ran with a changed %s' % (script, member))
                self.assertFalse(car.exists(UPDATE))
        pkg, car = self.fresh()
        (pkg / 'SHA256SUMS').unlink()
        self.assertNotEqual(self.run_script(pkg, 'install.sh', 'INSTALL B\n').returncode, 0)

    def test_guards_running_slot_pending_update_confirmation_and_space(self):
        pkg, car = self.fresh()
        car.write(INFO, 'running=b\nselected=b')
        car.write(RT + '/slot', 'b\n')
        r = self.run_script(pkg, 'install.sh', 'INSTALL B\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(car.exists(UPDATE))
        self.assertFalse(list(car.path(RW).glob('NbtAndroidAutoUpdate*')), 'nothing staged while slot B runs')
        pkg, car = self.fresh()
        car.write(UPDATE + '/request', 'install b\n')
        self.assertNotEqual(self.run_script(pkg, 'install.sh', 'INSTALL B\n').returncode, 0)
        self.assertEqual(car.read(UPDATE + '/request'), b'install b\n', 'an existing request is left alone')
        pkg, car = self.fresh()
        for answer in ('\n', 'yes\n', 'install b\n', 'INSTALL A\n', 'INSTALL B please\n'):
            r = self.run_script(pkg, 'install.sh', answer)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertNotIn('QUEUED OK', r.stdout)
            self.assertFalse(car.exists(UPDATE), 'no request without the exact INSTALL B')
            for d in list(car.path(RW).glob('NbtAndroidAutoUpdate.wifi-*')):
                shutil.rmtree(d)
        pkg, car = self.fresh()
        (self.state / 'free_kb').write_text('1000\n')
        self.assertNotEqual(self.run_script(pkg, 'install.sh', 'INSTALL B\n').returncode, 0)
        pkg, car = self.fresh()
        self.assertNotEqual(self.run_script(pkg, 'install.sh', 'INSTALL B\n', uid='1000\n').returncode, 0)
        pkg, car = self.fresh()
        self.assertEqual(self.run_script(pkg, 'install.sh', 'INSTALL B\n', uid=' 0\r\n').returncode, 0)

    def test_interrupted_transfer_leaves_no_request_and_no_update_directory(self):
        pkg, car = self.fresh()
        (self.state / 'fail_on_pattern').write_text('cat >.*slot/nbt_knob\\.tmp\n')
        r = self.run_script(pkg, 'install.sh', 'INSTALL B\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(car.exists(UPDATE))
        self.assertIn('Do not reboot', r.stdout + r.stderr)
        self.assertEqual(self.reboot(), 0, 'the boot service finds nothing to apply')

    def test_no_reboot_no_delete_and_no_forbidden_tools_on_the_car(self):
        pkg, car = self.fresh()
        for script, stdin in (('check.sh', ''), ('install.sh', 'INSTALL B\n'), ('status.sh', ''), ('logs.sh', '')):
            self.run_script(pkg, script, stdin)
        import re
        cmds = (self.state / 'commands.log').read_text()
        self.assertTrue(cmds)
        self.assertFalse(re.search(r'\b(printf|sync|awk|wc|tr|sed|xargs|mapfile|reboot|shutdown|rm|rmdir|kill)\b', cmds), cmds[:400])

    def test_logs_sh_is_read_only_and_redacts(self):
        pkg, car = self.fresh()
        car.write(RT + '/logs/s1.log', 'start\nwifi password=Hunter2Secret\n')
        car.write(RT + '/slot-b/remote.conf', 'owner-credential-xyz\n')
        before = car.snapshot()
        r = self.run_script(pkg, 'logs.sh')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = list(pkg.glob('nbt-aacp-logs-*.txt'))
        self.assertEqual(len(out), 1)
        text = out[0].read_text()
        self.assertIn('start', text)
        self.assertNotIn('Hunter2Secret', text)
        self.assertNotIn('owner-credential', text)
        self.assertEqual(out[0].stat().st_mode & 0o777, 0o600)
        self.assertEqual(car.snapshot(), before)


if __name__ == '__main__':
    unittest.main(verbosity=1)
