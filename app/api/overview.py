"""Combined view of all of a user's trading wallets."""
from __future__ import annotations

from bisect import bisect_right

from app.engine.engine import Engine


def adjusted(e: Engine, since: float = 0.0) -> list[tuple[float, float]]:
    """Equity history restated on today's budget, so adding or removing money doesn't look like profit."""
    later = e.store.flows()
    rows = e.store.q("SELECT ts, equity FROM equity WHERE ts>=? ORDER BY ts", since)
    if since:
        rows = e.store.q("SELECT ts, equity FROM equity WHERE ts<? ORDER BY ts DESC LIMIT 1", since) + rows
    out = []
    for r in rows:
        out.append((r["ts"], r["equity"] + sum(d for t, d in later if t > r["ts"])))
    return out


def combined_curve(engines: list[Engine], now: float, since: float = 0.0, points: int = 300) -> list[list[float]]:
    series = []
    for e in engines:
        rows = adjusted(e, since)
        # Before a wallet existed its money counts as idle cash.
        series.append(([t for t, _ in rows], [v for _, v in rows], e.store.get("budget")))
    stamps = sorted({max(t, since) for ts, _, _ in series for t in ts})
    step = max(1, len(stamps) // points)
    picked = stamps[::step]
    if stamps and picked[-1] != stamps[-1]:
        picked.append(stamps[-1])

    def at(t):
        total = 0.0
        for ts, vals, base in series:
            i = bisect_right(ts, t)
            total += vals[i - 1] if i else base
        return total

    return [[t, at(t)] for t in picked] + [[now, sum(e.equity() for e in engines)]]


def combine(items: list[dict], engines: list[Engine], now: float) -> dict:
    total = {k: sum(i[k] for i in items)
             for k in ("equity", "cash", "invested", "budget", "pnl", "day_pnl", "trades", "fees", "realized")}
    day_start = total["equity"] - total["day_pnl"]
    if len(items) == 1:
        drawdown = items[0]["drawdown"]
    else:
        peak = max([total["budget"]] + [v for _, v in combined_curve(engines, now, points=2000)])
        drawdown = max(0.0, 1 - total["equity"] / peak) if peak > 0 else 0.0
    statuses = {i["status"] for i in items}
    status = next((s for s in ("halted", "paused") if s in statuses), "running")
    return {
        **total, "mode": items[0]["mode"], "status": status, "drawdown": drawdown,
        "pnl_pct": total["pnl"] / total["budget"] if total["budget"] else 0.0,
        "day_pnl_pct": total["day_pnl"] / day_start if day_start else 0.0,
        "healthy": all(i["healthy"] for i in items),
        "running": sum(i["status"] == "running" for i in items),
        "started_at": min(i["started_at"] for i in items),
    }


def merged_events(engines: list[Engine], limit: int = 10) -> list[dict]:
    out = []
    for n, e in enumerate(engines):
        prefix = f"{e.label}: "
        for ev in e.store.events(limit):
            msg = ev["message"].removeprefix(prefix) if e.label else ev["message"]
            out.append({**ev, "id": f"{n}-{ev['id']}", "message": msg,
                        "wallet": e.label if len(engines) > 1 else ""})
    out.sort(key=lambda ev: -ev["ts"])
    return out[:limit]


def tag(wid: int, e: Engine) -> dict:
    return {"wallet_id": wid, "wallet": e.label}


def merged_trades(engines: dict[int, Engine], limit: int = 30, offset: int = 0) -> dict:
    out, total = [], 0
    for wid, e in engines.items():
        total += e.store.q("SELECT COUNT(*) n FROM trades")[0]["n"]
        rows = e.store.q("SELECT * FROM trades ORDER BY ts DESC, id DESC LIMIT ?", offset + limit)
        out += [{**t, "id": f"{wid}-{t['id']}", **tag(wid, e)} for t in rows]
    out.sort(key=lambda t: -t["ts"])
    return {"trades": out[offset:offset + limit], "total": total}


def activity(engines: dict[int, Engine], limit: int = 30, offset: int = 0) -> dict:
    out, total = [], 0
    for wid, e in engines.items():
        total += e.store.q("SELECT COUNT(*) n FROM events")[0]["n"]
        prefix = f"{e.label}: "
        for ev in e.store.q("SELECT * FROM events ORDER BY ts DESC, id DESC LIMIT ?", offset + limit):
            msg = ev["message"].removeprefix(prefix) if e.label else ev["message"]
            out.append({**ev, "id": f"{wid}-{ev['id']}", "message": msg, **tag(wid, e)})
    out.sort(key=lambda ev: -ev["ts"])
    return {"events": out[offset:offset + limit], "total": total}


def plan(e: Engine, allowed: tuple[str, ...]) -> dict:
    """What a wallet holds now, and why it may be holding nothing."""
    held = [s for s, h in e.store.holdings().items() if not e.is_dust(h)]
    signals = e.store.get("signals")
    if not signals:
        return {"held": held, "state": "holding" if held else "checking", "wanted": []}
    eq = e.equity()
    wanted = {s: v["weight"] for s, v in signals["items"].items() if v.get("weight", 0) > 0 and s in allowed}
    if held:
        state = "holding"
    elif not wanted:
        state = "waiting"
    elif all(w * eq < e.min_notional(s) * 1.1 for s, w in wanted.items()):
        state = "too_small"
    else:
        state = "pending"
    return {"held": held, "state": state, "wanted": sorted(wanted, key=lambda s: -wanted[s])}
