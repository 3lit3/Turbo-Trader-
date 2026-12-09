"""Signal baseline for the current deterministic strategy.

The fixture stores only time-independent fields (indices, prices, RR,
structure indices), because the simulator anchors bar timestamps to the
current wall clock. It was regenerated for intentional, documented strategy
changes (order-block lifecycle: no bar-count expiry and first-touch
mitigation; entry confirmation: independent rejection and engulfing paths).
Trend, OB identification, rejection criteria and risk rules are unchanged.
"""
from __future__ import annotations

import json
from pathlib import Path

from backend.broker.sim import SimBroker
from backend.config import Settings
from backend.strategy.engine import SymbolEngine

FIXTURE = Path(__file__).parent / "fixtures" / "v1_signals.json"
SYMBOLS = ["Volatility 10 Index", "Volatility 25 Index", "Volatility 50 Index",
           "Volatility 75 Index", "Volatility 100 Index"]


def signal_key(signal) -> tuple:
    return (
        signal.signal_index,
        signal.direction.value,
        round(signal.entry_ref, 6),
        round(signal.stop_loss, 6),
        round(signal.take_profit, 6),
        round(signal.rr, 6),
        signal.tp_source,
        signal.ob.formed_index,
        signal.ob.bos_index,
        signal.rejection_index,
        signal.engulf_index,
    )


def collect() -> dict[str, list]:
    settings = Settings(sim_history_bars=4000)
    # Fixed, hour-aligned start: the baseline must not depend on the wall clock.
    broker = SimBroker(settings, start_time=1_800_000_000 - 1_800_000_000 % 3600)
    out: dict[str, list] = {}
    for symbol in SYMBOLS:
        bars = broker.rates(symbol, "M5", 4000)
        engine = SymbolEngine(symbol, settings.strategy_params(), broker.spec(symbol))
        signals = []
        for bar in bars:
            signals.extend(engine.on_bar(bar))
        out[symbol] = [list(signal_key(s)) for s in signals]
    return out


def test_option_a_signal_baseline():
    assert FIXTURE.exists(), f"missing baseline fixture {FIXTURE}"
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))
    actual = collect()
    assert actual == expected, (
        "Option A signals changed versus the recorded lifecycle baseline; "
        "update the fixture only for an intentional, documented lifecycle change"
    )
    assert any(expected.values()), "baseline should contain at least one signal"
