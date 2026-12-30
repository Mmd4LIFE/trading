"""Candle storage, chunked download, and resampling."""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.exchange.client import RESOLUTIONS, WallexClient

log = logging.getLogger(__name__)

HOUR, DAY = 3600, 86400


@dataclass
class Candles:
    t: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray
    step: int = HOUR

    def __len__(self) -> int:
        return len(self.t)

    @classmethod
    def from_rows(cls, rows, step: int = HOUR) -> "Candles":
        a = np.asarray(rows, dtype=float).reshape(-1, 6)
        return cls(a[:, 0].astype(np.int64), a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5], step)

    def slice(self, start: int | None = None, end: int | None = None) -> "Candles":
        s = slice(start, end)
        return Candles(self.t[s], self.o[s], self.h[s], self.l[s], self.c[s], self.v[s], self.step)


def fill_gaps(c: Candles) -> Candles:
    """Insert flat zero-volume candles for missing intervals."""
    if len(c) < 2:
        return c
    grid = np.arange(c.t[0], c.t[-1] + 1, c.step)
    if len(grid) == len(c):
        return c
    idx = np.searchsorted(c.t, grid, side="right") - 1
    present = c.t[idx] == grid
    close = c.c[idx]
    pick = lambda a: np.where(present, a[idx], close)
    return Candles(grid, pick(c.o), pick(c.h), pick(c.l), close, np.where(present, c.v[idx], 0.0), c.step)


def resample(c: Candles, step: int) -> Candles:
    """Aggregate into larger UTC-aligned candles, dropping incomplete buckets."""
    if step == c.step:
        return c
    c = fill_gaps(c)
    n = step // c.step
    if len(c) == 0:
        return Candles.from_rows([], step)
    start = int(np.argmax(c.t % step == 0)) if (c.t % step == 0).any() else len(c)
    count = (len(c) - start) // n
    c = c.slice(start, start + count * n)
    r = lambda a: a.reshape(count, n)
    return Candles(r(c.t)[:, 0], r(c.o)[:, 0], r(c.h).max(1), r(c.l).min(1), r(c.c)[:, -1], r(c.v).sum(1), step)


def clip_wicks(c: Candles, limit: float = 0.08) -> Candles:
    """Trim extreme thin-book wicks so they do not distort indicators."""
    hi = np.minimum(c.h, np.maximum(c.o, c.c) * (1 + limit))
    lo = np.maximum(c.l, np.minimum(c.o, c.c) * (1 - limit))
    return Candles(c.t, c.o, hi, lo, c.c, c.v, c.step)


class CandleStore:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS candles(symbol TEXT, step INT, t INT,
            o REAL, h REAL, l REAL, c REAL, v REAL, PRIMARY KEY(symbol, step, t)) WITHOUT ROWID""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS coverage(symbol TEXT, step INT, lo INT, hi INT,
            PRIMARY KEY(symbol, step))""")

    def coverage(self, symbol: str, step: int):
        return self.db.execute("SELECT lo, hi FROM coverage WHERE symbol=? AND step=?", (symbol, step)).fetchone()

    def set_coverage(self, symbol: str, step: int, lo: int, hi: int) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO coverage VALUES(?,?,?,?)", (symbol, step, lo, hi))

    def save(self, symbol: str, step: int, rows) -> None:
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO candles VALUES(?,?,?,?,?,?,?,?)",
                                [(symbol, step, *r) for r in rows])

    def load(self, symbol: str, step: int = HOUR, since: int = 0) -> Candles:
        rows = self.db.execute("SELECT t,o,h,l,c,v FROM candles WHERE symbol=? AND step=? AND t>=? ORDER BY t",
                               (symbol, step, since)).fetchall()
        return Candles.from_rows(rows, step)

    def bounds(self, symbol: str, step: int = HOUR) -> tuple[int | None, int | None]:
        return self.db.execute("SELECT MIN(t), MAX(t) FROM candles WHERE symbol=? AND step=?",
                               (symbol, step)).fetchone()

    def symbols(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT DISTINCT symbol FROM candles ORDER BY symbol")]

    def close(self) -> None:
        self.db.close()


async def download(client: WallexClient, store: CandleStore, symbol: str, start: int, end: int | None = None,
                   resolution: str = "60", concurrency: int = 4) -> int:
    """Download closed candles in [start, end), skipping the range already stored."""
    step, window = RESOLUTIONS[resolution]
    now = int(time.time())
    end = min(end or now, now)
    start -= start % step
    end -= end % step
    cov = store.coverage(symbol, step)
    ranges = [(start, end)]
    lo, hi = start, end
    if cov:
        lo, hi = min(cov[0], start), max(cov[1], end)
        ranges = [(lo, cov[0]), (cov[1], hi)]
    chunks = [(a, min(a + window, b)) for a0, b in ranges for a in range(a0, b, window)]
    sem = asyncio.Semaphore(concurrency)

    async def one(a, b):
        async with sem:
            rows = await client.candles(symbol, resolution, a, b)
        rows = [r for r in rows if a <= r[0] < b and r[0] + step <= now and r[4] > 0]
        store.save(symbol, step, rows)
        return len(rows)

    total = sum(await asyncio.gather(*(one(a, b) for a, b in chunks)))
    store.set_coverage(symbol, step, lo, hi)
    return total
