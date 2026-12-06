"""Notification interface (Telegram implements this)."""
from __future__ import annotations

from typing import Any, Protocol


class Notifier(Protocol):
    async def start(self, service: Any) -> None: ...
    async def stop(self) -> None: ...
    async def send_proposal(self, proposal: dict[str, Any]) -> None: ...
    async def send_message(self, text: str) -> None: ...


class NullNotifier:
    async def start(self, service: Any) -> None:  # noqa: ARG002
        return None

    async def stop(self) -> None:
        return None

    async def send_proposal(self, proposal: dict[str, Any]) -> None:  # noqa: ARG002
        return None

    async def send_message(self, text: str) -> None:  # noqa: ARG002
        return None
