"""Brokers: a simulated one for paper trading and a live one backed by Wallex."""
from __future__ import annotations

import json
from dataclasses import asdict

from app.engine.store import Store
from app.exchange.client import Book, Market, Order, OrderNotFound, WallexClient, WallexError, fmt_decimal


class LiveBroker:
    live = True

    def __init__(self, client: WallexClient):
        self.client = client

    async def place(self, cid, m: Market, side, type_, qty, price, stop=0.0) -> Order:
        q = fmt_decimal(qty, m.amount_precision)
        p = fmt_decimal(price, m.price_precision, up=side == "BUY")
        sp = fmt_decimal(stop, m.price_precision) if stop else None
        if type_ in ("MARKET", "STOP_MARKET"):
            # Wallex docs disagree on whether market-type orders take a price.
            try:
                return await self.client.place_order(cid, m.symbol, side, type_, q, "", sp)
            except WallexError as e:
                if e.status != 422:
                    raise
        return await self.client.place_order(cid, m.symbol, side, type_, q, p, sp)

    async def get(self, cid) -> Order:
        return await self.client.get_order(cid)

    async def cancel(self, cid) -> None:
        await self.client.cancel_order(cid)

    async def open_orders(self) -> list[Order]:
        return await self.client.open_orders()

    async def balances(self):
        return await self.client.balances()

    def on_book(self, symbol: str, book: Book) -> None:
        pass


class PaperBroker:
    """Fills against the live order book and charges fees the way Wallex does."""
    live = False

    def __init__(self, store: Store, feed, taker_fee: float):
        self.store, self.feed, self.fee = store, feed, taker_fee

    def _save(self, o: Order):
        self.store.x("INSERT OR REPLACE INTO paper_orders VALUES(?,?)", o.client_id, json.dumps(asdict(o)))

    def _load(self, cid) -> Order:
        r = self.store.q("SELECT data FROM paper_orders WHERE client_id=?", cid)
        if not r:
            raise OrderNotFound(cid, 404)
        return Order(**json.loads(r[0]["data"]))

    def _fill(self, o: Order, book: Book, limit: float | None):
        left, cost = o.qty, 0.0
        for price, size in (book.asks if o.side == "BUY" else book.bids):
            if limit and ((o.side == "BUY" and price > limit) or (o.side == "SELL" and price < limit)):
                break
            take = min(left, size)
            cost += take * price
            left -= take
            if left <= 1e-15:
                left = 0.0
                break
        if limit is None and left > 0 and (book.bids if o.side == "SELL" else book.asks):
            worst = (book.bids if o.side == "SELL" else book.asks)[-1][0]
            cost += left * worst
            left = 0.0
        o.filled_qty, o.filled_quote = o.qty - left, cost
        if o.side == "BUY":
            o.fee_base = o.filled_qty * self.fee
        else:
            o.fee_quote = cost * self.fee
        o.active = left > 0
        o.status = "FILLED" if not o.active else ("PARTIALLY_FILLED" if o.filled_qty else "NEW")

    async def place(self, cid, m: Market, side, type_, qty, price, stop=0.0) -> Order:
        qty = float(fmt_decimal(qty, m.amount_precision))
        o = Order(cid, m.symbol, side, type_, "NEW", True, price, qty, stop_price=stop)
        if type_ == "LIMIT":
            self._fill(o, await self.feed.get(m.symbol), price)
        self._save(o)
        return o

    async def get(self, cid) -> Order:
        return self._load(cid)

    async def cancel(self, cid) -> None:
        o = self._load(cid)
        if o.active:
            o.active, o.status = False, "CANCELED"
            self._save(o)

    async def open_orders(self) -> list[Order]:
        orders = [Order(**json.loads(r["data"])) for r in self.store.q("SELECT data FROM paper_orders")]
        return [o for o in orders if o.active]

    async def balances(self):
        return None

    def on_book(self, symbol: str, book: Book) -> None:
        for r in self.store.q("SELECT client_id FROM orders WHERE active=1 AND purpose='stop' AND symbol=?", symbol):
            try:
                o = self._load(r["client_id"])
            except OrderNotFound:
                continue
            if o.active and book.bid and book.bid <= o.stop_price:
                self._fill(o, book, None)
                self._save(o)
