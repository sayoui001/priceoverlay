"""Price labels over the Ritual Favours window, the Expedition rune book and the special stash tabs in Path of Exile 2. Run: python src/app.py

Only looks at screen pixels: no game memory, no game files, no clicks or keys sent to the game.
"""
import ctypes
import os

os.environ.setdefault('OPENBLAS_NUM_THREADS', '4')   # before numpy loads: leave the CPU to the game

import pathlib
import time
import tkinter as tk
from ctypes import wintypes

import cv2
import mss
import numpy as np

import expedition
import log
import match as M
import stash

logger = log.get('overlay')

TITLE = 'Path of Exile 2'
HOTKEY, HOTKEY_NAME = 0x75, 'F6'    # virtual key code
TICK = 400                          # ms between looks at the screen
KEY = '#010203'                     # this colour is see-through
ANCHOR = (283, 137, 40)             # x, y, size at 1080: the round "i" button of the Favours window
MOVES = ((0, 0), (-84, 42))         # the Favours window with keyboard, and with a controller (measured on a grab)

user32 = ctypes.windll.user32
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]


def game_rect():
    """Client area (x, y, w, h) of the game in screen px, or None when it is not the window in front."""
    h = user32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(64)
    user32.GetWindowTextW(wintypes.HWND(h), buf, 64)
    if buf.value != TITLE:
        return None
    r, p = wintypes.RECT(), wintypes.POINT(0, 0)
    user32.GetClientRect(wintypes.HWND(h), ctypes.byref(r))
    user32.ClientToScreen(wintypes.HWND(h), ctypes.byref(p))
    return (p.x, p.y, r.right, r.bottom) if r.bottom > 400 else None


def price_text(chaos, divine, exalted):
    if divine > 0 and chaos >= divine:
        return f'{chaos / divine:.1f}d', '#ffd24a'
    if chaos >= 1:
        return f'{chaos:.0f}c' if chaos >= 10 else f'{chaos:.1f}c', '#ffffff' if chaos >= 5 else '#b8c4d0'
    return f'{chaos / exalted:.0f}ex' if exalted > 0 and chaos >= exalted / 2 else '<1ex', '#7d8894'


class Reader:
    """Turns a screen grab of the grid into labels; re-reads only the cells whose pixels changed."""

    def __init__(self, items, names=None):
        """items: prices.load(), names: prices.by_name()"""
        self.items = items
        self.book = expedition.Book(names or {})
        self.tabs = {stash.PART[t]: stash.Tab(items, places, stash.FRAMES_OWN.get(t, stash.FRAMES)) for t, places in stash.LAYOUT.items()}     # {part: Tab}
        fallback = names or {}
        self.divine = items['Divine Orb']['chaos'] if 'Divine Orb' in items else fallback.get('Divine Orb', 0.0)
        self.exalted = items['Exalted Orb']['chaos'] if 'Exalted Orb' in items else fallback.get('Exalted Orb', 0.0)
        self.h = None
        self.favours_open = False

    def resize(self, h):
        self.h = h
        self.book.resize(h)
        for t in self.tabs.values():
            t.resize(h)
        self.last = None     # parts, small copy and labels of the last stash grab
        self.k = h / 1080
        self.gx, self.gy, self.cell = M.grid(h)
        sizes = {}
        for n, i in self.items.items():
            sizes.setdefault(tuple(i.get('size', (1, 1))), {})[n] = i['icon']
        self.matchers = {s: M.Matcher(icons, self.cell, s) for s, icons in sizes.items()}
        a = M.imread(pathlib.Path(__file__).parent / 'anchor.png', 0)
        n = round(ANCHOR[2] * self.k)
        self.anchor = cv2.resize(a, (n, n), interpolation=cv2.INTER_AREA)
        self.cells, self.hits, self.dim, self.shown = {}, {}, {}, []
        self.move = MOVES[0]

    def box(self):
        """Part of the game window to grab: anchor button down to the last grid row."""
        m = 12
        dx, dy = [min(v) * self.k for v in zip(*MOVES)]
        ex, ey = [max(v) * self.k for v in zip(*MOVES)]
        return (round(ANCHOR[0] * self.k + dx) - m, round(ANCHOR[1] * self.k + dy) - m,
                round(self.gx + ex + M.COLS * self.cell) + m, round(self.gy + ey + M.ROWS * self.cell) + m)

    def open(self, img):
        """The Favours window is open; sets self.move to where it is."""
        n = self.anchor.shape[0] + 24
        x0, y0 = self.box()[:2]
        for move in MOVES:
            x, y = round((ANCHOR[0] + move[0]) * self.k) - 12 - x0, round((ANCHOR[1] + move[1]) * self.k) - 12 - y0
            part = img[y:y + n, x:x + n]
            if min(part.shape[:2]) >= self.anchor.shape[0] and \
                    cv2.matchTemplate(cv2.cvtColor(part, cv2.COLOR_BGR2GRAY), self.anchor, cv2.TM_CCOEFF_NORMED).max() > .7:
                if move != self.move:
                    self.move, self.cells, self.hits, self.dim = move, {}, {}, {}
                return True
        return False

    def read(self, img):
        """[(column, row, width, text, colour)] for a grab of box(), or [] when the Favours window is closed."""
        if not self.open(img):
            self.favours_open = False
            return []
        self.favours_open = True
        x0, y0 = self.box()[:2]
        x0, y0 = x0 - self.move[0] * self.k, y0 - self.move[1] * self.k
        s = round(self.cell)
        at = {(c, r): (self.gx + c * self.cell - x0, self.gy + r * self.cell - y0) for r in range(M.ROWS) for c in range(M.COLS)}
        changed = set()
        for k, (x, y) in at.items():
            core = img[round(y):round(y) + s, round(x):round(x) + s]
            now = cv2.resize(core, (12, 12), interpolation=cv2.INTER_AREA).astype(np.int16)
            if k not in self.cells or np.abs(now - self.cells[k][0]).mean() > 3:
                self.cells[k] = now, M.occupied(core[6:-6, 6:-6].astype(np.float32))
                changed.add(k)
        if not changed:
            return self.shown
        # every place where an item of each size fits, then keep the best ones that do not overlap
        for k, (x, y) in at.items():
            for size, m in self.matchers.items():
                area = cover(k, size)
                if (k, size) not in self.hits or not changed.isdisjoint(area):
                    ok = all(a in at and self.cells[a][1] for a in area)
                    hit = self.hits[k, size] = m.match(img, x, y) if ok else None
                    self.dim[k, size] = M.sure(hit) and m.grey(img, x, y, hit[0])
        taken, out = set(), []
        for (k, size), hit in sorted(((a, h) for a, h in self.hits.items() if M.sure(h)), key=lambda p: -p[1][1]):
            area = cover(k, size)
            if taken.isdisjoint(area):
                taken |= area
                if self.dim[k, size]:
                    continue
                out.append((k[0], k[1] + size[1] - 1, size[0], *self.label(hit)))
        self.shown = sorted(out)
        return self.shown

    def favours(self, img):
        """read() as [(x, bottom y, text, colour, anchor)] in the game window."""
        got = self.read(img)
        gx, gy = self.gx + self.move[0] * self.k, self.gy + self.move[1] * self.k
        return [(gx + (c + w / 2) * self.cell, gy + (r + 1) * self.cell - 1, text, colour, 's') for c, r, w, text, colour in got]

    def expedition(self, img):
        """The same for the rune book: price of the whole reward, (of one), and its name to compare with the row."""
        out = []
        for y, rewards in self.book.read(img):
            parts, best = [], None
            for name, count, chaos in rewards:
                text = '-'
                if chaos is not None:
                    text = price_text(chaos * count, self.divine, self.exalted)[0]
                    if count > 1:
                        text += f' ({price_text(chaos, self.divine, self.exalted)[0]})'
                    best = max(best or 0, chaos * count)
                parts.append(f'{text}  {name}')
            colour = '#7d8894' if best is None else price_text(best, self.divine, self.exalted)[1]
            out.append((expedition.EDGE * self.k, y + self.cell * .17, '  /  '.join(parts), colour, 'sw'))
        return out

    def stash_box(self, parts):
        """The left of the game window, where the special stash tabs can be; None when they are all off."""
        if any(parts.get(p, True) for p in self.tabs):
            return 0, 0, round(stash.WIDTH * self.k), self.h

    def stash(self, img, parts):
        """The same for the special stash tabs, img a grab of stash_box(parts): price of one."""
        active = tuple(p for p in self.tabs if parts.get(p, True))
        small = cv2.resize(img, (96, 90), interpolation=cv2.INTER_AREA).astype(np.int16)
        if self.last is not None and self.last[0] == active and np.count_nonzero(np.abs(small - self.last[1]) > 12) < 12:
            return self.last[2]     # nothing moved (ignore 1-3 stray pixels from cursor/particles)
        e, out = stash.edges(img, self.k), []
        for p in active:
            found = self.tabs[p].read(img, e)
            if found:
                out = [(x, y, *price_text(self.items[name]['chaos'], self.divine, self.exalted), 's') for name, x, y in found]
                break
        self.last = active, small, out
        return out

    def label(self, hit):
        name, _, gap, other = hit
        it = self.items[name]
        text, colour = price_text(it['chaos'], self.divine, self.exalted)
        if it.get('unique'):
            text = '~' + text       # average of that unique: rolls can change it a lot
        # two look-alikes with very different prices: show the doubt
        if other and gap > M.TIE and not .5 < (self.items[other]['chaos'] + .1) / (it['chaos'] + .1) < 2:
            text += '?'
        return text, colour


def cover(k, size):
    return {(k[0] + i, k[1] + j) for i in range(size[0]) for j in range(size[1])}


class Overlay:
    """The see-through window over the game. `status` says what it is doing, for the control window."""

    def __init__(self, root):
        self.reader, self.on, self.shown, self.down, self.next = None, True, None, False, 0
        self.status, self.count = 'nogame', 0
        self.parts = {}                 # {'favours' | 'expedition' | a stash.PART value: False} hides that one
        self.root = tk.Toplevel(root)
        self.root.overrideredirect(True)
        self.root.attributes('-topmost', True, '-transparentcolor', KEY)
        self.canvas = tk.Canvas(self.root, bg=KEY, highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)
        self.root.geometry('1x1+0+0')
        self.root.update()
        h = user32.GetAncestor(self.root.winfo_id(), 2)
        # layered, click-through, no taskbar button, never takes focus from the game
        user32.SetWindowLongPtrW(h, -20, user32.GetWindowLongPtrW(h, -20) | 0x80000 | 0x20 | 0x80 | 0x08000000)
        # keep our labels out of the screen grab: a label over an icon hides it, so labels would blink on and off
        if not user32.SetWindowDisplayAffinity(wintypes.HWND(h), 0x11):
            raise OSError('needs Windows 10 version 2004 or later')
        self.sct = mss.mss()
        self.root.bind('<Destroy>', self._on_destroy)
        self.loop()

    def _on_destroy(self, event):
        if event.widget is self.root and getattr(self, 'sct', None) is not None:
            self.sct.close()
            self.sct = None

    def grab(self, box):
        """Grab screen rectangle (left, top, right, bottom) as a BGR numpy array."""
        left, top, right, bottom = box
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0:
            raise ValueError(f'invalid capture box: {box}')
        raw = self.sct.grab({'left': left, 'top': top, 'width': width, 'height': height})
        return np.asarray(raw)[:, :, :3]

    def toggle(self):
        self.on = not self.on
        self.next = 0

    def loop(self):
        down = bool(user32.GetAsyncKeyState(HOTKEY) & 0x8000)
        if down and not self.down:
            self.toggle()
        self.down = down
        if time.monotonic() >= self.next:
            try:
                self.tick()
            except Exception as e:    # screen grab fails while the PC is locked or switching display mode
                logger.warning('screen grab failed: %s', e)
                self.status = 'error'
                self.draw(None, [])
            self.next = time.monotonic() + TICK / 1000
        self.root.after(40, self.loop)

    def tick(self):
        rect = game_rect() if self.on and self.reader else None
        if not rect:
            self.status = 'off' if not self.on else 'back' if user32.FindWindowW(None, TITLE) else 'nogame'
            return self.draw(None, [])
        x, y, w, h = rect
        if self.reader.h != h:
            self.reader.resize(h)
        rd, labels = self.reader, []
        stash_box = rd.stash_box(self.parts)
        grabs = [('favours', rd.box(), rd.favours) if self.parts.get('favours', True) else None,
                 ('expedition', rd.book.box(), rd.expedition) if self.parts.get('expedition', True) else None,
                 ('stash', stash_box, lambda img: rd.stash(img, self.parts)) if stash_box else None]
        for part, b, read in filter(None, grabs):
            bx0, by0, bx1, by1 = max(0, b[0]), max(0, b[1]), min(w, b[2]), min(h, b[3])
            if bx1 <= bx0 or by1 <= by0:
                continue
            labels = read(self.grab((x + bx0, y + by0, x + bx1, y + by1)))
            if labels or (part == 'favours' and rd.favours_open):
                break
        self.status, self.count = 'show' if labels else 'wait', len(labels)
        self.draw((x, y), labels)

    def draw(self, origin, labels):
        if (origin, labels) == self.shown:
            return
        self.shown = origin, labels
        self.canvas.delete('all')
        if not labels:
            return self.root.geometry('1x1+0+0')
        size = round(self.reader.cell * .27)
        # texts first, at game window coordinates; then the window goes around them
        for x, y, text, colour, anchor in labels:
            t = self.canvas.create_text(x, y, text=text, fill=colour, anchor=anchor, font=('Segoe UI', -size, 'bold'))
            left, top, right, bottom = self.canvas.bbox(t)
            self.canvas.tag_lower(self.canvas.create_rectangle(left - 2, top + 1, right + 2, bottom, fill='#101014', outline=colour), t)
        x0, y0, x1, y1 = self.canvas.bbox('all')
        self.canvas.move('all', -x0, -y0)
        self.root.geometry(f'{x1 - x0}x{y1 - y0}+{origin[0] + x0}+{origin[1] + y0}')
