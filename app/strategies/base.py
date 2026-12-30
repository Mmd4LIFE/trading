"""Strategy interface shared by the backtester and the live engine."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from app.data.candles import DAY, HOUR, Candles, clip_wicks, resample
from app.strategies import indicators as ind


@dataclass
class Enter:
    symbol: str
    stop: float            # absolute stop price
    expected_gain: float   # fraction of price
    reason: str
    target: float = 0.0    # absolute take-profit price, 0 = none
    score: float = 0.0


@dataclass
class Exit:
    symbol: str
    reason: str


@dataclass
class MoveStop:
    symbol: str
    stop: float


@dataclass
class StartGrid:
    symbol: str
    levels: list[float]    # buy prices, highest first
    step: float            # fractional distance between levels
    stop: float
    upper: float
    reason: str


@dataclass
class StopGrid:
    symbol: str
    reason: str


@dataclass
class Held:
    symbol: str
    entry: float
    stop: float
    opened_at: int
    target: float = 0.0


@dataclass
class Context:
    now: int                                  # close time of the bar being evaluated
    held: dict[str, Held] = field(default_factory=dict)
    grids: dict[str, dict] = field(default_factory=dict)
    last_exit: dict[str, int] = field(default_factory=dict)


class Series:
    """Candles for one symbol at the strategy timeframe plus precomputed indicators."""

    def __init__(self, c: Candles):
        self.c = c
        self.ind: dict[str, np.ndarray] = {}
        self.index = {int(t) + c.step: i for i, t in enumerate(c.t)}

    def at(self, now: int) -> int | None:
        return self.index.get(now)


class Strategy:
    name = "base"
    title = "Base"
    description = ""
    defaults: dict = {}
    param_grid: dict[str, list] = {}
    symbols: tuple[str, ...] | None = None  # None = whole universe

    def __init__(self, **params):
        unknown = set(params) - set(self.defaults)
        if unknown:
            raise ValueError(f"unknown params {unknown}")
        self.p = {**self.defaults, **params}
        self.series: dict[str, Series] = {}

    @property
    def step(self) -> int:
        return int(self.p.get("tf", 24)) * HOUR

    def bars(self, days: float) -> int:
        return max(1, round(days * DAY / self.step))

    def prepare(self, hourly: dict[str, Candles]) -> None:
        self.series = {}
        for sym, c in hourly.items():
            if self.symbols and sym not in self.symbols:
                continue
            bars = resample(clip_wicks(c), self.step)
            if len(bars) < 30:
                continue
            s = Series(bars)
            s.ind["atr"] = ind.atr(bars.h, bars.l, bars.c, 14)
            # Liquidity: average daily quote volume over the past 30 days.
            s.ind["liq"] = ind.sma(bars.c * bars.v, self.bars(30)) * (DAY / self.step)
            self.compute(s)
            self.series[sym] = s

    def compute(self, s: Series) -> None:
        raise NotImplementedError

    def on_bar(self, ctx: Context) -> list:
        raise NotImplementedError

    def due(self, now: int) -> bool:
        return now % self.step == 0

    def view(self, now: int):
        for sym, s in self.series.items():
            i = s.at(now)
            if i is not None:
                yield sym, s, i

    @staticmethod
    def liquid(sym: str, s: Series, i: int, minimum: float = 2000) -> bool:
        return sym in ("BTCUSDT", "ETHUSDT") or s.ind["liq"][i] >= minimum
