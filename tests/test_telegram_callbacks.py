"""Telegram inline approval/rejection callbacks (no network, no real trades)."""
from __future__ import annotations

import pytest

from backend.config import Settings
from backend.notifications.telegram import TelegramNotifier


class _FakeService:
    def __init__(self) -> None:
        self.events: list[tuple] = []

    async def approve(self, signal_id: str, actor: str) -> dict:
        self.events.append(("approve", signal_id, actor))
        return {"ok": True, "message": "filled"}

    def reject(self, signal_id: str, actor: str) -> dict:
        self.events.append(("reject", signal_id, actor))
        return {"ok": True, "message": "rejected"}


def _notifier() -> tuple[TelegramNotifier, _FakeService, list]:
    settings = Settings(telegram_bot_token="test-token", telegram_allowed_user_ids="42")
    notifier = TelegramNotifier(settings)
    calls: list[tuple] = []

    async def fake_api(method: str, payload: dict | None = None) -> dict:
        calls.append((method, payload))
        return {"ok": True, "result": {}}

    notifier._api = fake_api  # type: ignore[method-assign]  # noqa: SLF001
    service = _FakeService()
    notifier.service = service
    return notifier, service, calls


def _callback(user: int, data: str) -> dict:
    return {
        "from": {"id": user},
        "data": data,
        "id": "cb-1",
        "message": {"chat": {"id": user}, "message_id": 7, "text": "proposal"},
    }


def _proposal() -> dict:
    return {
        "id": "a" * 32,
        "symbol": "Volatility 30 (1s) Index",
        "direction": "BULL",
        "bias": "BULL",
        "ob": {"low": 99.0, "high": 101.0},
        "entry": 100.0,
        "stop_loss": 99.0,
        "take_profit": 103.0,
        "tp_source": "h1_swing_high",
        "volume": 1.0,
        "risk_pct": 1.0,
        "risk_money": 100.0,
        "reward_money": 300.0,
        "rr": 3.0,
        "atr": 2.0,
        "atr_mult": 0.25,
        "volatility": {"regime": "normal", "ratio": 1.0},
        "spread_points": 2.0,
        "expires_at": "2026-12-11T12:00:00+00:00",
    }


@pytest.mark.asyncio
async def test_telegram_approve_then_reject():
    notifier, service, calls = _notifier()
    signal_id = "a" * 32
    await notifier._handle_callback(_callback(42, f"ap:{signal_id}"))
    await notifier._handle_callback(_callback(42, f"rj:{signal_id}"))
    assert service.events == [
        ("approve", signal_id, "telegram:42"),
        ("reject", signal_id, "telegram:42"),
    ]
    methods = [c[0] for c in calls]
    assert "answerCallbackQuery" in methods
    assert methods.count("editMessageText") == 2


@pytest.mark.asyncio
async def test_telegram_unauthorized_user_cannot_approve():
    notifier, service, calls = _notifier()
    await notifier._handle_callback(_callback(7, "ap:" + "b" * 32))
    assert service.events == []
    assert any(m == "answerCallbackQuery" and p.get("text") == "Not authorized"
               for m, p in calls)


@pytest.mark.asyncio
async def test_telegram_rejects_malformed_callback():
    notifier, service, calls = _notifier()
    await notifier._handle_callback(_callback(42, "ap:short"))
    assert service.events == []
    assert any(m == "answerCallbackQuery" and p.get("text") == "Invalid action"
               for m, p in calls)


@pytest.mark.asyncio
async def test_manual_proposal_keeps_approval_buttons():
    notifier, _, calls = _notifier()
    await notifier.send_proposal(_proposal())

    method, payload = calls[-1]
    assert method == "sendMessage"
    assert "NEW TRADING OPPORTUNITY" in payload["text"]
    buttons = payload["reply_markup"]["inline_keyboard"][0]
    assert buttons[0]["text"] == "APPROVE TRADE"
    assert buttons[1]["text"] == "REJECT TRADE"
    assert buttons[0]["callback_data"] == "ap:" + "a" * 32
    assert buttons[1]["callback_data"] == "rj:" + "a" * 32


@pytest.mark.asyncio
async def test_send_retries_transient_failures():
    notifier, _, calls = _notifier()
    notifier._retry_delay = 0  # noqa: SLF001
    remaining = {"n": 2}

    async def flaky(method: str, payload: dict | None = None) -> dict:
        calls.append((method, payload))
        if remaining["n"] > 0:
            remaining["n"] -= 1
            return {"ok": False, "description": "timeout"}
        return {"ok": True, "result": {}}

    notifier._api = flaky  # type: ignore[method-assign]  # noqa: SLF001
    await notifier.send_message("hello")
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_send_gives_up_without_raising():
    notifier, _, calls = _notifier()
    notifier._retry_delay = 0  # noqa: SLF001

    async def down(method: str, payload: dict | None = None) -> dict:
        calls.append((method, payload))
        return {"ok": False, "description": "down"}

    notifier._api = down  # type: ignore[method-assign]  # noqa: SLF001
    await notifier.send_message("hello")  # must not raise
    assert len(calls) == 3
