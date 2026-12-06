"""Swings are only confirmed k bars later — the core no-look-ahead guard."""
from __future__ import annotations

from backend.core.models import Bar
from backend.strategy.swings import SwingTracker, is_swing_high, is_swing_low


def _bar(i: int, high: float, low: float) -> Bar:
    return Bar(time=i * 3600, open=(high + low) / 2, high=high, low=low,
               close=(high + low) / 2)


def test_swing_high_needs_k_bars_on_both_sides():
    bars = [
        _bar(0, 10, 8),
        _bar(1, 11, 9),
        _bar(2, 15, 10),   # candidate swing high
        _bar(3, 12, 9),
        _bar(4, 11, 8),
    ]
    assert is_swing_high(bars, 2, k=2)
    assert not is_swing_high(bars, 2, k=3)  # not enough right-side bars


def test_tracker_emits_at_confirmation_bar_only():
    tracker = SwingTracker(k=2)
    bars = [
        _bar(0, 10, 8),
        _bar(1, 11, 9),
        _bar(2, 15, 10),
        _bar(3, 12, 9),
        _bar(4, 11, 8),
    ]
    confirmed = []
    for i, bar in enumerate(bars):
        prefix = bars[: i + 1]
        confirmed.extend(tracker.feed(prefix))
        if i < 4:
            assert confirmed == [], f"swing leaked early at bar {i}"
    assert len(confirmed) == 1
    swing = confirmed[0]
    assert swing.kind == "high" and swing.index == 2
    assert swing.confirmed_index == 4


def test_swing_low_confirmation_and_no_duplicates():
    tracker = SwingTracker(k=2)
    bars = [
        _bar(0, 10, 7),
        _bar(1, 9, 6),
        _bar(2, 8, 3),    # swing low
        _bar(3, 9, 5),
        _bar(4, 10, 6),
    ]
    emitted = []
    for i, bar in enumerate(bars):
        emitted.extend(tracker.feed(bars[: i + 1]))
    assert len(emitted) == 1
    assert emitted[0].kind == "low" and emitted[0].price == 3
    # Feeding the same prefix again must not duplicate the swing.
    tracker.feed(bars)
    assert len(tracker.lows) == 1
