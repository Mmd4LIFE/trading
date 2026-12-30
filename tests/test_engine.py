import json

import pytest

from app.config import ConfigError, Settings
from app.data.candles import DAY
from app.engine.broker import PaperBroker
from app.engine.engine import ControlError
from app.engine.store import Store
from app.exchange.client import Order, UnknownOrderState, WallexError
from app.exchange.feed import MarketFeed
from app.strategies import ensemble

pytestmark = pytest.mark.asyncio


async def started(make_engine, **kw):
    e = make_engine(**kw)
    await e.start()
    await e.tick()
    return e


async def test_rebalance_buys_and_protects(make_engine):
    e = await started(make_engine)
    h = e.store.holdings()
    assert set(h) == {"BTCUSDT", "ETHUSDT"}
    assert 0 < e.invested() <= 60 and e.cash > 0
    assert e.equity() == pytest.approx(100, abs=0.2)
    assert all(x["stop_order"] and x["stop"] < e.price(s) for s, x in h.items())
    assert any("Opened BTC position" in a for a in e.alerts)
    assert any("Opened ETH position" in a for a in e.alerts)
    n = len(e.store.trades())
    await e.tick()
    assert len(e.store.trades()) == n  # once per day


async def test_downtrend_exits(make_engine):
    e = await started(make_engine)
    e.client.trend = -5.0
    e.client.now += DAY
    await e.tick()
    assert not e.store.holdings() and not e.store.active_orders()
    realized = sum(t["pnl"] for t in e.store.trades() if t["pnl"] is not None)
    assert e.cash == pytest.approx(100 + realized)
    assert any("Daily summary" in a for a in e.alerts)
    assert any("Closed BTC position" in a for a in e.alerts)
    assert any("Closed ETH position" in a for a in e.alerts)


async def test_stop_triggers_and_blocks_reentry(make_engine):
    e = await started(make_engine)
    e.client.px["BTCUSDT"] *= 0.8
    await e.tick()
    assert "BTCUSDT" not in e.store.holdings()
    e.store.set("last_rebalance", -1)
    e.store.set("loss_block", -1)
    await e.tick()
    assert "BTCUSDT" not in e.store.holdings()


async def test_wide_spread_delays_buy(make_engine):
    e = make_engine()
    e.client.spread = 0.02
    await e.start()
    await e.tick()
    assert not e.store.holdings()
    e.client.spread = 0.001
    e.client.now += 700
    await e.tick()
    assert e.store.holdings()


async def test_risk_limits(make_engine):
    e = await started(make_engine)
    e.store.set("cash", e.cash - 4)
    await e.tick()
    assert e.store.get("loss_block") is not None and e.status == "running"
    e.store.set("cash", e.cash - 12)
    await e.tick()
    assert e.status == "halted" and not e.store.holdings()
    await e.control("resume")
    assert e.status == "running"


async def test_controls(make_engine):
    e = await started(make_engine)
    await e.control("pause")
    with pytest.raises(ControlError):
        await e.control("pause")
    await e.control("cancel_orders")
    assert not e.store.active_orders()
    e.client.px["ETHUSDT"] *= 0.8  # software stop still protects
    await e.tick()
    assert "ETHUSDT" not in e.store.holdings()
    await e.control("resume")
    assert e.store.active_orders("BTCUSDT")
    await e.control("emergency_stop")
    assert e.status == "halted" and not e.store.holdings() and not e.store.active_orders()


async def test_risk_bounds(make_engine):
    e = make_engine()
    await e.update_risk({"target_vol": 0.15})
    assert make_engine(store=e.store).risk.target_vol == 0.15
    with pytest.raises(ValueError):
        await e.update_risk({"max_drawdown": 0.9})


async def test_restart_recovers_unrecorded_fill(make_engine):
    e = make_engine()
    await e.start()
    e.store.add_order(client_id="TB_X", symbol="BTCUSDT", side="BUY", type="LIMIT", purpose="trade",
                      qty=0.0002, price=51000, reason="r")
    await e.broker.place("TB_X", e.markets["BTCUSDT"], "BUY", "LIMIT", 0.0002, 51000)
    e2 = make_engine(market=e.client, store=e.store)
    await e2.start()
    assert e2.store.holding("BTCUSDT")["qty"] == pytest.approx(0.0002 * (1 - 0.0013))
    await e2.sync_orders()
    assert len(e2.store.trades()) == 1


async def test_budget_change(make_engine):
    store = Store(":memory:")
    make_engine(store=store, budget=20)
    e = make_engine(store=store, budget=100)
    assert e.cash == 100


class FakeLive(PaperBroker):
    live = True

    def __init__(self, *a):
        super().__init__(*a)
        self.bal = {"USDT": (500.0, 0.0), "BTC": (1.0, 0.0), "ETH": (10.0, 0.0)}
        self.fail = None
        self.extra = []

    async def balances(self):
        return self.bal

    async def open_orders(self):
        return await super().open_orders() + self.extra

    async def place(self, cid, m, side, type_, *a):
        if self.fail and type_ in self.fail[0]:
            raise self.fail[1]
        return await super().place(cid, m, side, type_, *a)


async def test_live_reconciliation_halts(make_engine):
    e = await started(make_engine, broker_cls=FakeLive)
    assert e.invested() < 100  # only the assigned budget is used
    e.broker.bal["BTC"] = (0.0, 0.0)
    e.client.now += 1000
    await e.tick()
    assert e.status == "halted"
    with pytest.raises(ControlError):
        await e.control("resume")
    e.broker.bal["BTC"] = (1.0, 0.0)
    await e.control("resume")
    assert e.status == "running"


async def test_manual_orders_untouched(make_engine):
    e = await started(make_engine, broker_cls=FakeLive)
    e.broker.extra = [Order("LIMIT-manual", "BTCUSDT", "BUY", "LIMIT", "NEW", True, 1, 1)]
    await e.control("emergency_stop")
    assert e.store.order("LIMIT-manual") is None


async def test_unknown_order_halts(make_engine):
    e = make_engine(broker_cls=FakeLive)
    e.broker.fail = ({"LIMIT"}, UnknownOrderState("timeout"))
    await e.start()
    await e.tick()
    assert e.status == "halted"


async def test_rejected_stop_falls_back(make_engine):
    e = make_engine(broker_cls=FakeLive)
    e.broker.fail = ({"STOP_MARKET", "STOP_LIMIT"}, WallexError("nope", 422))
    await e.start()
    await e.tick()
    assert e.store.holdings() and not e.store.active_orders()
    e.client.px["BTCUSDT"] *= 0.8
    await e.tick()
    assert "BTCUSDT" not in e.store.holdings()


async def test_live_requires_approval():
    with pytest.raises(ConfigError):
        Settings(mode="live", budget=20, api_key="k").validate()
    with pytest.raises(ConfigError):
        Settings(live_approved=True, dev_no_auth=True).validate()
    Settings(mode="live", budget=20, api_key="k", live_approved=True).validate()


async def test_feed_parsing():
    f = MarketFeed(None, ["BTCUSDT"])
    from app.exchange.client import Book
    f.books["BTCUSDT"] = Book([(1, 1)], [(2, 1)], 0)
    f.side_ts = {("BTCUSDT", "bid"): 0, ("BTCUSDT", "ask"): 0}
    msg = {"push": {"channel": "orderbook:BTCUSDT@buyDepth",
                    "pub": {"data": {"message": [{"price": 1.5, "quantity": 2}]}}}}
    assert f.handle("{}\n" + json.dumps(msg))
    assert f.books["BTCUSDT"].bid == 1.5 and f.books["BTCUSDT"].ts == 0


async def test_rebalance_band():
    assert ensemble.rebalance_amount(10, 11) == 0
    assert ensemble.rebalance_amount(10, 20) == 10
    assert ensemble.rebalance_amount(0.5, 0) == -0.5


async def test_live_roundtrip_check(monkeypatch, capsys):
    from app import check
    from conftest import FakeMarket
    m = FakeMarket()
    async def bal(): return {"USDT": (500.0, 0.0)}
    m.balances = bal
    monkeypatch.setattr(check, "MarketFeed", lambda c, s: m)
    monkeypatch.setattr(check, "LiveBroker", lambda c: FakeLive(Store(":memory:"), m, 0.0013))
    assert await check.roundtrip(Settings(), m)
    assert "sold back" in capsys.readouterr().out


async def test_diversified_trades_and_remembers_other_coins(make_engine):
    from conftest import FakeMarket
    m = FakeMarket()
    m.px = {"BTCUSDT": 50000.0, "ETHUSDT": 2000.0, "SOLUSDT": 150.0}
    orig = m.candles

    async def candles(symbol, *a):
        return [(*r[:5], 1e6) for r in await orig(symbol, *a)]
    m.candles = candles
    e = make_engine(market=m, budget=500)
    e.strategy = "diversified_trend"
    await e.start()
    await e.tick()
    assert "SOLUSDT" in e.store.holdings()
    e2 = make_engine(market=m, store=e.store, budget=500)
    e2.strategy = "diversified_trend"
    await e2.start()
    assert "SOLUSDT" in e2.books
    await e2.control("emergency_stop")
    assert not e2.store.holdings()
    assert any("Closed SOL position" in a for a in e2.alerts)
