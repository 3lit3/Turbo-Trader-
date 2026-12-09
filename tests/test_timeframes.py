"""Selectable multi-timeframe configurations.

Exactly two complete mappings are allowed:

* A - H1 trend, M15 order blocks, M5 entry (current/default).
* B - H4 trend, H1 order blocks, M15 entry (original).

The entry timeframe is part of the selection, so confirmation must run on the
configured entry timeframe and never be mixed across configurations.
"""
from __future__ import annotations

import pytest

from backend.analytics.diagnostics import signal_diagnostics
from backend.backtesting.engine import run_backtest
from backend.broker.sim import SimBroker
from backend.config import Settings
from backend.core.db import Database
from backend.services.config_store import ConfigStore
from backend.strategy.engine import SymbolEngine
from backend.strategy.timeframes import CONFIGS, resolve, options

FIXED_START = 1_800_000_000 - 1_800_000_000 % 14400
SYMBOLS = ["Volatility 25 Index", "Volatility 50 Index", "Volatility 100 Index"]


def _collect(config: str, bars: int = 3000):
    settings = Settings(sim_history_bars=bars, timeframe_config=config)
    broker = SimBroker(settings, start_time=FIXED_START)
    signals = []
    for symbol in SYMBOLS:
        engine = SymbolEngine(symbol, settings.strategy_params(), broker.spec(symbol))
        for bar in broker.rates(symbol, "M5", bars):
            signals.extend(engine.on_bar(bar))
    return settings, signals


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------
def test_exactly_two_complete_configurations():
    assert list(CONFIGS) == ["A", "B"]
    a, b = resolve("A"), resolve("B")
    assert (a.trend, a.order_block, a.entry) == ("H1", "M15", "M5")
    assert (b.trend, b.order_block, b.entry) == ("H4", "H1", "M15")
    assert a.entry_seconds == 300
    assert b.entry_seconds == 900
    assert a.entry != b.entry
    assert [item["config"] for item in options()] == ["A", "B"]
    assert resolve(None) is a
    assert resolve("b") is b
    with pytest.raises(ValueError):
        resolve("C")


def test_default_is_option_a_and_uppercase_is_accepted():
    assert Settings().timeframe_config == "A"
    assert Settings(timeframe_config="b").timeframe_config == "B"
    params = Settings().strategy_params()
    assert params.timeframe_config == "A"


def test_config_hash_changes_with_timeframe_selection():
    base = Settings(timeframe_config="A")
    other = Settings(timeframe_config="B")
    assert base.config_hash() != other.config_hash()


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------
def test_timeframe_config_persists_through_settings_store(tmp_path):
    settings = Settings(database_path=tmp_path / "trading.db")
    db = Database(settings.database_path)
    store = ConfigStore(db, settings)
    store.update({"timeframe_config": "B"}, actor="test")
    db.close()

    reopened = Database(settings.database_path)
    restored = ConfigStore(reopened, settings).settings
    assert restored.timeframe_config == "B"
    assert restored.timeframes().entry == "M15"
    assert restored.strategy_params().timeframe_config == "B"
    reopened.close()


# ---------------------------------------------------------------------------
# Engine: confirmation runs on the configured entry timeframe
# ---------------------------------------------------------------------------
def test_option_a_confirms_on_m5_and_labels_every_signal():
    settings, signals = _collect("A", bars=3000)
    assert signals, "Option A fixture should produce signals"
    expected = settings.timeframes().as_dict()
    for signal in signals:
        assert signal.timeframes == expected
        assert signal.timeframes["entry"] == "M5"
        # Both entry paths act on completed base M5 candles.
        assert signal.engulf_bar.time % 300 == 0
        if signal.rejection_bar is not None:
            assert signal.entry_path == "rejection"
            assert signal.rejection_bar.time % 300 == 0
        assert signal.entry_path in ("rejection", "engulfing")
        assert signal.signal_time - signal.engulf_bar.time == 300
        assert signal_diagnostics(signal, settings.strategy_params())["timeframe_config"] == "A"


def test_option_b_confirms_on_m15_and_labels_every_signal():
    settings, signals = _collect("B", bars=6000)
    assert signals, "Option B fixture should produce signals"
    expected = settings.timeframes().as_dict()
    for signal in signals:
        assert signal.timeframes == expected
        assert signal.timeframes["entry"] == "M15"
        # Confirmation candles are completed M15 aggregates, never M5 bars.
        assert signal.engulf_bar.time % 900 == 0
        if signal.rejection_bar is not None:
            assert signal.entry_path == "rejection"
            assert signal.rejection_bar.time % 900 == 0
        assert signal.entry_path in ("rejection", "engulfing")
        assert signal.signal_time - signal.engulf_bar.time == 900
        diag = signal_diagnostics(signal, settings.strategy_params())
        assert diag["timeframe_config"] == "B"
        assert diag["timeframes"] == {"trend": "H4", "order_block": "H1", "entry": "M15"}


# ---------------------------------------------------------------------------
# Backtest records the configuration used
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("config", ["A", "B"])
def test_backtest_records_timeframes(config):
    settings = Settings(sim_history_bars=3000, timeframe_config=config)
    broker = SimBroker(settings, start_time=FIXED_START)
    data = {symbol: broker.rates(symbol, "M5", 3000) for symbol in SYMBOLS}
    specs = {symbol: broker.spec(symbol) for symbol in SYMBOLS}

    result = run_backtest(
        params=settings.strategy_params(),
        risk=settings.risk_params(),
        specs=specs,
        data=data,
    )
    expected = settings.timeframes().as_dict()
    assert result["timeframes"] == expected
    assert result["summary"]["timeframes"] == expected
    for trade in result["trades"]:
        assert trade["timeframes"] == expected
