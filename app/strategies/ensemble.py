"""Trend ensemble: the strategy used by the trading engine."""
from __future__ import annotations

import numpy as np

from app.strategies import indicators as ind

NAME = "trend_ensemble"
TITLE = "Trend ensemble"
SYMBOLS = ("BTCUSDT", "ETHUSDT")
LOOKBACKS = (10, 20, 40, 80, 160)
TARGET_VOL = 0.10
BAND = 0.25
VOL_DAYS = 30
HISTORY_DAYS = 260


def lookbacks(k: float = 1.0) -> list[int]:
    return [max(2, round(x * k)) for x in LOOKBACKS]


def trend_flags(close: np.ndarray, k: float = 1.0) -> np.ndarray:
    """(n_lookbacks, n_days) array of 1/0, NaN during warmup."""
    out = []
    for n in lookbacks(k):
        avg = ind.sma(close, n)
        out.append(np.where(np.isnan(avg), np.nan, (close > avg).astype(float)))
    return np.array(out)


def realized_vol(close: np.ndarray) -> np.ndarray:
    r = np.concatenate(([np.nan], np.diff(np.log(close))))
    out = np.full(len(close), np.nan)
    if len(close) > 1:
        out[1:] = ind.rolling_std(r[1:], VOL_DAYS) * np.sqrt(365)
    return out


def weight(score, vol, target_vol: float = TARGET_VOL, slots: int = len(SYMBOLS)):
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.nan_to_num(np.nan_to_num(score) * (target_vol / np.sqrt(slots)) / vol, posinf=0.0)


def signal(close: np.ndarray, target_vol: float = TARGET_VOL) -> dict:
    """Latest signal from a series of closed daily prices."""
    close = np.asarray(close, float)
    if len(close) < max(LOOKBACKS):
        raise ValueError(f"need {max(LOOKBACKS)} daily closes, got {len(close)}")
    flags = trend_flags(close)[:, -1]
    vol = float(realized_vol(close)[-1])
    score = float(flags.mean())
    return {"score": score, "vol": vol, "weight": float(weight(score, vol, target_vol)),
            "up": int(flags.sum()), "total": len(flags),
            "trends": {str(n): bool(f) for n, f in zip(LOOKBACKS, flags)}}


def rebalance_amount(current: float, target: float, min_notional: float = 1.0, band: float = BAND) -> float:
    """Signed quote amount to trade (positive = buy), or 0 to leave the holding alone."""
    diff = target - current
    if target <= 0:
        return -current if current > 0 else 0.0
    if abs(diff) >= min_notional and abs(diff) > band * max(target, current):
        return diff
    return 0.0
