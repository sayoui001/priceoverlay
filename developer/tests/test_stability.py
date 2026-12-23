"""Strict unit and integration tests for stability fixes.

Run: python tests/test_stability.py
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock
from urllib.error import HTTPError

import cv2
import numpy as np

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent / 'src'))

import app
import expedition
import prices
import update

PNG_HEADER = b'\x89PNG\r\n\x1a\n' + b'\x00' * 32


class TestPricesStability(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)
        self._orig_dir = prices.DIR
        prices.DIR = self.dir
        self.addCleanup(setattr, prices, 'DIR', self._orig_dir)

    def test_save_creates_missing_nested_dirs_and_cleans_tmp(self):
        target = self.dir / 'nested' / 'ทดสอบ' / 'data.json'
        payload = b'{"ok": true}'
        prices.save(target, payload)
        self.assertEqual(target.read_bytes(), payload)
        self.assertFalse(target.with_name(target.name + '.tmp').exists())

    def test_save_overwrites_existing_file_atomically(self):
        target = self.dir / 'state.json'
        prices.save(target, b'old-content')
        prices.save(target, b'new-content')
        self.assertEqual(target.read_bytes(), b'new-content')
        self.assertFalse(target.with_name(target.name + '.tmp').exists())

    def test_fetch_icon_ignores_value_error_and_os_error_and_non_png(self):
        bad_redirect = 'https://web.poecdn.com/bad-redirect.png'
        net_fail = 'https://web.poecdn.com/net-fail.png'
        html_page = 'https://web.poecdn.com/html.png'
        good_png = 'https://web.poecdn.com/good.png'

        def fake_get(url, limit=prices.MAX_BYTES):
            if url == bad_redirect:
                raise ValueError('redirect to a server that is not allowed')
            if url == net_fail:
                raise OSError('connection reset')
            if url == html_page:
                return b'<!doctype html><html>error</html>'
            if url == good_png:
                return PNG_HEADER
            raise AssertionError(f'unexpected url: {url}')

        with mock.patch.object(prices, 'get', side_effect=fake_get):
            with ThreadPoolExecutor(4) as ex:
                list(ex.map(prices.fetch_icon, [bad_redirect, net_fail, html_page, good_png]))

        self.assertFalse(prices.icon_file(bad_redirect).exists())
        self.assertFalse(prices.icon_file(net_fail).exists())
        self.assertFalse(prices.icon_file(html_page).exists())
        self.assertTrue(prices.icon_file(good_png).exists())
        self.assertEqual(prices.icon_file(good_png).read_bytes(), PNG_HEADER)

    def test_fetch_icon_skips_download_when_cached(self):
        url = 'https://web.poecdn.com/cached.png'
        f = prices.icon_file(url)
        prices.save(f, PNG_HEADER)

        with mock.patch.object(prices, 'get', side_effect=AssertionError('must not download cached icon')):
            prices.fetch_icon(url)

        self.assertEqual(f.read_bytes(), PNG_HEADER)

    def test_allowed_and_redirect_rules(self):
        for bad in (
            'http://web.poecdn.com/a.png',
            'https://example.com/a.png',
            'file:///C:/Windows/win.ini',
            'https://web.poecdn.com@example.com/a',
            'https://web.poecdn.com.example.com/a',
        ):
            self.assertFalse(prices.allowed(bad), bad)
            with self.assertRaises(ValueError, msg=bad):
                prices.get(bad)
            with self.assertRaises(ValueError, msg=bad):
                prices.Redirect().redirect_request(None, None, 302, '', {}, bad)

        for host in prices.HOSTS:
            self.assertTrue(prices.allowed(f'https://{host}/path'), host)


class TestUpdateStability(unittest.TestCase):
    def _release_json(self, tag='v9.0.0', assets=None):
        body = {'tag_name': tag, 'assets': [] if assets is None else assets}
        return json.dumps(body).encode()

    def _asset(self, name=update.ASSET, digest=None, url=None):
        if url is None:
            url = f'https://github.com/{update.REPO}/releases/download/v9.0.0/{update.ASSET}'
        item = {'name': name, 'browser_download_url': url}
        if digest is not None:
            item['digest'] = digest
        return item

    def test_check_returns_none_for_same_older_invalid_tag_and_404(self):
        for tag in ('v' + update.VERSION, 'v0.1.0', 'nightly'):
            with mock.patch.object(prices, 'get', return_value=self._release_json(tag=tag)):
                self.assertIsNone(update.check(), tag)

        err = HTTPError('https://api.github.com', 404, 'Not Found', {}, io.BytesIO(b''))
        with mock.patch.object(prices, 'get', side_effect=err):
            self.assertIsNone(update.check())

    def test_check_rejects_missing_asset_and_bad_digests(self):
        with mock.patch.object(prices, 'get', return_value=self._release_json(assets=[self._asset(name='other.zip')])):
            with self.assertRaises(ValueError):
                update.check()

        for bad_digest in (
            None,
            '',
            'md5:' + 'a' * 32,
            'sha256:' + 'a' * 63,
            'sha256:' + 'a' * 65,
            'sha256:' + 'g' * 64,
            'a' * 64,
        ):
            assets = [self._asset(digest=bad_digest)]
            with mock.patch.object(prices, 'get', return_value=self._release_json(assets=assets)):
                with self.assertRaises(ValueError, msg=repr(bad_digest)):
                    update.check()

    def test_check_normalizes_uppercase_digest_and_install_swaps_files(self):
        new_exe = b'new-priceoverlay-binary'
        sha_upper = hashlib.sha256(new_exe).hexdigest().upper()
        release = self._release_json(assets=[self._asset(digest='sha256:' + sha_upper)])

        def fake_get(url, limit=0):
            return release if 'api.github.com' in url else new_exe

        with mock.patch.object(prices, 'get', side_effect=fake_get):
            info = update.check()
            self.assertEqual(info['sha256'], sha_upper.lower())

            with tempfile.TemporaryDirectory() as d:
                orig = update.EXE, update.OLD, update.NEW
                try:
                    update.EXE, update.OLD, update.NEW = (pathlib.Path(d, n) for n in ('a.exe', 'a.old', 'a.new'))
                    update.EXE.write_bytes(b'old-binary')

                    # Bad checksum and wrong repo URL must fail without touching EXE
                    for bad in ({**info, 'sha256': '0' * 64}, {**info, 'url': 'https://github.com/other/repo/releases/download/a.exe'}):
                        with self.assertRaises(ValueError):
                            update.install(bad)
                        self.assertEqual(update.EXE.read_bytes(), b'old-binary')
                        self.assertFalse(update.OLD.exists())
                        self.assertFalse(update.NEW.exists())

                    # Uppercase hash passed directly to install() must also pass
                    update.install({**info, 'sha256': sha_upper})
                    self.assertEqual(update.EXE.read_bytes(), new_exe)
                    self.assertEqual(update.OLD.read_bytes(), b'old-binary')
                    self.assertFalse(update.NEW.exists())
                finally:
                    update.EXE, update.OLD, update.NEW = orig


class TestExpeditionOpenBounds(unittest.TestCase):
    def setUp(self):
        self.book = expedition.Book({})
        self.book.resize(1080)

    def test_open_rejects_none_wrong_dims_and_undersized_images(self):
        self.assertIs(self.book.open(None), False)
        self.assertIs(self.book.open(np.zeros((200, 200), np.uint8)), False)
        self.assertIs(self.book.open(np.zeros((0, 0, 3), np.uint8)), False)
        self.assertIs(self.book.open(np.zeros((10, 10, 3), np.uint8)), False)
        self.assertIs(self.book.open(np.zeros((50, 50, 3), np.uint8)), False)
        self.assertIs(self.book.open(np.zeros((100, 400, 3), np.uint8)), False)

    def test_open_handles_small_resolution_without_negative_slice(self):
        for h in (400, 600, 720):
            self.book.resize(h)
            x0, y0, x1, y1 = self.book.area()
            blank = np.full((y1 - y0, x1 - x0, 3), 80, np.uint8)
            self.assertIs(self.book.open(blank), False, f'h={h}')
            tiny = np.full((max(1, (y1 - y0) // 10), max(1, (x1 - x0) // 2), 3), 80, np.uint8)
            self.assertIs(self.book.open(tiny), False, f'tiny h={h}')

    def test_open_matches_real_book_sample_and_returns_python_bool(self):
        snip = cv2.imread(str(HERE / 'samples' / 'book.png'))
        self.assertIsNotNone(snip)
        screen = np.zeros((1080, 1920, 3), np.uint8)
        screen[57:57 + snip.shape[0], 3:3 + snip.shape[1]] = snip

        self.book.resize(1080)
        x0, y0, x1, y1 = self.book.box()
        crop = screen[y0:y1, x0:x1]
        self.assertIs(self.book.open(crop), True)
        self.assertIs(self.book.open(np.full_like(crop, 90)), False)


class _DummyWidget:
    def __init__(self):
        self._cfg = {'text': '', 'fg': '', 'bg': '', 'activebackground': '', 'state': 'normal', 'values': []}
        self._value = ''

    def __getitem__(self, key):
        return self._cfg[key]

    def __setitem__(self, key, value):
        self._cfg[key] = value

    def set(self, value):
        self._value = value

    def get(self):
        return self._value

    def configure(self, **kwargs):
        self._cfg.update(kwargs)


class _DummyReader:
    def __init__(self, divine=50.0):
        self.divine = divine
        self.h = None


class _DummyOverlay:
    def __init__(self):
        self.reader = None
        self.on = True
        self.status = 'wait'
        self.count = 0


class _DummyRoot:
    def after(self, *_):
        pass


class TestAppPriceTimestampCaching(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._orig_dir = prices.DIR
        prices.DIR = pathlib.Path(self.tmp.name)
        self.addCleanup(setattr, prices, 'DIR', self._orig_dir)

        self.a = app.App.__new__(app.App)
        self.a.root = _DummyRoot()
        self.a.unlock = lambda: None
        self.a.overlay = _DummyOverlay()
        self.a.league = 'standard'
        self.a.names = {'Standard': 'standard', 'Hardcore': 'hardcore'}
        self.a.busy = False
        self.a.done = None
        self.a.failed = False
        self.a.progress = ''
        self.a.due = float('inf')
        self.a.version_due = float('inf')
        self.a.tried = -app.RETRY
        self.a.new = None
        self.a.whatsnew = None
        self.a.version = 'latest'
        self.a.price_at = None
        for attr in ('head', 'sub', 'switch', 'price', 'again', 'ver', 'box'):
            setattr(self.a, attr, _DummyWidget())

    def test_poll_caches_mtime_and_show_survives_deleted_file(self):
        f = prices.price_file('standard')
        prices.save(f, b'{}')
        expected_mtime = f.stat().st_mtime
        expected_text = time.strftime('%d/%m %H:%M', time.localtime(expected_mtime))

        self.a.done = ('standard', self.a.names, _DummyReader(42.5), True)
        self.a.poll()
        self.assertEqual(self.a.price_at, expected_mtime)

        # Delete the file after poll() completed; show() must NOT crash or re-stat
        f.unlink()
        with mock.patch.object(prices, 'price_file', side_effect=AssertionError('show() must not stat price file')):
            self.a.show()
            self.a.show()

        self.assertIn('1 Divine = 42.5 chaos', self.a.price['text'])
        self.assertIn(expected_text, self.a.price['text'])

    def test_poll_handles_missing_price_file_gracefully(self):
        self.a.done = ('standard', self.a.names, _DummyReader(10.0), False)
        self.a.poll()
        self.assertIsNone(self.a.price_at)
        self.a.show()
        self.assertIn('?', self.a.price['text'])

    def test_choose_clears_cached_mtime_and_reader(self):
        self.a.price_at = 123456.0
        self.a.overlay.reader = _DummyReader(10.0)
        self.a.box.get = lambda: 'Hardcore'
        self.a.box.selection_clear = lambda: None
        self.a.start = lambda: None

        self.a.choose(None)
        self.assertEqual(self.a.league, 'hardcore')
        self.assertIsNone(self.a.price_at)
        self.assertIsNone(self.a.overlay.reader)


if __name__ == '__main__':
    unittest.main(verbosity=2)
