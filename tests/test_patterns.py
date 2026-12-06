"""Rejection and engulfing definitions are strict and direction-aware."""
from __future__ import annotations

from backend.config import Settings
from backend.core.models import Bar, Direction, OrderBlock
from backend.strategy.patterns import is_engulfing, is_rejection


def _ob(direction: Direction, low: float, high: float) -> OrderBlock:
    return OrderBlock(
        id="ob-test", symbol="TEST", direction=direction, high=high, low=low,
        open=high, close=low, formed_index=0, formed_time=0, bos_index=0, bos_price=0,
    )


def test_bullish_rejection_requires_wick_and_close_location():
    params = Settings().strategy_params()
    ob = _ob(Direction.BULL, low=98.0, high=100.0)
    # range 2.0, body 0.4, lower wick 1.0, close location 0.7
    bar = Bar(time=0, open=99.0, high=100.0, low=98.0, close=99.4)
    assert is_rejection(bar, ob, params)

    # Same bar but a bearish close must fail when a bullish body is required.
    bearish = Bar(time=0, open=99.4, high=100.0, low=98.0, close=99.0)
    assert not is_rejection(bearish, ob, params)

    # Long upper wick instead of lower wick must fail.
    wrong_wick = Bar(time=0, open=98.6, high=100.0, low=98.0, close=99.0)
    assert not is_rejection(wrong_wick, ob, params)


def test_bearish_rejection_mirror():
    params = Settings().strategy_params()
    ob = _ob(Direction.BEAR, low=100.0, high=102.0)
    # range 2.0, body 0.4, upper wick 1.0, close location 0.3
    bar = Bar(time=0, open=101.0, high=102.0, low=100.0, close=100.6)
    assert is_rejection(bar, ob, params)
    bullish = Bar(time=0, open=100.6, high=102.0, low=100.0, close=101.0)
    assert not is_rejection(bullish, ob, params)


def test_bullish_engulfing_requires_larger_body_and_engulf():
    params = Settings().strategy_params()
    ob = _ob(Direction.BULL, low=98.0, high=100.0)
    rejection = Bar(time=0, open=99.0, high=100.0, low=98.0, close=99.4)
    engulf = Bar(time=3600, open=98.9, high=100.1, low=98.8, close=99.9)
    assert is_engulfing(engulf, rejection, ob, params)

    small = Bar(time=3600, open=99.3, high=99.8, low=99.1, close=99.5)
    assert not is_engulfing(small, rejection, ob, params)


def test_bearish_engulfing_mirror():
    params = Settings().strategy_params()
    ob = _ob(Direction.BEAR, low=100.0, high=102.0)
    rejection = Bar(time=0, open=101.0, high=102.0, low=100.0, close=100.6)
    engulf = Bar(time=3600, open=101.1, high=101.2, low=100.1, close=100.1)
    assert is_engulfing(engulf, rejection, ob, params)
