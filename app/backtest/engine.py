"""Hourly event-driven backtester with fees, spread, slippage and minimum order size."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from app.data.candles import DAY, HOUR, Candles, fill_gaps
from app.engine.risk import RiskConfig, edge_ok, grid_level_size, position_size
from app.strategies.base import Context, Enter, Exit, Held, MoveStop, StartGrid, StopGrid, Strategy


@dataclass
class Costs:
    maker: float = 0.0010
    taker: float = 0.0013
    spreads: dict[str, float] = field(default_factory=dict)
    default_spread: float = 0.003
    slippage: float = 0.0005
    scale: float = 1.0
    min_notional: float = 1.0
    stop_slippage: float = 0.002

    def spread(self, sym):
        return self.spreads.get(sym, self.default_spread)

    def impact(self, sym):
        """One-way price penalty for an immediate fill."""
        return (self.spread(sym) / 2 + self.slippage) * self.scale

    @property
    def taker_fee(self):
        return self.taker * self.scale

    @property
    def maker_fee(self):
        return self.maker * self.scale

    def roundtrip(self, sym):
        return 2 * (self.taker_fee + self.impact(sym))

    def scaled(self, k):
        return Costs(self.maker, self.taker, self.spreads, self.default_spread, self.slippage,
                     self.scale * k, self.min_notional, self.stop_slippage)


@dataclass
class Result:
    t: np.ndarray
    equity: np.ndarray
    trades: list[dict]
    fees: float


class Panel:
    """Hourly candles aligned on one time axis."""

    def __init__(self, data: dict[str, Candles]):
        self.raw = {s: fill_gaps(c) for s, c in data.items() if len(c)}
        self.t0 = min(int(c.t[0]) for c in self.raw.values())
        t1 = max(int(c.t[-1]) for c in self.raw.values())
        self.t = np.arange(self.t0, t1 + 1, HOUR)
        self.bars: dict[str, list] = {}
        self.close: dict[str, np.ndarray] = {}
        for s, c in self.raw.items():
            off = (int(c.t[0]) - self.t0) // HOUR
            arr = np.full((len(self.t), 4), np.nan)
            arr[off:off + len(c)] = np.column_stack([c.o, c.h, c.l, c.c])
            if off + len(c) < len(self.t):
                arr[off + len(c):] = c.c[-1]
            self.close[s] = arr[:, 3]
            self.bars[s] = arr.tolist()

    def idx(self, t: int) -> int:
        return int(min(max((t - self.t0) // HOUR, 0), len(self.t)))


def run(panel: Panel, strat, start: int, end: int, costs: Costs,
        risk: RiskConfig | None = None, capital: float = 100.0) -> Result:
    """Run a prepared strategy over [start, end). Signals at a bar close fill at the next open.

    `strat` may also be a list of (switch_time, strategy); open positions carry over each switch.
    """
    risk = risk or RiskConfig()
    i0, i1 = panel.idx(start), panel.idx(end)
    schedule = list(strat) if isinstance(strat, list) else [(start, strat)]
    strat = schedule[0][1]
    syms = {s for _, st in schedule for s in st.series if s in panel.bars}
    bars = {s: panel.bars[s] for s in syms}
    cash, fees = capital, 0.0
    pos: dict[str, dict] = {}
    grids: dict[str, dict] = {}
    last_exit: dict[str, int] = {}
    trades: list[dict] = []
    pending: list = []
    eq = np.empty(max(i1 - i0, 0))
    day, day_start = -1, capital

    def value(i):
        v = cash
        for s, p in pos.items():
            v += p["qty"] * bars[s][i][3]
        for s, g in grids.items():
            v += sum(lv["qty"] for lv in g["lv"]) * bars[s][i][3]
        return v

    def free():
        return cash - sum(g["size"] for g in grids.values() for lv in g["lv"] if not lv["qty"])

    def sell(s, qty, cost, price, fee, opened, reason, t):
        nonlocal cash, fees
        gross = qty * price
        cash += gross * (1 - fee)
        fees += gross * fee
        trades.append({"symbol": s, "opened": opened, "closed": t, "pnl": gross * (1 - fee) - cost,
                       "ret": gross * (1 - fee) / cost - 1, "reason": reason})

    def close(s, price, t, reason):
        p = pos.pop(s)
        sell(s, p["qty"], p["cost"], price * (1 - costs.impact(s)), costs.taker_fee, p["t"], reason, t)
        last_exit[s] = t

    def close_grid(s, price, t, reason):
        g = grids.pop(s)
        for lv in g["lv"]:
            if lv["qty"]:
                sell(s, lv["qty"], lv["cost"], price * (1 - costs.impact(s)), costs.taker_fee, lv["t"], reason, t)
        last_exit[s] = t

    for i in range(i0, i1):
        t = panel.t0 + i * HOUR
        if t // DAY != day:
            day, day_start = t // DAY, (eq[i - i0 - 1] if i > i0 else capital)

        if pending:
            equity = eq[i - i0 - 1]
            blocked = equity <= day_start * (1 - risk.daily_loss_limit)
            for a in pending:
                s = a.symbol
                o = bars[s][i][0]
                if isinstance(a, Exit):
                    if s in pos:
                        close(s, o, t, a.reason)
                elif isinstance(a, StopGrid):
                    if s in grids:
                        close_grid(s, o, t, a.reason)
                elif isinstance(a, MoveStop):
                    if s in pos:
                        pos[s]["stop"] = max(pos[s]["stop"], a.stop)
                elif blocked or len(pos) + len(grids) >= risk.max_positions or costs.spread(s) > risk.max_spread:
                    continue
                elif isinstance(a, Enter) and s not in pos:
                    rt = costs.roundtrip(s)
                    price = o * (1 + costs.impact(s))
                    if price <= a.stop or not edge_ok(risk, a.expected_gain, rt):
                        continue
                    size = position_size(risk, equity, free(), 1 - a.stop / price, rt, costs.min_notional)
                    if size:
                        cash -= size
                        fees += size * costs.taker_fee
                        pos[s] = {"qty": size / price * (1 - costs.taker_fee), "cost": size, "entry": price,
                                  "stop": a.stop, "target": a.target, "t": t}
                elif isinstance(a, StartGrid) and s not in grids:
                    if not edge_ok(risk, a.step, 2 * costs.maker_fee):
                        continue
                    size = grid_level_size(risk, equity, free(), a.levels, a.stop, costs.roundtrip(s),
                                           costs.min_notional)
                    if size:
                        grids[s] = {"size": size, "step": a.step, "stop": a.stop, "upper": a.upper,
                                    "lv": [{"buy": b, "qty": 0.0, "cost": 0.0, "t": 0} for b in a.levels]}
            pending = []

        for s in list(pos):
            p = pos[s]
            o, h, l, _ = bars[s][i]
            if l <= p["stop"]:
                close(s, min(o, p["stop"]) * (1 - costs.stop_slippage * costs.scale), t, "Stop-loss")
            elif p["target"] and h >= p["target"]:
                close(s, max(o, p["target"]), t, "Take-profit")

        for s in list(grids):
            g = grids[s]
            o, h, l, _ = bars[s][i]
            for lv in g["lv"]:
                if lv["qty"]:
                    target = lv["buy"] * (1 + g["step"])
                    if h > target:
                        sell(s, lv["qty"], lv["cost"], target, costs.maker_fee, lv["t"], "Grid sell", t)
                        lv["qty"] = 0.0
                elif l < lv["buy"]:
                    price = min(o, lv["buy"])
                    cash -= g["size"]
                    fees += g["size"] * costs.maker_fee
                    lv.update(qty=g["size"] / price * (1 - costs.maker_fee), cost=g["size"], t=t)
            if l <= g["stop"]:
                close_grid(s, min(o, g["stop"]) * (1 - costs.stop_slippage * costs.scale), t, "Grid stop-loss")

        eq[i - i0] = value(i) if (pos or grids) else cash

        now = t + HOUR
        while len(schedule) > 1 and now >= schedule[1][0]:
            schedule.pop(0)
            strat = schedule[0][1]
        if i < i1 - 1 and strat.due(now):
            ctx = Context(now, {s: Held(s, p["entry"], p["stop"], p["t"], p["target"]) for s, p in pos.items()},
                          grids, last_exit)
            acts = strat.on_bar(ctx)
            pending = sorted(acts, key=lambda a: (isinstance(a, (Enter, StartGrid)), -getattr(a, "score", 0)))

    if i1 > i0:
        t = panel.t0 + i1 * HOUR
        for s in list(pos):
            close(s, bars[s][i1 - 1][3], t, "End of test")
        for s in list(grids):
            close_grid(s, bars[s][i1 - 1][3], t, "End of test")
        eq[-1] = cash
    return Result(panel.t[i0:i1] + HOUR, eq, trades, fees)


def buy_and_hold(panel: Panel, start: int, end: int, costs: Costs, sym="BTCUSDT", capital=100.0) -> Result:
    i0, i1 = panel.idx(start), panel.idx(end)
    price = panel.bars[sym][i0][0] * (1 + costs.impact(sym))
    qty = capital / price * (1 - costs.taker_fee)
    eq = qty * panel.close[sym][i0:i1]
    eq[-1] *= (1 - costs.impact(sym)) * (1 - costs.taker_fee)
    return Result(panel.t[i0:i1] + HOUR, eq, [{"pnl": eq[-1] - capital, "ret": eq[-1] / capital - 1}],
                  capital * costs.taker_fee)


def weekly_dca(panel: Panel, start: int, end: int, costs: Costs, sym="BTCUSDT", capital=100.0) -> Result:
    """Spread the capital evenly over weekly buys across the period."""
    i0, i1 = panel.idx(start), panel.idx(end)
    week = 7 * 24
    n = max(1, -(-(i1 - i0) // week))
    amount, cash, qty = capital / n, capital, 0.0
    eq = np.empty(i1 - i0)
    for k, i in enumerate(range(i0, i1)):
        if k % week == 0:
            price = panel.bars[sym][i][0] * (1 + costs.impact(sym))
            qty += amount / price * (1 - costs.taker_fee)
            cash -= amount
        eq[k] = cash + qty * panel.close[sym][i]
    eq[-1] = cash + qty * panel.close[sym][i1 - 1] * (1 - costs.impact(sym)) * (1 - costs.taker_fee)
    return Result(panel.t[i0:i1] + HOUR, eq, [{"pnl": eq[-1] - capital, "ret": eq[-1] / capital - 1}],
                  capital * costs.taker_fee)
