"""Icon matching: part of a grid image -> item name. Pure image code, no window or game access."""
import cv2
import numpy as np

COLS, ROWS = 12, 10
# Favours grid on a 1080-high 16:9 screen; everything scales with screen height
GRID_X, GRID_Y, CELL = 306.0, 266.5, 52.6
SHIFT = 3       # px searched around each item
MIN_SCORE, SURE, TIE = 0.70, 0.82, -0.04   # below SURE an item must also beat the runner-up by more than TIE
CLOSE = 0.15    # candidates this near the best shape score are re-ranked by colour
GREY = 0.30     # how far colours follow the icon: deferred items measured up to .23, others from .32 (.74 without video compression)
BLUE = np.array([29, 4, 4], np.float32)     # cell background (BGR) behind an item
TIERS = {0: '', 2: 'Greater ', 3: 'Perfect '}   # same art, told apart by the numeral in the corner


def imread(path, flags):
    """cv2.imread cannot open a path with Thai or other non-ASCII letters, such as a Windows user name."""
    try:
        return cv2.imdecode(np.fromfile(path, np.uint8), flags)
    except (OSError, cv2.error):    # missing or empty file
        return None


def load_icon(path):
    im = imread(path, cv2.IMREAD_UNCHANGED)
    return im if im is not None and im.ndim == 3 and im.shape[2] == 4 else None


def blank(a, cell):
    """Zero the parts that are not the item: frame, stack count, and the stamp on deferred items."""
    e = max(1, round(cell * .11))
    a[:e] = a[-e:] = 0
    a[:, :e] = a[:, -e:] = 0
    a[:int(cell * .36), :int(cell * .30)] = 0
    a[-round(cell * .42):, -round(cell * .42):] = 0
    return a


def plain(px):
    """Red (cannot equip) and green (under the mouse) backgrounds changed to the normal blue."""
    b, g, r = px[..., 0], px[..., 1], px[..., 2]
    tint = ((r > 25) & (r < 62) & (b < 16) & (g < 16)) | ((g > 25) & (g < 75) & (b < 22) & (r < 22))
    if tint.mean() > .12:
        px = px.copy()
        px[tint] = BLUE
    return px


def occupied(core):
    """Empty cells are flat near-black; a cell of an item has art or a coloured background."""
    med = np.median(core.reshape(-1, 3), 0)
    return core.std() > 10 or med.max() - med.min() > 10


def prepare(icon, size, cells=(1, 1)):
    """Icon over the cell background at `size` (w, h) px, plus weights, see blank()."""
    w, h = cells
    ih, iw = icon.shape[:2]
    if iw * h != ih * w:    # art smaller than the item: the game centres it at normal scale, 47 px a cell
        full = np.zeros((max(h * 47, ih), max(w * 47, iw), 4), np.uint8)
        y, x = (full.shape[0] - ih) // 2, (full.shape[1] - iw) // 2
        full[y:y + ih, x:x + iw] = icon
        icon = full
    im = cv2.resize(icon, size, interpolation=cv2.INTER_AREA if size[0] < icon.shape[1] else cv2.INTER_CUBIC).astype(np.float32)
    a = np.clip(im[..., 3:] / 255, 0, 1)
    wt = blank(.25 + a, size[0] / w)
    rgb = im[..., :3] * a + BLUE * (1 - a)
    wt = np.repeat(wt, 3, 2)
    wt /= wt.sum()
    t = rgb - (wt * rgb).sum()
    denom = np.sqrt((wt * t * t).sum())
    return (t / denom if denom > 1e-6 else np.zeros_like(t)), wt, rgb


def ab(bgr, cells):
    """Blurred colour without brightness."""
    lab = cv2.cvtColor(np.clip(bgr, 0, 255).astype(np.float32) / 255, cv2.COLOR_BGR2Lab)[..., 1:]
    return cv2.resize(lab, (16 * cells[0], 16 * cells[1]), interpolation=cv2.INTER_AREA)


def chroma(bgr, cells):
    """Omens of one shape differ only in the hue of their sparks."""
    lab = ab(bgr, cells)
    return blank(lab - np.median(lab, (0, 1)), 16).ravel()


def cos(a, b):
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-6))


def numeral(core):
    """0, 2 or 3: strokes of the II / III drawn at the bottom right of Greater / Perfect currency."""
    s = core.shape[0]
    band = core[int(s * .70):int(s * .80), int(s * .55):int(s * .97)].min(2).mean(0)
    on = band > 170
    n = int((on[1:] & ~on[:-1]).sum() + on[0])
    return n if n in (2, 3) else 0


class Matcher:
    """Icons of one size in cells."""

    def __init__(self, icons, cell, cells=(1, 1)):
        """icons: {name: BGRA array}; cell: cell size in px on this screen."""
        w, h = self.cells = cells
        self.names = list(icons)
        self._index = {name: i for i, name in enumerate(self.names)}
        self._name_set = set(self.names)
        self.size = round(cell * w), round(cell * h)
        n = 24 if w * h == 1 else 12    # px a cell in the shortlist copies
        self.small = n * w, n * h
        full = [prepare(i, self.size, cells) for i in icons.values()]
        small = [prepare(i, self.small, cells) for i in icons.values()]
        self.hue = [chroma(f[2], cells) for f in full]
        self.tint = []      # where the art is, and its colours around their mean
        for _, wt, rgb in full:
            a = cv2.resize(wt[..., 0], (16 * w, 16 * h), interpolation=cv2.INTER_AREA)
            c = ab(rgb, cells)[a > .9 * a.max()]
            self.tint.append((a > .9 * a.max(), c - c.mean(0)))
        self.sw, self.swt = self.stack(small)
        self.fw, self.fwt = self.stack(full)
        self.art = [f[2].tobytes() for f in small]

    @staticmethod
    def stack(items):
        w = np.stack([w.ravel() for _, w, _ in items])
        return w, w * np.stack([t.ravel() for t, _, _ in items])

    def match(self, img, x, y, keep=16):
        """Best (name, score, runner-up gap, runner-up name) for an item whose top-left is at x, y in img, or None."""
        sx, sy = self.size
        x, y = round(x), round(y)
        if x < SHIFT or y < SHIFT:
            return None
        pad = img[y - SHIFT:y + sy + SHIFT, x - SHIFT:x + sx + SHIFT].astype(np.float32)
        if pad.shape[:2] != (sy + 2 * SHIFT, sx + 2 * SHIFT) or not occupied(pad[8:-8, 8:-8]):
            return None
        core = pad[SHIFT:-SHIFT, SHIFT:-SHIFT]
        pad = plain(pad)
        # shortlist: small copies at 9 shifts, or an off-centre item loses to a wrong one here
        d = (0, SHIFT, 2 * SHIFT)
        c = np.stack([cv2.resize(pad[j:j + sy, i:i + sx], self.small, interpolation=cv2.INTER_AREA).ravel() for j in d for i in d])
        # icons on the left: `c @ self.sw.T` is 100 times slower in OpenBLAS
        m = self.sw @ c.T
        sd = np.sqrt(np.maximum(self.sw @ (c * c).T - m * m, 1e-6))
        rough = (self.swt @ c.T / sd).max(1)
        top = np.argsort(-rough)[:keep]
        top = top[rough[top] > .45]
        if not len(top):
            return None
        # crop at every shift, so all candidates are one matrix product
        n = 2 * SHIFT + 1
        crops = np.stack([pad[j:j + sy, i:i + sx].ravel() for j in range(n) for i in range(n)])
        fw, fwt = self.fw[top], self.fwt[top]
        m = fw @ crops.T
        sd = np.sqrt(np.maximum(fw @ (crops * crops).T - m * m, 1e-6))
        score = fwt @ crops.T / sd
        at = score.argmax(1)
        res = [(float(score[i, b]), k, b) for i, (k, b) in enumerate(zip(top, at))]
        best = max(res)[0]
        chromas = {}
        near = []
        for v, k, b in res:
            if v > best - CLOSE:
                if b not in chromas:
                    chromas[b] = chroma(crops[b].reshape(sy, sx, 3), self.cells)
                near.append((v + .5 * cos(chromas[b], self.hue[k]), v, k))
        near.sort(reverse=True)
        name, score = self.names[near[0][2]], near[0][1]
        base = name.removeprefix('Greater ').removeprefix('Perfect ')
        if base in self._name_set and 'Perfect ' + base in self._name_set and 'Greater ' + base in self._name_set and 'Orb' in base:
            name = TIERS[numeral(core)] + base
        for v, _, k in near[1:]:
            if self.art[k] != self.art[near[0][2]]:     # skip other tiers of the same art
                return name, score, v - near[0][0], self.names[k]
        return name, score, -1.0, None

    def follow(self, img, x, y, name):
        """How far the colours at x, y follow the icon's: near 1, or near 0 for an item drawn without colour."""
        x, y, (w, h) = round(x), round(y), self.size
        if x < SHIFT or y < SHIFT:
            return 1.0
        art, want = self.tint[self._index[name]]
        denom = float((want * want).sum())
        if denom <= 1e-6:
            return 1.0
        crop = img[y - SHIFT:y + h + SHIFT, x - SHIFT:x + w + SHIFT]
        if crop.shape[:2] != (h + 2 * SHIFT, w + 2 * SHIFT):
            return 1.0
        pad = plain(crop.astype(np.float32))
        lab = cv2.cvtColor(np.clip(pad, 0, 255).astype(np.float32) / 255, cv2.COLOR_BGR2Lab)[..., 1:]
        small = (16 * self.cells[0], 16 * self.cells[1])
        # best of every shift: small coloured details miss each other when a pixel or two off
        return max(float((cv2.resize(lab[j:j + h, i:i + w], small, interpolation=cv2.INTER_AREA)[art] * want).sum()) for j in range(2 * SHIFT + 1) for i in range(2 * SHIFT + 1)) / denom

    def grey(self, img, x, y, name):
        """The item at x, y was just deferred or bought: the game draws it without colour, so Omens of one shape look alike."""
        return self.follow(img, x, y, name) < GREY


def sure(hit):
    """A hit worth a label: text or a tooltip over a cell can score well by chance, but then look-alikes tie."""
    return bool(hit) and hit[1] >= MIN_SCORE and (hit[1] >= SURE or hit[2] < TIE)


def grid(h):
    """Grid x, y and cell size for a game window h px high: the panel is fixed to the left and scales with height."""
    k = h / 1080
    return GRID_X * k, GRID_Y * k, CELL * k
