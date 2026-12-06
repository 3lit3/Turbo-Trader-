"""Runtime configuration: env defaults + persisted, validated dashboard overrides."""
from __future__ import annotations

import threading
from typing import Any

from backend.config import TUNABLE_FIELDS, RiskParams, Settings, StrategyParams
from backend.core.db import Database


class ConfigError(ValueError):
    pass


class ConfigStore:
    def __init__(self, db: Database, base: Settings | None = None) -> None:
        self.db = db
        self._lock = threading.RLock()
        base = base or Settings()
        persisted = {k: v for k, v in db.get_settings().items() if k in TUNABLE_FIELDS}
        data = base.model_dump()
        data.update(persisted)
        self._settings = Settings.model_validate(data)
        self._persisted = persisted

    @property
    def settings(self) -> Settings:
        with self._lock:
            return self._settings

    def strategy(self) -> StrategyParams:
        return self.settings.strategy_params()

    def risk(self) -> RiskParams:
        return self.settings.risk_params()

    def config_hash(self) -> str:
        return self.settings.config_hash()

    def tunables(self) -> dict[str, Any]:
        s = self.settings
        return {key: getattr(s, key) for key in TUNABLE_FIELDS}

    def update(self, updates: dict[str, Any], actor: str = "dashboard") -> Settings:
        unknown = set(updates) - set(TUNABLE_FIELDS)
        if unknown:
            raise ConfigError(f"fields not editable at runtime: {sorted(unknown)}")

        with self._lock:
            current = self._settings.model_dump()
            candidate = {**current, **updates}
            try:
                validated = Settings.model_validate(candidate)
            except Exception as exc:  # pydantic ValidationError
                raise ConfigError(str(exc)) from exc

            changed = {
                key: {"from": current.get(key), "to": getattr(validated, key)}
                for key in updates
                if current.get(key) != getattr(validated, key)
            }
            if not changed:
                return self._settings

            persisted = dict(self._persisted)
            for key in updates:
                persisted[key] = getattr(validated, key)
            self.db.save_settings(persisted)
            self.db.audit("config_changed", actor=actor, detail=changed)
            self._persisted = persisted
            self._settings = validated
            return self._settings
