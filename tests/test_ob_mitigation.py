"""Order-block lifecycle: no bar-count expiry, first-touch mitigation.

An untouched order block stays valid indefinitely. The first price touch of
the zone (partial or complete) is recorded as mitigation; that first
interaction may complete the existing rejection -> engulfing sequence, but
once it ends without a signal the block is terminally MITIGATED and can
never propose again. Structural invalidation by a completed OB-timeframe
close beyond the zone is a separate, recorded event.
"""
from __future__ import annotations

from backend.backtesting.engine import Backtester
from backend.broker.sim import SimBroker
from backend.config import Settings
from backend.core.models import Bar, Direction, OBState, SymbolSpec
from backend.strategy.engine import SymbolEngine
from tests.mtf_helpers import (
    M5,
    bearish_m15_setup,
    bullish_m15_setup,
    feed,
    m5,
    m5_history,
    next_time,
)

FIXED_START = 1_800_000_000 - 1_800_000_000 % 14400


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


def _prepare_fresh(setup, settings: Settings):
    """Feed history + setup through BOS only, leaving the OB untouched."""
    engine = SymbolEngine("TEST", settings.strategy_params())
    history = m5_history()
    feed(engine, history)
    setup_bars = m5(setup[:-1], 3, start_time=next_time(history))
    feed(engine, setup_bars)
    ob_time = history[-1].time + M5 + 5 * 3 * M5
    ob = next(o for o in engine.obs if o.formed_time == ob_time)
    return engine, ob, next_time(history + setup_bars)


def _bars(sequence, setup=None):
    """Full deterministic bar list for live/backtest consistency checks."""
    history = m5_history()
    setup_bars = m5((setup or bullish_m15_setup())[:-1], 3,
                   start_time=next_time(history))
    return history + setup_bars + list(sequence)


def _bullish_first_touch(t: int):
    rejection = Bar(time=t, open=101.6, high=102.2, low=100.5, close=101.8)
    engulf = Bar(time=t + M5, open=101.6, high=102.8, low=101.5, close=102.6)
    return [rejection, engulf]


def _signal_for(signals, ob):
    return next((s for s in signals if s.ob.id == ob.id), None)


def _spec() -> SymbolSpec:
    return SymbolSpec(
        symbol="TEST", digits=2, point=0.01, tick_size=0.01,
        tick_value_loss=0.01, contract_size=1.0, volume_min=0.01,
        volume_step=0.01, volume_max=100.0, stops_level=0,
        spread_points=30.0, currency="USD", margin_rate=0.001,
    )


# ---------------------------------------------------------------------------
# Untouched blocks never expire by bar count
# ---------------------------------------------------------------------------
def test_untouched_ob_remains_valid_regardless_of_bars_passed():
    engine, ob, t = _prepare_fresh(bullish_m15_setup(), _settings())
    assert ob.state is OBState.FRESH
    assert ob.mitigated is False

    away = [Bar(time=t + i * M5, open=115.0, high=116.0, low=114.0, close=115.0)
            for i in range(240)]  # 80 OB-timeframe bars, far beyond any old cap
    feed(engine, away)
    assert ob.state is OBState.FRESH
    assert ob.mitigated is False
    assert ob.structurally_invalidated is False

    t2 = t + 240 * M5
    signals = feed(engine, _bullish_first_touch(t2))
    signal = _signal_for(signals, ob)
    assert signal is not None, "long-untouched OB should still be usable"
    assert ob.mitigated is True
    assert ob.mitigation_time == t2 + M5
    assert ob.mitigation_reason == "partial_price_touch"
    assert signal.meta["mitigation_time"] == t2 + M5


def test_first_touch_rejection_can_complete_engulfing_sequence():
    engine, ob, t = _prepare_fresh(bullish_m15_setup(), _settings())
    signals = feed(engine, _bullish_first_touch(t))
    assert _signal_for(signals, ob) is not None
    assert ob.state is OBState.CONFIRMED
    assert ob.mitigated is True
    assert ob.mitigation_time == t + M5


# ---------------------------------------------------------------------------
# Partial and complete touches mitigate and block later proposals
# ---------------------------------------------------------------------------
def test_partial_touch_mitigates_and_blocks_later_proposal():
    engine, ob, t = _prepare_fresh(bullish_m15_setup(), _settings())
    # Wick reaches only the top sliver of the zone and closes outside it.
    feed(engine, [Bar(time=t, open=103.0, high=103.5, low=102.0, close=103.2)])
    assert ob.mitigated is True
    assert ob.mitigation_reason == "partial_price_touch"
    assert ob.mitigation_time == t + M5
    assert ob.state is OBState.TOUCHED  # first interaction still in progress

    # Price leaves the zone without a rejection: the interaction is over.
    feed(engine, [Bar(time=t + M5, open=106.0, high=107.0, low=105.0, close=106.0)])
    assert ob.state is OBState.MITIGATED
    assert ob.final_status is OBState.MITIGATED

    signals = feed(engine, _bullish_first_touch(t + 2 * M5))
    assert _signal_for(signals, ob) is None


def test_complete_touch_mitigates_and_blocks_later_proposal():
    engine, ob, t = _prepare_fresh(bullish_m15_setup(), _settings())
    # Range traverses the entire zone but forms no qualifying rejection.
    feed(engine, [Bar(time=t, open=106.0, high=107.0, low=98.0, close=106.0)])
    assert ob.mitigated is True
    assert ob.mitigation_reason == "complete_price_touch"

    feed(engine, [Bar(time=t + M5, open=106.0, high=107.0, low=105.0, close=106.0)])
    assert ob.state is OBState.MITIGATED

    signals = feed(engine, _bullish_first_touch(t + 2 * M5))
    assert _signal_for(signals, ob) is None


def test_interaction_end_finalizes_mitigation_without_reuse():
    engine, ob, t = _prepare_fresh(bullish_m15_setup(), _settings())
    # First touch is not a qualifying rejection; the interaction stays open.
    feed(engine, [Bar(time=t, open=106.0, high=107.0, low=101.0, close=106.0)])
    assert ob.state is OBState.TOUCHED

    # Price leaves the zone: the interaction is over and the block is done.
    feed(engine, [Bar(time=t + M5, open=106.0, high=107.0, low=105.0, close=106.0)])
    assert ob.state is OBState.MITIGATED

    # A later rejection + engulfing sequence cannot resurrect the block.
    signals = feed(engine, _bullish_first_touch(t + 2 * M5))
    assert _signal_for(signals, ob) is None


# ---------------------------------------------------------------------------
# Structural invalidation is tracked separately
# ---------------------------------------------------------------------------
def test_structural_close_invalidation_without_prior_touch():
    engine, ob, t = _prepare_fresh(bullish_m15_setup(), _settings())
    bars = [
        Bar(time=t, open=106.0, high=107.0, low=105.0, close=106.0),
        Bar(time=t + M5, open=106.0, high=107.0, low=105.0, close=106.0),
        # Final constituent bar closes the OB candle below the zone. The
        # completed-candle invalidation is processed before entry handling.
        Bar(time=t + 2 * M5, open=106.0, high=107.0, low=98.0, close=98.5),
    ]
    feed(engine, bars)
    assert ob.state is OBState.INVALIDATED
    assert ob.structurally_invalidated is True
    assert ob.invalidated_reason == "close_below_order_block"
    assert ob.invalidated_time == t + 3 * M5
    assert ob.mitigated is False

    signals = feed(engine, _bullish_first_touch(t + 3 * M5))
    assert _signal_for(signals, ob) is None


def test_mitigation_first_then_structural_invalidation_both_recorded():
    engine, ob, t = _prepare_fresh(bullish_m15_setup(), _settings())
    feed(engine, [Bar(time=t, open=103.0, high=103.5, low=102.0, close=103.2)])
    feed(engine, [Bar(time=t + M5, open=106.0, high=107.0, low=105.0, close=106.0)])
    assert ob.state is OBState.MITIGATED
    # Complete the current OB-timeframe bucket before the structural bars.
    feed(engine, [Bar(time=t + 2 * M5, open=106.0, high=107.0, low=105.0, close=106.0)])

    t2 = t + 3 * M5
    bars = [
        Bar(time=t2, open=106.0, high=107.0, low=105.0, close=106.0),
        Bar(time=t2 + M5, open=106.0, high=107.0, low=105.0, close=106.0),
        Bar(time=t2 + 2 * M5, open=106.0, high=107.0, low=98.0, close=98.5),
    ]
    feed(engine, bars)
    assert ob.mitigated is True
    assert ob.mitigation_reason == "partial_price_touch"
    assert ob.structurally_invalidated is True
    assert ob.invalidated_reason == "close_below_order_block"
    # Mitigation happened first, so it determines the final status.
    assert ob.state is OBState.MITIGATED
    assert ob.final_status is OBState.MITIGATED


# ---------------------------------------------------------------------------
# Live tick touches are recorded before the candle closes
# ---------------------------------------------------------------------------
def test_tick_touch_records_mitigation_but_first_interaction_can_confirm():
    engine, ob, t = _prepare_fresh(bullish_m15_setup(), _settings())
    assert engine.observe_price(101.0, t - 1) == []
    assert ob.mitigated is False
    assert engine.observe_price(101.0, t) == []  # at identification close
    assert ob.mitigated is False

    touched = engine.observe_price(101.0, t + 60)
    assert touched == [ob]
    assert ob.mitigated is True
    assert ob.mitigation_time == t + 60
    assert ob.mitigation_reason == "tick_price_touch"
    assert ob.touched_index is None  # entry bar has not closed yet

    signals = feed(engine, _bullish_first_touch(t))
    assert _signal_for(signals, ob) is not None
    assert ob.touched_index is not None
    assert ob.mitigation_time == t + 60


def test_tick_touch_followed_by_departure_finalizes_mitigation():
    engine, ob, t = _prepare_fresh(bearish_m15_setup(), _settings())
    engine.observe_price(99.0, t + 60)
    assert ob.mitigated is True
    feed(engine, [Bar(time=t, open=106.0, high=107.0, low=105.0, close=106.0)])
    assert ob.state is OBState.MITIGATED


# ---------------------------------------------------------------------------
# Live engine and backtester agree (same SymbolEngine)
# ---------------------------------------------------------------------------
def test_backtest_matches_engine_first_touch_and_mitigated_cases():
    settings = _settings()
    params = settings.strategy_params()
    risk = settings.risk_params()
    spec = _spec()

    # First-touch rejection + engulfing: one signal, one backtest trade.
    engine, ob, t = _prepare_fresh(bullish_m15_setup(), settings)
    seq = _bullish_first_touch(t) + [
        Bar(time=t + 2 * M5, open=102.6, high=103.5, low=102.4, close=103.0)]
    feed(engine, seq)
    assert _signal_for(engine.signals, ob) is not None

    bars = _bars(seq)
    outcome = Backtester(params, risk, {"TEST": spec}).run({"TEST": bars})
    trades = [tr for tr in outcome.trades if tr["ob_id"] == ob.id]
    assert len(trades) == 1
    assert trades[0]["direction"] == "BULL"
    assert trades[0]["ob_mitigated"] is True
    assert trades[0]["mitigation_time"] == t + M5
    assert trades[0]["mitigation_reason"] == "partial_price_touch"

    # Partial touch first, then a strong sequence: neither engine nor
    # backtester may use the block again.
    engine2, ob2, t2 = _prepare_fresh(bullish_m15_setup(), settings)
    seq2 = [
        Bar(time=t2, open=103.0, high=103.5, low=102.0, close=103.2),
        Bar(time=t2 + M5, open=106.0, high=107.0, low=105.0, close=106.0),
        *_bullish_first_touch(t2 + 2 * M5),
        Bar(time=t2 + 4 * M5, open=102.6, high=103.5, low=102.4, close=103.0),
    ]
    feed(engine2, seq2)
    assert _signal_for(engine2.signals, ob2) is None

    bars2 = _bars(seq2)
    outcome2 = Backtester(params, risk, {"TEST": spec}).run({"TEST": bars2})
    assert not [tr for tr in outcome2.trades if tr["ob_id"] == ob2.id]


def test_simulated_signals_carry_first_touch_mitigation_in_both_configs():
    for config in ("A", "B"):
        settings = Settings(sim_history_bars=6000, timeframe_config=config)
        broker = SimBroker(settings, start_time=FIXED_START)
        signals = []
        for symbol in ("Volatility 25 Index", "Volatility 50 Index",
                       "Volatility 100 Index"):
            engine = SymbolEngine(symbol, settings.strategy_params(),
                                  broker.spec(symbol))
            for bar in broker.rates(symbol, "M5", 6000):
                signals.extend(engine.on_bar(bar))
        assert signals, f"config {config} fixture should produce signals"
        for signal in signals:
            assert signal.ob.mitigated is True
            assert signal.ob.mitigation_time is not None
            assert signal.ob.mitigation_time <= signal.signal_time
            assert signal.ob.structurally_invalidated is False
