"""Optional breaker-block reversals.

When enabled, an order block that is structurally invalidated by a completed
order-block-timeframe close beyond its boundary forms a new
opposite-direction breaker OB over the same zone. The breaker then uses the
unchanged mitigation and rejection-or-engulfing entry logic. When disabled,
standard OB behaviour is untouched.
"""
from __future__ import annotations

import pytest

from backend.backtesting.engine import run_backtest
from backend.broker.sim import SimBroker
from backend.config import Settings
from backend.core.db import Database
from backend.core.models import Bar, Direction, OBState
from backend.services.config_store import ConfigStore
from backend.strategy.engine import SymbolEngine
from tests.mtf_helpers import (
    M5,
    bullish_m15_setup,
    candle,
    feed,
    m5,
    m5_history,
    next_time,
)

FIXED_START = 1_800_000_000 - 1_800_000_000 % 14400
SYMBOLS = ["Volatility 10 Index", "Volatility 25 Index", "Volatility 50 Index",
           "Volatility 75 Index", "Volatility 100 Index"]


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


def _invalidate(engine, t: int) -> int:
    """Completed M15 candle closing below the bullish OB; no zone touch."""
    feed(engine, m5([candle(98.0, 98.5, 97.0, 97.5)], 3, start_time=t))
    return t + 3 * M5


def _breaker(engine, origin):
    return next((o for o in engine.obs
                 if o.meta.get("breaker") and o.meta.get("breaker_of") == origin.id), None)


def _bearish_rejection(t: int) -> Bar:
    return Bar(time=t, open=100.5, high=101.8, low=100.0, close=100.2)


# ---------------------------------------------------------------------------
# Setting
# ---------------------------------------------------------------------------
def test_default_is_off():
    settings = Settings()
    assert settings.breaker_blocks_enabled is False
    assert settings.strategy_params().breaker_blocks_enabled is False


def test_setting_persists_and_changes_config_hash(tmp_path):
    base = Settings(database_path=tmp_path / "trading.db")
    assert base.config_hash() != Settings(
        database_path=base.database_path, breaker_blocks_enabled=True).config_hash()

    db = Database(base.database_path)
    store = ConfigStore(db, base)
    store.update({"breaker_blocks_enabled": True}, actor="test")
    db.close()

    reopened = Database(base.database_path)
    restored = ConfigStore(reopened, base).settings
    assert restored.breaker_blocks_enabled is True
    assert restored.strategy_params().breaker_blocks_enabled is True
    reopened.close()


# ---------------------------------------------------------------------------
# Disabled: exactly the current behaviour
# ---------------------------------------------------------------------------
def test_disabled_does_not_create_breaker():
    engine, ob, t = _prepare(_settings())
    _invalidate(engine, t)
    assert ob.state is OBState.INVALIDATED
    assert ob.invalidated_reason == "close_below_order_block"
    assert not [o for o in engine.obs if o.meta.get("breaker")]


# ---------------------------------------------------------------------------
# Enabled: breaker formation
# ---------------------------------------------------------------------------
def test_enabled_creates_opposite_direction_breaker():
    engine, ob, t = _prepare(_settings(breaker_blocks_enabled=True))
    _invalidate(engine, t)

    breaker = _breaker(engine, ob)
    assert breaker is not None
    assert breaker.direction is Direction.BEAR
    assert (breaker.low, breaker.high) == (ob.low, ob.high)
    assert breaker.state is OBState.FRESH
    assert breaker.meta["breaker_reason"] == "close_below_order_block"
    assert breaker.formed_time == t  # start of the completed M15 candle
    # The origin keeps its own separate invalidation record.
    assert ob.state is OBState.INVALIDATED
    assert ob.structurally_invalidated is True


def test_breaker_created_only_once_per_failed_ob():
    engine, ob, t = _prepare(_settings(breaker_blocks_enabled=True))
    t2 = _invalidate(engine, t)
    feed(engine, m5([candle(98.0, 98.5, 96.0, 96.5)], 3, start_time=t2))
    assert len([o for o in engine.obs
                if o.meta.get("breaker") and o.meta.get("breaker_of") == ob.id]) == 1


# ---------------------------------------------------------------------------
# Enabled: the breaker uses the unchanged entry logic
# ---------------------------------------------------------------------------
def test_breaker_entry_uses_existing_rejection_logic():
    engine, ob, t = _prepare(_settings(breaker_blocks_enabled=True))
    t2 = _invalidate(engine, t)
    breaker = _breaker(engine, ob)

    signals = feed(engine, [_bearish_rejection(t2)])
    signal = next((s for s in signals if s.ob.id == breaker.id), None)
    assert signal is not None
    assert signal.direction is Direction.BEAR
    assert signal.entry_path == "rejection"
    assert signal.breaker_blocks_enabled is True
    assert breaker.state is OBState.CONFIRMED


def test_breaker_entry_uses_existing_engulfing_logic():
    engine, ob, t = _prepare(_settings(breaker_blocks_enabled=True))
    t2 = _invalidate(engine, t)
    breaker = _breaker(engine, ob)

    small = Bar(time=t2, open=101.0, high=101.1, low=100.9, close=101.05)
    # Bearish body-engulfing candle that is too large to qualify as a rejection.
    engulf = Bar(time=t2 + M5, open=101.6, high=101.9, low=100.3, close=100.4)
    signals = feed(engine, [small, engulf])
    signal = next((s for s in signals if s.ob.id == breaker.id), None)
    assert signal is not None
    assert signal.entry_path == "engulfing"


@pytest.mark.parametrize("direction,expect_signal", [("BULL", False), ("BEAR", True)])
def test_breaker_is_independent_of_direction_selector(direction, expect_signal):
    settings = _settings(breaker_blocks_enabled=True, trade_direction=direction)
    engine, ob, t = _prepare(settings)
    t2 = _invalidate(engine, t)

    breaker = _breaker(engine, ob)
    assert breaker is not None, "breaker creation is independent of the selector"
    signals = feed(engine, [_bearish_rejection(t2)])
    signal = next((s for s in signals if s.ob.id == breaker.id), None)
    assert (signal is not None) is expect_signal


def test_breaker_respects_trend_filter():
    engine, ob, t = _prepare(_settings(
        breaker_blocks_enabled=True, require_with_trend=True))
    assert engine.trend_structure.bias is not None
    t2 = _invalidate(engine, t)
    breaker = _breaker(engine, ob)
    assert breaker is not None

    signals = feed(engine, [_bearish_rejection(t2)])
    assert not [s for s in signals if s.ob.id == breaker.id]
    assert breaker.state is not OBState.CONFIRMED


def test_breaker_respects_mitigation_rules():
    engine, ob, t = _prepare(_settings(breaker_blocks_enabled=True))
    t2 = _invalidate(engine, t)
    breaker = _breaker(engine, ob)

    # First touch without a qualifying rejection.
    feed(engine, [Bar(time=t2, open=101.0, high=101.2, low=100.9, close=101.0)])
    assert breaker.mitigated is True

    # Price leaves the zone: the interaction is over.
    feed(engine, [Bar(time=t2 + M5, open=103.0, high=103.5, low=102.8, close=103.0)])
    assert breaker.state is OBState.MITIGATED

    signals = feed(engine, [
        _bearish_rejection(t2 + 2 * M5),
        Bar(time=t2 + 3 * M5, open=100.4, high=100.5, low=99.2, close=99.4),
    ])
    assert not [s for s in signals if s.ob.id == breaker.id]


# ---------------------------------------------------------------------------
# Both timeframe configurations / standard behaviour unchanged
# ---------------------------------------------------------------------------
def _collect(config: str, breaker: bool, bars: int = 6000):
    settings = Settings(sim_history_bars=bars, timeframe_config=config,
                        breaker_blocks_enabled=breaker)
    broker = SimBroker(settings, start_time=FIXED_START)
    signals = []
    breakers = []
    for symbol in SYMBOLS:
        engine = SymbolEngine(symbol, settings.strategy_params(), broker.spec(symbol))
        for bar in broker.rates(symbol, "M5", bars):
            signals.extend(engine.on_bar(bar))
        breakers.extend(o for o in engine.obs if o.meta.get("breaker"))
    return signals, breakers


def test_breaker_works_with_both_timeframe_configurations():
    for config in ("A", "B"):
        _, disabled = _collect(config, False)
        _, enabled = _collect(config, True)
        assert disabled == []
        assert enabled, f"config {config} fixture should create breakers"


def test_standard_ob_signals_are_unchanged_by_the_toggle():
    off, _ = _collect("A", False)
    on, _ = _collect("A", True)

    def key(signal):
        return (signal.symbol, signal.ob.id, signal.signal_index,
                signal.direction.value, round(signal.entry_ref, 8))

    standard_on = [s for s in on if not s.ob.meta.get("breaker")]
    assert [key(s) for s in standard_on] == [key(s) for s in off]


# ---------------------------------------------------------------------------
# Backtest records
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("enabled", [False, True])
def test_backtest_records_breaker_setting(enabled):
    settings = Settings(sim_history_bars=2500, breaker_blocks_enabled=enabled)
    broker = SimBroker(settings, start_time=FIXED_START)
    symbols = SYMBOLS[:2]
    data = {s: broker.rates(s, "M5", 2500) for s in symbols}
    specs = {s: broker.spec(s) for s in symbols}

    result = run_backtest(params=settings.strategy_params(),
                          risk=settings.risk_params(), specs=specs, data=data)
    assert result["breaker_blocks_enabled"] is enabled
    assert result["summary"]["breaker_blocks_enabled"] is enabled
    for trade in result["trades"]:
        assert trade["breaker_blocks_enabled"] is enabled
