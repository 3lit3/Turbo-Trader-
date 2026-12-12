"""Auto trading mode: toggle, safety guards, notifications and persistence."""
from __future__ import annotations

import asyncio

import pytest

from backend.broker.base import OrderResult
from backend.config import Settings
from backend.core.db import Database, make_expiry
from backend.core.models import (
    AccountSnapshot,
    Bar,
    Bias,
    Direction,
    OrderBlock,
    Quote,
    RawSignal,
    SymbolSpec,
    VolatilityRegime,
)
from backend.services.config_store import ConfigStore
from backend.services.trading import TradingService

SYMBOL = "Volatility 30 (1s) Index"


class FakeBroker:
    name = "fake"
    connected = True

    def __init__(self, quote: Quote) -> None:
        self.quote = quote
        self.orders: list[dict] = []
        self.order_ok = True
        self.order_message = ""
        self.fill_volume = 0.0
        self.retcode: int | None = None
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
        if not self.order_ok:
            return OrderResult(False, message=self.order_message or "order rejected",
                               retcode=self.retcode)
        return OrderResult(True, ticket=42, price=self.quote.ask, message="filled",
                           retcode=self.retcode, volume=self.fill_volume)


class CaptureNotifier:
    def __init__(self) -> None:
        self.proposals: list[dict] = []
        self.messages: list[str] = []

    async def start(self, service) -> None:  # noqa: ARG002
        return None

    async def stop(self) -> None:
        return None

    async def send_proposal(self, proposal: dict) -> None:
        self.proposals.append(proposal)

    async def send_message(self, text: str) -> None:
        self.messages.append(text)


def _service(tmp_path, **overrides):
    settings = Settings(database_path=tmp_path / "trading.db", **overrides)
    db = Database(settings.database_path)
    store = ConfigStore(db, settings)
    quote = Quote(symbol=SYMBOL, bid=100.0, ask=100.0, time=0, spread_points=2.0)
    broker = FakeBroker(quote)
    notifier = CaptureNotifier()
    service = TradingService(store, db, broker, notifier)
    service._specs = {SYMBOL: broker.spec(SYMBOL)}  # noqa: SLF001
    service._symbols = [SYMBOL]  # noqa: SLF001
    return service, db, broker, notifier


def _raw(symbol: str = SYMBOL) -> RawSignal:
    bar = Bar(time=100, open=99.5, high=101.0, low=99.4, close=100.5)
    ob = OrderBlock(
        id=f"{symbol}-B-1", symbol=symbol, direction=Direction.BULL,
        high=101.0, low=99.0, open=100.0, close=100.5,
        formed_index=90, formed_time=90, bos_index=95, bos_price=101.5,
    )
    return RawSignal(
        symbol=symbol, direction=Direction.BULL, ob=ob,
        entry_ref=100.0, stop_loss=99.0, take_profit=103.0, atr=2.0, rr=3.0,
        bias=Bias.BULL, volatility_ratio=1.0, regime=VolatilityRegime.NORMAL,
        tp_source="h1_swing_high", signal_index=100, signal_time=100,
        rejection_index=100, rejection_time=100, engulf_index=100, engulf_time=100,
        rejection_bar=bar, engulf_bar=bar, entry_path="rejection",
    )


def _seed_proposal(db: Database, signal_id: str, symbol: str, risk: float = 10.0) -> None:
    proposal = {
        "id": signal_id, "symbol": symbol, "direction": "BULL",
        "expires_at": make_expiry(15), "entry": 100.0, "stop_loss": 99.0,
        "take_profit": 103.0, "volume": 1.0, "risk_money": risk, "rr": 3.0,
        "atr": 2.0, "confirmation": {"rejection": None, "engulfing": None},
        "dedupe_key": f"seed:{signal_id}",
    }
    ok, why = db.create_proposal(
        proposal, equity=10_000.0, max_aggregate_risk_pct=3.0,
        max_concurrent_trades=5, max_per_symbol=1,
    )
    assert ok, why


def _seed_open_trade(db: Database, signal_id: str, symbol: str, risk: float = 10.0) -> None:
    _seed_proposal(db, signal_id, symbol, risk=risk)
    assert db.claim_for_execution(signal_id, "seed") is not None
    db.mark_open(signal_id, entry=100.0, sl=99.0, tp=103.0, volume=1.0,
                 risk_money=risk, rr=3.0, ticket=99)


def _audit_events(db: Database, event: str) -> list[dict]:
    return [row for row in db.list_audit(200) if row["event"] == event]


@pytest.mark.asyncio
async def test_manual_mode_still_requires_approval(tmp_path):
    service, db, broker, notifier = _service(tmp_path)
    assert service.auto_trading is False

    await service._on_raw_signal(_raw())  # noqa: SLF001

    assert broker.orders == []
    assert len(notifier.proposals) == 1
    assert notifier.messages == []
    rows = db.list_signals("PROPOSED", 10)
    assert len(rows) == 1
    assert rows[0]["payload"]["execution_mode"] == "MANUAL"
    db.close()


@pytest.mark.asyncio
async def test_auto_mode_executes_without_approval(tmp_path):
    service, db, broker, notifier = _service(tmp_path)
    service.set_auto_trading(True, actor="tester", reason="unit test")

    await service._on_raw_signal(_raw())  # noqa: SLF001

    assert len(broker.orders) == 1
    assert notifier.proposals == []  # no approval buttons for an executed trade
    assert len(notifier.messages) == 2
    started, result = notifier.messages
    assert "EXECUTION IN PROGRESS" in started
    assert "Confirmation: rejection candle" in started
    assert "Config A" in started
    assert "AUTO TRADE — SUCCESSFUL" in result
    assert "Execution price: 100.00000" in result
    assert "MT5 order: #42" in result
    assert "Status: SUCCESSFUL" in result
    rows = db.list_signals("OPEN", 10)
    assert len(rows) == 1
    assert rows[0]["payload"]["execution_mode"] == "AUTO"
    opened = _audit_events(db, "trade_opened")
    assert opened and opened[0]["actor"] == "auto"
    db.close()


@pytest.mark.asyncio
async def test_auto_mode_rejects_invalid_signal(tmp_path):
    service, db, broker, notifier = _service(tmp_path)
    service.set_auto_trading(True)

    raw = _raw()
    raw.take_profit = 100.4  # < min R:R
    await service._on_raw_signal(raw)  # noqa: SLF001

    assert broker.orders == []
    assert notifier.proposals == []
    assert len(notifier.messages) == 1
    assert "SIGNAL REJECTED" in notifier.messages[0]
    assert "below the 1.50 minimum" in notifier.messages[0]
    skipped = _audit_events(db, "signal_skipped")
    assert skipped and skipped[0]["detail"]["reason"] == "rr_below_min"
    db.close()


@pytest.mark.asyncio
async def test_auto_mode_enforces_aggregate_risk(tmp_path):
    service, db, broker, notifier = _service(
        tmp_path, risk_per_trade_pct=1.0, max_aggregate_risk_pct=1.0)
    service.set_auto_trading(True)
    # A pending proposal already reserves half of the 100.00 aggregate budget.
    _seed_proposal(db, "a" * 32, "Other instrument", risk=50.0)

    await service._on_raw_signal(_raw())  # noqa: SLF001

    assert broker.orders == []
    assert notifier.proposals == []
    rejected = _audit_events(db, "signal_rejected_risk")
    assert rejected and "aggregate risk" in rejected[0]["detail"]["reason"]
    assert any("SIGNAL REJECTED" in m and "aggregate risk" in m
               for m in notifier.messages)
    db.close()


@pytest.mark.asyncio
async def test_auto_mode_enforces_concurrent_limit(tmp_path):
    service, db, broker, notifier = _service(tmp_path, max_concurrent_trades=1)
    service.set_auto_trading(True)
    _seed_open_trade(db, "b" * 32, "Other instrument")

    await service._on_raw_signal(_raw())  # noqa: SLF001

    assert broker.orders == []
    rejected = _audit_events(db, "signal_rejected_risk")
    assert rejected and "concurrent" in rejected[0]["detail"]["reason"]
    assert any("SIGNAL REJECTED" in m and "concurrent" in m
               for m in notifier.messages)
    db.close()


@pytest.mark.asyncio
async def test_duplicate_signals_cannot_produce_duplicate_orders(tmp_path):
    service, db, broker, notifier = _service(tmp_path)
    service.set_auto_trading(True)

    await asyncio.gather(
        service._on_raw_signal(_raw()),  # noqa: SLF001
        service._on_raw_signal(_raw()),  # noqa: SLF001
    )

    assert len(broker.orders) == 1
    assert len(notifier.messages) == 2  # one opportunity + one result, no duplicates
    assert len(db.list_signals("OPEN", 10)) == 1
    db.close()


@pytest.mark.asyncio
async def test_same_signal_cannot_execute_twice(tmp_path):
    service, db, broker, _ = _service(tmp_path)
    service.set_auto_trading(True)
    _seed_proposal(db, "c" * 32, SYMBOL)

    payload = {"symbol": SYMBOL, "direction": "BULL"}
    results = await asyncio.gather(
        service._auto_execute("c" * 32, payload),  # noqa: SLF001
        service._auto_execute("c" * 32, payload),  # noqa: SLF001
    )
    assert len(broker.orders) == 1
    assert sum(1 for r in results if r.get("ok")) == 1
    assert sum(1 for r in results if not r.get("ok")) == 1
    db.close()


@pytest.mark.asyncio
async def test_switching_off_prevents_further_auto_execution(tmp_path):
    service, db, broker, notifier = _service(tmp_path)
    service.set_auto_trading(True)
    service.set_auto_trading(False, reason="stop")

    await service._on_raw_signal(_raw())  # noqa: SLF001

    assert broker.orders == []
    assert len(notifier.proposals) == 1
    db.close()


def test_restart_returns_to_manual_mode(tmp_path):
    service, db, _, _ = _service(tmp_path)
    service.set_auto_trading(True)
    assert service.auto_trading is True

    # A new service instance (as after a backend restart) starts OFF; the flag
    # is deliberately not persisted with the other settings.
    fresh = TradingService(service.store, db, service.broker)
    assert fresh.auto_trading is False

    with pytest.raises(Exception):
        service.store.update({"auto_trading_enabled": True})
    db.close()


@pytest.mark.asyncio
async def test_execution_failure_sends_clear_notification(tmp_path):
    service, db, broker, notifier = _service(tmp_path)
    service.set_auto_trading(True)
    broker.order_ok = False
    broker.order_message = "market closed"

    await service._on_raw_signal(_raw())  # noqa: SLF001

    assert len(broker.orders) == 1
    assert len(notifier.messages) == 2
    assert "EXECUTION IN PROGRESS" in notifier.messages[0]
    assert "AUTO TRADE — FAILED" in notifier.messages[1]
    assert "Reason: market closed" in notifier.messages[1]
    assert db.list_signals("FAILED", 10)
    db.close()


@pytest.mark.asyncio
async def test_kill_switch_blocks_automatic_execution(tmp_path):
    service, db, broker, notifier = _service(tmp_path)
    service.store.update({"kill_switch": True}, actor="tester")
    service.set_auto_trading(True)

    await service._on_raw_signal(_raw())  # noqa: SLF001

    assert broker.orders == []
    assert len(notifier.messages) == 2
    assert "AUTO TRADE — REJECTED" in notifier.messages[1]
    assert "kill switch" in notifier.messages[1]
    assert db.list_signals("REJECTED", 10)
    db.close()


@pytest.mark.asyncio
async def test_enabling_auto_does_not_execute_pending_proposals(tmp_path):
    service, db, broker, notifier = _service(tmp_path)
    _seed_proposal(db, "d" * 32, SYMBOL)

    service.set_auto_trading(True)

    assert broker.orders == []
    row = db.get("d" * 32)
    assert row["status"] == "PROPOSED"
    assert notifier.proposals == []
    db.close()


@pytest.mark.asyncio
async def test_manual_mode_notifies_rejected_signal(tmp_path):
    service, db, broker, notifier = _service(tmp_path)
    raw = _raw()
    raw.take_profit = 100.4  # < min R:R

    await service._on_raw_signal(raw)  # noqa: SLF001

    assert broker.orders == []
    assert notifier.proposals == []
    assert len(notifier.messages) == 1
    assert "SIGNAL REJECTED" in notifier.messages[0]
    assert "below the 1.50 minimum" in notifier.messages[0]
    db.close()


@pytest.mark.asyncio
async def test_partial_fill_is_reported(tmp_path):
    service, db, broker, notifier = _service(tmp_path)
    service.set_auto_trading(True)
    broker.fill_volume = 50.0  # requested 100.00

    await service._on_raw_signal(_raw())  # noqa: SLF001

    assert len(broker.orders) == 1
    result = notifier.messages[1]
    assert "AUTO TRADE — PARTIALLY FILLED" in result
    assert "Executed volume: 50.00" in result
    assert db.list_signals("OPEN", 10)
    db.close()


class RaisingNotifier(CaptureNotifier):
    async def send_proposal(self, proposal: dict) -> None:
        raise RuntimeError("telegram down")

    async def send_message(self, text: str) -> None:
        raise RuntimeError("telegram down")


@pytest.mark.asyncio
async def test_notification_failure_does_not_block_execution(tmp_path):
    service, db, broker, _ = _service(tmp_path)
    service.notifier = RaisingNotifier()
    service.set_auto_trading(True)

    await service._on_raw_signal(_raw())  # noqa: SLF001

    assert len(broker.orders) == 1
    assert db.list_signals("OPEN", 10)
    db.close()


@pytest.mark.asyncio
async def test_hanging_telegram_does_not_block_execution(tmp_path, monkeypatch):
    import backend.services.trading as trading_module

    monkeypatch.setattr(trading_module, "AUTO_NOTICE_TIMEOUT", 0.05)

    class SlowFirstNotifier(CaptureNotifier):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        async def send_message(self, text: str) -> None:
            self.calls += 1
            if self.calls == 1:
                await asyncio.sleep(3600)  # cancelled by the bounded wait
            self.messages.append(text)

    service, db, broker, _ = _service(tmp_path)
    service.notifier = SlowFirstNotifier()
    service.set_auto_trading(True)

    await service._on_raw_signal(_raw())  # noqa: SLF001

    assert len(broker.orders) == 1
    assert db.list_signals("OPEN", 10)
    db.close()


@pytest.mark.asyncio
async def test_auto_execution_preserves_settings_and_audits_mode(tmp_path):
    service, db, broker, notifier = _service(tmp_path)
    service.set_auto_trading(True, actor="alice", reason="demo")

    changed = _audit_events(db, "auto_trading_changed")
    assert changed
    detail = changed[0]["detail"]
    assert (detail["from"], detail["to"]) == ("OFF", "ON")
    assert detail["reason"] == "demo"

    await service._on_raw_signal(_raw())  # noqa: SLF001

    row = db.list_signals("OPEN", 10)[0]
    payload = row["payload"]
    assert payload["timeframes"] == service.store.settings.timeframes().as_dict()
    assert payload["trade_direction"] == service.store.settings.trade_direction
    assert payload["volume"] == row["volume"]
    assert abs(payload["risk_money"] - 100.0) < 0.01  # 1% of 10,000 equity
    assert row["rr"] == 3.0
    finished = _audit_events(db, "auto_execution_finished")
    assert finished and finished[0]["detail"]["ok"] is True
    db.close()
