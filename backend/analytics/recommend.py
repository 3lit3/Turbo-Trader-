"""Deterministic instrument recommendations.

This is an advisory classifier only: it never selects or deselects instruments.
Rules are intentionally conservative and always explained.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PROMISING = "PROMISING"
NEEDS_REVIEW = "NEEDS REVIEW"
INSUFFICIENT = "INSUFFICIENT DATA"

MIN_PROFIT_FACTOR = 1.2
MAX_ACCEPTABLE_DRAWDOWN_PCT = 25.0


@dataclass(frozen=True)
class Recommendation:
    classification: str
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"classification": self.classification, "reasons": list(self.reasons)}


def classify(stats: dict[str, Any], *, min_sample: int = 20,
             oos_stats: dict[str, Any] | None = None) -> Recommendation:
    """Classify one instrument from its historical statistics."""
    trades = int(stats.get("trades") or 0)
    expectancy_r = float(stats.get("expectancy_r") or 0.0)
    profit_factor = stats.get("profit_factor")
    net = float(stats.get("net") or 0.0)
    drawdown_pct = float(stats.get("max_drawdown_pct") or 0.0)

    if trades < min_sample:
        if trades == 0:
            reason = "No completed trades yet."
        elif expectancy_r > 0:
            reason = (f"Positive historical expectancy ({expectancy_r:+.3f}R over {trades} "
                      f"trades), but the sample is below the minimum of {min_sample}.")
        elif expectancy_r < 0:
            reason = (f"Negative expectancy ({expectancy_r:+.3f}R over {trades} trades); "
                      f"the sample is too small for a reliable rating.")
        else:
            reason = (f"Flat expectancy over {trades} trades; at least {min_sample} "
                      f"are needed.")
        return Recommendation(INSUFFICIENT, [reason])

    reasons: list[str] = []
    if profit_factor is None:
        pf_ok = net > 0
        reasons.append("No losing trades in the sample; profit factor is unbounded.")
    else:
        pf_ok = profit_factor > MIN_PROFIT_FACTOR
        reasons.append(
            f"Profit factor {profit_factor:.2f} "
            f"({'above' if pf_ok else 'at or below'} {MIN_PROFIT_FACTOR})."
        )
    if expectancy_r > 0:
        reasons.append(f"Positive expectancy of {expectancy_r:+.3f}R per trade.")
    else:
        reasons.append(f"Non-positive expectancy of {expectancy_r:+.3f}R per trade.")
    if drawdown_pct > MAX_ACCEPTABLE_DRAWDOWN_PCT:
        reasons.append(
            f"Maximum drawdown {drawdown_pct:.1f}% exceeds the acceptable "
            f"{MAX_ACCEPTABLE_DRAWDOWN_PCT:.0f}%."
        )

    if oos_stats and int(oos_stats.get("trades") or 0) >= max(3, min_sample // 4):
        oos_r = float(oos_stats.get("expectancy_r") or 0.0)
        if oos_r < 0:
            reasons.append(f"Out-of-sample expectancy is negative ({oos_r:+.3f}R).")
            oos_ok = False
        else:
            reasons.append(f"Out-of-sample expectancy is positive ({oos_r:+.3f}R).")
            oos_ok = True
    else:
        reasons.append("Insufficient out-of-sample evidence.")
        oos_ok = True  # absence of evidence does not downgrade, but is stated

    promising = (
        net > 0
        and expectancy_r > 0
        and pf_ok
        and drawdown_pct <= MAX_ACCEPTABLE_DRAWDOWN_PCT
        and oos_ok
    )
    return Recommendation(PROMISING if promising else NEEDS_REVIEW, reasons)


def classify_many(
    per_instrument: dict[str, dict[str, Any]],
    *,
    min_sample: int = 20,
    oos: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    oos = oos or {}
    return {
        symbol: classify(stats, min_sample=min_sample,
                         oos_stats=oos.get(symbol)).as_dict()
        for symbol, stats in per_instrument.items()
    }
