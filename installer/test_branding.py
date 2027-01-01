#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Stage 2: branding, version and user-visible surfaces, checked on rendered / generated output.

    python3 installer/test_branding.py

Web page: default.html + the feature navs/tabs rendered the way nbt_remote.cpp pageHtml() does ([[_token]] from the C++
tokens, [[English text]] through the language file), for English and Romanian. HMI: make_aa_entry_resources.py run
into a temp folder, its XML and the text zips read back. Pack: scripts/build_remote.py pack(), the files the car gets.
"""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'installer'))
import product_info as pi  # noqa: E402

WWW = ROOT / 'src/remote/wwwroot'
LANG = ROOT / 'src/remote/lang'
IDRIVE = ROOT / 'src/idrive'
NAME = 'NBT AACP by Slaider'
TECH = '2027.01.01-FINAL-4e9d636a+DIRTY-5a7429cb'
VENDOR = ('bootstrap.bundle.min.js', 'bootstrap.min.css', 'xterm.js', 'xterm.css', 'addon-fit.js')
FEATURES = ['cluster_9E3B6A51C2D8', 'files_05E9C8A1D73B', 'idrive_4C1B7E52A9D3', 'menu_7C2E90B5D416',
            'route_6D2A94F17C3B', 'stats_8A2F51C07E64', 'terminal_B37D90E4126F']
FORBIDDEN = [r'github\.com', r'valinet', r'nbt-aacp', r'\bDIRTY\b', r'\bCLEAN\b', r'\b[0-9a-f]{8}\b(?<![0-9]{8})',
             r'/workspace', r'qnx-build', r'fetched-\d', r'\bfeature/']
# the only external addresses of the web files: the Route tab's online map tiles and route service (no local copy exists; nothing else needs them)
EXTERNAL_ALLOWED = {'static/licenses.html': ['https://github.com/Sq00ky/Supra-iDrive6-Android-Auto'],   # text of a required notice, never fetched
                    'static/route_6D2A94F17C3B.js': ['https://tile.openstreetmap.org/', 'https://www.openstreetmap.org/copyright', 'https://router.project-osrm.org/']}


def tr_table(lang):
    table = {}
    if lang:
        for p in (LANG / lang).glob('*.json'):
            table.update(json.loads(p.read_text(encoding='utf-8')))
    return table


def tokens(lang):
    """The C++ side of pageHtml(), with a DIRTY technical version in the slot files."""
    t = {'_productName': NAME, '_productTagline': pi.PRODUCT_TAGLINE, '_contact': pi.CONTACT,
         '_userVersion': pi.user_version(TECH), '_systemUptime': 'Uptime: 00 day(s)', '_appName': 'iDrive',
         '_vendorName': 'BMW', '_packageVersion': pi.user_version(TECH) + ' (slot-b)',
         '_slota': pi.user_version('2026.12.31-FINAL-d81c74eb-WIFI'), '_slotb': pi.user_version(TECH) + ' - running now',
         '_streamAddress': 'stream', '_languageOptions': '<option value="en-US">English</option>',
         '_additionalStylesheets': '<link rel="stylesheet" href="/static/joystick.css" />\n<link rel="stylesheet" href="/static/xterm.css" />\n'
                                   '<link rel="stylesheet" href="/static/leaflet/leaflet.css" />',
         '_additionalScripts': '<script src="/static/xterm.js"></script>\n<script src="/static/leaflet/leaflet.js"></script>',
         '_additionalNavs': '', '_additionalTabs': ''}
    return t


def render(text, lang, extra=None):
    t = tokens(lang)
    t.update(extra or {})
    table = tr_table(lang)

    def sub(m):
        k = m.group(1)
        if k in t:
            return t[k]
        return 'x' if k.startswith('_') else table.get(k, k)
    for _ in range(3):   # the navs and tabs are in the page's tokens: a second pass, as the server's
        text = re.sub(r'\[\[(.*?)\]\]', sub, text)
    return text


def page(lang):
    navs = tabs = ''
    for f in FEATURES:
        navs += (WWW / ('default_navs_%s.html' % f)).read_text(encoding='utf-8')
        tabs += (WWW / ('default_tabs_%s.html' % f)).read_text(encoding='utf-8')
    return render((WWW / 'default.html').read_text(encoding='utf-8'), lang, {'_additionalNavs': navs, '_additionalTabs': tabs})


def own_web_files():
    return [p for p in sorted(WWW.rglob('*')) if p.is_file() and p.suffix in ('.html', '.js', '.css')
            and p.name not in VENDOR and 'leaflet' not in p.parts and 'fa' not in p.parts]


class WebPage(unittest.TestCase):
    pages = {l: page(l) for l in ('', 'ro-RO')}

    def test_exact_product_name(self):
        for lang, html in self.pages.items():
            self.assertIn('<title>%s</title>' % NAME, html)
            self.assertIn('<h4>%s</h4>' % NAME, html)
            self.assertIn('alt="%s"' % NAME, html)
            self.assertIn(pi.PRODUCT_TAGLINE, html)
            self.assertIn('@mrSlaider', html)

    def test_no_alternative_names(self):
        for path in [p for p in own_web_files() if p.name != 'licenses.html'] + sorted(LANG.rglob('*.json')):
            text = path.read_text(encoding='utf-8')
            for bad in ('NBT Android Auto', 'NBT-AAD', 'Valentin'):
                self.assertNotIn(bad, text, '%s names the product %r' % (path.relative_to(ROOT), bad))

    def test_no_provenance_in_normal_ui(self):
        for lang, html in self.pages.items():
            for pattern in FORBIDDEN:
                m = re.search(pattern, html)
                self.assertIsNone(m, 'rendered %r page shows %r' % (lang, m and m.group(0)))
            self.assertNotIn('[[_', html, 'an unfilled token')
            self.assertNotIn('NBT Android Auto', html)

    def test_about_shows_clean_version(self):
        html = self.pages['']
        self.assertIn('Version: 2027.01.01<br/>', html)
        self.assertIn('Installed package: 2027.01.01 (slot-b)', html)
        self.assertNotIn('FINAL', html)
        self.assertIn('href="/static/licenses.html"', html)

    def test_every_token_has_a_value_in_the_server(self):
        cpp = (ROOT / 'src/remote/nbt_remote.cpp').read_text(encoding='utf-8')
        used = set(re.findall(r'\[\[(_\w+)\]\]', (WWW / 'default.html').read_text(encoding='utf-8')))
        for f in WWW.glob('default_*.html'):
            used |= set(re.findall(r'\[\[(_\w+)\]\]', f.read_text(encoding='utf-8')))
        for name in used:
            self.assertTrue('t["%s"]' % name in cpp or '"%s"' % name in cpp or name in ('_slota', '_slotb'), 'token %s is never set by nbt_remote.cpp' % name)
        self.assertIn('Str("_slot") + x', cpp)
        self.assertNotIn('github.com', cpp)
        self.assertNotIn('_proj_', cpp)

    def test_navigation_and_controls_intact(self):
        html = self.pages['']
        for tab in ('updates', 'password', 'language', 'about'):
            self.assertIn('id="%s-tab"' % tab, html)
        for label in ('Live view', 'Statistics', 'Terminal', 'Files', 'Settings', 'Route', 'Cluster', 'Updates', 'Password',
                      'Language', 'Information'):
            self.assertRegex(html, r'>\s*(<[^>]+>\s*)*%s\s*<' % label, label)
        for control in ('onclick="reboot()"', 'onclick="logOut()"', 'id="updateSlot"', 'id="updateUninstall"', 'id="updateReboot"',
                        'id="updateButton"', 'id="languageSelect"', 'id="currentPassword"'):
            self.assertIn(control, html)

    def test_assets_resolve_locally_and_offline(self):
        refs = set()
        for lang, html in self.pages.items():
            refs |= set(re.findall(r'(?:src|href)="([^"#]+)"', html))
        for p in own_web_files():
            text = p.read_text(encoding='utf-8')
            if p.suffix in ('.css', '.html'):
                refs |= set(re.findall(r'url\(["\']?([^)"\']+)', text))
            refs |= set(re.findall(r'["\'](/static/[\w./-]+\.(?:js|css|png|svg|woff2?))["\']', text))
        self.assertTrue(refs)
        for r in sorted(refs):
            if r.startswith('/static/default.js'):
                continue   # made by the server out of index.js and the feature scripts
            if r in ('/',) or r.startswith(('data:', '/stream/')):   # the stream is made by the server
                continue
            self.assertFalse(r.startswith(('http:', 'https:', '//')), 'external asset %s' % r)
            self.assertTrue((WWW / r.lstrip('/')).is_file(), 'referenced asset %s does not exist' % r)
        for p in own_web_files():
            rel = p.relative_to(WWW).as_posix()
            text = p.read_text(encoding='utf-8')
            for url in re.findall(r'https?://[^\s"\'<>)]+', text):
                allowed = any(url.startswith(a) for a in EXTERNAL_ALLOWED.get(rel, []))
                self.assertTrue(allowed, '%s contacts %s' % (rel, url))
        used = ' '.join(p.read_text(encoding='utf-8') for p in own_web_files())
        css = (WWW / 'static/fa/css/all.min.css').read_text(encoding='utf-8')
        for f in re.findall(r'url\(([^)]+)\)', css):
            f = f.strip('"\'').split('?')[0].split('#')[0]
            unused = ('brands' in f and 'fa-brands' not in used) or ('v4compat' in f and 'fa-v4' not in used)
            if not f.startswith('data:') and not unused and f.endswith('.woff2'):   # a font file the page never asks for need not ship
                self.assertTrue((WWW / 'static/fa/css' / f).resolve().is_file(), 'Font Awesome font %s' % f)

    def test_logo_is_a_valid_local_svg(self):
        svg = WWW / 'static/logo.svg'
        root = ET.parse(svg).getroot()
        self.assertTrue(root.tag.endswith('svg'))
        self.assertIn(NAME, svg.read_text(encoding='utf-8'))
        self.assertFalse(re.search(r'(xlink:)?href="http|<image', svg.read_text(encoding='utf-8')))
        self.assertFalse((WWW / 'static/logo.png').exists())


class Localization(unittest.TestCase):
    def test_json_valid_and_same_files(self):
        langs = [d.name for d in LANG.iterdir() if d.is_dir()]
        self.assertIn('en-US', langs)
        base = sorted(p.name for p in (LANG / 'en-US').glob('*.json'))
        for l in langs:
            self.assertEqual(sorted(p.name for p in (LANG / l).glob('*.json')), base, l)
            for p in (LANG / l).glob('*.json'):
                json.loads(p.read_text(encoding='utf-8'))
        json.loads((LANG / 'map.json').read_text(encoding='utf-8'))

    def test_romanian_has_the_new_texts_and_no_dead_provenance_keys(self):
        ro = tr_table('ro-RO')
        for k in ('Contact', 'Version', 'Licenses'):
            self.assertIn(k, ro)
        for k in ('Repo', 'Commit', 'Compiled'):
            self.assertNotIn(k, ro)

    def test_every_page_text_is_translated(self):
        ro = tr_table('ro-RO')
        missing = []
        for f in [WWW / 'default.html']:
            for k in re.findall(r'\[\[(.*?)\]\]', f.read_text(encoding='utf-8')):
                if not k.startswith('_') and k not in ro:
                    missing.append(k)
        self.assertEqual(sorted(set(missing)), [], 'page texts without a Romanian text')

    def test_hmi_english_and_german_have_the_same_text_ids(self):
        src = (IDRIVE / 'make_aa_entry_resources.py').read_text(encoding='utf-8')
        ns = {}
        exec(compile(src[src.index('GERMAN = {'):src.index('ENGLISH = {')], 'g', 'exec'), ns)
        exec(compile(src[src.index('ENGLISH = {'):src.index('\nfor texts, row in')], 'e', 'exec'), ns)
        de, en = set(ns['GERMAN']), set(ns['ENGLISH'])
        self.assertEqual(sorted(en ^ de), [], 'text ids only in one language')
        for i in (145, 146, 147):
            self.assertTrue(ns['ENGLISH'][i] and ns['GERMAN'][i])
        self.assertEqual(ns['ENGLISH'][145], NAME)
        self.assertEqual(ns['GERMAN'][145], NAME)


class Hmi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        subprocess.run([sys.executable, str(IDRIVE / 'make_aa_entry_resources.py'), cls.tmp.name], check=True,
                       stdout=subprocess.DEVNULL)
        cls.out = Path(cls.tmp.name)
        cls.root = ET.parse(cls.out / 'NbtAndroidAuto.xml').getroot()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_xml_ids_unique(self):
        r = self.root
        states = [e.get('id') for e in r.iter('hmiState')]
        comps = [e.get('id') for e in r.iter() if e.tag in ('label', 'button', 'checkbox', 'gauge', 'list')]
        models = [e.get('id') for e in r.iter() if e.tag.endswith('Model') and e.get('id')]
        for name, ids in (('states', states), ('components', comps), ('models', models)):
            self.assertEqual(len(ids), len(set(ids)), 'duplicate %s ids' % name)
        self.assertEqual(self.root.find('.//raDataModel[@id="1035"]') is not None, True)

    def test_about_page(self):
        about = [e for e in self.root.iter('hmiState') if e.get('id') == '52'][0]
        texts = [e.get('text') for e in about.iter() if e.tag in ('label', 'button')]
        self.assertEqual(texts[:4], [NAME, pi.PRODUCT_TAGLINE, 'Contact: ' + pi.CONTACT, 'Version:'])
        self.assertIn('Slot A (in use):', texts)
        self.assertIn('Slot B:', texts)
        self.assertIn('Reboot and use slot B', texts)
        models = {e.get('id') for e in self.root.iter() if e.tag.endswith('Model')}
        for label in about.iter('label'):
            self.assertIn(label.get('model'), models)

    def test_functional_pages_kept(self):
        texts = {e.get('text') for e in self.root.iter() if e.get('text')}
        for t in ('Connections', 'Wired (uses USB)', 'Wireless (uses Bluetooth and Wi-Fi)', 'Remote Access',
                  'Enable SSH and SFTP', 'Enable Web Server', 'Reconnect Android Auto', 'Reboot head unit and use slot B?',
                  'Wi-Fi adapter: (not found)', 'System', 'About', 'Manage Bluetooth devices'):
            self.assertIn(t, texts)

    def test_no_provenance_in_any_hmi_text(self):
        blobs = [(self.out / 'NbtAndroidAuto.xml').read_text(encoding='utf-8')]
        for z in self.out.glob('*.zip'):
            with zipfile.ZipFile(z) as zf:
                blobs += [zf.read(n).decode('utf-8', 'replace') for n in zf.namelist()]
        for blob in blobs:
            for pattern in FORBIDDEN[:5] + FORBIDDEN[6:]:
                self.assertIsNone(re.search(pattern, re.sub(r'<!--.*?-->', '', blob, flags=re.S)), pattern)
        self.assertNotIn('All rights reserved', blobs[0])

    def test_texts_zip_has_the_name(self):
        z = zipfile.ZipFile(self.out / 'NbtAndroidAuto_ALL_Texts.zip')
        joined = '\n'.join(z.read(n).decode('utf-8', 'replace') for n in z.namelist())
        self.assertIn(NAME, joined)
        self.assertIn('Contact: @mrSlaider', joined)
        self.assertNotIn('NBT AACP, CarPlay', joined)

    def test_user_version_host_test(self):
        subprocess.run(['g++', '-Wall', '-I' + str(IDRIVE), str(IDRIVE / 'test_user_version_host.cpp'), '-o', '/tmp/nbt_uv_test'], check=True)
        self.assertIn(b'ok', subprocess.run(['/tmp/nbt_uv_test'], check=True, stdout=subprocess.PIPE).stdout)

    def test_about_code_uses_user_version(self):
        cpp = (IDRIVE / 'aa_entry_plugin.cpp').read_text(encoding='utf-8')
        self.assertIn('userVersion(v)', cpp)
        self.assertIn('kAboutVersionModel', cpp)
        self.assertIn('userVersion(v);', (IDRIVE / 'settings.hpp').read_text(encoding='utf-8'))


class Version(unittest.TestCase):
    def test_one_source(self):
        v = pi.release_version()
        self.assertRegex(v, pi.RELEASE_RE)
        import make_payload
        self.assertTrue(make_payload.build_version().startswith(v))
        src = (ROOT / 'scripts/build_usb_release.py').read_text(encoding='utf-8')
        self.assertIn('release_version()', src)

    def test_user_version(self):
        for tech, want in ((TECH, '2027.01.01'), ('2026.12.31-FINAL-d81c74eb-WIFI', '2026.12.31'),
                           ('2027.01.01-FINAL-aaaaaaaa+CLEAN', '2027.01.01'), ('2026.12.07.17-b345a1ff+CLEAN', '2026.12.07.17')):
            self.assertEqual(pi.user_version(tech), want)
        self.assertEqual(pi.user_version(''), '-')

    def test_never_clean_for_uncommitted(self):
        import build_usb_release as b
        state = {'dirty': True, 'dirty_files': 2, 'short': 'abcdef12', 'fingerprint': '0badf00d', 'date': '2027.01.01'}
        self.assertIn('+DIRTY-0badf00d', b.make_version(state, 'FINAL', None, True))
        with self.assertRaises(b.ReleaseError):
            b.make_version(state, 'FINAL', '%s-FINAL-abcdef12+CLEAN' % pi.release_version(), True)
        state.update(dirty=False)
        self.assertTrue(b.make_version(state, 'FINAL', None, False).endswith('+CLEAN'))

    def test_update_log_shows_user_version(self):
        """update.hpp's log line, compiled: the release in the text, the technical version only in slot/version."""
        prog = ROOT / 'src/remote/test_remote_host.cpp'
        test = Path(tempfile.mkdtemp()) / 'uv.cpp'
        test.write_text('#include "update.hpp"\n#include <assert.h>\nint main(){assert(update::userVersion("%s")=="2027.01.01");'
                        'update::Package p; p.version="%s"; char b[300]; snprintf(b,sizeof b,"Package %%s, %%lu files",'
                        'update::userVersion(p.version).c_str(),1ul); assert(std::string(b)=="Package 2027.01.01, 1 files");'
                        'assert(update::userVersion("x")=="x"); return 0;}\n' % (TECH, TECH))
        r = subprocess.run(['g++', '-std=gnu++98', '-I' + str(ROOT / 'src/remote'), str(test), '-lz', '-o', str(test.with_suffix(''))],
                           stderr=subprocess.PIPE)
        if r.returncode != 0 and b'movdqu' in r.stderr:
            self.skipTest('host assembler cannot build sha256.hpp here')
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertEqual(subprocess.run([str(test.with_suffix(''))]).returncode, 0)
        src = (ROOT / 'src/remote/update.hpp').read_text(encoding='utf-8')
        self.assertIn('userVersion(p.version).c_str()', src)
        self.assertIn('put(base + "/slot/version", p.version', src)   # the technical one stays internal
        self.assertIn('"Package 2026.12.17, 5 files', prog.read_text(encoding='utf-8'))

    def test_installer_gui_names_and_versions(self):
        import nbt_aa_installer as t
        self.assertEqual(t.APP_NAME, NAME)
        for tech, want in ((TECH, '2027.01.01'), ('2026.12.31-FINAL-d81c74eb-WIFI', '2026.12.31'), ('?', '?'), ('', '-')):
            self.assertEqual(t.shown_version(tech), want)
            self.assertEqual(t.shown_version(tech), pi.user_version(tech) if tech else '-')
        src = (ROOT / 'installer/nbt_aa_installer.py').read_text(encoding='utf-8')
        for m in re.finditer(r"log\('(?:Package|update file)[^\n]*\n?[^\n]*", src):
            self.assertIn('shown_version(', m.group(0))
        self.assertNotRegex(src, r"(?i)messagebox\.\w+\([^)]*github")

    def test_route_degrades_offline(self):
        js = (WWW / 'static/route_6D2A94F17C3B.js').read_text(encoding='utf-8')
        self.assertIn('errorTileUrl: "data:', js)            # an unreachable tile server: blank tiles, no broken image
        self.assertIn('typeof L === "undefined"', js)        # no Leaflet: a message
        self.assertRegex(js, r'catch \(err\) \{\s*plan\.textContent = "\[\[No route:\]\]')   # OSRM unreachable: a message

    def test_technical_build_info_is_kept(self):
        cpp = (ROOT / 'src/remote/nbt_remote.cpp').read_text(encoding='utf-8')
        self.assertIn('/build-info.txt', cpp)
        self.assertIn('NBT_COMMIT', cpp)
        b = (ROOT / 'scripts/build_remote.py').read_text(encoding='utf-8')
        self.assertIn('+DIRTY', b)


class Licenses(unittest.TestCase):
    def test_notices_preserved(self):
        notice = (ROOT / 'NOTICE.md').read_text(encoding='utf-8')
        for must in ('NBT-AAD', 'nanaisu', 'Mbed TLS', 'FFmpeg', 'Dropbear', 'lwIP', 'Monocypher'):
            self.assertIn(must, notice)
        self.assertTrue((ROOT / 'LICENSE').is_file())
        self.assertTrue((ROOT / 'src/android_auto/LICENSE.NBT-AAD.md').is_file())
        self.assertTrue((WWW / 'static/fa/LICENSE.txt').is_file())
        self.assertTrue((WWW / 'static/leaflet/LICENSE').is_file())
        head = subprocess.run(['git', 'diff', '--quiet', 'HEAD', '--', 'NOTICE.md', 'LICENSE', 'LICENSE-GPL-3.0.txt'], cwd=ROOT)
        self.assertEqual(head.returncode, 0, 'NOTICE.md / LICENSE were changed')
        for f in (WWW / 'static/bootstrap.min.css', WWW / 'static/xterm.css', WWW / 'static/leaflet/leaflet.js'):
            self.assertRegex(f.read_text(encoding='utf-8', errors='replace')[:400], r'(?i)licen|copyright|\(c\)')

    def test_licenses_page(self):
        text = (WWW / 'static/licenses.html').read_text(encoding='utf-8')
        for must in (NAME, '@mrSlaider', 'nanaisu', 'Valentin Radu', 'Mbed TLS', 'FFmpeg', 'Dropbear', 'lwIP', 'Bootstrap',
                     'xterm.js', 'Leaflet', 'Font Awesome'):
            self.assertIn(must, text)
        self.assertNotIn('DIRTY', text)

    def test_pack_contents(self):
        import build_remote
        data, n = build_remote.pack()
        names = []
        i = 0
        while i < len(data):
            a = data.index(b'\n', i)
            b = data.index(b'\n', a + 1)
            size = int(data[a + 1:b])
            names.append(data[i:a].decode())
            i = b + 1 + size
        self.assertEqual(len(names), n)
        for must in ('wwwroot/static/logo.svg', 'wwwroot/static/licenses.html', 'wwwroot/default.html',
                     'wwwroot/static/fa/LICENSE.txt', 'wwwroot/static/leaflet/LICENSE'):
            self.assertIn(must, names)
        self.assertNotIn('wwwroot/static/logo.png', names)
        self.assertEqual(len(names), len(set(names)))
        print('pack: %d files, sha256 %s' % (n, hashlib.sha256(data).hexdigest()), file=sys.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=1)
