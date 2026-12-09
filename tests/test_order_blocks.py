"""Order blocks require displacement + a confirmed BOS, never a bare candle."""
from __future__ import annotations

from backend.config import Settings
from backend.core.models import Bar, Direction
from backend.strategy.order_blocks import OBDetection


def _bar(i: int, o: float, h: float, l: float, c: float) -> Bar:
    return Bar(time=i * 3600, open=o, high=h, low=l, close=c)


def _bars(bos_close: float) -> list[Bar]:
    return [
        # bearish candle that becomes the order block
        _bar(0, 94.0, 95.0, 90.0, 91.0),
        # first bullish leg candle
        _bar(1, 91.0, 96.5, 90.5, 96.0),
        # displacement / BOS candle
        _bar(2, 96.0, bos_close + 0.5, 95.5, bos_close),
    ]


def test_bullish_ob_found_after_displacement_leg():
    params = Settings().strategy_params()
    bars = _bars(bos_close=104.0)
    index = OBDetection.find_ob_bar(bars, 2, Direction.BULL, params, atr=2.0)
    assert index == 0


def test_no_ob_without_displacement_body():
    params = Settings().strategy_params()
    bars = _bars(bos_close=96.5)  # body 0.5 < 0.8 * 2.0
    assert OBDetection.find_ob_bar(bars, 2, Direction.BULL, params, atr=2.0) is None


def test_no_ob_without_displacement_leg():
    params = Settings().strategy_params()
    bars = [
        _bar(0, 94.0, 95.0, 94.0, 94.5),
        _bar(1, 94.6, 96.0, 94.5, 95.9),
        _bar(2, 95.9, 97.0, 95.8, 96.9),  # body 1.0 passes, leg too small
    ]
    assert OBDetection.find_ob_bar(bars, 2, Direction.BULL, params, atr=2.0) is None


def test_bearish_ob_mirror():
    params = Settings().strategy_params()
    bars = [
        _bar(0, 106.0, 110.0, 105.0, 109.0),
        _bar(1, 109.0, 109.5, 104.0, 104.0),
        _bar(2, 104.0, 104.5, 95.5, 96.0),
    ]
    index = OBDetection.find_ob_bar(bars, 2, Direction.BEAR, params, atr=2.0)
    assert index == 0


def test_ob_zone_uses_full_candle_range_by_default():
    params = Settings().strategy_params()
    bars = _bars(bos_close=104.0)
    ob = OBDetection.build("TEST", bars, 0, 2, Direction.BULL, params, bos_time=bars[2].time)
    assert ob.high == 95.0 and ob.low == 90.0
    assert ob.direction is Direction.BULL
    assert not hasattr(ob, "expiry_index")
    assert ob.mitigated is False and ob.mitigation_time is None
    assert ob.structurally_invalidated is False and ob.invalidated_time is None
    assert 90.0 <= ob.midpoint <= 95.0
