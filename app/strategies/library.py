"""Candidate strategies."""
from __future__ import annotations

import math

import numpy as np

from app.data.candles import DAY
from app.strategies import indicators as ind
from app.strategies.base import Context, Enter, Exit, MoveStop, Series, StartGrid, StopGrid, Strategy

CORE = ("BTCUSDT", "ETHUSDT")


def ok(*values) -> bool:
    return all(not math.isnan(v) for v in values)


class TrendBase(Strategy):
    symbols = CORE

    def manage(self, ctx: Context, sym: str, s: Series, i: int, exit_reason: str | None) -> list:
        if exit_reason:
            return [Exit(sym, exit_reason)]
        stop = s.c.c[i] - self.p["atr_mult"] * s.ind["atr"][i]
        return [MoveStop(sym, float(stop))] if stop > ctx.held[sym].stop else []

    def enter(self, sym, s, i, reason) -> Enter:
        price, dist = float(s.c.c[i]), float(self.p["atr_mult"] * s.ind["atr"][i])
        return Enter(sym, price - dist, 2 * dist / price, reason, score=float(s.ind["mom"][i]))

    def on_bar(self, ctx: Context) -> list:
        out = []
        for sym, s, i in self.view(ctx.now):
            if i < 1 or not ok(s.ind["atr"][i], s.ind["mom"][i]):
                continue
            if sym in ctx.held:
                out += self.manage(ctx, sym, s, i, self.exit_signal(s, i))
            elif ctx.now - ctx.last_exit.get(sym, 0) >= self.p.get("cooldown", 2) * DAY:
                reason = self.entry_signal(s, i)
                if reason and self.liquid(sym, s, i):
                    out.append(self.enter(sym, s, i, reason))
        return out


class TrendMA(TrendBase):
    name = "trend_ma"
    title = "Trend following (moving averages)"
    description = "Hold BTC or ETH while the fast average is above the slow one; otherwise stay in USDT."
    defaults = {"tf": 24, "fast": 20, "slow": 80, "atr_mult": 3.0}
    param_grid = {"tf": [4, 24], "fast": [10, 20], "slow": [50, 100], "atr_mult": [3.0, 5.0]}

    def compute(self, s):
        s.ind["fast"] = ind.ema(s.c.c, self.bars(self.p["fast"]))
        s.ind["slow"] = ind.ema(s.c.c, self.bars(self.p["slow"]))
        s.ind["mom"] = ind.roc(s.c.c, self.bars(20))

    def entry_signal(self, s, i):
        f, sl = s.ind["fast"][i], s.ind["slow"][i]
        if ok(f, sl) and f > sl and s.c.c[i] > f:
            return f"{self.p['fast']}d average above {self.p['slow']}d average"

    def exit_signal(self, s, i):
        if s.ind["fast"][i] < s.ind["slow"][i]:
            return "Trend ended: fast average fell below slow average"


class TrendBreakout(TrendBase):
    name = "trend_breakout"
    title = "Trend following (breakout)"
    description = "Buy BTC or ETH on a break above a recent high and exit below a recent low."
    defaults = {"tf": 24, "entry": 30, "exit": 15, "atr_mult": 3.0}
    param_grid = {"tf": [4, 24], "entry": [20, 40, 60], "exit": [10, 20], "atr_mult": [3.0, 5.0]}

    def compute(self, s):
        s.ind["hi"] = ind.shift(ind.rolling_max(s.c.h, self.bars(self.p["entry"])))
        s.ind["lo"] = ind.shift(ind.rolling_min(s.c.l, self.bars(self.p["exit"])))
        s.ind["mom"] = ind.roc(s.c.c, self.bars(20))

    def entry_signal(self, s, i):
        if s.c.c[i] > s.ind["hi"][i]:
            return f"Breakout above the {self.p['entry']}d high"

    def exit_signal(self, s, i):
        if s.c.c[i] < s.ind["lo"][i]:
            return f"Fell below the {self.p['exit']}d low"


class Momentum(Strategy):
    name = "momentum"
    title = "Momentum rotation"
    description = "Each week, hold the strongest coins if they and BTC are in an uptrend."
    defaults = {"tf": 24, "lookback": 30, "top": 2, "atr_mult": 3.0, "regime": 100}
    param_grid = {"lookback": [14, 30, 60], "top": [1, 2], "atr_mult": [3.0, 5.0], "regime": [50, 100]}

    def compute(self, s):
        s.ind["mom"] = ind.roc(s.c.c, self.bars(self.p["lookback"]))
        s.ind["trend"] = ind.sma(s.c.c, self.bars(self.p["regime"]))
        s.ind["own"] = ind.sma(s.c.c, self.bars(50))

    def on_bar(self, ctx: Context) -> list:
        out, ranked, up = [], [], False
        views = {sym: (s, i) for sym, s, i in self.view(ctx.now)}
        if "BTCUSDT" in views:
            s, i = views["BTCUSDT"]
            up = bool(s.c.c[i] > s.ind["trend"][i])
        for sym, (s, i) in views.items():
            m, own, a = s.ind["mom"][i], s.ind["own"][i], s.ind["atr"][i]
            if up and ok(m, own, a) and m > 0 and s.c.c[i] > own and self.liquid(sym, s, i):
                ranked.append((float(m), sym))
        ranked.sort(reverse=True)
        keep = {sym for _, sym in ranked[: self.p["top"]]}
        rebalance = (ctx.now // DAY + 3) % 7 == 0  # Mondays UTC
        for sym, held in ctx.held.items():
            if sym not in views:
                continue
            s, i = views[sym]
            if not up:
                out.append(Exit(sym, "BTC fell below its long-term average"))
            elif rebalance and sym not in keep:
                out.append(Exit(sym, "No longer among the strongest coins"))
            else:
                stop = float(s.c.c[i] - self.p["atr_mult"] * s.ind["atr"][i])
                if stop > held.stop:
                    out.append(MoveStop(sym, stop))
        if rebalance:
            for m, sym in ranked[: self.p["top"]]:
                if sym in ctx.held:
                    continue
                s, i = views[sym]
                price, dist = float(s.c.c[i]), float(self.p["atr_mult"] * s.ind["atr"][i])
                out.append(Enter(sym, price - dist, 2 * dist / price,
                                 f"Strongest coin: {m:+.0%} over {self.p['lookback']}d", score=m))
        return out


class MeanReversion(Strategy):
    name = "mean_reversion"
    title = "Mean reversion"
    description = "Buy sharp dips while the longer trend is up and sell on the rebound."
    defaults = {"tf": 4, "rsi_len": 3, "rsi_buy": 15, "trend": 100, "atr_mult": 2.5, "max_hold": 5}
    param_grid = {"tf": [4, 24], "rsi_len": [2, 4], "rsi_buy": [10, 20], "atr_mult": [2.0, 3.5]}

    def compute(self, s):
        s.ind["rsi"] = ind.rsi(s.c.c, self.p["rsi_len"])
        s.ind["trend"] = ind.sma(s.c.c, self.bars(self.p["trend"]))
        s.ind["mean"] = ind.sma(s.c.c, 10)

    def on_bar(self, ctx: Context) -> list:
        out = []
        for sym, s, i in self.view(ctx.now):
            r, tr, mean, a = (s.ind[k][i] for k in ("rsi", "trend", "mean", "atr"))
            if not ok(r, tr, mean, a):
                continue
            price = float(s.c.c[i])
            if sym in ctx.held:
                if price > mean or r > 70:
                    out.append(Exit(sym, "Price rebounded"))
                elif ctx.now - ctx.held[sym].opened_at >= self.p["max_hold"] * DAY:
                    out.append(Exit(sym, "Time limit reached"))
            elif price > tr and r < self.p["rsi_buy"] and price < mean and self.liquid(sym, s, i):
                dist = float(self.p["atr_mult"] * a)
                out.append(Enter(sym, price - dist, float(mean / price - 1),
                                 f"Dip in an uptrend (RSI {r:.0f})", target=float(mean), score=-float(r)))
        return out


class Grid(Strategy):
    name = "grid"
    title = "Grid trading"
    description = "Place staggered limit buys and sells inside a range; close everything on a breakout."
    symbols = CORE
    defaults = {"tf": 4, "width": 0.08, "levels": 5, "regime": 50}
    param_grid = {"width": [0.05, 0.08, 0.12], "levels": [4, 6], "regime": [0, 50, 100]}

    def compute(self, s):
        s.ind["trend"] = ind.sma(s.c.c, self.bars(self.p["regime"])) if self.p["regime"] else np.zeros(len(s.c))
        s.ind["mom"] = ind.roc(s.c.c, self.bars(10))

    def on_bar(self, ctx: Context) -> list:
        out = []
        for sym, s, i in self.view(ctx.now):
            price, tr, mom = float(s.c.c[i]), s.ind["trend"][i], s.ind["mom"][i]
            if not ok(tr, mom):
                continue
            g = ctx.grids.get(sym)
            if g:
                if price > g["upper"]:
                    out.append(StopGrid(sym, "Price broke above the grid range"))
                elif price < tr:
                    out.append(StopGrid(sym, "Trend turned down"))
                continue
            if price <= tr or abs(mom) > self.p["width"] * 1.5:
                continue
            if ctx.now - ctx.last_exit.get(sym, 0) < DAY:
                continue
            w, n = self.p["width"], self.p["levels"]
            step = w / n
            levels = [price * (1 - step * (k + 0.5)) for k in range(n)]
            out.append(StartGrid(sym, levels, step, price * (1 - w - step), price * (1 + w),
                                 f"Grid started in a {w:.0%} range"))
        return out


STRATEGIES: dict[str, type[Strategy]] = {c.name: c for c in (TrendMA, TrendBreakout, Momentum, MeanReversion, Grid)}


def build(name: str, params: dict | None = None) -> Strategy:
    if name not in STRATEGIES:
        raise ValueError(f"unknown strategy {name}")
    return STRATEGIES[name](**(params or {}))
