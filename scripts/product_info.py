# SPDX-License-Identifier: GPL-3.0-only
"""The one place the product's name and release number come from (Stage 2).

    VERSION (repository root)   the human-readable release, e.g. 2027.01.01: what the user sees (iDrive About, web page)
    technical version           <VERSION>-<label>-<commit8>+CLEAN | +DIRTY-<fingerprint>: what the installer writes to
                                slot-?/version to tell builds apart; it never appears in a normal screen

user_version() turns the second into the first, the same rule as src/idrive/settings.hpp userVersion() and
src/remote/nbt_remote.cpp userVersion() (up to the first '-', '+' or blank).
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRODUCT_NAME = 'NBT AACP by Slaider'
PRODUCT_TAGLINE = 'CarPlay and Android Auto for BMW NBT'
CONTACT = '@mrSlaider'
RELEASE_RE = r'^\d{4}\.\d{2}\.\d{2}(\.\d+)?$'


def release_version(root=ROOT):
    text = (Path(root) / 'VERSION').read_text(encoding='ascii').strip()
    if not re.match(RELEASE_RE, text):
        raise ValueError('VERSION %r is not YYYY.MM.DD[.N]' % text)
    return text


def user_version(technical):
    m = re.match(r'[^-+\s]+', technical.strip())
    return m.group(0) if m else '-'
