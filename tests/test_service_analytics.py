"""TradingService analytics sources and kill-switch approval guard."""
from __future__ import annotations

import pytest

from backend.broker.sim import SimBroker
from backend.config import Settings
from backend.core.db import Database, make_expiry
from backend.services.config_store import ConfigStore
from backend.services.trading import TradingService


def _service(tmp_path, **overrides):
    settings = Settings(database_path=tmp_path / "trading.db",
                        sim_history_bars=3000, history_bars=2500, **overrides)
    db = Database(settings.database_path)
    store = ConfigStore(db, settings)
    broker = SimBroker(store.settings)
    service = TradingService(store, db, broker)
    service._refresh_symbols()  # noqa: SLF001
    service._rebuild_engines_sync()  # noqa: SLF001
    return service, db, store


def _seed_closed_trade(db: Database, symbol: str) -> str:
    signal_id = "c" * 32
    proposal = {
        "id": signal_id, "symbol": symbol, "direction": "BULL",
        "expires_at": make_expiry(15), "entry": 100.0, "stop_loss": 99.0,
        "take_profit": 103.0, "volume": 1.0, "risk_money": 100.0, "rr": 3.0,
        "dedupe_key": f"analytics:{symbol}",
        "payload": {},
        "bias": "BULL", "atr": 2.0, "spread_points": 20.0,
        "confirmation": {"rejection": {"low": 99.5}, "engulfing": {"body": 0.7}},
        "volatility": {"ratio": 1.0, "regime": "normal"},
        "ob": {"low": 99.0, "high": 101.0},
    }
    ok, why = db.create_proposal(proposal, equity=10_000.0, max_aggregate_risk_pct=3.0,
                                 max_concurrent_trades=5, max_per_symbol=1)
    assert ok, why
    assert db.claim_for_execution(signal_id, "test") is not None
    db.mark_open(signal_id, entry=100.0, sl=99.0, tp=103.0, volume=1.0,
                 risk_money=100.0, rr=3.0, ticket=1)
    db.close_signal(signal_id, pnl=-100.0, close_price=99.0, reason="SL")
    return signal_id


def test_warmup_does_not_retain_historical_signals(tmp_path):
    # Fixed clock start keeps the simulated history deterministic.
    start = 1_800_000_000 - 1_800_000_000 % 14400
    settings = Settings(database_path=tmp_path / "trading.db",
                        sim_history_bars=3000, history_bars=3000)
    db = Database(settings.database_path)
    store = ConfigStore(db, settings)
    broker = SimBroker(store.settings, start_time=start)
    service = TradingService(store, db, broker)
    service._refresh_symbols()  # noqa: SLF001
    service._rebuild_engines_sync()  # noqa: SLF001

    engines = list(service._engines.values())
    assert engines
    # The warm-up replay does produce signals (engine stats), but none may be
    # retained: the chart must only draw genuinely live signals.
    assert any(e.stats["signal"] > 0 for e in engines)
    assert all(e.signals == [] for e in engines)
    db.close()


@pytest.mark.asyncio
async def test_analytics_live_and_backtest_sources(tmp_path):
    service, db, _ = _service(tmp_path)
    symbol = service._symbols[0]  # noqa: SLF001
    _seed_closed_trade(db, symbol)

    live = service.analytics("live")
    assert live["source"] == "live"
    assert live["overall"]["trades"] == 1
    assert symbol in live["by_instrument"]
    assert live["losses"]["total_losses"] == 1

    result = await service.run_backtest_async(bars=2000)
    assert result["ok"]
    backtest = service.analytics("backtest", result["id"])
    assert backtest["source"] == "backtest"
    assert backtest["run"]["id"] == result["id"]
    assert backtest["overall"]["trades"] == result["summary"]["trades"]
    db.close()


@pytest.mark.asyncio
async def test_kill_switch_blocks_approval(tmp_path):
    service, db, _ = _service(tmp_path, kill_switch=True)
    result = await service.approve("x" * 32, "test")
    assert result == {"ok": False, "message": "kill switch is enabled"}
    db.close()
