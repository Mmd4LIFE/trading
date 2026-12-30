"""python -m app.backtest  -> writes reports/backtest.json and reports/backtest.md"""
from __future__ import annotations

import json
import os
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone

from app.backtest.engine import Costs, Panel
from app.backtest.walkforward import TEST_DAYS, TRAIN_DAYS, RULES, benchmarks, evaluate, folds
from app.config import Settings
from app.data.candles import DAY, CandleStore
from app.engine.risk import RiskConfig
from app.strategies.library import STRATEGIES

CHECK_LABELS = {
    "profitable": "Profitable after costs",
    "drawdown": "Max drawdown under 20%",
    "beats_buy_hold": "Better Sharpe than buy and hold",
    "double_costs": "Profitable with doubled costs",
    "stable_params": "Stable with nearby settings",
    "enough_trades": f"At least {RULES['min_trades']} trades",
}


def load(s: Settings):
    universe = json.loads((s.data_dir / "universe.json").read_text())
    store = CandleStore(s.data_dir / "candles.db")
    data = {}
    for sym in universe:
        c = store.load(sym)
        traded = (c.v > 0).nonzero()[0]
        if len(traded):  # early history has prices but no recorded volume
            data[sym] = c.slice(int(traded[0]))
    panel = Panel(data)
    store.close()
    # A few live samples are noisy, so apply a floor.
    spreads = {k: max(v, 0.001 if k == "BTCUSDT" else 0.002) for k, v in universe.items()}
    return panel, Costs(s.maker_fee, s.taker_fee, spreads)


def _job(name):
    panel, costs = load(Settings.from_env())
    fl = make_folds(panel)
    bench = benchmarks(panel, fl[0][1], fl[-1][2], costs)
    return evaluate(name, panel, fl, costs, RiskConfig(), bench["buy_hold"]["metrics"])


def make_folds(panel: Panel):
    start = panel.t0 + 150 * DAY
    start += -start % DAY
    return folds(start, int(panel.t[-1]) + 3600)


def day(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")


def markdown(rep: dict) -> str:
    pct = lambda x: f"{x:+.1%}"
    row = lambda title, m, extra="": (f"| {title} | {pct(m['total_return'])} | {m['sharpe']:.2f} | "
                                      f"{m['max_drawdown']:.1%} | {m['trades']} | {m['win_rate']:.0%} |{extra}")
    out = ["# Strategy comparison", "",
           f"Out-of-sample period: {day(rep['start'])} to {day(rep['end'])}. "
           f"Settings are retuned every {TEST_DAYS} days using only earlier data (at least {TRAIN_DAYS} days).", "",
           f"Markets: {', '.join(rep['costs']['spreads'])}.", "",
           f"Costs: maker {rep['costs']['maker']:.2%}, taker {rep['costs']['taker']:.2%}, half the spread plus "
           f"{rep['costs']['slippage']:.2%} slippage per side, and {rep['costs']['stop_slippage']:.2%} extra on stops.", "",
           f"Risk per trade: {rep['risk']['risk_per_trade']:.0%} of equity, at most {rep['risk']['max_positions']} positions.",
           "", "| Strategy | Return | Sharpe | Max drawdown | Trades | Win rate | 2x costs | Nearby settings | Qualified |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in rep["strategies"]:
        out.append(row(r["title"], r["metrics"], f" {pct(r['double_cost_metrics']['total_return'])} | "
                       f"{pct(r['neighbor_median_return'])} | {'yes' if r['qualified'] else 'no'} |"))
    for b in rep["benchmarks"].values():
        out.append(row(b["title"], b["metrics"], " | | benchmark |"))
    out += ["", "## Details", ""]
    for r in rep["strategies"]:
        failed = [CHECK_LABELS[k] for k, v in r["checks"].items() if not v]
        out += [f"### {r['title']} (`{r['name']}`)", "", r["description"], "",
                f"- Markets: {', '.join(r['symbols'])}",
                f"- Failed checks: {', '.join(failed) or 'none'}",
                f"- Settings for live use: `{json.dumps(r['params'])}`",
                "- Windows: " + ", ".join(f"{day(f['start'])} {pct(f['test_return'])}" for f in r["folds"]), ""]
    out += ["## Caveats", "",
            "- Markets were chosen from today's liquid list, which favors coins that survived.",
            "- The 15% drawdown halt is not applied here, so the full path stays visible.",
            "- Spreads are estimated from a short live sample.", ""]
    return "\n".join(out)


def main():
    s = Settings.from_env()
    panel, costs = load(s)
    fl = make_folds(panel)
    with ProcessPoolExecutor(min(len(STRATEGIES), os.cpu_count() or 1)) as ex:
        results = list(ex.map(_job, STRATEGIES))
    results.sort(key=lambda r: (not r["qualified"], -r["metrics"]["sharpe"]))
    rep = {"generated_at": int(time.time()), "start": fl[0][1], "end": fl[-1][2], "capital": 100.0,
           "costs": asdict(costs), "risk": asdict(RiskConfig()), "rules": RULES, "check_labels": CHECK_LABELS,
           "selected": results[0]["name"] if results[0]["qualified"] else None,
           "benchmarks": benchmarks(panel, fl[0][1], fl[-1][2], costs), "strategies": results}
    s.report_path.parent.mkdir(parents=True, exist_ok=True)
    s.report_path.write_text(json.dumps(rep))
    md = markdown(rep)
    s.report_path.with_suffix(".md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
