# SPDX-License-Identifier: GPL-3.0-only
"""Authoritative inventory of the USB update package (UPD12345.BIN).

One place for every list the USB pipeline checks; the installer's release gate, the independent verifier
(installer/verify_usb_package.py), the release entry point (scripts/build_usb_release.py) and the tests all import it.
The lists are derived from:
  * installer/make_payload.py  (what a --built payload contains: FILES + the optional additions),
  * src/srm/aa_service.h       (aa_svc_dir_complete(): the 22 names the boot service requires, non-empty),
  * the release manifests in releases/ and release/ of 2026-12-30/31 (38 slot files incl. version, 5 rt files).
A change to any list is a change to every check at once; installer/test_usb_release.py fails when this module and
aa_service.h / make_payload.py disagree.
Standard library only (the verifier must not depend on the installer it verifies)."""

SWIP_PREFIX = 'SWIP_000014AF_002_255_077.xml'
SWIP_IDENT = '423/114'
SWIP_LINK_TARGET = '/var'
SWIP_MTIME = 1735689600                 # 2025-01-01 00:00:00 UTC, fixed: the archive is reproducible
USB_BIN = 'UPD12345.BIN'

RT_DIR = '/var/opt/hmi/data/rw/NbtAndroidAutoRT'
PLUGIN_DIR = '/var/opt/hmi/data/rw/Plugins/NbtAndroidAuto'
UPDATE_DIR = '/var/opt/hmi/data/rw/NbtAndroidAutoUpdate'
SRM_DIR = '/var/opt/sys'

# The names aa_svc_dir_complete() (on the car) and the installer's release gate both require, non-empty.
MANDATORY_SLOT_BINARIES = [
    'libNbtAndroidAutoMain.so', 'boot.sh',
    'native_service', 'oneplus_native',
    'nbt_knob', 'nbt_hwvideo', 'nbt_cluster', 'decode_runner',
    'accessory_window', 'fifo_http',
    'nbt_decoder', 'nbt_carplay',
    'nbt_wifi', 'nbt_btlink', 'nbt_iapgate',
    'nbt_remote', 'nbt_keygen', 'nbt_reset',
    'dropbear', 'sftp-server',
    'nbt_hmi_peek',
    'libnbt_a2i_shim.so',
]

# 2026-12-30: absent from the installed slot B of RC4 although the package carried them.
HISTORICAL_MISSING = ['nbt_remote', 'nbt_knob', 'nbt_cluster', 'nbt_hwvideo', 'decode_runner']

# (mode, origin, path relative to the origin). origin: programs = <build>/programs, resources = <build>/plugin-resources,
# repo = the checkout, local = <checkout>/local (owner-local, not committed), pem = the --pem-dir, generated = no file.
SLOT_FILES = {
    'native_service': ('700', 'programs', 'native_service'),
    'oneplus_native': ('700', 'programs', 'oneplus_native'),
    'nbt_knob': ('700', 'programs', 'nbt_knob'),
    'nbt_hwvideo': ('700', 'programs', 'nbt_hwvideo'),
    'decode_runner': ('700', 'programs', 'decode_runner'),
    'nbt_cluster': ('700', 'programs', 'nbt_cluster'),
    'nbt_remote': ('700', 'programs', 'nbt_remote'),
    'accessory_window': ('700', 'programs', 'accessory_window'),
    'fifo_http': ('700', 'programs', 'fifo_http'),
    'cert.pem': ('600', 'pem', 'cert.pem'),
    'key.pem': ('600', 'pem', 'key.pem'),
    'ca.pem': ('600', 'pem', 'ca.pem'),
    'boot.sh': ('700', 'repo', 'scripts/nbt-aa-boot.sh'),
    'restart.sh': ('700', 'repo', 'scripts/nbt-aa-restart.sh'),
    'web-server.sh': ('700', 'repo', 'scripts/nbt-web-server.sh'),
    'gpu-watch.sh': ('700', 'repo', 'scripts/nbt-gpu-watch.sh'),
    'a2i-shim.sh': ('700', 'repo', 'scripts/nbt-a2i-shim.sh'),
    'libNbtAndroidAutoMain.so': ('755', 'programs', 'libNbtAndroidAutoMain.so'),
    'NbtAndroidAuto.xml': ('644', 'resources', 'NbtAndroidAuto.xml'),
    'NbtAndroidAuto_ALL_Texts.zip': ('644', 'resources', 'NbtAndroidAuto_ALL_Texts.zip'),
    'NbtAndroidAuto_ALL_Images.zip': ('644', 'resources', 'NbtAndroidAuto_ALL_Images.zip'),
    'nbt_reset': ('700', 'programs', 'nbt_reset'),
    'nbt_hmi_peek': ('700', 'programs', 'nbt_hmi_peek'),
    'nbt_decoder': ('700', 'programs', 'nbt_decoder'),
    'nbt_notice.font': ('644', 'repo', 'src/android_auto/decoder/nbt_notice.font'),
    'nbt_carplay': ('700', 'programs', 'nbt_carplay'),
    'nbt_keygen': ('700', 'programs', 'nbt_keygen'),
    'dropbear': ('700', 'programs', 'dropbear'),
    'sftp-server': ('700', 'programs', 'sftp-server'),
    'dropbear.LICENSE': ('644', 'programs', 'dropbear.LICENSE'),
    'sftp-server.LICENCE': ('644', 'programs', 'sftp-server.LICENCE'),
    'nbt_wifi': ('700', 'programs', 'nbt_wifi'),
    'nbt_iapgate': ('700', 'programs', 'nbt_iapgate'),
    'nbt_btlink': ('700', 'programs', 'nbt_btlink'),
    'libnbt_a2i_shim.so': ('755', 'programs', 'libnbt_a2i_shim.so'),
    'libnbt_aa_hook.so': ('755', 'programs', 'libnbt_aa_hook.so'),
    'remote.conf': ('600', 'local', 'remote.conf'),          # owner credentials: never printed, never committed
    'version': ('644', 'generated', None),                    # "<version>\n"
}

# Shared runtime files (both slots): NbtAndroidAutoRT/<name>
RT_FILES = {
    'wifi.conf.default': ('644', 'repo', 'src/wifi/wifi.conf.default'),
    'wifi-firmware/rtl8821aufw.bin': ('644', 'local', 'wifi/rtl8821aufw.bin'),
    'wifi-firmware/rtl8821aufw.bin.licence.txt': ('644', 'local', 'wifi/rtl8821aufw.bin.licence.txt'),
    'wifi-firmware/rtw8822b_fw.bin': ('644', 'local', 'wifi/rtw8822b_fw.bin'),
    'wifi-firmware/rtw8822b_fw.bin.licence.txt': ('644', 'local', 'wifi/rtw8822b_fw.bin.licence.txt'),
}
RT_OPTIONAL = {'carplay.oem-icon.png': '644'}     # the owner's own picture, local/carplay.oem-icon.png

# The loader and its manifest (Plugins/NbtAndroidAuto)
PLUGIN_FILES = {
    'libNbtAndroidAuto.so': ('755', 'programs', 'libNbtAndroidAuto.so'),
    'NbtAndroidAuto.manifest': ('644', 'resources', 'NbtAndroidAuto.manifest'),
}

# Compatibility references (measured 2026-12-30/31 on the package that installed and ran): not universal.
REFERENCE_LOADER = {'size': 13261, 'cksum': 3286902679, 'note': 'v174-era loader, boot service without staging check'}
REFERENCE_MANIFEST = {'size': 1050, 'cksum': 2347461876, 'note': 'CRLF; LF form is 1026 bytes / cksum 314588330'}
REFERENCE_MANIFEST_LF = {'size': 1026, 'cksum': 314588330}

# Files that must never appear in a USB package (P0): SRM, OEM, slot A, system paths.
FORBIDDEN_PREFIXES = ('opt/sys/', 'var/opt/sys/', 'sys/', 'opt/hmi/data/rw/NbtAndroidAutoRT/',
                      'opt/hmi/data/rw/NbtAndroidAutoUpdate/sys/')
FORBIDDEN_SUBSTRINGS = ('slot-a', 'libnbt_aa_guard', 'srm.cfg')

WORKFLOWS = {
    # clean: stock NBT without AACP. Brings the loader + manifest (nothing else would apply the staged slot).
    'clean': {'loader': True, 'slot': 'b', 'request': 'install b\n'},
    # update: an installation whose loader already has the boot service. The loader and manifest are not touched.
    'update': {'loader': False, 'slot': 'b', 'request': 'install b\n'},
    'uninstall': {'loader': False, 'slot': None, 'request': 'uninstall\n'},
}

STAGE = 'opt/hmi/data/rw/NbtAndroidAutoUpdate/'     # inside the tar below SWIP_PREFIX/SWIP_IDENT/
PLUGIN_LIVE = 'opt/hmi/data/rw/Plugins/NbtAndroidAuto/'

VERSION_RE = r'^\d{4}\.\d{2}\.\d{2}(\.\d+)?-[A-Za-z0-9_.-]+\+(CLEAN|DIRTY)(-[0-9a-f]{8})?$'


def slot_file_names():
    return sorted(SLOT_FILES)


def expected_slot_count():
    return len(SLOT_FILES)        # 38 including version
