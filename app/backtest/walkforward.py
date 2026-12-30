"""Walk-forward evaluation and qualification of strategies."""
from __future__ import annotations

import itertools
import statistics

import numpy as np

from app.backtest.engine import Costs, Panel, Result, buy_and_hold, run, weekly_dca
from app.backtest.metrics import metrics
from app.data.candles import DAY
from app.engine.risk import RiskConfig
from app.strategies.library import STRATEGIES, build

CAPITAL = 100.0
TRAIN_DAYS, TEST_DAYS = 365, 180
RULES = {"max_drawdown": 0.20, "min_trades": 10, "min_neighbor_share": 0.6}


def combos(grid: dict) -> list[dict]:
    keys = list(grid)
    return [dict(zip(keys, v)) for v in itertools.product(*(grid[k] for k in keys))]


def neighbors(grid: dict, params: dict) -> list[dict]:
    out = []
    for k, values in grid.items():
        j = values.index(params[k])
        out += [{**params, k: values[n]} for n in (j - 1, j + 1) if 0 <= n < len(values)]
    return out


def perturb(grid: dict, params: dict) -> dict:
    """One-step variations keyed by a stable label, so they can be chained across folds."""
    out = {}
    for k, values in grid.items():
        j, n = values.index(params[k]), len(values)
        if n == 2:
            out[(k, 1)] = {**params, k: values[1 - j]}
        elif n > 2:
            up = j + 1 if j + 1 < n else j - 2
            down = j - 1 if j > 0 else j + 2
            out[(k, 1)] = {**params, k: values[up]}
            out[(k, -1)] = {**params, k: values[down]}
    return out


def folds(start: int, end: int, train_days=TRAIN_DAYS, test_days=TEST_DAYS):
    """Expanding-window folds: (train_start, test_start, test_end)."""
    out, t = [], start + train_days * DAY
    while t < end:
        stop = min(t + test_days * DAY, end)
        if end - stop < 60 * DAY:
            stop = end
        out.append((start, t, stop))
        t = stop
    return out


def curve(r: Result, points=200) -> list:
    step = max(1, len(r.t) // points)
    idx = list(range(0, len(r.t), step))
    if idx[-1] != len(r.t) - 1:
        idx.append(len(r.t) - 1)
    return [[int(r.t[i]), round(float(r.equity[i]), 3)] for i in idx]


def _key(p):
    return tuple(sorted(p.items()))


def evaluate(name: str, panel: Panel, fl: list, costs: Costs, risk: RiskConfig, bench: dict) -> dict:
    cls = STRATEGIES[name]
    grid = cls.param_grid
    all_params = combos(grid)
    cache = {}

    def strat(p):
        k = _key(p)
        if k not in cache:
            cache[k] = build(name, p)
            cache[k].prepare(panel.raw)
        return cache[k]

    def best(a, b):
        """Pick the settings in the strongest region, averaging each score with its neighbors."""
        res = {_key(p): metrics(run(panel, strat(p), a, b, costs, risk)) for p in all_params}

        def score(p):
            own = res[_key(p)]
            near = [res[_key(q)]["sharpe"] for q in neighbors(grid, p)]
            return (own["trades"] >= 4, (own["sharpe"] + sum(near) / len(near)) / 2 if near else own["sharpe"])

        p = max(all_params, key=score)
        return p, res[_key(p)]

    start, end = fl[0][1], fl[-1][2]
    chosen = [(b, c, *best(a, b)) for a, b, c in fl]
    schedule = [(b, strat(p)) for b, _, p, _ in chosen]
    oos = run(panel, schedule, start, end, costs, risk)
    m = metrics(oos)
    m2 = metrics(run(panel, schedule, start, end, costs.scaled(2), risk))

    variations = [perturb(grid, p) for _, _, p, _ in chosen]
    neigh = []
    for label in variations[0]:
        sched = [(b, strat(v[label])) for (b, *_), v in zip(chosen, variations)]
        neigh.append(float(run(panel, sched, start, end, costs, risk).equity[-1] / CAPITAL - 1))
    share = sum(x > 0 for x in neigh) / len(neigh) if neigh else 0.0
    median = statistics.median(neigh) if neigh else 0.0

    fold_info, prev = [], CAPITAL
    for b, c, p, train in chosen:
        level = float(oos.equity[min(panel.idx(c) - panel.idx(start), len(oos.equity)) - 1])
        fold_info.append({"start": b, "end": c, "params": p, "train_sharpe": train["sharpe"],
                          "test_return": level / prev - 1})
        prev = level

    checks = {
        "profitable": m["total_return"] > 0,
        "drawdown": m["max_drawdown"] < RULES["max_drawdown"],
        "beats_buy_hold": m["sharpe"] > bench["sharpe"],
        "double_costs": m2["total_return"] > 0,
        "stable_params": median > 0 and share >= RULES["min_neighbor_share"],
        "enough_trades": m["trades"] >= RULES["min_trades"],
    }
    final, _ = best(start - (fl[0][1] - fl[0][0]), end)
    return {
        "name": name, "title": cls.title, "description": cls.description,
        "symbols": sorted(strat(final).series), "params": final, "metrics": m,
        "double_cost_metrics": m2, "neighbor_median_return": median, "neighbor_share": share,
        "checks": checks, "qualified": all(checks.values()), "folds": fold_info, "curve": curve(oos),
    }


def benchmarks(panel: Panel, start: int, end: int, costs: Costs) -> dict:
    bh = buy_and_hold(panel, start, end, costs)
    dca = weekly_dca(panel, start, end, costs)
    cash = Result(bh.t, np.full(len(bh.t), CAPITAL), [], 0.0)
    return {k: {"title": title, "metrics": metrics(r), "curve": curve(r)} for k, title, r in (
        ("buy_hold", "Buy and hold BTC", bh), ("dca", "Weekly fixed BTC buying", dca), ("cash", "Hold USDT", cash))}
