"""Risk-based position sizing using real instrument metadata."""
from __future__ import annotations

import math
from dataclasses import dataclass

from backend.core.models import SymbolSpec


@dataclass(slots=True)
class SizingResult:
    ok: bool
    volume: float = 0.0
    risk_money: float = 0.0
    reward_money: float = 0.0
    loss_per_lot: float = 0.0
    required_margin: float = 0.0
    reason: str = ""

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "volume": self.volume,
            "risk_money": round(self.risk_money, 2),
            "reward_money": round(self.reward_money, 2),
            "loss_per_lot": self.loss_per_lot,
            "required_margin": round(self.required_margin, 2),
            "reason": self.reason,
        }


def _decimals(step: float) -> int:
    text = f"{step:.10f}".rstrip("0")
    return len(text.split(".")[1]) if "." in text else 0


def size_position(
    *,
    entry: float,
    stop: float,
    spec: SymbolSpec,
    equity: float,
    free_margin: float,
    risk_pct: float,
    take_profit: float | None = None,
    min_free_margin_pct: float = 0.0,
    leverage: int = 1000,
) -> SizingResult:
    if equity <= 0:
        return SizingResult(False, reason="invalid equity")
    if spec.tick_size <= 0 or spec.tick_value_loss <= 0:
        return SizingResult(False, reason="invalid instrument tick metadata")
    if spec.volume_step <= 0 or spec.volume_min <= 0:
        return SizingResult(False, reason="invalid instrument volume metadata")

    distance = abs(entry - stop)
    if distance <= 0:
        return SizingResult(False, reason="zero stop distance")

    ticks = distance / spec.tick_size
    loss_per_lot = ticks * spec.tick_value_loss
    if loss_per_lot <= 0:
        return SizingResult(False, reason="invalid loss per lot")

    risk_budget = equity * risk_pct / 100.0
    raw = risk_budget / loss_per_lot
    steps = math.floor(raw / spec.volume_step + 1e-9)
    volume = round(steps * spec.volume_step, _decimals(spec.volume_step))
    if volume < spec.volume_min:
        return SizingResult(
            False,
            loss_per_lot=loss_per_lot,
            reason=f"minimum volume {spec.volume_min} would exceed risk budget "
                   f"({risk_budget:.2f} < {spec.volume_min * loss_per_lot:.2f})",
        )
    volume = min(volume, spec.volume_max)

    risk_money = volume * loss_per_lot
    if risk_money > risk_budget + 1e-6:
        return SizingResult(False, loss_per_lot=loss_per_lot,
                            reason="computed risk exceeds budget after rounding")

    reward_money = 0.0
    if take_profit is not None:
        reward_money = abs(take_profit - entry) / spec.tick_size * spec.tick_value_loss * volume

    # Conservative margin estimate: MT5's order_calc_margin is used live when available.
    required_margin = 0.0
    if leverage > 0:
        required_margin = abs(entry) * spec.contract_size * volume / leverage
    if required_margin > 0:
        remaining = free_margin - required_margin
        if remaining < equity * min_free_margin_pct / 100.0:
            return SizingResult(False, loss_per_lot=loss_per_lot,
                                required_margin=required_margin,
                                reason="insufficient free margin buffer")

    return SizingResult(
        True,
        volume=volume,
        risk_money=risk_money,
        reward_money=reward_money,
        loss_per_lot=loss_per_lot,
        required_margin=required_margin,
    )
