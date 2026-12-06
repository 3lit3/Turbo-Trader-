"""ATR must warm up before use and match a batch reference."""
from __future__ import annotations

import math

from backend.core.models import Bar
from backend.indicators.atr import ATR, atr_series


def _bar(i: int, o: float, h: float, l: float, c: float) -> Bar:
    return Bar(time=i * 3600, open=o, high=h, low=l, close=c)


def test_atr_not_ready_before_period():
    atr = ATR(period=3)
    assert atr.update(_bar(0, 10, 11, 9, 10)) is None
    assert atr.update(_bar(1, 10, 12, 9.5, 11)) is None
    value = atr.update(_bar(2, 11, 13, 10.5, 12))
    assert value is not None
    assert atr.ready()


def test_atr_seed_is_simple_mean_of_true_ranges():
    bars = [
        _bar(0, 10, 11, 9, 10),     # TR = 2 (no prev close)
        _bar(1, 10, 12, 9.5, 11),   # TR = max(2.5, 2, 0.5) = 2.5
        _bar(2, 11, 13, 10.5, 12),  # TR = max(2.5, 2, 0.5) = 2.5
    ]
    atr = ATR(period=3)
    for bar in bars:
        atr.update(bar)
    assert math.isclose(atr.value, (2 + 2.5 + 2.5) / 3, rel_tol=1e-9)


def test_atr_series_matches_streaming():
    bars = [_bar(i, 10 + i, 11 + i, 9 + i, 10.5 + i) for i in range(30)]
    streamed = None
    atr = ATR(period=14)
    for bar in bars:
        streamed = atr.update(bar)
    batch = atr_series(bars, period=14)
    assert math.isclose(batch[-1], streamed, rel_tol=1e-12)
    assert all(math.isnan(v) for v in batch[:13])
