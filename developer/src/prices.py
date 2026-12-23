"""Prices and icons of currency and uniques from poe2scout, cached in cache/ so a failed download falls back to the last copy."""
import base64
import hashlib
import json
import os
import pathlib
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.parse import urlsplit

import log
from match import load_icon

logger = log.get('prices')

LEAGUE = 'conquerors'       # used when the league list cannot be downloaded
API = 'https://api.poe2scout.com/poe2/Leagues'
# the only servers this program talks to: prices, item icons, and new versions (GitHub keeps release files on the last one)
HOSTS = 'api.poe2scout.com', 'web.poecdn.com', 'api.github.com', 'github.com', 'release-assets.githubusercontent.com'
MAX_BYTES = 50_000_000
# the .exe unpacks to a temporary folder, so its cache lives in the user's profile
DIR = pathlib.Path(os.environ['LOCALAPPDATA'], 'PriceOverlay') if getattr(sys, 'frozen', False) else pathlib.Path(__file__).parents[1] / 'cache'
SKIP = ('Uncut ', 'Thaumaturgic Flux')      # one icon for every level, so the icon cannot give a price


def allowed(url):
    u = urlsplit(url)
    return u.scheme == 'https' and u.netloc in HOSTS


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise ValueError('redirect to a server that is not allowed: ' + newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


opener = urllib.request.build_opener(Redirect)


def get(url, limit=MAX_BYTES):
    if not allowed(url):
        raise ValueError('server not allowed: ' + url)
    with opener.open(urllib.request.Request(url, headers={'User-Agent': 'priceoverlay'}), timeout=60) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError('download too large: ' + url)
    return data


def save(f, data):
    """Write to a temporary name first, so a crash cannot leave half a file."""
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f.name + '.tmp')
    tmp.write_bytes(data)
    tmp.replace(f)


def leagues():
    """{name: slug} of the running leagues, softcore first, then the permanent ones."""
    found = [(i['Value'], i['ShortName'], i['IsCurrent']) for i in json.loads(get(API))]
    found = [i for i in found if re.fullmatch(r'[a-z0-9]+', i[1]) and (i[2] or i[1] in ('standard', 'hardcore'))]
    return {n: s for n, s, now in sorted(found, key=lambda i: (not i[2], i[1].endswith('hc')))}


def price_file(league):
    return DIR / f'prices-{league}.json'


def parse(pairs):
    """{name: {chaos, url}}; each item is priced by its most traded pair."""
    vol, out = {}, {}
    for p in pairs:
        for side in ('CurrencyOne', 'CurrencyTwo'):
            c, d = p[side], p[side + 'Data']
            if c['IconUrl'] and d['ValueTraded'] >= vol.get(c['Text'], -1):
                vol[c['Text']] = d['ValueTraded']
                out[c['Text']] = {'chaos': d['RelativePrice'], 'url': c['IconUrl']}
    chaos = out['Chaos Orb']['chaos']
    for v in out.values():
        v['chaos'] /= chaos
    return out


def cells(url):
    """Item size in cells (w, h), written in the icon URL."""
    code = url.split('/image/')[1].split('/')[0]
    info = json.loads(base64.urlsafe_b64decode(code + '=' * (-len(code) % 4)))[2]
    return info.get('w', 1), info.get('h', 1)


def uniques(url, exalted):
    """{name: {chaos, url, size, unique}}; the site prices uniques in Exalted Orbs (worth `exalted` chaos each)."""
    out = {}
    for cat in json.loads(get(url + 'Items/Categories'))['UniqueCategories']:
        page = pages = 1
        while page <= pages:
            d = json.loads(get(f"{url}Uniques/ByCategory?Category={cat['ApiId']}&Page={page}"))
            for i in d['Items']:
                if i['CurrentPrice'] and i['IconUrl']:
                    out[i['Text']] = {'chaos': i['CurrentPrice'] * exalted, 'url': i['IconUrl'], 'size': cells(i['IconUrl']), 'unique': True}
            page, pages = page + 1, d['Pages']
    return out


def icon_file(url):
    return DIR / 'icons' / (hashlib.md5(url.encode()).hexdigest() + '.png')


def fetch_icon(url):
    f = icon_file(url)
    if not f.exists():
        try:
            data = get(url)
        except (OSError, ValueError):     # one missing or bad icon only loses that item
            return
        if data.startswith(b'\x89PNG'):
            save(f, data)


def load(offline=False, league=LEAGUE, progress=lambda done, total: None):
    """{name: {chaos, url, icon, ...}}. When the download fails this is the last copy: price_file() then keeps its old time."""
    (DIR / 'icons').mkdir(parents=True, exist_ok=True)
    f, url = price_file(league), f'{API}/{league}/'
    if not offline:
        try:
            items = parse(json.loads(get(url + 'SnapshotPairs')))
            items.update(uniques(url, items['Exalted Orb']['chaos']))
            with ThreadPoolExecutor(8) as ex:
                urls = {i['url'] for i in items.values()}
                for n, _ in enumerate(ex.map(fetch_icon, urls), 1):
                    progress(n, len(urls))
            save(f, json.dumps(items).encode())
        except Exception as e:
            if not f.exists():
                raise
            logger.warning('price download failed, using the copy from %s - %s', time.ctime(f.stat().st_mtime), e)
    items = {k: v for k, v in json.loads(f.read_text(encoding='utf-8')).items() if not k.startswith(SKIP)}
    for k in list(items):
        items[k]['icon'] = load_icon(icon_file(items[k]['url']))
        # shortcut: currency bigger than one cell is skipped, its icon URL has no size; add sizes by hand if one shows up
        if items[k]['icon'] is None or not items[k].get('unique') and items[k]['icon'].shape[0] != items[k]['icon'].shape[1]:
            del items[k]
    return items


def by_name(league=LEAGUE):
    """{name: chaos} of the last load(), with the items that icons cannot tell apart. No uniques: those are averages."""
    return {k: v['chaos'] for k, v in json.loads(price_file(league).read_text(encoding='utf-8')).items() if not v.get('unique')}


if __name__ == '__main__':
    it = load()
    print(len(it), 'items; Divine =', round(it['Divine Orb']['chaos'], 1), 'chaos')
