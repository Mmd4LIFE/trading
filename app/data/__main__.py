"""python -m app.data [--days 1950] [--size 8]"""
import argparse
import asyncio
import json
import time

from app.config import Settings
from app.data.candles import DAY, CandleStore, download
from app.data.universe import select_universe
from app.exchange.client import WallexClient


async def main(days: int, size: int) -> None:
    s = Settings.from_env()
    client, store = WallexClient(), CandleStore(s.data_dir / "candles.db")
    try:
        path = s.data_dir / "universe.json"
        if path.exists():
            universe = json.loads(path.read_text())
        else:
            universe = await select_universe(client, size)
            path.write_text(json.dumps(universe, indent=2))
        start = int(time.time()) - days * DAY
        for symbol, spread in universe.items():
            n = await download(client, store, symbol, start)
            print(f"{symbol}: spread {spread:.3%}, {n} new candles, {len(store.load(symbol))} total", flush=True)
    finally:
        await client.close()
        store.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=1950)
    p.add_argument("--size", type=int, default=8)
    a = p.parse_args()
    asyncio.run(main(a.days, a.size))
