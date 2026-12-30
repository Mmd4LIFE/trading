"""Server-side administration.

python -m app.admin setup-code   show the one-time code that claims ownership
python -m app.admin users        list users
python -m app.admin gen-key      print a new ENCRYPTION_KEY
"""
from __future__ import annotations

import argparse
import os
import sys

import httpx
from cryptography.fernet import Fernet

from app.accounts import AccountError
from app.config import Settings


def main(cmd: str):
    if cmd == "gen-key":
        print(Fernet.generate_key().decode())
        return
    from app.main import open_accounts
    s = Settings.from_env()
    acc = open_accounts(s)
    try:
        if cmd == "users":
            for u in acc.all():
                print(f"{u['id']}\t{u['role']}\t{u['access']}\t{u['mode'] or '-'}\t"
                      f"{'key …' + u['key_hint'] if u['key_enc'] else 'no key'}\t{u['name']} @{u['username']}")
            return
        code = acc.setup_code()
        print(f"Setup code: {code}")
        if s.bot_token:
            try:
                name = httpx.get(f"https://api.telegram.org/bot{s.bot_token}/getMe", timeout=15).json()["result"]["username"]
                print(f"Or open: https://t.me/{name}?start={code}")
            except Exception:
                print("Could not look up the bot's username on Telegram.")
    finally:
        acc.close()


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["setup-code", "users", "gen-key"])
    try:
        main(p.parse_args().cmd)
    except (AccountError, ValueError) as e:
        sys.exit(str(e))
