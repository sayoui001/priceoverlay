"""The Runeshape Combinations book of Expedition: rune symbols of a row -> its recipe -> reward and price.

The runes decide, not the text, so it works in every game language.
"""
import json
import pathlib

import cv2
import numpy as np

import match as M

SRC = pathlib.Path(__file__).parent
# on a 1080-high screen; the book is fixed to the top left and scales with screen height
TILE, FIRST_X, PITCH, MOST = 33, 73.5, 40.6, 10   # rune tile size, centre of the first tile, tile to tile, longest recipe
TOP, BOTTOM, EDGE = 148, 692, 552       # part of the page with rows, and where labels start
CORNER = (548, 98)                      # top right corner of the page, in corner.png: tells that the book is open
ROW_GAP = 40                            # rows are never closer than this
DROPS = (0, 115)                        # the book with keyboard, and lower with a controller (measured on a grab)
WORK = 1200                             # bigger screens are shrunk to this height: as accurate, and much faster
INK = {34: 20, 35: 22}                  # extra pictures in runes.png: Opulent and Wisdom in black ink
SEEN, SURE, MARGIN = .5, .62, .05       # scores: a rune is there; mean of a row; lead over the next recipe
EACH, FRAME = .45, .45                  # scores: every single rune of a row; a tile whose rune we cannot read


class Book:
    def __init__(self, prices):
        """prices: {item name: chaos}"""
        self.recipes = []       # (runes, [(reward, count, chaos for one or None)]): two rewards when the runes cannot tell them apart
        for runes, rewards in json.loads((SRC / 'recipes.json').read_text(encoding='utf-8')):
            self.recipes.append((runes, [(name, count, prices.get(name)) for name, count in rewards]))
        self.h = None

    def resize(self, h):
        self.h, self.k = h, min(h, WORK) / 1080
        self.zoom = h / min(h, WORK)        # screen px for one px of the working picture
        size, cut = round(TILE * self.k), round(TILE * self.k * .16)      # cut: the frame differs between tiles
        sheet = M.imread(SRC / 'runes.png', cv2.IMREAD_COLOR)
        n = sheet.shape[0]
        self.runes = [cv2.resize(sheet[:, x:x + n], (size, size), interpolation=cv2.INTER_AREA)[cut:-cut, cut:-cut] for x in range(0, sheet.shape[1], n)]
        # an average tile with some page around it; `ring` leaves the rune itself out
        pad, side = n // 8, round(TILE * (1 + 2 * (n // 8) / n) * self.k)
        frame = np.full((n + 2 * pad, n + 2 * pad, 3), (150, 165, 175), np.float32)
        frame[pad:-pad, pad:-pad] = np.mean([sheet[:, i * n:(i + 1) * n] for i in range(20)], 0)
        self.frame = cv2.resize(frame.astype(np.uint8), (side, side), interpolation=cv2.INTER_AREA)
        self.ring = np.full((side, side), 255, np.uint8)
        self.ring[round(side * .27):-round(side * .27), round(side * .27):-round(side * .27)] = 0
        c = M.imread(SRC / 'corner.png', cv2.IMREAD_GRAYSCALE)
        self.corner = cv2.resize(c, None, fx=self.k, fy=self.k, interpolation=cv2.INTER_AREA if self.k < 1 else cv2.INTER_CUBIC)
        self.last, self.shown, self.dy = None, [], 0

    def box(self):
        """Part of the game window to grab."""
        return tuple(round(v * self.zoom) for v in self.area())

    def area(self):
        """box() in the working picture."""
        return 0, round(80 * self.k), round(600 * self.k), round((BOTTOM + 10 + max(DROPS)) * self.k)

    def open(self, img):
        """The book is open; sets self.dy to where it is."""
        if img is None or img.ndim != 3:
            return False
        h, w = self.corner.shape
        ih, iw = img.shape[:2]
        for dy in DROPS:
            x, y = round(CORNER[0] * self.k), round((CORNER[1] + dy) * self.k) - self.area()[1]
            y0, y1 = max(0, y - 8), min(ih, y + h + 8)
            x0, x1 = max(0, x - 8), min(iw, x + w + 8)
            if y1 - y0 < h or x1 - x0 < w:
                continue
            part = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
            if cv2.matchTemplate(part, self.corner, cv2.TM_CCOEFF_NORMED).max() > .6:
                self.dy = dy
                return True
        return False

    def column(self, img, n, y0, y1):
        """Scores [rune, y] of every rune in column n, for tile centres y0 to y1 (px in img)."""
        t = self.runes[0].shape[0]
        x, slack = round((FIRST_X + n * PITCH) * self.k - t / 2), max(2, round(3 * self.k))
        ih, iw = img.shape[:2]
        top, bot = max(0, round(y0 - t / 2)), min(ih, round(y1 + t / 2))
        left, right = max(0, x - slack), min(iw, x + t + slack)
        if bot - top < t or right - left < t:
            return np.zeros((min(INK), 0), np.float32)
        part = img[top:bot, left:right]
        s = np.stack([cv2.matchTemplate(part, r, cv2.TM_CCOEFF_NORMED).max(1) for r in self.runes])
        for extra, rune in INK.items():
            s[rune] = np.maximum(s[rune], s[extra])
        return s[:min(INK)]

    def framed(self, img, n, y):
        """A tile is in column n, whatever is on it."""
        x, r = round((FIRST_X + n * PITCH) * self.k), len(self.ring) // 2 + 3
        part = img[max(0, round(y) - r):round(y) + r + 1, max(0, x - r):x + r + 1]
        return min(part.shape[:2]) >= len(self.ring) and cv2.matchTemplate(part, self.frame, cv2.TM_CCOEFF_NORMED, mask=self.ring).max() > FRAME

    def rows(self, img):
        """[(centre y, rewards)] of the rows in the working picture."""
        y0, y1 = round((TOP + self.dy) * self.k) - self.area()[1], round((BOTTOM + self.dy) * self.k) - self.area()[1]
        t = self.runes[0].shape[0]
        col0 = self.column(img, 0, y0 + t / 2, y1 - t / 2)
        if not col0.shape[1]:
            return []
        first = col0.max(0)
        out = []
        while first.max() > SEEN:
            at = int(first.argmax())
            first[max(0, at - round(ROW_GAP * self.k)):at + round(ROW_GAP * self.k)] = 0
            y = y0 + at + t / 2
            r = round(3 * self.k)
            tiles = [col0[:, max(0, at - r):at + r + 1].max(1)]
            for n in range(1, MOST):
                col = self.column(img, n, max(y - 3 * self.k, t / 2), y + 3 * self.k)
                if not col.shape[1]:
                    break
                s = col.max(1)
                if s.max() < SEEN:
                    break
                tiles.append(s)
            if len(tiles) < MOST and self.framed(img, len(tiles), y):
                continue        # an unknown rune follows: a shorter recipe would be the wrong one
            fit = []
            for i, (runes, *_) in enumerate(self.recipes):
                if len(runes) == len(tiles):
                    s = [t[r] for t, r in zip(tiles, runes)]
                    fit.append((float(np.mean(s)), min(s) > EACH, i))
            fit.sort(reverse=True)
            if fit and fit[0][0] >= SURE and fit[0][1] and (len(fit) == 1 or fit[0][0] - fit[1][0] >= MARGIN):
                out.append((y, self.recipes[fit[0][2]][1]))
        return sorted(out)

    def read(self, img):
        """[(y in the game window, rewards)], or [] when the book is closed. Same picture, same answer."""
        x0, y0, x1, y1 = self.area()
        if self.zoom > 1:
            img = cv2.resize(img, (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA)
        if not self.open(img):
            self.last = None
            return []
        now = cv2.resize(img, (150, 150), interpolation=cv2.INTER_AREA).astype(np.int16)
        if self.last is None or np.abs(now - self.last).max() > 25:
            self.last = now
            self.shown = [((y + y0) * self.zoom, rewards) for y, rewards in self.rows(img)]
        return self.shown
