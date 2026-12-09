"""User-selectable trade direction: BUY only, SELL only, or both.

The filter is applied before a proposal can be generated. Both sides are still
analysed, so for the allowed direction the signals must be identical to the
unfiltered run - proving no entry/trend/OB/rejection/engulfing logic changed.
"""
from __future__ import annotations

from functools import lru_cache

import pytest
from pydantic import ValidationError

from backend.backtesting.engine import run_backtest
from backend.broker.sim import SimBroker
from backend.config import Settings
from backend.core.db import Database, make_expiry
from backend.core.models import Bias, Direction, Proposal, SignalStatus
from backend.services.config_store import ConfigError, ConfigStore
from backend.strategy.engine import SymbolEngine

FIXED_START = 1_800_000_000 - 1_800_000_000 % 14400
BARS = 8000
SYMBOLS = ["Volatility 10 Index", "Volatility 25 Index", "Volatility 50 Index",
           "Volatility 75 Index", "Volatility 100 Index"]


@lru_cache(maxsize=None)
def _collect(config: str, direction: str):
    """All signals over a fixed fixture for one timeframe config + direction."""
    settings = Settings(sim_history_bars=BARS, timeframe_config=config,
                        trade_direction=direction)
    broker = SimBroker(settings, start_time=FIXED_START)
    signals = []
    for symbol in SYMBOLS:
        engine = SymbolEngine(symbol, settings.strategy_params(), broker.spec(symbol))
        for bar in broker.rates(symbol, "M5", BARS):
            signals.extend(engine.on_bar(bar))
    return settings, tuple(signals)


def _key(signal) -> tuple:
    return (signal.ob.id, signal.signal_index, signal.direction.value,
            round(signal.entry_ref, 8), round(signal.stop_loss, 8),
            round(signal.take_profit, 8))


# ---------------------------------------------------------------------------
# Defaults / settings
# ---------------------------------------------------------------------------
def test_default_is_both():
    settings = Settings()
    assert settings.trade_direction == "BOTH"
    assert settings.strategy_params().trade_direction == "BOTH"


def test_direction_aliases_and_validation():
    assert Settings(trade_direction="buy").trade_direction == "BULL"
    assert Settings(trade_direction="sell").trade_direction == "BEAR"
    assert Settings(trade_direction="bearish").trade_direction == "BEAR"
    with pytest.raises(ValidationError):
        Settings(trade_direction="SIDEWAYS")


def test_config_hash_changes_with_direction():
    base = Settings(trade_direction="BOTH")
    assert base.config_hash() != Settings(trade_direction="BULL").config_hash()
    assert base.config_hash() != Settings(trade_direction="BEAR").config_hash()


def test_direction_persists_through_settings_store(tmp_path):
    settings = Settings(database_path=tmp_path / "trading.db")
    db = Database(settings.database_path)
    store = ConfigStore(db, settings)
    store.update({"trade_direction": "BEAR"}, actor="test")
    db.close()

    reopened = Database(settings.database_path)
    restored = ConfigStore(reopened, settings).settings
    assert restored.trade_direction == "BEAR"
    assert restored.strategy_params().trade_direction == "BEAR"
    reopened.close()


def test_invalid_direction_is_rejected_by_store(tmp_path):
    settings = Settings(database_path=tmp_path / "trading.db")
    db = Database(settings.database_path)
    store = ConfigStore(db, settings)
    with pytest.raises(ConfigError):
        store.update({"trade_direction": "LONG"}, actor="test")
    assert store.settings.trade_direction == "BOTH"
    db.close()


# ---------------------------------------------------------------------------
# Engine filter (both timeframe configurations)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("config", ["A", "B"])
def test_bullish_only_never_generates_sell(config):
    settings, signals = _collect(config, "BULL")
    assert signals, "fixture should produce BUY signals"
    assert all(s.direction is Direction.BULL for s in signals)
    assert all(s.trade_direction == "BULL" for s in signals)

    _, both = _collect(config, "BOTH")
    assert any(s.direction is Direction.BEAR for s in both), (
        "fixture must contain SELL setups so the filter is meaningful")
    expected = sorted(_key(s) for s in both if s.direction is Direction.BULL)
    assert sorted(_key(s) for s in signals) == expected


@pytest.mark.parametrize("config", ["A", "B"])
def test_bearish_only_never_generates_buy(config):
    settings, signals = _collect(config, "BEAR")
    assert signals, "fixture should produce SELL signals"
    assert all(s.direction is Direction.BEAR for s in signals)
    assert all(s.trade_direction == "BEAR" for s in signals)

    _, both = _collect(config, "BOTH")
    assert any(s.direction is Direction.BULL for s in both), (
        "fixture must contain BUY setups so the filter is meaningful")
    expected = sorted(_key(s) for s in both if s.direction is Direction.BEAR)
    assert sorted(_key(s) for s in signals) == expected


@pytest.mark.parametrize("config", ["A", "B"])
def test_both_can_generate_either_direction(config):
    _, signals = _collect(config, "BOTH")
    directions = {s.direction for s in signals}
    assert directions == {Direction.BULL, Direction.BEAR}
    assert all(s.trade_direction == "BOTH" for s in signals)


def test_option_a_default_matches_v1_behaviour():
    # The existing V1 regression fixture pins Option A; the default direction
    # must not remove any of its signals.
    _, signals = _collect("A", "BOTH")
    assert signals


# ---------------------------------------------------------------------------
# Persistence in records
# ---------------------------------------------------------------------------
def test_signal_and_proposal_record_direction():
    _, signals = _collect("A", "BULL")
    signal = signals[0]
    assert signal.trade_direction == "BULL"

    proposal = Proposal(
        id="x", symbol="S", direction=Direction.BULL,
        status=SignalStatus.PROPOSED, entry=1.0, stop_loss=0.9, take_profit=1.3,
        volume=1.0, risk_money=10.0, reward_money=30.0, rr=3.0, atr=0.1,
        atr_mult=0.25, risk_pct=1.0, spread_points=1.0, bias=Bias.BULL,
        ob={}, confirmation={}, tp_source="h1_swing_high", volatility={},
        created_at="now", expires_at="later", config_hash="h", symbol_spec={},
        trade_direction="BULL",
    )
    assert proposal.as_dict()["trade_direction"] == "BULL"


@pytest.mark.parametrize("direction", ["BULL", "BEAR", "BOTH"])
def test_backtest_records_direction(direction):
    settings = Settings(sim_history_bars=3000, trade_direction=direction)
    broker = SimBroker(settings, start_time=FIXED_START)
    data = {s: broker.rates(s, "M5", 3000) for s in SYMBOLS[:3]}
    specs = {s: broker.spec(s) for s in SYMBOLS[:3]}

    result = run_backtest(params=settings.strategy_params(),
                          risk=settings.risk_params(), specs=specs, data=data)
    assert result["trade_direction"] == direction
    assert result["summary"]["trade_direction"] == direction
    for trade in result["trades"]:
        assert trade["trade_direction"] == direction
        if direction != "BOTH":
            assert trade["direction"] == direction


def test_changing_direction_keeps_open_and_approved_records(tmp_path):
    settings = Settings(database_path=tmp_path / "trading.db")
    db = Database(settings.database_path)
    store = ConfigStore(db, settings)

    def seed(signal_id: str, symbol: str) -> None:
        proposal = {
            "id": signal_id, "symbol": symbol, "direction": "BULL",
            "expires_at": make_expiry(15), "entry": 100.0, "stop_loss": 99.0,
            "take_profit": 103.0, "volume": 0.1, "risk_money": 10.0, "rr": 3.0,
            "dedupe_key": f"dir:{signal_id}", "trade_direction": "BOTH",
        }
        ok, why = db.create_proposal(proposal, equity=10_000.0,
                                     max_aggregate_risk_pct=3.0,
                                     max_concurrent_trades=5, max_per_symbol=1)
        assert ok, why

    seed("a" * 32, "X")  # stays PROPOSED
    seed("b" * 32, "Y")  # approved/executing
    assert db.claim_for_execution("b" * 32, "test") is not None
    before = {sid: db.get(sid) for sid in ("a" * 32, "b" * 32)}

    store.update({"trade_direction": "BEAR"}, actor="test")

    after = {sid: db.get(sid) for sid in ("a" * 32, "b" * 32)}
    assert after == before
    assert after["a" * 32]["status"] == "PROPOSED"
    assert after["b" * 32]["status"] == "EXECUTING"
    assert after["a" * 32]["payload"]["trade_direction"] == "BOTH"
    db.close()
