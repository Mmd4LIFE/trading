import json
import time
from datetime import datetime
from urllib.parse import urlencode

import httpx
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet

from app.accounts import Accounts
from app.api.auth import _sign
from app.api.server import create_app
from app.config import Settings
from app.engine.broker import PaperBroker
from app.engine.store import Store
from app.exchange.client import WallexError
from app.exchange.shared import SharedMarket
from app.manager import Manager
from tests.conftest import FakeMarket

pytestmark = pytest.mark.asyncio
TOKEN = "123456:TEST"
KEY_A, KEY_A2, KEY_B = "1000|aaaaaaaaaaaaaaaa", "1001|aaaaaaaaaaaaaaa2", "2000|bbbbbbbbbbbbbbbb"


def init_data(uid=42, age=0, token=TOKEN):
    f = {"auth_date": str(int(time.time()) - age), "user": json.dumps({"id": uid, "first_name": f"U{uid}"}),
         "query_id": "q"}
    return "tma " + urlencode({**f, "hash": _sign(f, token)})


def as_user(uid):
    return {"Authorization": init_data(uid)}


class FakeWallex:
    accounts = {KEY_A: ("A", 150.0), KEY_A2: ("A", 150.0), KEY_B: ("B", 60.0)}

    def __init__(self, key):
        self.key = key

    async def balances(self):
        if self.key not in self.accounts:
            raise WallexError("nope", 401)
        return {"USDT": (self.accounts[self.key][1], 0.0), "BTC": (1.0, 0.0), "ETH": (10.0, 0.0)}

    async def account_id(self):
        return self.accounts[self.key][0]

    async def fees(self):
        return {}

    async def open_orders(self):
        return []

    async def close(self):
        pass


@pytest_asyncio.fixture
async def manager(tmp_path, monkeypatch):
    market = FakeMarket()

    class Live(PaperBroker):
        live = True

        def __init__(self, client):
            super().__init__(Store(":memory:"), market, 0.0013)
            self.client = client

        async def balances(self):
            return await self.client.balances()

    monkeypatch.setattr("app.manager.LiveBroker", Live)
    s = Settings(data_dir=tmp_path, bot_token=TOKEN, mode="live", live_approved=True)
    acc = Accounts(s.accounts_path, Fernet.generate_key().decode())
    sent = []

    async def notify(uid, mode, level, msg):
        sent.append((uid, msg))

    m = Manager(s, acc, SharedMarket(market), market, notify, client_factory=FakeWallex, autostart=False)
    m.sent, m.requests = sent, []
    yield m
    await m.stop_all()
    acc.close()


@pytest_asyncio.fixture
async def anon(manager):
    async def on_request(u):
        manager.requests.append(u["id"])

    app = create_app(manager, on_request)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t",
                                 headers=as_user(42)) as c:
        yield c


async def run(e):
    e.fill_wait = 0.01
    e.clock = lambda: e.feed.now
    await e.start()
    await e.tick()


@pytest_asyncio.fixture
async def client(anon, manager):
    manager.accounts.ensure_owner(42)
    await manager.connect(42, KEY_A)
    await manager.configure(42, "paper", 100)
    await run(manager.engine(42))
    return anon


async def test_auth(client):
    for bad in ("", init_data(age=90000), init_data(token="1:x")):
        assert (await client.get("/api/summary", headers={"Authorization": bad})).status_code == 401
    assert (await client.get("/api/summary", headers=as_user(7))).status_code == 403
    assert (await client.get("/api/summary")).status_code == 200


async def test_endpoints(client):
    s = (await client.get("/api/summary")).json()
    assert s["status"] == "running" and s["trades"] == 2
    assert len((await client.get("/api/equity?range=1d")).json()["points"]) >= 2
    p = (await client.get("/api/positions")).json()
    assert len(p["positions"]) == 2 and len(p["orders"]) == 2
    assert (await client.get("/api/trades")).json()["total"] == 2
    st = (await client.get("/api/strategy")).json()
    assert st["backtest"] and "BTCUSDT" in st["signals"]["items"]


async def test_controls_and_risk(client):
    assert (await client.post("/api/control", json={"action": "pause"})).status_code == 400
    assert (await client.post("/api/control", json={"action": "pause", "confirm": True})).status_code == 200
    assert (await client.post("/api/control", json={"action": "pause", "confirm": True})).status_code == 409
    assert (await client.put("/api/risk", json={"stop_pct": 0.2})).json()["values"]["stop_pct"] == 0.2
    assert (await client.put("/api/risk", json={"stop_pct": 0.9})).status_code == 422


async def test_onboarding(anon, manager):
    code = manager.accounts.setup_code()
    assert (await anon.get("/api/me")).json()["needs_owner"]
    assert (await anon.post("/api/access", headers=as_user(7))).status_code == 400
    assert (await anon.post("/api/claim", json={"code": "wrong"})).status_code == 400
    me = (await anon.post("/api/claim", json={"code": code})).json()
    assert me["role"] == "owner" and me["default_mode"] == "live" and not me["connected"]
    assert (await anon.post("/api/claim", json={"code": code}, headers=as_user(7))).status_code == 400

    assert (await anon.get("/api/summary")).status_code == 412
    assert (await anon.post("/api/account/key", json={"api_key": "9" * 20})).status_code == 400
    r = await anon.post("/api/account/key", json={"api_key": "secret" * 100})
    assert r.status_code == 422 and "secret" not in r.text
    r = await anon.post("/api/account/key", json={"api_key": KEY_A, "expires": "2099-01-01"})
    assert r.json()["key_hint"] == "aaaa" and KEY_A not in r.text
    assert KEY_A.encode() not in manager.accounts.get(42)["key_enc"]
    assert manager.accounts.load_key(42) == KEY_A
    assert (await anon.get("/api/account/balance")).json()["available"] == 150

    for body in ({"mode": "live", "budget": 100}, {"mode": "live", "budget": 101, "confirm_live": True}):
        assert (await anon.post("/api/account/trading", json=body)).status_code == 400
    r = await anon.post("/api/account/trading", json={"mode": "live", "budget": 100, "confirm_live": True})
    assert r.json()["running"]
    await run(manager.engine(42))
    assert (await anon.get("/api/summary")).json()["mode"] == "live"

    # Open live positions pin the account.
    assert (await anon.delete("/api/account/key")).status_code == 400
    assert (await anon.delete("/api/account/key?force=true")).status_code == 400
    assert (await anon.post("/api/account/key", json={"api_key": KEY_B})).status_code == 400
    assert (await anon.post("/api/account/trading", json={"mode": "paper", "budget": 50})).status_code == 400
    assert (await anon.post("/api/account/key", json={"api_key": KEY_A2})).json()["running"]

    # Restart restores the engine.
    await manager.stop_all()
    await manager.start_all()
    e = manager.engine(42)
    await e.start()
    e.fill_wait = 0.01
    await e.control("emergency_stop")
    assert not (await anon.delete("/api/account/key")).json()["connected"]
    assert manager.engine(42) is None


async def test_members_are_isolated(client, manager):
    other = as_user(7)
    for _ in range(2):
        assert (await client.post("/api/access", headers=other)).json()["access"] == "pending"
    assert manager.requests == [7]
    assert (await client.get("/api/me")).json()["pending"] == 1
    assert (await client.post("/api/account/key", json={"api_key": KEY_B}, headers=other)).status_code == 403
    assert (await client.post("/api/admin/users/7", json={"approve": True})).status_code == 200
    assert (await client.post("/api/admin/users/42", json={"approve": False})).status_code == 400
    assert (await client.get("/api/admin/users", headers=other)).status_code == 403
    assert (await client.get("/api/summary", headers=other)).status_code == 412

    assert (await client.post("/api/account/key", json={"api_key": KEY_A2}, headers=other)).status_code == 400
    assert (await client.post("/api/account/key", json={"api_key": KEY_B}, headers=other)).status_code == 200
    r = await client.post("/api/account/trading", json={"mode": "live", "budget": 80, "confirm_live": True},
                          headers=other)
    assert r.status_code == 400 and "60.00" in r.text
    await client.post("/api/account/trading", json={"mode": "paper", "budget": 500}, headers=other)
    assert (await client.get("/api/summary", headers=other)).json()["budget"] == 500
    assert (await client.get("/api/summary")).json()["budget"] == 100

    await client.post("/api/admin/users/7", json={"approve": False})
    assert manager.engine(7) is None
    assert (await client.get("/api/summary", headers=other)).status_code == 403


async def test_bot_wiring(client, manager):
    from aiogram.client.session.base import BaseSession
    from aiogram.types import CallbackQuery, Chat, Message, Update, User

    from app.bot.telegram import TelegramBot

    class Session(BaseSession):
        calls = []

        async def make_request(self, bot, method, timeout=None):
            self.calls.append(method)
            return True

        async def stream_content(self, *a, **k):
            yield b""

        async def close(self):
            pass

    bot = TelegramBot("123456:ABC-DEF", "https://example.com")
    bot.bot.session = Session()
    bot.manager = manager
    await bot.notify(42, "paper", "info", "hi")
    uid, text, _ = bot.queue.get_nowait()
    assert uid == 42 and "[paper] hi" in text

    def msg(uid, text):
        return Message(message_id=1, date=datetime.now(), chat=Chat(id=uid, type="private"),
                       from_user=User(id=uid, is_bot=False, first_name="X"), text=text)

    async def say(uid, text):
        await bot.dp.feed_update(bot.bot, Update(update_id=1, message=msg(uid, text)))
        return Session.calls[-1].text

    async def press(uid, data):
        c = CallbackQuery(id="1", from_user=User(id=uid, is_bot=False, first_name="X"), chat_instance="c",
                          message=msg(uid, "q"), data=data)
        await bot.dp.feed_update(bot.bot, Update(update_id=2, callback_query=c))

    assert "Equity" in await say(42, "/start")
    assert "private" in await say(7, "/start")
    await press(7, "request")
    assert bot.queue.get_nowait()[0] == 42
    await press(7, "approve:7")
    assert manager.accounts.get(7)["access"] == "pending"
    await press(42, "approve:7")
    assert manager.accounts.get(7)["access"] == "approved"
    await press(7, "pause")
    assert manager.engine(42).status == "running"
    await press(42, "pause")
    assert manager.engine(42).status == "paused"


async def test_wallets_and_legacy_ledger(client, manager, tmp_path):
    me = (await client.get("/api/me")).json()
    assert me["wallets"] and me["wallets"][0]["strategy"] == "trend_ensemble"
    assert {s["name"] for s in me["strategies"] if s["qualified"]} == {
        "trend_ensemble", "breakout_ensemble", "diversified_trend"}
    view = (await client.get("/api/account/wallet")).json()
    assert view["usdt_tmn"] == 300000
    assert {c["asset"] for c in view["coins"]} >= {"USDT", "BTC", "ETH"}
    assert view["allocated"] == 100 and view["unallocated"] == 99900

    created = await client.post("/api/wallets", json={"name": "Breakout", "strategy": "breakout_ensemble", "budget": 20})
    assert created.status_code == 200
    wallets = created.json()["wallets"]
    assert len(wallets) == 2 and wallets[1]["name"] == "Breakout"
    second = wallets[1]["id"]
    for e in manager.engines(42):
        await run(e)
    s = (await client.get(f"/api/summary?wallet={second}")).json()
    assert s["budget"] == 20
    st = (await client.get(f"/api/strategy?wallet={second}")).json()
    assert st["title"] == "Breakout ensemble"
    assert (await client.post("/api/wallets", json={"name": "X", "strategy": "relative_strength", "budget": 10})).status_code == 400
    resized = await client.post(f"/api/wallets/{second}", json={"budget": 15})
    assert resized.json()["wallets"][1]["budget"] == 15
    removed = await client.delete(f"/api/wallets/{second}")
    assert len(removed.json()["wallets"]) == 1

    await manager.stop_all()
    uid, mode = 42, "paper"
    old = manager.s.user_db(uid, mode)
    wallet = manager.accounts.wallets(uid)[0]
    current = manager.s.wallet_db(uid, wallet["id"], mode)
    assert current.exists()
    old.parent.mkdir(parents=True, exist_ok=True)
    current.rename(old)
    manager.accounts.db.execute("DELETE FROM wallets WHERE uid=?", (uid,))
    manager.accounts.update(uid, budget=100)
    await manager.start_all()
    assert manager.s.wallet_db(uid, manager.accounts.wallets(uid)[0]["id"], mode).exists()
    assert not old.exists()
    assert manager.engine(42).store.get("budget") == 100


async def test_overview_combines_wallets(anon, manager):
    manager.accounts.ensure_owner(42)
    await manager.connect(42, KEY_A)
    assert (await anon.get("/api/overview")).status_code == 412
    await manager.configure(42, "paper", 10)
    await manager.add_wallet(42, "Two", "breakout_ensemble", 10)
    await manager.add_wallet(42, "Three", "diversified_trend", 10)
    now = time.time()
    for i, e in enumerate(manager.engines(42)):
        e.clock = lambda: now
        e.store.add_equity(now - 3000 + i * 1000, 10.0, 0.0)
        e.store.set("day_start", 10.0)
        e.store.add_event("info", "x", f"{e.label}: hello {i}")

    o = (await anon.get("/api/overview")).json()
    assert o["equity"] == 30 and o["budget"] == 30 and o["cash"] == 30 and o["pnl"] == 0
    assert o["usdt_tmn"] == 300000
    assert [w["name"] for w in o["wallets"]] == ["Main", "Two", "Three"]
    assert {(ev["wallet"], ev["message"]) for ev in o["events"]} >= {("Two", "hello 1")}
    pts = (await anon.get("/api/overview/equity?range=1d")).json()["points"]
    assert len(pts) == 4 and all(v == 30 for _, v in pts)  # new wallets are not shown as profit

    a, b, c = manager.engines(42)
    a.store.set("cash", 11.0)
    b.store.set("cash", 9.5)
    b.store.set("status", "paused")
    o = (await anon.get("/api/overview")).json()
    assert o["equity"] == pytest.approx(30.5) and o["pnl"] == pytest.approx(0.5)
    assert o["day_pnl"] == pytest.approx(0.5) and o["pnl_pct"] == pytest.approx(0.5 / 30)
    assert o["status"] == "paused" and o["running"] == 2
    assert [w["pnl"] for w in o["wallets"]] == pytest.approx([1.0, -0.5, 0.0])

    wid = o["wallets"][2]["id"]
    await manager.resize_wallet(42, wid, 20)
    o = (await anon.get("/api/overview")).json()
    assert o["equity"] == pytest.approx(40.5) and o["pnl"] == pytest.approx(0.5)
    pts = (await anon.get("/api/overview/equity?range=all")).json()["points"]
    assert pts[0][1] == pytest.approx(40) and pts[-1][1] == pytest.approx(40.5)
    assert (await anon.get(f"/api/summary?wallet={wid}")).json()["wallet"] == wid


async def test_live_wallets_share_one_account(anon, manager):
    manager.accounts.ensure_owner(42)
    await manager.connect(42, KEY_B)  # 60 USDT
    await manager.configure(42, "live", 30, True)
    await run(manager.engine(42))
    assert (await anon.get("/api/account/wallet")).json()["unallocated"] < 60
    r = await anon.post("/api/wallets", json={"name": "B", "strategy": "trend_ensemble", "budget": 80})
    assert r.status_code == 400
    r = await anon.post("/api/wallets", json={"name": "B", "strategy": "trend_ensemble", "budget": 20})
    wid = r.json()["wallets"][1]["id"]
    for e in manager.engines(42):
        await run(e)
    assert all(e.status == "running" for e in manager.engines(42))
    assert (await anon.delete(f"/api/wallets/{wid}")).status_code == 400


async def test_combined_pages(client, manager, monkeypatch):
    await manager.add_wallet(42, "Two", "breakout_ensemble", 50)
    for e in manager.engines(42):
        await run(e)
    a, b = manager.engines(42)
    b.store.x("UPDATE trades SET ts=ts+10")

    p = (await client.get("/api/overview/positions")).json()
    assert {x["wallet"] for x in p["positions"]} == {"Main", "Two"}
    assert {x["wallet"] for x in p["orders"]} == {"Main", "Two"}
    t = (await client.get("/api/overview/trades?limit=3")).json()
    rest = (await client.get("/api/overview/trades?limit=3&offset=3")).json()
    rows = t["trades"] + rest["trades"]
    assert len(rows) == t["total"] and len({r["id"] for r in rows}) == len(rows)
    assert rows[0]["wallet"] == "Two" and rows[-1]["wallet"] == "Main"
    ev = (await client.get("/api/overview/activity")).json()
    assert {x["wallet"] for x in ev["events"]} == {"Main", "Two"}

    bots = (await client.get("/api/overview/bots")).json()["bots"]
    assert [x["state"] for x in bots] == ["holding", "holding"] and bots[0]["backtest"]
    b.store.x("DELETE FROM holdings")
    b.store.set("signals", {"ts": 0, "items": {"BTCUSDT": {"weight": 0.01}}})
    assert (await client.get("/api/overview/bots")).json()["bots"][1]["state"] == "too_small"

    assert (await client.post("/api/overview/control", json={"action": "pause"})).status_code == 400
    ok = {"confirm": True}
    assert (await client.post("/api/overview/control", json={"action": "pause", **ok})).status_code == 200
    assert a.status == b.status == "paused"
    b.store.set("status", "halted")
    assert (await client.post("/api/overview/control", json={"action": "resume", **ok})).status_code == 200
    assert (a.status, b.status) == ("running", "halted")
    b.markets = {}
    r = await client.post("/api/overview/control", json={"action": "emergency_stop", **ok})
    assert r.status_code == 409 and "Two" in r.json()["detail"] and a.status == "halted"

    async def balances(self):
        return {"USDT": (100.0, 0.0), "TMN": (600000.0, 0.0)}
    monkeypatch.setattr(FakeWallex, "balances", balances)
    assert (await client.get("/api/account/wallet")).json()["total"] == pytest.approx(102)
