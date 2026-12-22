"""Bounded file logging for Price Overlay (useful when running as a windowless .exe)."""
import logging
from logging.handlers import RotatingFileHandler
import pathlib

MAX_BYTES = 512_000
BACKUP_COUNT = 1
FILE_NAME = 'priceoverlay.log'
FORMAT = '%(asctime)s %(levelname)s %(name)s: %(message)s'


def setup(folder, level=logging.WARNING):
    """Attach a rotating UTF-8 log file under `folder`. Returns the handler, or None if unavailable."""
    root = logging.getLogger('priceoverlay')
    root.setLevel(level)
    root.propagate = False
    for h in list(root.handlers):
        root.removeHandler(h)
        h.close()
    try:
        path = pathlib.Path(folder)
        path.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path / FILE_NAME, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding='utf-8')
        handler.setFormatter(logging.Formatter(FORMAT))
    except OSError:
        root.addHandler(logging.NullHandler())
        return None
    root.addHandler(handler)
    return handler


def get(name):
    return logging.getLogger(f'priceoverlay.{name}')
