"""Risk limits and position sizing shared by the backtester and the live engine."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields

# Allowed range for each adjustable setting.
BOUNDS = {
    "risk_per_trade": (0.0025, 0.02),
    "max_positions": (1, 5),
    "max_position_frac": (0.1, 0.6),
    "daily_loss_limit": (0.01, 0.05),
    "max_drawdown": (0.05, 0.20),
    "max_spread": (0.001, 0.01),
    "min_edge_multiple": (2.0, 10.0),
}


@dataclass
class RiskConfig:
    risk_per_trade: float = 0.01
    max_positions: int = 3
    max_position_frac: float = 0.5
    daily_loss_limit: float = 0.03
    max_drawdown: float = 0.15
    max_spread: float = 0.006
    min_edge_multiple: float = 3.0
    stale_seconds: float = 180.0

    def updated(self, changes: dict) -> "RiskConfig":
        values = asdict(self)
        for key, value in changes.items():
            if key not in BOUNDS:
                raise ValueError(f"{key} cannot be changed")
            lo, hi = BOUNDS[key]
            value = float(value)
            if not lo <= value <= hi:
                raise ValueError(f"{key} must be between {lo} and {hi}")
            values[key] = int(value) if key == "max_positions" else value
        return RiskConfig(**values)

    @classmethod
    def from_dict(cls, d: dict) -> "RiskConfig":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


def position_size(cfg: RiskConfig, equity: float, cash: float, stop_dist: float, cost: float,
                  min_notional: float = 1.0) -> float:
    """Quote amount to spend so that hitting the stop loses about risk_per_trade of equity."""
    if stop_dist <= 0 or equity <= 0:
        return 0.0
    notional = min(equity * cfg.risk_per_trade / (stop_dist + cost), equity * cfg.max_position_frac, cash)
    return notional if notional >= min_notional else 0.0


def grid_level_size(cfg: RiskConfig, equity: float, cash: float, levels: list[float], stop: float,
                    cost: float, min_notional: float = 1.0) -> float:
    """Quote per level so that a fully filled grid hitting its stop loses risk_per_trade."""
    avg = sum(1 - stop / lv for lv in levels) / len(levels)
    per = position_size(cfg, equity, cash, avg, cost, 0) / len(levels)
    return per if per >= min_notional else 0.0


def edge_ok(cfg: RiskConfig, expected_gain: float, cost: float) -> bool:
    return expected_gain >= cfg.min_edge_multiple * cost


ENGINE_BOUNDS = {
    "target_vol": (0.05, 0.20),
    "max_exposure": (0.2, 1.0),
    "stop_pct": (0.08, 0.30),
    "daily_loss_limit": (0.01, 0.05),
    "max_drawdown": (0.05, 0.20),
    "max_spread": (0.002, 0.01),
}


@dataclass
class EngineRisk:
    """Limits for the trend ensemble engine."""
    target_vol: float = 0.10
    max_exposure: float = 0.6
    stop_pct: float = 0.15
    daily_loss_limit: float = 0.03
    max_drawdown: float = 0.15
    max_spread: float = 0.006
    max_slippage: float = 0.005
    stale_seconds: float = 120.0

    def updated(self, changes: dict) -> "EngineRisk":
        values = asdict(self)
        for key, value in changes.items():
            if key not in ENGINE_BOUNDS:
                raise ValueError(f"{key} cannot be changed")
            lo, hi = ENGINE_BOUNDS[key]
            value = float(value)
            if not lo <= value <= hi:
                raise ValueError(f"{key} must be between {lo} and {hi}")
            values[key] = value
        return EngineRisk(**values)

    @classmethod
    def from_dict(cls, d: dict) -> "EngineRisk":
        return cls(**{k: v for k, v in d.items() if k in ENGINE_BOUNDS})


def cap_exposure(weights: dict[str, float], limit: float) -> dict[str, float]:
    total = sum(weights.values())
    k = limit / total if total > limit else 1.0
    return {s: w * k for s, w in weights.items()}
