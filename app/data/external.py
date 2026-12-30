"""Older public daily history (Binance) used only as an independent check."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import numpy as np

from app.data.candles import DAY, HOUR, Candles

URL = "https://data-api.binance.vision/api/v3/klines"


def fetch_daily(symbol: str, start: int, end: int, cache: Path) -> list:
    if cache.exists():
        return json.loads(cache.read_text())
    rows, t = [], start
    while t < end:
        r = httpx.get(URL, params={"symbol": symbol, "interval": "1d", "startTime": t * 1000,
                                   "endTime": end * 1000 - 1, "limit": 1000}, timeout=30)
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        rows += [[k[0] // 1000, *map(float, k[1:6])] for k in batch]
        t = rows[-1][0] + DAY
    cache.write_text(json.dumps(rows))
    return rows


def to_hourly(rows) -> Candles:
    """Expand daily candles into hourly slots so the daily simulator can consume them."""
    out = []
    for t, o, h, l, c, v in rows:
        out += [(t + i * HOUR, o, h, l, c, v / 24) for i in range(24)]
    return Candles.from_rows(np.array(out))
