"""Self-update of the .exe from this project's GitHub releases. Installs only when the user clicks the button."""
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

import prices

VERSION = '1.4.0'       # the release tag must be the same with a v in front
REPO = 'drydream/priceoverlay'
PAGE = f'https://github.com/{REPO}/releases/latest'
ASSET = 'PriceOverlay.exe'
MAX_EXE = 200_000_000
FROZEN = getattr(sys, 'frozen', False)
EXE = pathlib.Path(sys.executable)
UNPACKED = pathlib.Path(getattr(sys, '_MEIPASS', EXE.parent))
SINGLE = FROZEN and UNPACKED.parent != EXE.parent      # the one-file program; the zipped folder cannot swap itself
OLD, NEW = EXE.with_name(EXE.name + '.old'), EXE.with_name(EXE.name + '.new')
UPDATED = SINGLE and OLD.exists()      # install() left the previous version: this start comes right after an update; clean() deletes it


def number(tag):
    m = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)', tag)
    return tuple(map(int, m.groups())) if m else (0,)


def check():
    """{tag, url, sha256, notes} of a newer release, or None."""
    try:
        r = json.loads(prices.get(f'https://api.github.com/repos/{REPO}/releases/latest'))
    except prices.HTTPError as e:
        if e.code == 404:       # nothing released yet
            return None
        raise
    if number(r['tag_name']) <= number(VERSION):
        return None
    a = next((a for a in r.get('assets', []) if a.get('name') == ASSET), None)
    if not a:
        raise ValueError(f'missing release asset: {ASSET}')
    digest = a.get('digest')
    if not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-fA-F]{64}', digest):
        raise ValueError(f'invalid checksum digest for {ASSET}')
    return {'tag': r['tag_name'], 'url': a['browser_download_url'], 'sha256': digest.removeprefix('sha256:').lower(),
            'notes': plain(r.get('body'))}


def notes():
    """Release notes of this version, for the window after an update."""
    return plain(json.loads(prices.get(f'https://api.github.com/repos/{REPO}/releases/tags/v{VERSION}')).get('body'))


def plain(body):
    return re.sub(r'\*\*|`|^#+ ', '', body or '', flags=re.M).replace('\r', '').strip()[:1500]


def install(new):
    """Download, compare with the checksum GitHub gives, then swap the files. Windows lets a running .exe be renamed, not replaced."""
    if not new['url'].startswith(f'https://github.com/{REPO}/releases/download/'):
        raise ValueError('unexpected download address: ' + new['url'])
    data = prices.get(new['url'], MAX_EXE)
    if hashlib.sha256(data).hexdigest() != new['sha256'].lower():
        raise ValueError('checksum does not match')
    NEW.write_bytes(data)
    try:
        EXE.replace(OLD)
    except OSError:
        NEW.unlink(missing_ok=True)
        raise
    try:
        NEW.replace(EXE)
    except OSError:
        OLD.replace(EXE)
        NEW.unlink(missing_ok=True)
        raise


def restart():
    # without this variable the new program would use the unpacked files of this one
    subprocess.Popen([str(EXE)], env={**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'}, cwd=EXE.parent)


def clean():
    """Delete unpacked files left by a crash, and the previous version; it may still be closing."""
    if SINGLE:
        for d in UNPACKED.parent.glob('_MEI*'):
            try:
                if UNPACKED.parent.name == 'run' and d != UNPACKED and time.time() - d.stat().st_mtime > 3600:
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                continue
        for _ in range(30):
            try:
                OLD.unlink(missing_ok=True)
                return
            except OSError:
                time.sleep(1)
