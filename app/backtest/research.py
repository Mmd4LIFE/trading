"""python -m app.backtest.research -> reports/research.md and reports/research.json"""
from __future__ import annotations

import json
import statistics
import time
from datetime import datetime, timezone

import httpx
import numpy as np

from app.backtest.__main__ import CHECK_LABELS, day, load, make_folds
from app.backtest.allocation import BAND, CANDIDATES, TARGET_VOL, Daily, simulate
from app.backtest.engine import Panel, buy_and_hold
from app.backtest.metrics import daily, metrics
from app.backtest.walkforward import RULES, curve
from app.config import Settings
from app.data.external import fetch_daily, to_hourly

VARIATIONS = [(0.6, BAND), (0.8, BAND), (1.25, BAND), (1.5, BAND), (1.0, 0.1), (1.0, 0.5)]


def ts(y, m=1):
    return int(datetime(y, m, 1, tzinfo=timezone.utc).timestamp())


def yearly(start, end):
    y = 365 * 86400
    return [(a, min(a + y, end)) for a in range(start, end - 30 * 86400, y)]


def beat_probability(a, b, n=2000, block=30) -> float:
    """Block-bootstrap chance that strategy a has a higher Sharpe than b."""
    ra, rb = (x[1:] / x[:-1] - 1 for x in (daily(a.equity, 100), daily(b.equity, 100)))
    k = min(len(ra), len(rb))
    rng, wins = np.random.default_rng(0), 0
    sharpe = lambda x: x.mean() / x.std() if x.std() > 0 else 0.0
    for _ in range(n):
        idx = (rng.integers(0, k, k // block)[:, None] + np.arange(block)).ravel() % k
        wins += sharpe(ra[idx]) > sharpe(rb[idx])
    return wins / n


def older_check(s: Settings, costs):
    """Run the BTC/ETH strategies unchanged on 2018-2022 history."""
    start, end = ts(2018, 3), ts(2022, 6)
    try:
        panel = Panel({sym: to_hourly(fetch_daily(sym, ts(2017, 9), end, s.data_dir / f"ext_{sym}.json"))
                       for sym in ("BTCUSDT", "ETHUSDT")})
    except httpx.HTTPError:
        return None
    d = Daily(panel)
    spans = [(start, end)] + [(a, min(a + 365 * 86400, end)) for a in range(start, end - 90 * 86400, 365 * 86400)]
    out = {"spans": spans, "buy_hold": [metrics(buy_and_hold(panel, a, b, costs)) for a, b in spans]}
    for name, (fn, *_) in CANDIDATES.items():
        if name != "diversified_trend":
            w = fn(d)
            out[name] = [metrics(simulate(d, w, a, b, costs)) for a, b in spans]
    return out


def evaluate(name, d: Daily, start, end, costs, bench, warmup_start, bench_run):
    fn, title, desc = CANDIDATES[name]
    w = fn(d)
    r = simulate(d, w, start, end, costs)
    m = metrics(r)
    m2 = metrics(simulate(d, w, start, end, costs.scaled(2)))
    near = [metrics(simulate(d, fn(d, k), start, end, costs, band))["total_return"] for k, band in VARIATIONS]
    share, median = sum(x > 0 for x in near) / len(near), statistics.median(near)
    checks = {
        "profitable": m["total_return"] > 0,
        "drawdown": m["max_drawdown"] < RULES["max_drawdown"],
        "beats_buy_hold": m["sharpe"] > bench["sharpe"],
        "double_costs": m2["total_return"] > 0,
        "stable_params": median > 0 and share >= RULES["min_neighbor_share"],
        "enough_trades": m["trades"] >= RULES["min_trades"],
    }
    mid = start + (end - start) // 2
    mid -= mid % 86400
    halves = [metrics(simulate(d, w, a, b, costs)) for a, b in ((start, mid), (mid, end))]
    earlier = metrics(simulate(d, w, warmup_start, start, costs))
    delayed = metrics(simulate(d, np.vstack([w[:1], w[:-1]]), start, end, costs))
    years = [metrics(simulate(d, w, a, b, costs)) for a, b in yearly(start, end)]
    return {"years": years, "delayed_metrics": delayed, "beat_probability": beat_probability(r, bench_run),
            "max_weight": float(w.sum(1).max()), "name": name, "title": title, "description": desc, "metrics": m, "exposure": r.exposure,
            "double_cost_metrics": m2, "neighbor_median_return": median, "neighbor_share": share,
            "halves": halves, "earlier": earlier, "checks": checks, "qualified": all(checks.values()),
            "curve": curve(r)}


def main():
    s = Settings.from_env()
    panel, costs = load(s)
    fl = make_folds(panel)
    start, end = fl[0][1], fl[-1][2]
    d = Daily(panel)
    end = min(end, int(d.t[-1]) + 86400)
    bench_run = buy_and_hold(panel, start, end, costs)
    bench = metrics(bench_run)
    mid = start + (end - start) // 2
    mid -= mid % 86400
    bh = [metrics(buy_and_hold(panel, a, b, costs)) for a, b in ((fl[0][0], start), (start, mid), (mid, end))]
    with np.errstate(all="ignore"):
        res = sorted((evaluate(n, d, start, end, costs, bench, fl[0][0], bench_run) for n in CANDIDATES),
                      key=lambda r: (not r["qualified"], -r["metrics"]["sharpe"]))
    pct = lambda x: f"{x:+.1%}"
    cell = lambda m: f"{pct(m['total_return'])} ({m['sharpe']:.2f})"
    out = ["# Second round of strategy research", "",
           f"Test period: {day(start)} to {day(end)}, with the same costs and checks as the first round.", "",
           f"Settings were fixed in advance from common practice and were not tuned. Positions are sized for about "
           f"{TARGET_VOL:.0%} yearly volatility and rebalanced daily. Trades here count each sale, including partial ones.", "",
           "| Strategy | Return | Per year | Sharpe | Max drawdown | Avg invested | Trades | 2x costs | Nearby settings | Qualified |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for r in res:
        m = r["metrics"]
        out.append(f"| {r['title']} | {pct(m['total_return'])} | {pct(m['cagr'])} | {m['sharpe']:.2f} | {m['max_drawdown']:.1%} | "
                   f"{r['exposure']:.0%} | {m['trades']} | {pct(r['double_cost_metrics']['total_return'])} | "
                   f"{pct(r['neighbor_median_return'])} | {'yes' if r['qualified'] else 'no'} |")
    out.append(f"| Buy and hold BTC | {pct(bench['total_return'])} | {pct(bench['cagr'])} | {bench['sharpe']:.2f} | "
               f"{bench['max_drawdown']:.1%} | 100% | 1 | | | benchmark |")
    out += ["", "## Return (Sharpe) by period", "",
            f"| Strategy | {day(fl[0][0])} to {day(start)} | {day(start)} to {day(mid)} | {day(mid)} to {day(end)} |",
            "|---|---|---|---|"]
    out += [f"| {r['title']} | {cell(r['earlier'])} | {cell(r['halves'][0])} | {cell(r['halves'][1])} |" for r in res]
    out += [f"| Buy and hold BTC | {' | '.join(map(cell, bh))} |", "",
            "## Return (Sharpe) by year", "",
            "| Strategy | " + " | ".join(f"from {day(a)[:7]}" for a, _ in yearly(start, end)) + " |",
            "|---|" + "---|" * len(yearly(start, end))]
    out += [f"| {r['title']} | " + " | ".join(map(cell, r["years"])) + " |" for r in res]
    out += ["| Buy and hold BTC | " + " | ".join(cell(metrics(buy_and_hold(panel, a, b, costs)))
                                               for a, b in yearly(start, end)) + " |"]
    out += ["", "## Robustness", "",
            "| Strategy | Sharpe if trades are a day late | Chance of beating buy and hold Sharpe | Peak invested |",
            "|---|---|---|---|"]
    out += [f"| {r['title']} | {r['delayed_metrics']['sharpe']:.2f} | {r['beat_probability']:.0%} | {r['max_weight']:.0%} |"
            for r in res]
    out += ["", "The chance comes from resampling 30-day blocks of the test period."]
    with np.errstate(all="ignore"):
        older = older_check(s, costs)
    if older:
        out += ["", "## Independent check on 2018-2022 (Binance daily data, Wallex costs)", "",
                "| Strategy | " + " | ".join(f"{day(a)[:7]} to {day(b)[:7]}" for a, b in older["spans"]) + " |",
                "|---|" + "---|" * len(older["spans"])]
        for r in res:
            if r["name"] in older:
                out.append(f"| {r['title']} | " + " | ".join(map(cell, older[r["name"]])) + " |")
        out.append("| Buy and hold BTC | " + " | ".join(map(cell, older["buy_hold"])) + " |")
    out += ["", "## Details", ""]
    for r in res:
        failed = [CHECK_LABELS[k] for k, v in r["checks"].items() if not v]
        out.append(f"- **{r['title']}**: {r['description']} Failed checks: {', '.join(failed) or 'none'}.")
    out += ["", "## Caveats", "",
            "- This is a second look at the same history, so a pass here is weaker evidence than a first-round pass.",
            "- These strategies exit at the daily rebalance and have no intraday stop-loss.",
            "- Markets were chosen from today's liquid list.", ""]
    path = s.report_path.with_name("research.json")
    path.write_text(json.dumps({"generated_at": int(time.time()), "start": start, "end": end,
                                "benchmark": bench, "strategies": res, "older": older}))
    path.with_suffix(".md").write_text("\n".join(out))
    print("\n".join(out))


if __name__ == "__main__":
    main()
