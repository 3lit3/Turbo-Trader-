"""Performance metrics over closed trades.

Every function is pure and works on normalized trade dicts
(:func:`normalize_signal` for live records, :func:`normalize_backtest_trade`
for backtest records). Historical equity is reconstructed from realized
results only - intratrade equity was never recorded and is not invented.
"""
from __future__ import annotations

from datetime import datetime, timezone
from statistics import mean
from typing import Any, Callable, Iterable

SESSIONS = (
    ("asia", 0, 8),
    ("london", 8, 13),
    ("newyork", 13, 21),
    ("late", 21, 24),
)

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _f(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def normalize_signal(row: dict[str, Any]) -> dict[str, Any]:
    """Flatten one signals-table row into a diagnostic trade record."""
    payload = row.get("payload") or {}
    confirmation = payload.get("confirmation") or {}
    rejection = confirmation.get("rejection") or {}
    engulfing = confirmation.get("engulfing") or {}
    ob = payload.get("ob") or {}
    meta = payload.get("meta") or {}
    volatility = payload.get("volatility") or {}
    spec = payload.get("symbol_spec") or {}
    risk = _f(row.get("risk_money"))
    pnl = _f(row.get("pnl"))
    opened = parse_time(row.get("opened_at"))
    closed = parse_time(row.get("closed_at"))
    return {
        "id": row.get("id"),
        "source": "live",
        "symbol": row.get("symbol"),
        "direction": row.get("direction"),
        "status": row.get("status"),
        "signal_time": parse_time(payload.get("meta", {}).get("signal_time"))
                       or parse_time(row.get("created_at")),
        "created_at": parse_time(row.get("created_at")),
        "opened_at": opened,
        "closed_at": closed,
        "duration_hours": ((closed - opened).total_seconds() / 3600.0)
                          if (closed and opened) else None,
        "entry_requested": _f(payload.get("entry")),
        "entry": _f(row.get("entry")),
        "sl": _f(row.get("sl")),
        "tp": _f(row.get("tp")),
        "exit": _f(row.get("close_price")),
        "volume": _f(row.get("volume")),
        "risk_money": risk,
        "pnl": pnl,
        "r_multiple": (pnl / risk) if (pnl is not None and risk) else None,
        "exit_reason": row.get("close_reason"),
        "error": row.get("error"),
        "bias": payload.get("bias"),
        "regime": volatility.get("regime"),
        "volatility_ratio": _f(volatility.get("ratio")),
        "atr": _f(payload.get("atr")),
        "spread_points": _f(payload.get("spread_points")),
        "point": _f(spec.get("point")),
        "rr_at_signal": _f(payload.get("rr")),
        "tp_source": payload.get("tp_source"),
        "ob_low": _f(ob.get("low")),
        "ob_high": _f(ob.get("high")),
        "ob_formed_time": ob.get("formed_time"),
        "ob_state_at_signal": ob.get("state"),
        "ob_mitigated": bool(ob.get("mitigated")),
        "mitigation_time": ob.get("mitigation_time"),
        "mitigation_reason": ob.get("mitigation_reason"),
        "ob_structurally_invalidated": bool(ob.get("structurally_invalidated")),
        "invalidated_time": ob.get("invalidated_time"),
        "invalidated_reason": ob.get("invalidated_reason"),
        "ob_age_bars": meta.get("ob_age_bars"),
        "penetration": _f(meta.get("penetration")),
        "sl_buffer_mult": _f(meta.get("sl_buffer_mult")),
        "rejection_time": rejection.get("time"),
        "rejection": rejection,
        "engulf_time": engulfing.get("time"),
        "engulfing": engulfing,
        "engulf_body": _f(engulfing.get("body")),
        "rejection_body": _f(rejection.get("body")),
        "diagnostics": payload.get("diagnostics") or meta.get("diagnostics") or {},
        "entry_path": confirmation.get("type") or meta.get("entry_path"),
        "timeframes": payload.get("timeframes")
                      or (meta.get("diagnostics") or {}).get("timeframes"),
        "trade_direction": (payload.get("trade_direction")
                            or (meta.get("diagnostics") or {}).get("trade_direction")),
        "breaker_blocks_enabled": (
            payload.get("breaker_blocks_enabled")
            if payload.get("breaker_blocks_enabled") is not None
            else (meta.get("diagnostics") or {}).get("breaker_blocks_enabled")),
    }


def normalize_backtest_trade(trade: dict[str, Any]) -> dict[str, Any]:
    entry_time = trade.get("entry_time")
    exit_time = trade.get("exit_time")
    return {
        "id": f"bt:{trade.get('ob_id')}:{entry_time}",
        "source": "backtest",
        "symbol": trade.get("symbol"),
        "direction": trade.get("direction"),
        "status": "CLOSED",
        "signal_time": _dt(entry_time),
        "created_at": _dt(entry_time),
        "opened_at": _dt(entry_time),
        "closed_at": _dt(exit_time),
        "duration_hours": ((exit_time - entry_time) / 3600.0)
                          if (entry_time and exit_time) else None,
        "entry_requested": _f(trade.get("entry_requested")),
        "entry": _f(trade.get("entry")),
        "sl": _f(trade.get("sl")),
        "tp": _f(trade.get("tp")),
        "exit": _f(trade.get("exit")),
        "volume": _f(trade.get("volume")),
        "risk_money": _f(trade.get("risk_money")),
        "pnl": _f(trade.get("pnl")),
        "r_multiple": _f(trade.get("r_multiple")),
        "exit_reason": trade.get("reason"),
        "bias": trade.get("bias"),
        "regime": trade.get("regime"),
        "atr": _f(trade.get("atr")),
        "spread_points": _f(trade.get("spread_points")),
        "point": _f(trade.get("point")),
        "rr_at_signal": _f(trade.get("rr")),
        "tp_source": trade.get("tp_source"),
        "ob_low": _f(trade.get("ob_low")),
        "ob_high": _f(trade.get("ob_high")),
        "ob_age_bars": trade.get("ob_age_bars"),
        "ob_mitigated": bool(trade.get("ob_mitigated")),
        "mitigation_time": _dt(trade.get("mitigation_time"))
                           if isinstance(trade.get("mitigation_time"), int) else trade.get("mitigation_time"),
        "mitigation_reason": trade.get("mitigation_reason"),
        "ob_structurally_invalidated": bool(trade.get("ob_structurally_invalidated")),
        "invalidated_time": _dt(trade.get("invalidated_time"))
                            if isinstance(trade.get("invalidated_time"), int) else trade.get("invalidated_time"),
        "invalidated_reason": trade.get("invalidated_reason"),
        "penetration": _f(trade.get("penetration")),
        "engulf_body": _f(trade.get("engulf_body")),
        "entry_path": trade.get("entry_path"),
        "diagnostics": trade.get("diagnostics") or {},
        "timeframes": trade.get("timeframes"),
        "trade_direction": trade.get("trade_direction"),
        "breaker_blocks_enabled": trade.get("breaker_blocks_enabled"),
    }


def _dt(epoch: int | None) -> datetime | None:
    if not epoch:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------
def performance(trades: Iterable[dict[str, Any]], initial_balance: float = 0.0) -> dict[str, Any]:
    rows = [t for t in trades if t.get("pnl") is not None]
    pnls = [float(t["pnl"]) for t in rows]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    rs = [float(t["r_multiple"]) for t in rows if t.get("r_multiple") is not None]
    curve = equity_curve(rows, initial_balance)
    dd = drawdown_stats(curve)
    durations = [t["duration_hours"] for t in rows if t.get("duration_hours") is not None]
    return {
        "trades": len(rows),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(100.0 * len(wins) / len(rows), 2) if rows else 0.0,
        "net": round(sum(pnls), 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "profit_factor": (round(gross_profit / gross_loss, 2)
                          if gross_loss > 0 else (None if not gross_profit else 99.99)),
        "expectancy_money": round(mean(pnls), 2) if pnls else 0.0,
        "expectancy_r": round(mean(rs), 3) if rs else 0.0,
        "avg_r": round(mean(rs), 3) if rs else 0.0,
        "avg_win": round(mean(wins), 2) if wins else 0.0,
        "avg_loss": round(mean(losses), 2) if losses else 0.0,
        "max_drawdown": dd["max_drawdown"],
        "max_drawdown_pct": dd["max_drawdown_pct"],
        "avg_duration_hours": round(mean(durations), 2) if durations else 0.0,
        "max_consecutive_losses": max_consecutive_losses(rows),
        "longest_recovery_hours": dd["longest_recovery_hours"],
    }


def _ordered(trades: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [t for t in trades if t.get("pnl") is not None]
    return sorted(rows, key=lambda t: (t.get("closed_at") or t.get("signal_time")
                                      or datetime.min.replace(tzinfo=timezone.utc)))


def equity_curve(trades: Iterable[dict[str, Any]], initial_balance: float = 0.0) -> list[dict[str, Any]]:
    """Realized balance curve (equity == balance for closed trades)."""
    points = [{"time": None, "equity": round(initial_balance, 2),
               "balance": round(initial_balance, 2), "drawdown": 0.0}]
    equity = float(initial_balance)
    peak = equity
    for trade in _ordered(trades):
        equity += float(trade["pnl"])
        peak = max(peak, equity)
        when = trade.get("closed_at") or trade.get("signal_time")
        points.append({
            "time": when.isoformat() if when else None,
            "equity": round(equity, 2),
            "balance": round(equity, 2),
            "drawdown": round(equity - peak, 2),
            "trade_id": trade.get("id"),
        })
    return points


def drawdown_stats(curve: list[dict[str, Any]]) -> dict[str, Any]:
    peak = float("-inf")
    peak_time = None
    max_dd = 0.0
    max_dd_pct = 0.0
    longest = 0.0
    for point in curve:
        equity = point["equity"]
        if equity > peak:
            if peak_time is not None and point.get("time"):
                start = parse_time(peak_time)
                end = parse_time(point["time"])
                if start and end:
                    longest = max(longest, (end - start).total_seconds() / 3600.0)
            peak = equity
            peak_time = point.get("time")
        dd = peak - equity
        if dd > max_dd:
            max_dd = dd
            max_dd_pct = 100.0 * dd / peak if peak > 0 else 0.0
    return {
        "max_drawdown": round(max_dd, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "longest_recovery_hours": round(longest, 2),
        "drawdown_curve": [
            {"time": p.get("time"), "drawdown": p.get("drawdown", 0.0)} for p in curve
        ],
    }


def max_consecutive_losses(trades: Iterable[dict[str, Any]]) -> int:
    worst = current = 0
    for trade in _ordered(trades):
        if float(trade["pnl"]) <= 0:
            current += 1
            worst = max(worst, current)
        else:
            current = 0
    return worst


def bucket(trades: Iterable[dict[str, Any]],
           key: Callable[[dict[str, Any]], Any]) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for trade in trades:
        groups.setdefault(str(key(trade)), []).append(trade)
    return {name: performance(rows) for name, rows in sorted(groups.items())}


def by_instrument(trades: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return bucket(trades, lambda t: t.get("symbol") or "unknown")


def by_direction(trades: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return bucket(trades, lambda t: t.get("direction") or "unknown")


def by_regime(trades: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return bucket(trades, lambda t: t.get("regime") or "unknown")


def by_hour(trades: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return bucket(trades, lambda t: _hour(t))


def by_weekday(trades: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return bucket(trades, lambda t: _weekday(t))


def by_session(trades: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return bucket(trades, lambda t: session_of(_hour(t)))


def _entry_time(trade: dict[str, Any]) -> datetime | None:
    return trade.get("opened_at") or trade.get("signal_time") or trade.get("created_at")


def _hour(trade: dict[str, Any]) -> str:
    when = _entry_time(trade)
    return f"{when.hour:02d}:00" if when else "unknown"


def _weekday(trade: dict[str, Any]) -> str:
    when = _entry_time(trade)
    return WEEKDAYS[when.weekday()] if when else "unknown"


def session_of(hour_label: str) -> str:
    if not hour_label or hour_label == "unknown":
        return "unknown"
    hour = int(hour_label[:2])
    for name, start, end in SESSIONS:
        if start <= hour < end:
            return name
    return "unknown"


def time_analysis(trades: Iterable[dict[str, Any]], min_sample: int = 20) -> dict[str, Any]:
    rows = list(trades)
    out = {}
    for name, data in (("by_hour", by_hour(rows)), ("by_weekday", by_weekday(rows)),
                       ("by_session", by_session(rows))):
        for stats in data.values():
            stats["reliable"] = stats["trades"] >= min_sample
        out[name] = data
    return out


def setup_quality(trades: Iterable[dict[str, Any]], min_sample: int = 20) -> dict[str, Any]:
    rows = list(trades)

    def bucketize(key: Callable[[dict], Any]) -> dict[str, dict[str, Any]]:
        data = bucket(rows, key)
        for stats in data.values():
            stats["reliable"] = stats["trades"] >= min_sample
        return data

    def penetration(t: dict) -> str:
        value = t.get("penetration")
        if value is None:
            return "unknown"
        if value < 0.5:
            return "<50%"
        if value < 0.65:
            return "50-65%"
        if value < 0.8:
            return "65-80%"
        return ">=80%"

    def engulf_ratio(t: dict) -> str:
        body = t.get("engulf_body")
        if body is None:
            return "unknown"
        atr = t.get("atr") or 0
        ratio = body / atr if atr else 0
        if ratio < 0.5:
            return "<0.5 ATR"
        if ratio < 1.0:
            return "0.5-1 ATR"
        return ">=1 ATR"

    def ob_age(t: dict) -> str:
        age = t.get("ob_age_bars")
        if age is None:
            return "unknown"
        if age <= 5:
            return "<=5"
        if age <= 15:
            return "6-15"
        return ">15"

    def entry_distance(t: dict) -> str:
        entry, atr = t.get("entry"), t.get("atr")
        ob_high, ob_low = t.get("ob_high"), t.get("ob_low")
        if None in (entry, atr, ob_high, ob_low) or not atr:
            return "unknown"
        if t.get("direction") == "BULL":
            distance = (entry - ob_high) / atr
        else:
            distance = (ob_low - entry) / atr
        if distance <= 0:
            return "inside zone"
        if distance < 0.5:
            return "0-0.5 ATR"
        if distance < 1.0:
            return "0.5-1 ATR"
        return ">=1 ATR"

    def sl_distance(t: dict) -> str:
        entry, sl, atr = t.get("entry"), t.get("sl"), t.get("atr")
        if None in (entry, sl, atr) or not atr:
            return "unknown"
        ratio = abs(entry - sl) / atr
        if ratio < 0.5:
            return "<0.5 ATR"
        if ratio < 1.0:
            return "0.5-1 ATR"
        if ratio < 2.0:
            return "1-2 ATR"
        return ">=2 ATR"

    return {
        "by_penetration": bucketize(penetration),
        "by_engulf_body": bucketize(engulf_ratio),
        "by_ob_age": bucketize(ob_age),
        "by_entry_distance": bucketize(entry_distance),
        "by_sl_distance": bucketize(sl_distance),
        "by_atr": bucketize(lambda t: _atr_bucket(t.get("atr"))),
        "note": "Analysis only: no thresholds are changed automatically.",
    }


def _atr_bucket(atr: Any) -> str:
    value = _f(atr)
    if value is None:
        return "unknown"
    if value <= 0:
        return "unknown"
    # Relative buckets are instrument-specific; expose the raw magnitude class.
    if value < 10:
        return "<10"
    if value < 100:
        return "10-100"
    if value < 1000:
        return "100-1000"
    return ">=1000"


def daily_weekly(trades: Iterable[dict[str, Any]]) -> dict[str, Any]:
    def day(t: dict) -> str:
        when = t.get("closed_at") or _entry_time(t)
        return when.strftime("%Y-%m-%d") if when else "unknown"

    def week(t: dict) -> str:
        when = t.get("closed_at") or _entry_time(t)
        if not when:
            return "unknown"
        year, week_no, _ = when.isocalendar()
        return f"{year}-W{week_no:02d}"

    return {"daily": bucket(trades, day), "weekly": bucket(trades, week)}


def aggregate(trades: Iterable[dict[str, Any]], *, min_sample: int = 20,
              initial_balance: float = 0.0) -> dict[str, Any]:
    rows = list(trades)
    curve = equity_curve(rows, initial_balance)
    return {
        "overall": performance(rows, initial_balance),
        "by_instrument": by_instrument(rows),
        "by_direction": by_direction(rows),
        "by_regime": by_regime(rows),
        "setup_quality": setup_quality(rows, min_sample),
        "time": time_analysis(rows, min_sample),
        "daily_weekly": daily_weekly(rows),
        "equity_curve": curve,
        "drawdown": drawdown_stats(curve),
        "min_sample": min_sample,
    }
