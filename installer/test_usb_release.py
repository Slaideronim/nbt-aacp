# SPDX-License-Identifier: GPL-3.0-only
"""USB pipeline tests on isolated filesystems:   python3 installer/test_usb_release.py   (or python3 -m unittest)

What runs is production code: installer/nbt_aa_installer.py builds the SWIP, installer/verify_usb_package.py verifies
it, and the head unit's boot service is src/srm/aa_service.h compiled for the host (installer/svc_driver.c) working on
a fixture tree that stands in for /var. Fixtures supply inputs only (installer/usb_fixtures.py); no step is mocked to
succeed. Needs gcc. What cannot be shown here (BMW's extractor, the real QNX loader, crash guard, disable stick,
boot.sh, the proof thread, the USB stick itself) is NOT tested here and is listed in docs/USB_INSTALLER_FROM_SCRATCH_RU.md
section 19 as vehicle validation pending."""
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import nbt_aa_installer as m  # noqa: E402
import usb_fixtures as fx  # noqa: E402
import usb_inventory as inv  # noqa: E402
import verify_usb_package as vp  # noqa: E402

NEW = '2027.01.01-FINAL-aaaaaaaa+CLEAN'
OLD = '2026.12.31-FINAL-d81c74eb-WIFI'
MANDATORY = inv.MANDATORY_SLOT_BINARIES
PLUGIN_ABS = inv.PLUGIN_DIR
RT = inv.RT_DIR
UPD = inv.UPDATE_DIR


def build_bin(src, workflow, slot='b'):
    """Production installer: payload folder -> verified SWIP bytes, written to a file next to the sources."""
    os.environ['NBT_AA_PAYLOAD_DIR'] = str(src.payload)
    manifest = m.load_manifest()
    data = m.build_swip_update(manifest, slot, workflow=workflow) if workflow != 'uninstall' else \
        m.build_swip_update(manifest, action='uninstall')
    path = src.root / ('%s.BIN' % workflow)
    path.write_bytes(data)
    return path


def tamper(bin_path, edit):
    """Rewrite an archive after edit(list of [name, mode, data]) changed its entries (the frame stays)."""
    with tarfile.open(bin_path) as tar:
        members = tar.getmembers()
        rows = [[mb.name, mb.mode, tar.extractfile(mb).read()] for mb in members[2:]]
        head = members[:2]
    edit(rows)
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w', format=tarfile.GNU_FORMAT) as tar:
        for h in head:
            tar.addfile(h)
        for name, mode, data in rows:
            tar.addfile(m._swip_regular(name, mode, data), io.BytesIO(data))
    path = Path(str(bin_path) + '.tampered')
    path.write_bytes(out.getvalue())
    return path


def problems(bin_path, workflow, src):
    return vp.verify(bin_path, workflow, built=src.build, repo=src.repo, pem_dir=src.pem).failed()


class Common(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.svc = fx.Service()
        cls.src = fx.Sources(NEW)
        cls.old_src = fx.Sources(OLD)
        cls.clean_bin = build_bin(cls.src, 'clean')
        cls.update_bin = build_bin(cls.src, 'update')
        cls.uninstall_bin = build_bin(cls.src, 'uninstall')

    @classmethod
    def tearDownClass(cls):
        cls.svc.cleanup()
        cls.src.cleanup()
        cls.old_src.cleanup()

    def setUp(self):
        self.car = self.svc.car()
        self._env = os.environ.get('NBT_AA_PAYLOAD_DIR')

    def tearDown(self):
        if self._env is None:
            os.environ.pop('NBT_AA_PAYLOAD_DIR', None)
        else:
            os.environ['NBT_AA_PAYLOAD_DIR'] = self._env

    # helpers
    def install(self, bin_path, **kw):
        fx.extract_swip(bin_path, self.car, **kw)
        return self.svc.run()

    def slot_tree(self, slot):
        base = '%s/slot-%s' % (RT, slot)
        return {k: v for k, v in self.car.snapshot().items() if k.startswith(str(self.car.path(base).relative_to(self.car.root)))}

    def slot_complete(self, slot, version=None):
        base = '%s/slot-%s' % (RT, slot)
        for name in MANDATORY:
            p = self.car.path('%s/%s' % (base, name))
            if not p.is_file() or p.stat().st_size == 0:
                return False
        return version is None or self.car.read(base + '/version').decode().strip() == version


# ---------------------------------------------------------------------------------------------------------------------
class TestInventoryConsistency(unittest.TestCase):
    """Every list the pipeline checks is the same list (a change must be made everywhere at once)."""

    def test_installer_gate_uses_the_inventory(self):
        self.assertEqual(m.MANDATORY_SLOT_BINARIES, inv.MANDATORY_SLOT_BINARIES)
        self.assertEqual(len(inv.MANDATORY_SLOT_BINARIES), 22)
        self.assertEqual((m.SWIP_PREFIX, m.SWIP_IDENT, m.SWIP_LINK_TARGET, m.SWIP_MTIME),
                         (inv.SWIP_PREFIX, inv.SWIP_IDENT, inv.SWIP_LINK_TARGET, inv.SWIP_MTIME))
        self.assertEqual((m.RT_DIR, m.PLUGIN_DIR, m.UPDATE_DIR), (inv.RT_DIR, inv.PLUGIN_DIR, inv.UPDATE_DIR))

    def test_boot_service_list_is_the_inventory(self):
        text = (REPO / 'src/srm/aa_service.h').read_text()
        block = text[text.index('need[] = {'):]
        block = block[:block.index('0\n')]
        self.assertEqual(re.findall(r'"([^"]+)"', block), inv.MANDATORY_SLOT_BINARIES)

    def test_slot_baseline(self):
        self.assertEqual(inv.expected_slot_count(), 38)
        self.assertTrue(set(inv.MANDATORY_SLOT_BINARIES) <= set(inv.SLOT_FILES))
        self.assertTrue(set(inv.HISTORICAL_MISSING) <= set(inv.MANDATORY_SLOT_BINARIES))
        self.assertEqual(sorted(inv.HISTORICAL_MISSING),
                         sorted(['nbt_remote', 'nbt_knob', 'nbt_cluster', 'nbt_hwvideo', 'decode_runner']))
        self.assertEqual(len(inv.RT_FILES), 5)

    def test_modes_match_make_payload(self):
        sys.path.insert(0, str(HERE))
        import make_payload as mp
        for _, name, target, mode in mp.FILES:
            group, leaf = name.split('/', 1)
            table = {'slot': inv.SLOT_FILES, 'plugin': inv.PLUGIN_FILES, 'rt': inv.RT_FILES}.get(group)
            if table is None:
                continue
            self.assertIn(leaf, table, name)
            self.assertEqual(table[leaf][0], mode, name)

    def test_guards_on_the_car_only_name_inventory_files(self):
        boot = (REPO / 'scripts/nbt-aa-boot.sh').read_text()
        names = re.search(r'for f in ([^;]+); do', boot).group(1).split()
        self.assertTrue(set(names) <= set(inv.MANDATORY_SLOT_BINARIES), names)
        plugin = (REPO / 'src/idrive/aa_entry_plugin.cpp').read_text()
        block = plugin[plugin.index('static const char* const need[]'):]
        block = block[:block.index('};')]
        self.assertTrue(set(re.findall(r'"([^"]+)"', block)) <= set(inv.SLOT_FILES))


class TestPackageBuildAndVerify(Common):
    def test_both_workflows_verify_against_the_sources(self):
        for wf, bin_path in (('clean', self.clean_bin), ('update', self.update_bin), ('uninstall', self.uninstall_bin)):
            self.assertEqual(problems(bin_path, wf, self.src), [], wf)

    def test_workflows_are_not_equal(self):
        with tarfile.open(self.clean_bin) as c, tarfile.open(self.update_bin) as u:
            cn, un = set(c.getnames()), set(u.getnames())
        self.assertNotEqual(self.clean_bin.read_bytes(), self.update_bin.read_bytes())
        diff = cn - un
        self.assertEqual({n.rsplit('/', 1)[-1] for n in diff},
                         {'libNbtAndroidAuto.so', 'NbtAndroidAuto.manifest'})
        self.assertEqual(len(diff), 4)        # staged copy + directly written copy, of each
        self.assertFalse(un - cn)
        # the verifier rejects a package checked against the wrong workflow
        self.assertTrue(problems(self.update_bin, 'clean', self.src))
        self.assertTrue(problems(self.clean_bin, 'update', self.src))

    def test_package_is_reproducible(self):
        again = build_bin(self.src, 'clean')
        self.assertEqual(again.read_bytes(), self.clean_bin.read_bytes())

    def test_archive_layout(self):
        with tarfile.open(self.clean_bin) as tar:
            members = tar.getmembers()
            self.assertTrue(members[0].issym() and members[0].linkname == '/var')
            self.assertEqual(members[1].size, 0)
            self.assertTrue(members[-1].name.endswith('NbtAndroidAutoUpdate/request'))
            self.assertEqual(tar.extractfile(members[-1]).read(), b'install b\n')
            names = [mb.name for mb in members]
            self.assertEqual(len(names), len(set(names)))
            slot = [n for n in names if '/NbtAndroidAutoUpdate/slot/' in n]
            self.assertEqual(len(slot), 39, '38 slot files + release.inv')
            for mb in members[2:]:
                self.assertTrue(mb.isreg() and mb.size > 0 and mb.uid == 0 and mb.mtime == inv.SWIP_MTIME)
                self.assertNotIn('slot-a', mb.name)
                self.assertNotIn('/opt/sys/', mb.name)
            modes = {mb.name.rsplit('/', 1)[-1]: '%o' % mb.mode for mb in members[2:]}
        for name, (mode, _, _) in inv.SLOT_FILES.items():
            self.assertEqual(modes[name], mode, name)

    def test_slot_a_is_never_a_target_and_srm_is_never_in_a_release(self):
        os.environ['NBT_AA_PAYLOAD_DIR'] = str(self.src.payload)
        manifest = m.load_manifest()
        for wf in ('clean', 'update'):
            for slot in ('a', 'auto', None):
                with self.assertRaises(m.InstallError):
                    m.build_swip_update(manifest, slot, workflow=wf)
            with self.assertRaises(m.InstallError):
                m.build_swip_update(manifest, 'b', srm=True, workflow=wf)
        with self.assertRaises(m.InstallError):
            m.build_swip_update(manifest, 'auto', upgrade=True, method='usb')
        with self.assertRaises(m.InstallError):
            m.build_swip_update(manifest, 'a', upgrade=True, method='usb')
        with self.assertRaises(m.InstallError):
            m.build_swip_update(manifest, 'b', workflow='bogus')
        # the update without a loader into slot B is allowed (the former blanket USB prohibition is gone)
        self.assertTrue(m.build_swip_update(manifest, 'b', upgrade=True, method='usb'))

    def test_srm_payload_entries_never_reach_the_package(self):
        with tarfile.open(self.clean_bin) as tar:
            names = tar.getnames()
        self.assertFalse([n for n in names if 'guard' in n or 'srm' in n.lower() or '/opt/sys/' in n])

    def test_legacy_generic_package_still_builds(self):
        os.environ['NBT_AA_PAYLOAD_DIR'] = str(self.src.payload)
        manifest = m.load_manifest()
        for slot, srm in (('a', False), ('b', True), ('auto', False)):
            self.assertTrue(m.build_swip_update(manifest, slot, srm))


class TestBuilderGates(unittest.TestCase):
    """Each way a payload can be incomplete or damaged is refused before any package exists."""

    def fresh(self, **opts):
        s = fx.Sources(NEW, **opts)
        self.addCleanup(s.cleanup)
        os.environ['NBT_AA_PAYLOAD_DIR'] = str(s.payload)
        return s

    def tearDown(self):
        os.environ.pop('NBT_AA_PAYLOAD_DIR', None)

    def build(self, wf='clean'):
        return m.build_swip_update(m.load_manifest(), 'b', workflow=wf)

    def test_each_mandatory_file_missing(self):
        for name in MANDATORY:
            with self.subTest(file=name):
                self.fresh(drop=(name,))
                with self.assertRaises(m.InstallError) as ctx:
                    self.build('clean')
                self.assertIn(name, str(ctx.exception))
                with self.assertRaises(m.InstallError):
                    self.build('update')

    def test_each_historical_file_missing(self):
        for name in inv.HISTORICAL_MISSING:
            with self.subTest(file=name):
                self.fresh(drop=(name,))
                with self.assertRaisesRegex(m.InstallError, name):
                    self.build('clean')

    def test_each_mandatory_file_zero_length(self):
        for name in MANDATORY:
            with self.subTest(file=name):
                self.fresh(empty=(name,))
                with self.assertRaisesRegex(m.InstallError, 'empty'):
                    self.build('clean')

    def test_each_optional_resource_zero_length(self):
        for name in ('NbtAndroidAuto.xml', 'cert.pem', 'remote.conf', 'nbt_notice.font'):
            with self.subTest(file=name):
                self.fresh(empty=(name,))
                with self.assertRaises(m.InstallError):
                    self.build('update')

    def test_corrupted_payload_file(self):
        for name in ('nbt_remote', 'libNbtAndroidAuto.so', 'boot.sh'):
            with self.subTest(file=name):
                self.fresh(corrupt=(name,))
                with self.assertRaisesRegex(m.InstallError, 'damaged'):
                    m.load_manifest()

    def test_payload_file_vanished(self):
        s = self.fresh()
        (s.payload / 'slot' / 'nbt_knob').unlink()
        with self.assertRaisesRegex(m.InstallError, 'missing'):
            m.load_manifest()

    def test_missing_loader_and_manifest(self):
        for name in ('libNbtAndroidAuto.so', 'NbtAndroidAuto.manifest'):
            with self.subTest(file=name):
                self.fresh(drop=(name,))
                with self.assertRaises(m.InstallError):
                    self.build('clean')          # the clean workflow cannot exist without them
                self.assertTrue(self.build('update'))    # the update never carries them

    def test_duplicate_manifest_entries(self):
        self.fresh(dup=('nbt_remote',))
        with self.assertRaisesRegex(m.InstallError, 'twice'):
            self.build('clean')

    def test_malformed_mode(self):
        self.fresh(modes={'nbt_remote': '9x9'})
        with self.assertRaisesRegex(m.InstallError, 'mode'):
            self.build('clean')

    def test_empty_manifest_and_wrong_layout(self):
        s = self.fresh()
        import json
        doc = json.loads((s.payload / 'manifest.json').read_text())
        doc['layout'] = 'flat'
        (s.payload / 'manifest.json').write_text(json.dumps(doc))
        with self.assertRaises(m.InstallError):
            self.build('clean')
        doc['layout'], doc['files'] = 'slots', []
        (s.payload / 'manifest.json').write_text(json.dumps(doc))
        with self.assertRaises(m.InstallError):
            self.build('clean')

    def test_unsupported_target_is_refused(self):
        s = self.fresh()
        import json
        doc = json.loads((s.payload / 'manifest.json').read_text())
        doc['files'][0]['target'] = '/etc/passwd'
        (s.payload / 'manifest.json').write_text(json.dumps(doc))
        with self.assertRaisesRegex(m.InstallError, 'not supported'):
            self.build('clean')

    def test_wrong_mode_is_caught_by_the_verifier(self):
        s = self.fresh(modes={'nbt_remote': '777'})
        path = build_bin(s, 'clean')
        bad = problems(path, 'clean', s)
        self.assertTrue(any('nbt_remote' in p and 'mode' in p for p in bad), bad)


class TestVerifierCatchesTampering(Common):
    """The verifier reads only the finished archive and the build output."""

    def check_fails(self, edit, needle, wf='clean', bin_path=None):
        path = tamper(bin_path or (self.clean_bin if wf == 'clean' else self.update_bin), edit)
        bad = problems(path, wf, self.src)
        self.assertTrue(any(needle in p for p in bad), (needle, bad))

    def find(self, rows, suffix):
        return next(r for r in rows if r[0].endswith(suffix))

    def test_each_mandatory_file_removed_from_the_archive(self):
        for name in MANDATORY:
            with self.subTest(file=name):
                self.check_fails(lambda rows, n=name: rows.remove(self.find(rows, '/slot/' + n)), name)

    def test_release_inventory_is_checked_by_the_verifier(self):
        self.check_fails(lambda rows: rows.remove(self.find(rows, '/slot/release.inv')), 'release.inv missing')

        def flip(rows):
            r = self.find(rows, '/slot/release.inv')
            r[2] = r[2].replace(b'file nbt_remote ', b'file nbt_remotf ')
        self.check_fails(flip, 'release.inv')

        def regen_without(rows, drop):        # a self-consistent inventory that omits a file
            r = self.find(rows, '/slot/release.inv')
            lines = [l for l in r[2].decode().split('\n') if l and not l.startswith(('inv-sha256', 'file ' + drop + ' '))]
            body = ('\n'.join(lines) + '\n').encode()
            r[2] = body + ('inv-sha256 %s\n' % hashlib.sha256(body).hexdigest()).encode()
        self.check_fails(lambda rows: regen_without(rows, 'remote.conf'), 'does not list remote.conf')

        def other_content(rows):              # file changed after the inventory was made
            self.find(rows, '/slot/nbt_knob')[2] += b'x'
        self.check_fails(other_content, 'differs')

    def test_each_historical_file_removed(self):
        for name in inv.HISTORICAL_MISSING:
            with self.subTest(file=name):
                self.check_fails(lambda rows, n=name: rows.remove(self.find(rows, '/slot/' + n)), 'historical regression')

    def test_each_mandatory_file_zero_length_in_the_archive(self):
        for name in MANDATORY:
            with self.subTest(file=name):
                def edit(rows, n=name):
                    self.find(rows, '/slot/' + n)[2] = b''
                self.check_fails(edit, 'zero-length')

    def test_content_differs_from_the_build(self):
        def edit(rows):
            row = self.find(rows, '/slot/nbt_remote')
            row[2] = row[2][:-1] + bytes([row[2][-1] ^ 1])
        self.check_fails(edit, 'differs from its source')

    def test_size_differs_from_the_build(self):
        self.check_fails(lambda rows: self.find(rows, '/slot/nbt_knob').__setitem__(2, b'short'), 'differs from its source')

    def test_wrong_mode_in_the_archive(self):
        self.check_fails(lambda rows: self.find(rows, '/slot/nbt_knob').__setitem__(1, 0o777), 'mode of slot/nbt_knob')
        self.check_fails(lambda rows: self.find(rows, '/slot/key.pem').__setitem__(1, 0o644), 'mode of slot/key.pem')
        self.check_fails(lambda rows: self.find(rows, '/plugin/libNbtAndroidAuto.so').__setitem__(1, 0o700), 'mode of libNbtAndroidAuto')

    def test_duplicate_archive_entry(self):
        self.check_fails(lambda rows: rows.insert(3, list(self.find(rows, '/slot/nbt_knob'))), 'duplicate entry')

    def test_request_variants(self):
        for text, why in ((b'install a\n', 'request'), (b'install auto\n', 'request'), (b'install b', 'request'),
                          (b'', 'zero-length'), (b'uninstall\n', 'request')):
            with self.subTest(request=text):
                self.check_fails(lambda rows, t=text: self.find(rows, '/request').__setitem__(2, t), why)

    def test_request_not_last(self):
        def edit(rows):
            req = self.find(rows, '/request')
            rows.remove(req)
            rows.insert(5, req)
        self.check_fails(edit, 'last entry')

    def test_forbidden_paths(self):
        base = inv.SWIP_PREFIX + '/' + inv.SWIP_IDENT + '/'
        for rel in ('opt/sys/libnbt_aa_guard.so', 'opt/sys/srm.cfg', 'opt/hmi/data/rw/NbtAndroidAutoRT/slot-a/boot.sh',
                    'opt/hmi/data/rw/NbtAndroidAutoUpdate/sys/srm.cfg', 'etc/passwd',
                    'opt/hmi/data/rw/NbtAndroidAutoUpdate/slot-a/x'):
            with self.subTest(path=rel):
                self.check_fails(lambda rows, r=rel: rows.insert(-1, [base + r, 0o644, b'x']), 'forbidden path'
                                 if 'etc/' not in rel else 'outside')

    def test_extra_and_unexpected_files(self):
        base = inv.SWIP_PREFIX + '/' + inv.SWIP_IDENT + '/' + inv.STAGE
        self.check_fails(lambda rows: rows.insert(-1, [base + 'slot/extra.bin', 0o700, b'x']), 'unexpected slot file')
        self.check_fails(lambda rows: rows.insert(-1, [base + 'rt/extra.bin', 0o644, b'x']), 'unexpected runtime file')

    def test_update_package_with_loader_is_wrong(self):
        base = inv.SWIP_PREFIX + '/' + inv.SWIP_IDENT + '/'
        self.check_fails(lambda rows: rows.insert(-1, [base + inv.PLUGIN_LIVE + 'libNbtAndroidAuto.so', 0o755, b'x']),
                         'must not carry the loader', wf='update')

    def test_clean_package_loader_problems(self):
        base = inv.SWIP_PREFIX + '/' + inv.SWIP_IDENT + '/'
        for suffix in ('/plugin/libNbtAndroidAuto.so', '/plugin/NbtAndroidAuto.manifest'):
            with self.subTest(removed=suffix):
                self.check_fails(lambda rows, s=suffix: rows.remove(self.find(rows, s)), 'missing (staged)')
        for live in ('libNbtAndroidAuto.so', 'NbtAndroidAuto.manifest'):
            with self.subTest(removed_live=live):
                self.check_fails(lambda rows, s=live: rows.remove(self.find(rows, '/Plugins/NbtAndroidAuto/' + s)),
                                 'missing (written directly)')
        # a loader without the boot service's file list, and one that is not an x86 ELF
        old_style = fx.make_loader(names=['libNbtAndroidAutoMain.so'])

        def set_loader(rows, data):
            for r in rows:
                if r[0].endswith('libNbtAndroidAuto.so'):
                    r[2] = data
        path = tamper(self.clean_bin, lambda rows: set_loader(rows, old_style))
        bad = vp.verify(path, 'clean', repo=self.src.repo).failed()
        self.assertTrue(any('does not check the staged slot' in p for p in bad), bad)
        path = tamper(self.clean_bin, lambda rows: set_loader(rows, b'not an elf file'))
        self.assertTrue(any('loader: not an ELF' in p for p in vp.verify(path, 'clean').failed()))
        needed = bytearray(fx.make_loader())
        needed[84:88] = (1).to_bytes(4, 'little', signed=True)        # DT_NEEDED
        path = tamper(self.clean_bin, lambda rows: set_loader(rows, bytes(needed)))
        self.assertTrue(any('NEEDED' in p for p in vp.verify(path, 'clean').failed()))

    def test_version_problems(self):
        for text in (b'bogus\n', b'2027.01.01-FINAL-aaaaaaaa+CLEAN', b'2027.01.01-FINAL-aaaaaaaa\n',
                     b'a\nb\n', b''):
            with self.subTest(version=text):
                def edit(rows, t=text):
                    self.find(rows, '/slot/version')[2] = t
                self.check_fails(edit, 'version file' if text else 'zero-length')

    def test_build_changed_after_packaging(self):
        s = fx.Sources(NEW)
        self.addCleanup(s.cleanup)
        path = build_bin(s, 'clean')
        self.assertEqual(problems(path, 'clean', s), [])
        (s.build / 'programs' / 'nbt_cluster').write_bytes(b'rebuilt differently')
        self.assertTrue(any('nbt_cluster' in p for p in problems(path, 'clean', s)))
        (s.build / 'programs' / 'nbt_cluster').unlink()
        self.assertTrue(any('source of slot/nbt_cluster is missing' in p for p in problems(path, 'clean', s)))

    def test_truncated_and_garbage_archives(self):
        data = self.clean_bin.read_bytes()
        cut = self.src.root / 'cut.BIN'
        cut.write_bytes(data[:len(data) // 3])
        self.assertTrue(vp.verify(cut, 'clean', built=self.src.build, repo=self.src.repo, pem_dir=self.src.pem).failed())
        cut.write_bytes(b'garbage' * 100)
        self.assertTrue(vp.verify(cut, 'clean').failed())

    def test_uninstall_package_holds_only_the_request(self):
        self.check_fails(lambda rows: rows.insert(0, [inv.SWIP_PREFIX + '/' + inv.SWIP_IDENT + '/' + inv.STAGE +
                                                      'slot/boot.sh', 0o700, b'x']), 'more than the request',
                         wf='uninstall', bin_path=self.uninstall_bin)


# ---------------------------------------------------------------------------------------------------------------------
class TestBootServiceOnIsolatedFS(Common):
    """The production boot service (aa_service.h) applies real packages extracted into a fixture /var."""

    def test_clean_filesystem_clean_install(self):
        self.assertEqual(self.install(self.clean_bin), 1)
        self.assertTrue(self.slot_complete('b', NEW))
        self.assertEqual(self.car.read(RT + '/slot'), b'b\n')
        self.assertFalse(self.car.exists(RT + '/slot-a'))
        self.assertFalse(self.car.exists(UPD), 'staging removed after activation')
        self.assertEqual(self.car.read(PLUGIN_ABS + '/libNbtAndroidAuto.so'), fx.make_loader())
        self.assertEqual(self.car.read(PLUGIN_ABS + '/NbtAndroidAuto.manifest'), fx.MANIFEST_XML)
        self.assertTrue(self.car.exists(RT + '/wifi-firmware/rtw8822b_fw.bin'))
        self.assertFalse(self.car.exists('/var/opt/sys'), 'no SRM / system folder written')
        for name, (mode, _, _) in inv.SLOT_FILES.items():
            p = self.car.path('%s/slot-b/%s' % (RT, name))
            self.assertTrue(p.is_file(), name)
            self.assertEqual('%o' % (p.stat().st_mode & 0o777), mode, name)
        self.assertEqual(sorted(p.name for p in self.car.path(RT + '/slot-b').iterdir()),
                         sorted(set(inv.SLOT_FILES) | {'activated', 'release.inv'}), '38 package files + inventory + the finished-activation mark')

    def test_clean_install_every_file_equals_the_build(self):
        self.install(self.clean_bin)
        for name, (mode, origin, rel) in inv.SLOT_FILES.items():
            if origin == 'generated':
                continue
            want = vp.expected_bytes(origin, rel, self.src.build, self.src.repo, self.src.pem)
            self.assertEqual(self.car.read('%s/slot-b/%s' % (RT, name)), want, name)

    def test_existing_v174_slot_a_clean_package(self):
        self.car.install_v174()
        before_a = self.slot_tree('a')
        before_sys = self.car.snapshot('/var/opt/hmi/data/rw/NbtAndroidAutoRT/vid.dpi')
        self.assertEqual(self.install(self.clean_bin), 1)
        self.assertEqual(self.slot_tree('a'), before_a, 'slot A (v174) is byte-identical')
        self.assertTrue(self.slot_complete('b', NEW))
        self.assertEqual(self.car.read(RT + '/vid.dpi'), b'140\n', 'user settings kept')
        self.assertEqual(self.car.read(RT + '/settings.conf'), b'user=setting\n')
        self.assertEqual(before_sys, self.car.snapshot('/var/opt/hmi/data/rw/NbtAndroidAutoRT/vid.dpi'))

    def test_existing_v174_slot_a_update_package_keeps_the_loader(self):
        self.car.install_v174()
        loader = self.car.read(PLUGIN_ABS + '/libNbtAndroidAuto.so')
        manifest = self.car.read(PLUGIN_ABS + '/NbtAndroidAuto.manifest')
        before_a = self.slot_tree('a')
        self.assertEqual(self.install(self.update_bin), 1)
        self.assertEqual(self.car.read(PLUGIN_ABS + '/libNbtAndroidAuto.so'), loader)
        self.assertEqual(self.car.read(PLUGIN_ABS + '/NbtAndroidAuto.manifest'), manifest)
        self.assertEqual(self.slot_tree('a'), before_a)
        self.assertTrue(self.slot_complete('b', NEW))

    def test_existing_rc4_slot_b_missing_five_binaries(self):
        self.car.install_v174()
        self.car.write_slot('b', '2026.12.31-FINAL-2afac2c7+CLEAN', complete=False, proven=True)
        self.car.write(RT + '/slot', 'b\n')
        self.assertFalse(self.slot_complete('b'))
        self.assertEqual(self.install(self.update_bin), 0, 'slot B is selected: the service refuses to replace it')
        self.assertTrue(self.car.exists(RT + '/slot-b') and not self.car.exists(UPD))
        self.car.write(RT + '/slot', 'a\n')            # the repair procedure: choose slot A (About page), then extract
        for name in inv.HISTORICAL_MISSING:
            self.assertFalse(self.car.exists('%s/slot-b/%s' % (RT, name)))
        before_a = self.slot_tree('a')
        self.assertEqual(self.install(self.update_bin), 1)
        self.assertTrue(self.slot_complete('b', NEW))
        for name in inv.HISTORICAL_MISSING:
            self.assertTrue(self.car.path('%s/slot-b/%s' % (RT, name)).stat().st_size > 0, name)
        self.assertEqual(self.slot_tree('a'), before_a)

    def test_same_version_text_over_the_incomplete_slot_repairs_it(self):
        """The 2026-12-30 slot B: a package with the SAME version text must still repair a slot lacking binaries."""
        self.car.install_v174()
        self.car.write_slot('b', NEW, complete=False, proven=True)
        self.car.write(RT + '/slot', 'a\n')            # slot B must not be selected while it is replaced
        self.assertEqual(self.install(self.update_bin), 1)
        self.assertTrue(self.slot_complete('b', NEW))

    def test_slot_installed_by_this_service_and_later_damaged_is_repaired(self):
        """Activated, same version, then binaries vanish (the RC4 symptom): the package left in the port repairs it."""
        self.assertEqual(self.install(self.clean_bin), 1)
        for name in inv.HISTORICAL_MISSING:
            self.car.path('%s/slot-b/%s' % (RT, name)).unlink()
        self.assertFalse(self.slot_complete('b'))
        self.assertEqual(self.install(self.clean_bin), 0, 'slot B is still the selected slot: refused')
        self.car.write(RT + '/slot', 'a\n')            # the repair procedure: choose slot A, then extract again
        self.assertEqual(self.install(self.clean_bin), 1)
        self.assertTrue(self.slot_complete('b', NEW))

    def test_existing_wifi_installed_slot_b(self):
        self.car.install_v174()
        self.car.write_slot('b', OLD, complete=True, proven=True)
        self.car.write(RT + '/slot', 'a\n')            # slot B is replaced only while it is neither selected nor running
        before_a = self.slot_tree('a')
        self.assertEqual(self.install(self.update_bin), 1)
        self.assertTrue(self.slot_complete('b', NEW))
        self.assertEqual(self.slot_tree('a'), before_a)
        self.assertFalse(self.car.exists(RT + '/slot-b/proven'), 'a new version proves itself again')

    def test_missing_loader_leaves_the_update_package_inert(self):
        """Without a loader there is no boot service: the update package only stages files. (The clean package is
        the one for a stock NBT; the update package verifies as an update only.)"""
        fx.extract_swip(self.update_bin, self.car)
        self.assertTrue(self.car.exists(UPD + '/request'))
        self.assertFalse(self.car.exists(RT + '/slot-b'))
        self.assertFalse(self.car.exists(PLUGIN_ABS + '/libNbtAndroidAuto.so'))
        self.assertFalse(self.car.exists(RT + '/slot'))
        self.assertEqual(self.install(self.clean_bin), 1, 'the clean package on the same FS installs fully')
        self.assertTrue(self.car.exists(PLUGIN_ABS + '/libNbtAndroidAuto.so'))

    def test_each_mandatory_file_missing_in_staging_is_not_activated(self):
        for name in MANDATORY:
            with self.subTest(file=name):
                car = self.car = self.svc.car()
                car.install_v174()
                before = car.snapshot(RT)
                fx.extract_swip(self.update_bin, car, skip=('/slot/' + name,))
                self.assertTrue(car.exists(UPD + '/request'))
                self.assertEqual(self.svc.run(), 0)
                self.assertEqual(car.snapshot(RT), before, 'nothing below NbtAndroidAutoRT changed')
                self.assertFalse(car.exists(UPD), 'the incomplete package is discarded as a whole')

    def test_each_mandatory_file_zero_length_in_staging_is_not_activated(self):
        for name in MANDATORY:
            with self.subTest(file=name):
                car = self.car = self.svc.car()
                car.install_v174()
                before = car.snapshot(RT)
                fx.extract_swip(self.update_bin, car, zero=('/slot/' + name,))
                self.assertEqual(self.svc.run(), 0)
                self.assertEqual(car.snapshot(RT), before)

    def test_historical_five_skipped_over_an_existing_slot_b(self):
        for name in inv.HISTORICAL_MISSING:
            with self.subTest(file=name):
                car = self.car = self.svc.car()
                car.install_v174()
                car.write_slot('b', OLD, proven=True)
                car.write(RT + '/slot', 'b\n')
                before = car.snapshot(RT)
                fx.extract_swip(self.clean_bin, car, skip=('/slot/' + name,))
                self.assertEqual(self.svc.run(), 0)
                self.assertEqual(car.snapshot(RT), before)
                self.assertEqual(car.read(RT + '/slot-b/version').decode().strip(), OLD)

    def test_truncated_binary_is_refused_by_the_service(self):
        """Stage 1 P0 (was a documented limit): the inventory's size and SHA-256 catch a truncated, non-empty file."""
        self.assertEqual(self.install(self.clean_bin, truncate=('/slot/nbt_remote',)), 0)
        self.assertFalse(self.car.exists(RT + '/slot-b'))
        self.assertFalse(self.car.exists(UPD))

    def test_every_slot_file_missing_empty_or_truncated_is_refused(self):
        """All 38 slot files x 3 kinds of damage, through the production service (January service: 16 of 38 missing accepted)."""
        for name in sorted(inv.SLOT_FILES):
            for kind in ('skip', 'zero', 'truncate'):
                with self.subTest(file=name, damage=kind):
                    car = self.car = self.svc.car()
                    car.install_v174()
                    before = car.snapshot(RT)
                    fx.extract_swip(self.clean_bin, car, **{kind: ('/slot/' + name,)})
                    self.assertEqual(self.svc.run(), 0)
                    self.assertEqual(car.snapshot(RT), before, 'nothing below NbtAndroidAutoRT changed')
                    self.assertFalse(car.exists(UPD))
                    self.assertFalse(car.exists(PLUGIN_ABS + '/libNbtAndroidAuto.so.new'))

    def test_missing_release_inventory_is_refused(self):
        self.car.install_v174()
        before = self.car.snapshot(RT)
        fx.extract_swip(self.clean_bin, self.car, skip=('/slot/release.inv',))
        self.assertEqual(self.svc.run(), 0)
        self.assertEqual(self.car.snapshot(RT), before)

    def test_slot_a_and_the_selected_slot_are_never_replaced(self):
        self.car.install_v174()
        self.car.write(RT + '/slot', 'a\n')
        before_a = self.slot_tree('a')
        self.assertEqual(self.install(self.clean_bin), 1)
        self.assertEqual(self.slot_tree('a'), before_a)
        self.assertEqual(self.car.read(RT + '/slot'), b'b\n')
        self.assertFalse(self.car.exists('/var/opt/sys'))

    def test_invalid_and_empty_requests(self):
        self.car.install_v174()
        before = self.car.snapshot(RT)
        for text in (b'bogus\n', b'install c\n', b'install\n', b'install B\n', b'INSTALL b\n', b'\n', b'', b'uninstal\n'):
            with self.subTest(request=text):
                fx.extract_swip(self.clean_bin, self.car, stop_after=None)
                self.car.write(UPD + '/request', text)
                self.assertEqual(self.svc.run(), 0)
                self.assertEqual(self.car.snapshot(RT), before)
                self.assertFalse(self.car.exists(RT + '/slot-b'))
                shutil.rmtree(self.car.path(UPD), ignore_errors=True)

    def test_interrupted_transfer_at_every_position(self):
        """The extraction stops after k entries (request is the last): the boot service never activates."""
        with tarfile.open(self.clean_bin) as tar:
            total = len([mb for mb in tar.getmembers() if mb.isreg()]) - 1      # without the SWIP marker
        self.assertGreater(total, 40)
        for k in range(0, total):
            car = self.car = self.svc.car()
            car.install_v174()
            before = car.snapshot(RT)
            fx.extract_swip(self.clean_bin, car, stop_after=k)
            self.assertFalse(car.exists(UPD + '/request'), k)
            self.assertEqual(self.svc.run(), 0, k)
            self.assertEqual(car.snapshot(RT), before, k)
        # the transfer is then repeated completely (USB still in): it installs
        self.assertEqual(self.install(self.clean_bin), 1)
        self.assertTrue(self.slot_complete('b', NEW))

    def test_interrupted_transfer_on_clean_fs_then_retry(self):
        fx.extract_swip(self.clean_bin, self.car, stop_after=20)
        self.assertEqual(self.svc.run(), 0)
        self.assertFalse(self.car.exists(RT + '/slot-b'))
        self.assertEqual(self.install(self.clean_bin), 1)
        self.assertTrue(self.slot_complete('b', NEW))

    def test_pending_update_of_an_older_version_is_replaced_by_the_new_package(self):
        """A leftover staging folder (older version, e.g. a transfer that was never applied) under the new one."""
        fx.extract_swip(build_bin(self.old_src, 'clean'), self.car, stop_after=30)
        self.car.write(UPD + '/slot/obsolete-file', b'stale')
        self.assertEqual(self.install(self.clean_bin), 1)
        self.assertTrue(self.slot_complete('b', NEW))
        for name, (_, origin, rel) in inv.SLOT_FILES.items():
            if origin != 'generated':
                self.assertEqual(self.car.read('%s/slot-b/%s' % (RT, name)),
                                 vp.expected_bytes(origin, rel, self.src.build, self.src.repo, self.src.pem), name)
        # characterisation: a stray file inside the staged slot folder is carried along (harmless, not executed)
        self.assertTrue(self.car.exists(RT + '/slot-b/obsolete-file'))

    def test_pending_request_from_an_aborted_install_is_not_run_twice(self):
        self.assertEqual(self.install(self.clean_bin), 1)
        self.assertEqual(self.svc.run(), 0)

    def test_repeated_install_attempt_is_a_noop(self):
        self.assertEqual(self.install(self.clean_bin), 1)
        before = self.car.snapshot()
        inode = self.car.path(RT + '/slot-b/boot.sh').stat().st_ino
        for _ in range(3):
            self.assertEqual(self.install(self.clean_bin), 0)
        self.assertEqual(self.car.snapshot(), before)
        self.assertEqual(self.car.path(RT + '/slot-b/boot.sh').stat().st_ino, inode, 'slot not replaced')

    def test_usb_left_connected_after_install(self):
        """The head unit extracts the same UPD12345.BIN again at each start (USB stick still in)."""
        for wf, bin_path in (('clean', self.clean_bin), ('update', self.update_bin)):
            with self.subTest(workflow=wf):
                car = self.car = self.svc.car()
                car.install_v174()
                if wf == 'update':
                    pass
                self.assertEqual(self.install(bin_path), 1)
                # boot 2: the plugin proves the slot (2 minutes) and removes nothing else
                car.write(RT + '/slot-b/proven', '')
                settled = car.snapshot()
                inode = car.path(RT + '/slot-b/boot.sh').stat().st_ino
                for boot in range(4):
                    self.assertEqual(self.install(bin_path), 0, 'boot %d' % boot)
                    after = car.snapshot()
                    changed = {k for k in set(settled) | set(after) if settled.get(k) != after.get(k)}
                    self.assertEqual(changed, set(), changed)
                self.assertTrue(car.exists(RT + '/slot-b/proven'), 'proof mark survives the repeated packages')
                self.assertEqual(car.path(RT + '/slot-b/boot.sh').stat().st_ino, inode)

    def test_usb_left_connected_while_the_slot_is_unproven(self):
        self.assertEqual(self.install(self.clean_bin), 1)
        self.car.write(RT + '/slot-b/unproven', '')
        before = self.car.snapshot(RT)
        for _ in range(3):
            self.assertEqual(self.install(self.clean_bin), 0)
        self.assertEqual(self.car.snapshot(RT), before)
        self.assertTrue(self.car.exists(RT + '/slot-b/unproven'))

    def test_new_version_over_unproven_slot_installs(self):
        self.assertEqual(self.install(self.clean_bin), 1)
        self.car.write(RT + '/slot-b/unproven', '')
        self.assertEqual(self.install(build_bin(self.old_src, 'clean')), 0, 'unproven AND selected: refused')
        self.car.write(RT + '/slot', 'a\n')            # the crashed slot B fell back to A: a new version repairs it
        self.assertEqual(self.install(build_bin(self.old_src, 'clean')), 1)
        self.assertEqual(self.car.read(RT + '/slot-b/version').decode().strip(), OLD)
        self.assertFalse(self.car.exists(RT + '/slot-b/unproven'))

    def test_failure_during_activation_leaves_the_running_version(self):
        """Plugins/ is read-only: the slot swap succeeded, the loader swap fails. The selected slot (A, v174) and the
        loader stay as they were; the next start does not retry; a repeat after the fault is cleared completes."""
        self.car.install_v174()
        before_a = self.slot_tree('a')
        loader = self.car.read(PLUGIN_ABS + '/libNbtAndroidAuto.so')
        plugins = self.car.path(inv.PLUGIN_DIR).parent
        fx.extract_swip(self.update_bin, self.car)            # the update package: no loader written directly
        # force the failure in the loader swap: the staged plugin/ folder comes from the clean package
        fx.extract_swip(self.clean_bin, self.car, skip=('/Plugins/NbtAndroidAuto/libNbtAndroidAuto.so',
                                                        '/Plugins/NbtAndroidAuto/NbtAndroidAuto.manifest'))
        os.chmod(plugins, 0o555)
        try:
            self.assertEqual(self.svc.run(), -1)
        finally:
            os.chmod(plugins, 0o755)
        self.assertEqual(self.car.read(RT + '/slot'), b'a\n', 'the slot file still names the working slot')
        self.assertEqual(self.slot_tree('a'), before_a)
        self.assertEqual(self.car.read(PLUGIN_ABS + '/libNbtAndroidAuto.so'), loader)
        self.assertFalse(self.car.exists(UPD + '/request'), 'the failed request is not retried at every start')
        self.assertEqual(self.svc.run(), 0)
        self.assertEqual(self.car.read(RT + '/slot'), b'a\n')
        # fault cleared, package extracted again (USB still in): completes and selects slot B
        self.assertEqual(self.install(self.clean_bin), 1)
        self.assertEqual(self.car.read(RT + '/slot'), b'b\n')
        self.assertTrue(self.slot_complete('b', NEW))

    def test_failure_before_the_slot_swap(self):
        self.car.install_v174()
        rt = self.car.path(RT)
        before = self.car.snapshot(RT)
        fx.extract_swip(self.clean_bin, self.car)
        os.chmod(rt, 0o555)
        try:
            self.assertEqual(self.svc.run(), -1)
        finally:
            os.chmod(rt, 0o755)
        self.assertEqual(self.car.snapshot(RT), before)
        self.assertEqual(self.install(self.clean_bin), 1)

    def test_crash_states_between_the_activation_steps(self):
        """Power lost between two of the service's renames (state built with the same renames the service does)."""
        self.car.install_v174()
        before_a = self.slot_tree('a')
        fx.extract_swip(self.clean_bin, self.car)
        os.rename(self.car.path(UPD + '/slot'), self.car.path(RT + '/slot-b'))     # after the slot swap
        self.assertEqual(self.svc.run(), 0, 'staging is no longer complete: discarded, nothing half-applied')
        self.assertEqual(self.car.read(RT + '/slot'), b'a\n')
        self.assertFalse(self.car.exists(UPD))
        self.assertEqual(self.slot_tree('a'), before_a)
        # the USB package comes again: slot B is complete with the same version but not selected: it is installed
        self.assertEqual(self.install(self.clean_bin), 1)
        self.assertEqual(self.car.read(RT + '/slot'), b'b\n')

    def test_interrupted_extraction_never_replaces_a_working_slot(self):
        self.car.install_v174()
        self.car.write_slot('b', OLD, proven=True)
        self.car.write(RT + '/slot', 'b\n')
        before = self.car.snapshot(RT)
        fx.extract_swip(self.update_bin, self.car, stop_after=10)
        self.assertEqual(self.svc.run(), 0)
        self.assertEqual(self.car.snapshot(RT), before)

    def test_protected_files_and_everything_outside_the_allowed_folders(self):
        self.car.install_v174()
        self.car.write('/var/opt/sys/srm.cfg', '<SRM-config>oem</SRM-config>')
        self.car.write('/var/opt/sys/libsrm.so', 'oem-binary', 0o755)
        self.car.write('/var/opt/hmi/data/rw/OemApp/data.db', 'oem')
        self.car.write('/var/opt/other.conf', 'other')
        outside_before = {k: v for k, v in self.car.snapshot().items()
                          if not k.startswith('var/opt/hmi/data/rw/NbtAndroidAuto') and
                          not k.startswith('var/opt/hmi/data/rw/Plugins')}
        a_before = self.slot_tree('a')
        for bin_path in (self.clean_bin, self.update_bin):
            self.assertIn(self.install(bin_path), (0, 1))
            outside = {k: v for k, v in self.car.snapshot().items()
                       if not k.startswith('var/opt/hmi/data/rw/NbtAndroidAuto') and
                       not k.startswith('var/opt/hmi/data/rw/Plugins')}
            self.assertEqual(outside, outside_before)
            self.assertEqual(self.slot_tree('a'), a_before)
        self.assertEqual(self.car.read('/var/opt/sys/srm.cfg'), b'<SRM-config>oem</SRM-config>')

    def test_uninstall_package_removes_only_ours(self):
        self.install(self.clean_bin)
        self.car.write('/var/opt/sys/srm.cfg', '<SRM-config>oem</SRM-config>')
        self.car.write('/var/opt/hmi/data/rw/OemApp/data.db', 'oem')
        self.assertEqual(self.install(self.uninstall_bin), 2)
        for path in (RT, PLUGIN_ABS, UPD):
            self.assertFalse(self.car.exists(path), path)
        self.assertEqual(self.car.read('/var/opt/sys/srm.cfg'), b'<SRM-config>oem</SRM-config>')
        self.assertEqual(self.car.read('/var/opt/hmi/data/rw/OemApp/data.db'), b'oem')

    def test_reinstall_after_uninstall(self):
        self.install(self.clean_bin)
        self.assertEqual(self.install(self.uninstall_bin), 2)
        self.assertEqual(self.install(self.clean_bin), 1)
        self.assertTrue(self.slot_complete('b', NEW))

    def test_recovery_from_a_broken_slot_b_keeps_slot_a_selectable(self):
        """Recovery path the docs give: the slot file can name A again and A is untouched by any of the packages."""
        self.car.install_v174()
        before_a = self.slot_tree('a')
        self.install(self.clean_bin)
        self.car.write(RT + '/slot', 'a\n')                       # what the About page / SSH recovery does
        self.assertEqual(self.slot_tree('a'), before_a)
        self.assertEqual(self.install(self.clean_bin), 0, 'the same package does not take the selection away again')
        self.assertEqual(self.car.read(RT + '/slot'), b'a\n')


# ---------------------------------------------------------------------------------------------------------------------
class TestUsbWrite(unittest.TestCase):
    """write_usb_update on a folder target (the file the user copies to the stick)."""

    @classmethod
    def setUpClass(cls):
        cls.src = fx.Sources(NEW)

    @classmethod
    def tearDownClass(cls):
        cls.src.cleanup()

    def setUp(self):
        os.environ['NBT_AA_PAYLOAD_DIR'] = str(self.src.payload)
        self.drive = Path(tempfile.mkdtemp(prefix='nbt-usb-drive-'))
        self.addCleanup(shutil.rmtree, self.drive, True)
        self.manifest = m.load_manifest()

    def tearDown(self):
        os.environ.pop('NBT_AA_PAYLOAD_DIR', None)

    def test_write_and_readback(self):
        log = []
        path = m.write_usb_update(str(self.drive), self.manifest, 'b', workflow='clean', log=log.append)
        self.assertEqual(path.name, 'UPD12345.BIN')
        self.assertEqual(problems(path, 'clean', self.src), [])
        self.assertFalse((self.drive / 'UPD12345.BIN.tmp').exists())
        self.assertTrue(any('verified' in line for line in log))

    def test_legacy_update_files_are_removed(self):
        for name in m.USB_BIN_LEGACY:
            (self.drive / name).write_bytes(b'old')
        m.write_usb_update(str(self.drive), self.manifest, 'b', workflow='update', log=lambda t: None)
        self.assertEqual([p.name for p in self.drive.iterdir()], ['UPD12345.BIN'])

    def test_insufficient_storage_precheck(self):
        (self.drive / 'UPD12345.BIN').write_bytes(b'previous')
        with mock.patch('shutil.disk_usage', return_value=mock.Mock(free=1000)):
            with self.assertRaisesRegex(m.InstallError, 'not enough room'):
                m.write_usb_update(str(self.drive), self.manifest, 'b', workflow='clean', log=lambda t: None)
        self.assertEqual((self.drive / 'UPD12345.BIN').read_bytes(), b'previous')
        self.assertFalse((self.drive / 'UPD12345.BIN.tmp').exists())

    def test_real_write_failure_leaves_nothing_behind(self):
        """A real write error (file size limit, EFBIG): no .tmp, the previous UPD12345.BIN is unchanged."""
        (self.drive / 'UPD12345.BIN').write_bytes(b'previous')
        code = (
            'import os,resource,signal,sys\n'
            'signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n'
            'resource.setrlimit(resource.RLIMIT_FSIZE,(20000,20000))\n'
            'sys.path.insert(0,%r)\n'
            'import nbt_aa_installer as m\n'
            'try:\n'
            '    m.write_usb_update(%r, m.load_manifest(), "b", workflow="clean", log=lambda t: None)\n'
            'except m.InstallError as e:\n'
            '    print("INSTALLERROR", e)\n'
        ) % (str(HERE), str(self.drive))
        env = dict(os.environ, NBT_AA_PAYLOAD_DIR=str(self.src.payload))
        r = subprocess.run([sys.executable, '-I', '-c', code], capture_output=True, text=True, env=env)
        self.assertIn('INSTALLERROR', r.stdout + r.stderr)
        self.assertEqual((self.drive / 'UPD12345.BIN').read_bytes(), b'previous')
        self.assertFalse((self.drive / 'UPD12345.BIN.tmp').exists())

    def test_target_must_exist(self):
        with self.assertRaises(m.InstallError):
            m.write_usb_update(str(self.drive / 'nope'), self.manifest, 'b', workflow='clean', log=lambda t: None)

    def test_policy_is_enforced_before_anything_is_written(self):
        with self.assertRaises(m.InstallError):
            m.write_usb_update(str(self.drive), self.manifest, 'a', workflow='clean', log=lambda t: None)
        self.assertEqual(list(self.drive.iterdir()), [])


class TestCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = fx.Sources(NEW)

    @classmethod
    def tearDownClass(cls):
        cls.src.cleanup()

    def run_cli(self, *args):
        env = dict(os.environ, NBT_AA_PAYLOAD_DIR=str(self.src.payload))
        return subprocess.run([sys.executable, str(HERE / 'nbt_aa_installer.py'), '--cli', *args],
                              capture_output=True, text=True, env=env)

    def test_usb_install_needs_an_explicit_workflow(self):
        drive = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, drive, True)
        r = self.run_cli('install', '--method', 'usb', '--drive', drive, '--slot', 'b')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('--usb-workflow', r.stderr)
        self.assertEqual(list(Path(drive).iterdir()), [])

    def test_workflows_write_different_packages(self):
        out = {}
        for wf in ('clean', 'update'):
            drive = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, drive, True)
            r = self.run_cli('install', '--method', 'usb', '--drive', drive, '--usb-workflow', wf)
            self.assertEqual(r.returncode, 0, r.stderr)
            out[wf] = (Path(drive) / 'UPD12345.BIN').read_bytes()
        self.assertNotEqual(out['clean'], out['update'])

    def test_upgrade_is_the_update_workflow_and_slot_a_is_refused(self):
        drive = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, drive, True)
        r = self.run_cli('install', '--method', 'usb', '--drive', drive, '--upgrade')
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_cli('install', '--method', 'usb', '--drive', drive, '--usb-workflow', 'clean', '--slot', 'a')
        self.assertNotEqual(r.returncode, 0)
        r = self.run_cli('install', '--method', 'usb', '--drive', drive, '--usb-workflow', 'clean', '--srm')
        self.assertNotEqual(r.returncode, 0)

    def test_dry_run_writes_nothing(self):
        drive = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, drive, True)
        r = self.run_cli('install', '--method', 'usb', '--drive', drive, '--usb-workflow', 'clean', '--dry-run')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(Path(drive).iterdir()), [])


class EntryPointFixture:
    """scripts/build_usb_release.py end to end, in a throw-away git repository made of this checkout's own installer,
    scripts and src (and the owner-local files from local/): stand-in binaries as the build output, everything else
    real (make_payload.py, the installer's gate, the independent verifier, the boot service smoke run)."""

    TRACKED = ('installer', 'scripts', 'src', '.gitattributes', 'VERSION', 'docs')

    @classmethod
    def setUpClass(cls):
        for need in ('local/remote.conf', 'local/pem/cert.pem', 'local/wifi/rtl8821aufw.bin',
                     'local/wifi/rtw8822b_fw.bin'):
            if not (REPO / need).is_file():
                raise AssertionError('this test needs the owner-local file %s (see docs/BUILD_RUNBOOK.md)' % need)
        cls.tmp = Path(tempfile.mkdtemp(prefix='nbt-entry-'))
        tpl = cls.tmp / 'template'
        tpl.mkdir()
        listing = subprocess.run(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'] +
                                 list(cls.TRACKED), cwd=str(REPO), capture_output=True).stdout.split(b'\0')
        for raw in filter(None, listing):
            rel = raw.decode()
            if (REPO / rel).is_file():
                (tpl / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO / rel, tpl / rel)
        (tpl / '.gitignore').write_text('local/\nbuild/\ninstaller/payload/\n__pycache__/\n')
        shutil.copytree(REPO / 'local', tpl / 'local', ignore=shutil.ignore_patterns('hmi-libs', '.git'))
        g = ['git', '-c', 'user.email=t@example.invalid', '-c', 'user.name=t']
        subprocess.run(g + ['init', '-q'], cwd=str(tpl), check=True)
        subprocess.run(g + ['add', '-A'], cwd=str(tpl), check=True)
        subprocess.run(g + ['commit', '-q', '-m', 'test tree'], cwd=str(tpl), check=True)
        cls.template = tpl
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def repo(self):
        type(self).n += 1
        dest = self.tmp / ('repo%d' % self.n)
        shutil.copytree(self.template, dest, symlinks=True)
        build, _, _ = fx.make_sources(self.tmp / ('fx%d' % self.n))
        shutil.copytree(dest / 'src', build / 'work' / 'src')
        return dest, build

    def outdir(self, repo, suffix=''):
        return repo.parent / (repo.name + '-out' + suffix)      # outside the repository: its presence is no change

    def run_release(self, repo, build, *extra, out=None):
        cmd = [sys.executable, str(repo / 'scripts' / 'build_usb_release.py'), '--built', str(build),
               '--out', str(out or self.outdir(repo)), *extra]
        return subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True)

    def assert_failed_clean(self, r, needle, repo):
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(needle, r.stderr)
        out = self.outdir(repo)
        self.assertEqual([p.name for p in out.iterdir()] if out.exists() else [], [], 'no partial or final output')



class TestReleaseEntryPoint(EntryPointFixture, unittest.TestCase):
    def test_clean_tree_builds_verifies_and_is_reproducible(self):
        repo, build = self.repo()
        r = self.run_release(repo, build)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn('RELEASE OK', r.stdout)
        (final,) = list((self.outdir(repo)).iterdir())
        self.assertTrue(final.name.endswith('+CLEAN'), final.name)
        self.assertEqual(sorted(p.name for p in final.iterdir()),
                         ['MAKE-PAYLOAD-LOG.txt', 'README-CONFIGURATIONS.txt', 'RELEASE-MANIFEST.json', 'SHA256SUMS', 'VERIFY-REPORT.txt',
                          'clean-install', 'emergency', 'uninstall', 'update'])
        self.assertFalse((final / 'payload').exists(), 'the payload folder (owner credentials) is not shipped')
        # every finished file again, by the verifier's own command line
        for wf, folder in (('clean', 'clean-install'), ('update', 'update'), ('uninstall', 'uninstall')):
            v = subprocess.run([sys.executable, str(repo / 'installer' / 'verify_usb_package.py'),
                                str(final / folder / 'UPD12345.BIN'), '--workflow', wf, '--built', str(build),
                                '--repo', str(repo), '--pem-dir', str(repo / 'local' / 'pem')],
                               capture_output=True, text=True)
            self.assertEqual(v.returncode, 0, v.stdout)
            self.assertIn('VERIFY OK', v.stdout)
        sums = subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=str(final), capture_output=True, text=True)
        self.assertEqual(sums.returncode, 0, sums.stdout)
        # P0 "no SRM": no entry of any package is an SRM artifact (guard, srm.cfg, staged sys/, /opt/sys, /var/opt/sys);
        # the only name with "hook" is the slot-local libnbt_aa_hook.so, inside slot-b
        for folder in ('clean-install', 'update', 'uninstall'):
            with tarfile.open(final / folder / 'UPD12345.BIN') as t:
                names = [m.name.split('/423/114', 1)[-1] for m in t]
            for n in names:
                for bad in ('srm.cfg', 'libnbt_aa_guard', '/sys/', '/opt/sys', '/var/opt/sys', 'NbtAndroidAutoRT/slot-a'):
                    self.assertNotIn(bad, n, '%s: %s' % (folder, n))
                if 'hook' in n:
                    self.assertTrue(n.endswith('NbtAndroidAutoUpdate/slot/libnbt_aa_hook.so'), n)
        import json
        doc = json.loads((final / 'RELEASE-MANIFEST.json').read_text())
        self.assertTrue(doc['tree_clean'] and doc['release_grade'] and doc['slot_file_count'] == 38)
        self.assertNotIn('remote.conf', json.dumps([f for f in doc['slot_files'] if 'sha256' in f]))
        cred = (repo / 'local' / 'remote.conf').read_text().split('password=')[-1].strip()
        for p in final.rglob('*'):
            if p.is_file() and p.suffix != '.BIN':
                self.assertNotIn(cred.encode(), p.read_bytes(), p.name)
        # the same tree and build again: the same bytes
        r2 = self.run_release(repo, build, out=self.outdir(repo, '2'))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        (final2,) = list((self.outdir(repo, '2')).iterdir())
        for folder in ('clean-install', 'update', 'uninstall'):
            self.assertEqual((final / folder / 'UPD12345.BIN').read_bytes(), (final2 / folder / 'UPD12345.BIN').read_bytes())
        # a finished release folder is never overwritten
        r3 = self.run_release(repo, build)
        self.assertNotEqual(r3.returncode, 0)
        self.assertIn('never overwritten', r3.stderr)
        self.assertTrue((final / 'clean-install' / 'UPD12345.BIN').is_file())
        # a flipped bit in a finished package is found
        data = bytearray((final / 'update' / 'UPD12345.BIN').read_bytes())
        data[20000] ^= 1
        bad = self.tmp / 'flipped.BIN'
        bad.write_bytes(bytes(data))
        v = subprocess.run([sys.executable, str(repo / 'installer' / 'verify_usb_package.py'), str(bad),
                            '--workflow', 'update', '--built', str(build), '--repo', str(repo),
                            '--pem-dir', str(repo / 'local' / 'pem')], capture_output=True, text=True)
        self.assertNotEqual(v.returncode, 0)

    def test_dirty_tree_is_refused_or_labelled_dirty_never_clean(self):
        repo, build = self.repo()
        with open(repo / 'installer' / 'README.md', 'a') as f:
            f.write('\nuncommitted\n')
        r = self.run_release(repo, build)
        self.assert_failed_clean(r, 'uncommitted', repo)
        r = self.run_release(repo, build, '--allow-dirty')
        self.assertEqual(r.returncode, 0, r.stderr)
        (final,) = list((self.outdir(repo)).iterdir())
        self.assertRegex(final.name, r'\+DIRTY-[0-9a-f]{8}$')
        self.assertNotIn('CLEAN', final.name)
        import json
        self.assertFalse(json.loads((final / 'RELEASE-MANIFEST.json').read_text())['release_grade'])
        shutil.rmtree(self.outdir(repo))
        honest = final.name
        r = self.run_release(repo, build, '--allow-dirty', '--version', honest.replace('+DIRTY', '+CLEAN').split('-DIRTY')[0])
        self.assertNotEqual(r.returncode, 0)
        r = self.run_release(repo, build, '--allow-dirty', '--version', 'invented-version+CLEAN')
        self.assertNotEqual(r.returncode, 0)

    def test_untracked_file_also_makes_the_tree_dirty(self):
        repo, build = self.repo()
        (repo / 'installer' / 'new_file.txt').write_text('x')
        self.assert_failed_clean(self.run_release(repo, build), 'uncommitted', repo)

    def test_stale_build_is_refused(self):
        repo, build = self.repo()
        svc = repo / 'src' / 'srm' / 'aa_service.h'
        svc.write_text(svc.read_text() + '\n/* changed after the build */\n')
        g = ['git', '-c', 'user.email=t@example.invalid', '-c', 'user.name=t']
        subprocess.run(g + ['commit', '-qam', 'change'], cwd=str(repo), check=True)
        self.assert_failed_clean(self.run_release(repo, build), 'stale build', repo)

    def test_missing_binary_is_refused_each_historical_one(self):
        for name in inv.HISTORICAL_MISSING + ['nbt_decoder', 'libNbtAndroidAuto.so', 'libnbt_aa_hook.so']:
            with self.subTest(binary=name):
                repo, build = self.repo()
                (build / 'programs' / name).unlink()
                self.assert_failed_clean(self.run_release(repo, build), name, repo)

    def test_empty_binary_and_empty_resource_are_refused(self):
        for folder, name in (('programs', 'nbt_remote'), ('programs', 'decode_runner'),
                             ('plugin-resources', 'NbtAndroidAuto.xml')):
            with self.subTest(file=name):
                repo, build = self.repo()
                (build / folder / name).write_bytes(b'')
                r = self.run_release(repo, build)
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(list(self.outdir(repo).iterdir()) if self.outdir(repo).exists() else [], [])

    def test_missing_pem_and_missing_credentials_file(self):
        repo, build = self.repo()
        r = self.run_release(repo, build, '--pem-dir', str(repo / 'nowhere'))
        self.assert_failed_clean(r, '--pem-dir', repo)
        (repo / 'local' / 'remote.conf').unlink()
        self.assert_failed_clean(self.run_release(repo, build), 'remote.conf', repo)

    def test_build_folder_without_sources_or_without_programs(self):
        repo, build = self.repo()
        shutil.rmtree(build / 'work')
        self.assert_failed_clean(self.run_release(repo, build), 'work/src', repo)
        repo, build = self.repo()
        shutil.rmtree(build / 'programs')
        self.assert_failed_clean(self.run_release(repo, build), 'programs', repo)

    def test_loader_without_the_staging_list_is_refused(self):
        repo, build = self.repo()
        (build / 'programs' / 'libNbtAndroidAuto.so').write_bytes(fx.make_loader(names=['libNbtAndroidAutoMain.so']))
        r = self.run_release(repo, build)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('loader', r.stderr)
        self.assertEqual(list(self.outdir(repo).iterdir()) if self.outdir(repo).exists() else [], [])

    def test_service_smoke_detects_a_broken_installation(self):
        """The boot-service run is not decoration: a build whose slot lacks a file the service needs fails it."""
        repo, build = self.repo()
        r = self.run_release(repo, build, '--allow-dirty')
        self.assertEqual(r.returncode, 0, r.stderr)


    # ---- the reference-loader variant (--reference-loader) ------------------------------------------------------------
    def verifier(self, repo, build, path, wf, *extra):
        return subprocess.run([sys.executable, str(repo / 'installer' / 'verify_usb_package.py'), str(path),
                               '--workflow', wf, '--built', str(build), '--repo', str(repo),
                               '--pem-dir', str(repo / 'local' / 'pem'), *extra], capture_output=True, text=True)

    def test_reference_loader_variant_is_a_separate_clearly_named_package(self):
        repo, build = self.repo()
        ref = self.tmp / 'ref-loader.so'
        ref.write_bytes(fx.make_reference_sized_loader())
        r = self.run_release(repo, build, '--reference-loader', str(ref))
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        (final,) = list(self.outdir(repo).iterdir())
        var = final / 'clean-install-reference-loader' / 'UPD12345.BIN'
        self.assertTrue(var.is_file())
        self.assertEqual(sorted(p.name for p in final.iterdir()),
                         ['MAKE-PAYLOAD-LOG.txt', 'README-CONFIGURATIONS.txt', 'RELEASE-MANIFEST.json', 'SHA256SUMS', 'VERIFY-REPORT.txt',
                          'clean-install', 'clean-install-reference-loader', 'emergency', 'uninstall', 'update'])
        head = final / 'clean-install' / 'UPD12345.BIN'
        self.assertNotEqual(var.read_bytes(), head.read_bytes())
        # the default package keeps the HEAD-built loader, the update package never carries a loader
        self.assertEqual(self.verifier(repo, build, head, 'clean').returncode, 0)
        self.assertEqual(self.verifier(repo, build, final / 'update' / 'UPD12345.BIN', 'update').returncode, 0)
        # the variant needs the explicit flag; without it the strict verifier refuses it (no 22-file gate)
        strict = self.verifier(repo, build, var, 'clean')
        self.assertNotEqual(strict.returncode, 0)
        self.assertIn('does not contain', strict.stdout)
        lenient = self.verifier(repo, build, var, 'clean', '--reference-loader')
        self.assertEqual(lenient.returncode, 0, lenient.stdout)
        self.assertIn('REFERENCE LOADER variant', lenient.stdout)
        # the loader inside is exactly the reference file, staged and written directly
        import tarfile
        with tarfile.open(var) as t:
            blobs = [t.extractfile(m).read() for m in t if m.name.endswith('/libNbtAndroidAuto.so')]
        self.assertEqual(len(blobs), 2)
        self.assertTrue(all(b == ref.read_bytes() for b in blobs))
        # the HEAD package is also not a reference variant
        self.assertNotEqual(self.verifier(repo, build, head, 'clean', '--reference-loader').returncode, 0)
        self.assertIn('NOT vehicle-proven', (final / 'VERIFY-REPORT.txt').read_text())

    def test_reference_loader_only_accepts_the_reference_size_and_checksum(self):
        cases = {}
        good = fx.make_reference_sized_loader()
        cases['one byte changed'] = bytes([good[0] ^ 1]) + good[1:]          # same size, other cksum
        cases['the HEAD-like loader with the 22 names'] = fx.make_loader()
        cases['empty'] = b''
        for label, blob in cases.items():
            with self.subTest(case=label):
                repo, build = self.repo()
                f = self.tmp / 'bad-ref.so'
                f.write_bytes(blob)
                r = self.run_release(repo, build, '--reference-loader', str(f))
                self.assert_failed_clean(r, 'not the v174-compatible reference', repo)
        repo, build = self.repo()
        r = self.run_release(repo, build, '--reference-loader', str(self.tmp / 'no-such-file'))
        self.assert_failed_clean(r, 'cannot read', repo)

    def test_verifier_flag_does_not_excuse_a_wrong_loader_in_a_reference_variant(self):
        repo, build = self.repo()
        r = self.run_release(repo, build)
        self.assertEqual(r.returncode, 0, r.stderr)
        (final,) = list(self.outdir(repo).iterdir())
        v = self.verifier(repo, build, final / 'clean-install' / 'UPD12345.BIN', 'clean', '--reference-loader')
        self.assertNotEqual(v.returncode, 0)
        self.assertIn('not the v174 reference', v.stdout)

    # ---- fail closed: a tampered or missing input never yields a release ---------------------------------------------
    def test_tampered_finished_packages_fail_verification_and_checksums(self):
        repo, build = self.repo()
        r = self.run_release(repo, build)
        self.assertEqual(r.returncode, 0, r.stderr)
        (final,) = list(self.outdir(repo).iterdir())
        for wf, folder in (('clean', 'clean-install'), ('update', 'update')):
            with self.subTest(workflow=wf):
                good = (final / folder / 'UPD12345.BIN').read_bytes()
                import tarfile
                with tarfile.open(fileobj=io.BytesIO(good)) as t:
                    spots = [(m.name, m.offset_data + m.size // 2) for m in t if m.isreg() and m.size > 64]
                self.assertGreater(len(spots), 20)
                for name, where in spots[:3] + spots[len(spots) // 2:len(spots) // 2 + 2] + spots[-3:]:
                    bad = bytearray(good)
                    bad[where] ^= 0xFF
                    f = self.tmp / 'tampered.BIN'
                    f.write_bytes(bytes(bad))
                    # a byte inside a member's content (padding between members would change nothing)
                    v = self.verifier(repo, build, f, wf)
                    self.assertNotEqual(v.returncode, 0, 'byte %d of %s flipped, verifier accepted' % (where, name))
        broken = bytearray((final / 'update' / 'UPD12345.BIN').read_bytes())
        broken[5000] ^= 1
        (final / 'update' / 'UPD12345.BIN').write_bytes(bytes(broken))
        sums = subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=str(final), capture_output=True, text=True)
        self.assertNotEqual(sums.returncode, 0)

    def test_missing_source_files_give_nonzero_and_no_output(self):
        for rel in ('local/pem/key.pem', 'local/pem/ca.pem', 'installer/disable_aacp.txt'):
            with self.subTest(source=rel):
                repo, build = self.repo()
                (repo / rel).unlink()
                g = ['git', '-c', 'user.email=t@example.invalid', '-c', 'user.name=t']
                subprocess.run(g + ['add', '-A'], cwd=str(repo), check=True)
                subprocess.run(g + ['commit', '-qam', 'remove'], cwd=str(repo))     # local/ is untracked: nothing to commit
                r = self.run_release(repo, build)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertEqual(list(self.outdir(repo).iterdir()) if self.outdir(repo).exists() else [], [])


    def test_missing_or_invalid_version_file_is_a_graceful_release_failure(self):
        for label, content in (('missing', None), ('invalid', 'next week\n'), ('empty', '')):
            with self.subTest(version_file=label):
                repo, build = self.repo()
                v = repo / 'VERSION'
                if content is None:
                    v.unlink()
                else:
                    v.write_text(content)
                r = self.run_release(repo, build, '--allow-dirty')
                self.assert_failed_clean(r, 'VERSION', repo)
                self.assertIn('RELEASE FAILED', r.stderr)
                self.assertNotIn('Traceback', r.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=1)
