"""Settings loaded from environment variables and an optional .env file."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class ConfigError(ValueError):
    pass


@dataclass
class Settings:
    # Defaults follow the 0.13% taker fee actually charged on a past USDT fill.
    maker_fee: float = 0.0010
    taker_fee: float = 0.0013
    data_dir: Path = ROOT / "data"
    report_path: Path = ROOT / "reports" / "backtest.json"
    mode: str = "paper"
    budget: float = 100.0
    api_key: str = field(default="", repr=False)  # only used by `python -m app.check`
    api_key_expires: date | None = None
    live_approved: bool = False
    live_max_budget: float = 100.0
    encryption_key: str = field(default="", repr=False)
    bot_token: str = field(default="", repr=False)
    owner_id: int = 0
    webapp_url: str = ""
    server_ip: str = ""
    webapp_dir: Path = ROOT / "webapp" / "dist"
    dev_no_auth: bool = False
    host: str = "127.0.0.1"
    port: int = 8110

    @property
    def research_path(self) -> Path:
        return self.report_path.with_name("research.json")

    @property
    def accounts_path(self) -> Path:
        return self.data_dir / "accounts.db"

    def user_db(self, uid: int, mode: str) -> Path:
        return self.data_dir / "users" / str(uid) / f"{mode}.db"

    def wallet_db(self, uid: int, wallet_id: int, mode: str) -> Path:
        return self.data_dir / "users" / str(uid) / "wallets" / str(wallet_id) / f"{mode}.db"

    @classmethod
    def from_env(cls) -> "Settings":
        load_env_file(ROOT / ".env")
        env = os.environ.get
        expires = env("WALLEX_API_KEY_EXPIRES", "")
        try:
            s = cls(
                maker_fee=float(env("MAKER_FEE") or 0.0010),
                taker_fee=float(env("TAKER_FEE") or 0.0013),
                data_dir=Path(env("DATA_DIR") or ROOT / "data"),
                report_path=Path(env("REPORT_PATH") or ROOT / "reports" / "backtest.json"),
                mode=(env("MODE") or "paper").lower(),
                budget=float(env("BUDGET_USDT") or 100),
                api_key=env("WALLEX_API_KEY", ""),
                api_key_expires=date.fromisoformat(expires) if expires else None,
                live_approved=env("LIVE_TRADING_APPROVED", "no") == "yes",
                live_max_budget=float(env("LIVE_MAX_BUDGET_USDT") or 100),
                encryption_key=env("ENCRYPTION_KEY", ""),
                bot_token=env("TELEGRAM_BOT_TOKEN", ""),
                owner_id=int(env("TELEGRAM_OWNER_ID") or 0),
                webapp_url=env("WEBAPP_URL", ""),
                server_ip=env("SERVER_IP", ""),
                dev_no_auth=env("DEV_NO_AUTH", "no") == "yes",
                host=env("HOST") or "127.0.0.1",
                port=int(env("PORT") or 8110),
            )
        except ValueError as e:
            raise ConfigError(f"invalid setting: {e}") from e
        s.validate()
        return s

    def validate(self) -> None:
        if self.mode not in ("paper", "live"):
            raise ConfigError("MODE must be paper or live")
        if self.budget <= 0:
            raise ConfigError("BUDGET_USDT must be positive")
        if self.dev_no_auth and (self.live_approved or self.host not in ("127.0.0.1", "localhost")):
            raise ConfigError("DEV_NO_AUTH is only allowed without live trading on 127.0.0.1")
        if self.mode == "live" and not self.live_approved:
            raise ConfigError("Live trading needs LIVE_TRADING_APPROVED=yes")
