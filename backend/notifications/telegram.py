"""Telegram notifications and inline approval buttons.

Uses the Bot API directly (long polling) to keep the dependency surface small.
Only allow-listed user IDs may approve or reject; callbacks are linked to a
single-use signal ID whose state transition is atomic in the database.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from backend.config import Settings

log = logging.getLogger(__name__)


class TelegramNotifier:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.token = settings.telegram_bot_token
        self.base = f"https://api.telegram.org/bot{self.token}"
        self.allowed = settings.allowed_user_ids
        self.service: Any = None
        self._client: httpx.AsyncClient | None = None
        self._poll_task: asyncio.Task | None = None
        self._daily_task: asyncio.Task | None = None
        self._offset = 0
        # Bounded retry for outgoing notifications (never blocks execution).
        self._retry_attempts = 3
        self._retry_delay = 0.5
        self._send_timeout = 15.0

    # ------------------------------------------------------------------
    async def start(self, service: Any) -> None:
        self.service = service
        if not self.token:
            log.warning("Telegram enabled but no token configured")
            return
        if not self.allowed:
            log.warning("Telegram enabled but TELEGRAM_ALLOWED_USER_IDS is empty; "
                        "no one will be authorized")
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(40.0, connect=10.0))
        me = await self._api("getMe")
        if not me.get("ok"):
            log.error("Telegram getMe failed: %s", me)
            return
        log.info("Telegram connected as @%s", me["result"].get("username"))
        self._poll_task = asyncio.create_task(self._poll_loop())
        self._daily_task = asyncio.create_task(self._daily_loop())

    async def stop(self) -> None:
        for task in (self._poll_task, self._daily_task):
            if task:
                task.cancel()
        for task in (self._poll_task, self._daily_task):
            if task:
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
        if self._client:
            await self._client.aclose()
            self._client = None

    # ------------------------------------------------------------------
    async def _api(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self._client:
            return {"ok": False, "description": "not started"}
        try:
            response = await self._client.post(f"{self.base}/{method}", json=payload or {})
            return response.json()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "description": str(exc)}

    async def _deliver(self, method: str, payload: dict[str, Any],
                       attempts: int | None = None) -> dict[str, Any]:
        """Best-effort delivery with bounded exponential backoff.

        Never raises: a Telegram outage must not abort trade execution.
        """
        attempts = attempts or self._retry_attempts
        delay = self._retry_delay
        last: dict[str, Any] = {"ok": False, "description": "not attempted"}
        for attempt in range(1, attempts + 1):
            try:
                result = await asyncio.wait_for(
                    self._api(method, payload), timeout=self._send_timeout)
            except asyncio.TimeoutError:
                result = {"ok": False, "description": "timed out"}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "description": str(exc)}
            if result.get("ok"):
                return result
            last = result
            if attempt < attempts:
                log.warning("Telegram %s attempt %d/%d failed: %s",
                            method, attempt, attempts, result.get("description"))
                await asyncio.sleep(delay)
                delay *= 2
        log.error("Telegram %s failed after %d attempts: %s",
                  method, attempts, last.get("description"))
        return last

    async def _send(self, text: str, markup: dict | None = None) -> None:
        if not self.token or not self.allowed:
            return
        for chat_id in self.allowed:
            payload: dict[str, Any] = {
                "chat_id": chat_id,
                "text": text,
                "disable_web_page_preview": True,
            }
            if markup:
                payload["reply_markup"] = markup
            await self._deliver("sendMessage", payload)

    async def send_message(self, text: str) -> None:
        await self._send(text)

    async def send_proposal(self, p: dict[str, Any]) -> None:
        direction = p["direction"]
        emoji = "🟢" if direction == "BULL" else "🔴"
        text = (
            f"{emoji} NEW TRADING OPPORTUNITY\n\n"
            f"Instrument: {p['symbol']}\n"
            f"Direction: {direction}\n"
            f"1H trend: {p['bias']}\n"
            f"15M order block: {p['ob']['low']} – {p['ob']['high']}\n"
            f"Entry: {p['entry']}\n"
            f"Stop loss: {p['stop_loss']}\n"
            f"Take profit: {p['take_profit']} ({p['tp_source']})\n"
            f"Volume: {p['volume']}\n"
            f"Risk: {p['risk_pct']}% (${p['risk_money']})\n"
            f"Reward: ${p['reward_money']} · R:R {p['rr']}\n"
            f"ATR: {round(p['atr'], 5)} × {p['atr_mult']}\n"
            f"Volatility: {p['volatility'].get('regime')} ({p['volatility'].get('ratio')})\n"
            f"Spread: {p['spread_points']} pts\n"
            f"Confirmation: rejection + engulfing\n\n"
            f"Expires: {p['expires_at'][:19]}Z\n"
            f"ID: {p['id'][:8]}"
        )
        markup = {"inline_keyboard": [[
            {"text": "APPROVE TRADE", "callback_data": f"ap:{p['id']}"},
            {"text": "REJECT TRADE", "callback_data": f"rj:{p['id']}"},
        ]]}
        await self._send(text, markup)

    # ------------------------------------------------------------------
    async def _poll_loop(self) -> None:
        while True:
            try:
                updates = await self._api("getUpdates", {
                    "offset": self._offset,
                    "timeout": 25,
                    "allowed_updates": ["message", "callback_query"],
                })
                if not updates.get("ok"):
                    await asyncio.sleep(3)
                    continue
                for update in updates.get("result", []):
                    self._offset = max(self._offset, int(update["update_id"]) + 1)
                    try:
                        if "callback_query" in update:
                            await self._handle_callback(update["callback_query"])
                        elif "message" in update:
                            await self._handle_message(update["message"])
                    except Exception:  # noqa: BLE001
                        log.exception("Telegram update handling failed")
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("Telegram polling error")
                await asyncio.sleep(3)

    async def _handle_message(self, message: dict[str, Any]) -> None:
        user_id = int(message.get("from", {}).get("id", 0))
        chat_id = message.get("chat", {}).get("id")
        text = (message.get("text") or "").strip().lower()
        if not chat_id:
            return
        if user_id not in self.allowed:
            await self._send_to(chat_id, "⛔ Not authorized.")
            return
        if text in ("/start", "/status"):
            ov = self.service.overview()
            await self._send_to(chat_id,
                f"SMC assistant online\n"
                f"Mode: {ov['mode']} ({ov['broker']})\n"
                f"Equity: ${ov['equity']:.2f} · DD {ov['drawdown_pct']}%\n"
                f"Open: {ov['open_positions']} · Pending: {ov['pending_approvals']}\n"
                f"Risk: ${ov['aggregate_risk']} / ${ov['risk_budget']}\n"
                f"Kill switch: {'ON' if ov['kill_switch'] else 'off'}")
        elif text == "/kill":
            self.service.store.update({"kill_switch": True}, actor=f"telegram:{user_id}")
            await self._send_to(chat_id, "🛑 Kill switch ENABLED. New executions are blocked.")
        elif text == "/resume":
            self.service.store.update({"kill_switch": False}, actor=f"telegram:{user_id}")
            await self._send_to(chat_id, "✅ Kill switch disabled.")
        elif text == "/pending":
            rows = self.service.db.list_signals("PROPOSED", 10)
            if not rows:
                await self._send_to(chat_id, "No pending signals.")
            else:
                await self._send_to(chat_id, "\n".join(
                    f"{r['symbol']} {r['direction']} entry {r['entry']} "
                    f"risk ${r['risk_money']} expires {r['expires_at'][:19]}Z"
                    for r in rows
                ))
        else:
            await self._send_to(chat_id, "Commands: /status /pending /kill /resume")

    async def _send_to(self, chat_id: int, text: str) -> None:
        await self._api("sendMessage", {"chat_id": chat_id, "text": text})

    async def _handle_callback(self, callback: dict[str, Any]) -> None:
        user_id = int(callback.get("from", {}).get("id", 0))
        data = callback.get("data") or ""
        callback_id = callback.get("id")
        message = callback.get("message") or {}
        chat_id = message.get("chat", {}).get("id")

        if user_id not in self.allowed:
            await self._api("answerCallbackQuery", {
                "callback_query_id": callback_id, "text": "Not authorized", "show_alert": True})
            return

        action, _, signal_id = data.partition(":")
        if action not in ("ap", "rj") or len(signal_id) != 32:
            await self._api("answerCallbackQuery", {
                "callback_query_id": callback_id, "text": "Invalid action"})
            return

        await self._api("answerCallbackQuery", {
            "callback_query_id": callback_id, "text": "Processing…"})

        if action == "ap":
            result = await self.service.approve(signal_id, f"telegram:{user_id}")
            text = ("✅ Executed\n" + result.get("message", "")) if result.get("ok") \
                else ("❌ Not executed\n" + result.get("message", ""))
        else:
            result = self.service.reject(signal_id, f"telegram:{user_id}")
            text = "🗑 Rejected" if result.get("ok") else ("Not rejected: " + result.get("message", ""))

        if chat_id:
            original = message.get("text", "")
            await self._api("editMessageText", {
                "chat_id": chat_id,
                "message_id": message.get("message_id"),
                "text": (original + "\n\n" + text)[:4000],
                "reply_markup": {"inline_keyboard": []},
            })

    # ------------------------------------------------------------------
    async def _daily_loop(self) -> None:
        while True:
            now = datetime.now(timezone.utc)
            next_run = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
            await asyncio.sleep((next_run - now).total_seconds())
            try:
                summary = self.service.daily_summary()
                await self._send(summary)
            except Exception:  # noqa: BLE001
                log.exception("daily summary failed")
