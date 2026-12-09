"""Version 2 backtest upgrades: costs, OOS, walk-forward, exports, determinism."""
from __future__ import annotations

import json

from backend.backtesting.engine import (
    Backtester,
    run_backtest,
    run_out_of_sample,
    run_walk_forward,
)
from backend.broker.sim import SimBroker
from backend.config import Settings

FIXED_START = 1_800_000_000 - 1_800_000_000 % 3600
SYMBOLS = ["Volatility 50 Index", "Volatility 75 Index", "Volatility 100 Index"]


def _fixture(bars: int = 4000):
    settings = Settings(sim_history_bars=bars)
    broker = SimBroker(settings, start_time=FIXED_START)
    data = {s: broker.rates(s, "M5", bars) for s in SYMBOLS}
    specs = {s: broker.spec(s) for s in SYMBOLS}
    return settings, data, specs


def _backtester(settings, specs, **kwargs) -> Backtester:
    return Backtester(settings.strategy_params(), settings.risk_params(), specs, **kwargs)


def _all_trades():
    settings, data, specs = _fixture()
    outcome = _backtester(settings, specs).run(data)
    assert outcome.trades, "fixture should produce trades"
    return settings, data, specs, outcome


def test_costs_reduce_pnl_and_slippage_worsens_entry():
    settings, data, specs, base = _all_trades()
    costed = _backtester(settings, specs, commission_per_lot=1.0, slippage_points=5).run(data)
    assert costed.summary["trades"] <= base.summary["trades"]
    # Costs always reduce the aggregate result.
    assert costed.summary["net_profit"] < base.summary["net_profit"]
    base_by_key = {(t["ob_id"], t["entry_time"]): t for t in base.trades}
    compared = 0
    for trade in costed.trades:
        # Every trade accounts for its commission exactly.
        assert trade["commission"] == round(1.0 * trade["volume"], 2)
        assert trade["pnl"] == round(trade["gross_pnl"] - trade["commission"], 2)
        original = base_by_key.get((trade["ob_id"], trade["entry_time"]))
        if original is None:
            continue
        compared += 1
        # Slippage always worsens the fill price.
        if trade["direction"] == "BULL":
            assert trade["entry"] >= original["entry"]
        else:
            assert trade["entry"] <= original["entry"]
    assert compared >= 1


def test_run_backtest_keeps_config_and_loss_analysis():
    settings, data, specs = _fixture()
    result = run_backtest(
        params=settings.strategy_params(), risk=settings.risk_params(), specs=specs,
        data=data, commission_per_lot=0.5, slippage_points=1.0,
    )
    summary = result["summary"]
    assert result["source"] == "backtest"
    assert summary["engine_version"] == "2.0"
    assert summary["costs"] == {"commission_per_lot": 0.5, "slippage_points": 1.0}
    assert "loss_analysis" in summary
    assert summary["by_direction"]
    assert summary["drawdown_curve"]
    assert summary["daily"] and summary["weekly"]


def test_backtest_is_reproducible_with_costs():
    settings, data, specs = _fixture()
    kwargs = dict(params=settings.strategy_params(), risk=settings.risk_params(),
                  specs=specs, data=data, commission_per_lot=0.25, slippage_points=2.0)
    first = run_backtest(**kwargs)
    second = run_backtest(**kwargs)
    assert first["trades"] == second["trades"]
    assert first["summary"]["net_profit"] == second["summary"]["net_profit"]
    assert first["summary"]["equity_curve"] == second["summary"]["equity_curve"]


def test_oos_windows_are_separated():
    settings, data, specs = _fixture()
    result = run_out_of_sample(_backtester(settings, specs), data, ratio=0.5)
    assert result["ok"]
    cutoff = result["split_time"]
    assert result["out_of_sample"]["trade_window"][0] == cutoff
    assert result["in_sample"]["trade_window"][1] == cutoff - 1
    assert "trades" in result["in_sample"] and "trades" in result["out_of_sample"]


def test_walk_forward_folds_are_sequential_and_deterministic():
    settings, data, specs = _fixture(bars=4500)
    first = run_walk_forward(_backtester(settings, specs), data, folds=3)
    second = run_walk_forward(_backtester(settings, specs), data, folds=3)
    assert first["ok"] and len(first["folds"]) == 3
    starts = [f["start"] for f in first["folds"]]
    assert starts == sorted(starts)
    assert starts == [f["start"] for f in second["folds"]]
    for a, b in zip(first["folds"], second["folds"]):
        assert a["summary"]["net_profit"] == b["summary"]["net_profit"]
        assert a["summary"]["trades"] == b["summary"]["trades"]


def test_exports_are_valid():
    settings, data, specs = _fixture()
    result = run_backtest(params=settings.strategy_params(), risk=settings.risk_params(),
                          specs=specs, data=data)
    from backend.analytics import exports
    parsed = json.loads(exports.backtest_json(result))
    assert parsed["summary"]["trades"] == result["summary"]["trades"]
    csv_text = exports.backtest_csv(result)
    header = csv_text.splitlines()[0]
    assert header.startswith("symbol,direction,entry")
    if result["trades"]:
        assert len(csv_text.splitlines()) == len(result["trades"]) + 1
