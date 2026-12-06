"""The accelerated simulator clock must freeze while approval is pending."""
from __future__ import annotations

import asyncio

import pytest

from backend.broker.sim import SimBroker
from backend.config import Settings
from backend.core.db import Database, make_expiry
from backend.services.config_store import ConfigStore
from backend.services.trading import TradingService


def _proposal(symbol: str) -> dict:
    return {
        "id": "p" * 32,
        "symbol": symbol,
        "direction": "BULL",
        "expires_at": make_expiry(15),
        "entry": 100.0,
        "stop_loss": 99.0,
        "take_profit": 103.0,
        "volume": 0.01,
        "risk_money": 100.0,
        "rr": 3.0,
        "dedupe_key": f"clock:{symbol}",
    }


@pytest.mark.asyncio
async def test_sim_clock_pauses_while_proposal_pending(tmp_path):
    settings = Settings(
        database_path=tmp_path / "trading.db",
        sim_bar_seconds=0.3,
        sim_history_bars=400,
        history_bars=300,
        sim_pause_on_pending=True,
    )
    db = Database(settings.database_path)
    store = ConfigStore(db, settings)
    broker = SimBroker(store.settings)
    service = TradingService(store, db, broker)
    service._refresh_symbols()  # noqa: SLF001
    service._rebuild_engines_sync()  # noqa: SLF001
    assert service._symbols  # noqa: SLF001

    symbol = service._symbols[0]  # noqa: SLF001
    engine = service._engines[symbol]  # noqa: SLF001
    before = engine.bars[-1].time

    ok, why = db.create_proposal(
        _proposal(symbol), equity=broker.account().equity,
        max_aggregate_risk_pct=3.0, max_concurrent_trades=5, max_per_symbol=1,
    )
    assert ok, why

    await asyncio.sleep(0.8)
    await service.scan_once()
    assert engine.bars[-1].time == before, "simulated clock advanced during approval"
    assert service.overview()["sim_paused"] is True

    # Resolving the proposal releases the clock.
    assert db.claim_for_execution("p" * 32, "test") is not None
    await asyncio.sleep(0.8)
    await service.scan_once()
    assert engine.bars[-1].time > before, "simulated clock did not resume"
    db.close()
