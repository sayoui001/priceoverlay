"""Strict tests for mss screen capture and skipping redundant Expedition grabs.

Run: python tests/test_capture.py
"""
import pathlib
import sys
import unittest
from unittest import mock

import cv2
import numpy as np

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent / 'src'))

import overlay


class _FakeSct:
    def __init__(self, frame_bgra=None):
        self.calls = []
        self.closed = 0
        self.frame_bgra = frame_bgra

    def grab(self, monitor):
        self.calls.append(monitor)
        if self.frame_bgra is not None:
            return self.frame_bgra
        return np.zeros((monitor['height'], monitor['width'], 4), dtype=np.uint8)

    def close(self):
        self.closed += 1


class _FakeBook:
    def box(self):
        return (10, 20, 110, 120)


class _FakeReader:
    def __init__(self, favours_open=False, favours_labels=None, expedition_labels=None):
        self.h = 1080
        self.book = _FakeBook()
        self.favours_open = False
        self._next_favours_open = favours_open
        self._favours_labels = favours_labels or []
        self._expedition_labels = expedition_labels or []
        self.favours_calls = 0
        self.expedition_calls = 0

    def resize(self, h):
        self.h = h

    def box(self):
        return (100, 150, 500, 450)

    def stash_box(self, parts):
        return None

    def favours(self, img):
        self.favours_calls += 1
        self.favours_open = self._next_favours_open
        return self._favours_labels

    def expedition(self, img):
        self.expedition_calls += 1
        return self._expedition_labels


class _FakeEvent:
    def __init__(self, widget):
        self.widget = widget


class TestOverlayCapture(unittest.TestCase):
    def _make_overlay(self, sct=None, reader=None):
        ov = overlay.Overlay.__new__(overlay.Overlay)
        ov.root = object()
        ov.sct = sct if sct is not None else _FakeSct()
        ov.reader = reader
        ov.on = True
        ov.parts = {}
        ov.status = 'nogame'
        ov.count = 0
        ov.drawn = []
        ov.draw = lambda origin, labels: ov.drawn.append((origin, labels))
        return ov

    def test_grab_converts_box_to_mss_dict_including_negative_coords(self):
        sct = _FakeSct()
        ov = self._make_overlay(sct=sct)

        img = ov.grab((-1920, -100, -1200, 600))
        self.assertEqual(sct.calls, [{'left': -1920, 'top': -100, 'width': 720, 'height': 700}])
        self.assertEqual(img.shape, (700, 720, 3))
        self.assertEqual(img.dtype, np.uint8)

    def test_grab_rejects_invalid_boxes_without_calling_sct(self):
        sct = _FakeSct()
        ov = self._make_overlay(sct=sct)

        for bad in ((10, 10, 10, 50), (10, 10, 50, 10), (100, 100, 50, 200), (100, 100, 200, 50)):
            with self.assertRaises(ValueError, msg=str(bad)):
                ov.grab(bad)
        self.assertEqual(sct.calls, [])

    def test_grab_preserves_bgr_channels_and_works_with_opencv(self):
        # BGRA: pixel (0,0) = Blue, (0,1) = Green, (0,2) = Red, alpha = 255
        bgra = np.zeros((16, 16, 4), dtype=np.uint8)
        bgra[0, 0] = (255, 0, 0, 255)
        bgra[0, 1] = (0, 255, 0, 255)
        bgra[0, 2] = (0, 0, 255, 255)
        bgra[:, :, 3] = 255
        bgra[4:12, 4:12, :3] = (12, 180, 240)

        ov = self._make_overlay(sct=_FakeSct(bgra))
        bgr = ov.grab((0, 0, 16, 16))
        self.assertEqual(tuple(bgr[0, 0]), (255, 0, 0))
        self.assertEqual(tuple(bgr[0, 1]), (0, 255, 0))
        self.assertEqual(tuple(bgr[0, 2]), (0, 0, 255))

        # Must be directly usable by OpenCV ops on the non-contiguous BGRA slice
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(bgr, (8, 8), interpolation=cv2.INTER_AREA)
        score = cv2.matchTemplate(gray, gray[4:12, 4:12], cv2.TM_CCOEFF_NORMED)
        self.assertEqual(gray.shape, (16, 16))
        self.assertEqual(small.shape, (8, 8, 3))
        self.assertGreater(float(score.max()), 0.99)

    def test_on_destroy_closes_sct_only_for_root_and_only_once(self):
        sct = _FakeSct()
        ov = self._make_overlay(sct=sct)

        # Child widget destroy must not close sct
        ov._on_destroy(_FakeEvent(object()))
        self.assertEqual(sct.closed, 0)
        self.assertIs(ov.sct, sct)

        # Root destroy closes once and clears reference
        ov._on_destroy(_FakeEvent(ov.root))
        ov._on_destroy(_FakeEvent(ov.root))
        self.assertEqual(sct.closed, 1)
        self.assertIsNone(ov.sct)

    def test_tick_skips_expedition_when_favours_open_with_labels(self):
        sct = _FakeSct()
        label = (10, 20, '5c', '#ffffff', 's')
        rd = _FakeReader(favours_open=True, favours_labels=[label])
        ov = self._make_overlay(sct=sct, reader=rd)

        with mock.patch.object(overlay, 'game_rect', return_value=(100, 200, 1920, 1080)):
            ov.tick()

        self.assertEqual(len(sct.calls), 1)
        self.assertEqual(sct.calls[0], {'left': 200, 'top': 350, 'width': 400, 'height': 300})
        self.assertEqual(rd.favours_calls, 1)
        self.assertEqual(rd.expedition_calls, 0)
        self.assertEqual(ov.status, 'show')
        self.assertEqual(ov.count, 1)
        self.assertEqual(ov.drawn[-1], ((100, 200), [label]))

    def test_tick_skips_expedition_when_favours_open_with_zero_labels(self):
        sct = _FakeSct()
        rd = _FakeReader(favours_open=True, favours_labels=[], expedition_labels=[(0, 0, 'wrong', '#fff', 'sw')])
        ov = self._make_overlay(sct=sct, reader=rd)

        with mock.patch.object(overlay, 'game_rect', return_value=(0, 0, 1920, 1080)):
            ov.tick()

        # Key optimization: must NOT grab or scan Expedition book when Favours is open
        self.assertEqual(len(sct.calls), 1)
        self.assertEqual(rd.favours_calls, 1)
        self.assertEqual(rd.expedition_calls, 0)
        self.assertEqual(ov.status, 'wait')
        self.assertEqual(ov.count, 0)
        self.assertEqual(ov.drawn[-1], ((0, 0), []))

    def test_tick_checks_expedition_when_favours_closed(self):
        sct = _FakeSct()
        book_label = (552, 200, '5.0c  Runic Alloy', '#ffffff', 'sw')
        rd = _FakeReader(favours_open=False, favours_labels=[], expedition_labels=[book_label])
        ov = self._make_overlay(sct=sct, reader=rd)

        with mock.patch.object(overlay, 'game_rect', return_value=(50, 60, 1920, 1080)):
            ov.tick()

        self.assertEqual(len(sct.calls), 2)
        self.assertEqual(sct.calls[0], {'left': 150, 'top': 210, 'width': 400, 'height': 300})
        self.assertEqual(sct.calls[1], {'left': 60, 'top': 80, 'width': 100, 'height': 100})
        self.assertEqual(rd.favours_calls, 1)
        self.assertEqual(rd.expedition_calls, 1)
        self.assertEqual(ov.status, 'show')
        self.assertEqual(ov.count, 1)
        self.assertEqual(ov.drawn[-1], ((50, 60), [book_label]))

    def test_tick_when_both_closed_reports_wait(self):
        sct = _FakeSct()
        rd = _FakeReader(favours_open=False, favours_labels=[], expedition_labels=[])
        ov = self._make_overlay(sct=sct, reader=rd)

        with mock.patch.object(overlay, 'game_rect', return_value=(0, 0, 1920, 1080)):
            ov.tick()

        self.assertEqual(len(sct.calls), 2)
        self.assertEqual(ov.status, 'wait')
        self.assertEqual(ov.count, 0)

    def test_reader_tracks_favours_open_on_real_samples(self):
        items = {'Divine Orb': {'chaos': 50.0, 'icon': np.zeros((47, 47, 4), np.uint8)},
                 'Exalted Orb': {'chaos': 1.0, 'icon': np.zeros((47, 47, 4), np.uint8)}}
        rd = overlay.Reader(items)
        rd.resize(1440)

        # Real Favours screenshot (2560x1440): place at the keyboard window's position inside v1.4's box()
        snip = cv2.imread(str(HERE / 'samples' / 'real0.png'))
        self.assertIsNotNone(snip)
        x0, y0, x1, y1 = rd.box()
        favours_img = np.zeros((y1 - y0, x1 - x0, 3), np.uint8)
        ox = round(overlay.ANCHOR[0] * rd.k) - 12 - x0
        oy = round(overlay.ANCHOR[1] * rd.k) - 12 - y0
        h, w = snip.shape[:2]
        favours_img[oy:oy + h, ox:ox + w] = snip[:y1 - y0 - oy, :x1 - x0 - ox]
        rd.matchers = {}
        self.assertEqual(rd.read(favours_img), [])
        self.assertTrue(rd.favours_open)

        # Closed screen: favours_open must flip back to False
        self.assertEqual(rd.read(np.zeros_like(favours_img)), [])
        self.assertFalse(rd.favours_open)


if __name__ == '__main__':
    unittest.main(verbosity=2)
