"""Users, access approval, and encrypted Wallex API keys."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY,            -- Telegram user id
    name TEXT DEFAULT '', username TEXT DEFAULT '',
    role TEXT DEFAULT 'member',        -- owner | member
    access TEXT DEFAULT 'pending',     -- pending | approved | rejected
    created_at REAL, decided_at REAL,
    key_enc BLOB, key_hash TEXT UNIQUE, key_hint TEXT DEFAULT '',
    account_hash TEXT UNIQUE,          -- identifies the Wallex account behind the key
    ledger_account TEXT,               -- Wallex account the live ledger belongs to
    key_expires TEXT DEFAULT '',
    mode TEXT DEFAULT '',              -- '' until trading is set up
    budget REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS wallets(
    id INTEGER PRIMARY KEY,
    uid INTEGER NOT NULL,
    name TEXT NOT NULL,
    strategy TEXT NOT NULL,
    budget REAL NOT NULL,
    created_at REAL
);
"""
MAX_WALLETS = 5
MAX_PENDING = 50


class AccountError(Exception):
    pass


class Accounts:
    def __init__(self, path: Path | str, secret: str):
        if not secret:
            raise ValueError("ENCRYPTION_KEY is not set")
        try:
            self.fernet = Fernet(secret.encode())
        except ValueError as e:
            raise ValueError("ENCRYPTION_KEY is invalid") from e
        self.secret = secret.encode()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def digest(self, kind: str, value: str) -> str:
        return hmac.new(self.secret, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()

    # ---------- users ----------
    def get(self, uid: int) -> dict | None:
        r = self.db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        return dict(r) if r else None

    def all(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM users ORDER BY created_at")]

    def owner(self) -> dict | None:
        r = self.db.execute("SELECT * FROM users WHERE role='owner'").fetchone()
        return dict(r) if r else None

    def update(self, uid: int, **f):
        self.db.execute(f"UPDATE users SET {','.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), uid))

    def _insert(self, uid, name, username, role, access):
        self.db.execute("INSERT INTO users(id,name,username,role,access,created_at) VALUES(?,?,?,?,?,?)",
                        (uid, name[:80], username[:40], role, access, time.time()))

    def touch(self, uid, name, username):
        self.update(uid, name=name[:80], username=username[:40])

    # ---------- owner setup ----------
    def setup_code(self) -> str:
        """One-time code that makes its holder the owner."""
        if self.owner():
            raise AccountError("An owner already exists")
        r = self.db.execute("SELECT value FROM meta WHERE key='setup'").fetchone()
        if r:
            return r[0]
        code = secrets.token_urlsafe(12)
        self.db.execute("INSERT OR REPLACE INTO meta VALUES('setup',?)", (code,))
        return code

    def claim(self, uid: int, name: str, username: str, code: str):
        r = self.db.execute("SELECT value FROM meta WHERE key='setup'").fetchone()
        if self.owner() or not r or not hmac.compare_digest(r[0].encode(), code.strip().encode()):
            raise AccountError("Invalid setup code")
        self.db.execute("DELETE FROM users WHERE id=?", (uid,))
        self._insert(uid, name, username, "owner", "approved")
        self.db.execute("DELETE FROM meta WHERE key='setup'")

    def ensure_owner(self, uid: int):
        if uid and not self.owner():
            self.db.execute("DELETE FROM users WHERE id=?", (uid,))
            self._insert(uid, "", "", "owner", "approved")
            self.db.execute("DELETE FROM meta WHERE key='setup'")

    # ---------- access ----------
    def request(self, uid, name, username) -> bool:
        """Returns True when a new request was created."""
        if not self.owner():
            raise AccountError("This bot is not set up yet")
        if self.get(uid):
            return False
        if self.db.execute("SELECT COUNT(*) FROM users WHERE access='pending'").fetchone()[0] >= MAX_PENDING:
            raise AccountError("Too many pending requests. Try again later.")
        self._insert(uid, name, username, "member", "pending")
        return True

    def decide(self, uid: int, access: str) -> dict:
        u = self.get(uid)
        if not u:
            raise AccountError("Unknown user")
        if u["role"] == "owner":
            raise AccountError("The owner's access cannot be changed")
        self.update(uid, access=access, decided_at=time.time())
        return self.get(uid)

    # ---------- keys ----------
    def check_key(self, uid: int, key: str, account: str) -> tuple[str, str]:
        kh, ah = self.digest("key", key), self.digest("acct", account or key)
        other = self.db.execute("SELECT id FROM users WHERE id!=? AND (key_hash=? OR account_hash=? "
                                "OR ledger_account=?)", (uid, kh, ah, ah)).fetchone()
        if other:
            raise AccountError("This Wallex account is already connected to another Telegram user")
        return kh, ah

    def save_key(self, uid: int, key: str, account: str, expires: str = ""):
        kh, ah = self.check_key(uid, key, account)
        self.update(uid, key_enc=self.fernet.encrypt(key.encode()), key_hash=kh, account_hash=ah,
                    key_hint=key[-4:], key_expires=expires)

    def account_hash(self, key: str, account: str) -> str:
        return self.digest("acct", account or key)

    def load_key(self, uid: int) -> str:
        u = self.get(uid)
        if not u or not u["key_enc"]:
            return ""
        try:
            return self.fernet.decrypt(u["key_enc"]).decode()
        except InvalidToken as e:
            raise AccountError("Stored API key cannot be decrypted") from e

    def drop_key(self, uid: int):
        self.update(uid, key_enc=None, key_hash=None, account_hash=None, key_hint="", key_expires="",
                    mode="", budget=0)
        self.db.execute("DELETE FROM wallets WHERE uid=?", (uid,))

    # ---------- trading wallets ----------
    def wallets(self, uid: int) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM wallets WHERE uid=? ORDER BY id", (uid,))]

    def wallet(self, uid: int, wallet_id: int) -> dict | None:
        r = self.db.execute("SELECT * FROM wallets WHERE uid=? AND id=?", (uid, wallet_id)).fetchone()
        return dict(r) if r else None

    def allocated(self, uid: int, skip: int = 0) -> float:
        r = self.db.execute("SELECT COALESCE(SUM(budget),0) FROM wallets WHERE uid=? AND id!=?", (uid, skip)).fetchone()
        return float(r[0])

    def add_wallet(self, uid: int, name: str, strategy: str, budget: float) -> dict:
        if len(self.wallets(uid)) >= MAX_WALLETS:
            raise AccountError(f"You can create up to {MAX_WALLETS} trading wallets")
        name = name.strip()[:40] or "Wallet"
        cur = self.db.execute("INSERT INTO wallets(uid,name,strategy,budget,created_at) VALUES(?,?,?,?,?)",
                              (uid, name, strategy, budget, time.time()))
        self._sync_budget(uid)
        return self.wallet(uid, cur.lastrowid)

    def update_wallet(self, uid: int, wallet_id: int, **fields):
        if not self.wallet(uid, wallet_id):
            raise AccountError("Unknown trading wallet")
        self.db.execute(f"UPDATE wallets SET {','.join(k + '=?' for k in fields)} WHERE id=? AND uid=?",
                        (*fields.values(), wallet_id, uid))
        self._sync_budget(uid)
        return self.wallet(uid, wallet_id)

    def drop_wallet(self, uid: int, wallet_id: int):
        if not self.wallet(uid, wallet_id):
            raise AccountError("Unknown trading wallet")
        self.db.execute("DELETE FROM wallets WHERE id=? AND uid=?", (wallet_id, uid))
        self._sync_budget(uid)

    def _sync_budget(self, uid: int):
        self.update(uid, budget=self.allocated(uid))
