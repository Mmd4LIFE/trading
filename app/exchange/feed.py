"""Live order books from the Wallex Centrifugo websocket, with REST fallback."""
from __future__ import annotations

import asyncio
import json
import logging
import time

import websockets

from app.exchange.client import Book, WallexClient, WallexError, parse_levels

log = logging.getLogger(__name__)
WS_URL = "wss://api.wallex.ir/connection/websocket"


class MarketFeed:
    def __init__(self, client: WallexClient, symbols, max_age: float = 60, url: str = WS_URL):
        self.client, self.symbols, self.max_age, self.url = client, list(symbols), max_age, url
        self.books: dict[str, Book] = {}
        self.side_ts: dict[tuple[str, str], float] = {}
        self.connected = False

    async def refresh(self, symbol: str) -> Book:
        book = await self.client.book(symbol)
        self.books[symbol] = book
        self.side_ts[(symbol, "bid")] = self.side_ts[(symbol, "ask")] = book.ts
        return book

    async def get(self, symbol: str, max_age: float | None = None) -> Book:
        """Return a book no older than max_age, reloading over REST when needed."""
        book = self.books.get(symbol)
        if book and time.time() - book.ts <= (self.max_age if max_age is None else max_age):
            return book
        return await self.refresh(symbol)

    def handle(self, raw: str) -> bool:
        """Apply one frame. Returns True when a pong is due."""
        pong = False
        for line in raw.splitlines():
            if not line.strip():
                continue
            msg = json.loads(line)
            if msg == {}:
                pong = True
                continue
            if "error" in msg:
                log.warning("websocket error: %s", msg["error"])
            push = msg.get("push") or {}
            channel, data = push.get("channel", ""), (push.get("pub") or {}).get("data")
            if not channel.startswith("orderbook:") or data is None:
                continue
            symbol, _, kind = channel.split(":", 1)[1].partition("@")
            if isinstance(data, dict):
                data = data.get("message")
            if not isinstance(data, list) or symbol not in self.books:
                continue
            side = "bid" if kind == "buyDepth" else "ask"
            levels = parse_levels(data, side == "bid")
            if not levels:
                continue
            old, now = self.books[symbol], time.time()
            self.side_ts[(symbol, side)] = now
            ts = min(self.side_ts[(symbol, "bid")], self.side_ts[(symbol, "ask")])
            self.books[symbol] = Book(levels if side == "bid" else old.bids,
                                      levels if side == "ask" else old.asks, ts)
        return pong

    async def run(self) -> None:
        delay = 1
        while True:
            try:
                async with websockets.connect(self.url, open_timeout=15, max_size=2 ** 22) as ws:
                    await ws.send(json.dumps({"id": 1, "connect": {}}))
                    i = 2
                    for s in self.symbols:
                        for kind in ("buyDepth", "sellDepth"):
                            await ws.send(json.dumps({"id": i, "subscribe": {"channel": f"orderbook:{s}@{kind}"}}))
                            i += 1
                    # Messages sent while disconnected are lost, so reload.
                    for s in self.symbols:
                        await self.refresh(s)
                    self.connected, delay = True, 1
                    while True:
                        if self.handle(await asyncio.wait_for(ws.recv(), 70)):
                            await ws.send("{}")
            except asyncio.CancelledError:
                raise
            except (OSError, asyncio.TimeoutError, websockets.WebSocketException, WallexError, ValueError) as e:
                log.warning("websocket disconnected: %r", e)
            finally:
                self.connected = False
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
