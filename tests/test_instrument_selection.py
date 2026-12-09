"""Instrument selection: explicit empty vs unconfigured, persistence, validation."""
from __future__ import annotations

import pytest

from backend.broker.sim import SimBroker
from backend.config import Settings
from backend.core.db import Database
from backend.services.config_store import ConfigError, ConfigStore
from backend.services.trading import TradingService


def _service(tmp_path):
    settings = Settings(database_path=tmp_path / "trading.db",
                        sim_history_bars=800, history_bars=600)
    db = Database(settings.database_path)
    store = ConfigStore(db, settings)
    broker = SimBroker(store.settings)
    service = TradingService(store, db, broker)
    service._refresh_symbols()  # noqa: SLF001
    return service, db, store


def test_unconfigured_means_all_discovered(tmp_path):
    service, db, _ = _service(tmp_path)
    data = service.instruments()
    assert data["configured"] is False
    assert data["selected_count"] == data["discovered_count"] == 16
    assert all(row["selected"] for row in data["instruments"])
    db.close()


def test_select_subset_limits_scanner(tmp_path):
    service, db, _ = _service(tmp_path)
    names = [row["symbol"] for row in service.instruments()["instruments"][:2]]
    result = service.update_instrument_selection(names, True, "test")
    assert result["configured"] is True
    assert result["selected_count"] == 2
    service._refresh_symbols()  # noqa: SLF001
    assert sorted(service._symbols) == sorted(names)  # noqa: SLF001
    db.close()


def test_explicit_empty_never_falls_back_to_all(tmp_path):
    service, db, store = _service(tmp_path)
    result = service.update_instrument_selection([], True, "test")
    assert result["selected_count"] == 0
    assert store.settings.symbols_configured is True
    assert store.settings.monitored_symbols == []
    service._refresh_symbols()  # noqa: SLF001
    assert service._symbols == []  # noqa: SLF001
    db.close()


def test_selection_persists_across_restart(tmp_path):
    service, db, store = _service(tmp_path)
    names = [row["symbol"] for row in service.instruments()["instruments"][:3]]
    service.update_instrument_selection(names, True, "test")

    reopened_db = Database(store.settings.database_path)
    reopened = ConfigStore(reopened_db, store.settings)
    assert reopened.settings.symbols_configured is True
    assert sorted(reopened.settings.monitored_symbols) == sorted(names)
    reopened_db.close()
    db.close()


def test_unknown_symbol_is_rejected(tmp_path):
    service, db, _ = _service(tmp_path)
    with pytest.raises(ConfigError):
        service.update_instrument_selection(["Not A Real Index"], True, "test")
    db.close()


def test_temporarily_unavailable_instrument_is_preserved(tmp_path):
    service, db, store = _service(tmp_path)
    store.update({"monitored_symbols": ["Ghost Index"], "symbols_configured": True},
                 actor="test")
    service._refresh_symbols()  # noqa: SLF001
    ghost = next(r for r in service.instruments()["instruments"] if r["symbol"] == "Ghost Index")
    assert ghost["selected"] is True
    assert ghost["discovered"] is False
    assert ghost["available"] is False
    assert service._symbols == []  # noqa: SLF001
    db.close()


def test_select_all_and_deselect_all(tmp_path):
    service, db, _ = _service(tmp_path)
    all_names = [row["symbol"] for row in service.instruments()["instruments"]]
    assert service.update_instrument_selection(all_names, True, "test")["selected_count"] == 16
    assert service.update_instrument_selection([], True, "test")["selected_count"] == 0
    db.close()
