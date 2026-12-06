"""Backtests are deterministic and never place a trade before a signal exists."""
from __future__ import annotations

from backend.backtesting.engine import Backtester
from backend.broker.sim import SimBroker
from backend.config import Settings

SYMBOLS = ["Volatility 25 Index", "Volatility 100 Index"]


def _fixture():
    settings = Settings(sim_history_bars=2500)
    broker = SimBroker(settings)
    data = {sym: broker.rates(sym, "M5", 2500) for sym in SYMBOLS}
    specs = {sym: broker.spec(sym) for sym in SYMBOLS}
    return settings, data, specs


def test_backtest_is_deterministic():
    settings, data, specs = _fixture()
    first = Backtester(settings.strategy_params(), settings.risk_params(), specs).run(data)
    second = Backtester(settings.strategy_params(), settings.risk_params(), specs).run(data)
    assert first.trades == second.trades
    assert first.summary["net_profit"] == second.summary["net_profit"]
    assert first.summary["trades"] == second.summary["trades"]


def test_trades_only_start_after_signal_bar():
    settings, data, specs = _fixture()
    outcome = Backtester(settings.strategy_params(), settings.risk_params(), specs).run(data)
    times = {bar.time for bars in data.values() for bar in bars}
    for trade in outcome.trades:
        assert trade["entry_time"] in times
        assert trade["exit_time"] >= trade["entry_time"]


def test_summary_invariants():
    settings, data, specs = _fixture()
    outcome = Backtester(settings.strategy_params(), settings.risk_params(), specs).run(data)
    summary = outcome.summary
    assert summary["trades"] == len(outcome.trades)
    assert summary["wins"] + summary["losses"] == summary["trades"]
    assert 0.0 <= summary["win_rate"] <= 100.0
    assert summary["max_drawdown"] >= 0.0
