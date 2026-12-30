"""Pre-flight checks for live trading.

python -m app.check              read-only checks of the key, balance and fees
python -m app.check --roundtrip  buy about 3 USDT of BTC, place and cancel a stop, then sell it back
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from app.config import ConfigError, Settings
from app.engine.broker import LiveBroker
from app.engine.engine import Engine, Halt
from app.engine.store import Store
from app.exchange.client import WallexClient, WallexError
from app.exchange.feed import MarketFeed
from app.main import check_qualified
from app.strategies import ensemble

TEST_USDT = 3.0


async def roundtrip(s: Settings, client: WallexClient) -> bool:
    sym = "BTCUSDT"
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "check.db")
        e = Engine(replace(s, budget=TEST_USDT + 1), store, client, MarketFeed(client, [sym]), LiveBroker(client),
                   symbols=[sym])
        await e.start()
        before = await client.balances()
        ok = True
        try:
            if not await e.execute(sym, "BUY", TEST_USDT, "check buy"):
                print("FAIL buy order did not fill")
                return False
            t = store.trades(1)[0]
            print(f"OK   bought {t['value']:.2f} USDT at {t['price']:,.2f}, fee {t['fee'] / t['value']:.3%}")
            await e.ensure_stop(sym)
            h = store.holding(sym)
            if h["stop_order"]:
                print(f"OK   stop order placed ({store.order(h['stop_order'])['type']})")
            else:
                ok = False
                print("FAIL stop order was rejected:", *[ev["message"] for ev in store.events(1)])
            await e.reconcile()
            print("OK   balances match the ledger")
        except (Halt, WallexError) as err:
            ok = False
            print(f"FAIL {err}")
        finally:
            failed = await e.close_all("check sell")
            if failed:
                ok = False
                print("FAIL could not sell back; check your Wallex account")
            elif store.trades():
                print(f"OK   sold back, round trip cost {TEST_USDT + 1 - e.equity():.4f} USDT")
        after = await client.balances()
        spent = before.get("USDT", (0, 0))[0] - after.get("USDT", (0, 0))[0]
        print(f"     Wallex USDT balance changed by {-spent:+.4f}")
        store.close()
        return ok


async def main(do_roundtrip: bool) -> int:
    s = Settings.from_env()
    if not s.api_key and s.encryption_key and s.accounts_path.exists():
        from app.accounts import Accounts
        acc = Accounts(s.accounts_path, s.encryption_key)
        owner = acc.owner()
        if owner:
            s.api_key = acc.load_key(owner["id"])
            if do_roundtrip and owner["mode"] == "live":
                print("FAIL stop live trading before running a round trip test")
                return 1
        acc.close()
    if not s.api_key:
        print("Connect a Wallex API key in the app first, or set WALLEX_API_KEY")
        return 1
    client = WallexClient(s.api_key)
    try:
        try:
            check_qualified(s)
            print("OK   strategy passed the backtest")
        except ConfigError as e:
            print(f"FAIL {e}")
            return 1
        bal = (await client.balances()).get("USDT", (0.0, 0.0))
        free = bal[0] - bal[1]
        print(f"OK   API key works, {free:.2f} USDT available")
        fees = await client.fees()
        for sym in ensemble.SYMBOLS:
            if sym in fees:
                print(f"     {sym} reported fees: maker {fees[sym][0]:.2%}, taker {fees[sym][1]:.2%}")
        print(f"     {len(await client.open_orders())} open orders on the account")
        if do_roundtrip:
            if not s.live_approved:
                print("FAIL --roundtrip needs LIVE_TRADING_APPROVED=yes")
                return 1
            if free < TEST_USDT + 1:
                print("FAIL not enough USDT")
                return 1
            return 0 if await roundtrip(s, client) else 1
        return 0
    except (WallexError, Halt) as e:
        print(f"FAIL {e}")
        return 1
    finally:
        await client.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--roundtrip", action="store_true", help="place a real ~3 USDT test trade")
    sys.exit(asyncio.run(main(p.parse_args().roundtrip)))
