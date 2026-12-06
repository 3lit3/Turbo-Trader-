"""Persistence invariants: atomic approval, exposure limits, single-use signals."""
from __future__ import annotations

from backend.core.db import Database, make_expiry


def _proposal(signal_id: str, symbol: str = "Volatility 75 Index",
              risk: float = 100.0) -> dict:
    return {
        "id": signal_id,
        "symbol": symbol,
        "direction": "BULL",
        "expires_at": make_expiry(15),
        "entry": 100.0,
        "stop_loss": 99.0,
        "take_profit": 103.0,
        "volume": 1.0,
        "risk_money": risk,
        "rr": 3.0,
        "dedupe_key": f"{symbol}:{signal_id}",
    }


def _create(db: Database, proposal: dict, *, equity: float = 10_000.0,
            max_agg: float = 3.0, max_conc: int = 5, max_sym: int = 1):
    return db.create_proposal(
        proposal, equity=equity, max_aggregate_risk_pct=max_agg,
        max_concurrent_trades=max_conc, max_per_symbol=max_sym,
    )


def test_claim_for_execution_is_single_use(tmp_path):
    db = Database(tmp_path / "trading.db")
    ok, why = _create(db, _proposal("a" * 32))
    assert ok, why

    claimed = db.claim_for_execution("a" * 32, "dashboard")
    assert claimed is not None and claimed["status"] == "EXECUTING"

    # A second approval (e.g. Telegram racing the dashboard) must fail.
    assert db.claim_for_execution("a" * 32, "telegram") is None
    assert db.get("a" * 32)["status"] == "EXECUTING"
    db.close()


def test_aggregate_risk_cap_enforced_at_creation(tmp_path):
    db = Database(tmp_path / "trading.db")
    ok, why = _create(db, _proposal("b" * 32, symbol="A", risk=400.0))
    assert not ok and "aggregate risk" in why
    db.close()


def test_per_symbol_and_concurrency_limits(tmp_path):
    db = Database(tmp_path / "trading.db")
    assert _create(db, _proposal("c" * 32, symbol="A"))[0]
    ok, why = _create(db, _proposal("d" * 32, symbol="A"))
    assert not ok and "per-symbol" in why

    # Concurrency counts live slots (executing/open), not merely proposed ideas.
    assert db.claim_for_execution("c" * 32, "test") is not None
    ok, why = _create(db, _proposal("e" * 32, symbol="B"), max_conc=1)
    assert not ok and "concurrent" in why
    db.close()


def test_duplicate_dedupe_key_rejected(tmp_path):
    db = Database(tmp_path / "trading.db")
    first = _proposal("f" * 32)
    assert _create(db, first)[0]
    second = _proposal("g" * 32, symbol="B")
    second["dedupe_key"] = first["dedupe_key"]
    ok, why = _create(db, second)
    assert not ok and "duplicate" in why
    db.close()


def test_expiry_sweep(tmp_path):
    db = Database(tmp_path / "trading.db")
    proposal = _proposal("h" * 32)
    proposal["expires_at"] = "2000-01-01T00:00:00+00:00"
    assert _create(db, proposal)[0]
    assert db.expire_stale() == ["h" * 32]
    assert db.get("h" * 32)["status"] == "EXPIRED"
    db.close()
