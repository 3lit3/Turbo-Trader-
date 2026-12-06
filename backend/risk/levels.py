"""Level validation shared by proposal creation and approval revalidation."""
from __future__ import annotations

from backend.config import RiskParams, StrategyParams
from backend.core.models import Direction, Quote, SymbolSpec


def rr_ratio(direction: Direction, entry: float, stop: float, target: float) -> float:
    if direction is Direction.BULL:
        risk = entry - stop
        reward = target - entry
    else:
        risk = stop - entry
        reward = entry - target
    if risk <= 0 or reward <= 0:
        return 0.0
    return reward / risk


def validate_levels(
    *,
    direction: Direction,
    entry: float,
    stop: float,
    target: float,
    atr: float,
    spec: SymbolSpec,
    quote: Quote,
    strategy: StrategyParams,
    risk: RiskParams,
) -> str | None:
    """Return a rejection reason, or None when the setup is still executable."""
    if direction is Direction.BULL:
        if not (stop < entry < target):
            return "levels not ordered for BUY"
        risk_distance = entry - stop
        reward_distance = target - entry
    else:
        if not (target < entry < stop):
            return "levels not ordered for SELL"
        risk_distance = stop - entry
        reward_distance = entry - target

    if atr <= 0:
        return "invalid ATR"
    if risk_distance < strategy.min_sl_atr * atr:
        return "stop distance below minimum ATR buffer"
    if risk_distance > strategy.max_sl_atr * atr:
        return "stop distance above maximum ATR buffer"
    if (reward_distance / risk_distance) < strategy.min_rr:
        return "reward-to-risk below minimum"

    stops_level = spec.stops_level * spec.point
    if stops_level > 0:
        if direction is Direction.BULL:
            if quote.ask - stop < stops_level or target - quote.ask < stops_level:
                return "stop/target inside broker stops level"
        else:
            if stop - quote.bid < stops_level or quote.bid - target < stops_level:
                return "stop/target inside broker stops level"

    mid = quote.mid
    if mid > 0 and risk.max_spread_pct > 0:
        spread_pct = (quote.ask - quote.bid) / mid * 100.0
        if spread_pct > risk.max_spread_pct:
            return (
                f"spread {spread_pct:.3f}% > max {risk.max_spread_pct:.3f}% "
                f"({quote.spread_points:.0f} pts)"
            )
    if risk.max_spread_points > 0 and quote.spread_points > risk.max_spread_points:
        return f"spread {quote.spread_points:.0f} pts > max {risk.max_spread_points:.0f} pts"

    if quote.ask <= 0 or quote.bid <= 0:
        return "invalid quote"

    return None


def drift_exceeded(reference_entry: float, current_entry: float, atr: float, max_atr_fraction: float) -> bool:
    if atr <= 0:
        return True
    return abs(current_entry - reference_entry) > max_atr_fraction * atr


def drift_reason(reference_entry: float, current_entry: float, atr: float,
                 max_atr_fraction: float) -> str | None:
    """Explain an excessive approval-time price move, or None when acceptable."""
    if atr <= 0:
        return "invalid ATR for the price-drift check"
    drift = abs(current_entry - reference_entry)
    tolerance = max_atr_fraction * atr
    if drift <= tolerance:
        return None
    return (
        f"price moved {drift:.5f} beyond drift tolerance {tolerance:.5f} "
        f"({max_atr_fraction:.2f} × ATR {atr:.5f})"
    )


def rejection_invalidated(direction: Direction, entry: float,
                          rejection_low: float | None,
                          rejection_high: float | None) -> str | None:
    """The confirmation candle is void once price trades through its wick."""
    if direction is Direction.BULL and rejection_low is not None and entry <= rejection_low:
        return f"price {entry:.5f} fell through the bullish rejection low {rejection_low:.5f}"
    if direction is Direction.BEAR and rejection_high is not None and entry >= rejection_high:
        return f"price {entry:.5f} rose through the bearish rejection high {rejection_high:.5f}"
    return None
