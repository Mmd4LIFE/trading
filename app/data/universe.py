"""Selection of tradable USDT markets."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime

from app.exchange.client import Market, WallexClient

EXCLUDED_BASES = {"USDC", "USDS", "DAI", "FDUSD", "TUSD", "USDE", "PYUSD", "XAUT", "PAXG", "USD1"}
EXCLUDED_CATEGORIES = {1, 50}  # stablecoins and tokenized real-world assets


def eligible(m: Market, min_age_days: int = 900) -> bool:
    if m.quote != "USDT" or m.base in EXCLUDED_BASES or m.flags:
        return False
    if EXCLUDED_CATEGORIES & set(m.categories):
        return False
    try:
        created = datetime.fromisoformat(m.created_at.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return False
    return time.time() - created >= min_age_days * 86400


async def measure_spreads(client: WallexClient, symbols: list[str], samples: int = 3, pause: float = 5) -> dict:
    seen: dict[str, list[float]] = {s: [] for s in symbols}
    for i in range(samples):
        if i:
            await asyncio.sleep(pause)
        books = await asyncio.gather(*(client.book(s) for s in symbols))
        for s, b in zip(symbols, books):
            seen[s].append(b.spread)
    return {s: sorted(v)[len(v) // 2] for s, v in seen.items()}


async def select_universe(client: WallexClient, size: int = 8, max_spread: float = 0.005,
                          min_volume: float = 3000) -> dict[str, float]:
    """Return {symbol: measured spread}. BTC and ETH are always included."""
    markets = await client.markets()
    core = ["BTCUSDT", "ETHUSDT"]
    others = sorted((m for m in markets.values() if eligible(m) and m.symbol not in core
                     and m.volume_24h >= min_volume), key=lambda m: -m.volume_24h)
    spreads = await measure_spreads(client, core + [m.symbol for m in others[: size * 2]])
    chosen = {s: spreads[s] for s in core}
    for m in others:
        if len(chosen) >= size:
            break
        if spreads.get(m.symbol, 1) <= max_spread:
            chosen[m.symbol] = spreads[m.symbol]
    return chosen
