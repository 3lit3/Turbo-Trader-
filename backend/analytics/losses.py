"""Deterministic loss diagnostics.

Each category is only emitted when the recorded trade data contains the
evidence quoted in its explanation. ``confirmed`` means the evidence is direct
(recorded value); ``possible`` means it is an inference from recorded values.
A trade may have several contributing factors, and may remain unclassified.
"""
from __future__ import annotations

from typing import Any, Iterable

CATEGORIES: dict[str, str] = {
    "trend_alignment_failure": "Trend alignment failure",
    "order_block_invalidation": "Order-block invalidation",
    "insufficient_rejection": "Insufficient rejection",
    "weak_engulfing": "Weak engulfing confirmation",
    "late_entry": "Late entry",
    "stop_loss_distance": "Stop-loss distance issue",
    "target_not_reached": "Target not reached",
    "spread_execution": "Spread or execution issue",
    "volatility": "Volatility-related failure",
    "unclassified": "Other / unclassified",
}

#: Spread above this fraction of price is treated as a possible execution drag.
SPREAD_DRAG_PCT = 0.05


def _entry(category: str, confidence: str, explanation: str,
           evidence: dict[str, Any]) -> dict[str, Any]:
    return {
        "category": category,
        "label": CATEGORIES[category],
        "confidence": confidence,
        "explanation": explanation,
        "evidence": evidence,
    }


def classify_loss(trade: dict[str, Any]) -> list[dict[str, Any]]:
    """Classify one closed losing trade from recorded evidence only."""
    pnl = trade.get("pnl")
    if pnl is None or float(pnl) > 0:
        return []

    out: list[dict[str, Any]] = []
    direction = trade.get("direction")
    bias = trade.get("bias")
    entry = trade.get("entry")
    sl = trade.get("sl")
    exit_price = trade.get("exit")
    atr = trade.get("atr") or 0.0
    ob_low, ob_high = trade.get("ob_low"), trade.get("ob_high")
    # Entry path is recorded per trade. Legacy rows without it keep the old
    # (path-agnostic) heuristics; a rejection entry is never judged as an
    # engulfing entry and vice versa.
    entry_path = trade.get("entry_path")

    if bias and direction and bias != direction:
        out.append(_entry(
            "trend_alignment_failure", "confirmed",
            f"Signal direction {direction} did not align with the recorded 1H trend {bias}.",
            {"bias": bias, "direction": direction},
        ))

    if exit_price is not None and ob_low is not None and ob_high is not None \
            and trade.get("exit_reason") not in ("SL", None):
        beyond = (direction == "BULL" and exit_price < ob_low) or \
                 (direction == "BEAR" and exit_price > ob_high)
        if beyond:
            out.append(_entry(
                "order_block_invalidation", "confirmed",
                f"Exit {exit_price:.5f} finished beyond the order block "
                f"[{ob_low:.5f}, {ob_high:.5f}].",
                {"exit": exit_price, "ob_low": ob_low, "ob_high": ob_high},
            ))

    penetration = trade.get("penetration")
    if (penetration is not None and penetration < 0.65
            and entry_path in (None, "rejection")):
        out.append(_entry(
            "insufficient_rejection", "possible",
            f"Rejection wick penetrated only {penetration:.1%} of the order block "
            f"(minimum accepted is 50%).",
            {"penetration": penetration},
        ))

    engulf_body = trade.get("engulf_body")
    rejection_body = trade.get("rejection_body")
    if engulf_body is not None and atr and engulf_body < 0.5 * atr \
            and entry_path in (None, "engulfing"):
        out.append(_entry(
            "weak_engulfing", "possible",
            f"Engulfing body {engulf_body:.5f} is only "
            f"{engulf_body / atr:.2f}x ATR ({atr:.5f}).",
            {"engulf_body": engulf_body, "atr": atr},
        ))
    elif (engulf_body is not None and rejection_body
          and engulf_body <= 1.2 * rejection_body
          and entry_path in (None, "engulfing")):
        out.append(_entry(
            "weak_engulfing", "possible",
            f"Engulfing body {engulf_body:.5f} barely exceeds the rejection body "
            f"{rejection_body:.5f}.",
            {"engulf_body": engulf_body, "rejection_body": rejection_body},
        ))

    if entry is not None and atr and ob_low is not None and ob_high is not None:
        if direction == "BULL":
            distance = (entry - ob_high) / atr
        else:
            distance = (ob_low - entry) / atr
        if distance > 1.0:
            out.append(_entry(
                "late_entry", "possible",
                f"Entry was {distance:.2f}x ATR away from the order block.",
                {"distance_atr": round(distance, 3)},
            ))

    if entry is not None and sl is not None and atr:
        ratio = abs(entry - sl) / atr
        if ratio > 2.0 or ratio < 0.5:
            out.append(_entry(
                "stop_loss_distance", "possible",
                f"Stop distance was {ratio:.2f}x ATR "
                f"({'wide' if ratio > 2 else 'tight'} relative to the 0.5-2.0 range).",
                {"sl_distance_atr": round(ratio, 3)},
            ))

    r_multiple = trade.get("r_multiple")
    rr = trade.get("rr_at_signal")
    if r_multiple is not None and r_multiple < 0:
        if trade.get("exit_reason") in ("manual", "EOD"):
            out.append(_entry(
                "target_not_reached", "possible",
                f"Closed manually at {r_multiple:+.2f}R before the target.",
                {"r_multiple": r_multiple, "exit_reason": trade.get("exit_reason")},
            ))
        elif trade.get("exit_reason") == "SL" and rr and rr >= 3.0:
            out.append(_entry(
                "target_not_reached", "possible",
                f"Target was {rr:.2f}R away and the trade stopped first.",
                {"rr_at_signal": rr, "r_multiple": r_multiple},
            ))

    spread_points, point = trade.get("spread_points"), trade.get("point")
    if spread_points is not None and point and entry:
        spread_pct = spread_points * point / entry * 100.0
        if spread_pct > SPREAD_DRAG_PCT:
            out.append(_entry(
                "spread_execution", "possible",
                f"Entry spread was {spread_pct:.3f}% of price "
                f"({spread_points:.0f} points).",
                {"spread_pct": round(spread_pct, 4), "spread_points": spread_points},
            ))

    regime = trade.get("regime")
    if regime in ("elevated", "low"):
        out.append(_entry(
            "volatility", "possible",
            f"Volatility regime at signal time was {regime}.",
            {"regime": regime, "ratio": trade.get("volatility_ratio")},
        ))

    if not out:
        out.append(_entry(
            "unclassified", "possible",
            "No recorded diagnostic explains this loss; left unclassified.",
            {"exit_reason": trade.get("exit_reason"), "r_multiple": r_multiple},
        ))
    return out


def summarize_losses(trades: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = [t for t in trades if t.get("pnl") is not None and float(t["pnl"]) <= 0]
    buckets: dict[str, list[dict[str, Any]]] = {key: [] for key in CATEGORIES}
    explained: list[dict[str, Any]] = []
    for trade in rows:
        labels = classify_loss(trade)
        for label in labels:
            buckets[label["category"]].append({**trade, "classification": label})
        explained.append({
            "id": trade.get("id"),
            "symbol": trade.get("symbol"),
            "direction": trade.get("direction"),
            "pnl": trade.get("pnl"),
            "r_multiple": trade.get("r_multiple"),
            "exit_reason": trade.get("exit_reason"),
            "classifications": labels,
        })

    total = len(rows)
    categories = []
    for key, label in CATEGORIES.items():
        items = buckets[key]
        if not items:
            continue
        categories.append({
            "category": key,
            "label": label,
            "count": len(items),
            "pct_of_losses": round(100.0 * len(items) / total, 2) if total else 0.0,
            "net_loss": round(sum(float(i["pnl"]) for i in items), 2),
            "avg_r": round(
                sum(float(i["r_multiple"]) for i in items if i.get("r_multiple") is not None)
                / len([i for i in items if i.get("r_multiple") is not None]), 3
            ) if any(i.get("r_multiple") is not None for i in items) else 0.0,
            "by_instrument": _group(items, "symbol"),
            "by_direction": _group(items, "direction"),
            "confirmed": len([i for i in items if i["classification"]["confidence"] == "confirmed"]),
            "possible": len([i for i in items if i["classification"]["confidence"] == "possible"]),
        })
    categories.sort(key=lambda c: (-c["count"], c["category"]))
    return {
        "total_losses": total,
        "categories": categories,
        "trades": explained,
        "note": "Multiple factors may apply to one trade; percentages can sum above 100%.",
    }


def _group(items: list[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for item in items:
        name = str(item.get(key) or "unknown")
        g = out.setdefault(name, {"count": 0, "net_loss": 0.0, "r_sum": 0.0, "r_n": 0})
        g["count"] += 1
        g["net_loss"] = round(g["net_loss"] + float(item["pnl"]), 2)
        if item.get("r_multiple") is not None:
            g["r_sum"] += float(item["r_multiple"])
            g["r_n"] += 1
    for g in out.values():
        g["avg_r"] = round(g["r_sum"] / g["r_n"], 3) if g["r_n"] else 0.0
        del g["r_sum"], g["r_n"]
    return out
