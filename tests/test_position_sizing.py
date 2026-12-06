"""Risk-based sizing honours instrument metadata and rejects sub-minimum lots."""
from __future__ import annotations

from backend.core.models import SymbolSpec
from backend.risk.position_sizing import size_position


def _spec(**overrides) -> SymbolSpec:
    base = dict(
        symbol="TEST", digits=2, point=0.01, tick_size=0.01, tick_value_loss=0.01,
        contract_size=1.0, volume_min=0.01, volume_step=0.01, volume_max=100.0,
    )
    base.update(overrides)
    return SymbolSpec(**base)


def test_sizes_to_risk_budget():
    result = size_position(
        entry=100.0, stop=99.0, spec=_spec(), equity=10_000.0, free_margin=10_000.0,
        risk_pct=1.0, take_profit=102.0, min_free_margin_pct=0.0, leverage=1000,
    )
    assert result.ok
    # 1% of 10k = 100 risk; 1.0 price distance / 0.01 tick = 100 ticks * $0.01 = $1/lot
    assert result.volume == 100.0
    assert abs(result.risk_money - 100.0) < 1e-9
    assert abs(result.reward_money - 200.0) < 1e-9


def test_rejects_when_min_lot_exceeds_budget():
    result = size_position(
        entry=100.0, stop=90.0, spec=_spec(), equity=5.0, free_margin=5.0,
        risk_pct=1.0, take_profit=120.0, min_free_margin_pct=0.0,
    )
    assert not result.ok
    assert "minimum volume" in result.reason


def test_rejects_margin_buffer_violation():
    result = size_position(
        entry=100.0, stop=99.0, spec=_spec(), equity=10_000.0, free_margin=10_000.0,
        risk_pct=1.0, take_profit=102.0, min_free_margin_pct=90.0, leverage=1,
    )
    assert not result.ok
    assert "margin" in result.reason


def test_rejects_invalid_metadata():
    result = size_position(
        entry=100.0, stop=99.0, spec=_spec(tick_size=0.0), equity=10_000.0,
        free_margin=10_000.0, risk_pct=1.0, min_free_margin_pct=0.0,
    )
    assert not result.ok


def test_volume_uses_actual_entry_to_stop_distance():
    # The ATR buffer choice only changes the stop distance; sizing must always
    # follow |entry - stop| and stay inside the same risk budget.
    tight = size_position(
        entry=100.0, stop=99.0, spec=_spec(), equity=10_000.0, free_margin=10_000.0,
        risk_pct=1.0, take_profit=103.0, min_free_margin_pct=0.0,
    )
    wide = size_position(
        entry=100.0, stop=98.0, spec=_spec(), equity=10_000.0, free_margin=10_000.0,
        risk_pct=1.0, take_profit=104.0, min_free_margin_pct=0.0,
    )
    assert tight.ok and wide.ok
    assert tight.volume == 100.0
    assert wide.volume == 50.0
    assert abs(tight.risk_money - 100.0) < 1e-9
    assert abs(wide.risk_money - 100.0) < 1e-9
