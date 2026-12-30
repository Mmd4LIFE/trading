from __future__ import annotations

import numpy as np

from app.backtest.engine import Result


def daily(equity: np.ndarray, capital: float) -> np.ndarray:
    pts = equity[23::24]
    if len(equity) % 24:
        pts = np.append(pts, equity[-1])
    return np.insert(pts, 0, capital)


def metrics(r: Result, capital: float = 100.0) -> dict:
    eq = np.insert(r.equity, 0, capital)
    d = daily(r.equity, capital)
    rets = d[1:] / d[:-1] - 1
    sd = rets.std()
    total = eq[-1] / capital - 1
    years = max(len(r.equity) / (24 * 365), 1e-9)
    wins = [x for x in r.trades if x["pnl"] > 0]
    gain = sum(x["pnl"] for x in wins)
    loss = -sum(x["pnl"] for x in r.trades if x["pnl"] < 0)
    return {
        "total_return": float(total),
        "cagr": float((1 + total) ** (1 / years) - 1) if total > -1 else -1.0,
        "sharpe": float(rets.mean() / sd * np.sqrt(365)) if sd > 1e-12 else 0.0,
        "max_drawdown": float((1 - eq / np.maximum.accumulate(eq)).max()),
        "trades": len(r.trades),
        "win_rate": len(wins) / len(r.trades) if r.trades else 0.0,
        "profit_factor": float(gain / loss) if loss > 0 else (99.0 if gain > 0 else 0.0),
        "fees": float(r.fees),
        "final_equity": float(eq[-1]),
    }
