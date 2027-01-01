#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""scripts/check_abi.py (the ABI gate) on minimal but valid QNX-style ELF files (usb_fixtures.make_elf), its agreement
with binutils' readelf, and its place in the release entry points (a build that fails it yields no package)."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / 'scripts'))
import check_abi as abi  # noqa: E402
import usb_fixtures as fx  # noqa: E402
import usb_inventory as inv  # noqa: E402
from test_usb_release import EntryPointFixture  # noqa: E402

MAIN_NEEDED = ('libAppFramework.A.so', 'libCoreFramework.A.so', 'libcpp-ne.so.4', 'libc.so.3')


class TestAbiGate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='nbt-abi-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.build, _, _ = fx.make_sources(self.tmp)
        self.programs = self.build / 'programs'

    def problems(self, readelf=False):
        return abi.check_programs(self.programs, readelf)[0]

    def put(self, name, data):
        (self.programs / name).write_bytes(data)

    def test_good_build_passes_and_agrees_with_readelf(self):
        self.assertEqual(self.problems(), [])
        if shutil.which('readelf'):
            self.assertEqual(self.problems(readelf=True), [])

    def test_parcel_int_is_refused_in_any_binary_but_parcel_bool_is_fine(self):
        for mangled in ('_ZN3bmw6ParcelC1Ei', '_ZN3bmw6ParcelC2Ei'):
            for name, needed, kind in (('libNbtAndroidAutoMain.so', MAIN_NEEDED, 'dyn'), ('nbt_remote', ('libc.so.3',), 'exec')):
                with self.subTest(symbol=mangled, file=name):
                    self.put(name, fx.make_elf(kind, needed, None if kind == 'dyn' else abi.INTERP, (mangled,)))
                    self.assertTrue(any('Parcel(int)' in p for p in self.problems()), self.problems())
        self.put('nbt_remote', fx.make_elf('exec', ('libc.so.3',), abi.INTERP))
        self.put('libNbtAndroidAutoMain.so', fx.make_elf('dyn', MAIN_NEEDED, None, ('_ZN3bmw6ParcelC1Eb', '_ZNK3bmw6Parcel8readIntEv')))
        self.assertEqual(self.problems(), [])

    def test_main_needs_exactly_the_four_libraries(self):
        for needed in (MAIN_NEEDED[:3], MAIN_NEEDED + ('libm.so.2',), ('libc.so.6',) + MAIN_NEEDED[:3]):
            with self.subTest(needed=needed):
                self.put('libNbtAndroidAutoMain.so', fx.make_elf('dyn', needed, None))
                self.assertTrue(any('libNbtAndroidAutoMain.so' in p for p in self.problems()))

    def test_libraries_the_head_unit_does_not_have_are_refused(self):
        for bad in ('libstdc++.so.6', 'libc.so.6', 'libpthread.so.0', 'libssl.so.1.0.0', 'libdl.so.2', 'ld-linux.so.2'):
            with self.subTest(lib=bad):
                self.put('nbt_knob', fx.make_elf('exec', ('libc.so.3', bad)))
                self.assertTrue(any('nbt_knob' in p and 'not provided' in p for p in self.problems()))

    def test_loader_must_name_no_library(self):
        self.put('libNbtAndroidAuto.so', fx.make_elf('dyn', ('libc.so.3',), None))
        self.assertTrue(any('libNbtAndroidAuto.so' in p and 'no library' in p for p in self.problems()))

    def test_wrong_machine_class_interpreter_or_type(self):
        self.put('nbt_knob', fx.make_elf('exec', ('libc.so.3',), abi.INTERP, machine=62))
        self.assertTrue(any('nbt_knob' in p and '80386' in p for p in self.problems()))
        self.put('nbt_knob', fx.make_elf('exec', ('libc.so.3',), '/lib/ld-linux.so.2'))
        self.assertTrue(any('nbt_knob' in p and 'interpreter' in p for p in self.problems()))
        self.put('nbt_knob', fx.make_elf('exec', ('libc.so.3',), None))
        self.assertTrue(any('nbt_knob' in p and 'interpreter' in p for p in self.problems()))
        good = fx.make_elf('exec', ('libc.so.3',), abi.INTERP)
        self.put('nbt_knob', bytes(good[:4]) + b'\x02' + good[5:])                     # ELFCLASS64
        self.assertTrue(any('nbt_knob' in p for p in self.problems()))
        self.put('nbt_knob', good[:70])                                              # truncated
        self.assertTrue(any('nbt_knob' in p for p in self.problems()))

    def test_every_mandatory_binary_must_be_an_elf_file(self):
        for name in inv.MANDATORY_SLOT_BINARIES:
            if inv.SLOT_FILES[name][1] != 'programs':
                continue
            with self.subTest(file=name):
                good = (self.programs / name).read_bytes()
                self.put(name, b'#!/bin/sh\necho not a binary\n')
                self.assertTrue(any(name in p for p in self.problems()), self.problems())
                (self.programs / name).unlink()
                self.assertTrue(any(name in p for p in self.problems()))
                self.put(name, good)
        self.assertEqual(self.problems(), [])

    def test_cli_exit_codes(self):
        cmd = [sys.executable, str(HERE.parent / 'scripts' / 'check_abi.py'), '--built', str(self.build)]
        self.assertEqual(subprocess.run(cmd + ['--quiet'], capture_output=True).returncode, 0)
        self.put('libNbtAndroidAutoMain.so', fx.make_elf('dyn', MAIN_NEEDED, None, ('_ZN3bmw6ParcelC1Ei',)))
        r = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn('ABI FAIL', r.stdout)
        self.assertNotEqual(subprocess.run(cmd[:-1] + [str(self.tmp / 'nowhere')], capture_output=True).returncode, 0)

    @unittest.skipUnless(shutil.which('readelf'), 'binutils readelf is not installed here (the gate itself does not need it)')
    def test_readelf_sees_what_the_gate_sees(self):
        for data in (fx.make_elf('dyn', MAIN_NEEDED, None, ('_ZN3bmw6ParcelC1Ei',)), fx.make_elf('exec', ('libm.so.2', 'libc.so.3'))):
            p = self.tmp / 'x.elf'
            p.write_bytes(data)
            e = abi.parse(data)
            self.assertEqual(abi.readelf_view(p), (e['needed'], e['interp'], abi.parcel_int(e['undef'])))


class TestAbiGateInReleaseFlow(EntryPointFixture, unittest.TestCase):
    def test_usb_and_wifi_builders_refuse_a_build_that_fails_the_gate(self):
        for label, name, data in (
                ('Parcel(int)', 'libNbtAndroidAutoMain.so', fx.make_elf('dyn', MAIN_NEEDED, None, ('_ZN3bmw6ParcelC1Ei',))),
                ('glibc interpreter', 'nbt_knob', fx.make_elf('exec', ('libc.so.3',), '/lib/ld-linux.so.2')),
                ('glibc library', 'native_service', fx.make_elf('exec', ('libc.so.6',))),
                ('not an ELF', 'nbt_remote', b'#!/bin/sh\n')):
            for script, extra in (('build_usb_release.py', []), ('build_wifi_package.py', [])):
                with self.subTest(case=label, script=script):
                    repo, build = self.repo()
                    (build / 'programs' / name).write_bytes(data)
                    r = subprocess.run([sys.executable, str(repo / 'scripts' / script), '--built', str(build),
                                        '--out', str(self.outdir(repo)), *extra], cwd=str(repo), capture_output=True, text=True)
                    self.assertNotEqual(r.returncode, 0, r.stdout)
                    self.assertIn('ABI gate', r.stderr)
                    self.assertFalse(self.outdir(repo).exists() and list(self.outdir(repo).iterdir()))


if __name__ == '__main__':
    unittest.main(verbosity=1)
