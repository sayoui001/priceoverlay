"""Strict unit tests for bounded file logging.

Run: python tests/test_logging.py
"""
import logging
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent / 'src'))

import app
import log
import overlay
import prices


class TestFileLogging(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)
        self.addCleanup(self._cleanup_handlers)

    @staticmethod
    def _cleanup_handlers():
        root = logging.getLogger('priceoverlay')
        for h in list(root.handlers):
            root.removeHandler(h)
            h.close()

    def test_setup_creates_utf8_log_file_in_nested_thai_folder(self):
        folder = self.dir / 'ล็อก' / 'nested'
        handler = log.setup(folder)
        self.assertIsNotNone(handler)

        log.get('app').warning('ทดสอบ error %s', 'เชื่อมต่อไม่ได้')
        handler.flush()

        path = folder / log.FILE_NAME
        self.assertTrue(path.exists())
        text = path.read_text(encoding='utf-8')
        self.assertIn('WARNING priceoverlay.app: ทดสอบ error เชื่อมต่อไม่ได้', text)

    def test_setup_replaces_previous_handlers_without_duplicate_lines(self):
        log.setup(self.dir)
        handler = log.setup(self.dir)
        self.assertEqual(len(logging.getLogger('priceoverlay').handlers), 1)

        log.get('overlay').warning('single entry')
        handler.flush()

        lines = (self.dir / log.FILE_NAME).read_text(encoding='utf-8').strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn('single entry', lines[0])

    def test_setup_rotates_log_file_to_bound_disk_usage(self):
        with mock.patch.object(log, 'MAX_BYTES', 256):
            handler = log.setup(self.dir)
            logger = log.get('prices')
            for i in range(12):
                logger.warning('entry %02d ' + 'x' * 60, i)
            handler.flush()

        main_file = self.dir / log.FILE_NAME
        backup_file = self.dir / (log.FILE_NAME + '.1')
        self.assertTrue(main_file.exists())
        self.assertTrue(backup_file.exists())
        self.assertLessEqual(main_file.stat().st_size, 512)
        self.assertLessEqual(backup_file.stat().st_size, 512)

    def test_setup_falls_back_gracefully_when_folder_is_a_file(self):
        blocker = self.dir / 'not-a-dir'
        blocker.write_text('x', encoding='utf-8')

        handler = log.setup(blocker)
        self.assertIsNone(handler)
        # Logging must not crash even when file handler could not be created
        log.get('app').warning('should not raise')

    def test_modules_log_failures_to_configured_file(self):
        handler = log.setup(self.dir)

        a = app.App.__new__(app.App)
        a.new = {'tag': 'v9.0.0'}
        with mock.patch.object(app.update, 'check', side_effect=RuntimeError('github down')):
            a.look()
        self.assertEqual(a.version, 'unknown')

        with mock.patch.object(app.update, 'install', side_effect=ValueError('bad sha')):
            a.install()
        self.assertEqual(a.version, 'failed')

        ov = overlay.Overlay.__new__(overlay.Overlay)
        ov.root = mock.Mock()
        ov.down = False
        ov.next = 0
        ov.draw = mock.Mock()
        ov.tick = mock.Mock(side_effect=OSError('screen locked'))
        with mock.patch.object(overlay.user32, 'GetAsyncKeyState', return_value=0):
            ov.loop()
        self.assertEqual(ov.status, 'error')

        handler.flush()
        text = (self.dir / log.FILE_NAME).read_text(encoding='utf-8')
        self.assertIn('version check failed: github down', text)
        self.assertIn('update failed: bad sha', text)
        self.assertIn('screen grab failed: screen locked', text)

    def test_prices_load_logs_fallback_warning(self):
        handler = log.setup(self.dir)
        orig_dir = prices.DIR
        prices.DIR = self.dir
        self.addCleanup(setattr, prices, 'DIR', orig_dir)

        cache_file = prices.price_file('standard')
        cache_file.write_text('{}', encoding='utf-8')
        with mock.patch.object(prices, 'get', side_effect=OSError('timeout')):
            result = prices.load(league='standard')

        self.assertEqual(result, {})
        handler.flush()
        text = (self.dir / log.FILE_NAME).read_text(encoding='utf-8')
        self.assertIn('price download failed, using the copy from', text)
        self.assertIn('timeout', text)


if __name__ == '__main__':
    unittest.main(verbosity=2)
