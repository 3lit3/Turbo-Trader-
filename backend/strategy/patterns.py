"""Formal candlestick definitions used by the strategy.

All functions take *closed* bars. Definitions are deliberately strict and every
threshold is configurable through StrategyParams.
"""
from __future__ import annotations

from backend.config import StrategyParams
from backend.core.models import Bar, Direction, OrderBlock, VolatilityRegime


def _wick_ratio(bar: Bar, lower: bool) -> float:
    rng = bar.range
    if rng <= 0:
        return 0.0
    if lower:
        return (min(bar.open, bar.close) - bar.low) / rng
    return (bar.high - max(bar.open, bar.close)) / rng


def _close_location(bar: Bar) -> float:
    """0 at the low, 1 at the high."""
    rng = bar.range
    if rng <= 0:
        return 0.5
    return (bar.close - bar.low) / rng


def penetration_ratio(bar: Bar, ob: OrderBlock) -> float:
    """How deep a rejection wick reaches into the order block (0..1+).

    Measured against the complete height of the zone, so an order block from
    100 to 110 is 50% penetrated by a bearish upper wick reaching 105 and by a
    bullish lower wick reaching 105.
    """
    height = ob.zone_height
    if height <= 0:
        return 0.0
    if ob.direction is Direction.BULL:
        return (ob.high - bar.low) / height
    return (bar.high - ob.low) / height


def is_rejection(bar: Bar, ob: OrderBlock, params: StrategyParams) -> bool:
    """Rejection candle forming at the order block."""
    rng = bar.range
    if rng <= 0:
        return False
    if bar.body > params.reject_max_body_ratio * rng:
        return False
    if penetration_ratio(bar, ob) < params.reject_min_penetration:
        return False

    if ob.direction is Direction.BULL:
        if bar.low > ob.high:
            return False
        if bar.close < ob.low:
            return False
        if params.require_rejection_body and not bar.bullish:
            return False
        if _wick_ratio(bar, lower=True) < params.reject_wick_ratio:
            return False
        if _close_location(bar) < params.reject_close_location:
            return False
        return True

    if bar.high < ob.low:
        return False
    if bar.close > ob.high:
        return False
    if params.require_rejection_body and not bar.bearish:
        return False
    if _wick_ratio(bar, lower=False) < params.reject_wick_ratio:
        return False
    if _close_location(bar) > (1.0 - params.reject_close_location):
        return False
    return True


def is_engulfing(bar: Bar, rejection: Bar, ob: OrderBlock, params: StrategyParams) -> bool:
    """Body-engulfing confirmation, optionally closing beyond the rejection wick."""
    if bar.body <= 0 or rejection.body <= 0:
        return False

    if ob.direction is Direction.BULL:
        if not bar.bullish:
            return False
        if bar.close < ob.low:
            return False
        if bar.open > max(rejection.open, rejection.close):
            return False
        if bar.close < max(rejection.open, rejection.close):
            return False
        if bar.body <= rejection.body:
            return False
        if params.engulf_close_beyond_high and bar.close <= rejection.high:
            return False
        return True

    if not bar.bearish:
        return False
    if bar.close > ob.high:
        return False
    if bar.open < min(rejection.open, rejection.close):
        return False
    if bar.close > min(rejection.open, rejection.close):
        return False
    if bar.body <= rejection.body:
        return False
    if params.engulf_close_beyond_high and bar.close >= rejection.low:
        return False
    return True


def volatility_regime(ratio: float | None, params: StrategyParams) -> VolatilityRegime | None:
    if ratio is None:
        return None
    if ratio < params.vol_low_threshold:
        return VolatilityRegime.LOW
    if ratio > params.vol_high_threshold:
        return VolatilityRegime.ELEVATED
    return VolatilityRegime.NORMAL


def volatility_allowed(regime: VolatilityRegime | None, params: StrategyParams) -> bool:
    """ATR volatility gate; the toggle only gates signals, never detection."""
    if not params.atr_vol_filter_enabled:
        return True
    return regime is not None and regime.value in params.allowed_volatility
