"""Special stash tabs (Abyss, Ritual, Essence, ...): every item has its own fixed place, so a place gets a price once its icon is really there.

The panel moves: a tab inside a folder sits lower, and the controller UI puts it further right by the width of its tab list.
So each tab is found by the frames of its places first, then read.
"""
import json
import pathlib

import cv2
import numpy as np

import match as M

SEEN = .62      # match score; the item must also be the one that belongs there
GIVE_UP = 6     # owned places in a row whose icons belong elsewhere: the tab is not there
TRIES = 6       # best fits tried for each page: rows of places also fit when moved by part of a place (rune tab), only icons tell
Q = .25         # frames are found on a copy this small, at 1080
FRAMES = .37    # fit of the frames: open tabs gave .40-.50 on grabs, other screens and tabs at most .35
FRAMES_OWN = {'Expedition': .30, 'Socketable': .33}   # their frames fit worse (.32 and .366 open, at most .27 and .31 elsewhere)
WIDTH = 1150    # px at 1080 from the left of the game window that the panel can reach (controller UI: about 900)
# {tab: {item: [centre x, centre y, frame size, page, shown when empty, icon size]}} at 1080, made by tools/stash.py from the game's layout tables
LAYOUT = json.loads((pathlib.Path(__file__).parent / 'stash.json').read_text(encoding='utf-8'))
ABYSS = LAYOUT['Abyss']
# the overlay part (a tick box in the control window) of each tab; 'expedition' is the rune book
PART = {'Abyss': 'abyss', 'Ritual': 'ritual_tab', 'Essence': 'essence', 'Delirium': 'delirium', 'Expedition': 'expedition_tab', 'Fragment': 'fragment', 'Socketable': 'rune'}   # only tabs in stash.json are read


_KERNEL = np.ones((2, 2), np.uint8)


def owned(core):
    """An owned item lies on blue (green under the mouse), or its art fills the place; an empty place shows a faint icon on grey or brown."""
    core = core[::2, ::2]       # a quarter of the pixels tells the same
    n = len(core)
    if n < 4:
        return False
    e = max(1, round(n * .1))
    w = max(e + 1, round(n * .2))
    if w >= n - e or n // 2 >= n - e:
        return False
    b, g, r = np.median(np.concatenate([core[e:w, n // 2:-e].reshape(-1, 3), core[-w:-e, e:-e].reshape(-1, 3)]), 0)
    # big art (Perfect Essences) hides the blue; faint icons stay below 63 on grabs of every tab, owned ones above 75
    # the faint purple runes tint an empty place blue, but nothing in it is bright: at most 64, owned items above 100
    # (inside only: the frame is bright and gets in when the tab was located a px or two off)
    inner = core[e:-e, e:-e]
    return bool(max(b, g) - r > 8 and (inner.max(2) > 95).mean() > 0.03 or (core.max(2) > 70).mean() > 0.10)


def edges(img, k, q=Q):
    """Outlines of a grab at q of 1080, for Tab.locate(). The whole left of the game window: one per grab, shared by every tab."""
    g = cv2.cvtColor(cv2.resize(img, None, fx=q / k, fy=q / k, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    return cv2.dilate(cv2.Canny(g, 40, 100), _KERNEL)


def outline(frames, ox, oy, q):
    """Picture of place frames [(x, y, size)] at q of 1080, (ox, oy) at its top-left."""
    mask = np.zeros((round((max(y + s for _, y, s in frames) - oy) * q), round((max(x + s for x, _, s in frames) - ox) * q)), np.uint8)
    for x, y, s in frames:
        a = s * q / 2
        cv2.rectangle(mask, (round((x - ox) * q - a), round((y - oy) * q - a)), (round((x - ox) * q + a), round((y - oy) * q + a)), 255, 1)
    return mask


class Tab:
    def __init__(self, items, places=ABYSS, frames=FRAMES):
        self.frames = frames
        self.places = {n: p for n, p in places.items() if n in items}
        self.icons = {n: items[n]['icon'] for n in self.places}
        # a picture of the frames of each page, priced or not, as they show on an empty tab
        self.pages = []
        for page in sorted({p[3] for p in places.values()}):
            frames = {tuple(p[:3]) for p in places.values() if p[3] == page and p[4]}
            ox, oy = min(x - s for x, _, s in frames), min(y - s for _, y, s in frames)
            spots = [(p[0], p[1], p[5], n) for n, p in self.places.items() if p[3] == page]
            self.pages.append((outline(frames, ox, oy, Q), outline(frames, ox, oy, 1), ox, oy, spots))
        self.shift = 0, 0     # where it was found last

    def resize(self, h):
        self.k = h / 1080
        sizes = {p[5] for p in self.places.values()}
        self.matchers = {s: M.Matcher(self.icons, s * self.k) for s in sizes}     # every icon at each place size
        self.found = []

    def _candidates(self, e):
        """[(fit, x, y, full, ox, oy, spots)], best first: rough frame matches before full-size refine()."""
        out = []
        for small, full, ox, oy, spots in self.pages:
            if small.shape[0] <= e.shape[0] and small.shape[1] <= e.shape[1]:
                fit = cv2.matchTemplate(e, small, cv2.TM_CCORR_NORMED)
                for _ in range(TRIES):
                    _, score, _, (x, y) = cv2.minMaxLoc(fit)
                    if score <= self.frames:
                        break
                    out.append((score, round(x / Q), round(y / Q), full, ox, oy, spots))
                    fit[max(0, y - 3):y + 4, max(0, x - 3):x + 4] = 0
        return sorted(out, key=lambda s: -s[0])

    def locate(self, img, e):
        """[(fit, (x, y) shift at 1080 of the panel, places of the page)], best first: where the frames of each page fit the outlines e best."""
        return [(score, self.refine(img, full, x, y, ox, oy), spots) for score, x, y, full, ox, oy, spots in self._candidates(e)]

    def refine(self, img, full, x, y, ox, oy):
        """The same fit at full size around x, y (top-left of the frames at 1080): Q alone is off by up to 4 px, places need 2."""
        m, k = 8, self.k
        left, top = max(0, x - m), max(0, y - m)
        part = img[round(top * k):round((y + full.shape[0] + m) * k), round(left * k):round((x + full.shape[1] + m) * k)]
        e = edges(part, k, 1)
        if e.shape[0] < full.shape[0] or e.shape[1] < full.shape[1]:
            return x - ox, y - oy
        _, _, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(e, full, cv2.TM_CCORR_NORMED))
        return left + dx - ox, top + dy - oy

    def read(self, img, e):
        """[(name, x, bottom y in the game window)] of the owned items, or [] when the tab is not open.
        img: grab of the game window from its top-left corner, e: edges() of it."""
        self.found = []
        for fit, rx, ry, full, ox, oy, spots in self._candidates(e):
            shift = self.refine(img, full, rx, ry, ox, oy)
            self.found = self.scan(img, shift, spots, fit)
            if self.found:
                self.shift = shift
                break
        return self.found

    def scan(self, img, shift, spots, fit):
        found, wrong = [], 0
        for x, y, s, name in spots:
            cx, cy, size = (x + shift[0]) * self.k, (y + shift[1]) * self.k, s * self.k
            left, top, n = round(cx - size / 2), round(cy - size / 2), round(size)
            if left < 0 or top < 0 or top + n > img.shape[0] or left + n > img.shape[1] or not owned(img[top:top + n, left:left + n]):
                continue
            hit = self.matchers[s].match(img, left, top)
            right = bool(hit) and hit[1] > SEEN and hit[0] == name
            wrong = 0 if right else wrong + 1
            if wrong >= GIVE_UP and not any(r for r, _, _ in found):
                return []
            if not hit:
                continue
            # the place names the item: small Lesser Essences differ only in colour and can match each other,
            # and some Expedition icons score under SEEN; whether the tab is open is told by the right ones only
            found.append((right, hit[1], (name, cx, cy + size / 2)))
        # the tab is open when icons are the ones that belong in their places; one weak match can be chance,
        # unless the frames fit as well as those of an open tab
        sure = [score for right, score, _ in found if right]
        return [f for _, _, f in found] if len(sure) > 1 or sure and (sure[0] > M.SURE or fit > FRAMES) else []
