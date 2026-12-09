"""The engine must never use future bars: a prefix run equals a truncated full run."""
from __future__ import annotations

from backend.broker.sim import SimBroker
from backend.config import Settings
from backend.strategy.engine import SymbolEngine

SYMBOL = "Volatility 100 Index"


def _run(bars) -> SymbolEngine:
    engine = SymbolEngine(SYMBOL, Settings().strategy_params())
    for bar in bars:
        engine.on_bar(bar)
    return engine


def _key(signal) -> tuple:
    return (
        signal.signal_index,
        signal.direction.value,
        round(signal.entry_ref, 8),
        round(signal.stop_loss, 8),
        round(signal.take_profit, 8),
        round(signal.rr, 8),
        signal.ob.id,
        signal.tp_source,
    )


def test_prefix_run_matches_full_run():
    settings = Settings(sim_history_bars=4000)
    broker = SimBroker(settings)
    bars = broker.rates(SYMBOL, "M5", 4000)
    assert len(bars) == 4000

    full = _run(bars)
    assert full.signals, "fixture should produce at least one deterministic signal"

    for cutoff in (1200, 2000, 3000, 3900):
        prefix = _run(bars[:cutoff])
        expected = [_key(s) for s in full.signals if s.signal_index < cutoff]
        actual = [_key(s) for s in prefix.signals]
        assert actual == expected, f"look-ahead detected at cutoff {cutoff}"


def test_signal_time_is_next_bar_after_confirmation():
    settings = Settings(sim_history_bars=4000)
    broker = SimBroker(settings)
    engine = _run(broker.rates(SYMBOL, "M5", 4000))
    for signal in engine.signals:
        assert signal.engulf_time == signal.engulf_bar.time + 300
        assert signal.signal_time == signal.engulf_time
        if signal.rejection_index is not None:
            assert signal.rejection_index <= signal.engulf_index
