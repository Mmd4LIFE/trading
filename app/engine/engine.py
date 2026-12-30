"""Trading engine for the trend ensemble strategy."""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from datetime import date, datetime, timezone

import numpy as np

from app.config import Settings
from app.data.candles import DAY
from app.engine.risk import EngineRisk, cap_exposure
from app.engine.store import Store
from app.exchange.client import Book, Market, Order, OrderNotFound, UnknownOrderState, WallexError, fmt_decimal
from app.strategies import catalog, ensemble

log = logging.getLogger(__name__)

PREFIX = "TB_"
TICK = 15
SNAPSHOT_EVERY = 900
RETRY_EVERY = 600
MAX_ATTEMPTS = 6


class ControlError(Exception):
    pass


class Halt(Exception):
    pass


def new_id() -> str:
    return f"{PREFIX}{int(time.time())}_{secrets.token_hex(4).upper()}"


def utc_day(ts: float) -> int:
    return int(ts // DAY)


def fmt_price(p: float) -> str:
    return f"{p:,.2f}" if p >= 1 else f"{p:.6f}"


def has_exposure(store: Store, engine: "Engine | None" = None) -> bool:
    """True when the ledger holds tradable coins or open orders."""
    if store.active_orders():
        return True
    holdings = store.holdings().values()
    if engine and engine.markets:
        return any(not engine.is_dust(h) for h in holdings)
    return any(h["cost"] >= 1.0 for h in holdings)


class Engine:
    def __init__(self, settings: Settings, store: Store, client, feed, broker, notify=None,
                 symbols=ensemble.SYMBOLS, fill_wait: float = 8.0, clock=time.time,
                 strategy: str = ensemble.NAME, label: str = "", lock=None, peers=None):
        self.s, self.store, self.client, self.feed, self.broker = settings, store, client, feed, broker
        self.notify_cb = notify
        self.strategy = strategy if strategy in catalog.STRATEGIES else ensemble.NAME
        self.label = label
        self.symbols = list(dict.fromkeys([*symbols, *store.holdings()]))
        self.fill_wait, self.clock = fill_wait, clock
        self.lock = lock or asyncio.Lock()
        self.peers = peers or (lambda: [self])
        self.markets: dict[str, Market] = {}
        self.books: dict[str, Book] = {}
        self.risk = EngineRisk.from_dict(store.get("risk", {}))
        self.taker_fee = settings.taker_fee
        self.last_tick = 0.0
        self.last_error = ""
        self._alerted: dict[str, float] = {}
        self._init_ledger()

    # ---------- state ----------
    def _init_ledger(self):
        st = self.store
        with st.tx():
            budget = st.get("budget")
            if budget is None:
                st.set("budget", self.s.budget)
                st.set("cash", self.s.budget)
                st.set("peak", self.s.budget)
                st.set("status", "running")
                st.set("status_reason", "")
                st.set("started_at", self.clock())
            elif abs(budget - self.s.budget) > 1e-9:
                delta = self.s.budget - budget
                if st.get("cash") + delta < 0:
                    raise ValueError("Cannot reduce the budget below the amount currently invested")
                st.set("flows", st.flows() + [[self.clock(), delta]])
                st.set("budget", self.s.budget)
                st.set("cash", st.get("cash") + delta)
                st.set("peak", st.get("peak") + delta)
                st.set("day_start", st.get("day_start", budget) + delta)
                st.set("last_rebalance", -1)
                st.add_event("info", "budget", f"Budget changed from {budget:g} to {self.s.budget:g} USDT")

    @property
    def cash(self) -> float:
        return self.store.get("cash")

    @property
    def status(self) -> str:
        return self.store.get("status")

    def price(self, symbol) -> float:
        b = self.books.get(symbol) or self.feed.books.get(symbol)
        if b and b.mid:
            return b.mid
        h = self.store.holding(symbol)
        return h["cost"] / h["qty"] if h and h["qty"] else 0.0

    def invested(self) -> float:
        return sum(h["qty"] * self.price(s) for s, h in self.store.holdings().items())

    def equity(self) -> float:
        return self.cash + self.invested()

    def min_notional(self, symbol) -> float:
        m = self.markets.get(symbol)
        return max(m.min_notional if m else 1.0, 1.0)

    def is_dust(self, h) -> bool:
        return h["qty"] * self.price(h["symbol"]) < self.min_notional(h["symbol"])

    def position_open(self, symbol) -> bool:
        h = self.store.holding(symbol)
        return bool(h and not self.is_dust(h))

    async def note_position(self, symbol, was_open: bool, reason: str = "") -> bool:
        """Alert when a fill opens or closes a position. Returns whether it did."""
        now_open = self.position_open(symbol)
        if was_open == now_open:
            return False
        base = self.markets[symbol].base if symbol in self.markets else symbol.removesuffix("USDT")
        where = f"{self.label}: " if self.label else ""
        why = f". {reason}" if reason else ""
        t = (self.store.q("SELECT * FROM trades WHERE symbol=? ORDER BY id DESC LIMIT 1", symbol) or [None])[0]
        at = f" at {fmt_price(t['price'])}" if t else ""
        if now_open:
            value = self.store.holding(symbol)["qty"] * self.price(symbol)
            await self.event("info", "open", f"{where}Opened {base} position: {value:.2f} USDT{at}{why}")
        else:
            extra = f", P&L {t['pnl']:+.2f} USDT" if t and t["pnl"] is not None else ""
            await self.event("info", "close", f"{where}Closed {base} position{at}{extra}{why}")
        return True

    # ---------- events ----------
    async def event(self, level, kind, message, alert=True, throttle: float = 0):
        if throttle:
            now = self.clock()
            if now - self._alerted.get(kind, -1e18) < throttle:
                return
            self._alerted[kind] = now
        log.log(logging.WARNING if level != "info" else logging.INFO, "%s: %s", kind, message)
        self.store.add_event(level, kind, message)
        if alert and self.notify_cb:
            try:
                await self.notify_cb(level, message)
            except Exception:
                log.exception("notification failed")

    async def set_status(self, status, reason="", level="info"):
        with self.store.tx():
            self.store.set("status", status)
            self.store.set("status_reason", reason)
        await self.event(level, "status", f"Bot {status}" + (f": {reason}" if reason else ""))

    # ---------- ledger ----------
    def apply(self, o: Order) -> dict | None:
        """Apply any new fills of an order to the ledger. Safe to call repeatedly."""
        st = self.store
        with st.tx():
            row = st.order(o.client_id)
            dq, dv = o.filled_qty - row["filled_qty"], o.filled_quote - row["filled_quote"]
            fb, fq = max(o.fee_base - row["fee_base"], 0.0), max(o.fee_quote - row["fee_quote"], 0.0)
            fields = {"status": o.status, "active": int(o.active)}
            trade = None
            if dq > 1e-12 and dv > 0:
                fields.update(filled_qty=o.filled_qty, filled_quote=o.filled_quote,
                              fee_base=row["fee_base"] + fb, fee_quote=row["fee_quote"] + fq)
                now, price, sym = self.clock(), dv / dq, row["symbol"]
                h = st.holding(sym) or {"symbol": sym, "qty": 0.0, "cost": 0.0, "opened_at": now,
                                        "stop": 0.0, "stop_order": ""}
                pnl = None
                if row["side"] == "BUY":
                    if h["qty"] * price < self.min_notional(sym):
                        h["opened_at"] = now
                    spent = dv + fq
                    st.set("cash", self.cash - spent)
                    h["qty"] += dq - fb
                    h["cost"] += spent
                    st.put_holding(h)
                else:
                    sold = min(dq + fb, h["qty"])
                    basis = h["cost"] * sold / h["qty"] if h["qty"] else 0.0
                    proceeds = dv - fq
                    pnl = proceeds - basis
                    st.set("cash", self.cash + proceeds)
                    h["qty"] -= sold
                    h["cost"] -= basis
                    if h["qty"] * price < 0.01:
                        pnl -= h["cost"]  # write off the unsellable remainder
                        st.drop_holding(sym)
                    else:
                        st.put_holding(h)
                trade = dict(ts=now, client_id=o.client_id, symbol=sym, side=row["side"], qty=dq, price=price,
                             value=dv, fee=fq + fb * price, pnl=pnl, reason=row["reason"])
                st.add_trade(**trade)
            st.update_order(o.client_id, **fields)
        return trade

    async def _place(self, symbol, side, type_, qty, price, purpose, reason, stop=0.0) -> Order:
        cid = new_id()
        self.store.add_order(client_id=cid, symbol=symbol, side=side, type=type_, purpose=purpose, qty=qty,
                             price=price, stop_price=stop, reason=reason, created_at=self.clock())
        try:
            o = await self.broker.place(cid, self.markets[symbol], side, type_, qty, price, stop)
        except UnknownOrderState as e:
            raise Halt(f"Order {cid} may or may not have reached Wallex ({e})") from e
        except WallexError:
            self.store.update_order(cid, status="REJECTED", active=0)
            raise
        if self.broker.live and o.client_id and o.client_id != cid:
            self.store.update_order(cid, client_id=o.client_id)
            cid = o.client_id
        o.client_id = cid
        if o.filled_qty > 0 and self.broker.live:
            o = await self._fetch(cid)  # the create response can omit fills and fees
        self.apply(o)
        return o

    async def _fetch(self, cid) -> Order:
        o = await self.broker.get(cid)
        o.client_id = cid
        if o.filled_qty > 0 and not (o.fee_base or o.fee_quote) and self.broker.live:
            # Fees not reported yet: estimate them so the ledger stays conservative.
            if o.side == "BUY":
                o.fee_base = o.filled_qty * self.taker_fee
            else:
                o.fee_quote = o.filled_quote * self.taker_fee
        return o

    async def _cancel(self, cid) -> Order:
        try:
            await self.broker.cancel(cid)
        except WallexError as e:
            log.info("cancel %s: %s", cid, e)
        for _ in range(5):
            try:
                o = await self._fetch(cid)
            except OrderNotFound:
                row = self.store.order(cid)
                if row["status"] == "PENDING" and self.clock() - row["created_at"] <= 120:
                    raise Halt(f"Order {cid} is still unconfirmed; try again in two minutes")
                self.store.update_order(cid, status="NOT_FOUND", active=0)
                return Order(cid, row["symbol"], row["side"], row["type"], "NOT_FOUND", False, 0, 0)
            self.apply(o)
            if not o.active:
                return o
            await asyncio.sleep(min(1.0, self.fill_wait))
        raise Halt(f"Could not cancel order {cid}")

    # ---------- execution ----------
    async def execute(self, symbol, side, amount, reason, urgent=False) -> float:
        """Trade `amount` USDT (BUY) or `amount` coins (SELL) with a price-capped limit order.

        Returns the filled coin quantity.
        """
        m = self.markets[symbol]
        book = await self.feed.get(symbol, 5)
        self.books[symbol] = book
        if not book.mid:
            raise WallexError(f"{symbol}: empty order book")
        slip = 0.015 if urgent else self.risk.max_slippage
        if side == "BUY":
            limit = book.ask * (1 + slip)
            qty = amount / limit  # the exchange reserves funds at the limit price
        else:
            limit = book.bid * (1 - slip)
            qty = amount
            balances = await self.broker.balances()
            if balances is not None:
                total, locked = balances.get(m.base, (0.0, 0.0))
                qty = min(qty, max(total - locked, 0.0))
        qty = float(fmt_decimal(qty, m.amount_precision))
        if qty * min(limit, book.bid) < self.min_notional(symbol):
            return 0.0
        was_open = self.position_open(symbol)
        o = await self._place(symbol, side, "LIMIT", qty, limit, "trade", reason)
        deadline = time.monotonic() + self.fill_wait
        while o.active and time.monotonic() < deadline and self.broker.live:
            await asyncio.sleep(min(1.0, self.fill_wait))
            o = await self._fetch(o.client_id)
            self.apply(o)
        if o.active:
            o = await self._cancel(o.client_id)
        if o.filled_qty > 0 and not await self.note_position(symbol, was_open, reason):
            rows = self.store.q("SELECT SUM(fee) f, SUM(pnl) p FROM trades WHERE client_id=?", o.client_id)[0]
            verb = "Bought" if side == "BUY" else "Sold"
            pnl = f", P&L {rows['p']:+.2f} USDT" if rows["p"] is not None else ""
            where = f"{self.label}: " if self.label else ""
            await self.event("info", "trade", f"{where}{verb} {o.filled_quote:.2f} USDT of {m.base} at "
                             f"{fmt_price(o.avg_price)}{pnl}. {reason}")
        return o.filled_qty

    async def drop_stop(self, symbol):
        for row in self.store.active_orders(symbol):
            if row["purpose"] == "stop":
                was_open = self.position_open(symbol)
                o = await self._cancel(row["client_id"])
                if o.filled_qty > 0:
                    await self._stopped(symbol)
                    await self.note_position(symbol, was_open, "Emergency stop-loss")
        h = self.store.holding(symbol)
        if h:
            h["stop_order"] = ""
            self.store.put_holding(h)

    async def ensure_stop(self, symbol, reset=False):
        h = self.store.holding(symbol)
        if not h or self.is_dust(h):
            return
        price = self.price(symbol)
        if reset or not h["stop"]:
            h["stop"] = price * (1 - self.risk.stop_pct)
            self.store.put_holding(h)
        if h["stop_order"] and (row := self.store.order(h["stop_order"])) and row["active"]:
            return
        if self.store.get("stops_off") or price <= h["stop"]:
            return
        m = self.markets[symbol]
        type_ = "STOP_MARKET" if m.market_orders else "STOP_LIMIT"
        limit = h["stop"] * (0.98 if type_ == "STOP_LIMIT" else 1.0)
        try:
            try:
                o = await self._place(symbol, "SELL", type_, h["qty"], limit, "stop", "Emergency stop-loss", h["stop"])
            except WallexError:
                if type_ != "STOP_MARKET":
                    raise
                o = await self._place(symbol, "SELL", "STOP_LIMIT", h["qty"], h["stop"] * 0.98, "stop",
                                      "Emergency stop-loss", h["stop"])
        except WallexError as e:
            await self.event("warn", f"stop_fail_{symbol}",
                             f"Wallex rejected the stop order for {m.base}; the bot will watch it instead. {e}",
                             throttle=DAY)
            return
        h = self.store.holding(symbol)
        if h:
            h["stop_order"] = o.client_id if o.active else ""
            self.store.put_holding(h)

    async def _stopped(self, symbol):
        stopped = self.store.get("stopped", {})
        stopped[symbol] = utc_day(self.clock())
        self.store.set("stopped", stopped)
        await self.event("warn", "stop", f"Emergency stop-loss triggered on {symbol}. "
                         "No new buys of it until tomorrow (UTC).")

    async def sync_orders(self):
        before = {s: self.position_open(s) for s in self.store.holdings()}
        for row in self.store.active_orders():
            try:
                o = await self._fetch(row["client_id"])
            except OrderNotFound:
                if self.clock() - row["created_at"] > 120:
                    self.store.update_order(row["client_id"], status="NOT_FOUND", active=0)
                continue
            trade = self.apply(o)
            if row["purpose"] == "stop":
                if trade:
                    await self._stopped(row["symbol"])
                    await self.note_position(row["symbol"], before.get(row["symbol"], False), "Emergency stop-loss")
                if not o.active:
                    h = self.store.holding(row["symbol"])
                    if h and h["stop_order"] == row["client_id"]:
                        h["stop_order"] = ""
                        self.store.put_holding(h)
            else:
                if o.active:
                    await self._cancel(row["client_id"])  # leftover from an interrupted trade
                await self.note_position(row["symbol"], before.get(row["symbol"], False), row["reason"] or "")

    async def check_stops(self):
        for sym, h in self.store.holdings().items():
            book = self.books.get(sym)
            if not book or not h["stop"] or self.is_dust(h) or book.bid > h["stop"]:
                continue
            row = self.store.order(h["stop_order"]) if h["stop_order"] else None
            # Give an exchange stop room to work before stepping in.
            if row and row["active"] and book.bid > h["stop"] * 0.98:
                continue
            await self.drop_stop(sym)
            h = self.store.holding(sym)
            if h and not self.is_dust(h):
                if await self.execute(sym, "SELL", h["qty"], "Emergency stop-loss", urgent=True):
                    await self._stopped(sym)

    # ---------- reconciliation ----------
    async def reconcile(self):
        await self.sync_orders()
        balances = await self.broker.balances()
        if balances is None:
            return
        peers = self.peers() or [self]
        others = [p for p in peers if p is not self and p.store.active_orders()]
        for p in others:  # another wallet's stop may have filled since its last check
            await p.sync_orders()
        if others:
            balances = await self.broker.balances()
        stores = [p.store for p in peers]
        for o in await self.broker.open_orders():
            if o.client_id.startswith(PREFIX) and not any(st.order(o.client_id) for st in stores):
                raise Halt(f"Found bot order {o.client_id} on Wallex that is missing locally")
        held: dict[str, float] = {}
        for p in peers:
            for sym, h in p.store.holdings().items():
                held[sym] = held.get(sym, 0.0) + h["qty"]
        for sym, qty in held.items():
            market = next((p.markets[sym] for p in peers if sym in p.markets), None)
            if not market:
                continue
            have = balances.get(market.base, (0.0, 0.0))[0]
            price = next((p.price(sym) for p in peers if p.price(sym)), 0.0)
            if have < qty * 0.995 and (qty - have) * price > 0.5:
                raise Halt(f"Wallex shows {have:g} {market.base} but the bot expects {qty:g}")
        cash = sum(p.cash for p in peers)
        usdt = balances.get("USDT", (0.0, 0.0))[0]
        if usdt < cash - max(0.5, cash * 0.01):
            raise Halt(f"Wallex shows {usdt:.2f} USDT but the bot expects {cash:.2f}")

    # ---------- strategy ----------
    async def daily_history(self, symbol) -> tuple[np.ndarray, np.ndarray]:
        today = utc_day(self.clock()) * DAY
        rows = await self.client.candles(symbol, "1D", today - catalog.HISTORY_DAYS * DAY, today)
        closes, vols = {}, {}
        for r in rows:
            if r[0] + DAY <= today and r[4] > 0:
                closes[int(r[0])] = r[4]
                vols[int(r[0])] = r[4] * r[5]
        if not closes or max(closes) < today - DAY:
            raise WallexError(f"{symbol}: yesterday's daily candle is not available yet")
        out_c, out_v, last_c = [], [], None
        for t in range(min(closes), today, DAY):
            last_c = closes.get(t, last_c)
            last_v = vols.get(t, 0.0)
            out_c.append(last_c)
            out_v.append(last_v)
        return np.array(out_c), np.array(out_v)

    async def daily_closes(self, symbol) -> np.ndarray:
        return (await self.daily_history(symbol))[0]

    async def strategy_signals(self) -> dict[str, dict]:
        markets = await self.client.markets()
        held = self.store.holdings()
        if self.strategy == "diversified_trend":
            symbols = [s for s in catalog.UNIVERSE if s in markets]
        else:
            symbols = list(catalog.CORE)
        closes, volumes = {}, {}
        for s in symbols:
            # A failed download delays the whole rebalance so that no coin is sold on missing data.
            closes[s], volumes[s] = await self.daily_history(s)
        if self.strategy == "breakout_ensemble":
            signals = catalog.breakout_targets(closes, self.risk.target_vol)
        elif self.strategy == "diversified_trend":
            if not closes:
                raise WallexError("No markets available for diversified trend")
            week = catalog.week(utc_day(self.clock()))
            keep = self.store.get("selected") if self.store.get("selected_week") == week else None
            signals, chosen = catalog.diversified_targets(closes, volumes, keep, self.risk.target_vol)
            self.store.set("selected", chosen)
            self.store.set("selected_week", week)
            wanted = [s for s, v in signals.items() if v["weight"] > 0]
        else:
            signals = catalog.trend_targets(closes, self.risk.target_vol)
        if self.strategy != "diversified_trend":
            wanted = list(signals)
        self.symbols = list(dict.fromkeys([*wanted, *held])) or list(catalog.CORE)
        if any(s not in self.markets for s in self.symbols):
            await self.load_markets()
        await self.update_books()
        if any(s not in self.books for s in self.symbols):
            raise WallexError("Order book unavailable for " + ", ".join(s for s in self.symbols if s not in self.books))
        return signals

    async def rebalance(self):
        now = self.clock()
        today = utc_day(now)
        signals = await self.strategy_signals()
        for s in self.symbols:
            signals.setdefault(s, {"weight": 0.0, "reason": "No longer selected", "up": 0, "total": 0})
        weights = cap_exposure({s: v["weight"] for s, v in signals.items()}, self.risk.max_exposure)
        for s, v in signals.items():
            v["weight"] = weights[s]
        self.store.set("signals", {"ts": now, "items": signals})

        equity = self.equity()
        plan = []
        for s in self.symbols:
            h = self.store.holding(s)
            current = h["qty"] * self.price(s) if h else 0.0
            amount = ensemble.rebalance_amount(current, weights[s] * equity, self.min_notional(s) * 1.1)
            if amount:
                plan.append((amount, s, current))
        plan.sort()  # sells first

        retry = False
        stopped = self.store.get("stopped", {})
        for amount, s, current in plan:
            sig, base = signals[s], self.markets[s].base
            why = sig.get("reason") or f"target {sig['weight']:.1%} of equity"
            book = self.books[s]
            if amount > 0:
                if stopped.get(s) == today:
                    continue
                if self.store.get("loss_block") == today:
                    await self.event("info", "skip", f"Skipped buying {base}: daily loss limit reached", alert=False)
                    continue
                if book.spread > self.risk.max_spread:
                    await self.event("warn", f"spread_{s}", f"Waiting to buy {base}: spread is {book.spread:.2%}",
                                     alert=False, throttle=3600)
                    retry = True
                    continue
                fill = book.fill_price("BUY", amount / book.ask)
                if fill is None or fill / book.mid - 1 > self.risk.max_slippage:
                    await self.event("warn", f"depth_{s}", f"Waiting to buy {base}: order book too thin",
                                     alert=False, throttle=3600)
                    retry = True
                    continue
            elif self.is_dust(self.store.holding(s)):
                continue
            await self.drop_stop(s)
            if self.store.get("stopped", {}).get(s) == today:
                continue
            try:
                if amount > 0:
                    spend = min(amount, self.cash * 0.999)
                    filled = await self.execute(s, "BUY", spend, why)
                    done = filled * book.ask
                else:
                    h = self.store.holding(s)
                    qty = h["qty"] if weights[s] <= 0 else min(h["qty"], -amount / book.mid)
                    filled = await self.execute(s, "SELL", qty, why)
                    done = filled * book.bid
                if done < abs(amount) * 0.8:
                    retry = True
            except WallexError as e:
                retry = True
                await self.sync_orders()
                await self.event("error", f"exec_{s}", f"Trade on {base} failed: {e}", throttle=3600)

        for s in self.symbols:
            h = self.store.holding(s)
            if h and not self.is_dust(h):
                new_stop = self.price(s) * (1 - self.risk.stop_pct)
                traded = any(p[1] == s for p in plan)
                if traded or not h["stop_order"] or abs(new_stop / (h["stop"] or 1e-9) - 1) > 0.02:
                    await self.drop_stop(s)
                    await self.ensure_stop(s, reset=True)

        attempts = self.store.get("attempts", {})
        n = attempts.get("n", 0) + 1 if attempts.get("day") == today else 1
        if retry and n < MAX_ATTEMPTS:
            self.store.set("attempts", {"day": today, "n": n, "next": now + RETRY_EVERY})
        else:
            self.store.set("attempts", {})
            self.store.set("last_rebalance", today)
            if retry:
                await self.event("warn", "rebalance", "Today's rebalance was only partly completed")

    # ---------- risk ----------
    async def check_risk(self):
        now, eq = self.clock(), self.equity()
        today = utc_day(now)
        if self.store.get("day") != today:
            prev = self.store.get("day_start")
            if prev and self.store.get("day") is not None:
                await self.daily_summary(eq, prev)
            self.store.set("day", today)
            self.store.set("day_start", eq)
        peak = max(self.store.get("peak"), eq)
        self.store.set("peak", peak)
        start = self.store.get("day_start")
        if eq <= start * (1 - self.risk.daily_loss_limit) and self.store.get("loss_block") != today:
            self.store.set("loss_block", today)
            await self.event("warn", "risk", f"Daily loss reached {1 - eq / start:.1%}. No new buys until tomorrow (UTC).")
        if eq <= peak * (1 - self.risk.max_drawdown) and self.status != "halted":
            await self.set_status("halted", f"Equity fell {1 - eq / peak:.1%} from its peak", "error")
            await self.close_all("Drawdown limit reached")

    async def daily_summary(self, eq, prev):
        budget = self.store.get("budget")
        n = self.store.q("SELECT COUNT(DISTINCT client_id) n FROM trades WHERE ts>=?", self.clock() - DAY)[0]["n"]
        await self.event("info", "summary", f"Daily summary: equity {eq:.2f} USDT ({eq - prev:+.2f} today, "
                         f"{eq / budget - 1:+.2%} overall). {n} trades. Status: {self.status}.")
        exp = self.s.api_key_expires
        if exp and self.broker.live:
            left = (exp - datetime.fromtimestamp(self.clock(), timezone.utc).date()).days
            if left <= 7:
                await self.event("warn", "key", f"Your Wallex API key expires in {left} days ({exp}). "
                                 "Create a new one and replace it in the app.")

    async def close_all(self, reason) -> list[str]:
        failed = []
        for row in self.store.active_orders():
            was_open = self.position_open(row["symbol"])
            await self._cancel(row["client_id"])
            await self.note_position(row["symbol"], was_open, row["reason"] or reason)
        for sym, h in self.store.holdings().items():
            h["stop_order"] = ""
            self.store.put_holding(h)
            for _ in range(3):
                h = self.store.holding(sym)
                if not h or self.is_dust(h):
                    break
                try:
                    await self.execute(sym, "SELL", h["qty"], reason, urgent=True)
                except WallexError as e:
                    log.warning("close %s: %s", sym, e)
                    await self.sync_orders()
            h = self.store.holding(sym)
            if h and not self.is_dust(h):
                failed.append(sym)
        if failed:
            await self.event("error", "close", f"Could not fully close {', '.join(failed)}. Check Wallex.")
        return failed

    # ---------- loop ----------
    async def load_markets(self):
        markets = await self.client.markets()
        missing = [s for s in self.symbols if s not in markets]
        if missing:
            raise WallexError(f"Markets unavailable: {', '.join(missing)}")
        self.markets = markets
        self._markets_at = self.clock()

    async def start(self):
        await self.load_markets()
        if self.broker.live:
            fees = await self.client.fees()
            universe = catalog.UNIVERSE if self.strategy == "diversified_trend" else self.symbols
            self.taker_fee = max([self.taker_fee] + [fees[s][1] for s in universe if s in fees])
            exp: date | None = self.s.api_key_expires
            if exp and (exp - date.today()).days <= 7:
                await self.event("warn", "key", f"Your Wallex API key expires on {exp}.")
        await self.update_books()
        async with self.lock:
            try:
                await self.reconcile()
            except Halt as e:
                await self.set_status("halted", str(e), "error")
                self.store.set("frozen", True)

    async def update_books(self):
        for s in self.symbols:
            book = await self.feed.get(s)
            if book.mid and book.ask >= book.bid:
                self.books[s] = book
                self.broker.on_book(s, book)

    def fresh(self) -> bool:
        return all(s in self.books and time.time() - self.books[s].ts <= self.risk.stale_seconds
                   for s in self.symbols)

    async def tick(self):
        if self.clock() - getattr(self, "_markets_at", 0) > 3600:
            await self.load_markets()
        await self.update_books()
        if not self.fresh():
            await self.event("warn", "stale", "Market data is stale; trading is on hold", throttle=3600)
            return
        async with self.lock:
            try:
                await self.sync_orders()
                if not self.store.get("frozen"):
                    await self.check_stops()
                    await self.check_risk()
                    await self.maybe_rebalance()
                    if self.broker.live and self.clock() - self.store.get("last_recon", 0) > 900:
                        self.store.set("last_recon", self.clock())
                        await self.reconcile()
            except Halt as e:
                self.store.set("frozen", True)
                await self.set_status("halted", str(e), "error")
            now = self.clock()
            if now - self.store.get("last_snap", 0) >= SNAPSHOT_EVERY:
                self.store.add_equity(now, self.equity(), self.invested())
                self.store.set("last_snap", now)
        self.last_tick = self.clock()

    async def maybe_rebalance(self):
        now = self.clock()
        if self.status != "running" or self.store.get("last_rebalance") == utc_day(now):
            return
        if now % DAY < 120:  # let the exchange finalize the daily candle
            return
        a = self.store.get("attempts", {})
        if a.get("day") == utc_day(now) and now < a.get("next", 0):
            return
        try:
            await self.rebalance()
        except (WallexError, ValueError) as e:
            self.store.set("attempts", {"day": utc_day(now), "n": a.get("n", 0), "next": now + RETRY_EVERY})
            await self.event("error", "rebalance_err", f"Rebalance delayed: {e}", throttle=3600)

    async def run(self):
        started, errors = False, 0
        while True:
            try:
                if not started:
                    await self.start()
                    started = True
                    who = f"{self.label}: " if self.label else ""
                    await self.event("info", "start", f"{who}Bot started in {self.s.mode} mode ({self.status}). "
                                     f"Equity {self.equity():.2f} USDT.")
                await self.tick()
                errors, self.last_error = 0, ""
            except asyncio.CancelledError:
                raise
            except Exception as e:
                errors += 1
                self.last_error = str(e) or type(e).__name__
                log.exception("engine tick failed")
                if errors >= 4:
                    await self.event("error", "engine", f"Engine errors: {self.last_error}", throttle=3600)
            await asyncio.sleep(TICK)

    # ---------- controls ----------
    async def control(self, action: str) -> str:
        async with self.lock:
            try:
                return await self._control(action)
            except Halt as e:
                self.store.set("frozen", True)
                await self.set_status("halted", str(e), "error")
                raise ControlError(str(e)) from e
            except WallexError as e:
                raise ControlError(f"Wallex error: {e}") from e

    async def _control(self, action: str) -> str:
        if not self.markets:
            raise ControlError("The engine is still starting")
        if action == "pause":
            if self.status != "running":
                raise ControlError(f"The bot is already {self.status}")
            await self.set_status("paused", "Paused by you")
            return "Paused. Open positions and their stops stay in place."
        if action == "resume":
            if self.status == "running":
                raise ControlError("The bot is already running")
            await self.reconcile()
            if self.status == "halted":
                self.store.set("peak", self.equity())
                self.store.set("last_rebalance", -1)
            self.store.set("frozen", False)
            self.store.set("stops_off", False)
            for s in self.symbols:
                h = self.store.holding(s)
                if h:
                    await self.ensure_stop(s, reset=self.price(s) <= h["stop"])
            await self.set_status("running", "Resumed by you")
            return "Resumed."
        if action == "cancel_orders":
            rows = self.store.active_orders()
            for row in rows:
                was_open = self.position_open(row["symbol"])
                await self._cancel(row["client_id"])
                await self.note_position(row["symbol"], was_open, row["reason"] or "")
            for h in self.store.holdings().values():
                h["stop_order"] = ""
                self.store.put_holding(h)
            self.store.set("stops_off", True)
            if self.status == "running":
                await self.set_status("paused", "Orders cancelled by you")
            return f"Cancelled {len(rows)} orders. The bot is {self.status} and watches stops itself until you resume."
        if action == "emergency_stop":
            if self.store.get("frozen"):
                await self.reconcile()  # never sell against a ledger that disagrees with Wallex
                self.store.set("frozen", False)
            await self.set_status("halted", "Emergency stop by you", "error")
            await self.sync_orders()
            failed = await self.close_all("Emergency stop by you")
            if failed:
                raise ControlError(f"Halted, but could not close {', '.join(failed)}")
            return "All bot positions are closed and the bot is halted."
        raise ControlError(f"Unknown action {action}")

    async def update_risk(self, changes: dict) -> EngineRisk:
        async with self.lock:
            self.risk = self.risk.updated(changes)
            self.store.set("risk", {k: getattr(self.risk, k) for k in self.risk.__dataclass_fields__})
            await self.event("info", "settings", "Risk settings updated: " +
                             ", ".join(f"{k}={v}" for k, v in changes.items()))
            return self.risk
