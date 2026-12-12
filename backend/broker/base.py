"""Broker abstraction: MT5 in production, deterministic simulator for demos."""
from __future__ import annotations

from typing import Protocol, Sequence

from backend.core.models import (
    AccountSnapshot,
    Bar,
    ClosedTrade,
    Direction,
    Position,
    Quote,
    SymbolSpec,
)


class OrderResult:
    def __init__(self, ok: bool, ticket: int | None = None, price: float = 0.0,
                 message: str = "", retcode: int | None = None,
                 volume: float = 0.0) -> None:
        self.ok = ok
        self.ticket = ticket
        self.price = price
        self.message = message
        self.retcode = retcode
        # Actual filled volume reported by the broker (0.0 = unknown).
        self.volume = volume

    def __repr__(self) -> str:
        return f"OrderResult(ok={self.ok}, ticket={self.ticket}, price={self.price}, msg={self.message!r})"


class Broker(Protocol):
    name: str
    connected: bool

    def connect(self) -> bool: ...
    def shutdown(self) -> None: ...
    def account(self) -> AccountSnapshot: ...
    def symbols(self) -> list[SymbolSpec]: ...
    def spec(self, symbol: str) -> SymbolSpec | None: ...
    def rates(self, symbol: str, timeframe: str, count: int) -> list[Bar]: ...
    def tick(self, symbol: str) -> Quote | None: ...
    def place_market(self, *, signal_id: str, symbol: str, direction: Direction,
                     volume: float, stop_loss: float, take_profit: float,
                     comment: str = "") -> OrderResult: ...
    def positions(self) -> list[Position]: ...
    def close_position(self, ticket: int) -> OrderResult: ...
    def closed_trade(self, ticket: int) -> ClosedTrade | None: ...
    def advance(self) -> list[str]: ...


def resample(bars: Sequence[Bar], factor: int) -> list[Bar]:
    out: list[Bar] = []
    for i in range(0, len(bars) - factor + 1, factor):
        chunk = bars[i:i + factor]
        out.append(Bar(
            time=chunk[0].time,
            open=chunk[0].open,
            high=max(b.high for b in chunk),
            low=min(b.low for b in chunk),
            close=chunk[-1].close,
            tick_volume=sum(b.tick_volume for b in chunk),
            spread=chunk[-1].spread,
        ))
    return out
