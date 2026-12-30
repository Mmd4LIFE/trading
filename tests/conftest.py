import time

import numpy as np
import pytest

from app.config import Settings
from app.data.candles import DAY
from app.engine.broker import PaperBroker
from app.engine.engine import Engine
from app.engine.store import Store
from app.exchange.client import Book, Market


class FakeMarket:
    def __init__(self):
        self.now = (int(time.time()) // DAY) * DAY + 3600
        self.px = {"BTCUSDT": 50000.0, "ETHUSDT": 2000.0}
        self.trend = 1.0
        self.spread = 0.001
        self.books = {}
        self.connected = True

    async def markets(self):
        out = {s: Market(s, s[:-4], "USDT", p, 1e6, 8, 2, 1.0, True) for s, p in self.px.items()}
        out["USDTTMN"] = Market("USDTTMN", "USDT", "TMN", 300000.0, 1e6, 2, 0, 1.0, True)
        return out

    async def fees(self):
        return {}

    async def candles(self, symbol, res, a, b):
        n = (b - a) // DAY
        rng = np.random.default_rng(0)
        path = np.exp(np.cumsum(self.trend * 0.004 + rng.normal(0, 0.02, n)))
        path = path / path[-1] * self.px.get(symbol, 100.0)
        return [(a + i * DAY, p, p, p, p, 1.0) for i, p in enumerate(path)]

    async def get(self, symbol, max_age=None):
        p, h = self.px.get(symbol, 100.0), self.spread / 2
        self.books[symbol] = Book([(p * (1 - h), 100.0)], [(p * (1 + h), 100.0)])
        return self.books[symbol]


@pytest.fixture
def make_engine(tmp_path):
    def make(market=None, store=None, broker_cls=PaperBroker, **kw):
        market = market or FakeMarket()
        store = store or Store(":memory:")
        s = Settings(data_dir=tmp_path, **kw)
        alerts = []

        async def notify(level, msg):
            alerts.append(msg)

        e = Engine(s, store, market, market, broker_cls(store, market, s.taker_fee), notify,
                   fill_wait=0.01, clock=lambda: market.now)
        e.alerts = alerts
        return e
    return make
