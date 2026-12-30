import json

import httpx
import numpy as np
import pytest

from app.backtest.engine import Costs, Panel, buy_and_hold, run, weekly_dca
from app.backtest.metrics import metrics
from app.backtest.walkforward import combos, folds, neighbors, perturb
from app.data.candles import DAY, HOUR, Candles, CandleStore, download, fill_gaps, resample
from app.engine.risk import RiskConfig, position_size
from app.exchange.client import Order, UnknownOrderState, WallexClient, fmt_decimal
from app.strategies.base import Context, Enter, Exit, StartGrid, Strategy
from app.strategies.library import STRATEGIES, build

T0 = 1_700_006_400 - 1_700_006_400 % DAY
FREE = Costs(0, 0, {}, 0, 0, 1, 1, 0)


def candles(prices, lows=None, highs=None):
    p = np.asarray(prices, float)
    o = np.concatenate(([p[0]], p[:-1]))
    h = np.maximum(o, p) if highs is None else np.asarray(highs, float)
    l = np.minimum(o, p) if lows is None else np.asarray(lows, float)
    return Candles(T0 + np.arange(len(p)) * HOUR, o, h, l, p, np.full(len(p), 1000.0))


def walk(n=24 * 400, seed=1):
    rng = np.random.default_rng(seed)
    return candles(100 * np.exp(np.cumsum(rng.normal(0.0002, 0.01, n))))


class Scripted(Strategy):
    defaults = {"tf": 1}

    def __init__(self, script):
        super().__init__()
        self.script = script

    def compute(self, s):
        pass

    def on_bar(self, ctx):
        return self.script.get((ctx.now - T0) // HOUR, [])


def backtest(c, script, costs=FREE, risk=None):
    panel = Panel({"BTCUSDT": c})
    s = Scripted(script)
    s.prepare(panel.raw)
    return run(panel, s, T0, T0 + len(c) * HOUR, costs, risk)


def test_resample_and_gaps():
    c = candles(range(1, 11))
    r = resample(c, 4 * HOUR)
    assert list(r.c) == [4, 8] and list(r.v) == [4000, 4000] and r.h[1] == 8
    g = Candles.from_rows([(0, 1, 1, 1, 1, 5), (2 * HOUR, 2, 2, 2, 2, 5)])
    f = fill_gaps(g)
    assert list(f.c) == [1, 1, 2] and f.v[1] == 0


def test_stop_loses_about_one_percent():
    prices = [100.0] * 40
    prices[10:] = [80.0] * 30
    r = backtest(candles(prices), {5: [Enter("BTCUSDT", 95, 0.1, "x")]})
    assert r.trades[0]["reason"] == "Stop-loss"
    assert r.equity[-1] == pytest.approx(99.0)


def test_costs_reduce_result():
    script = {5: [Enter("BTCUSDT", 90, 0.1, "x")], 20: [Exit("BTCUSDT", "y")]}
    c = candles([100.0] * 40)
    assert backtest(c, script).equity[-1] == pytest.approx(100)
    costs = Costs()
    r = backtest(c, script, costs)
    assert r.equity[-1] < 100 and r.fees > 0
    assert backtest(c, script, costs.scaled(2)).equity[-1] < r.equity[-1]


def test_small_edge_and_min_notional_skipped():
    c = candles([100.0] * 40)
    assert not backtest(c, {5: [Enter("BTCUSDT", 90, 0.001, "x")]}, Costs()).trades
    assert position_size(RiskConfig(), 5, 5, 0.1, 0.005) == 0


def test_grid_round_trip():
    prices = [100.0] * 40
    prices[10], prices[12] = 97.0, 101.0
    r = backtest(candles(prices), {5: [StartGrid("BTCUSDT", [98.0], 0.02, 90, 110, "g")]})
    assert r.trades[0]["reason"] == "Grid sell" and r.trades[0]["ret"] == pytest.approx(0.02)


def test_benchmarks_and_metrics():
    panel = Panel({"BTCUSDT": candles(np.linspace(100, 200, 24 * 30))})
    end = T0 + 30 * DAY
    m = metrics(buy_and_hold(panel, T0, end, FREE))
    assert m["total_return"] == pytest.approx(1.0) and m["max_drawdown"] == 0
    assert 0 < metrics(weekly_dca(panel, T0, end, FREE))["total_return"] < 1


@pytest.mark.parametrize("name", list(STRATEGIES))
def test_no_lookahead(name):
    data = {"BTCUSDT": walk(seed=1), "ETHUSDT": walk(seed=2)}
    cut = 24 * 300
    full, part = build(name), build(name)
    full.prepare(data)
    part.prepare({k: v.slice(0, cut) for k, v in data.items()})
    for sym in data:
        for k, arr in part.series[sym].ind.items():
            np.testing.assert_allclose(full.series[sym].ind[k][:len(arr)], arr, equal_nan=True)
    for now in range(T0 + 24 * 250 * HOUR, T0 + cut * HOUR + 1, full.step):
        assert full.on_bar(Context(now)) == part.on_bar(Context(now))


@pytest.mark.parametrize("name", list(STRATEGIES))
def test_strategies_run(name):
    panel = Panel({"BTCUSDT": walk(seed=3), "ETHUSDT": walk(seed=4)})
    s = build(name)
    s.prepare(panel.raw)
    r = run(panel, s, T0 + 150 * DAY, T0 + 400 * DAY, Costs())
    assert np.isfinite(r.equity).all() and (r.equity > 0).all()


def test_walkforward_helpers():
    fl = folds(0, 1000 * DAY)
    assert all(a <= b - 365 * DAY and b < c for a, b, c in fl)
    assert all(x[2] == y[1] for x, y in zip(fl, fl[1:])) and fl[-1][2] == 1000 * DAY
    grid = STRATEGIES["momentum"].param_grid
    labels = {frozenset(perturb(grid, p)) for p in combos(grid)}
    assert len(labels) == 1
    for p in combos(grid):
        assert p not in neighbors(grid, p) and p not in perturb(grid, p).values()


def test_order_parsing():
    o = Order.from_api({"symbol": "GRAMUSDT", "side": "BUY", "executedQty": "16", "executedSum": "15.808",
                        "executedPrice": "1.5", "fills": [{"fee": "0.0208", "feeAsset": "GRAM"}]})
    assert o.avg_price == pytest.approx(0.988) and o.fee_base == 0.0208
    assert fmt_decimal(1.23456, 2) == "1.23" and fmt_decimal(1.231, 2, up=True) == "1.24"


@pytest.mark.asyncio
async def test_download_chunks_and_resumes():
    calls = []

    def handler(req):
        a, b = int(req.url.params["from"]), int(req.url.params["to"])
        calls.append(b - a)
        ts = list(range(a, b, HOUR))
        return httpx.Response(200, json={"s": "ok", "t": ts, **{k: ["1"] * len(ts) for k in "ohlcv"}})

    client, store = WallexClient(transport=httpx.MockTransport(handler)), CandleStore(":memory:")
    assert await download(client, store, "X", T0, T0 + 60 * DAY) == 60 * 24
    assert max(calls) <= 28 * DAY
    assert await download(client, store, "X", T0, T0 + 61 * DAY) == 24


@pytest.mark.asyncio
async def test_order_is_never_resent(monkeypatch):
    posts = []

    async def nosleep(_):
        pass

    monkeypatch.setattr("app.exchange.client.asyncio.sleep", nosleep)

    def handler(req):
        if req.method == "POST":
            posts.append(json.loads(req.content))
            return httpx.Response(502)
        return httpx.Response(404, json={"success": False})

    client = WallexClient("k", transport=httpx.MockTransport(handler))
    with pytest.raises(UnknownOrderState):
        await client.place_order("TB_1", "BTCUSDT", "BUY", "LIMIT", "1", "1")
    assert len(posts) == 1


def test_allocation_simulator():
    from app.backtest.allocation import CANDIDATES, Daily, simulate
    data = {"BTCUSDT": walk(seed=5), "ETHUSDT": walk(seed=6)}
    full = Daily(Panel(data))
    part = Daily(Panel({k: v.slice(0, 24 * 300) for k, v in data.items()}))
    with np.errstate(all="ignore"):
        for fn, *_ in CANDIDATES.values():
            w = fn(full)
            assert (w >= 0).all() and (w.sum(1) <= 1 + 1e-9).all()
            np.testing.assert_allclose(w[:300], fn(part), atol=1e-12)
            r = simulate(full, w, T0 + 200 * DAY, T0 + 400 * DAY, Costs())
            assert len(r.t) == 200 * 24 and r.equity[-1] == pytest.approx(100 + sum(t["pnl"] for t in r.trades))
    flat = np.zeros_like(full.c)
    flat[:, 0] = 1.0
    r = simulate(full, flat, T0 + 10 * DAY, T0 + 50 * DAY, FREE)
    assert r.equity[-1] == pytest.approx(100 * full.c[49, 0] / full.o[10, 0])
