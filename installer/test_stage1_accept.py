#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Stage 1 P0 acceptance tests on the PACKAGED release (independent of the build scripts' own gates).

    python3 -I installer/test_stage1_accept.py            # uses the newest build/usb-release/<version>/
    NBT_STAGE1_RELEASE=<dir with clean-install/ update/ uninstall/> python3 -I installer/test_stage1_accept.py

It drives the finished UPD12345.BIN files through the head-unit stand-in (usb_fixtures: the SWIP extractor model + the
production boot service compiled for the host). It never touches a car. The RC4 reference
(.autonomous/reference/UPD12345_RC4.BIN) is only READ (tarfile, in memory / into a new empty temp dir), never executed.
Expected to FAIL on a package built before the release inventory (release.inv) existed: that is the point."""
import hashlib
import os
import re
import sys
import tarfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import usb_fixtures as fx  # noqa: E402
import usb_inventory as inv  # noqa: E402

RC4 = REPO / '.autonomous/reference/UPD12345_RC4.BIN'
RC4_SHA = '7fcd924d3a61cdb6749d9a1e35c5ba50a79807bd535afbe345518e7baca0c5a0'
PREFIX = '%s/%s/' % (inv.SWIP_PREFIX, inv.SWIP_IDENT)
RT = inv.RT_DIR
SLOT_B = RT + '/slot-b'
STAGED_SLOT = inv.UPDATE_DIR + '/slot'


def release_dir():
    env = os.environ.get('NBT_STAGE1_RELEASE')
    if env:
        return Path(env)
    base = REPO / 'build/usb-release'
    cands = sorted((p for p in base.glob('*') if (p / 'update/UPD12345.BIN').is_file()), key=lambda p: p.stat().st_mtime)
    return cands[-1] if cands else None


def entries(path):
    """{name below the SWIP prefix: (mode, bytes)} of every regular entry."""
    out = {}
    with tarfile.open(path) as t:
        for m in t.getmembers():
            if m.isreg() and m.name.startswith(PREFIX):
                out[m.name[len(PREFIX):]] = (m.mode & 0o7777, t.extractfile(m).read())
    return out


def slot_names(ent):
    pre = 'opt/hmi/data/rw/NbtAndroidAutoUpdate/slot/'
    return {n[len(pre):]: v for n, v in ent.items() if n.startswith(pre)}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rel = release_dir()
        if cls.rel is None:
            raise unittest.SkipTest('no build/usb-release/<version>/ (build with scripts/build_usb_release.py --allow-dirty)')
        cls.clean = cls.rel / 'clean-install/UPD12345.BIN'
        cls.update = cls.rel / 'update/UPD12345.BIN'
        cls.uninst = cls.rel / 'uninstall/UPD12345.BIN'
        cls.svc = fx.Service()

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, 'svc', None):
            cls.svc.cleanup()

    def car(self, existing=True):
        car = self.svc.car()
        if existing:
            car.install_v174()
        return car

    def protected(self, car):
        return {'a': car.snapshot(RT + '/slot-a'), 'sys': car.snapshot('/var/opt/sys'),
                'loader': car.snapshot(inv.PLUGIN_DIR), 'slot': car.read(RT + '/slot') if car.exists(RT + '/slot') else None}

    def assertRefused(self, car, before, code, msg=''):
        self.assertNotIn(code, (1, 2), 'service accepted a bad package: ' + msg)
        self.assertFalse(car.exists(SLOT_B), 'slot B was created: ' + msg)
        self.assertEqual(self.protected(car), before, 'slot A / sys / loader / slot file changed: ' + msg)


class PackageContent(Base):
    def test_every_package_has_a_valid_inventory_of_the_38_files(self):
        for p in (self.clean, self.update):
            ent = entries(p)
            slot = slot_names(ent)
            self.assertIn('release.inv', slot, '%s carries no release.inv (stale build or SA1 inventory missing)' % p.name)
            self.assertEqual(set(slot) - {'release.inv'}, set(inv.SLOT_FILES), 'slot file set differs from usb_inventory')
            text = slot['release.inv'][1].decode('ascii')
            lines = text.splitlines()
            self.assertEqual(lines[0], inv.INVENTORY_FORMAT)
            body, last = text.rsplit('inv-sha256 ', 1)
            self.assertEqual(last.strip(), hashlib.sha256(body.encode('ascii')).hexdigest(), 'inventory digest')
            listed = {}
            for ln in lines[2:-1]:
                kind, name, size, sha, x = ln.split(' ')
                self.assertEqual(kind, 'file')
                listed[name] = (int(size), sha, x)
            self.assertEqual(set(listed), set(inv.SLOT_FILES), 'inventory must list all 38 files')
            self.assertEqual(lines[1], 'version ' + slot['version'][1].decode().strip())
            for name, (size, sha, x) in listed.items():
                mode, data = slot[name]
                self.assertEqual((size, sha), (len(data), hashlib.sha256(data).hexdigest()), name)
                self.assertEqual(x, 'x' if mode & 0o111 else 'n', name)
                self.assertGreater(len(data), 0, name)

    def test_no_forbidden_paths_and_uninstall_has_no_slot_a(self):
        for p in (self.clean, self.update, self.uninst):
            for name in entries(p):
                self.assertFalse(name.startswith(inv.FORBIDDEN_PREFIXES), name)
                self.assertFalse(any(s in name for s in inv.FORBIDDEN_SUBSTRINGS), name)

    def test_rc4_reference_layout_read_only(self):
        if not RC4.is_file():
            self.skipTest('RC4 reference not present')
        self.assertEqual(hashlib.sha256(RC4.read_bytes()).hexdigest(), RC4_SHA)
        rc4 = slot_names(entries(RC4))
        new = slot_names(entries(self.update))
        self.assertTrue(set(inv.HISTORICAL_MISSING) <= set(rc4), 'the five binaries are in the RC4 archive')
        self.assertTrue(set(rc4) <= set(new), 'every RC4 slot file is still delivered: %s' % sorted(set(rc4) - set(new)))
        self.assertIn('release.inv', set(new) - set(rc4), 'the new package adds the inventory RC4 lacks')


class Installs(Base):
    def test_clean_install_on_a_stock_unit(self):
        car = self.car(existing=False)
        car.write(inv.PLUGIN_DIR + '/libNbtAndroidAuto.so', b'stock-boot-service-loader', 0o755)   # a loader with the service
        fx.extract_swip(self.clean, car)
        self.assertEqual(self.svc.run(), 1)
        for n in inv.SLOT_FILES:
            self.assertTrue(car.exists('%s/%s' % (SLOT_B, n)) and car.path('%s/%s' % (SLOT_B, n)).stat().st_size > 0, n)
        self.assertTrue(car.exists(SLOT_B + '/release.inv'))
        self.assertEqual(car.read(RT + '/slot'), b'b\n')
        self.assertFalse(car.exists(inv.UPDATE_DIR))
        self.assertFalse(car.exists(RT + '/slot-a') or car.exists('/var/opt/sys'))

    def test_update_on_existing_installation_leaves_slot_a_and_sys_alone(self):
        car = self.car()
        before = self.protected(car)
        del before['slot']
        fx.extract_swip(self.update, car)
        self.assertEqual(self.svc.run(), 1)
        self.assertEqual(car.snapshot(RT + '/slot-a'), before['a'])
        self.assertEqual(car.snapshot('/var/opt/sys'), before['sys'])
        self.assertEqual(car.snapshot(inv.PLUGIN_DIR), before['loader'], 'update must not replace loader/manifest')
        ent = slot_names(entries(self.update))
        for n, (mode, data) in ent.items():
            self.assertEqual(car.read('%s/%s' % (SLOT_B, n)), data, n)
        # the stick is still in at the next start: the same release again must not damage slot B
        b1 = car.snapshot(SLOT_B)
        fx.extract_swip(self.update, car)
        self.assertNotEqual(self.svc.run(), -1)
        self.assertEqual(car.snapshot(SLOT_B), b1)
        self.assertEqual(car.snapshot(RT + '/slot-a'), before['a'])

    def test_uninstall_leaves_slot_a_and_sys_intact(self):
        car = self.car()
        fx.extract_swip(self.update, car)
        self.assertEqual(self.svc.run(), 1)
        car.write(RT + '/slot', b'a\n')
        before = self.protected(car)
        del before['slot']
        fx.extract_swip(self.uninst, car)
        self.assertEqual(self.svc.run(), 2)
        self.assertEqual(car.snapshot(RT + '/slot-a'), before['a'], 'uninstall changed slot A')
        self.assertEqual(car.snapshot('/var/opt/sys'), before['sys'])
        self.assertFalse(car.exists(SLOT_B))


class FailureInjection(Base):
    """A damaged or partial extraction (models: failed write that did not abort, cut transfer, short write) is never
    applied: no slot B, slot A / sys / loader / slot file byte-identical."""

    def run_case(self, pkg, msg, **kw):
        car = self.car()
        before = self.protected(car)
        fx.extract_swip(pkg, car, **kw)
        code = self.svc.run()
        self.assertRefused(car, before, code, msg)

    def test_each_staged_file_missing_truncated_zero(self):
        for name in sorted(inv.SLOT_FILES) + ['release.inv']:
            for how in ('skip', 'truncate', 'zero'):
                with self.subTest(file=name, how=how):
                    self.run_case(self.update, '%s %s' % (how, name), **{how: ('slot/' + name,)})

    def test_each_staged_file_one_flipped_byte(self):
        for name in sorted(inv.SLOT_FILES) + ['release.inv']:
            with self.subTest(file=name):
                car = self.car()
                before = self.protected(car)
                fx.extract_swip(self.update, car)
                p = car.path(STAGED_SLOT + '/' + name)
                if not p.exists():
                    continue      # release.inv absent: reported by test_every_package_has_a_valid_inventory
                data = bytearray(p.read_bytes())
                data[len(data) // 2] ^= 1
                p.write_bytes(bytes(data))
                self.assertRefused(car, before, self.svc.run(), 'flipped ' + name)

    def test_interrupted_extraction_at_every_entry(self):
        total = len(entries(self.update))
        for n in range(0, total):        # the extractor stopped after n entries (request is written last in the tar)
            with self.subTest(entries_written=n):
                self.run_case(self.update, 'stop after %d' % n, stop_after=n)

    def test_five_historical_binaries_absent(self):
        for name in inv.HISTORICAL_MISSING:
            with self.subTest(file=name):
                self.run_case(self.update, 'skip ' + name, skip=('slot/' + name,))
        self.run_case(self.update, 'all five absent', skip=tuple('slot/' + n for n in inv.HISTORICAL_MISSING))

    def test_files_of_two_releases_mixed(self):
        for name in sorted(inv.SLOT_FILES):
            with self.subTest(file=name):
                car = self.car()
                before = self.protected(car)
                fx.extract_swip(self.update, car)
                p = car.path(STAGED_SLOT + '/' + name)
                if name == 'version':
                    p.write_bytes(b'2099.01.01-OTHER-deadbeef+CLEAN\n')
                else:
                    p.write_bytes(p.read_bytes()[:-1] + bytes([p.read_bytes()[-1] ^ 0x5a]))   # same size, other release
                self.assertRefused(car, before, self.svc.run(), 'mixture ' + name)

    def rc4_case(self, msg, **kw):
        """RC4's tar writes the (historical) loader + manifest DIRECTLY below Plugins/ as well as staging them (see
        docs/STAGE1_RC4_COMPARISON.md): the loader on the car legitimately changes, so it is excluded from the
        before/after comparison. What the SERVICE must do with RC4's staged slot (no release.inv): refuse it."""
        if not RC4.is_file():
            self.skipTest('RC4 reference not present')
        car = self.car()
        before = self.protected(car)
        before.pop('loader')
        fx.extract_swip(RC4, car, **kw)
        loader = car.read(inv.PLUGIN_DIR + '/libNbtAndroidAuto.so')
        self.assertEqual(len(loader), 13261, 'RC4 writes its 13261-byte historical loader directly')
        code = self.svc.run()
        now = self.protected(car)
        now.pop('loader')
        self.assertNotIn(code, (1, 2), msg)
        self.assertFalse(car.exists(SLOT_B), 'slot B created from the RC4 layout: ' + msg)
        self.assertEqual(now, before, msg)

    def test_rc4_slot_without_inventory_is_refused(self):
        self.rc4_case('RC4 staged slot (no release.inv)')

    def test_rc4_slot_without_the_five_binaries_is_refused(self):
        self.rc4_case('RC4 staged slot lacking the five binaries',
                      skip=tuple('slot/' + n for n in inv.HISTORICAL_MISSING))


class DisableStick(unittest.TestCase):
    def test_disable_stick_wins_over_a_pending_request(self):
        """Static order check on the loader (the QNX loader cannot run on the host): the stick is looked at BEFORE
        aa_service_process() and the stick branch returns without calling it, so a pending request stays pending and
        nothing is applied. (Subagent 1 decides the documented behaviour; this test pins the chosen one.)"""
        src = (REPO / 'src/idrive/aa_loader.c').read_text()
        m = re.search(r'static void \*create\(.*?\n\}', src, re.S)
        self.assertIsNotNone(m)
        body = m.group(0)
        stick = body.find('STICK')
        svc = body.find('aa_service_process()')
        self.assertTrue(0 <= stick < svc, 'disable stick must be checked before the boot service runs')
        between = body[stick:svc]
        self.assertRegex(between, r'return 0;', 'stick branch must return before the service')


if __name__ == '__main__':
    unittest.main(verbosity=1)
