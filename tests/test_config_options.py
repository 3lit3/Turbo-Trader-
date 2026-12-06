"""New strategy toggles persist through the existing settings store."""
from __future__ import annotations

from backend.config import Settings
from backend.core.db import Database
from backend.services.config_store import ConfigStore


def test_atr_toggles_and_penetration_persist(tmp_path):
    settings = Settings(database_path=tmp_path / "trading.db")
    db = Database(settings.database_path)
    store = ConfigStore(db, settings)
    store.update({
        "atr_vol_filter_enabled": False,
        "atr_sl_buffer_enabled": False,
        "reject_min_penetration": 0.6,
        "swing_k_m15": 3,
    }, actor="test")
    db.close()

    reopened = Database(settings.database_path)
    restored = ConfigStore(reopened, settings).settings
    assert restored.atr_vol_filter_enabled is False
    assert restored.atr_sl_buffer_enabled is False
    assert restored.reject_min_penetration == 0.6
    assert restored.swing_k_m15 == 3
    reopened.close()


def test_atr_toggles_drive_strategy_params():
    params = Settings(atr_vol_filter_enabled=False, atr_sl_buffer_enabled=False,
                      reject_min_penetration=0.7).strategy_params()
    assert params.atr_vol_filter_enabled is False
    assert params.atr_sl_buffer_enabled is False
    assert params.reject_min_penetration == 0.7
