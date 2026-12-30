"""FastAPI backend for the Mini App."""
from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from dataclasses import asdict
from typing import Literal

import numpy as np
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.accounts import AccountError
from app.api import overview
from app.api.auth import AuthError, display_name, verify_init_data
from app.engine.engine import ControlError, Engine, utc_day
from app.engine.risk import ENGINE_BOUNDS
from app.manager import MAX_PAPER_BUDGET, MIN_BUDGET, Manager
from app.strategies import catalog, ensemble

RANGES = {"1d": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "all": None}


class Control(BaseModel):
    action: Literal["pause", "resume", "cancel_orders", "emergency_stop"]
    confirm: bool = False


class BulkControl(BaseModel):
    action: Literal["pause", "resume", "emergency_stop"]
    confirm: bool = False


def load_report(path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def summary(e: Engine) -> dict:
    st = e.store
    eq, budget = e.equity(), st.get("budget")
    day_start, peak = st.get("day_start", eq), st.get("peak")
    agg = st.q("SELECT COUNT(*) n, COALESCE(SUM(fee),0) fees, COALESCE(SUM(pnl),0) realized FROM trades")[0]
    return {
        "mode": e.s.mode, "status": e.status, "status_reason": st.get("status_reason", ""),
        "equity": eq, "cash": e.cash, "invested": e.invested(), "budget": budget,
        "pnl": eq - budget, "pnl_pct": eq / budget - 1,
        "day_pnl": eq - day_start, "day_pnl_pct": eq / day_start - 1 if day_start else 0,
        "drawdown": max(0.0, 1 - eq / peak) if peak else 0,
        "buys_blocked": st.get("loss_block") == utc_day(e.clock()),
        "trades": agg["n"], "fees": agg["fees"], "realized": agg["realized"],
        "started_at": st.get("started_at"), "last_tick": e.last_tick,
        "healthy": bool(e.last_tick) and e.clock() - e.last_tick < 120,
        "feed_connected": bool(getattr(e.feed, "connected", False)), "error": e.last_error,
        "key_expires": e.s.api_key_expires.isoformat() if e.s.api_key_expires else None,
    }


def live_metrics(e: Engine) -> dict:
    rows = e.store.q("SELECT ts, equity FROM equity ORDER BY ts")
    s = summary(e)
    eq = np.array([r["equity"] for r in rows] + [s["equity"]])
    days = (e.clock() - s["started_at"]) / 86400
    closes = {}
    for r in rows:
        closes[utc_day(r["ts"])] = r["equity"]
    d = np.array([s["budget"], *closes.values()])
    rets = d[1:] / d[:-1] - 1
    sharpe = float(rets.mean() / rets.std() * np.sqrt(365)) if len(rets) >= 14 and rets.std() > 0 else None
    sells = e.store.q("SELECT pnl FROM trades WHERE pnl IS NOT NULL")
    exposure = [r["invested"] / r["equity"] for r in e.store.q("SELECT invested, equity FROM equity") if r["equity"]]
    return {"days": days, "total_return": s["pnl_pct"], "sharpe": sharpe,
            "max_drawdown": float((1 - eq / np.maximum.accumulate(eq)).max()),
            "trades": len(sells), "win_rate": sum(r["pnl"] > 0 for r in sells) / len(sells) if sells else None,
            "exposure": float(np.mean(exposure)) if exposure else None, "fees": s["fees"]}


def positions_of(e: Engine) -> dict:
    eq, sig = e.equity(), (e.store.get("signals") or {}).get("items", {})
    out = []
    for sym, h in e.store.holdings().items():
        if e.is_dust(h):
            continue
        price = e.price(sym)
        value = h["qty"] * price
        out.append({"symbol": sym, "qty": h["qty"], "entry": h["cost"] / h["qty"], "price": price,
                    "value": value, "pnl": value - h["cost"], "pnl_pct": value / h["cost"] - 1,
                    "weight": value / eq, "target": sig.get(sym, {}).get("weight"), "stop": h["stop"],
                    "stop_on_exchange": bool(h["stop_order"]), "opened_at": h["opened_at"]})
    return {"positions": out, "orders": e.store.active_orders()}


class Claim(BaseModel):
    code: str = Field(max_length=100)


class Connect(BaseModel):
    api_key: str = Field(max_length=300)
    expires: str = Field("", max_length=10)


class Trading(BaseModel):
    mode: Literal["paper", "live"]
    budget: float
    confirm_live: bool = False


class Decision(BaseModel):
    approve: bool


class NewWallet(BaseModel):
    name: str = Field(max_length=40)
    strategy: str = Field(max_length=40)
    budget: float


class WalletBudget(BaseModel):
    budget: float


class Throttle:
    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self.hits: defaultdict[int, deque] = defaultdict(deque)

    def check(self, uid: int):
        now = time.monotonic()
        if len(self.hits) > 1000:
            for k in [k for k, v in self.hits.items() if not v or now - v[-1] > self.window]:
                del self.hits[k]
        q = self.hits[uid]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            raise HTTPException(429, "Too many attempts. Try again later.")
        q.append(now)


def create_app(m: Manager, on_request=None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    s, acc = m.s, m.accounts
    report = load_report(s.research_path)
    key_limit, claim_limit = Throttle(8, 600), Throttle(5, 600)

    async def telegram(authorization: str = Header("")) -> dict:
        if s.dev_no_auth:
            return {"id": 1, "first_name": "Dev"}
        scheme, _, data = authorization.partition(" ")
        try:
            return verify_init_data(data if scheme == "tma" else "", s.bot_token)
        except AuthError as err:
            raise HTTPException(401, str(err))

    async def member(tg: dict = Depends(telegram)) -> dict:
        u = acc.get(tg["id"])
        if not u or u["access"] != "approved":
            raise HTTPException(403, "Access denied")
        return u

    async def owner(u: dict = Depends(member)) -> dict:
        if u["role"] != "owner":
            raise HTTPException(403, "Only the owner can do this")
        return u

    async def engine(wallet: int | None = None, u: dict = Depends(member)) -> Engine:
        e = m.engine(u["id"], wallet)
        if not e:
            raise HTTPException(412, "Trading is not set up")
        return e

    @app.exception_handler(AccountError)
    async def account_error(_, err):
        return JSONResponse({"detail": str(err)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def invalid(_, err):  # never echo submitted values such as API keys
        return JSONResponse({"detail": "Invalid input"}, status_code=422)

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    def me(tg: dict) -> dict:
        u = acc.get(tg["id"])
        out = {"id": tg["id"], "name": display_name(tg), "access": u["access"] if u else "none",
               "needs_owner": acc.owner() is None}
        if u and u["access"] == "approved":
            out.update(role=u["role"], connected=bool(u["key_enc"]), key_hint=u["key_hint"],
                       key_expires=u["key_expires"], mode=u["mode"], budget=u["budget"],
                       running=m.engine(u["id"]) is not None, can_abandon=m.can_abandon(u["id"]),
                       default_mode=s.mode if s.live_approved else "paper", default_budget=s.budget,
                       live_enabled=s.live_approved, min_budget=MIN_BUDGET,
                       max_live_budget=s.live_max_budget, max_paper_budget=MAX_PAPER_BUDGET,
                       server_ip=s.server_ip, wallets=m.wallet_summaries(u["id"]),
                       strategies=[{"name": n, **meta, "qualified": catalog.qualified(report, n)}
                                   for n, meta in catalog.STRATEGIES.items()])
            if u["role"] == "owner":
                out["pending"] = sum(x["access"] == "pending" for x in acc.all())
        return out

    @app.get("/api/me")
    async def get_me(tg: dict = Depends(telegram)):
        u = acc.get(tg["id"])
        name, username = display_name(tg), tg.get("username") or ""
        if u and (u["name"], u["username"]) != (name[:80], username[:40]):
            acc.touch(tg["id"], name, username)
        return me(tg)

    @app.post("/api/claim")
    async def claim(c: Claim, tg: dict = Depends(telegram)):
        claim_limit.check(tg["id"])
        acc.claim(tg["id"], display_name(tg), tg.get("username") or "", c.code)
        return me(tg)

    @app.post("/api/access")
    async def request_access(tg: dict = Depends(telegram)):
        if acc.request(tg["id"], display_name(tg), tg.get("username") or "") and on_request:
            await on_request(acc.get(tg["id"]))
        return me(tg)

    @app.post("/api/account/key")
    async def connect(c: Connect, u: dict = Depends(member), tg: dict = Depends(telegram)):
        key_limit.check(u["id"])
        await m.connect(u["id"], c.api_key, c.expires)
        return me(tg)

    @app.delete("/api/account/key")
    async def disconnect(force: bool = False, u: dict = Depends(member), tg: dict = Depends(telegram)):
        await m.disconnect(u["id"], force)
        return me(tg)

    @app.get("/api/account/balance")
    async def balance(u: dict = Depends(member)):
        if not u["key_enc"]:
            raise AccountError("Connect a Wallex API key first")
        return {"available": await m.available(u["id"])}

    @app.get("/api/account/wallet")
    async def wallet(u: dict = Depends(member)):
        if not u["key_enc"]:
            raise AccountError("Connect a Wallex API key first")
        return await m.wallet_view(u["id"])

    @app.post("/api/wallets")
    async def create_wallet(body: NewWallet, u: dict = Depends(member), tg: dict = Depends(telegram)):
        await m.add_wallet(u["id"], body.name, body.strategy, body.budget)
        return me(tg)

    @app.post("/api/wallets/{wallet_id}")
    async def resize_wallet(wallet_id: int, body: WalletBudget, u: dict = Depends(member), tg: dict = Depends(telegram)):
        await m.resize_wallet(u["id"], wallet_id, body.budget)
        return me(tg)

    @app.delete("/api/wallets/{wallet_id}")
    async def delete_wallet(wallet_id: int, u: dict = Depends(member), tg: dict = Depends(telegram)):
        await m.remove_wallet(u["id"], wallet_id)
        return me(tg)

    @app.post("/api/account/trading")
    async def trading(t: Trading, u: dict = Depends(member), tg: dict = Depends(telegram)):
        await m.configure(u["id"], t.mode, t.budget, t.confirm_live)
        return me(tg)

    def users():
        return [{"id": x["id"], "name": x["name"], "username": x["username"], "role": x["role"],
                 "access": x["access"], "created_at": x["created_at"], "connected": bool(x["key_enc"]),
                 "mode": x["mode"]} for x in acc.all()]

    @app.get("/api/admin/users")
    async def list_users(_: dict = Depends(owner)):
        return {"users": users()}

    @app.post("/api/admin/users/{uid}")
    async def decide(uid: int, d: Decision, _: dict = Depends(owner)):
        await m.decide(uid, d.approve)
        return {"users": users()}

    api = APIRouter(prefix="/api")

    async def runner(u: dict = Depends(member)) -> dict[int, Engine]:
        r = m.runners.get(u["id"])
        if not r or not r.engines:
            raise HTTPException(412, "Trading is not set up")
        return dict(r.engines)

    @api.get("/overview")
    async def get_overview(engines: dict = Depends(runner)):
        items = []
        for wid, e in engines.items():
            items.append({**summary(e), "id": wid, "name": e.label,
                          "title": catalog.STRATEGIES[e.strategy]["title"],
                          "positions": sum(not e.is_dust(h) for h in e.store.holdings().values())})
        group = list(engines.values())
        return {**overview.combine(items, group, group[0].clock()), "wallets": items,
                "events": overview.merged_events(group), "usdt_tmn": await m.shared.usdt_tmn()}

    @api.get("/overview/equity")
    async def get_overview_equity(range: Literal["1d", "7d", "30d", "all"] = "7d", engines: dict = Depends(runner)):
        group, span = list(engines.values()), RANGES[range]
        now = group[0].clock()
        return {"points": overview.combined_curve(group, now, now - span if span else 0)}

    @api.get("/overview/positions")
    async def all_positions(engines: dict = Depends(runner)):
        out = {"positions": [], "orders": []}
        for wid, e in engines.items():
            for k, rows in positions_of(e).items():
                out[k] += [{**r, **overview.tag(wid, e)} for r in rows]
        out["positions"].sort(key=lambda p: -p["value"])
        return out

    @api.get("/overview/trades")
    async def all_trades(limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0),
                         engines: dict = Depends(runner)):
        return overview.merged_trades(engines, limit, offset)

    @api.get("/overview/activity")
    async def all_activity(limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0),
                           engines: dict = Depends(runner)):
        return overview.activity(engines, limit, offset)

    @api.get("/overview/bots")
    async def all_bots(engines: dict = Depends(runner)):
        tested = {r["name"]: r for r in (report or {}).get("strategies", [])}
        out = []
        for wid, e in engines.items():
            bt = tested.get(e.strategy)
            allowed = catalog.UNIVERSE if e.strategy == "diversified_trend" else catalog.CORE
            out.append({"id": wid, "description": catalog.STRATEGIES[e.strategy]["description"],
                        **overview.plan(e, allowed),
                        "backtest": {"cagr": bt["metrics"]["cagr"], "max_drawdown": bt["metrics"]["max_drawdown"],
                                     "start": report["start"]} if bt else None,
                        "limits": {k: getattr(e.risk, k) for k in
                                   ("max_exposure", "stop_pct", "daily_loss_limit", "max_drawdown")}})
        return {"bots": out}

    @api.post("/overview/control")
    async def all_control(c: BulkControl, engines: dict = Depends(runner)):
        if not c.confirm:
            raise HTTPException(400, "Confirmation required")
        # "Resume all" leaves halted wallets alone; each of those needs its own confirmation.
        wanted = {"pause": ("running",), "resume": ("paused",)}.get(c.action)
        done, failed = 0, []
        for e in engines.values():
            if wanted and e.status not in wanted:
                continue
            try:
                await e.control(c.action)
                done += 1
            except ControlError as err:
                failed.append(f"{e.label}: {err}")
        if failed:
            raise HTTPException(409, f"{done} of {done + len(failed)} wallets done. " + "; ".join(failed))
        if not done:
            raise HTTPException(409, "No wallets needed this change")
        return {"message": {"pause": "All wallets paused.", "resume": "Paused wallets resumed.",
                            "emergency_stop": "All bot positions are closed and every wallet is halted."}[c.action]}

    @api.get("/summary")
    async def get_summary(wallet: int | None = None, e: Engine = Depends(engine)):
        return {**summary(e), "wallet": wallet, "name": e.label, "events": e.store.events(8)}

    @api.get("/equity")
    async def get_equity(range: Literal["1d", "7d", "30d", "all"] = "7d", e: Engine = Depends(engine)):
        span = RANGES[range]
        pts = e.store.equity(e.clock() - span if span else 0)
        return {"points": pts + [[e.clock(), e.equity()]]}

    @api.get("/positions")
    async def positions(e: Engine = Depends(engine)):
        return positions_of(e)

    @api.get("/trades")
    async def trades(limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0),
                     e: Engine = Depends(engine)):
        total = e.store.q("SELECT COUNT(*) n FROM trades")[0]["n"]
        return {"trades": e.store.trades(limit, offset), "total": total}

    @api.get("/strategy")
    async def strategy(e: Engine = Depends(engine)):
        bt, others = None, []
        if report:
            for r in report["strategies"]:
                if r["name"] == e.strategy:
                    bt = {k: r[k] for k in ("metrics", "exposure", "curve", "double_cost_metrics", "years")}
                    bt.update(start=report["start"], end=report["end"], benchmark=report["benchmark"])
                else:
                    others.append({"title": r["title"], "qualified": r["qualified"],
                                   "total_return": r["metrics"]["total_return"], "sharpe": r["metrics"]["sharpe"]})
        meta = catalog.STRATEGIES.get(e.strategy, {"title": e.strategy, "description": ""})
        return {"title": meta["title"], "description": meta["description"], "signals": e.store.get("signals"),
                "backtest": bt, "live": live_metrics(e), "others": others, "mode": e.s.mode, "wallet": e.label}

    @api.get("/risk")
    async def get_risk(e: Engine = Depends(engine)):
        return {"values": {k: v for k, v in asdict(e.risk).items() if k in ENGINE_BOUNDS}, "bounds": ENGINE_BOUNDS}

    @api.put("/risk")
    async def put_risk(changes: dict[str, float], e: Engine = Depends(engine)):
        try:
            await e.update_risk(changes)
        except ValueError as err:
            raise HTTPException(422, str(err))
        return await get_risk(e)

    @api.post("/control")
    async def control(c: Control, e: Engine = Depends(engine)):
        if not c.confirm:
            raise HTTPException(400, "Confirmation required")
        try:
            return {"message": await e.control(c.action)}
        except ControlError as err:
            raise HTTPException(409, str(err))

    app.include_router(api)

    @app.middleware("http")
    async def headers(request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    dist = s.webapp_dir
    if (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/")
        async def index():
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app
