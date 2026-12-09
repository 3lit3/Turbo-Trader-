"""Multi-timeframe strategy: 1H trend, 15M order blocks, 5M confirmation."""
from __future__ import annotations

from backend.config import Settings
from backend.core.models import Bar, Direction, OBState
from backend.strategy.engine import SymbolEngine, select_swing_target
from backend.core.models import Swing
from tests.mtf_helpers import (
    M5,
    bearish_m15_setup,
    bullish_m15_setup,
    candle,
    feed,
    m5,
    m5_history,
    next_time,
)


def _settings(**overrides) -> Settings:
    base = dict(
        require_with_trend=False,
        swing_k_m15=1,
        swing_k_h1=2,
        break_buffer_atr=0.0,
        disp_body_atr=0.1,
        disp_leg_atr=0.2,
        ob_lookback_bars=5,
        reject_min_penetration=0.5,
        min_rr=1.5,
        max_sl_atr=10.0,
        min_sl_atr=0.25,
        atr_sl_mult=0.25,
        atr_vol_filter_enabled=True,
        allowed_volatility=["low", "normal", "elevated"],
        vol_sma_period=50,
        atr_period=14,
    )
    base.update(overrides)
    return Settings(**base)


def _prepare(setup: list[Bar], settings: Settings):
    engine = SymbolEngine("TEST", settings.strategy_params())
    history = m5_history()
    feed(engine, history)
    # Feed only through the BOS candle. The final retracement candle in the
    # fixture is a first touch; each test supplies its own first-touch
    # rejection/engulfing sequence instead.
    setup_bars = m5(setup[:-1], 3, start_time=next_time(history))
    feed(engine, setup_bars)
    ob_time = history[-1].time + M5 + 5 * 3 * M5  # setup candle index 5
    ob = next(o for o in engine.obs if o.formed_time == ob_time)
    return engine, ob, next_time(history + setup_bars)


def _bullish(settings: Settings, rejection_low: float = 100.5, engulf: bool = True):
    engine, ob, t = _prepare(bullish_m15_setup(), settings)
    rejection = Bar(time=t, open=101.6, high=102.2, low=rejection_low, close=101.8)
    if engulf:
        confirm = Bar(time=t + M5, open=101.6, high=102.8, low=101.5, close=102.6)
    else:
        confirm = Bar(time=t + M5, open=101.9, high=102.0, low=101.6, close=101.7)
    signals = feed(engine, [rejection, confirm])
    return engine, ob, signals


def _bearish(settings: Settings, rejection_high: float = 99.8, engulf: bool = True):
    engine, ob, t = _prepare(bearish_m15_setup(), settings)
    rejection = Bar(time=t, open=98.2, high=rejection_high, low=97.8, close=98.0)
    if engulf:
        confirm = Bar(time=t + M5, open=98.4, high=98.5, low=97.4, close=97.6)
    else:
        confirm = Bar(time=t + M5, open=98.1, high=98.3, low=97.9, close=98.0)
    signals = feed(engine, [rejection, confirm])
    return engine, ob, signals


def _signal_for(signals, ob):
    return next((s for s in signals if s.ob.id == ob.id), None)


def test_bullish_setup_emits_signal():
    engine, ob, signals = _bullish(_settings())
    signal = _signal_for(signals, ob)
    assert signal is not None
    assert signal.direction is Direction.BULL
    assert signal.stop_loss < signal.entry_ref < signal.take_profit
    assert signal.rr >= 1.5
    assert signal.tp_source == "h1_swing_high"
    latest_high = next(s for s in reversed(engine.h1_structure.highs)
                       if s.price > signal.entry_ref)
    assert signal.take_profit == latest_high.price
    assert ob.state is OBState.CONFIRMED


def test_bearish_setup_emits_signal():
    engine, ob, signals = _bearish(_settings())
    signal = _signal_for(signals, ob)
    assert signal is not None
    assert signal.direction is Direction.BEAR
    assert signal.take_profit < signal.entry_ref < signal.stop_loss
    assert signal.rr >= 1.5
    assert signal.tp_source == "h1_swing_low"
    latest_low = next(s for s in reversed(engine.h1_structure.lows)
                      if s.price < signal.entry_ref)
    assert signal.take_profit == latest_low.price


def test_penetration_below_half_blocks_rejection_signal():
    # OB high 102.5, low 99 -> height 3.5; low 101.4 is only ~31% penetration.
    # No engulfing candle follows, so the rejection path is the only one left.
    _, ob, signals = _bullish(_settings(), rejection_low=101.4, engulf=False)
    assert _signal_for(signals, ob) is None
    assert ob.state is not OBState.CONFIRMED


def test_penetration_above_half_is_accepted():
    _, ob, signals = _bullish(_settings(), rejection_low=100.4)
    assert _signal_for(signals, ob) is not None


def test_bearish_penetration_below_half_blocks_rejection_signal():
    # OB 97.5..101 -> height 3.5; high 99.0 is only ~43% penetration.
    _, ob, signals = _bearish(_settings(), rejection_high=99.0, engulf=False)
    assert _signal_for(signals, ob) is None


def test_bearish_m15_close_above_zone_invalidates():
    engine, ob, t = _prepare(bearish_m15_setup(), _settings())
    feed(engine, m5([candle(100.8, 102.0, 100.3, 101.8)], 3, start_time=t))
    # A constituent M5 bar touched the zone first, so mitigation is the final
    # status and the completed M15 close is recorded as the separate
    # invalidation event.
    assert ob.structurally_invalidated is True
    assert ob.invalidated_reason == "close_above_order_block"
    assert ob.state is OBState.MITIGATED
    signals = feed(engine, [
        Bar(time=t + 3 * M5, open=98.2, high=99.8, low=97.8, close=98.0),
        Bar(time=t + 4 * M5, open=98.4, high=98.5, low=97.4, close=97.6),
    ])
    assert _signal_for(signals, ob) is None


def test_rejection_alone_emits_signal_immediately():
    # No engulfing candle is required: the closed rejection is enough.
    _, ob, signals = _bullish(_settings(), engulf=False)
    signal = _signal_for(signals, ob)
    assert signal is not None
    assert signal.entry_path == "rejection"
    assert signal.rejection_index == signal.engulf_index
    assert ob.state is OBState.CONFIRMED


def test_engulfing_without_qualifying_rejection():
    # The rejection fails its penetration rule, but the engulfing alternative
    # is independent and still fires.
    _, ob, signals = _bullish(_settings(), rejection_low=101.4, engulf=True)
    signal = _signal_for(signals, ob)
    assert signal is not None
    assert signal.entry_path == "engulfing"
    assert signal.rejection_bar is None
    assert signal.rejection_index is None


def test_m15_close_invalidates_ob_and_blocks_signal():
    engine, ob, t = _prepare(bullish_m15_setup(), _settings())
    feed(engine, m5([candle(102.2, 102.5, 97.5, 98.0)], 3, start_time=t))
    # As above: constituent M5 bars touched first (mitigation), then the
    # completed M15 close below the zone records structural invalidation.
    assert ob.structurally_invalidated is True
    assert ob.invalidated_reason == "close_below_order_block"
    assert ob.state is OBState.MITIGATED
    signals = feed(engine, [
        Bar(time=t + 3 * M5, open=102.0, high=102.2, low=100.4, close=101.8),
        Bar(time=t + 4 * M5, open=101.6, high=102.8, low=101.5, close=102.6),
    ])
    assert _signal_for(signals, ob) is None


def test_m15_wick_beyond_boundary_does_not_invalidate():
    engine, ob, t = _prepare(bullish_m15_setup(), _settings())
    feed(engine, m5([candle(102.2, 102.5, 97.5, 100.0)], 3, start_time=t))
    assert ob.state is not OBState.INVALIDATED
    signals = feed(engine, [
        Bar(time=t + 3 * M5, open=101.6, high=102.2, low=100.4, close=101.8),
        Bar(time=t + 4 * M5, open=101.6, high=102.8, low=101.5, close=102.6),
    ])
    assert _signal_for(signals, ob) is not None


def test_atr_filter_enabled_blocks_disallowed_regime():
    _, ob, signals = _bullish(_settings(allowed_volatility=[]))
    assert _signal_for(signals, ob) is None


def test_atr_filter_disabled_allows_signal():
    _, ob, signals = _bullish(
        _settings(allowed_volatility=[], atr_vol_filter_enabled=False))
    assert _signal_for(signals, ob) is not None


def test_atr_sl_buffer_enabled_uses_multiplier():
    settings = _settings(atr_sl_buffer_enabled=True, atr_sl_mult=0.25)
    _, ob, signals = _bullish(settings)
    signal = _signal_for(signals, ob)
    assert signal is not None
    assert abs(signal.stop_loss - (ob.low - 0.25 * signal.atr)) < 1e-9


def test_atr_sl_buffer_disabled_uses_min_safety_buffer():
    settings = _settings(atr_sl_buffer_enabled=False, min_sl_atr=0.4)
    _, ob, signals = _bullish(settings)
    signal = _signal_for(signals, ob)
    assert signal is not None
    assert abs(signal.stop_loss - (ob.low - 0.4 * signal.atr)) < 1e-9


# ---------------------------------------------------------------------------
# Swing-based take profit
# ---------------------------------------------------------------------------
def _swing(price: float, index: int, kind: str) -> Swing:
    return Swing(index=index, time=index * 3600, price=price, kind=kind,
                 confirmed_index=index + 2)


def test_target_uses_most_recent_confirmed_swing_on_correct_side():
    highs = [_swing(120.0, 1, "high"), _swing(95.0, 5, "high"), _swing(110.0, 9, "high")]
    target = select_swing_target(Direction.BULL, entry=100.0, stop=98.0,
                                 highs=highs, lows=[], min_rr=1.5)
    assert target is not None
    price, source, rr = target
    assert price == 110.0 and source == "h1_swing_high"
    assert rr == 5.0


def test_target_rejects_when_most_recent_swing_rr_too_small():
    highs = [_swing(120.0, 1, "high"), _swing(101.0, 5, "high")]
    assert select_swing_target(Direction.BULL, entry=100.0, stop=98.0,
                               highs=highs, lows=[], min_rr=1.5) is None


def test_target_bearish_uses_most_recent_low_below_entry():
    lows = [_swing(80.0, 1, "low"), _swing(105.0, 5, "low"), _swing(90.0, 9, "low")]
    target = select_swing_target(Direction.BEAR, entry=100.0, stop=102.0,
                                 highs=[], lows=lows, min_rr=1.5)
    assert target is not None
    assert target[0] == 90.0 and target[1] == "h1_swing_low"


def test_target_must_be_on_correct_side():
    highs = [_swing(95.0, 1, "high")]
    assert select_swing_target(Direction.BULL, entry=100.0, stop=98.0,
                               highs=highs, lows=[], min_rr=0.1) is None


# ---------------------------------------------------------------------------
# Multiple simultaneous instruments
# ---------------------------------------------------------------------------
def test_engines_are_isolated_per_instrument():
    from backend.broker.sim import SimBroker

    settings = Settings(sim_history_bars=3000)
    broker = SimBroker(settings)
    symbols = ["Volatility 25 Index", "Volatility 100 Index"]
    data = {sym: broker.rates(sym, "M5", 2500) for sym in symbols}

    def keys(signals):
        return [(s.signal_index, s.direction.value, round(s.entry_ref, 8))
                for s in signals]

    standalone = {}
    for sym, bars in data.items():
        engine = SymbolEngine(sym, settings.strategy_params(), broker.spec(sym))
        standalone[sym] = keys([s for b in bars for s in engine.on_bar(b)])

    engines = {sym: SymbolEngine(sym, settings.strategy_params(), broker.spec(sym))
               for sym in symbols}
    interleaved = {sym: [] for sym in symbols}
    events = sorted((b.time, sym, b) for sym, bars in data.items() for b in bars)
    for _, sym, bar in events:
        interleaved[sym].extend(keys(engines[sym].on_bar(bar)))

    assert interleaved == standalone
    assert any(standalone.values()), "fixture should produce at least one signal"
