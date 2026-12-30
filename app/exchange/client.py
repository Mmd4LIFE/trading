"""Async client for the Wallex REST API (spot trading only)."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import deque
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, ROUND_UP, Decimal

import httpx

log = logging.getLogger(__name__)

BASE_URL = "https://api.wallex.ir"
CLIENT_ID_RE = re.compile(r"^[A-Z0-9_]{1,40}$")

# Resolution -> (seconds per candle, max seconds per request).
# Wallex silently truncates longer windows.
RESOLUTIONS = {"1": (60, 86400), "60": (3600, 28 * 86400), "1D": (86400, 700 * 86400)}


class WallexError(Exception):
    def __init__(self, message: str, status: int = 0, body: object = None):
        super().__init__(message)
        self.status = status
        self.body = body


class OrderNotFound(WallexError):
    pass


class UnknownOrderState(WallexError):
    """The request may or may not have reached the exchange."""


def _f(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def fmt_decimal(value: float, precision: int, up: bool = False) -> str:
    q = Decimal(1).scaleb(-precision)
    d = Decimal(repr(float(value))).quantize(q, rounding=ROUND_UP if up else ROUND_DOWN)
    return format(d, "f")


class RateLimiter:
    """Sliding-window limiter."""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self.calls: deque[float] = deque()
        self.lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self.lock:
            while True:
                now = time.monotonic()
                while self.calls and now - self.calls[0] >= self.window:
                    self.calls.popleft()
                if len(self.calls) < self.limit:
                    self.calls.append(now)
                    return
                await asyncio.sleep(self.window - (now - self.calls[0]) + 0.01)


@dataclass
class Market:
    symbol: str
    base: str
    quote: str
    price: float
    volume_24h: float
    amount_precision: int
    price_precision: int
    min_notional: float = 1.0
    market_orders: bool = False
    created_at: str = ""
    categories: list = field(default_factory=list)
    flags: list = field(default_factory=list)


@dataclass
class Book:
    bids: list[tuple[float, float]]
    asks: list[tuple[float, float]]
    ts: float = field(default_factory=time.time)

    @property
    def bid(self) -> float:
        return self.bids[0][0] if self.bids else 0.0

    @property
    def ask(self) -> float:
        return self.asks[0][0] if self.asks else 0.0

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2 if self.bid and self.ask else 0.0

    @property
    def spread(self) -> float:
        return (self.ask - self.bid) / self.mid if self.mid else float("inf")

    def fill_price(self, side: str, qty: float) -> float | None:
        """Average price to fill qty immediately, or None if the book is too thin."""
        levels = self.asks if side == "BUY" else self.bids
        left, cost = qty, 0.0
        for price, size in levels:
            take = min(left, size)
            cost += take * price
            left -= take
            if left <= qty * 1e-9:
                return cost / qty
        return None


def parse_levels(levels, reverse: bool) -> list[tuple[float, float]]:
    out = [(_f(x.get("price")), _f(x.get("quantity"))) for x in levels or []]
    return sorted((x for x in out if x[0] > 0 and x[1] > 0), reverse=reverse)


@dataclass
class Order:
    client_id: str
    symbol: str
    side: str
    type: str
    status: str
    active: bool
    price: float
    qty: float
    filled_qty: float = 0.0
    filled_quote: float = 0.0
    fee_base: float = 0.0
    fee_quote: float = 0.0
    stop_price: float = 0.0

    @property
    def avg_price(self) -> float:
        return self.filled_quote / self.filled_qty if self.filled_qty else 0.0

    @classmethod
    def from_api(cls, d: dict) -> "Order":
        symbol = d.get("symbol", "")
        side = d.get("side", "")
        filled = _f(d.get("executedQty"))
        quote = _f(d.get("executedSum"))
        fee_base = fee_quote = 0.0
        fills = d.get("fills") or []
        for fill in fills:
            fee, asset = _f(fill.get("fee")), fill.get("feeAsset", "")
            if asset and symbol == asset + "USDT":
                fee_base += fee
            elif asset == "USDT":
                fee_quote += fee
            elif fee:
                # Unknown fee asset: account for it the usual way.
                if side == "BUY":
                    fee_base += fee
                else:
                    fee_quote += fee
        if not fills and _f(d.get("fee")):
            if side == "BUY":
                fee_base = _f(d.get("fee"))
            else:
                fee_quote = _f(d.get("fee"))
        return cls(
            client_id=d.get("clientOrderId", ""), symbol=symbol, side=side, type=d.get("type", ""),
            status=d.get("status", ""), active=bool(d.get("active")), price=_f(d.get("price")),
            qty=_f(d.get("origQty")), filled_qty=filled, filled_quote=quote,
            fee_base=fee_base, fee_quote=fee_quote, stop_price=_f(d.get("stopPrice")),
        )


def parse_candles(d: dict) -> list[tuple[int, float, float, float, float, float]]:
    if d.get("s") != "ok":
        return []
    return [(int(t), _f(o), _f(h), _f(l), _f(c), _f(v))
            for t, o, h, l, c, v in zip(d["t"], d["o"], d["h"], d["l"], d["c"], d["v"])]


def _order_list(result) -> list[dict]:
    if isinstance(result, list):
        return result
    if isinstance(result, dict):
        return [o for v in result.values() if isinstance(v, list) for o in v]
    return []


class WallexClient:
    def __init__(self, api_key: str = "", base_url: str = BASE_URL, transport=None, retries: int = 3,
                 share_limits: "WallexClient | None" = None):
        self.api_key = api_key
        self.retries = retries
        self.http = httpx.AsyncClient(base_url=base_url, timeout=20, transport=transport,
                                      headers={"Content-Type": "application/json", "User-Agent": "trading-bot/1.0"})
        self.limiter = RateLimiter(300, 60)
        self.order_limiter = RateLimiter(15, 10)  # exchange limit is 20 per 10s
        if share_limits:
            self.limiter, self.order_limiter = share_limits.limiter, share_limits.order_limiter

    async def close(self) -> None:
        await self.http.aclose()

    async def _request(self, method: str, path: str, *, auth=False, params=None, json=None, retry=True) -> dict:
        headers = {}
        if auth:
            if not self.api_key:
                raise WallexError("API key is not configured", 401)
            headers["x-api-key"] = self.api_key
        attempts = self.retries if retry else 1
        last: Exception | None = None
        for attempt in range(attempts):
            if attempt:
                await asyncio.sleep(1.5 * 2 ** (attempt - 1))
            await self.limiter.acquire()
            try:
                r = await self.http.request(method, path, params=params, json=json, headers=headers)
            except httpx.HTTPError as e:
                last = WallexError(f"{method} {path}: {type(e).__name__}")
                continue
            try:
                body = r.json()
            except ValueError:
                body = {}
            if r.status_code == 429 or r.status_code >= 500:
                last = WallexError(f"{method} {path}: HTTP {r.status_code}", r.status_code, body)
                continue
            if r.status_code >= 400 or (isinstance(body, dict) and body.get("success") is False):
                msg = body.get("message", "") if isinstance(body, dict) else ""
                detail = body.get("result") if isinstance(body, dict) else ""
                cls = OrderNotFound if r.status_code == 404 else WallexError
                raise cls(f"{method} {path}: HTTP {r.status_code} {msg} {detail or ''}".strip(), r.status_code, body)
            return body
        raise last

    # ---------- public ----------
    async def markets(self) -> dict[str, Market]:
        data = (await self._request("GET", "/hector/web/v1/markets"))["result"]["markets"]
        try:
            limits = (await self._request("GET", "/v1/markets"))["result"]["symbols"]
        except (WallexError, KeyError):
            limits = {}
        out = {}
        for m in data:
            if not m.get("is_spot"):
                continue
            lim = limits.get(m["symbol"], {})
            out[m["symbol"]] = Market(
                symbol=m["symbol"], base=m["base_asset"], quote=m["quote_asset"], price=_f(m.get("price")),
                volume_24h=_f(m.get("quote_volume_24h")), amount_precision=int(m.get("amount_precision") or 0),
                price_precision=int(m.get("price_precision") or 0), min_notional=_f(lim.get("minNotional"), 1.0),
                market_orders=bool(m.get("is_market_type_enable")), created_at=m.get("created_at") or "",
                categories=m.get("categories") or [], flags=m.get("flags") or [],
            )
        return out

    async def book(self, symbol: str) -> Book:
        r = (await self._request("GET", "/v1/depth", params={"symbol": symbol}))["result"]
        return Book(parse_levels(r.get("bid"), True), parse_levels(r.get("ask"), False))

    async def candles(self, symbol: str, resolution: str, start: int, end: int):
        d = await self._request("GET", "/v1/udf/history",
                                params={"symbol": symbol, "resolution": resolution, "from": start, "to": end})
        if d.get("s") not in ("ok", "no_data"):
            raise WallexError(f"candles {symbol}: {d.get('s')} {d.get('errmsg', '')}")
        return parse_candles(d)

    # ---------- private ----------
    async def balances(self) -> dict[str, tuple[float, float]]:
        """asset -> (total, locked)"""
        r = (await self._request("GET", "/v1/account/balances", auth=True))["result"]["balances"]
        return {k: (_f(v.get("value")), _f(v.get("locked"))) for k, v in r.items()}

    async def account_id(self) -> str:
        """Stable identifier of the Wallex account. The rest of the profile is discarded."""
        r = (await self._request("GET", "/v1/account/profile", auth=True)).get("result") or {}
        return str(r.get("tracking_id") or "")

    async def fees(self) -> dict[str, tuple[float, float]]:
        r = (await self._request("GET", "/v1/account/fee", auth=True))["result"]
        return {k: (_f(v.get("makerFeeRate")), _f(v.get("takerFeeRate")))
                for k, v in r.items() if isinstance(v, dict)}

    async def open_orders(self, symbol: str | None = None) -> list[Order]:
        out, page = [], 1
        while True:
            params = {"page": page, "per_page": 100}
            if symbol:
                params["symbol"] = symbol
            d = await self._request("GET", "/v1/account/openOrders", auth=True, params=params)
            batch = _order_list(d.get("result"))
            out += [Order.from_api(o) for o in batch]
            info = d.get("result_info") or {}
            if not batch or not (info.get("has_more_pages") or _f(info.get("count")) > len(out)) or page > 20:
                return out
            page += 1

    async def get_order(self, client_id: str) -> Order:
        d = await self._request("GET", f"/v1/account/orders/{client_id}", auth=True)
        return Order.from_api(d["result"])

    async def cancel_order(self, client_id: str) -> None:
        try:
            await self._request("DELETE", f"/v1/account/orders/{client_id}", auth=True)
        except WallexError as e:
            if e.status not in (404, 405):
                raise
            # Older documented form.
            await self._request("DELETE", "/v1/account/orders", auth=True, params={"clientOrderId": client_id},
                                json={"clientOrderId": client_id})

    async def place_order(self, client_id: str, symbol: str, side: str, type_: str, qty: str, price: str,
                          stop_price: str | None = None) -> Order:
        """Place an order once. On an unclear failure, look the order up by client_id."""
        if not CLIENT_ID_RE.match(client_id):
            raise ValueError(f"invalid client_id {client_id}")
        body = {"client_id": client_id, "symbol": symbol, "side": side, "type": type_, "quantity": qty}
        if price:
            body["price"] = price
        if type_ in ("STOP_LIMIT", "STOP_MARKET"):
            if not stop_price:
                raise ValueError("stop_price is required")
            body["stop_Price"] = stop_price
        await self.order_limiter.acquire()
        try:
            d = await self._request("POST", "/v1/account/orders", auth=True, json=body, retry=False)
            return Order.from_api(d["result"])
        except (KeyError, TypeError, AttributeError) as e:
            raise UnknownOrderState(f"order {client_id}: unreadable response") from e
        except WallexError as e:
            if e.status and e.status < 500 and e.status != 429:
                raise
            for delay in (1, 3, 6):
                await asyncio.sleep(delay)
                try:
                    return await self.get_order(client_id)
                except OrderNotFound:
                    continue
                except WallexError:
                    continue
            raise UnknownOrderState(f"order {client_id} state unknown: {e}") from e
