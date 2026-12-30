"""Shares public market data between all users' engines."""
from __future__ import annotations

import asyncio
import time

from app.exchange.client import WallexClient


class SharedMarket:
    def __init__(self, client: WallexClient):
        self.client = client
        self.cache: dict = {}
        self.lock = asyncio.Lock()

    async def _cached(self, key, ttl, fn, valid=lambda v: True):
        async with self.lock:
            hit = self.cache.get(key)
            if hit and time.monotonic() - hit[0] < ttl:
                return hit[1]
            value = await fn()
            if valid(value):
                self.cache = {k: v for k, v in self.cache.items() if time.monotonic() - v[0] < 3600}
                self.cache[key] = (time.monotonic(), value)
            return value

    async def markets(self):
        return await self._cached("markets", 1800, self.client.markets)

    async def usdt_tmn(self) -> float | None:
        """Live USDT price in toman, or None when Wallex does not quote it."""
        async def load():
            book = getattr(self.client, "book", None)
            if book:
                try:
                    mid = (await book("USDTTMN")).mid
                    if mid > 0:
                        return mid
                except Exception:
                    pass
            market = (await self.client.markets()).get("USDTTMN")
            return market.price if market and market.price > 0 else None

        try:
            return await self._cached("usdt_tmn", 20, load, valid=lambda v: bool(v))
        except Exception:
            return None

    async def candles(self, symbol, resolution, start, end):
        return await self._cached((symbol, resolution, start, end), 1800,
                                  lambda: self.client.candles(symbol, resolution, start, end),
                                  valid=lambda rows: any(r[0] >= end - 86400 and r[0] < end for r in rows))


class UserClient:
    """Public data from the shared cache, private calls with the user's own key."""

    def __init__(self, shared: SharedMarket, private: WallexClient | None):
        self.shared, self.private = shared, private

    def markets(self):
        return self.shared.markets()

    def candles(self, *a):
        return self.shared.candles(*a)

    def fees(self):
        return self.private.fees()
