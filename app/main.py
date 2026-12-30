"""python -m app.main  -> runs every user's engine, the API and the Telegram bot in one process."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys

import uvicorn

from app.accounts import Accounts
from app.api.server import create_app
from app.config import ConfigError, Settings
from app.exchange.client import WallexClient
from app.exchange.feed import MarketFeed
from app.exchange.shared import SharedMarket
from app.manager import Manager, strategy_qualified
from app.strategies import ensemble

log = logging.getLogger("app")


def check_qualified(s: Settings):
    if not strategy_qualified(s.research_path):
        raise ConfigError(f"{ensemble.TITLE} has not passed the backtest in {s.research_path}")


def open_accounts(s: Settings) -> Accounts:
    secret = s.encryption_key
    if not secret and s.dev_no_auth:
        from cryptography.fernet import Fernet
        path = s.data_dir / "dev.key"
        s.data_dir.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(Fernet.generate_key().decode())
            path.chmod(0o600)
        secret = path.read_text().strip()
    return Accounts(s.accounts_path, secret)


async def serve(s: Settings):
    if s.live_approved and not strategy_qualified(s.research_path):
        log.warning("%s has not passed the backtest; new live accounts are blocked", ensemble.TITLE)
    accounts = open_accounts(s)
    accounts.ensure_owner(1 if s.dev_no_auth else s.owner_id)
    if not accounts.owner():
        accounts.setup_code()
        log.warning("No owner yet. Run `python -m app.admin setup-code` to get the one-time setup code.")
    client = WallexClient()
    feed = MarketFeed(client, ensemble.SYMBOLS)
    bot = None
    if s.bot_token:
        from app.bot.telegram import TelegramBot
        bot = TelegramBot(s.bot_token, s.webapp_url)
    else:
        log.warning("TELEGRAM_BOT_TOKEN is not set; nobody can sign in and alerts only go to the log")
    manager = Manager(s, accounts, SharedMarket(client), feed, bot.notify if bot else None)
    tasks = [asyncio.create_task(feed.run())]
    await manager.start_all()
    if bot:
        bot.manager = manager
        tasks.append(asyncio.create_task(bot.run()))
    app = create_app(manager, bot.access_requested if bot else None)
    server = uvicorn.Server(uvicorn.Config(app, host=s.host, port=s.port, log_level="warning"))
    try:
        await server.serve()
    finally:
        await manager.stop_all()
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        await client.close()
        accounts.close()


def main():
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(serve(Settings.from_env()))
    except (ConfigError, ValueError) as e:
        sys.exit(f"Configuration error: {e}")


if __name__ == "__main__":
    main()
