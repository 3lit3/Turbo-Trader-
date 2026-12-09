"""Signal-time diagnostics.

Only values that exist at the confirmation close are captured. Nothing here
reconstructs a historical value that was not recorded.
"""
from __future__ import annotations

from typing import Any

from backend.config import StrategyParams
from backend.core.models import Bar, RawSignal
from backend.strategy.timeframes import resolve


def wick_ratio(bar: Bar, lower: bool) -> float:
    if bar.range <= 0:
        return 0.0
    if lower:
        return (min(bar.open, bar.close) - bar.low) / bar.range
    return (bar.high - max(bar.open, bar.close)) / bar.range


def signal_diagnostics(signal: RawSignal, params: StrategyParams) -> dict[str, Any]:
    ob = signal.ob
    rejection = signal.rejection_bar
    engulf = signal.engulf_bar
    lower = signal.direction.value == "BULL"
    timeframes = signal.timeframes or resolve(params.timeframe_config).as_dict()
    return {
        "timeframes": {
            "trend": timeframes["trend"],
            "order_block": timeframes["order_block"],
            "entry": timeframes["entry"],
        },
        "timeframe_config": timeframes["config"],
        "trade_direction": getattr(params, "trade_direction", "BOTH"),
        "breaker_blocks_enabled": getattr(params, "breaker_blocks_enabled", False),
        "h1_trend": signal.bias.value,
        "direction": signal.direction.value,
        "order_block": {
            "high": ob.high,
            "low": ob.low,
            "mid": ob.midpoint,
            "height": ob.zone_height,
            "formed_time": ob.formed_time,
            "bos_time": ob.meta.get("bos_time"),
            "age_bars_m15": signal.meta.get("ob_age_bars"),
            "mitigated": ob.mitigated,
            "mitigation_time": ob.mitigation_time,
            "mitigation_reason": ob.mitigation_reason,
            "structurally_invalidated": ob.structurally_invalidated,
            "invalidated_time": ob.invalidated_time,
            "invalidated_reason": ob.invalidated_reason,
            "state": ob.state.value,
            "breaker": bool(ob.meta.get("breaker")),
            "breaker_of": ob.meta.get("breaker_of"),
            "valid_at_signal": (ob.state.value not in ("INVALIDATED", "MITIGATED")
                                and not ob.structurally_invalidated),
        },
        "rejection": {
            "time": rejection.time,
            "open": rejection.open,
            "high": rejection.high,
            "low": rejection.low,
            "close": rejection.close,
            "body": rejection.body,
            "range": rejection.range,
            "wick_ratio": round(wick_ratio(rejection, lower=lower), 4),
            "penetration_pct": signal.meta.get("penetration"),
        } if rejection is not None else None,
        "entry_path": signal.entry_path,
        "engulfing": {
            "time": engulf.time,
            "open": engulf.open,
            "high": engulf.high,
            "low": engulf.low,
            "close": engulf.close,
            "body": engulf.body,
            "range": engulf.range,
        },
        "atr": signal.atr,
        "atr_period": params.atr_period,
        "volatility_regime": signal.regime.value,
        "volatility_ratio": round(signal.volatility_ratio, 4),
        "stop_buffer_mult": signal.meta.get("sl_buffer_mult"),
        "atr_sl_buffer_enabled": params.atr_sl_buffer_enabled,
        "atr_vol_filter_enabled": params.atr_vol_filter_enabled,
        "tp_source": signal.tp_source,
        "min_rr": params.min_rr,
        "signal_time": signal.signal_time,
    }
