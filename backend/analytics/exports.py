"""CSV / JSON export helpers for backtests and trade records."""
from __future__ import annotations

import csv
import io
import json
from typing import Any, Iterable

TRADE_COLUMNS = [
    "symbol", "direction", "entry", "exit", "sl", "tp", "volume", "risk_money",
    "pnl", "r_multiple", "rr", "reason", "entry_time", "exit_time", "duration_bars",
    "ob_id", "regime", "bias", "atr", "spread_points", "penetration", "ob_age_bars",
    "engulf_body", "tp_source", "timeframe_config", "trend_tf", "ob_tf", "entry_tf",
    "trade_direction", "ob_mitigated", "mitigation_time", "mitigation_reason",
    "ob_structurally_invalidated", "invalidated_time", "invalidated_reason",
    "entry_path", "breaker_blocks_enabled",
]


def trades_csv(trades: Iterable[dict[str, Any]], columns: list[str] | None = None) -> str:
    rows = []
    for row in trades:
        flat = dict(row)
        tf = row.get("timeframes") or {}
        flat.setdefault("timeframe_config", tf.get("config"))
        flat.setdefault("trend_tf", tf.get("trend"))
        flat.setdefault("ob_tf", tf.get("order_block"))
        flat.setdefault("entry_tf", tf.get("entry"))
        rows.append(flat)
    cols = columns or TRADE_COLUMNS
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key) for key in cols})
    return buffer.getvalue()


def backtest_json(run: dict[str, Any]) -> str:
    return json.dumps(run, indent=2, default=str, sort_keys=True)


def backtest_csv(run: dict[str, Any]) -> str:
    return trades_csv(run.get("trades") or [])


def summary_json(summary: dict[str, Any]) -> str:
    return json.dumps(summary, indent=2, default=str, sort_keys=True)
