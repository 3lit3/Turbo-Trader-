"""Approval-time guards: ATR drift tolerance and confirmation invalidation."""
from __future__ import annotations

from backend.broker.base import OrderResult
from backend.config import Settings
from backend.core.db import Database, make_expiry
from backend.core.models import (
    AccountSnapshot,
    Direction,
    Quote,
    SymbolSpec,
)
from backend.risk.levels import drift_reason, rejection_invalidated
from backend.services.config_store import ConfigStore
from backend.services.trading import TradingService

SYMBOL = "Volatility 30 (1s) Index"


class FakeBroker:
    name = "fake"
    connected = True

    def __init__(self, quote: Quote) -> None:
        self.quote = quote
        self.orders: list[dict] = []
        self.spec_obj = SymbolSpec(
            symbol=SYMBOL, digits=2, point=0.01, tick_size=0.01, tick_value_loss=0.01,
            volume_min=0.01, volume_step=0.01, volume_max=100.0, stops_level=0,
            spread_points=2.0,
        )

    def spec(self, symbol: str) -> SymbolSpec:
        return self.spec_obj

    def tick(self, symbol: str) -> Quote:
        return self.quote

    def account(self) -> AccountSnapshot:
        return AccountSnapshot(balance=10_000.0, equity=10_000.0, free_margin=10_000.0,
                               leverage=1000)

    def place_market(self, **kwargs) -> OrderResult:
        self.orders.append(kwargs)
        return OrderResult(True, ticket=42, price=self.quote.ask, message="filled")


def _proposal(signal_id: str) -> dict:
    return {
        "id": signal_id,
        "symbol": SYMBOL,
        "direction": "BULL",
        "status": "PROPOSED",
        "entry": 100.0,
        "stop_loss": 99.0,
        "take_profit": 103.0,
        "volume": 1.0,
        "risk_money": 100.0,
        "reward_money": 300.0,
        "rr": 3.0,
        "atr": 2.0,
        "atr_mult": 0.25,
        "risk_pct": 1.0,
        "spread_points": 2.0,
        "bias": "BULL",
        "ob": {"low": 99.0, "high": 101.0},
        "confirmation": {
            "rejection": {"low": 99.5, "high": 101.0},
            "engulfing": {"low": 99.4, "high": 101.2},
            "type": "rejection + engulfing",
        },
        "tp_source": "h1_swing_high",
        "volatility": {"ratio": 1.0, "regime": "normal", "allowed": ["normal"]},
        "created_at": "2026-12-06T00:00:00+00:00",
        "expires_at": make_expiry(15),
        "config_hash": "test",
        "symbol_spec": {},
        "meta": {},
        "dedupe_key": f"guard:{signal_id}",
    }


def _service(tmp_path, quote: Quote):
    settings = Settings(database_path=tmp_path / "trading.db")
    db = Database(settings.database_path)
    store = ConfigStore(db, settings)
    broker = FakeBroker(quote)
    return TradingService(store, db, broker), db, broker, settings


def _claim(db: Database, signal_id: str) -> dict:
    ok, why = db.create_proposal(
        _proposal(signal_id), equity=10_000.0, max_aggregate_risk_pct=3.0,
        max_concurrent_trades=5, max_per_symbol=1,
    )
    assert ok, why
    row = db.claim_for_execution(signal_id, "test")
    assert row is not None
    return row


def _audit_failure(db: Database) -> dict:
    for row in db.list_audit(50):
        if row["event"] == "execution_failed":
            return row["detail"]
    raise AssertionError("no execution_failed audit entry")


def test_small_move_executes(tmp_path):
    quote = Quote(symbol=SYMBOL, bid=100.18, ask=100.2, time=0, spread_points=2.0)
    service, db, broker, settings = _service(tmp_path, quote)
    row = _claim(db, "a" * 32)

    result = __import__("asyncio").run(service._execute_claimed(row, settings, "test"))

    assert result["ok"] is True
    assert len(broker.orders) == 1
    assert db.get("a" * 32)["status"] == "OPEN"
    db.close()


def test_excessive_drift_is_stale_with_diagnostics(tmp_path):
    quote = Quote(symbol=SYMBOL, bid=102.48, ask=102.5, time=0, spread_points=2.0)
    service, db, _, settings = _service(tmp_path, quote)
    row = _claim(db, "b" * 32)

    result = __import__("asyncio").run(service._execute_claimed(row, settings, "test"))

    assert result["ok"] is False
    assert db.get("b" * 32)["status"] == "STALE"
    detail = _audit_failure(db)
    assert detail["drift"] == 2.5
    assert detail["tolerance"] == 2.0  # 1.0 ATR default × ATR 2.0
    db.close()


def test_price_through_rejection_wick_is_stale(tmp_path):
    quote = Quote(symbol=SYMBOL, bid=99.38, ask=99.4, time=0, spread_points=2.0)
    service, db, broker, settings = _service(tmp_path, quote)
    row = _claim(db, "c" * 32)

    result = __import__("asyncio").run(service._execute_claimed(row, settings, "test"))

    assert result["ok"] is False
    assert broker.orders == []
    assert db.get("c" * 32)["status"] == "STALE"
    assert "rejection low" in db.get("c" * 32)["error"]
    db.close()


def test_drift_reason_boundaries():
    assert drift_reason(100.0, 100.5, atr=2.0, max_atr_fraction=1.0) is None
    assert drift_reason(100.0, 103.0, atr=2.0, max_atr_fraction=1.0) is not None
    assert drift_reason(100.0, 100.5, atr=0.0, max_atr_fraction=1.0) is not None


def test_rejection_invalidation_directions():
    assert rejection_invalidated(Direction.BULL, 99.4, 99.5, 101.0) is not None
    assert rejection_invalidated(Direction.BULL, 99.6, 99.5, 101.0) is None
    assert rejection_invalidated(Direction.BEAR, 101.1, 99.0, 101.0) is not None
    assert rejection_invalidated(Direction.BEAR, 100.9, 99.0, 101.0) is None


def test_default_tolerance_covers_the_reported_case():
    # Reported signal: ATR 18.09558, entry 7270.429, approved 34s later.
    settings = Settings()
    assert settings.max_price_drift_atr == 1.0
    assert drift_reason(7270.429, 7274.0, 18.09558, settings.max_price_drift_atr) is None
