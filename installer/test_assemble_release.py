#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""scripts/assemble_release.py end to end on a throw-away git repository (stand-in binaries as the build output, every
other step real), plus its test-suite runner on real unittest output. The full suites are not re-run here (the real
assembly runs them); --skip-tests is used with --allow-dirty for the fixture runs, and is refused without it."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / 'scripts'))
import usb_fixtures as fx  # noqa: E402
import usb_inventory as inv  # noqa: E402
from test_usb_release import EntryPointFixture  # noqa: E402


class TestAssembleRelease(EntryPointFixture, unittest.TestCase):
    def assemble(self, repo, build, *extra, rel=None):
        cmd = [sys.executable, str(repo / 'scripts' / 'assemble_release.py'), '--built', str(build),
               '--releases-dir', str(rel or (repo.parent / (repo.name + '-releases'))), *extra]
        return subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True)

    def releases(self, repo):
        d = repo.parent / (repo.name + '-releases')
        return sorted(p.name for p in d.iterdir()) if d.exists() else []

    def test_dirty_tree_assembles_a_test_folder_with_the_documented_layout(self):
        repo, build = self.repo()
        (repo / 'installer' / 'note.txt').write_text('uncommitted')
        r = self.assemble(repo, build, '--allow-dirty', '--skip-tests')
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn('RELEASE ASSEMBLED', r.stdout)
        self.assertIn('not release grade', r.stdout)
        (name,) = self.releases(repo)
        self.assertRegex(name, r'^\d{4}\.\d{2}\.\d{2}-TEST-DIRTY-[0-9a-f]{8}$')
        folder = repo.parent / (repo.name + '-releases') / name
        files = sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file())
        for want in ('USB/install/UPD12345.BIN', 'USB/update/UPD12345.BIN', 'USB/uninstall/UPD12345.BIN',
                     'WIFI/NBT-AACP-by-Slaider-WIFI.zip', 'RECOVERY/disable_aacp.txt', 'RECOVERY/uninstall/UPD12345.BIN',
                     'RECOVERY/RECOVERY-RU.md', 'DOCS/USB_INSTALLER_FROM_SCRATCH_RU.md', 'DOCS/USB_INSTALLATION_RU.md',
                     'DOCS/WIFI_INSTALLATION_RU.md', 'DOCS/RELEASE_NOTES_RU.md', 'DOCS/TEST_REPORT.md',
                     'DOCS/BUILD_PROVENANCE.md', 'SHA256SUMS'):
            self.assertIn(want, files)
        self.assertFalse([f for f in files if 'payload' in f or f.startswith('USB/install-reference')])
        self.assertEqual(subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=str(folder), capture_output=True).returncode, 0)
        # SHA256SUMS lists every file
        listed = {l.split('  ', 1)[1] for l in (folder / 'SHA256SUMS').read_text().splitlines()}
        self.assertEqual(listed, set(files) - {'SHA256SUMS'})
        # the three USB packages are the ones the entry point verifies; the recovery uninstall is byte-identical
        self.assertEqual((folder / 'USB/uninstall/UPD12345.BIN').read_bytes(), (folder / 'RECOVERY/uninstall/UPD12345.BIN').read_bytes())
        tr = (folder / 'DOCS/TEST_REPORT.md').read_text()
        self.assertIn('NOT run', tr)
        self.assertIn('VEHICLE VALIDATION PENDING', tr)
        prov = (folder / 'DOCS/BUILD_PROVENANCE.md').read_text()
        self.assertIn('not release grade', prov)
        self.assertIn(hashlib.sha256((folder / 'USB/install/UPD12345.BIN').read_bytes()).hexdigest(), prov)
        manifest = json.loads((folder / 'DOCS/RELEASE-MANIFEST.json').read_text())
        self.assertEqual(manifest['slot_file_count'], 38)
        self.assertFalse([f for f in manifest['slot_files'] if f['slot_file'] in ('remote.conf', 'version') and 'sha256' in f])
        # recovery text: disable is never a rollback
        rec = (folder / 'RECOVERY/RECOVERY-RU.md').read_text(encoding='utf-8')
        self.assertIn('не откат', rec)
        # the three BINs verify independently
        for rel, wf in (('USB/install', 'clean'), ('USB/update', 'update'), ('USB/uninstall', 'uninstall')):
            v = subprocess.run([sys.executable, str(repo / 'installer/verify_usb_package.py'), str(folder / rel / 'UPD12345.BIN'),
                                '--workflow', wf], capture_output=True, text=True)
            self.assertEqual(v.returncode, 0, v.stdout)

    def test_refusals_leave_nothing_behind(self):
        repo, build = self.repo()
        r = self.assemble(repo, build, '--skip-tests')                                 # --skip-tests without --allow-dirty
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('--skip-tests', r.stderr)
        (repo / 'installer' / 'new.txt').write_text('x')
        r = self.assemble(repo, build)                                                  # dirty tree without --allow-dirty
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('uncommitted', r.stderr)
        self.assertEqual(self.releases(repo), [])
        repo, build = self.repo()
        (build / 'programs' / 'nbt_knob').unlink()                                      # missing historical binary
        self.assertNotEqual(self.assemble(repo, build).returncode, 0)
        self.assertEqual(self.releases(repo), [])
        repo, build = self.repo()
        (build / 'programs' / 'libNbtAndroidAutoMain.so').write_bytes(
            fx.make_elf('dyn', ('libAppFramework.A.so', 'libCoreFramework.A.so', 'libcpp-ne.so.4', 'libc.so.3'), None, ('_ZN3bmw6ParcelC1Ei',)))
        r = self.assemble(repo, build)                                                  # ABI gate
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('ABI gate', r.stderr)
        self.assertEqual(self.releases(repo), [])

    def test_never_overwrites_or_writes_into_an_existing_release(self):
        repo, build = self.repo()
        rel = repo.parent / (repo.name + '-releases')
        # the historical releases sit next to it and must stay byte for byte as they are
        for old in ('2026.12.31', 'FINAL-118acb62'):
            (rel / old).mkdir(parents=True)
            (rel / old / 'UPD12345.BIN').write_bytes(b'historic ' + old.encode())
        before = {p.as_posix(): p.read_bytes() for p in rel.rglob('*') if p.is_file()}
        self.assertEqual(self.assemble(repo, build, '--allow-dirty', '--skip-tests').returncode, 0)
        (new,) = [n for n in self.releases(repo) if n not in ('2026.12.31', 'FINAL-118acb62')]
        again = self.assemble(repo, build, '--allow-dirty', '--skip-tests')
        self.assertNotEqual(again.returncode, 0)
        self.assertIn('never overwritten', again.stderr)
        after = {k: v for k, v in {p.as_posix(): p.read_bytes() for p in rel.rglob('*') if p.is_file()}.items() if '/' + new + '/' not in k}
        self.assertEqual(before, after)
        # a pre-existing folder with the same name is refused, including a symlink
        name = new
        shutil.rmtree(rel / name)
        (rel / name).mkdir()
        (rel / name / 'keep.txt').write_text('mine')
        self.assertNotEqual(self.assemble(repo, build, '--allow-dirty', '--skip-tests').returncode, 0)
        self.assertEqual((rel / name / 'keep.txt').read_text(), 'mine')
        self.assertEqual(list((rel / name).iterdir()), [rel / name / 'keep.txt'])

    def test_reference_loader_variant_is_a_separate_folder(self):
        repo, build = self.repo()
        ref = self.tmp / 'refloader.so'
        ref.write_bytes(fx.make_reference_sized_loader())
        r = self.assemble(repo, build, '--allow-dirty', '--skip-tests', '--reference-loader', str(ref))
        self.assertEqual(r.returncode, 0, r.stderr)
        (name,) = self.releases(repo)
        folder = repo.parent / (repo.name + '-releases') / name
        self.assertTrue((folder / 'USB/install-reference-loader/UPD12345.BIN').is_file())
        self.assertNotEqual((folder / 'USB/install-reference-loader/UPD12345.BIN').read_bytes(), (folder / 'USB/install/UPD12345.BIN').read_bytes())
        shutil.rmtree(folder.parent)
        bad = self.tmp / 'notref.so'
        bad.write_bytes(fx.make_loader())
        self.assertNotEqual(self.assemble(repo, build, '--allow-dirty', '--skip-tests', '--reference-loader', str(bad)).returncode, 0)
        self.assertEqual(self.releases(repo), [])

    def test_recovery_is_withheld_when_the_delivered_loader_does_not_honour_it(self):
        repo, build = self.repo()
        # a loader without the stick's file name: the recovery artifacts would be a promise nothing keeps
        (build / 'programs' / 'libNbtAndroidAuto.so').write_bytes(fx.make_loader().replace(b'disable_aacp.txt', b'disable_xxxx.txt'))
        r = self.assemble(repo, build, '--allow-dirty', '--skip-tests')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('disable_aacp.txt', r.stderr)
        self.assertEqual(self.releases(repo), [])

    def test_suite_runner_counts_real_unittest_output_and_refuses_failures_and_skips(self):
        import assemble_release as ar
        d = Path(tempfile.mkdtemp(prefix='nbt-suites-'))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        variants = {
            'good': 'import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): pass\nunittest.main()\n',
            'failing': 'import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): self.fail("x")\nunittest.main()\n',
            'skipping': 'import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n    @unittest.skip("no")\n    def test_b(self): pass\nunittest.main()\n',
            'erroring': 'import unittest\nclass T(unittest.TestCase):\n    def test_a(self): raise RuntimeError("x")\nunittest.main()\n',
            'empty': 'import unittest\nunittest.main()\n',
        }
        old = ar.SUITES
        try:
            for label, code in variants.items():
                (d / ('t_%s.py' % label)).write_text(code)
                ar.SUITES = [('fake %s' % label, [sys.executable, str(d / ('t_%s.py' % label))], 'unittest')]
                if label == 'good':
                    rows = ar.run_suites()
                    self.assertEqual([(r[1], r[2], r[3]) for r in rows], [(2, 0, 0)])
                else:
                    with self.assertRaises(ar.bur.ReleaseError, msg=label):
                        ar.run_suites()
        finally:
            ar.SUITES = old


if __name__ == '__main__':
    unittest.main(verbosity=1)
