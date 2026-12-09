"""Signal-time diagnostics are recorded and never reconstructed from the future."""
from __future__ import annotations

from backend.analytics.diagnostics import signal_diagnostics
from backend.analytics.metrics import normalize_signal
from backend.broker.sim import SimBroker
from backend.config import Settings
from backend.core.db import Database, make_expiry
from backend.strategy.engine import SymbolEngine

FIXED_START = 1_800_000_000 - 1_800_000_000 % 3600
SYMBOL = "Volatility 75 Index"


def _first_signal():
    settings = Settings(sim_history_bars=4000)
    broker = SimBroker(settings, start_time=FIXED_START)
    engine = SymbolEngine(SYMBOL, settings.strategy_params(), broker.spec(SYMBOL))
    for bar in broker.rates(SYMBOL, "M5", 4000):
        signals = engine.on_bar(bar)
        if signals:
            return settings, signals[0]
    raise AssertionError("fixture produced no signal")


def test_diagnostics_capture_signal_time_values():
    settings, signal = _first_signal()
    diag = signal_diagnostics(signal, settings.strategy_params())
    assert diag["timeframes"] == {"trend": "H1", "order_block": "M15", "entry": "M5"}
    assert diag["h1_trend"] == signal.bias.value
    assert diag["order_block"]["high"] == signal.ob.high
    assert diag["order_block"]["low"] == signal.ob.low
    assert diag["order_block"]["age_bars_m15"] >= 0
    assert diag["order_block"]["mitigated"] is True
    assert diag["order_block"]["mitigation_time"] is not None
    assert diag["order_block"]["mitigation_time"] <= diag["signal_time"]
    assert diag["order_block"]["structurally_invalidated"] is False
    assert diag["entry_path"] == signal.entry_path
    if signal.rejection_bar is not None:
        assert diag["rejection"]["time"] == signal.rejection_bar.time
        assert 0 <= diag["rejection"]["penetration_pct"] <= 1.5
    else:
        assert diag["rejection"] is None
        assert diag["entry_path"] == "engulfing"
    assert diag["engulfing"]["time"] == signal.engulf_bar.time
    assert diag["engulfing"]["body"] == signal.engulf_bar.body
    assert diag["atr"] == signal.atr
    assert diag["volatility_regime"] == signal.regime.value
    assert diag["signal_time"] == signal.engulf_bar.time + 300


def test_normalize_signal_reads_payload_diagnostics():
    row = {
        "id": "x" * 32, "symbol": "S", "direction": "BULL", "status": "CLOSED",
        "entry": 100.0, "sl": 99.0, "tp": 103.0, "risk_money": 10.0, "pnl": 5.0,
        "payload": {"meta": {"diagnostics": {"h1_trend": "BULL", "atr": 2.0}}},
    }
    trade = normalize_signal(row)
    assert trade["diagnostics"]["h1_trend"] == "BULL"
    assert trade["r_multiple"] == 0.5


def test_mark_open_records_execution_time(tmp_path):
    db = Database(tmp_path / "trading.db")
    proposal = {
        "id": "a" * 32, "symbol": "X", "direction": "BULL",
        "expires_at": make_expiry(15), "entry": 100.0, "stop_loss": 99.0,
        "take_profit": 103.0, "volume": 0.1, "risk_money": 10.0, "rr": 3.0,
        "dedupe_key": "diag:1",
    }
    ok, why = db.create_proposal(proposal, equity=10_000.0, max_aggregate_risk_pct=3.0,
                                 max_concurrent_trades=5, max_per_symbol=1)
    assert ok, why
    assert db.claim_for_execution("a" * 32, "test") is not None
    before = db.get("a" * 32)
    assert before["opened_at"] is None
    db.mark_open("a" * 32, entry=100.0, sl=99.0, tp=103.0, volume=0.1,
                 risk_money=10.0, rr=3.0, ticket=1)
    assert db.get("a" * 32)["opened_at"] is not None
    db.close()
