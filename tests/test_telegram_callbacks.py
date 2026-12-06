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
