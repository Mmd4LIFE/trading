"""SQLite persistence for the engine's ledger, orders, trades and events."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS holdings(symbol TEXT PRIMARY KEY, qty REAL, cost REAL, opened_at REAL,
    stop REAL DEFAULT 0, stop_order TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS orders(client_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, type TEXT, purpose TEXT,
    qty REAL, price REAL, stop_price REAL, status TEXT, active INTEGER, reason TEXT, created_at REAL,
    updated_at REAL, filled_qty REAL DEFAULT 0, filled_quote REAL DEFAULT 0, fee_base REAL DEFAULT 0,
    fee_quote REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY, ts REAL, client_id TEXT, symbol TEXT, side TEXT,
    qty REAL, price REAL, value REAL, fee REAL, pnl REAL, reason TEXT);
CREATE TABLE IF NOT EXISTS equity(ts REAL PRIMARY KEY, equity REAL, invested REAL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, level TEXT, kind TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS paper_orders(client_id TEXT PRIMARY KEY, data TEXT);
"""


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self._depth = 0

    def close(self):
        self.db.close()

    @contextmanager
    def tx(self):
        if self._depth:
            yield
            return
        self.db.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        finally:
            self._depth = 0

    def q(self, sql, *args) -> list[dict]:
        return [dict(r) for r in self.db.execute(sql, args)]

    def x(self, sql, *args):
        return self.db.execute(sql, args)

    def get(self, key, default=None):
        r = self.db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set(self, key, value):
        self.x("INSERT OR REPLACE INTO kv VALUES(?,?)", key, json.dumps(value))

    # holdings
    def holdings(self) -> dict[str, dict]:
        return {r["symbol"]: r for r in self.q("SELECT * FROM holdings")}

    def holding(self, symbol) -> dict | None:
        return self.holdings().get(symbol)

    def put_holding(self, h: dict):
        self.db.execute("INSERT OR REPLACE INTO holdings VALUES(:symbol,:qty,:cost,:opened_at,:stop,:stop_order)", h)

    def drop_holding(self, symbol):
        self.x("DELETE FROM holdings WHERE symbol=?", symbol)

    # orders
    def add_order(self, **o):
        now = time.time()
        row = {"stop_price": 0.0, "status": "PENDING", "active": 1, "created_at": now, "updated_at": now, **o}
        cols = ",".join(row)
        self.x(f"INSERT INTO orders({cols}) VALUES({','.join('?' * len(row))})", *row.values())

    def order(self, cid) -> dict | None:
        r = self.q("SELECT * FROM orders WHERE client_id=?", cid)
        return r[0] if r else None

    def update_order(self, cid, **f):
        f["updated_at"] = time.time()
        self.x(f"UPDATE orders SET {','.join(k + '=?' for k in f)} WHERE client_id=?", *f.values(), cid)

    def active_orders(self, symbol=None) -> list[dict]:
        if symbol:
            return self.q("SELECT * FROM orders WHERE active=1 AND symbol=? ORDER BY created_at", symbol)
        return self.q("SELECT * FROM orders WHERE active=1 ORDER BY created_at")

    # history
    def add_trade(self, **t):
        prev = self.q("SELECT * FROM trades WHERE client_id=?", t["client_id"])
        if prev:  # merge partial fills of one order
            p = prev[0]
            qty, value = p["qty"] + t["qty"], p["value"] + t["value"]
            pnl = None if t["pnl"] is None else (p["pnl"] or 0) + t["pnl"]
            self.x("UPDATE trades SET qty=?, value=?, price=?, fee=?, pnl=? WHERE id=?",
                   qty, value, value / qty, p["fee"] + t["fee"], pnl, p["id"])
            return
        self.x(f"INSERT INTO trades({','.join(t)}) VALUES({','.join('?' * len(t))})", *t.values())

    def trades(self, limit=50, offset=0):
        return self.q("SELECT * FROM trades ORDER BY id DESC LIMIT ? OFFSET ?", limit, offset)

    def add_equity(self, ts, equity, invested):
        self.x("INSERT OR REPLACE INTO equity VALUES(?,?,?)", ts, equity, invested)

    def equity(self, since=0.0, points=300):
        rows = self.q("SELECT ts, equity FROM equity WHERE ts>=? ORDER BY ts", since)
        step = max(1, len(rows) // points)
        out = rows[::step]
        if rows and out[-1] is not rows[-1]:
            out.append(rows[-1])
        return [[r["ts"], r["equity"]] for r in out]

    def flows(self) -> list[list[float]]:
        """Budget changes after the ledger started, as [ts, delta]."""
        recorded = self.get("flows")
        if recorded is not None:
            return recorded
        out = []
        for ev in self.q("SELECT ts, message FROM events WHERE kind='budget' ORDER BY id"):
            if m := re.search(r"from ([\d.e+-]+) to ([\d.e+-]+) USDT", ev["message"]):
                out.append([ev["ts"], float(m[2]) - float(m[1])])
        return out

    def add_event(self, level, kind, message):
        self.x("INSERT INTO events(ts,level,kind,message) VALUES(?,?,?,?)", time.time(), level, kind, message)

    def events(self, limit=30):
        return self.q("SELECT * FROM events ORDER BY id DESC LIMIT ?", limit)
