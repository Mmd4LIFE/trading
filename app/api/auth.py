"""Validation of Telegram Mini App init data."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl


class AuthError(Exception):
    pass


def _sign(fields: dict[str, str], bot_token: str) -> str:
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    return hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()


def verify_init_data(init_data: str, bot_token: str, max_age: int = 86400) -> dict:
    """Return the Telegram user proven by the signed init data."""
    if not bot_token:
        raise AuthError("Telegram access is not configured")
    if not init_data:
        raise AuthError("Open this app from Telegram")
    fields = dict(parse_qsl(init_data, keep_blank_values=True))
    received = fields.pop("hash", "")
    if not hmac.compare_digest(received.encode(), _sign(fields, bot_token).encode()):
        raise AuthError("Invalid Telegram signature")
    try:
        age = time.time() - int(fields.get("auth_date", "0"))
        user = json.loads(fields.get("user", "{}"))
    except ValueError as e:
        raise AuthError("Malformed Telegram data") from e
    if age > max_age:
        raise AuthError("Session expired. Reopen the app.")
    if not isinstance(user, dict) or not isinstance(user.get("id"), int) or user["id"] <= 0:
        raise AuthError("Malformed Telegram data")
    return user


def display_name(user: dict) -> str:
    return " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x) or str(user.get("id"))
