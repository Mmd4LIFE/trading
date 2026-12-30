"""Second-round research: allocation strategies with fixed, conventional settings.

Each strategy maps daily closes to target portfolio weights. Weights decided at a daily close
are traded at the next day's open.
"""
from __future__ import annotations

import numpy as np

from app.backtest.engine import Costs, Panel, Result
from app.data.candles import DAY
from app.strategies import ensemble
from app.strategies import indicators as ind
from app.strategies.ensemble import BAND, TARGET_VOL, rebalance_amount

MAX_ASSETS = 3


class Daily:
    def __init__(self, panel: Panel):
        first = (-panel.t0) % DAY // 3600
        n = (len(panel.t) - first) // 24
        self.syms = list(panel.raw)
        self.t = panel.t[first:first + n * 24:24]
        sl = slice(first, first + n * 24)
        self.c = np.column_stack([panel.close[s][sl].reshape(n, 24)[:, -1] for s in self.syms])
        self.o = np.column_stack([np.array(panel.bars[s][sl])[:, 0].reshape(n, 24)[:, 0] for s in self.syms])
        self.hourly = {s: panel.close[s][sl] for s in self.syms}
        self.ht = panel.t[sl] + 3600
        vol = []
        for s in self.syms:
            c = panel.raw[s]
            qv = np.zeros(len(panel.t))
            off = (int(c.t[0]) - panel.t0) // 3600
            qv[off:off + len(c)] = c.c * c.v
            vol.append(ind.sma(qv[sl].reshape(n, 24).sum(1), 30))
        self.liq = np.column_stack(vol)
        r = np.vstack([np.full(len(self.syms), np.nan), np.diff(np.log(self.c), axis=0)])
        self.ret = r
        self.vol = np.column_stack([self._each(lambda x: ind.rolling_std(x, 30), r[:, j]) * np.sqrt(365)
                                    for j in range(len(self.syms))])

    @staticmethod
    def _each(f, x):
        out = np.full(len(x), np.nan)
        ok = ~np.isnan(x)
        if ok.any():
            k = int(np.argmax(ok))
            out[k:] = f(x[k:])
        return out

    def per(self, f):
        return np.column_stack([self._each(f, self.c[:, j]) for j in range(len(self.syms))])

    def mask(self, syms):
        return np.array([s in syms for s in self.syms])


def _scale(lookbacks, k):
    return [max(2, round(x * k)) for x in lookbacks]


def _weights(d: Daily, signal, allowed, slots):
    """Volatility-scaled weights; each slot carries an equal share of the risk budget."""
    with np.errstate(invalid="ignore", divide="ignore"):
        w = np.nan_to_num(signal) * (TARGET_VOL / np.sqrt(slots)) / d.vol
    w = np.nan_to_num(w)
    w[:, ~allowed] = 0
    total = w.sum(1, keepdims=True)
    return np.where(total > 1, w / np.maximum(total, 1e-12), w)


def _trend_score(d, k):
    return d.per(lambda x: ensemble.trend_flags(x, k).mean(0))


def trend_ensemble(d: Daily, k=1.0):
    return _weights(d, _trend_score(d, k), d.mask({"BTCUSDT", "ETHUSDT"}), 2)


def _donchian(x, n):
    hi, lo = ind.rolling_max(x, n), ind.rolling_min(x, n)
    out, on, stop = np.full(len(x), np.nan), False, 0.0
    for i in range(n, len(x)):
        mid = (hi[i] + lo[i]) / 2
        if on:
            stop = max(stop, mid)
            on = x[i] > stop
        elif x[i] >= hi[i]:
            on, stop = True, mid
        out[i] = float(on)
    return out


def breakout_ensemble(d: Daily, k=1.0):
    lbs = _scale([10, 20, 30, 60, 90, 150], k)
    score = np.mean([d.per(lambda x, n=n: _donchian(x, n)) for n in lbs], axis=0)
    return _weights(d, score, d.mask({"BTCUSDT", "ETHUSDT"}), 2)


def diversified_trend(d: Daily, k=1.0):
    score = _trend_score(d, k)
    mom = d.per(lambda x: ind.roc(x, round(60 * k)))
    rank = np.where((d.liq >= 5000) & (score >= 0.6), mom / d.vol, -np.inf)
    rank = np.nan_to_num(rank, nan=-np.inf)
    keep = np.zeros_like(score)
    held: list[int] = []
    for i in range(len(score)):
        if i % 7 == 0:
            order = [j for j in np.argsort(-rank[i]) if np.isfinite(rank[i, j])]
            held = order[:MAX_ASSETS]
        keep[i, held] = 1
    return _weights(d, score * keep, np.ones(len(d.syms), bool), MAX_ASSETS)


def vol_managed_btc(d: Daily, k=1.0):
    n = round(150 * k)
    sig = d.per(lambda x: np.where(np.isnan(ind.sma(x, n)), 0.0, (x > ind.sma(x, n)).astype(float)))
    return _weights(d, sig, d.mask({"BTCUSDT"}), 1)


def relative_strength(d: Daily, k=1.0):
    n = round(60 * k)
    mom = d.per(lambda x: ind.roc(x, n))
    core = d.mask({"BTCUSDT", "ETHUSDT"})
    m = np.where(core & (mom > 0), mom, -np.inf)
    sig, pick = np.zeros_like(mom), -1
    for i in range(len(mom)):
        if i % 7 == 0:
            j = int(np.argmax(m[i]))
            pick = j if np.isfinite(m[i, j]) else -1
        if pick >= 0:
            sig[i, pick] = 1
    return _weights(d, sig, core, 1)


def capitulation(d: Daily, k=1.0):
    """Buy BTC or ETH after an unusually large multi-day drop and hold for a fixed period."""
    look, hold = max(2, round(5 * k)), max(2, round(10 * k))
    drop = d.per(lambda x: ind.roc(x, look))
    z = drop / (d.vol / np.sqrt(365) * np.sqrt(look))
    sig = np.zeros_like(drop)
    for j in range(len(d.syms)):
        left = 0
        for i in range(len(drop)):
            if left == 0 and z[i, j] < -2:
                left = hold
            if left:
                sig[i, j], left = 1, left - 1
    return _weights(d, sig, d.mask({"BTCUSDT", "ETHUSDT"}), 2)


CANDIDATES = {
    "trend_ensemble": (trend_ensemble, "Trend ensemble",
                       "Scale BTC and ETH exposure by how many of five trend horizons (10 to 160 days) are up."),
    "breakout_ensemble": (breakout_ensemble, "Breakout ensemble",
                          "Combine six breakout horizons on BTC and ETH, each with its own trailing exit."),
    "diversified_trend": (diversified_trend, "Diversified trend",
                          "Hold up to three liquid coins with the strongest risk-adjusted trend, reselected weekly."),
    "vol_managed_btc": (vol_managed_btc, "Volatility-managed BTC",
                        "Hold BTC above its 150-day average, with less exposure when volatility is high."),
    "relative_strength": (relative_strength, "BTC/ETH relative strength",
                          "Each week hold whichever of BTC or ETH rose more over 60 days, or USDT if both fell."),
    "capitulation": (capitulation, "Capitulation rebound",
                     "Buy BTC or ETH after an unusually sharp five-day drop and hold for ten days."),
}


def simulate(d: Daily, w: np.ndarray, start: int, end: int, costs: Costs, band=BAND, capital=100.0) -> Result:
    i0, i1 = int(np.searchsorted(d.t, start)), int(np.searchsorted(d.t, end - DAY + 1))
    m = len(d.syms)
    imp = np.array([costs.impact(s) for s in d.syms])
    fee = costs.taker_fee
    cash, fees = capital, 0.0
    qty, basis = np.zeros(m), np.zeros(m)
    trades, eq = [], []
    exposure = []

    def sell(j, q, price, reason):
        nonlocal cash, fees
        gross = q * price * (1 - imp[j])
        net = gross * (1 - fee)
        cost = basis[j] * q / qty[j]
        cash += net
        fees += gross * fee
        basis[j] -= cost
        qty[j] -= q
        trades.append({"symbol": d.syms[j], "pnl": net - cost, "ret": net / cost - 1, "reason": reason})

    for i in range(i0, i1):
        target = w[i - 1]
        px = np.nan_to_num(d.o[i])
        value = qty * px
        equity = cash + value.sum()
        want = target * equity
        diff = np.array([rebalance_amount(value[j], want[j], costs.min_notional, band) for j in range(m)])
        for j in np.where(diff < 0)[0]:
            sell(j, qty[j] if want[j] == 0 else -diff[j] / px[j], px[j], "Rebalance")
            if want[j] == 0:
                qty[j] = basis[j] = 0
        for j in np.where(diff > 0)[0]:
            spend = min(diff[j], cash)
            if spend < costs.min_notional:
                continue
            cash -= spend
            fees += spend * fee
            qty[j] += spend / (px[j] * (1 + imp[j])) * (1 - fee)
            basis[j] += spend
        hours = np.full(24, cash)
        for j in np.where(qty > 0)[0]:
            hours += qty[j] * d.hourly[d.syms[j]][i * 24:(i + 1) * 24]
        eq.append(hours)
        exposure.append(1 - cash / hours[-1])
    for j in np.where(qty > 0)[0]:
        sell(j, qty[j], d.c[i1 - 1, j], "End of test")
    eq = np.concatenate(eq)
    eq[-1] = cash
    r = Result(d.ht[i0 * 24:i1 * 24], eq, trades, fees)
    r.exposure = float(np.mean(exposure))
    return r
