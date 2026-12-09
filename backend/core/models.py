"""Core domain types shared by the engine, broker adapters and backtester."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Direction(str, Enum):
    BULL = "BULL"
    BEAR = "BEAR"

    @property
    def mt5_type(self) -> str:
        return "BUY" if self is Direction.BULL else "SELL"

    @property
    def opposite(self) -> "Direction":
        return Direction.BEAR if self is Direction.BULL else Direction.BULL


class Bias(str, Enum):
    BULL = "BULL"
    BEAR = "BEAR"
    NEUTRAL = "NEUTRAL"


class VolatilityRegime(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    ELEVATED = "elevated"


class OBState(str, Enum):
    FRESH = "FRESH"
    TOUCHED = "TOUCHED"
    CONFIRMED = "CONFIRMED"
    INVALIDATED = "INVALIDATED"
    MITIGATED = "MITIGATED"


class SignalStatus(str, Enum):
    PROPOSED = "PROPOSED"
    APPROVED = "APPROVED"
    EXECUTING = "EXECUTING"
    OPEN = "OPEN"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    STALE = "STALE"
    FAILED = "FAILED"
    CLOSED = "CLOSED"


TERMINAL_STATUSES = {
    SignalStatus.REJECTED,
    SignalStatus.EXPIRED,
    SignalStatus.STALE,
    SignalStatus.FAILED,
    SignalStatus.CLOSED,
}

ACTIVE_RISK_STATUSES = (
    SignalStatus.PROPOSED,
    SignalStatus.APPROVED,
    SignalStatus.EXECUTING,
    SignalStatus.OPEN,
)


@dataclass(slots=True)
class Bar:
    time: int
    open: float
    high: float
    low: float
    close: float
    tick_volume: int = 0
    spread: int = 0

    @property
    def bullish(self) -> bool:
        return self.close > self.open

    @property
    def bearish(self) -> bool:
        return self.close < self.open

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def range(self) -> float:
        return self.high - self.low


@dataclass(slots=True)
class SymbolSpec:
    symbol: str
    name: str = ""
    path: str = ""
    digits: int = 2
    point: float = 0.01
    tick_size: float = 0.01
    tick_value_loss: float = 0.01
    contract_size: float = 1.0
    volume_min: float = 0.01
    volume_step: float = 0.01
    volume_max: float = 100.0
    stops_level: int = 0
    freeze_level: int = 0
    filling_mode: int = 0
    spread_points: float = 30.0
    currency: str = "USD"
    margin_rate: float = 0.001

    @property
    def spread_price(self) -> float:
        return self.spread_points * self.point


@dataclass(slots=True)
class Swing:
    index: int
    time: int
    price: float
    kind: str  # "high" | "low"
    confirmed_index: int


@dataclass(slots=True)
class StructureEvent:
    index: int
    time: int
    kind: str  # "BOS" | "CHoCH"
    direction: Direction
    price: float
    reference_price: float


@dataclass(slots=True)
class OrderBlock:
    id: str
    symbol: str
    direction: Direction
    high: float
    low: float
    open: float
    close: float
    formed_index: int
    formed_time: int
    bos_index: int
    bos_price: float
    state: OBState = OBState.FRESH
    touched_index: int | None = None
    rejection_index: int | None = None
    mitigated: bool = False
    mitigation_time: int | None = None
    mitigation_index: int | None = None
    mitigation_price: float | None = None
    mitigation_reason: str | None = None
    structurally_invalidated: bool = False
    invalidated_time: int | None = None
    invalidated_reason: str | None = None
    consumed: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def midpoint(self) -> float:
        return (self.high + self.low) / 2

    @property
    def zone_height(self) -> float:
        return self.high - self.low

    @property
    def final_status(self) -> OBState | None:
        """Terminal lifecycle status, if one has been reached."""
        if self.state in (OBState.CONFIRMED, OBState.INVALIDATED, OBState.MITIGATED):
            return self.state
        return None

    def contains(self, price: float) -> bool:
        return self.low <= price <= self.high

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "direction": self.direction.value,
            "high": self.high,
            "low": self.low,
            "open": self.open,
            "close": self.close,
            "formed_time": self.formed_time,
            "bos_time": self.meta.get("bos_time"),
            "bos_price": self.bos_price,
            "state": self.state.value,
            "breaker": bool(self.meta.get("breaker")),
            "breaker_of": self.meta.get("breaker_of"),
            "breaker_reason": self.meta.get("breaker_reason"),
            "touched_time": self.meta.get("touched_time"),
            "rejection_time": self.meta.get("rejection_time"),
            "mitigated": self.mitigated,
            "mitigation_time": self.mitigation_time,
            "mitigation_index": self.mitigation_index,
            "mitigation_price": self.mitigation_price,
            "mitigation_reason": self.mitigation_reason,
            "structurally_invalidated": self.structurally_invalidated,
            "invalidated_time": self.invalidated_time,
            "invalidated_reason": self.invalidated_reason,
        }


@dataclass(slots=True)
class RawSignal:
    """A fully confirmed setup, before sizing / approval."""

    symbol: str
    direction: Direction
    ob: OrderBlock
    entry_ref: float
    stop_loss: float
    take_profit: float
    atr: float
    rr: float
    bias: Bias
    volatility_ratio: float
    regime: VolatilityRegime
    tp_source: str
    signal_index: int
    signal_time: int
    rejection_index: int | None
    rejection_time: int | None
    engulf_index: int
    engulf_time: int
    rejection_bar: Bar | None
    engulf_bar: Bar
    h4_reference: float | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    # Complete trend/order-block/entry mapping this signal was produced under.
    timeframes: dict[str, Any] = field(default_factory=dict)
    # Direction filter active when the signal was generated.
    trade_direction: str = "BOTH"
    # Independent entry path: "rejection" or "engulfing".
    entry_path: str = "rejection"
    # Breaker-block reversal setting active when the signal was generated.
    breaker_blocks_enabled: bool = False

    def key(self) -> str:
        return f"{self.symbol}:{self.ob.id}:{self.direction.value}"


@dataclass(slots=True)
class AccountSnapshot:
    balance: float
    equity: float
    margin: float = 0.0
    free_margin: float = 0.0
    currency: str = "USD"
    leverage: int = 1000

    def as_dict(self) -> dict[str, Any]:
        return {
            "balance": self.balance,
            "equity": self.equity,
            "margin": self.margin,
            "free_margin": self.free_margin,
            "currency": self.currency,
            "leverage": self.leverage,
        }


@dataclass(slots=True)
class Quote:
    symbol: str
    bid: float
    ask: float
    time: int
    spread_points: float = 0.0

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def spread_price(self) -> float:
        return self.ask - self.bid


@dataclass(slots=True)
class Position:
    ticket: int
    symbol: str
    direction: Direction
    volume: float
    entry: float
    sl: float
    tp: float
    open_time: int
    comment: str = ""
    magic: int = 0
    profit: float = 0.0
    current_price: float = 0.0
    close_reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ticket": self.ticket,
            "symbol": self.symbol,
            "direction": self.direction.value,
            "volume": self.volume,
            "entry": self.entry,
            "sl": self.sl,
            "tp": self.tp,
            "open_time": self.open_time,
            "comment": self.comment,
            "profit": self.profit,
            "current_price": self.current_price,
            "close_reason": self.close_reason,
        }


@dataclass(slots=True)
class ClosedTrade:
    ticket: int
    symbol: str
    direction: Direction
    volume: float
    entry: float
    exit_price: float
    pnl: float
    reason: str
    close_time: int


@dataclass(slots=True)
class Proposal:
    id: str
    symbol: str
    direction: Direction
    status: SignalStatus
    entry: float
    stop_loss: float
    take_profit: float
    volume: float
    risk_money: float
    reward_money: float
    rr: float
    atr: float
    atr_mult: float
    risk_pct: float
    spread_points: float
    bias: Bias
    ob: dict[str, Any]
    confirmation: dict[str, Any]
    tp_source: str
    volatility: dict[str, Any]
    created_at: str
    expires_at: str
    config_hash: str
    symbol_spec: dict[str, Any]
    meta: dict[str, Any] = field(default_factory=dict)
    timeframes: dict[str, Any] = field(default_factory=dict)
    trade_direction: str = "BOTH"
    breaker_blocks_enabled: bool = False

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "direction": self.direction.value,
            "status": self.status.value,
            "entry": round(self.entry, 5),
            "stop_loss": round(self.stop_loss, 5),
            "take_profit": round(self.take_profit, 5),
            "volume": self.volume,
            "risk_money": round(self.risk_money, 2),
            "reward_money": round(self.reward_money, 2),
            "rr": round(self.rr, 2),
            "atr": round(self.atr, 5),
            "atr_mult": self.atr_mult,
            "risk_pct": self.risk_pct,
            "spread_points": self.spread_points,
            "bias": self.bias.value,
            "ob": self.ob,
            "confirmation": self.confirmation,
            "tp_source": self.tp_source,
            "volatility": self.volatility,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "config_hash": self.config_hash,
            "symbol_spec": self.symbol_spec,
            "meta": self.meta,
            "timeframes": self.timeframes,
            "trade_direction": self.trade_direction,
            "breaker_blocks_enabled": self.breaker_blocks_enabled,
        }


def now_ts() -> int:
    return int(time.time())
