"""Two independent entry paths on a valid, untouched order block.

* Rejection: a qualifying rejection candle closes -> immediate proposal.
* Engulfing: a complete engulfing pattern closes -> proposal, no rejection
  required.

They are alternatives, not a sequence: no waiting period after a rejection,
no requirement that engulfing follow a rejection.
"""
from __future__ import annotations

from backend.config import Settings
from backend.core.models import Bar, OBState
from backend.strategy.engine import SymbolEngine
from tests.mtf_helpers import (
    M5,
    bullish_m15_setup,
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


def _prepare(settings: Settings):
    engine = SymbolEngine("TEST", settings.strategy_params())
    history = m5_history()
    feed(engine, history)
    setup_bars = m5(bullish_m15_setup()[:-1], 3, start_time=next_time(history))
    feed(engine, setup_bars)
    ob_time = history[-1].time + M5 + 5 * 3 * M5
    ob = next(o for o in engine.obs if o.formed_time == ob_time)
    return engine, ob, next_time(history + setup_bars)


def _signal_for(signals, ob):
    return next((s for s in signals if s.ob.id == ob.id), None)


# ---------------------------------------------------------------------------
# Path 1 - rejection entry
# ---------------------------------------------------------------------------
def test_valid_rejection_generates_immediately_without_engulfing():
    engine, ob, t = _prepare(_settings())
    rejection = Bar(time=t, open=101.6, high=102.2, low=100.5, close=101.8)
    signals = feed(engine, [rejection])

    signal = _signal_for(signals, ob)
    assert signal is not None
    assert signal.entry_path == "rejection"
    assert signal.rejection_bar is rejection
    assert signal.engulf_bar is rejection
    assert signal.rejection_index == signal.engulf_index
    assert signal.signal_time == rejection.time + M5
    assert ob.state is OBState.CONFIRMED

    # No duplicate proposal from the same interaction, even if a textbook
    # engulfing candle follows.
    later = feed(engine, [
        Bar(time=t + M5, open=101.6, high=102.8, low=101.5, close=102.6),
        Bar(time=t + 2 * M5, open=102.0, high=102.9, low=101.9, close=102.8),
    ])
    assert later == []
    assert len(engine.signals) == 1


# ---------------------------------------------------------------------------
# Path 2 - engulfing entry
# ---------------------------------------------------------------------------
def test_engulfing_generates_without_any_rejection():
    engine, ob, t = _prepare(_settings())
    small = Bar(time=t, open=102.4, high=102.45, low=102.3, close=102.35)
    engulf = Bar(time=t + M5, open=102.0, high=102.8, low=101.8, close=102.7)
    signals = feed(engine, [small, engulf])

    signal = _signal_for(signals, ob)
    assert signal is not None
    assert signal.entry_path == "engulfing"
    assert signal.rejection_bar is None
    assert signal.rejection_index is None
    assert signal.engulf_bar is engulf
    assert signal.signal_time == engulf.time + M5
    assert ob.state is OBState.CONFIRMED


def test_unqualified_rejection_does_not_block_engulfing():
    engine, ob, t = _prepare(_settings())
    # Fails the 50% penetration rule: not a qualifying rejection.
    weak = Bar(time=t, open=101.6, high=102.2, low=101.4, close=101.8)
    engulf = Bar(time=t + M5, open=101.6, high=102.8, low=101.5, close=102.6)
    signals = feed(engine, [weak, engulf])

    signal = _signal_for(signals, ob)
    assert signal is not None
    assert signal.entry_path == "engulfing"


# ---------------------------------------------------------------------------
# Rejection priority / forming candles
# ---------------------------------------------------------------------------
def test_rejection_takes_priority_over_engulfing_on_the_same_bar():
    engine, ob, t = _prepare(_settings())
    previous = Bar(time=t, open=102.6, high=102.8, low=101.0, close=102.2)
    assert feed(engine, [previous]) == []

    # This candle is a valid rejection *and* engulfs the previous candle.
    both = Bar(time=t + M5, open=102.0, high=102.8, low=99.5, close=102.6)
    signals = feed(engine, [both])
    assert len(signals) == 1
    assert signals[0].entry_path == "rejection"


def test_forming_rejection_is_not_treated_as_absent():
    engine, ob, t = _prepare(_settings())
    # While the rejection candle is still forming nothing is emitted: an
    # engulfing fallback must never anticipate an unclosed candle.
    feed(engine, [Bar(time=t, open=101.9, high=102.1, low=101.7, close=101.8)])
    assert engine.signals == []

    # Once it closes as a qualifying rejection, path 1 fires immediately.
    rejection = Bar(time=t + M5, open=101.6, high=102.2, low=100.5, close=101.8)
    signals = feed(engine, [rejection])
    assert len(signals) == 1
    assert signals[0].entry_path == "rejection"


# ---------------------------------------------------------------------------
# Mitigated / invalidated blocks
# ---------------------------------------------------------------------------
def test_mitigated_ob_blocks_both_entry_paths():
    engine, ob, t = _prepare(_settings())
    feed(engine, [Bar(time=t, open=106.0, high=107.0, low=101.0, close=106.0)])
    feed(engine, [Bar(time=t + M5, open=106.0, high=107.0, low=105.0, close=106.0)])
    assert ob.state is OBState.MITIGATED

    rejection = Bar(time=t + 2 * M5, open=101.6, high=102.2, low=100.5, close=101.8)
    engulf = Bar(time=t + 3 * M5, open=101.6, high=102.8, low=101.5, close=102.6)
    assert feed(engine, [rejection, engulf]) == []


def test_structurally_invalidated_ob_blocks_both_entry_paths():
    engine, ob, t = _prepare(_settings())
    feed(engine, [
        Bar(time=t, open=106.0, high=107.0, low=105.0, close=106.0),
        Bar(time=t + M5, open=106.0, high=107.0, low=105.0, close=106.0),
        Bar(time=t + 2 * M5, open=106.0, high=107.0, low=98.0, close=98.5),
    ])
    assert ob.state is OBState.INVALIDATED

    rejection = Bar(time=t + 3 * M5, open=101.6, high=102.2, low=100.5, close=101.8)
    engulf = Bar(time=t + 4 * M5, open=101.6, high=102.8, low=101.5, close=102.6)
    assert feed(engine, [rejection, engulf]) == []
