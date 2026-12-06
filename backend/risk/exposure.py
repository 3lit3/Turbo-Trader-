"""Aggregate exposure helpers."""
from __future__ import annotations


def max_risk_money(equity: float, max_aggregate_risk_pct: float) -> float:
    return max(0.0, equity * max_aggregate_risk_pct / 100.0)


def capacity_available(
    *,
    equity: float,
    max_aggregate_risk_pct: float,
    current_risk: float,
    new_risk: float,
    own_existing_risk: float = 0.0,
) -> tuple[bool, str]:
    budget = max_risk_money(equity, max_aggregate_risk_pct)
    projected = current_risk - own_existing_risk + new_risk
    if projected > budget + 1e-6:
        return False, f"aggregate risk {projected:.2f} exceeds budget {budget:.2f}"
    return True, ""
