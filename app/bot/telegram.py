"""Telegram bot: alerts, quick status, access approval, and the Mini App launcher."""
from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp,
                           Message, WebAppInfo)

from app.accounts import AccountError
from app.api.server import summary
from app.engine.engine import ControlError

log = logging.getLogger(__name__)
ICONS = {"info": "ℹ️", "warn": "⚠️", "error": "🛑"}


def _who(u: dict) -> str:
    return (u["name"] or str(u["id"])) + (f" (@{u['username']})" if u["username"] else "")


def _name(tg) -> tuple[str, str]:
    return tg.full_name or str(tg.id), tg.username or ""


def _kb(*buttons) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in buttons]])


class TelegramBot:
    def __init__(self, token: str, webapp_url: str):
        self.bot = Bot(token)
        self.url = webapp_url
        self.manager = None
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=500)
        self.dp = Dispatcher()
        self.dp.include_router(self._router())

    def _put(self, uid, text, kb=None):
        try:
            self.queue.put_nowait((uid, text[:4000], kb))
        except asyncio.QueueFull:
            log.warning("alert queue full")

    async def notify(self, uid: int, mode: str, level: str, message: str):
        """Queue an alert so a slow Telegram never blocks trading."""
        tag = "[paper] " if mode == "paper" else ""
        kb = self._open_kb() if not mode and level == "info" else None
        self._put(uid, f"{ICONS.get(level, '')} {tag}{message}", kb)

    async def access_requested(self, u: dict):
        owner = self.manager.accounts.owner()
        if owner:
            self._put(owner["id"], f"🔑 {_who(u)} (ID {u['id']}) is asking for access to the bot.",
                      _kb(("Approve", f"approve:{u['id']}"), ("Reject", f"reject:{u['id']}")))

    async def _sender(self):
        while True:
            uid, text, kb = await self.queue.get()
            for attempt in range(3):
                try:
                    await self.bot.send_message(uid, text, reply_markup=kb)
                    break
                except (TelegramForbiddenError, TelegramBadRequest) as e:
                    log.warning("telegram refused message to %s: %s", uid, e)
                    break
                except TelegramRetryAfter as e:
                    await asyncio.sleep(e.retry_after)
                except Exception as e:
                    log.warning("telegram send failed: %s", e)
                    await asyncio.sleep(2 * (attempt + 1))

    def _open_kb(self, text="Open dashboard"):
        if not self.url:
            return None
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text,
                                                                            web_app=WebAppInfo(url=self.url))]])

    def _approved(self, uid) -> bool:
        u = self.manager.accounts.get(uid)
        return bool(u and u["access"] == "approved")

    def status_text(self, uid) -> str:
        engines = self.manager.engines(uid)
        if not engines:
            return "Trading is not set up yet. Open the app to connect your Wallex API key and choose a budget."
        if len(engines) > 1:
            lines = []
            for e in engines:
                s = summary(e)
                lines.append(f"{e.label}: {s['mode']} {s['status']}, equity {s['equity']:.2f} USDT, "
                             f"P&L {s['pnl']:+.2f}")
            return "\n".join(lines)
        e = engines[0]
        s = summary(e)
        lines = [f"{s['mode'].capitalize()} trading: {s['status']}" + (f" ({s['status_reason']})" if s["status_reason"] else ""),
                 f"Equity: {s['equity']:.2f} USDT",
                 f"Total P&L: {s['pnl']:+.2f} USDT ({s['pnl_pct']:+.2%})",
                 f"Today: {s['day_pnl']:+.2f} USDT",
                 f"Invested: {s['invested']:.2f} USDT"]
        for sym, h in e.store.holdings().items():
            if not e.is_dust(h):
                lines.append(f"{sym[:-4]}: {h['qty'] * e.price(sym):.2f} USDT, stop {h['stop']:,.2f}")
        return "\n".join(lines)

    async def _edit(self, c: CallbackQuery, text: str):
        with contextlib.suppress(TelegramBadRequest):
            await c.answer()
            if c.message:
                await c.message.edit_text(text)

    def _router(self) -> Router:
        r = Router()
        r.message.filter(F.chat.type == "private")

        @r.message(CommandStart())
        async def start(m: Message, command: CommandObject):
            uid, acc = m.from_user.id, self.manager.accounts
            if not acc.owner():
                if command.args:
                    try:
                        acc.claim(uid, *_name(m.from_user), command.args)
                    except AccountError as e:
                        await m.answer(str(e))
                        return
                    await m.answer("You are now the owner of this bot. " + self.status_text(uid),
                                   reply_markup=self._open_kb("Set up trading"))
                else:
                    await m.answer("This bot has no owner yet. Open the app and enter the setup code.",
                                   reply_markup=self._open_kb("Set up"))
                return
            u = acc.get(uid)
            if self._approved(uid):
                await m.answer(self.status_text(uid), reply_markup=self._open_kb())
            elif not u:
                await m.answer("This bot is private. Ask the owner for access?",
                               reply_markup=_kb(("Request access", "request")))
            elif u["access"] == "pending":
                await m.answer("Your access request is waiting for the owner's approval.")
            else:
                await m.answer("This bot is private.")

        @r.callback_query(F.data == "request")
        async def request(c: CallbackQuery):
            acc = self.manager.accounts
            try:
                if acc.request(c.from_user.id, *_name(c.from_user)):
                    await self.access_requested(acc.get(c.from_user.id))
            except AccountError as e:
                await self._edit(c, str(e))
                return
            u = acc.get(c.from_user.id)
            await self._edit(c, "Your access request was sent to the owner." if u["access"] == "pending"
                             else "Send /start to continue.")

        @r.callback_query(F.data.regexp(r"^(approve|reject):\d+$"))
        async def decide(c: CallbackQuery):
            owner = self.manager.accounts.owner()
            if not owner or owner["id"] != c.from_user.id:
                await c.answer("Only the owner can do this")
                return
            action, uid = c.data.split(":")
            try:
                u = await self.manager.decide(int(uid), action == "approve")
            except AccountError as e:
                await self._edit(c, str(e))
                return
            await self._edit(c, f"{'Approved' if action == 'approve' else 'Rejected'} {_who(u)}.")

        owned = Router()

        async def allowed(event) -> bool:
            return bool(event.from_user) and self._approved(event.from_user.id)

        owned.message.filter(allowed)
        owned.callback_query.filter(allowed)

        @owned.message(Command("status"))
        async def status(m: Message):
            await m.answer(self.status_text(m.from_user.id), reply_markup=self._open_kb())

        @owned.message(Command("pause", "resume"))
        async def ask(m: Message, command: CommandObject):
            if not self.manager.engine(m.from_user.id):
                await m.answer(self.status_text(m.from_user.id), reply_markup=self._open_kb())
                return
            await m.answer(f"{command.command.capitalize()} the bot?",
                           reply_markup=_kb((f"Yes, {command.command}", command.command), ("Cancel", "cancel")))

        @owned.callback_query(F.data.in_({"pause", "resume", "cancel"}))
        async def confirm(c: CallbackQuery):
            text = "Cancelled."
            if c.data != "cancel":
                engines = self.manager.engines(c.from_user.id)
                lines = []
                for e in engines:
                    try:
                        line = await e.control(c.data)
                    except ControlError as err:
                        line = str(err)
                    lines.append(f"{e.label}: {line}" if len(engines) > 1 else line)
                text = "\n".join(lines) or "Trading is not set up."
            await self._edit(c, text)

        r.include_router(owned)
        return r

    async def run(self):
        sender = asyncio.create_task(self._sender())
        try:
            while True:
                try:
                    await self.bot.set_my_commands([BotCommand(command=c, description=d) for c, d in (
                        ("start", "Open the bot"), ("status", "Show status"), ("pause", "Pause trading"),
                        ("resume", "Resume trading"))])
                    if self.url:
                        await self.bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
                            text="Dashboard", web_app=WebAppInfo(url=self.url)))
                except Exception as e:
                    log.warning("telegram setup failed: %s", e)
                try:
                    await self.dp.start_polling(self.bot, handle_signals=False, close_bot_session=False)
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    log.warning("telegram polling failed: %s", e)
                    await asyncio.sleep(30)
        finally:
            sender.cancel()
            await self.bot.session.close()
