"""Runs one trading engine per approved user."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date

from app.accounts import AccountError, Accounts
from app.engine.broker import LiveBroker, PaperBroker
from app.engine.engine import Engine, has_exposure
from app.engine.store import Store
from app.exchange.client import WallexClient, WallexError
from app.exchange.shared import SharedMarket, UserClient
from app.strategies import catalog, ensemble

log = logging.getLogger(__name__)
KEY_RE = re.compile(r"^[\x21-\x7e]{16,300}$")
MIN_BUDGET = 10.0
MAX_PAPER_BUDGET = 100000.0


def load_report(path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def strategy_qualified(path, name: str = ensemble.NAME) -> bool:
    return catalog.qualified(load_report(path), name)


@dataclass
class Runner:
    engines: dict[int, Engine]
    tasks: list[asyncio.Task]
    client: WallexClient | None
    lock: asyncio.Lock


class Manager:
    def __init__(self, settings, accounts: Accounts, shared: SharedMarket, feed, notify=None,
                 client_factory=None, autostart=True):
        self.s, self.accounts, self.shared, self.feed = settings, accounts, shared, feed
        self.notify = notify  # async (uid, mode, level, message)
        self.client_factory = client_factory or (
            lambda key: WallexClient(key, share_limits=shared.client))
        self.autostart = autostart
        self.runners: dict[int, Runner] = {}
        self.locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    def engine(self, uid, wallet_id: int | None = None) -> Engine | None:
        r = self.runners.get(uid)
        if not r or not r.engines:
            return None
        if wallet_id is None:
            return next(iter(r.engines.values()))
        return r.engines.get(wallet_id)

    def engines(self, uid) -> list[Engine]:
        r = self.runners.get(uid)
        return list(r.engines.values()) if r else []

    async def send(self, uid, mode, level, message):
        if self.notify:
            await self.notify(uid, mode, level, message)

    # ---------- lifecycle ----------
    def migrate(self, uid):
        u = self.accounts.get(uid)
        if not u or not u["mode"] or self.accounts.wallets(uid):
            return
        wallet = self.accounts.add_wallet(uid, "Main", ensemble.NAME, u["budget"] or MIN_BUDGET)
        for mode in ("paper", "live"):
            old, new = self.s.user_db(uid, mode), self.s.wallet_db(uid, wallet["id"], mode)
            if old.exists() and not new.exists():
                new.parent.mkdir(parents=True, exist_ok=True)
                old.rename(new)
                for suffix in ("-wal", "-shm"):
                    src = old.with_name(old.name + suffix)
                    if src.exists():
                        src.rename(new.with_name(new.name + suffix))

    async def start_all(self):
        for u in self.accounts.all():
            if u["access"] == "approved" and u["mode"] and u["key_enc"]:
                try:
                    self.migrate(u["id"])
                    await self._start(u["id"])
                except Exception:
                    log.exception("could not start engine for user %s", u["id"])

    async def stop_all(self):
        await asyncio.gather(*(self._stop(uid) for uid in list(self.runners)))

    async def _start(self, uid):
        self.migrate(uid)
        u = self.accounts.get(uid)
        mode = u["mode"]
        wallets = self.accounts.wallets(uid)
        if not mode or not wallets:
            return
        if mode == "live" and not self.s.live_approved:
            log.warning("live trading is disabled on this server; skipping user %s", uid)
            return
        client = self.client_factory(self.accounts.load_key(uid)) if mode == "live" else None
        lock = asyncio.Lock()
        engines, tasks = {}, []
        try:
            for w in wallets:
                s = replace(self.s, mode=mode, budget=w["budget"], api_key="",
                            api_key_expires=date.fromisoformat(u["key_expires"]) if u["key_expires"] else None)
                store = Store(self.s.wallet_db(uid, w["id"], mode))
                broker = LiveBroker(client) if client else PaperBroker(store, self.feed, s.taker_fee)
                engine = Engine(s, store, UserClient(self.shared, client), self.feed, broker,
                                lambda level, msg: self.send(uid, mode, level, msg),
                                strategy=w["strategy"], label=w["name"], lock=lock,
                                peers=lambda uid=uid: self.engines(uid))
                engines[w["id"]] = engine
                tasks.append(asyncio.create_task(engine.run() if self.autostart else asyncio.sleep(0)))
        except Exception:
            for engine in engines.values():
                engine.store.close()
            if client:
                await client.close()
            raise
        self.runners[uid] = Runner(engines, tasks, client, lock)

    async def _stop(self, uid):
        r = self.runners.pop(uid, None)
        if not r:
            return
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(r.lock.acquire(), 30)  # let an in-flight trade finish
        for engine in r.engines.values():
            engine.markets = {}  # queued control requests are refused from here on
        for task in r.tasks:
            task.cancel()
        for task in r.tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if r.client:
            await r.client.close()
        for engine in r.engines.values():
            engine.store.close()

    def _wallet_exposed(self, uid, wallet_id) -> bool:
        e = self.engine(uid, wallet_id)
        if e and e.s.mode == "live":
            return has_exposure(e.store, e)
        path = self.s.wallet_db(uid, wallet_id, "live")
        if not path.exists():
            return False
        store = Store(path)
        try:
            return has_exposure(store)
        finally:
            store.close()

    def _live_exposed(self, uid) -> bool:
        self.migrate(uid)
        if any(e.s.mode == "live" and has_exposure(e.store, e) for e in self.engines(uid)):
            return True
        return any(self._wallet_exposed(uid, w["id"]) for w in self.accounts.wallets(uid))

    def _reset_path(self, path, mode):
        if mode == "live" and path.exists():  # keep past live history on disk
            Store(path).close()
            path.rename(path.with_name(f"live-{time.time_ns()}.bak"))
        for suffix in ("", "-wal", "-shm"):
            path.with_name(path.name + suffix).unlink(missing_ok=True)

    def _reset_ledger(self, uid, mode, wallet_id: int | None = None):
        wallets = self.accounts.wallets(uid)
        ids = [wallet_id] if wallet_id else [w["id"] for w in wallets]
        for wid in ids:
            self._reset_path(self.s.wallet_db(uid, wid, mode), mode)
        if not wallets:
            self._reset_path(self.s.user_db(uid, mode), mode)

    # ---------- keys ----------
    async def _inspect(self, key: str) -> tuple[str, float]:
        client = self.client_factory(key)
        try:
            try:
                total, locked = (await client.balances()).get("USDT", (0.0, 0.0))
            except WallexError as e:
                if 200 <= e.status < 500 and e.status != 429:
                    raise AccountError("Wallex rejected this API key. Check that it is valid and allows "
                                       "this server's IP address.") from e
                raise AccountError("Could not reach Wallex. Try again in a moment.") from e
            try:
                account = await client.account_id()
            except WallexError as e:
                if not (200 <= e.status < 500 and e.status != 429):
                    raise AccountError("Could not reach Wallex. Try again in a moment.") from e
                account = ""
            return account, max(total - locked, 0.0)
        finally:
            await client.close()

    async def available(self, uid) -> float:
        return (await self._inspect(self.accounts.load_key(uid)))[1]

    async def connect(self, uid, key: str, expires: str = ""):
        key = key.strip()
        if not KEY_RE.match(key):
            raise AccountError("That doesn't look like a Wallex API key")
        if expires:
            try:
                if date.fromisoformat(expires) <= date.today():
                    raise AccountError("The expiry date must be in the future")
            except ValueError as e:
                raise AccountError("Invalid expiry date") from e
        async with self.locks[uid]:
            account, _ = await self._inspect(key)
            u = self.accounts.get(uid)
            if not u or u["access"] != "approved":
                raise AccountError("Access denied")
            new = self.accounts.account_hash(key, account)
            changed = bool(u["ledger_account"]) and u["ledger_account"] != new
            if changed:
                self.accounts.check_key(uid, key, account)
                await self._guarded_stop(uid, "This key belongs to a different Wallex account. Close the open "
                                              "live positions with the current key first.")
            self.accounts.save_key(uid, key, account, expires)
            if changed:
                self._reset_ledger(uid, "live")
                self.accounts.update(uid, ledger_account=None)
                if u["mode"] == "live":
                    self.accounts.update(uid, mode="", budget=0)
            if self.accounts.get(uid)["mode"]:
                await self._stop(uid)
                await self._start(uid)

    def can_abandon(self, uid) -> bool:
        """A frozen ledger disagrees with Wallex and may be impossible to close through the bot."""
        return any(e.s.mode == "live" and e.store.get("frozen") for e in self.engines(uid))

    async def disconnect(self, uid, force=False):
        async with self.locks[uid]:
            if force and self.can_abandon(uid):
                await self._stop(uid)
            else:
                await self._guarded_stop(uid, "Close your live positions with Emergency stop before disconnecting.")
            self._reset_ledger(uid, "live")
            self.accounts.update(uid, ledger_account=None)
            self.accounts.drop_key(uid)

    async def _guarded_stop(self, uid, message):
        engines = self.engines(uid)
        if engines and engines[0].s.mode == "live":
            async with engines[0].lock:
                if any(has_exposure(e.store, e) for e in engines):
                    raise AccountError(message)
                await self._stop_locked(uid)
            return
        if self._live_exposed(uid):
            raise AccountError(message)
        await self._stop(uid)

    async def _stop_locked(self, uid):
        r = self.runners.pop(uid)
        for engine in r.engines.values():
            engine.markets = {}
        for task in r.tasks:
            task.cancel()
        for task in r.tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if r.client:
            await r.client.close()
        for engine in r.engines.values():
            engine.store.close()

    # ---------- trading ----------
    async def configure(self, uid, mode: str, budget: float, confirm_live: bool = False):
        async with self.locks[uid]:
            u = self.accounts.get(uid)
            if not u or u["access"] != "approved":
                raise AccountError("Access denied")
            if not u["key_enc"]:
                raise AccountError("Connect a Wallex API key first")
            if mode not in ("paper", "live"):
                raise AccountError("Unknown mode")
            limit = self.s.live_max_budget if mode == "live" else MAX_PAPER_BUDGET
            if not MIN_BUDGET <= budget <= limit:
                raise AccountError(f"Budget must be between {MIN_BUDGET:g} and {limit:g} USDT")
            self.migrate(uid)
            wallets = self.accounts.wallets(uid)
            if len(wallets) > 1 and abs(self.accounts.allocated(uid) - budget) > 1e-6:
                raise AccountError("Change each trading wallet's allocation separately")
            if mode == "live":
                if not self.s.live_approved:
                    raise AccountError("Live trading is disabled on this server")
                if not confirm_live:
                    raise AccountError("Confirm that you want to trade with real money")
                fresh = u["mode"] != "live" and not self._live_exposed(uid)
                if fresh and not strategy_qualified(self.s.research_path):
                    raise AccountError("The strategy has not passed its backtest")
                needed = budget
                if not fresh and wallets:
                    needed = 0.0
                    for w in wallets:
                        target = budget if len(wallets) == 1 else w["budget"]
                        path = self.s.wallet_db(uid, w["id"], "live")
                        part = target
                        if path.exists():
                            store = Store(path)
                            part = store.get("cash", 0) + target - store.get("budget", 0)
                            store.close()
                        if part < 0:
                            raise AccountError("That budget is below the amount currently invested")
                        needed += part
                free = await self.available(uid)
                if free + 0.01 < needed:
                    raise AccountError(f"Your Wallex account has {free:.2f} USDT available; {needed:.2f} is needed")
            if mode == "paper":
                e = self.engine(uid)
                if u["mode"] == "paper" and e and len(wallets) < 2 and e.cash + budget - e.store.get("budget") < 0:
                    raise AccountError("That budget is below the amount currently invested")
                await self._guarded_stop(uid, "Close your live positions with Emergency stop before switching to paper.")
                if u["mode"] != "paper":
                    self._reset_ledger(uid, "paper")
            else:
                await self._stop(uid)
                if fresh:
                    self._reset_ledger(uid, "live")
                self.accounts.update(uid, ledger_account=u["account_hash"])
            if not wallets:
                self.accounts.add_wallet(uid, "Main", ensemble.NAME, budget)
            elif len(wallets) == 1:
                self.accounts.update_wallet(uid, wallets[0]["id"], budget=budget)
            self.accounts.update(uid, mode=mode)
            try:
                await self._start(uid)
            except ValueError as err:
                if len(wallets) == 1:
                    self.accounts.update_wallet(uid, wallets[0]["id"], budget=wallets[0]["budget"])
                self.accounts.update(uid, mode=u["mode"], budget=u["budget"])
                if u["mode"]:
                    await self._start(uid)
                raise AccountError(str(err)) from err

    async def decide(self, uid, approve: bool) -> dict:
        async with self.locks[uid]:
            u = self.accounts.decide(uid, "approved" if approve else "rejected")
            if approve:
                if u["mode"] and u["key_enc"] and uid not in self.runners:
                    await self._start(uid)
                await self.send(uid, "", "info", "Your access was approved. Open the app to connect your Wallex API key.")
            else:
                exposed = self._live_exposed(uid)
                await self._stop(uid)
                await self.send(uid, "", "warn", "Your access to this bot was removed." + (
                    " The bot stopped managing your open positions. Check them on Wallex." if exposed else ""))
            return u

    def _check_strategy(self, strategy: str):
        if strategy not in catalog.STRATEGIES:
            raise AccountError("Unknown strategy")
        if not strategy_qualified(self.s.research_path, strategy):
            raise AccountError("That strategy has not passed its backtest")

    def _wallet_cash(self, uid, wallet_id, mode) -> float:
        e = self.engine(uid, wallet_id)
        if e:
            return e.cash
        path = self.s.wallet_db(uid, wallet_id, mode)
        if not path.exists():
            w = self.accounts.wallet(uid, wallet_id)
            return float(w["budget"]) if w else 0.0
        store = Store(path)
        try:
            return float(store.get("cash", 0))
        finally:
            store.close()

    def _reserved_cash(self, uid, mode, skip=0) -> float:
        return sum(self._wallet_cash(uid, w["id"], mode) for w in self.accounts.wallets(uid) if w["id"] != skip)

    async def _budget_room(self, uid, mode, budget, skip=0):
        limit = self.s.live_max_budget if mode == "live" else MAX_PAPER_BUDGET
        if not MIN_BUDGET <= budget <= limit:
            raise AccountError(f"Each wallet budget must be between {MIN_BUDGET:g} and {limit:g} USDT")
        total = self.accounts.allocated(uid, skip) + budget
        if total > limit + 1e-9:
            raise AccountError(f"Wallet budgets together cannot exceed {limit:g} USDT")
        if mode == "live":
            free = await self.available(uid)
            reserved = self._reserved_cash(uid, mode, skip)
            if skip:
                old = self.accounts.wallet(uid, skip)
                reserved += self._wallet_cash(uid, skip, mode) + budget - old["budget"]
            else:
                reserved += budget
            if free + 0.01 < reserved:
                raise AccountError(f"Your Wallex account has {free:.2f} USDT available; {reserved:.2f} is needed")

    async def wallet_view(self, uid) -> dict:
        client = self.client_factory(self.accounts.load_key(uid))
        try:
            balances = await client.balances()
            markets = await self.shared.markets()
        except WallexError as e:
            raise AccountError("Could not read your Wallex balances. Try again in a moment.") from e
        finally:
            await client.close()
        rate = await self.shared.usdt_tmn()
        coins = []
        for asset, (total, locked) in sorted(balances.items()):
            if total <= 0 and locked <= 0:
                continue
            price = 1.0 if asset == "USDT" else 0.0
            sym = asset + "USDT"
            if asset != "USDT":
                book = self.feed.books.get(sym)
                price = book.mid if book and book.mid else (markets[sym].price if sym in markets else 0.0)
                if not price and rate:  # toman itself, or a coin traded only against toman
                    tmn = markets.get(asset + "TMN")
                    price = (1.0 if asset == "TMN" else tmn.price if tmn else 0.0) / rate
            coins.append({"asset": asset, "total": total, "locked": locked, "free": max(total - locked, 0.0),
                          "price": price, "value": total * price})
        coins.sort(key=lambda c: (c["asset"] != "USDT", -c["value"]))
        u = self.accounts.get(uid)
        allocated = self.accounts.allocated(uid)
        free_usdt = next((c["free"] for c in coins if c["asset"] == "USDT"), 0.0)
        unallocated, limit, capped = None, None, False
        if u["mode"]:
            limit = self.s.live_max_budget if u["mode"] == "live" else MAX_PAPER_BUDGET
            room = max(limit - allocated, 0.0)
            if u["mode"] == "live":
                spare = max(free_usdt - self._reserved_cash(uid, u["mode"]), 0.0)
                unallocated = min(room, spare)
                capped = spare - room >= 0.01
            else:
                unallocated = room
        return {"coins": coins, "total": sum(c["value"] for c in coins), "allocated": allocated,
                "unallocated": unallocated, "limit": limit, "capped": capped,
                "wallets": self.wallet_summaries(uid), "usdt_tmn": rate}

    def wallet_summaries(self, uid) -> list[dict]:
        out = []
        for w in self.accounts.wallets(uid):
            e = self.engine(uid, w["id"])
            item = {**w, "title": catalog.STRATEGIES.get(w["strategy"], {}).get("title", w["strategy"]),
                    "running": e is not None}
            if e:
                item.update(equity=e.equity(), cash=e.cash, invested=e.invested(), status=e.status)
            out.append(item)
        return out

    async def add_wallet(self, uid, name: str, strategy: str, budget: float):
        async with self.locks[uid]:
            u = self.accounts.get(uid)
            if not u or not u["mode"] or not u["key_enc"]:
                raise AccountError("Set up trading before creating another wallet")
            self._check_strategy(strategy)
            await self._budget_room(uid, u["mode"], budget)
            self.accounts.add_wallet(uid, name, strategy, budget)
            await self._stop(uid)
            await self._start(uid)

    async def resize_wallet(self, uid, wallet_id: int, budget: float):
        async with self.locks[uid]:
            u = self.accounts.get(uid)
            w = self.accounts.wallet(uid, wallet_id)
            if not u or not w:
                raise AccountError("Unknown trading wallet")
            await self._budget_room(uid, u["mode"], budget, skip=wallet_id)
            e = self.engine(uid, wallet_id)
            if e and e.cash + budget - e.store.get("budget", 0) < 0:
                raise AccountError("That budget is below the amount currently invested")
            await self._stop(uid)
            self.accounts.update_wallet(uid, wallet_id, budget=budget)
            try:
                await self._start(uid)
            except ValueError as err:
                self.accounts.update_wallet(uid, wallet_id, budget=w["budget"])
                await self._start(uid)
                raise AccountError(str(err)) from err

    async def remove_wallet(self, uid, wallet_id: int):
        async with self.locks[uid]:
            u = self.accounts.get(uid)
            if not self.accounts.wallet(uid, wallet_id):
                raise AccountError("Unknown trading wallet")
            if len(self.accounts.wallets(uid)) < 2:
                raise AccountError("Keep at least one trading wallet")
            if u["mode"] == "live" and self._wallet_exposed(uid, wallet_id):
                raise AccountError("Close this wallet's live positions before removing it")
            await self._stop(uid)
            if u["mode"] == "live" and self._wallet_exposed(uid, wallet_id):
                await self._start(uid)
                raise AccountError("Close this wallet's live positions before removing it")
            self._reset_ledger(uid, u["mode"], wallet_id)
            self.accounts.drop_wallet(uid, wallet_id)
            await self._start(uid)
