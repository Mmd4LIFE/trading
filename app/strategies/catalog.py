"""Strategies the live engine can run, using the same rules as the research backtests."""
from __future__ import annotations

import numpy as np

from app.strategies import ensemble
from app.strategies import indicators as ind
from app.strategies.ensemble import TARGET_VOL

CORE = ("BTCUSDT", "ETHUSDT")
HISTORY_DAYS = ensemble.HISTORY_DAYS
BREAKOUT_LOOKBACKS = (10, 20, 30, 60, 90, 150)
DIVERSIFIED_SLOTS = 3
# The markets diversified trend was backtested on.
UNIVERSE = ("BTCUSDT", "ETHUSDT", "XRPUSDT", "PEPEUSDT", "SOLUSDT", "BNBUSDT", "TRXUSDT", "ARBUSDT")

STRATEGIES = {
    "trend_ensemble": {
        "title": "Trend ensemble",
        "description": "Scale BTC and ETH exposure by how many of five trend horizons are up.",
    },
    "breakout_ensemble": {
        "title": "Breakout ensemble",
        "description": "Combine six breakout horizons on BTC and ETH, each with its own trailing exit.",
    },
    "diversified_trend": {
        "title": "Diversified trend",
        "description": "Hold up to three liquid coins with the strongest risk-adjusted trend, reselected weekly.",
    },
}


def qualified(report: dict | None, name: str) -> bool:
    if not report:
        return False
    return any(r["name"] == name and r["qualified"] for r in report.get("strategies", []))


def base_symbols(name: str) -> tuple[str, ...]:
    return CORE


def _vol(close: np.ndarray) -> float:
    vol = float(ensemble.realized_vol(close)[-1])
    return vol if vol > 0 and not np.isnan(vol) else float("nan")


def _weight(score: float, vol: float, slots: int, target_vol: float) -> float:
    if not np.isfinite(score) or not np.isfinite(vol) or vol <= 0:
        return 0.0
    return float(max(0.0, score) * (target_vol / np.sqrt(slots)) / vol)


def _cap(weights: dict[str, float]) -> dict[str, float]:
    total = sum(weights.values())
    if total <= 1:
        return weights
    return {s: w / total for s, w in weights.items()}


def _donchian_on(close: np.ndarray, n: int) -> bool:
    if len(close) < n + 1:
        return False
    hi, lo = ind.rolling_max(close, n), ind.rolling_min(close, n)
    on, stop = False, 0.0
    for i in range(n, len(close)):
        mid = (hi[i] + lo[i]) / 2
        if on:
            stop = max(stop, mid)
            on = close[i] > stop
        elif close[i] >= hi[i]:
            on, stop = True, mid
    return bool(on)


def trend_targets(closes: dict[str, np.ndarray], target_vol: float) -> dict[str, dict]:
    out = {}
    for sym in CORE:
        sig = ensemble.signal(closes[sym], target_vol)
        out[sym] = {**sig, "reason": f"{sig['up']} of {sig['total']} trends up, target {sig['weight']:.1%} of equity"}
    return out


def breakout_targets(closes: dict[str, np.ndarray], target_vol: float) -> dict[str, dict]:
    out = {}
    for sym in CORE:
        close = closes[sym]
        flags = [_donchian_on(close, n) for n in BREAKOUT_LOOKBACKS]
        score = float(np.mean(flags))
        weight = _weight(score, _vol(close), 2, target_vol)
        out[sym] = {"score": score, "weight": weight, "up": int(sum(flags)), "total": len(flags),
                    "trends": {str(n): flag for n, flag in zip(BREAKOUT_LOOKBACKS, flags)},
                    "reason": f"{int(sum(flags))} of {len(flags)} breakouts active, target {weight:.1%} of equity"}
    for sym, w in _cap({s: v["weight"] for s, v in out.items()}).items():
        out[sym]["weight"] = w
    return out


def week(day: int) -> int:
    """Week number, starting on Monday."""
    return (day + 3) // 7


def diversified_targets(closes: dict[str, np.ndarray], volumes: dict[str, np.ndarray], held: list[str] | None,
                        target_vol: float) -> tuple[dict[str, dict], list[str]]:
    ranked = []
    stats = {}
    for sym, close in closes.items():
        if len(close) < max(ensemble.LOOKBACKS) or len(close) < 61:
            continue
        score = float(ensemble.trend_flags(close)[:, -1].mean())
        vol = _vol(close)
        mom = float(ind.roc(close, 60)[-1])
        liq = float(np.mean(volumes[sym][-30:])) if len(volumes.get(sym, [])) else 0.0
        stats[sym] = (score, vol, mom, liq)
        if liq >= 5000 and score >= 0.6 and np.isfinite(mom) and np.isfinite(vol) and vol > 0:
            ranked.append((mom / vol, sym))
    ranked.sort(reverse=True)
    # held=None means it is time to pick again; otherwise keep this week's picks, even if there were none.
    chosen = [s for _, s in ranked[:DIVERSIFIED_SLOTS]] if held is None else [s for s in held if s in stats]
    out = {}
    for sym in closes:
        score, vol, mom, liq = stats.get(sym, (0.0, float("nan"), 0.0, 0.0))
        weight = _weight(score, vol, DIVERSIFIED_SLOTS, target_vol) if sym in chosen else 0.0
        out[sym] = {"score": score, "weight": weight, "up": int(round(score * 5)), "total": 5,
                    "reason": (f"Selected this week, trend {score:.0%}, target {weight:.1%} of equity"
                               if sym in chosen else "Not selected this week")}
    for sym, w in _cap({s: v["weight"] for s, v in out.items()}).items():
        out[sym]["weight"] = w
    return out, chosen
