"""Entry point: ``python run.py`` (or ``python -m backend.main``)."""
from __future__ import annotations

import logging
import sys

import uvicorn

from backend.api.app import create_app
from backend.broker.mt5 import MT5Broker
from backend.broker.sim import SimBroker
from backend.config import Settings
from backend.core.db import Database
from backend.services.config_store import ConfigStore
from backend.services.trading import TradingService


def build_service(settings: Settings | None = None) -> TradingService:
    settings = settings or Settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
    )
    # httpx logs full request URLs at INFO, which would expose the Telegram bot
    # token (it is part of the Bot API URL) in the log file.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    if settings.host not in ("127.0.0.1", "localhost", "::1") and not settings.dashboard_password:
        raise SystemExit(
            "Refusing to bind a non-loopback host without DASHBOARD_PASSWORD. "
            "Set a password in .env first."
        )
    if settings.broker == "mt5" and settings.trading_mode == "live" and not settings.live_trading_enabled:
        logging.warning("Live mode requested but LIVE_TRADING_ENABLED=false; execution is blocked.")

    db = Database(settings.database_path)
    store = ConfigStore(db, settings)

    if settings.broker == "mt5":
        broker = MT5Broker(settings)
    else:
        broker = SimBroker(settings)

    notifier = None
    if settings.telegram_enabled and settings.telegram_bot_token:
        from backend.notifications.telegram import TelegramNotifier
        notifier = TelegramNotifier(settings)
    service = TradingService(store, db, broker, notifier)
    return service


def main() -> None:
    settings = Settings()
    service = build_service(settings)
    app = create_app(service)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level=settings.log_level.lower())


if __name__ == "__main__":
    main()
